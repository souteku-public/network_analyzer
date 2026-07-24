"""受信拠点 (receiver) — 方向別測定に対応したサーバ。

送信側が発信を始めるため CGNAT 配下でも折り返せる。ptype ごとに動作:
  PROBE  : そのままエコー返送 (往復測定)。RSSI を a4 に刻む。
  UL     : 片方向に計測 (OneWayMeter)。1 秒ごとに STAT で送信側へ報告。
  DL_REQ : 下りテスト要求。要求元へ向けて DL ストリームをレート制御で送出。
  PING   : PONG を返す (RTT 用)。RSSI を a4 に刻む。

セッションは (送信元アドレス, session_id) で管理し、一定時間無通信で失効。
"""

import socket
import struct
import threading
import time

from . import protocol
from . import rssi as rssi_mod
from .metrics import OneWayMeter

_RCVBUF = 4 * 1024 * 1024
_SNDBUF = 4 * 1024 * 1024
_SESSION_TIMEOUT = 3.0
_DL_REQ_TIMEOUT = 1.5


class _Session:
    __slots__ = ("addr", "sid", "last_seen", "meter", "has_ul",
                 "last_stat", "dl_active", "dl_rate_bps", "dl_size",
                 "dl_last_req", "dl_seq", "dl_start", "dl_bits")

    def __init__(self, addr, sid, now):
        self.addr = addr
        self.sid = sid
        self.last_seen = now
        self.meter = OneWayMeter()
        self.has_ul = False
        self.last_stat = now
        self.dl_active = False
        self.dl_rate_bps = 0
        self.dl_size = protocol.DEFAULT_PACKET_SIZE
        self.dl_last_req = 0.0
        self.dl_seq = 0
        self.dl_start = None
        self.dl_bits = 0.0


