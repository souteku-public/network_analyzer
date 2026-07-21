"""測定プロトコルのパケット定義。

送信側 (sender) は PROBE パケットを送り、受信側 (receiver) はそれを
そのままエコーバックする。受信側はエコー時に自身の RSSI をヘッダに刻む。
これにより送信側は 1 種類のパケットだけで RTT / ジッタ / 損失 / スループット /
相手側 RSSI を得られる。

ヘッダは big-endian 固定長 36 byte。残りはパディング (指定パケットサイズまで)。
"""

import struct

MAGIC = b"NQMP"

# ptype
PTYPE_PROBE = 1  # sender -> receiver -> (echo) -> sender

# server_rssi_mdbm の "値なし" セ ンチネル (milli-dBm, int32)
RSSI_NA = 0x7FFFFFFF

# ! = network byte order (big-endian)
#   4s : magic
#   B  : ptype
#   B  : flags (予約)
#   H  : session_id
#   Q  : seq
#   Q  : send_time_ns  (送信側の monotonic ns。往復後に送信側が自分の時計で差分を取る)
#   i  : server_rssi_mdbm (受信側がエコー時に刻む。milli-dBm。RSSI_NA=不明)
#   Q  : server_recv_ns (予約 / 片方向解析用。未使用時 0)
_HEADER = struct.Struct("!4sBBHQQiQ")
HEADER_SIZE = _HEADER.size  # 36

MIN_PACKET_SIZE = HEADER_SIZE
DEFAULT_PACKET_SIZE = 1200  # 一般的な VPN の MTU 内に収める既定値
MAX_PACKET_SIZE = 65507  # UDP ペイロード上限


def pack_probe(seq, send_time_ns, session_id, packet_size,
               server_rssi_mdbm=RSSI_NA, server_recv_ns=0, flags=0):
    """PROBE パケットを組み立てて bytes を返す。"""
    if packet_size < MIN_PACKET_SIZE:
        packet_size = MIN_PACKET_SIZE
    header = _HEADER.pack(
        MAGIC, PTYPE_PROBE, flags, session_id & 0xFFFF,
        seq & 0xFFFFFFFFFFFFFFFF, send_time_ns & 0xFFFFFFFFFFFFFFFF,
        int(server_rssi_mdbm), server_recv_ns & 0xFFFFFFFFFFFFFFFF,
    )
    pad = packet_size - HEADER_SIZE
    if pad > 0:
        return header + (b"\x00" * pad)
    return header


def parse_header(data):
    """先頭 36 byte を解析。MAGIC 不一致なら None。

    戻り値 dict: ptype, flags, session_id, seq, send_time_ns,
                 server_rssi_mdbm, server_recv_ns
    """
    if len(data) < HEADER_SIZE:
        return None
    magic, ptype, flags, session_id, seq, send_time_ns, rssi, recv_ns = \
        _HEADER.unpack_from(data, 0)
    if magic != MAGIC:
        return None
    return {
        "ptype": ptype,
        "flags": flags,
        "session_id": session_id,
        "seq": seq,
        "send_time_ns": send_time_ns,
        "server_rssi_mdbm": rssi,
        "server_recv_ns": recv_ns,
    }


def stamp_server_rssi(data, rssi_mdbm, server_recv_ns=0):
    """受信済みパケットに受信側 RSSI (と受信時刻) を上書きしてエコー用 bytes を返す。

    ヘッダ内の該当フィールドだけを差し替え、パディングはそのまま流用する。
    """
    buf = bytearray(data)
    # server_rssi_mdbm(i) は offset 24、server_recv_ns(Q) は offset 28
    struct.pack_into("!i", buf, 24, int(rssi_mdbm))
    struct.pack_into("!Q", buf, 28, server_recv_ns & 0xFFFFFFFFFFFFFFFF)
    return bytes(buf)
