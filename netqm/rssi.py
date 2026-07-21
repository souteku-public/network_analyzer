"""ローカル無線インターフェースの RSSI (dBm) を読む。

対応:
  - Linux: /proc/net/wireless (level 列) → 失敗時 `iw dev <dev> link`
  - macOS: airport -I
取得できない環境 (有線のみ等) では None を返す。値は dBm(float)。

内部では milli-dBm(int) に変換してパケットに載せるため、mdbm 変換ヘルパも提供。
"""

import os
import re
import shutil
import subprocess

from .protocol import RSSI_NA


def _read_proc_net_wireless():
    path = "/proc/net/wireless"
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r") as f:
            lines = f.readlines()
    except OSError:
        return None
    # 先頭 2 行はヘッダ。以降 "wlan0: 0000  70.  -40.  -256 ..." の形式。
    best = None
    for line in lines[2:]:
        parts = line.split()
        if len(parts) < 4 or not parts[0].endswith(":"):
            continue
        level = parts[3].rstrip(".")  # 3列目 = level (dBm)
        try:
            val = float(level)
        except ValueError:
            continue
        # 最も強い (0 に近い) 値を採用
        if best is None or val > best:
            best = val
    return best


def _read_iw():
    iw = shutil.which("iw")
    if not iw:
        return None
    # まず無線デバイス名を拾う
    dev = None
    try:
        out = subprocess.run([iw, "dev"], capture_output=True, text=True,
                             timeout=2).stdout
        m = re.search(r"Interface\s+(\S+)", out)
        if m:
            dev = m.group(1)
    except (subprocess.SubprocessError, OSError):
        return None
    if not dev:
        return None
    try:
        out = subprocess.run([iw, "dev", dev, "link"], capture_output=True,
                             text=True, timeout=2).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    m = re.search(r"signal:\s*(-?\d+)\s*dBm", out)
    if m:
        return float(m.group(1))
    return None


def _read_macos_airport():
    airport = ("/System/Library/PrivateFrameworks/Apple80211.framework/"
               "Versions/Current/Resources/airport")
    if not os.path.exists(airport):
        return None
    try:
        out = subprocess.run([airport, "-I"], capture_output=True, text=True,
                             timeout=2).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    m = re.search(r"agrCtlRSSI:\s*(-?\d+)", out)
    if m:
        return float(m.group(1))
    return None


def read_rssi_dbm():
    """RSSI を dBm(float) で返す。取得不可なら None。"""
    for reader in (_read_proc_net_wireless, _read_iw, _read_macos_airport):
        try:
            val = reader()
        except Exception:
            val = None
        if val is not None:
            return val
    return None


def dbm_to_mdbm(dbm):
    """dBm(float or None) を milli-dBm(int) へ。None は RSSI_NA。"""
    if dbm is None:
        return RSSI_NA
    return int(round(dbm * 1000.0))


def mdbm_to_dbm(mdbm):
    """milli-dBm(int) を dBm(float or None) へ。RSSI_NA は None。"""
    if mdbm == RSSI_NA:
        return None
    return mdbm / 1000.0
