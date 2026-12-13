"""エディタのプレビュー (d2v.diagram.preview・d2v.diagram.serve) のテスト。Graphviz・LLM・FastAPI は要らない。"""

from __future__ import annotations

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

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
