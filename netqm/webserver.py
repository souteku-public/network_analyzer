"""ローカル Web ダッシュボード (HTTP + Server-Sent Events)。

標準ライブラリのみ。バニラ JS + Canvas のフロントを配信し、SSE で毎秒の
測定値をリアルタイム配信する。同じアプリで受信拠点 / 送信拠点の両方を操作できる。
"""

import json
import os
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import csvlog
from . import protocol
from . import __version__
from .receiver import Receiver
from .sender import Sender

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class AppState:
    def __init__(self):
        self.lock = threading.Lock()
        self.receiver = None
        self.sender = None
        self.subscribers = []  # list[queue.Queue]
        self._rx_agg_stop = None
        self._rx_agg_thread = None

    # --- SSE 配信 ---
    def subscribe(self):
        q = queue.Queue(maxsize=200)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def broadcast(self, event):
        data = json.dumps(event, ensure_ascii=False)
        with self.lock:
            subs = list(self.subscribers)
        for q in subs:
            try:
                q.put_nowait(data)
            except queue.Full:
                pass

    # --- 受信拠点 ---
    def start_receiver(self, port):
        with self.lock:
            if self.receiver and self.receiver.running:
                return
            self.receiver = Receiver(port=int(port))
            self.receiver.start()
            self._rx_agg_stop = threading.Event()
            self._rx_agg_thread = threading.Thread(
                target=self._rx_agg_loop, daemon=True)
            self._rx_agg_thread.start()
            st = self.receiver.status()
        self.broadcast(dict(st, type="rx_state"))

    def _rx_agg_loop(self):
        stop = self._rx_agg_stop
        last = time.monotonic()
        while not stop.is_set():
            if stop.wait(1.0):
                break
            now = time.monotonic()
            interval = now - last
            last = now
            rx = self.receiver
            if rx is None or not rx.running:
                break
            s = rx.sample(interval)
            s["type"] = "rx"
            s["timestamp"] = time.strftime("%H:%M:%S")
            self.broadcast(s)

    def stop_receiver(self):
        with self.lock:
            if self._rx_agg_stop:
                self._rx_agg_stop.set()
            if self.receiver:
                self.receiver.stop()
        self.broadcast({"type": "rx_state", "running": False})

    # --- 送信拠点 ---
    def start_sender(self, config):
        with self.lock:
            if self.sender and self.sender.running:
                raise RuntimeError("既に測定中です")
            self.sender = Sender()
        self.sender.start(
            config,
            on_row=lambda row: self.broadcast(dict(row, type="metrics")),
            on_state=lambda st: self.broadcast(dict(st, type="tx_state")),
        )
        self.broadcast({"type": "tx_state", "running": True,
                        "config": config})

    def stop_sender(self):
        with self.lock:
            s = self.sender
        if s:
            s.stop()
        # 既に計測が終わっていても UI が確実に更新されるよう明示的に通知
        self.broadcast({"type": "tx_state", "running": False})

    def status(self):
        with self.lock:
            rx = self.receiver.status() if self.receiver else {"running": False}
            tx = self.sender.status() if self.sender else {"running": False}
        return {"receiver": rx, "sender": tx,
                "version": __version__,
                "proto": protocol.MAGIC.decode("ascii", "replace")}


STATE = AppState()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass  # 静かに

    # ---- helpers ----
    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, content_type):
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError:
            self._send_json({"error": "not found"}, 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # ---- GET ----
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/" or path == "/index.html":
            self._send_file(os.path.join(STATIC_DIR, "index.html"),
                            "text/html; charset=utf-8")
        elif path == "/app.js":
            self._send_file(os.path.join(STATIC_DIR, "app.js"),
                            "application/javascript; charset=utf-8")
        elif path == "/style.css":
            self._send_file(os.path.join(STATIC_DIR, "style.css"),
                            "text/css; charset=utf-8")
        elif path == "/api/status":
            self._send_json(STATE.status())
        elif path == "/api/logs":
            self._send_json({"logs": csvlog.list_logs()})
        elif path == "/api/logs/download":
            self._download_csv()
        elif path == "/api/stream":
            self._stream()
        elif path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self._send_json({"error": "not found"}, 404)

    def _download_csv(self):
        from urllib.parse import parse_qs, urlparse
        qs = parse_qs(urlparse(self.path).query)
        name = (qs.get("name") or [""])[0]
        # ディレクトリトラバーサル防止
        if not name or "/" in name or "\\" in name or not name.endswith(".csv"):
            self._send_json({"error": "bad name"}, 400)
            return
        path = os.path.join(csvlog.LOG_DIR, name)
        if not os.path.isfile(path):
            self._send_json({"error": "not found"}, 404)
            return
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition",
                         'attachment; filename="%s"' % name)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _stream(self):
        q = STATE.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            # 初期状態を送る
            init = json.dumps(dict(STATE.status(), type="status"),
                              ensure_ascii=False)
            self.wfile.write(("data: %s\n\n" % init).encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    data = q.get(timeout=15)
                    self.wfile.write(("data: %s\n\n" % data).encode("utf-8"))
                except queue.Empty:
                    # keep-alive コメント
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            STATE.unsubscribe(q)

    # ---- POST ----
    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            if path == "/api/receiver/start":
                body = self._read_body()
                STATE.start_receiver(body.get("port", 5201))
                self._send_json({"ok": True, "status": STATE.status()})
            elif path == "/api/receiver/stop":
                STATE.stop_receiver()
                self._send_json({"ok": True})
            elif path == "/api/sender/start":
                body = self._read_body()
                if not body.get("host"):
                    self._send_json({"ok": False,
                                     "error": "宛先IPを入力してください"}, 400)
                    return
                STATE.start_sender(body)
                self._send_json({"ok": True})
            elif path == "/api/sender/stop":
                STATE.stop_sender()
                self._send_json({"ok": True})
            else:
                self._send_json({"error": "not found"}, 404)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, 400)


def serve(host="0.0.0.0", port=8080):
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd
