"""送信側で往復パケットから RTT / ジッタ / 損失 / スループットを集計する。

ジッタは RFC 3550 の推定式 (J += (|D| - J)/16) を RTT 差分に適用したもの。
1 秒ごとに sample() を呼び、ウィンドウ集計を取り出す。ジッタ推定と累積値は
ウィンドウをまたいで保持する。スレッドセーフ。
"""

import threading


class MetricsAccumulator:
    def __init__(self):
        self._lock = threading.Lock()
        # ウィンドウ内カウンタ
        self._win_sent_pkts = 0
        self._win_sent_bytes = 0
        self._win_recv_pkts = 0
        self._win_recv_bytes = 0
        self._rtt_sum = 0.0
        self._rtt_min = None
        self._rtt_max = None
        self._rtt_count = 0
        # ウィンドウをまたいで保持
        self._jitter_ms = 0.0
        self._prev_rtt_s = None
        self._last_server_rssi = None
        # 累積 (サマリ用)
        self.total_sent = 0
        self.total_recv = 0
        self.total_sent_bytes = 0
        self.total_recv_bytes = 0

    def on_send(self, nbytes):
        with self._lock:
            self._win_sent_pkts += 1
            self._win_sent_bytes += nbytes
            self.total_sent += 1
            self.total_sent_bytes += nbytes

    def on_ack(self, rtt_s, nbytes, server_rssi_dbm):
        with self._lock:
            self._win_recv_pkts += 1
            self._win_recv_bytes += nbytes
            self.total_recv += 1
            self.total_recv_bytes += nbytes
            # RTT 統計
            self._rtt_sum += rtt_s
            self._rtt_count += 1
            if self._rtt_min is None or rtt_s < self._rtt_min:
                self._rtt_min = rtt_s
            if self._rtt_max is None or rtt_s > self._rtt_max:
                self._rtt_max = rtt_s
            # ジッタ (RFC3550, RTT 差分ベース)
            if self._prev_rtt_s is not None:
                d = abs(rtt_s - self._prev_rtt_s)
                self._jitter_ms += (d * 1000.0 - self._jitter_ms) / 16.0
            self._prev_rtt_s = rtt_s
            if server_rssi_dbm is not None:
                self._last_server_rssi = server_rssi_dbm

    def sample(self, interval):
        """ウィンドウ集計を返し、ウィンドウ内カウンタをリセットする。"""
        interval = max(interval, 1e-6)
        with self._lock:
            sent = self._win_sent_pkts
            recv = self._win_recv_pkts
            recv_bytes = self._win_recv_bytes
            sent_bytes = self._win_sent_bytes
            rtt_avg = (self._rtt_sum / self._rtt_count
                       if self._rtt_count else None)
            rtt_min = self._rtt_min
            rtt_max = self._rtt_max
            jitter_ms = self._jitter_ms
            server_rssi = self._last_server_rssi
            # loss%: このウィンドウで送った数に対する未達の割合 (近似)
            if sent > 0:
                loss = max(0.0, min(100.0, (sent - recv) / sent * 100.0))
            else:
                loss = 0.0
            # リセット
            self._win_sent_pkts = 0
            self._win_sent_bytes = 0
            self._win_recv_pkts = 0
            self._win_recv_bytes = 0
            self._rtt_sum = 0.0
            self._rtt_min = None
            self._rtt_max = None
            self._rtt_count = 0

        return {
            "sent_pkts": sent,
            "recv_pkts": recv,
            "send_mbps": sent_bytes * 8.0 / 1e6 / interval,
            "recv_mbps": recv_bytes * 8.0 / 1e6 / interval,
            "rtt_avg_ms": rtt_avg * 1000.0 if rtt_avg is not None else None,
            "rtt_min_ms": rtt_min * 1000.0 if rtt_min is not None else None,
            "rtt_max_ms": rtt_max * 1000.0 if rtt_max is not None else None,
            "jitter_ms": jitter_ms,
            "loss_pct": loss,
            "server_rssi_dbm": server_rssi,
        }

    def summary(self):
        with self._lock:
            total_sent = self.total_sent
            total_recv = self.total_recv
        loss = 0.0
        if total_sent > 0:
            loss = max(0.0, min(100.0,
                                (total_sent - total_recv) / total_sent * 100.0))
        return {
            "total_sent": total_sent,
            "total_recv": total_recv,
            "overall_loss_pct": loss,
        }


