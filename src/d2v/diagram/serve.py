"""プレビューの軽いサーバー (エディタの拡張 editor/ から使う)。依存は PyYAML だけ (LLM・Graphviz・FastAPI は要らない)。

    python -m d2v.diagram.serve --notation <notation.yaml> [--port 8001]

    POST /api/diagram/preview  {"yaml_text", "line", "model"?, "view"?, "device"?, "site"?, "layer"?, "notation"?}
                               → preview.preview の結果 (JSON)
    GET  /api/health           → {"ok": true, "notation": …}

127.0.0.1 だけで待ち受ける。notation は要求ごとに渡してもよい (ファイルの更新時刻で読み直す)。
"""
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from d2v.diagram import load_notation, preview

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


def handle(req: dict, default_notation: str | None) -> tuple[int, dict]:
    """要求を処理する (サーバーなしで試験できるように分けた)。"""
    npath = req.get("notation") or default_notation
    if not npath:
        return 400, {"message": "表記の規約 (notation.yaml) がありません。--notation か要求の notation で渡す"}
    try:
        notation = notation_at(npath)
    except (OSError, ValueError) as e:
        return 400, {"message": f"表記の規約を読めません: {e}"}
    text = req.get("yaml_text")
    if not isinstance(text, str):
        return 400, {"message": "yaml_text がありません"}
    line = req.get("line")
    model = req.get("model") if isinstance(req.get("model"), dict) else None
    return 200, preview.preview(text, int(line) if line else None, notation=notation, model=model,
                                view=req.get("view") or None, device=req.get("device") or None,
                                site=req.get("site") or None, layer=req.get("layer"))


def make_handler(default_notation: str | None):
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
                self._send(200, {"ok": True, "notation": default_notation})
            else:
                self._send(404, {"message": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/api/diagram/preview":
                self._send(404, {"message": "not found"})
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
            code, body = handle(req if isinstance(req, dict) else {}, default_notation)
            self._send(code, body)

        def log_message(self, fmt: str, *args) -> None:  # 編集のたびに出るので黙る
            pass

    return H


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m d2v.diagram.serve", description="構成図のプレビューの軽いサーバー")
    ap.add_argument("--notation", help="表記の規約 (notation.yaml)。要求ごとに渡すなら省ける")
    ap.add_argument("--port", type=int, default=8001)
    a = ap.parse_args(argv)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.notation))
    print(f"d2v のプレビュー: http://127.0.0.1:{a.port}/  (止めるには Ctrl+C)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
