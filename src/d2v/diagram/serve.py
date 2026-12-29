"""プレビューの軽いサーバー (エディタの拡張 editor/ から使う)。依存は PyYAML だけ (LLM・Graphviz・FastAPI は要らない)。

    python -m d2v.diagram.serve --notation <notation.yaml> [--port 8001] [--routing straight|ortho|auto]

    POST /api/diagram/preview  {"yaml_text", "line", "model"?, "view"?, "device"?, "site"?, "layer"?, "overlay_id"?, "notation"?, "routing"?}
    POST /api/focus/preview    {"yaml_text", "line"?, "focus"?, "hops"?, "model"?, "notation"?, "routing"?} (フォーカスプレビュー)
                               → preview.preview の結果 (JSON)
    GET  /api/health           → {"ok": true, "notation": …, "code": 起動したときのコードの印, "code_now": 今の印}

127.0.0.1 だけで待ち受ける。notation は要求ごとに渡してもよい (ファイルの更新時刻で読み直す)。
線の引き方は、要求の routing (straight・ortho・auto)、サーバーの --routing、規約の layout.routing の順に優先する
(エディタの拡張は、パネルで選んだ値を要求に載せる)。
--port 0 は空いているポートを選ぶ。起動したら 1 行目に「d2v のプレビュー: http://127.0.0.1:<ポート>/」を出す
(エディタの拡張はこの行でポートを知る)。code と code_now が違えば、起動した後に d2v のコードが変わっている
(拡張は自分で起動したサーバーなら起動し直す)。
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import d2v
from d2v.diagram import load_notation, preview


def code_stamp() -> str:
    """d2v のコード (*.py) の更新時刻と大きさから作る印。コードが変われば変わる。"""
    root = Path(d2v.__file__).resolve().parent
    h = 0
    n = 0
    for f in sorted(root.rglob("*.py")):
        try:
            st = f.stat()
        except OSError:
            continue
        h = (h * 1_000_003 + st.st_mtime_ns + st.st_size * 7 + zlib.crc32(f.name.encode())) % (1 << 61)
        n += 1
    return f"{n}-{h:x}"


CODE = code_stamp()
ROUTINGS = ("straight", "ortho", "auto")

_CACHE: dict[str, tuple[float, dict]] = {}
MAX_BODY = 16 * 1024 * 1024


def notation_at(path: str) -> dict:
    p = Path(path).expanduser()
    mt = p.stat().st_mtime
    hit = _CACHE.get(str(p))
    if hit and hit[0] == mt:
        return hit[1]
    n = load_notation(p)
    _CACHE[str(p)] = (mt, n)
    return n


def handle(req: dict, default_notation: str | None, kind: str = "diagram", routing: str | None = None) -> tuple[int, dict]:
    """要求を処理する (サーバーなしで試験できるように分けた)。kind は diagram か focus。
    線の引き方は、要求の routing、引数の routing (サーバーの --routing)、規約の layout.routing の順に優先する。"""
    want = req.get("routing")
    if want:
        if want not in ROUTINGS:
            return 400, {"message": f"routing は {'・'.join(ROUTINGS)} のどれか: {want}"}
        routing = str(want)
    npath = req.get("notation") or default_notation
    if not npath:
        return 400, {"message": "表記の規約 (notation.yaml) がありません。VS Code なら設定 d2v.notationPath に書く (サーバーの --notation か要求の notation でもよい)"}
    try:
        notation = notation_at(npath)
    except (OSError, ValueError) as e:
        return 400, {"message": f"表記の規約を読めません: {e}"}
    if routing:
        notation = {**notation, "layout": {**(notation.get("layout") or {}), "routing": routing}}
    text = req.get("yaml_text")
    if not isinstance(text, str):
        return 400, {"message": "yaml_text がありません"}
    line = req.get("line")
    model = req.get("model") if isinstance(req.get("model"), dict) else None
    if kind == "focus":
        try:
            hops = int(req.get("hops", 1))
        except (TypeError, ValueError):
            return 400, {"message": "hops は整数"}
        fids = [str(x) for x in (req.get("focus") or []) if x]
        return 200, preview.focus(text, int(line) if line else None, notation=notation, hops=hops,
                                  focus_ids=fids or None, model=model)
    return 200, preview.preview(text, int(line) if line else None, notation=notation, model=model,
                                view=req.get("view") or None, device=req.get("device") or None,
                                site=req.get("site") or None, layer=req.get("layer"),
                                overlay_id=req.get("overlay_id") or None)


def make_handler(default_notation: str | None, routing: str | None = None):
    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/health":
                self._send(200, {"ok": True, "notation": default_notation, "routing": routing, "code": CODE, "code_now": code_stamp()})
            else:
                self._send(404, {"message": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            kind = {"/api/diagram/preview": "diagram", "/api/focus/preview": "focus"}.get(self.path)
            if kind is None:
                self._send(404, {"message": f"not found: {self.path}"})
                return
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                self._send(413 if n > MAX_BODY else 400, {"message": "本文の大きさ"})
                return
            try:
                req = json.loads(self.rfile.read(n))
            except json.JSONDecodeError:
                self._send(400, {"message": "JSON ではありません"})
                return
            code, body = handle(req if isinstance(req, dict) else {}, default_notation, kind, routing)
            self._send(code, body)

        def log_message(self, fmt: str, *args) -> None:  # 編集のたびに出るので黙る
            pass

    return H


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m d2v.diagram.serve", description="構成図のプレビューの軽いサーバー")
    ap.add_argument("--notation", help="表記の規約 (notation.yaml)。要求ごとに渡すなら省ける")
    ap.add_argument("--port", type=int, default=8001, help="待ち受けるポート。0 なら空いているポート")
    ap.add_argument("--routing", choices=list(ROUTINGS),
                    help="線の引き方。規約の layout.routing より優先する (省くと規約のまま)。要求の routing があればそちら")
    ap.add_argument("--exit-on-stdin-close", action="store_true",
                    help="標準入力が閉じたら止まる (起動したエディタの拡張が落ちてもサーバーを残さない)")
    a = ap.parse_args(argv)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.notation, a.routing))
    if a.exit_on_stdin_close:
        def watch() -> None:
            try:
                while sys.stdin.buffer.read(4096):
                    pass
            except (OSError, ValueError):
                pass
            srv.shutdown()
        threading.Thread(target=watch, daemon=True).start()
    print(f"d2v のプレビュー: http://127.0.0.1:{srv.server_address[1]}/  (止めるには Ctrl+C)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
