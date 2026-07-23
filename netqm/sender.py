"""送信拠点 (sender) — 往復 / 上り(UL) / 下り(DL) の方向別測定クライアント。

  rt : PROBE を送り、受信側のエコーから往復 RTT/ジッタ/損失/スループットを測定。
  ul : UL データを本流として送り、受信側が片方向計測 → STAT で受け取って表示。
       RTT は PING/PONG で別途取得。
  dl : DL_REQ を送って受信側から下り本流を出させ、送信側で片方向計測。
       RTT は PING/PONG で別途取得。

すべて 1 秒解像度で CSV 保存＋コールバック通知。
"""

import socket
import struct
import threading
import time

from . import protocol
from . import rssi as rssi_mod
from .csvlog import CsvLogger
from .metrics import MetricsAccumulator, OneWayMeter, RttTracker

_SNDBUF = 4 * 1024 * 1024
_ACHIEVE_RATIO = 0.95
_MAX_LOSS_PCT = 2.0
_PING_INTERVAL = 0.2
_DLREQ_INTERVAL = 0.1

_DIR_LABEL = {"rt": "往復", "ul": "上り", "dl": "下り"}


class Sender:
    def __init__(self):
        self._stop = threading.Event()
        self._threads = []
        self._sock = None
        self.running = False
        self.error = None
        self.config = None
        self.csv = None
        self._session_id = 0
        self._mode = "rt"
        self._pass_windows = 0
        self._total_windows = 0
        # 直近値
        self._rtt = RttTracker()
        self._remote_rssi = None
        self._acc = None       # rt: MetricsAccumulator / dl: OneWayMeter
        self._ul_lock = threading.Lock()
        self._ul_accum = None
        self._ul_started = False
        self._last_reply_ns = 0   # 相手からの最後の応答 (到達性判定用)

    # ================= 受信・振り分け =================
    def _recv_loop(self, addr, packet_size, target_mbps):
        buf = bytearray(protocol.MAX_PACKET_SIZE)
        magic = protocol.MAGIC
        sid = self._session_id
        na = protocol.RSSI_NA
        fields = struct.Struct("!HQq")  # session_id, seq, ... (未使用) 用ではなく個別に解析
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
            if nbytes < protocol.HEADER_SIZE or buf[0:4] != magic:
                continue
            ptype = buf[4]
            hdr = protocol.parse(bytes(buf[:protocol.HEADER_SIZE]))
            if hdr is None or hdr["session_id"] != sid:
                continue
            # 相手から何らかの応答が届いた = 双方向に到達できている
            self._last_reply_ns = now

            if ptype == protocol.PTYPE_PONG:
                rtt_s = (now - hdr["t_send_ns"]) / 1e9
                if rtt_s >= 0:
                    self._rtt.on_rtt(rtt_s)
                if hdr["a4"] != na:
                    self._remote_rssi = hdr["a4"] / 1000.0
            elif ptype == protocol.PTYPE_PROBE and self._mode == "rt":
                rtt_s = (now - hdr["t_send_ns"]) / 1e9
                if rtt_s < 0:
                    rtt_s = 0.0
                rr = None if hdr["a4"] == na else hdr["a4"] / 1000.0
                self._acc.on_ack(rtt_s, nbytes, rr)
            elif ptype == protocol.PTYPE_DL and self._mode == "dl":
                self._acc.on_packet(hdr["seq"], hdr["t_send_ns"], nbytes, now)
            elif ptype == protocol.PTYPE_STAT and self._mode == "ul":
                interval = max(hdr["seq"] / 1e6, 1e-6)
                mbps = hdr["a2"] * 8.0 / 1e6 / interval
                loss = hdr["a3"] / 10000.0
                jit = hdr["a4"] / 1e6
                with self._ul_lock:
                    a = self._ul_accum
                    a["bytes"] += hdr["a2"]
                    a["pkts"] += hdr["a1"]
                    a["loss_sum"] += loss
                    a["jit_sum"] += jit
                    a["count"] += 1
                self._ul_started = True

    # ================= 送出系 =================
    def _paced_send(self, build_pkt, target_bps, packet_size, on_sent=None):
        seq = 0
        stop = self._stop
        sock = self._sock
        if target_bps <= 0:
            while not stop.is_set():
                for _ in range(32):
                    if stop.is_set():
                        break
                    try:
                        sock.sendto(build_pkt(seq), self._addr)
                        if on_sent:
                            on_sent(seq)
                        seq += 1
                    except OSError:
                        stop.wait(0.001)
                time.sleep(0)
            return
        bits_per_pkt = packet_size * 8
        start = time.monotonic()
        sent_bits = 0.0
        cap = max(bits_per_pkt, target_bps * 0.05)
        while not stop.is_set():
            now = time.monotonic()
            target_bits = (now - start) * target_bps
            if target_bits - sent_bits > cap:
                sent_bits = target_bits - cap
            while sent_bits < target_bits and not stop.is_set():
                try:
                    sock.sendto(build_pkt(seq), self._addr)
                    if on_sent:
                        on_sent(seq)
                    seq += 1
                except OSError:
                    stop.wait(0.001)
                sent_bits += bits_per_pkt
            stop.wait(0.001)

    def _ping_loop(self):
        sid = self._session_id
        while not self._stop.is_set():
            try:
                self._sock.sendto(
                    protocol.pack(protocol.PTYPE_PING, sid,
                                  t_send_ns=time.monotonic_ns()), self._addr)
            except OSError:
                pass
            self._stop.wait(_PING_INTERVAL)

    def _dlreq_loop(self, target_bps, packet_size):
        sid = self._session_id
        while not self._stop.is_set():
            try:
                self._sock.sendto(
                    protocol.pack(protocol.PTYPE_DL_REQ, sid,
                                  a1=int(target_bps), a2=int(packet_size)),
                    self._addr)
            except OSError:
                pass
            self._stop.wait(_DLREQ_INTERVAL)

    # ================= 1 秒集計 =================
    def _agg_loop(self, on_row, on_state, target_mbps, duration_s):
        elapsed = 0
        last = time.monotonic()
        sent_counter_start = 0
        while not self._stop.is_set():
            if self._stop.wait(1.0):
                break
            now = time.monotonic()
            interval = now - last
            last = now
            elapsed += 1

            rttv = self._rtt.sample()
            local_rssi = rssi_mod.read_rssi_dbm()

            if self._mode == "rt":
                s = self._acc.sample(interval)
                thr = s["recv_mbps"]
                loss = s["loss_pct"]
                jit = s["jitter_ms"]
                sent_p, recv_p = s["sent_pkts"], s["recv_pkts"]
                # rt は自前 RTT (往復) を採用
                rttv = {"rtt_avg_ms": s["rtt_avg_ms"], "rtt_min_ms": s["rtt_min_ms"],
                        "rtt_max_ms": s["rtt_max_ms"], "rtt_jitter_ms": s["jitter_ms"]}
            elif self._mode == "dl":
                s = self._acc.sample(interval)
                thr, loss, jit = s["mbps"], s["loss_pct"], s["jitter_ms"]
                sent_p, recv_p = None, s["pkts"]
            else:  # ul
                with self._ul_lock:
                    a = self._ul_accum
                    cnt = a["count"]
                    b = a["bytes"]
                    p = a["pkts"]
                    lsum = a["loss_sum"]
                    jsum = a["jit_sum"]
                    self._ul_accum = _new_ul_accum()
                if cnt > 0:
                    thr = b * 8.0 / 1e6 / interval
                    loss = lsum / cnt
                    jit = jsum / cnt
                    recv_p = p
                elif not self._ul_started:
                    # 最初の STAT 到達前 = ウォームアップ (判定に数えない)
                    thr, loss, jit, recv_p = None, None, None, None
                else:
                    # STAT 途絶 = 瞬断とみなす
                    thr, loss, jit, recv_p = 0.0, 100.0, 0.0, 0
                sent_p = None

            verdict = ""
            if target_mbps and target_mbps > 0 and thr is not None and loss is not None:
                self._total_windows += 1
                ok = (thr >= target_mbps * _ACHIEVE_RATIO and loss < _MAX_LOSS_PCT)
                if ok:
                    self._pass_windows += 1
                verdict = "OK" if ok else "NG"

            # 到達性: 相手から応答があったか (3 秒以内)
            if self._last_reply_ns:
                reply_age = (time.monotonic_ns() - self._last_reply_ns) / 1e9
            else:
                reply_age = None
            reachable = reply_age is not None and reply_age < 3.0

            row = {
                "elapsed_s": elapsed,
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "direction": self._mode.upper(),
                "throughput_mbps": thr,
                "target_mbps": target_mbps or 0,
                "loss_pct": loss,
                "jitter_ms": jit,
                "rtt_avg_ms": rttv["rtt_avg_ms"],
                "rtt_min_ms": rttv["rtt_min_ms"],
                "rtt_max_ms": rttv["rtt_max_ms"],
                "rtt_jitter_ms": rttv["rtt_jitter_ms"],
                "sent_pkts": sent_p,
                "recv_pkts": recv_p,
                "rssi_local_dbm": local_rssi,
                "rssi_remote_dbm": self._remote_rssi,
                "verdict": verdict,
                "reachable": reachable,
                "reply_age_s": reply_age,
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
                on_state({"running": False, "direction": self._mode.upper(),
                          "sustained": overall,
                          "csv": self.csv.name if self.csv else None})
            except Exception:
                pass

    # ================= 起動 =================
    def start(self, config, on_row=None, on_state=None):
        if self.running:
            raise RuntimeError("既に測定中です")
        self.config = config
        self.error = None
        self._stop.clear()
        self._pass_windows = 0
        self._total_windows = 0
        self._rtt = RttTracker()
        self._remote_rssi = None
        self._ul_started = False
        self._last_reply_ns = 0
        self._session_id = int(time.time()) & 0xFFFF
        self._mode = (config.get("direction") or "rt").lower()
        if self._mode not in ("rt", "ul", "dl"):
            self._mode = "rt"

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

        try:
            info = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)
            self._addr = info[0][4]
        except socket.gaierror as e:
            self.error = "宛先を解決できません: %s (%s)" % (host, e)
            raise

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        for opt in (socket.SO_SNDBUF, socket.SO_RCVBUF):
            try:
                self._sock.setsockopt(socket.SOL_SOCKET, opt, _SNDBUF)
            except OSError:
                pass

        self.csv = CsvLogger(note=note, direction=self._mode)
        self.running = True
        sid = self._session_id

        threads = [threading.Thread(target=self._recv_loop,
                                    args=(self._addr, packet_size, target_mbps),
                                    daemon=True)]

        if self._mode == "rt":
            self._acc = MetricsAccumulator()
            threads.append(threading.Thread(
                target=self._paced_send,
                args=(lambda seq: protocol.pack(protocol.PTYPE_PROBE, sid,
                      size=packet_size, seq=seq, t_send_ns=time.monotonic_ns()),
                      target_bps, packet_size,
                      lambda seq: self._acc.on_send(packet_size)),
                daemon=True))
        elif self._mode == "ul":
            self._ul_accum = _new_ul_accum()
            threads.append(threading.Thread(target=self._ping_loop, daemon=True))
            threads.append(threading.Thread(
                target=self._paced_send,
                args=(lambda seq: protocol.pack(protocol.PTYPE_UL, sid,
                      size=packet_size, seq=seq, t_send_ns=time.monotonic_ns()),
                      target_bps, packet_size, None),
                daemon=True))
        else:  # dl
            self._acc = OneWayMeter()
            threads.append(threading.Thread(target=self._ping_loop, daemon=True))
            threads.append(threading.Thread(
                target=self._dlreq_loop, args=(target_bps, packet_size), daemon=True))

        threads.append(threading.Thread(
            target=self._agg_loop, args=(on_row, on_state, target_mbps, duration_s),
            daemon=True))

        self._threads = threads
        for t in threads:
            t.start()

    def stop(self):
        self._stop.set()

    def status(self):
        st = {
            "running": self.running,
            "error": self.error,
            "config": self.config,
            "direction": self._mode.upper(),
            "csv": self.csv.name if self.csv else None,
        }
        if self._total_windows > 0:
            st["sustained"] = {"pass_windows": self._pass_windows,
                               "total_windows": self._total_windows}
        return st


def _new_ul_accum():
    return {"bytes": 0, "pkts": 0, "loss_sum": 0.0, "jit_sum": 0.0, "count": 0}