class OneWayMeter:
    """片方向に到着するストリームを計測する (UL は受信側、DL は送信側で使用)。

    - スループット: 窓内の受信バイト
    - 損失: シーケンス番号の進み (期待) に対する受信数の不足 (RTP 方式)
    - ジッタ: RFC 3550 の到着間隔ジッタ。送信タイムスタンプ (相手時計) と
      到着時刻 (自時計) の差 transit の連続差分を使うため、時刻同期は不要
      (一定オフセットは差分で相殺される)。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._win_pkts = 0
        self._win_bytes = 0
        self._first_seq = None
        self._max_seq = None
        self._prev_max_seq = None
        self._jitter_ns = 0.0
        self._prev_transit = None
        self.total_pkts = 0
        self.total_bytes = 0

    def on_packet(self, seq, t_send_ns, nbytes, arrival_ns):
        with self._lock:
            self._win_pkts += 1
            self._win_bytes += nbytes
            self.total_pkts += 1
            self.total_bytes += nbytes
            if self._first_seq is None:
                self._first_seq = seq
                self._prev_max_seq = seq - 1
            if self._max_seq is None or seq > self._max_seq:
                self._max_seq = seq
            transit = arrival_ns - t_send_ns
            if self._prev_transit is not None:
                d = abs(transit - self._prev_transit)
                self._jitter_ns += (d - self._jitter_ns) / 16.0
            self._prev_transit = transit

    def sample(self, interval):
        interval = max(interval, 1e-6)
        with self._lock:
            pkts = self._win_pkts
            nbytes = self._win_bytes
            if self._max_seq is not None and self._prev_max_seq is not None:
                expected = self._max_seq - self._prev_max_seq
            else:
                expected = pkts
            if expected < pkts:      # 順序逆転などの保護
                expected = pkts
            loss = 0.0
            if expected > 0:
                loss = max(0.0, min(100.0, (expected - pkts) / expected * 100.0))
            self._prev_max_seq = self._max_seq
            jitter_ms = self._jitter_ns / 1e6
            self._win_pkts = 0
            self._win_bytes = 0
        return {
            "pkts": pkts,
            "bytes": nbytes,
            "mbps": nbytes * 8.0 / 1e6 / interval,
            "loss_pct": loss,
            "jitter_ms": jitter_ms,
        }


class RttTracker:
    """RTT (往復遅延) の窓集計。min/avg/max と RTT ジッタ (RFC3550)。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._sum = 0.0
        self._min = None
        self._max = None
        self._count = 0
        self._jitter_ms = 0.0
        self._prev = None
        self.last_ms = None

    def on_rtt(self, rtt_s):
        with self._lock:
            self._sum += rtt_s
            self._count += 1
            if self._min is None or rtt_s < self._min:
                self._min = rtt_s
            if self._max is None or rtt_s > self._max:
                self._max = rtt_s
            if self._prev is not None:
                d = abs(rtt_s - self._prev)
                self._jitter_ms += (d * 1000.0 - self._jitter_ms) / 16.0
            self._prev = rtt_s
            self.last_ms = rtt_s * 1000.0

    def sample(self):
        with self._lock:
            avg = (self._sum / self._count) if self._count else None
            mn, mx = self._min, self._max
            jit = self._jitter_ms
            self._sum = 0.0
            self._min = None
            self._max = None
            self._count = 0
        return {
            "rtt_avg_ms": avg * 1000.0 if avg is not None else None,
            "rtt_min_ms": mn * 1000.0 if mn is not None else None,
            "rtt_max_ms": mx * 1000.0 if mx is not None else None,
            "rtt_jitter_ms": jit,
        }
