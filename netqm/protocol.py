"""測定プロトコル v2 — 往復 / 上り(UL) / 下り(DL) の各測定に対応。

送信側 (sender) が常に発信を始めるため、CGNAT 配下 (LEO 側) でも折り返しが通る。

パケット種別 (ptype):
  PROBE    往復測定データ。受信側がそのままエコー返送 (サイズ維持)。
  UL       上り負荷データ (送信→受信)。受信側が片方向に計測 (エコーしない)。
  DL_REQ   下りテストの要求/キープアライブ (送信→受信, 極小)。a1=目標bps, a2=サイズ。
  DL       下り負荷データ (受信→送信)。送信側が片方向に計測。
  STAT     受信側→送信側。UL の 1 窓ぶんの計測結果を報告。
  PING     RTT 測定プローブ (送信→受信, 極小)。
  PONG     PING への応答 (受信→送信)。受信側 RSSI を a4 に載せる。

ヘッダは big-endian 固定長 56 byte。汎用フィールド a1..a4 は ptype ごとに意味が変わる。
残りはパディング (指定サイズまで)。
"""

import struct

MAGIC = b"NQM2"

PTYPE_PROBE = 1
PTYPE_UL = 2
PTYPE_DL_REQ = 3
PTYPE_DL = 4
PTYPE_STAT = 5
PTYPE_PING = 6
PTYPE_PONG = 7

RSSI_NA = 0x7FFFFFFF
_MASK64 = 0xFFFFFFFFFFFFFFFF

# magic, ptype, flags, session_id, seq, t_send_ns, a1, a2, a3, a4(signed)
_H = struct.Struct("!4sBBHQQQQQq")
HEADER_SIZE = _H.size  # 56

# a4 (signed q) の byte offset (エコー時の RSSI 上書き用)
A4_OFFSET = 48

MIN_PACKET_SIZE = HEADER_SIZE
DEFAULT_PACKET_SIZE = 1200
MAX_PACKET_SIZE = 65507


def pack(ptype, session_id, size=HEADER_SIZE, seq=0, t_send_ns=0,
         a1=0, a2=0, a3=0, a4=0, flags=0):
    if size < HEADER_SIZE:
        size = HEADER_SIZE
    hdr = _H.pack(MAGIC, ptype, flags, session_id & 0xFFFF, seq & _MASK64,
                  t_send_ns & _MASK64, a1 & _MASK64, a2 & _MASK64,
                  a3 & _MASK64, int(a4))
    pad = size - HEADER_SIZE
    if pad > 0:
        return hdr + (b"\x00" * pad)
    return hdr


def parse(data):
    if len(data) < HEADER_SIZE:
        return None
    magic, ptype, flags, sid, seq, ts, a1, a2, a3, a4 = _H.unpack_from(data, 0)
    if magic != MAGIC:
        return None
    return {
        "ptype": ptype, "flags": flags, "session_id": sid, "seq": seq,
        "t_send_ns": ts, "a1": a1, "a2": a2, "a3": a3, "a4": a4,
    }


def stamp_a4(buf, value):
    """受信済みバッファの a4 フィールド (signed int64) だけを上書き。"""
    struct.pack_into("!q", buf, A4_OFFSET, int(value))
