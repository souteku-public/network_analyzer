"""受信拠点 (receiver) — UDP エコーサーバ。

送られてきた PROBE をそのまま送信元へ返す。返す際に自身の RSSI をヘッダへ刻む。
受信統計 (pps / Mbps / 送信元) をダッシュボード表示用に集計する。
サーバ自体は測定パラメータを一切知らない ("dumb echo") ため単純で堅牢。
"""

import socket
import struct
import threading
import time

from . import protocol
from . import rssi as rssi_mod

# 受信ソケットバッファ (取りこぼし低減)
_RCVBUF = 4 * 1024 * 1024


class Receiver:
    def __init__(self, bind_host="0.0.0.0", port=5201):
        self.bind_host = bind_host
        self.port = port
        self._sock = None
        self._thread = None
        self._rssi_thread = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._rssi_mdbm = protocol.RSSI_NA
        self.running = False
        self.error = None
        # 集計 (直近ウィンドウ用の生カウンタ)
        self._reset_counters()
        self.last_peer = None
        self.started_at = None

    def _reset_counters(self):
        self._pkts = 0
        self._bytes = 0

    # --- RSSI キャッシュ更新スレッド ---
    def _rssi_loop(self):
        while not self._stop.is_set():
            val = rssi_mod.dbm_to_mdbm(rssi_mod.read_rssi_dbm())
            with self._lock:
                self._rssi_mdbm = val
            self._stop.wait(1.0)

    # --- エコー本体 (ホットパス: パケット毎の確保を避ける) ---
    def _serve(self):
        # 受信バッファを使い回し、RSSI/受信時刻だけ上書きして送り返す
        buf = bytearray(protocol.MAX_PACKET_SIZE)
        view = memoryview(buf)
        magic = protocol.MAGIC
        probe = protocol.PTYPE_PROBE
        stamp = struct.Struct("!iQ")  # offset 24: server_rssi_mdbm, server_recv_ns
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
                if nbytes < protocol.HEADER_SIZE:
                    continue
                if buf[0:4] != magic or buf[4] != probe:
                    continue
                # エコー時に自身の RSSI (キャッシュ値) と受信時刻を刻む
                stamp.pack_into(buf, 24, self._rssi_mdbm, time.monotonic_ns())
                try:
                    self._sock.sendto(view[:nbytes], addr)
                except OSError:
                    pass
                # 統計 (GIL 下の単純加算。厳密同期は sample() 側で許容)
                self._pkts += 1
                self._bytes += nbytes
                self.last_peer = "%s:%d" % addr
        finally:
            self.running = False

    def start(self):
        if self.running:
            return
        self._stop.clear()
        self.error = None
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _RCVBUF)
        except OSError:
            pass
        try:
            self._sock.bind((self.bind_host, self.port))
        except OSError as e:
            self.error = "バインド失敗 %s:%d (%s)" % (
                self.bind_host, self.port, e)
            self._sock.close()
            self._sock = None
            raise
        self.running = True
        self.started_at = time.time()
        self._reset_counters()
        self.last_peer = None
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        self._rssi_thread = threading.Thread(target=self._rssi_loop,
                                             daemon=True)
        self._rssi_thread.start()

    def stop(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self.running = False

    def sample(self, interval):
        """直近 interval 秒ぶんのカウンタを取り出してリセットし、統計を返す。"""
        with self._lock:
            pkts = self._pkts
            nbytes = self._bytes
            peer = self.last_peer
            rssi_mdbm = self._rssi_mdbm
            self._reset_counters()
        interval = max(interval, 1e-6)
        return {
            "rx_pps": pkts / interval,
            "rx_mbps": nbytes * 8.0 / 1e6 / interval,
            "rx_packets": pkts,
            "peer": peer,
            "rssi_dbm": rssi_mod.mdbm_to_dbm(rssi_mdbm),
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
