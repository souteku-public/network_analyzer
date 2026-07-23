"""1 秒解像度の測定結果を CSV ファイルへ保存する。

1 行 = 1 秒ウィンドウ。ヘッダは日本語併記でそのまま Excel 等で開ける。
"""

import csv
import os
import time

LOG_DIR = os.environ.get(
    "NETQM_LOG_DIR",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "logs"),
)

FIELDS = [
    ("elapsed_s", "経過秒"),
    ("timestamp", "時刻"),
    ("direction", "方向"),
    ("throughput_mbps", "スループットMbps"),
    ("target_mbps", "目標Mbps"),
    ("loss_pct", "損失率%"),
    ("jitter_ms", "ジッタms"),
    ("rtt_avg_ms", "RTT平均ms"),
    ("rtt_min_ms", "RTT最小ms"),
    ("rtt_max_ms", "RTT最大ms"),
    ("rtt_jitter_ms", "RTTジッタms"),
    ("sent_pkts", "送信パケット"),
    ("recv_pkts", "受信パケット"),
    ("rssi_local_dbm", "自RSSI_dBm"),
    ("rssi_remote_dbm", "相手RSSI_dBm"),
    ("verdict", "判定"),
]


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return "%.3f" % v
    return v


class CsvLogger:
    def __init__(self, note="", direction=""):
        os.makedirs(LOG_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        safe_note = "".join(c for c in note if c.isalnum() or c in "-_")[:32]
        dtag = ("_" + direction.lower()) if direction else ""
        name = "measure_%s%s%s.csv" % (
            stamp, dtag, ("_" + safe_note) if safe_note else "")
        self.path = os.path.join(LOG_DIR, name)
        self.name = name
        self._f = open(self.path, "w", newline="", encoding="utf-8-sig")
        self._w = csv.writer(self._f)
        # 日本語ヘッダ行 + 機械可読キー行の2段
        self._w.writerow([jp for _, jp in FIELDS])
        self._w.writerow([key for key, _ in FIELDS])
        self._f.flush()

    def write_row(self, row):
        self._w.writerow([_fmt(row.get(key)) for key, _ in FIELDS])
        self._f.flush()

    def close(self):
        try:
            self._f.close()
        except Exception:
            pass


def list_logs():
    """logs/ 内の CSV を新しい順に列挙。"""
    if not os.path.isdir(LOG_DIR):
        return []
    out = []
    for fn in os.listdir(LOG_DIR):
        if not fn.endswith(".csv"):
            continue
        p = os.path.join(LOG_DIR, fn)
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append({"name": fn, "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out