class Receiver:
    def __init__(self, bind_host="0.0.0.0", port=5201):
        self.bind_host = bind_host
        self.port = port
        self._sock = None
        self._threads = []
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._rssi_mdbm = protocol.RSSI_NA
        self.running = False
        self.error = None
        self._sessions = {}
        self._old_proto_seen = False   # 旧バージョン(NQMP)からのパケットを見たか
        self._foreign_peer = None      # magic 不一致パケットの送信元 (原因特定用)
        self._reset_counters()
        self.last_peer = None
        self.started_at = None

    def _reset_counters(self):
        self._pkts = 0
        self._bytes = 0
        self._foreign = 0   # magic 不一致 (バージョン違い等) のパケット数

    # --- RSSI キャッシュ ---
    def _rssi_loop(self):
        while not self._stop.is_set():
            val = rssi_mod.dbm_to_mdbm(rssi_mod.read_rssi_dbm())
            self._rssi_mdbm = val
            self._stop.wait(1.0)

    # --- 受信・振り分け (ホットパス) ---
    def _serve(self):
        buf = bytearray(protocol.MAX_PACKET_SIZE)
        view = memoryview(buf)
        magic = protocol.MAGIC
        pong_pkt_type = protocol.PTYPE_PONG
        try:
            self._sock.settimeout(0.5)
            while not self._stop.is_set():
                try:
                    nbytes, addr = self._sock.recvfrom_into(buf)
                except socket.timeout:
                    continue
                except OSError:
                    if self._stop.is_set():
                        break
                    continue
                arrival = time.monotonic_ns()
                if nbytes < 4:
                    continue
                if buf[0:4] != magic:
                    # magic 不一致: バージョン違い等。旧版(NQMP)なら記録して警告に使う
                    self._foreign += 1
                    self._foreign_peer = "%s:%d" % addr
                    if bytes(buf[0:4]) == b"NQMP":
                        self._old_proto_seen = True
                    continue
                if nbytes < protocol.HEADER_SIZE:
                    continue
                ptype = buf[4]
                self._pkts += 1
                self._bytes += nbytes
                self.last_peer = "%s:%d" % addr

                if ptype == protocol.PTYPE_PROBE:
                    # 往復: RSSI を刻んでそのまま返送
                    protocol.stamp_a4(buf, self._rssi_mdbm)
                    try:
                        self._sock.sendto(view[:nbytes], addr)
                    except OSError:
                        pass
                    continue

                if ptype == protocol.PTYPE_PING:
                    # RTT 応答 (t_send_ns はそのまま、RSSI を a4 に)
                    protocol.stamp_a4(buf, self._rssi_mdbm)
                    struct.pack_into("!B", buf, 4, pong_pkt_type)
                    try:
                        self._sock.sendto(view[:protocol.HEADER_SIZE], addr)
                    except OSError:
                        pass
                    continue

                # UL / DL_REQ はセッション管理
                hdr = protocol.parse(bytes(view[:protocol.HEADER_SIZE]))
                if hdr is None:
                    continue
                key = (addr, hdr["session_id"])
                s = self._sessions.get(key)
                if s is None:
                    s = _Session(addr, hdr["session_id"], time.monotonic())
                    with self._lock:
                        self._sessions[key] = s
                s.last_seen = time.monotonic()

                if ptype == protocol.PTYPE_UL:
                    s.has_ul = True
                    s.meter.on_packet(hdr["seq"], hdr["t_send_ns"], nbytes, arrival)
                elif ptype == protocol.PTYPE_DL_REQ:
                    s.dl_rate_bps = hdr["a1"]
                    s.dl_size = max(protocol.MIN_PACKET_SIZE,
                                    min(protocol.MAX_PACKET_SIZE, hdr["a2"]))
                    s.dl_last_req = time.monotonic()
                    if not s.dl_active:
                        s.dl_active = True
                        s.dl_start = None
        finally:
            self.running = False

    # --- DL 送出 & STAT 報告 & セッション失効 ---
    def _worker(self):
        max_catch = None
        while not self._stop.is_set():
            now = time.monotonic()
            with self._lock:
                items = list(self._sessions.items())
            for key, s in items:
                if now - s.last_seen > _SESSION_TIMEOUT:
                    with self._lock:
                        self._sessions.pop(key, None)
                    continue
                # 下りストリーム送出 (リーキーバケット)
                if s.dl_active:
                    if now - s.dl_last_req > _DL_REQ_TIMEOUT:
                        s.dl_active = False
                    else:
                        if s.dl_start is None:
                            s.dl_start = now
                            s.dl_bits = 0.0
                        rate = s.dl_rate_bps
                        if rate > 0:
                            target_bits = (now - s.dl_start) * rate
                            cap = max(s.dl_size * 8, rate * 0.05)
                            if target_bits - s.dl_bits > cap:
                                s.dl_bits = target_bits - cap
                            while s.dl_bits < target_bits and not self._stop.is_set():
                                pkt = protocol.pack(
                                    protocol.PTYPE_DL, s.sid, size=s.dl_size,
                                    seq=s.dl_seq, t_send_ns=time.monotonic_ns())
                                try:
                                    self._sock.sendto(pkt, s.addr)
                                except OSError:
                                    break
                                s.dl_seq += 1
                                s.dl_bits += s.dl_size * 8
                # UL の計測結果を 1 秒ごとに報告
                if s.has_ul and now - s.last_stat >= 1.0:
                    interval = now - s.last_stat
                    s.last_stat = now
                    m = s.meter.sample(interval)
                    stat = protocol.pack(
                        protocol.PTYPE_STAT, s.sid,
                        seq=int(interval * 1e6),
                        a1=m["pkts"], a2=m["bytes"],
                        a3=int(m["loss_pct"] * 10000),
                        a4=int(m["jitter_ms"] * 1e6))
                    try:
                        self._sock.sendto(stat, s.addr)
                    except OSError:
                        pass
            self._stop.wait(0.001)

    def start(self):
        if self.running:
            return
        self._stop.clear()
        self.error = None
        self._sessions = {}
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        for opt, val in ((socket.SO_RCVBUF, _RCVBUF), (socket.SO_SNDBUF, _SNDBUF)):
            try:
                self._sock.setsockopt(socket.SOL_SOCKET, opt, val)
            except OSError:
                pass
        try:
            self._sock.bind((self.bind_host, self.port))
        except OSError as e:
            self.error = "バインド失敗 %s:%d (%s)" % (self.bind_host, self.port, e)
            self._sock.close()
            self._sock = None
            raise
        self.running = True
        self.started_at = time.time()
        self._reset_counters()
        self.last_peer = None
        self._threads = [
            threading.Thread(target=self._serve, daemon=True),
            threading.Thread(target=self._worker, daemon=True),
            threading.Thread(target=self._rssi_loop, daemon=True),
        ]
        for t in self._threads:
            t.start()

    def stop(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self.running = False

    def sample(self, interval):
        interval = max(interval, 1e-6)
        pkts = self._pkts
        nbytes = self._bytes
        foreign = self._foreign
        self._reset_counters()
        return {
            "rx_pps": pkts / interval,
            "rx_mbps": nbytes * 8.0 / 1e6 / interval,
            "rx_packets": pkts,
            "peer": self.last_peer,
            "rssi_dbm": rssi_mod.mdbm_to_dbm(self._rssi_mdbm),
            "foreign_pps": foreign / interval,
            "old_proto": self._old_proto_seen,
            "foreign_peer": self._foreign_peer,
        }

    def status(self):
        return {
            "running": self.running,
            "bind_host": self.bind_host,
            "port": self.port,
            "peer": self.last_peer,
            "started_at": self.started_at,
            "error": self.error,
        }
