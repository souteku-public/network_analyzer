"""エントリポイント: python -m netqm [--host H] [--port P]

ローカル Web ダッシュボードを起動する。ブラウザで表示される URL を開き、
「受信拠点」または「送信拠点」を選んで計測を開始する。
"""

import argparse
import socket

from . import __version__
from . import protocol
from .webserver import serve


def _lan_ip():
    """ダッシュボード URL 表示用に、外向きのローカル IP を推定する。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser(
        prog="netqm",
        description="VPN 拠点間 回線品質測定ツール (ダッシュボード)")
    ap.add_argument("--host", default="0.0.0.0",
                    help="ダッシュボードの待受ホスト (既定 0.0.0.0)")
    ap.add_argument("--port", type=int, default=8080,
                    help="ダッシュボードのポート (既定 8080)")
    args = ap.parse_args()

    httpd = serve(args.host, args.port)
    ip = _lan_ip()
    print("=" * 60)
    print(" netqm v%s (proto %s)  VPN 回線品質測定ダッシュボード"
          % (__version__, protocol.MAGIC.decode("ascii", "replace")))
    print(" ※ 送信・受信の両拠点でこのバージョン/protoが一致している必要があります")
    print("=" * 60)
    print(" ブラウザで以下を開いてください:")
    print("   ローカル:   http://127.0.0.1:%d" % args.port)
    print("   同一LAN内: http://%s:%d" % (ip, args.port))
    print("")
    print(" 受信拠点・送信拠点それぞれの端末でこのアプリを起動し、")
    print(" 画面上部で役割を選んで計測を開始します。")
    print(" 停止するには Ctrl+C。")
    print("=" * 60)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n停止しました。")
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    main()
