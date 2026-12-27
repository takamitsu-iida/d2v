"""エディタのプレビュー (d2v.diagram.preview・d2v.diagram.serve) のテスト。Graphviz・LLM・FastAPI は要らない。"""

from __future__ import annotations

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import re

import yaml

from d2v.diagram import load_notation, preview, serve

ROOT = Path(__file__).resolve().parent.parent
NPATH = ROOT / "tests" / "fixtures" / "notation.yaml"
NOTATION = load_notation(NPATH)
EX = ROOT / "yang" / "examples"


def _text(name: str) -> str:
    return (EX / name).read_text(encoding="utf-8")


def _line(text: str, needle: str) -> int:
    for i, ln in enumerate(text.splitlines(), 1):
        if needle in ln:
            return i
    raise AssertionError(needle)


def test_resolve_by_cursor():
    t = _text("sample_enterprise_sites.yaml")
    sp, lines = preview.spans(t)
    assert lines["device"]["hq-rt-01"] and lines["site"]["HQ"] and lines["circuit"]["vpn-hq"] and lines["site-type"]
    assert preview.resolve(t, lines["device"]["hq-rt-01"])["view"] == "device"
    r = preview.resolve(t, lines["site"]["HQ"] + 1)
    assert (r["view"], r["site"]) == ("site", "HQ")
    assert preview.resolve(t, lines["site-type"]["headquarters"])["view"] == "concept"
    assert preview.resolve(t, lines["circuit"]["vpn-hq"])["view"] == "wide"
    assert preview.resolve(t, 1)["view"] is None                          # 決めない (前の図のまま)
    # 接続の中: 両端を focus に、1 つ目の端の周り
    ln = _line(t, "physical-connection:") + 2
    r = preview.resolve(t, ln)
    assert r["context"] == "connection" and len(r["focus"]) == 2 and r["device"] == r["focus"][0]


def test_layer_from_section():
    t = _text("sample_campus_cisco.yaml")
    sp, _ = preview.spans(t)
    ctx = {s["context"]: s for s in sp}
    assert ctx["layer2-layer"]["layer"] == "l2" and ctx["layer3-interface-config"]["layer"] == "l3"
    r = preview.preview(t, ctx["layer3-interface-config"]["start"], notation=NOTATION)
    assert r["view"] == "device" and r["layer"] == "l3" and r["svg"] and "data-host" in r["svg"]


def test_preview_views_and_lines():
    t = _text("sample_enterprise_sites.yaml")
    _, lines = preview.spans(t)
    for ln, view in ((lines["device"]["hq-core-01"], "device"), (lines["site"]["HQ"], "site"),
                     (lines["site-type"]["headquarters"], "concept"), (lines["circuit"]["vpn-hq"], "wide")):
        r = preview.preview(t, ln, notation=NOTATION)
        assert r["view"] == view and r["svg"], (view, r["message"])
        assert r["lines"]["device"]["hq-core-01"] == lines["device"]["hq-core-01"]
        assert r["spans"] and "l2" in r["layers"]
    r = preview.preview(t, lines["device"]["hq-core-01"], notation=NOTATION, view="site", site="HQ")   # 固定した図
    assert r["view"] == "site" and r["site"] == "HQ"


def test_template_sites_need_expanded_model():
    """型紙の拠点は展開したモデルを渡さないと機器が無い (展開は使う側。configbrain の cb model expand --json)。"""
    t = _text("sample_enterprise_typed.yaml")
    _, lines = preview.spans(t)
    r = preview.preview(t, lines["site"]["S001"], notation=NOTATION)
    assert r["svg"] is None and "S001" in r["message"] and "expandCommand" in r["message"]
    m = yaml.safe_load(t)
    m["network-model"].setdefault("physical-layer", {}).setdefault("device", []).append(
        {"device-id": "s001-sw-01", "device-type": "switch", "location": {"site-id": "S001"}})
    r = preview.preview(t, lines["site"]["S001"], notation=NOTATION, model=m)
    assert r["svg"] and r["device_site"]["s001-sw-01"] == "S001"


def test_broken_yaml_keeps_previous():
    r = preview.preview("network-model:\n  physical-layer: [\n", 2, notation=NOTATION)
    assert r["svg"] is None and r["message"]


