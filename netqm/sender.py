"""送信拠点 (sender) — 測定クライアント。

UDP プローブを目標レートでペーシング送信し、受信側からのエコーで
RTT / ジッタ / 損失 / スループット / 相手側 RSSI を測定する。
1 秒ごとに集計行を CSV へ保存しつつコールバックで通知する。

目標スループット (target_mbps) を指定すると、その速度を流し続けて回線が
耐えられるか (achieved >= target*0.95 かつ loss < 2%) を毎秒判定する。
target_mbps=0 は「最大スループット測定」(可能な限り速く送る)。
"""

import socket
import struct
import threading
import time

from . import protocol
from . import rssi as rssi_mod
from .csvlog import CsvLogger
from .metrics import MetricsAccumulator

_SNDBUF = 4 * 1024 * 1024

# 耐久判定のしきい値
_ACHIEVE_RATIO = 0.95  # 目標の 95% 以上で OK
_MAX_LOSS_PCT = 2.0


class Sender:
    def __init__(self):
        self._stop = threading.Event()
        self._threads = []
        self._sock = None
        self.running = False
        self.error = None
        self.config = None
        self.csv = None
        self._metrics = None
        self._start_ns = 0
        self._session_id = 0
        self._pass_windows = 0
        self._total_windows = 0

    # ---- 送信 (ペーシング) ----
    def _send_loop(self, addr, packet_size, target_bps):
        seq = 0
        sock = self._sock
        on_send = self._metrics.on_send
        sid = self._session_id
        pack = protocol.pack_probe
        stop = self._stop

        def send_one():
            nonlocal seq
            pkt = pack(seq, time.monotonic_ns(), sid, packet_size)
            try:
                sock.sendto(pkt, addr)
                on_send(len(pkt))
                seq += 1
            except (BlockingIOError, OSError):
                # 送信バッファ枯渇等 → 少し待って諦める (このパケットは損失扱い)
                stop.wait(0.001)

        if target_bps <= 0:
            # 最大スループット測定: バーストで送り、都度 GIL を解放
            while not stop.is_set():
                for _ in range(32):
                    if stop.is_set():
                        break
                    send_one()
                time.sleep(0)  # 受信スレッドに実行機会を渡す
            return

        # 目標レート: 経過時間に対する理論送信ビット数へ追いつくリーキーバケット。
        # 1ms 量子ごとに sleep して GIL を解放 (ビジーウェイトしない)。
        bits_per_pkt = packet_size * 8
        start = time.monotonic()
        sent_bits = 0.0
        quantum = 0.001
        # 遅延取り戻しの上限 (1量子ぶんのバーストまで許容)
        max_catchup_bits = max(bits_per_pkt, target_bps * 0.05)
        while not stop.is_set():
            now = time.monotonic()
            target_bits = (now - start) * target_bps
            # あまりに遅れている場合は基準を引き戻し、過大バーストを防ぐ
            if target_bits - sent_bits > max_catchup_bits:
                sent_bits = target_bits - max_catchup_bits
            while sent_bits < target_bits and not stop.is_set():
                send_one()
                sent_bits += bits_per_pkt
            stop.wait(quantum)

    # ---- 受信 (エコー) : ホットパス ----
    def _recv_loop(self):
        buf = bytearray(protocol.MAX_PACKET_SIZE)
        magic = protocol.MAGIC
        probe = protocol.PTYPE_PROBE
        na = protocol.RSSI_NA
        # offset 6 から: session_id(H) seq(Q) send_time_ns(Q) server_rssi(i)
        fields = struct.Struct("!HQqi")
        sid = self._session_id
        on_ack = self._metrics.on_ack
        self._sock.settimeout(0.5)
        while not self._stop.is_set():
            try:
                nbytes, _ = self._sock.recvfrom_into(buf)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                continue
            now = time.monotonic_ns()
            if nbytes < protocol.HEADER_SIZE:
                continue
            if buf[0:4] != magic or buf[4] != probe:
                continue
            session_id, _seq, send_ns, rssi_mdbm = fields.unpack_from(buf, 6)
            if session_id != sid:
                continue
            rtt_s = (now - send_ns) / 1e9
            if rtt_s < 0:
                rtt_s = 0.0
            remote_rssi = None if rssi_mdbm == na else rssi_mdbm / 1000.0
            on_ack(rtt_s, nbytes, remote_rssi)

    # ---- 集計 (1 秒ごと) ----
    def _agg_loop(self, on_row, on_state, target_mbps, duration_s):
        elapsed = 0
        last = time.monotonic()
        while not self._stop.is_set():
            # 次の 1 秒境界まで待つ
            if self._stop.wait(1.0):
                break
            now = time.monotonic()
            interval = now - last
            last = now
            elapsed += 1

            s = self._metrics.sample(interval)
            local_rssi = rssi_mod.read_rssi_dbm()

            verdict = ""
            if target_mbps and target_mbps > 0:
                self._total_windows += 1
                ok = (s["recv_mbps"] >= target_mbps * _ACHIEVE_RATIO
                      and s["loss_pct"] < _MAX_LOSS_PCT)
                if ok:
                    self._pass_windows += 1
                verdict = "OK" if ok else "NG"

            row = {
                "elapsed_s": elapsed,
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "send_mbps": s["send_mbps"],
                "recv_mbps": s["recv_mbps"],
                "target_mbps": target_mbps or 0,
                "rtt_avg_ms": s["rtt_avg_ms"],
                "rtt_min_ms": s["rtt_min_ms"],
                "rtt_max_ms": s["rtt_max_ms"],
                "jitter_ms": s["jitter_ms"],
                "loss_pct": s["loss_pct"],
                "sent_pkts": s["sent_pkts"],
                "recv_pkts": s["recv_pkts"],
                "rssi_local_dbm": local_rssi,
                "rssi_remote_dbm": s["server_rssi_dbm"],
                "verdict": verdict,
            }
            if self.csv:
                self.csv.write_row(row)
            if on_row:
                try:
                    on_row(row)
                except Exception:
                    pass

            if duration_s and elapsed >= duration_s:
                break

        self._finish(on_state)

    def _finish(self, on_state):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self.csv:
            self.csv.close()
        self.running = False
        summ = self._metrics.summary() if self._metrics else {}
        overall = None
        if self._total_windows > 0:
            overall = {
                "pass_windows": self._pass_windows,
                "total_windows": self._total_windows,
                "pass_ratio": self._pass_windows / self._total_windows,
                "passed": self._pass_windows / self._total_windows >= 0.95,
            }
        if on_state:
            try:
                on_state({"running": False, "summary": summ,
                          "sustained": overall,
                          "csv": self.csv.name if self.csv else None})
            except Exception:
                pass

    def start(self, config, on_row=None, on_state=None):
        if self.running:
            raise RuntimeError("既に測定中です")
        self.config = config
        self.error = None
        self._stop.clear()
        self._pass_windows = 0
        self._total_windows = 0
        self._metrics = MetricsAccumulator()
        self._session_id = int(time.time()) & 0xFFFF

        host = config["host"]
        port = int(config["port"])
        packet_size = int(config.get("packet_size", protocol.DEFAULT_PACKET_SIZE))
        packet_size = max(protocol.MIN_PACKET_SIZE,
                          min(protocol.MAX_PACKET_SIZE, packet_size))
        target_mbps = float(config.get("target_mbps", 0) or 0)
        target_bps = target_mbps * 1e6
        continuous = bool(config.get("continuous", False))
        duration_s = 0 if continuous else int(config.get("duration_s", 30) or 0)
        note = config.get("note", "")

        # アドレス解決 (ローカル VPN IP / グローバル IP どちらでも可)
        try:
            info = socket.getaddrinfo(host, port, socket.AF_INET,
                                      socket.SOCK_DGRAM)
            addr = info[0][4]
        except socket.gaierror as e:
            self.error = "宛先を解決できません: %s (%s)" % (host, e)
            raise

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, _SNDBUF)
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _SNDBUF)
        except OSError:
            pass

        self.csv = CsvLogger(note=note)
        self.running = True
        self._start_ns = time.monotonic_ns()

        self._threads = [
            threading.Thread(target=self._recv_loop, daemon=True),
            threading.Thread(target=self._send_loop,
                             args=(addr, packet_size, target_bps), daemon=True),
            threading.Thread(target=self._agg_loop,
                             args=(on_row, on_state, target_mbps, duration_s),
                             daemon=True),
        ]
        for t in self._threads:
            t.start()

    def stop(self):
        self._stop.set()

    def status(self):
        st = {
            "running": self.running,
            "error": self.error,
            "config": self.config,
            "csv": self.csv.name if self.csv else None,
        }
        if self._total_windows > 0:
            st["sustained"] = {
                "pass_windows": self._pass_windows,
                "total_windows": self._total_windows,
            }
        return st