def test_server_roundtrip():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), serve.make_handler(str(NPATH)))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        port = srv.server_address[1]
        t = _text("sample_campus_cisco.yaml")
        body = json.dumps({"yaml_text": t, "line": _line(t, "device-id:")}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/diagram/preview", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            out = json.loads(r.read())
        assert out["view"] == "device" and out["svg"]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as r:
            assert json.loads(r.read())["ok"]
    finally:
        srv.shutdown()
    code, out = serve.handle({"yaml_text": "x"}, None)
    assert code == 400 and "notation" in out["message"]


def test_focus_hops_and_connection():
    """フォーカスプレビュー: カーソルの機器から hops 本の線でたどれる相手まで。接続の中なら両端。Graphviz なし。"""
    t = (EX / "sample_campus_cisco.yaml").read_text(encoding="utf-8")
    _, lines = preview.spans(t)
    ln = lines["device"]["floor1-sw01"]
    hosts = {}
    for h in (0, 1, 2):
        r = preview.focus(t, ln, notation=NOTATION, hops=h)
        assert r["focus"] == ["floor1-sw01"] and r["context"] == "device" and r["hops"] == h, r["message"]
        hosts[h] = set(re.findall(r'data-host="([^"]+)"', r["svg"]))
    assert hosts[0] == {"floor1-sw01"}
    assert hosts[0] < hosts[1] < hosts[2] and "core-sw01" in hosts[1]
    # 接続の中 → 両端
    cl = next(i for i, x in enumerate(t.splitlines(), 1) if "connection-id" in x)
    r = preview.focus(t, cl, notation=NOTATION)
    assert len(r["focus"]) == 2 and r["context"] == "connection" and r["svg"]
    # 機器の外・知らない機器
    assert preview.focus(t, 1, notation=NOTATION)["message"]
    r = preview.focus(t, None, notation=NOTATION, focus_ids=["no-such"])
    assert r["not_found"] == ["no-such"] and r["svg"] is None
    # 軽いサーバーの /api/focus/preview と同じ処理
    code, body = serve.handle({"yaml_text": t, "line": ln, "hops": 2}, str(NPATH), "focus")
    assert code == 200 and set(re.findall(r'data-host="([^"]+)"', body["svg"])) == hosts[2]
    assert serve.handle({"yaml_text": t, "hops": "x"}, str(NPATH), "focus")[0] == 400


def test_serve_port0_health_and_exit_on_stdin_close():
    """拡張が起動する形: --port 0 で空いているポートを 1 行目に出し、/api/health にコードの印、標準入力が閉じたら止まる。"""
    import json as _json
    import subprocess
    import sys
    import urllib.request

    p = subprocess.Popen([sys.executable, "-m", "d2v.diagram.serve", "--port", "0", "--exit-on-stdin-close"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        m = re.search(r"http://127\.0\.0\.1:(\d+)/", p.stdout.readline())
        assert m
        h = _json.loads(urllib.request.urlopen(f"http://127.0.0.1:{m.group(1)}/api/health", timeout=5).read())
        assert h["ok"] and h["code"] and h["code"] == h["code_now"]
        p.stdin.close()
        assert p.wait(timeout=5) == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_server_routing_overrides_notation():
    """サーバーの --routing は、規約を書き換えずに線の引き方を決める (エディタで直交の配線を試す)。"""
    t = (ROOT / "examples" / "sample_topology_medium.yaml").read_text(encoding="utf-8")
    ln = next(i for i, s in enumerate(t.splitlines(), 1) if 'device-id: "srv-dist-01"' in s)
    req = {"yaml_text": t, "line": ln, "view": "site"}
    a = serve.handle(req, str(NPATH))[1]
    b = serve.handle(req, str(NPATH), "diagram", "ortho")[1]
    assert 'class="port"' not in a["svg"] and 'class="port"' in b["svg"]
    assert serve.handle(req, str(NPATH), "diagram", "straight")[1]["svg"] == a["svg"]
    f = serve.handle({"yaml_text": t, "line": ln, "hops": 1}, str(NPATH), "focus", "ortho")[1]
    assert 'class="port"' in f["svg"]


def test_request_routing_overrides_server_and_notation():
    """要求の routing (エディタのパネルで選んだ線の引き方) は、サーバーの --routing と規約より優先する。"""
    t = (ROOT / "examples" / "sample_topology_medium.yaml").read_text(encoding="utf-8")
    ln = next(i for i, s in enumerate(t.splitlines(), 1) if 'device-id: "srv-dist-01"' in s)
    req = {"yaml_text": t, "line": ln, "view": "site"}
    straight = serve.handle(req, str(NPATH))[1]["svg"]
    ortho = serve.handle({**req, "routing": "ortho"}, str(NPATH))[1]["svg"]
    assert 'class="port"' in ortho and 'class="port"' not in straight
    assert serve.handle({**req, "routing": "straight"}, str(NPATH), "diagram", "ortho")[1]["svg"] == straight
    assert serve.handle({**req, "routing": ""}, str(NPATH), "diagram", "ortho")[1]["svg"] == ortho   # 空はサーバーのまま
    assert serve.handle({**req, "routing": "auto"}, str(NPATH))[1]["svg"] == ortho                  # 機器が少ないので直交
    f = serve.handle({"yaml_text": t, "line": ln, "hops": 1, "routing": "ortho"}, str(NPATH), "focus")[1]
    assert 'class="port"' in f["svg"]
    code, body = serve.handle({**req, "routing": "curvy"}, str(NPATH))
    assert code == 400 and "routing" in body["message"]
