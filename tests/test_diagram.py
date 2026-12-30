"""決定論の構成図 (d2v.diagram) のテスト。Graphviz・LLM は要らない。

表記の規約は tests/fixtures/notation.yaml (configbrain2 の docs/diagram/notation.yaml の写し)。
"""

from __future__ import annotations

import re
import copy
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from d2v.diagram import load_notation, render, site_ids, stability

ROOT = Path(__file__).resolve().parent.parent
NOTATION = load_notation(ROOT / "tests" / "fixtures" / "notation.yaml")


def _m(name: str) -> dict:
    for d in (ROOT / "yang" / "examples", ROOT / "examples"):
        if (d / name).exists():
            return yaml.safe_load((d / name).read_text(encoding="utf-8"))
    raise FileNotFoundError(name)


def test_deterministic():
    m = _m("sample_topology_medium.yaml")
    a = render(m, notation=NOTATION)
    b = render(copy.deepcopy(m), notation=NOTATION)
    assert a.svg == b.svg and a.positions == b.positions


def test_tiers_from_role_and_type():
    d = render(_m("sample_campus_cisco.yaml"), notation=NOTATION)
    t = {n.id: n.tier for n in d.graph.nodes.values()}
    assert t["wan-rtr01"] == "edge" and t["core-sw01"] == "core"
    assert t["floor1-sw01"] == "access" and t["dhcp-srv01"] == "endpoint"
    assert d.metrics["guessed"] == 0


def test_tiers_guessed_for_switch_without_role():
    d = render(_m("sample_topology_medium.yaml"), notation=NOTATION)
    n = d.graph.nodes
    assert n["core-sw-01"].tier == "core" and n["core-sw-01"].guessed
    assert n["office-dist-01"].tier == "distribution"
    assert n["office-acc-01"].tier == "access"
    assert n["fw-01"].tier == "security" and not n["fw-01"].guessed
    assert any("推測" in w for w in d.warnings)
    m = d.metrics
    assert m["tier_violations"] == 0 and m["pair_violations"] == 0 and m["overlaps"] == 0


def test_lag_merged():
    d = render(_m("sample_campus_cisco.yaml"), notation=NOTATION)
    lags = [lk for lk in d.graph.links if lk.kind == "lag"]
    assert len(lags) == 1 and lags[0].members == 2 and lags[0].mbps == 20000
    assert 'data-kind="lag"' in d.svg and "×2" in d.svg


def test_pairs_and_circuits():
    m = _m("sample_enterprise_sites.yaml")
    assert site_ids(m)[:2] == ["HQ", "DC1"]
    d = render(m, notation=NOTATION, site="HQ")
    assert ("hq-core-01", "hq-core-02") in d.graph.pairs and ("hq-rt-01", "hq-rt-02") in d.graph.pairs
    pos = d.placement.pos
    assert pos["hq-core-01"][0] < pos["hq-core-02"][0]
    ext = {n.id: n.type for n in d.graph.nodes.values() if n.kind == "external"}
    assert ext.get("net:ipvpn-a") == "carrier-network" and ext.get("site:DC1") == "site"
    kinds = {lk.kind for lk in d.graph.links}
    assert {"wan-primary", "wan-backup"} <= kinds
    # 拠点の図には別の拠点の機器を入れない
    assert all(n.site in ("HQ", "") for n in d.graph.nodes.values())


def test_aggregate_endpoints():
    m = _m("sample_topology_medium.yaml")
    d = render(m, notation=NOTATION)
    aggs = [n for n in d.graph.nodes.values() if n.kind == "aggregate"]
    assert aggs and all(len(a.members) >= 3 for a in aggs)
    full = render(m, notation=NOTATION, aggregate=False)
    assert not any(n.kind == "aggregate" for n in full.graph.nodes.values())
    assert len(full.graph.nodes) > len(d.graph.nodes)


def test_overlay_and_legend():
    d = render(_m("sample_campus_cisco.yaml"), notation=NOTATION,
               overlay={"core-sw01": {"status": ["fail"], "note": "FAIL 1 件"}})
    assert 'data-host="core-sw01"' in d.svg and "FAIL 1 件" in d.svg
    assert "✕" in d.svg
    assert f'data-notation-version="{NOTATION["version"]}"' in d.svg and f"表記の規約 v{NOTATION['version']}" in d.svg
    assert "トンネル" not in d.svg          # 使っていない表現は凡例に出さない


def test_positions_stable_and_pinned():
    m = _m("sample_topology_medium.yaml")
    d1 = render(m, notation=NOTATION, aggregate=False)
    d2 = render(m, notation=NOTATION, positions=d1.positions, aggregate=False)
    assert stability(d1.positions, d2.positions)["moved"] == 0
    # 機器を 1 台足しても、ほかの機器は動かない
    m2 = copy.deepcopy(m)
    m2["network-model"]["physical-layer"]["device"].append(
        {"device-id": "pc-05", "device-type": "host", "zone": "office"})
    m2["network-model"]["physical-layer"]["physical-connection"].append(
        {"connection-id": "pc05", "endpoint": [{"device-id": "office-acc-02", "interface-id": "Gi0/9"},
                                               {"device-id": "pc-05", "interface-id": "eth0"}]})
    d3 = render(m2, notation=NOTATION, positions=d1.positions, aggregate=False)
    assert "pc-05" in d3.placement.pos
    st = stability(d1.positions, d3.positions)
    assert st["moved"] <= 2, st
    # 人が動かした位置 (pinned) を優先する
    saved = copy.deepcopy(d1.positions)
    saved["nodes"]["fw-01"] = {"x": 999.0, "y": 50.0, "pinned": True}
    d4 = render(m, notation=NOTATION, positions=saved, aggregate=False)
    assert d4.placement.pos["fw-01"] == (999.0, 50.0) and d4.positions["nodes"]["fw-01"]["pinned"]
    # 短い ID は保存したものを使い続ける
    assert d4.positions["link-ids"] == d1.positions["link-ids"]


def test_management_band():
    m = _m("sample_campus_cisco.yaml")
    m = copy.deepcopy(m)
    pl = m["network-model"]["physical-layer"]
    pl["device"].append({"device-id": "oob-sw01", "device-type": "switch", "role": "oob"})
    pl["physical-connection"].append({"connection-id": "oob1", "endpoint": [
        {"device-id": "oob-sw01", "interface-id": "Gi1/0/1"}, {"device-id": "core-sw01", "interface-id": "Gi0/0"}]})
    d = render(m, notation=NOTATION)
    assert d.graph.nodes["oob-sw01"].band == "management"
    assert d.placement.band_box is not None
    assert any(lk.kind == "management" for lk in d.graph.links)


def test_notation_required_keys():
    with pytest.raises(ValueError):
        load_notation({"version": "0.1"})


def test_no_heavy_imports():
    code = ("import sys, d2v.diagram; bad=[m for m in ('graphviz','openai','anthropic','matplotlib','pydantic') "
            "if m in sys.modules]; print(bad); sys.exit(1 if bad else 0)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_tier_hints_from_notation():
    n = copy.deepcopy(NOTATION)
    n["tier-guess"] = {"name-hints": [{"words": ["acc"], "tier": "distribution"}]}
    d = render(_m("sample_topology_medium.yaml"), notation=n)
    assert d.graph.nodes["office-acc-01"].tier == "distribution"


def test_detour_no_node_hits():
    d = render(_m("sample_topology_medium.yaml"), notation=NOTATION)
    assert d.metrics["node_hits"] == 0
    # 段を飛ばす線 (fw-01 → dmz-sw-01) は中継点を持つ
    i = next(i for i, lk in enumerate(d.graph.links) if {lk.a, lk.b} == {"fw-01", "dmz-sw-01"})
    assert len(d.placement.routes[i]) > 2


def test_split_by_zone():
    from d2v.diagram import views
    m = _m("sample_topology_large.yaml")
    vs = views(m, notation=NOTATION)
    assert vs[0]["view"] == "zones" and len(vs) > 2
    ov = render(m, notation=NOTATION, view="zones")
    assert all(n.type == "zone" or n.kind == "external" for n in ov.graph.nodes.values())
    assert 'data-zone="dc-fabric"' in ov.svg
    z = render(m, notation=NOTATION, view="zone", zone="dc-fabric")
    stubs = [n for n in z.graph.nodes.values() if n.type == "zone-stub"]
    assert stubs and all(n.name.startswith("→ ") for n in stubs)
    assert all(n.zone == "dc-fabric" for n in z.graph.nodes.values() if n.kind == "device")
    # 小さな図は分けない
    assert [v["view"] for v in views(_m("sample_topology_medium.yaml"), notation=NOTATION)] == ["site"]


def test_device_view():
    m = _m("sample_enterprise_sites.yaml")
    d = render(m, notation=NOTATION, site="HQ", view="device", device="hq-core-01",
               overlay={"hq-core-01": {"status": ["changed"], "note": "変更"}})
    ids = set(d.graph.nodes)
    assert "hq-core-01" in ids and "hq-core-02" in ids          # 組の相手
    assert all("hq-core-01" in (lk.a, lk.b) or {lk.a, lk.b} == {"hq-core-01", "hq-core-02"} for lk in d.graph.links)
    assert "Δ" in d.svg


def test_site_inferred_from_links():
    m = _m("sample_campus_cisco.yaml")                  # site-id があるのは core-sw01 だけ
    from d2v.diagram import NO_SITE, site_ids
    assert site_ids(m) == ["HQ", NO_SITE]                # dhcp-srv01 は物理の接続が無く、どの拠点にも入れられない
    assert set(render(m, notation=NOTATION, site=NO_SITE).graph.nodes) == {"dhcp-srv01"}
    d = render(m, notation=NOTATION, site="HQ")
    assert {"core-sw01", "floor1-sw01", "floor2-sw01", "wan-rtr01"} <= set(d.graph.nodes)
    assert any("推測" in w for w in d.warnings)


def test_layers():
    from d2v.diagram.layers import annotate
    m = _m("sample_campus_cisco.yaml")
    d = render(m, notation=NOTATION, site="HQ", layer="l2")
    assert "T 10,20,99,120 n999" in d.svg and d.layer.links
    m2 = _m("sample_srv6_lab.yaml")
    r = render(m2, notation=NOTATION, layer="routing")
    assert r.layer.sessions == [("PE1", "PE2", "iBGP")]
    assert "iBGP→" not in " ".join(r.layer.nodes.values())       # 相手は loopback で引ける
    assert annotate(m2, r.graph, "l2").empty


def test_layer_notes():
    """呼び出し側が添える文字 (notes): リンクのサブネットの後ろと機器の文字の後ろ。d2v は意味を解かない。"""
    m = _m("sample_srv6_lab.yaml")
    plain = render(m, notation=NOTATION, layer="l3")
    i, text = next(iter(plain.layer.links.items()))
    net = text.split(" / ")[0]
    d = render(m, notation=NOTATION, layer="l3", notes={"subnets": {net: "[リンク]"}, "nodes": {"PE1": "! 番号", "nobody": "x"}})
    assert d.layer.links[i].split(" / ")[0] == f"{net} [リンク]" and "[リンク]" in d.svg
    assert d.layer.nodes["PE1"].endswith(" · ! 番号") or d.layer.nodes["PE1"] == "! 番号"
    assert "nobody" not in d.layer.nodes


def test_vrf_layer():
    from d2v.diagram import layers_of
    m = _m("sample_srv6_lab.yaml")
    assert layers_of(m) == ["l2", "l3", "routing", "vrf:CUST-A"]
    d = render(m, notation=NOTATION, layer="vrf:CUST-A")
    assert d.layer.sessions == [("PE1", "PE2", "L3VPN CUST-A")]
    assert d.layer.nodes["PE1"] == "RD 65000:101 · RT 65000:100" and d.layer.nodes["CE1"] == "GW 192.168.1.1"
    assert "P1" not in d.layer.nodes                          # アンダーレイの P は VRF に入らない
    assert NOTATION["palettes"]["layer"]["overlay"] in d.svg and "VRF CUST-A に入る" in d.svg


def test_floors_2_5d():
    import copy
    from d2v.diagram import NO_FLOOR, floor_views
    m = _m("sample_enterprise_sites.yaml")
    fv = floor_views(m, notation=NOTATION, site="HQ")
    assert fv[0]["view"] == "floors" and [v["floor"] for v in fv[1:]] == ["B1", "1F", "2F", "3F", "4F"]
    assert floor_views(m, notation=NOTATION, site="OSAKA") == []          # フロアが無い・1 フロアだけは 2D のみ
    d = render(m, notation=NOTATION, site="HQ", view="floors")
    assert d.svg.count('class="plane"') == 5 and 'data-floor="main|B1"' in d.svg
    assert 'data-kind="riser"' in d.svg and d.positions == {}
    one = render(m, notation=NOTATION, site="HQ", view="floor", building="main", floor="2F")
    assert "hq-acc-2f" in one.graph.nodes and "hq-acc-3f" not in one.graph.nodes
    assert any(n.name == "→ 1F" for n in one.graph.nodes.values())       # ほかのフロアの相手は印に
    m2 = copy.deepcopy(m)
    for dv in m2["network-model"]["physical-layer"]["device"]:
        if dv["device-id"] == "hq-acc-4f":
            dv["location"].update({"building": "annex", "floor": "1F", "floor-level": 1})
        if dv["device-id"] == "hq-acc-3f":
            del dv["location"]["floor"], dv["location"]["floor-level"]
    d2 = render(m2, notation=NOTATION, site="HQ", view="floors")
    assert 'data-kind="inter-building"' in d2.svg and f'data-floor="main|{NO_FLOOR}"' in d2.svg
    assert any("hq-acc-3f" in w for w in d2.warnings)


def test_floors_layers_and_stubs():
    import copy
    m = copy.deepcopy(_m("sample_campus_cisco.yaml"))
    fl = {"wan-rtr01": ("3F", 3), "core-sw01": ("3F", 3), "floor1-sw01": ("1F", 1), "floor2-sw01": ("2F", 2),
          "dhcp-srv01": ("3F", 3)}
    for d in m["network-model"]["physical-layer"]["device"]:
        f, lv = fl[d["device-id"]]
        d["location"] = {**(d.get("location") or {}), "site-id": "HQ", "building": "A", "floor": f, "floor-level": lv}
    from d2v.diagram import has_layer
    assert has_layer(m, notation=NOTATION, layer="l2", site="HQ", view="floors")
    d = render(m, notation=NOTATION, site="HQ", view="floors", layer="l2")
    assert d.layer is not None and NOTATION["palettes"]["layer"]["l2"] in d.svg and "L2 (VLAN) に入る" in d.svg
    assert 'data-on="A|1F"' in d.svg
    # 1F → 3F の線は 2F の機器の上を通らない (縦の部分を脇へずらす)
    import re
    lag = re.search(r'data-link="core-sw01__floor1-sw01__1"[^>]*>.*?<path d="([^"]+)"', d.svg).group(1)
    xs = {float(p.split(",")[0]) for p in lag[1:].split(" L")}
    assert len(xs) == 2                                    # 機器の x と、脇の通り道の x
    # フロアの 2D の「→ 3F」の印は floor-stub (data-floor でそのフロアへ)
    one = render(m, notation=NOTATION, site="HQ", view="floor", building="A", floor="1F")
    stub = next(n for n in one.graph.nodes.values() if n.type == "floor-stub")
    assert stub.name == "→ 3F" and 'data-floor="A|3F"' in one.svg and "ほかのフロアへ" in one.svg


def test_wide_area():
    from d2v.diagram import wide_graph, wide_sites
    m = _m("sample_enterprise_sites.yaml")
    assert wide_sites(m) == ["HQ", "DC1", "OSAKA", "YOKOHAMA", "KOBE"]
    w = wide_graph(m, NOTATION)
    assert w["networks"] == ["ipvpn-a", "internet"]                 # 拠点の多い網から
    assert [d["id"] for d in w["direct"]] == ["p2p-hq-dc"]
    assert w["regions"] == {"kanto": "関東 (東日本)", "kansai": "関西 (西日本)"}
    d = render(m, notation=NOTATION, view="wide", overlay={"osaka-rt-01": {"status": ["warn"]}})
    assert 'data-site="OSAKA"' in d.svg and 'data-links="vpn-osaka"' in d.svg and "地域 関東" in d.svg
    assert 'class="region parent" data-region="east-japan"' in d.svg          # 親の地域は外の枠
    assert d.metrics == {"nodes": 5, "links": 10, "networks": 2}
    import re
    osaka = re.search(r'data-site="OSAKA"[^>]*>.*?<text class="nl"', d.svg).group(0)
    assert 'class="badge"' in osaka                                   # 機器の状態を拠点に重ねる
    assert wide_sites({"network-model": {"sites": {"site": [{"site-id": "A"}]}}}) == []   # 1 拠点では描かない


def test_wide_area_synthetic_300():
    """合成の 300 拠点: 同じ地域の同じ型・同じ回線の拠点をまとめ、図のノードを抑える。同じ引数なら同じ図。"""
    from d2v.diagram.synth import enterprise
    m = enterprise(300)
    assert len(m["network-model"]["sites"]["site"]) == 300
    d = render(m, notation=NOTATION, view="wide")
    assert d.metrics["nodes"] < 40 and d.metrics["networks"] == 2
    assert "小規模拠点 ×" in d.svg and "data-sites=" in d.svg
    assert render(enterprise(300), notation=NOTATION, view="wide").svg == d.svg


def test_wide_area_wrap_nest_overlay():
    """47 の都道府県 (地域が 3 段): 横に広ければ組に折り返し、親の地域は外の枠。オーバーレイは点線の線路"""
    import re
    from d2v.diagram import wide_graph
    from d2v.diagram.synth import enterprise
    m = enterprise(300, "prefecture")
    d = render(m, notation=NOTATION, view="wide")
    wv, hv = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', d.svg).groups())
    max_w = NOTATION["views"]["wide-area"].get("max-width", 2400)
    assert wv <= max_w + 400, wv                                       # 折り返す (線路の名前の幅などを足しても)
    assert any("組に折り返した" in x for x in d.warnings)
    segs = {int(x) for x in re.findall(r'data-external="net:ipvpn-a" data-seg="(\d+)"', d.svg)}
    assert len(segs) >= 3                                              # 網の線路は組ごとに描き直す
    assert 'data-region="east-japan"' in d.svg and 'data-region="kanto"' in d.svg and 'data-region="tokyo"' in d.svg
    # 拠点は 1 回だけ (折り返しで消えたり重なったりしない)
    w = wide_graph(m, NOTATION)
    for nid in w["nodes"]:
        assert d.svg.count(f'data-node="{nid}"') == 1, nid
    # オーバーレイ: 線路・hub の菱形・拠点からの点線。まとめの鍵にも入る
    assert [o["id"] for o in w["overlays"]] == ["sdwan", "inet-vpn"]
    assert 'data-overlay="sdwan"' in d.svg and 'data-role="hub"' in d.svg and "オーバーレイの hub" in d.svg
    assert {e["role"] for e in w["odrops"] if e["overlay"] == "sdwan"} == {"hub", "spoke"}
    # 組をまたぐ直の回線は、両端に相手の名前の付いた短い線
    assert d.svg.count('data-link="p2p-dc1-dc2"') == 2 and "→ DC2" in d.svg and "→ DC1" in d.svg   # 埼玉と大阪は別の組
    # 300 拠点を地域 (8) だけで描くと 1 組
    d1 = render(enterprise(300), notation=NOTATION, view="wide")
    assert not any("折り返した" in x for x in d1.warnings)



def test_wide_area_sdwan():
    """SD-WAN の色は網の札に、システム IP は拠点・トンネルの説明とルーティングのレイヤーに。"""
    import re
    from d2v.diagram import wide_graph
    m = _m("sample_sdwan_lab.yaml")
    d = render(m, notation=NOTATION, view="wide")
    assert 'data-color="biz-internet" data-network="internet"' in d.svg and 'data-color="mpls" data-network="mpls-a"' in d.svg
    assert "SD-WAN の色" in d.svg and "restrict: 同じ色の相手とだけ" in d.svg and "restrict なし" not in d.svg
    assert "SD-WAN site 1・Edge01 10.0.0.1" in d.svg
    visible = re.sub(r"<title>.*?</title>", "", d.svg, flags=re.S)
    assert "10.0.0.1" not in visible and ">機器 1<" in visible         # 文字には出さない。型の無い拠点に「・」を付けない
    ov = m["network-model"]["sites"]["overlay"][0]
    assert wide_graph(m, NOTATION)["overlays"][0]["edges"] == {"SITE1": "SD-WAN site 1・Edge01 10.0.0.1", "SITE2": "SD-WAN site 2・Edge02 10.0.0.2"}
    r = render(m, notation=NOTATION, site="SITE1", layer="routing")
    assert "SD-WAN 10.0.0.1" in r.svg and "site 1" in r.svg and ">biz-internet<" in r.svg and ">mpls<" in r.svg
    # restrict なし・値の欠けたモデル・SD-WAN の値の無いオーバーレイ
    m2 = copy.deepcopy(m)
    o2 = m2["network-model"]["sites"]["overlay"][0]
    o2["sd-wan"]["transport"][0].pop("restrict")
    o2["sd-wan"]["transport"][1].pop("color")
    o2["member"][0].pop("edge")
    s2 = render(m2, notation=NOTATION, view="wide").svg
    assert "restrict なし: 違う色の相手とも" in s2 and 'data-network="mpls-a"' not in s2
    ov.pop("sd-wan")
    for x in ov["member"]:
        x.pop("edge")
        x.pop("sd-wan-site-id")
    assert "color-tag" not in render(m, notation=NOTATION, view="wide").svg
    from d2v.diagram import has_layer
    assert not has_layer(m, notation=NOTATION, layer="routing", site="SITE1")


def test_concept():
    """構想の図 (段 0): 拠点の型ごと。標準のつなぎ方と、型と違う拠点。"""
    from d2v.diagram import concept_graph, has_concept
    from d2v.diagram.synth import enterprise
    m = _m("sample_enterprise_sites.yaml")
    assert has_concept(m)
    cg = concept_graph(m)
    small = cg["types"]["branch-small"]
    assert small["sites"] == ["YOKOHAMA", "KOBE"] and small["off"] == [] and small["routers"] == 1
    assert [(lk["network"], lk["role"], lk["services"]) for lk in small["links"]] == [
        ("ipvpn-a", "primary", ["ip-vpn"]), ("internet", "backup", ["mobile", "internet"])]   # 予備のサービスの違いは型の違いにしない
    assert cg["direct"][0]["a"] == "datacenter" and cg["direct"][0]["b"] == "headquarters"
    d = render(m, notation=NOTATION, view="concept")
    assert 'data-site-type="branch-small"' in d.svg and 'data-sites="YOKOHAMA,KOBE"' in d.svg and "拠点の型 (×拠点の数)" in d.svg
    s = render(enterprise(300), notation=NOTATION, view="concept")
    assert s.metrics["types"] == 4 and s.metrics["off_type"] == 2 and "型と違う拠点 2" in s.svg
    assert any("S0194, S0291" in w for w in s.warnings)


# ---- 直交の配線 (実験。layout.routing: ortho / render(routing="ortho")) ----

def _segments(d):
    return [(i, a, b) for i, pts in d.placement.routes.items() for a, b in zip(pts, pts[1:])]


def _same_line_overlaps(d) -> int:
    """別の線どうしで、同じ直線の上に重なって引かれた区間の数。"""
    segs, n = _segments(d), 0
    for k, (i, a, b) in enumerate(segs):
        for j, c, e in segs[k + 1:]:
            if i == j:
                continue
            for ax in (0, 1):
                o = 1 - ax
                if abs(a[o] - b[o]) < .5 and abs(c[o] - e[o]) < .5 and abs(a[o] - c[o]) < 2:
                    lo, hi = max(min(a[ax], b[ax]), min(c[ax], e[ax])), min(max(a[ax], b[ax]), max(c[ax], e[ax]))
                    n += hi - lo > 2
    return n


def test_ortho_is_opt_in():
    m = _m("sample_topology_medium.yaml")
    assert render(m, notation=NOTATION).svg == render(m, notation=NOTATION, routing="straight").svg
    n = copy.deepcopy(NOTATION)
    n.setdefault("layout", {})["routing"] = "ortho"
    assert render(m, notation=n).svg == render(m, notation=NOTATION, routing="ortho").svg != render(m, notation=NOTATION).svg


@pytest.mark.parametrize("name", ["sample_topology_small.yaml", "sample_topology_medium.yaml", "sample_campus_cisco.yaml"])
def test_ortho_lines_are_axis_aligned_and_apart(name):
    d = render(_m(name), notation=NOTATION, routing="ortho", aggregate=False)
    for _i, a, b in _segments(d):
        assert abs(a[0] - b[0]) < .5 or abs(a[1] - b[1]) < .5      # 縦か横だけ
    assert _same_line_overlaps(d) == 0                             # 線どうしが 1 本に重ならない
    assert d.metrics["node_hits"] == 0 and d.metrics["overlaps"] == 0
    assert d.metrics["tier_violations"] == 0 and d.metrics["pair_violations"] == 0


def test_ortho_lanes_are_evenly_spaced():
    from d2v.diagram.ortho import PITCH
    d = render(_m("sample_topology_medium.yaml"), notation=NOTATION, routing="ortho", aggregate=False)
    rows = sorted({round(y, 1) for _, y in d.placement.pos.values()})
    ys = sorted({round(a[1], 1) for _i, a, b in _segments(d) if abs(a[1] - b[1]) < .5 and abs(a[0] - b[0]) > 1})
    for lo, hi in zip(rows, rows[1:]):
        lane = [y for y in ys if lo + 33 < y < hi - 33]
        assert all(abs((q - p) - PITCH) < .01 for p, q in zip(lane, lane[1:])), lane


def test_ortho_deterministic_and_stable_with_saved_positions():
    m = _m("sample_topology_medium.yaml")
    a = render(m, notation=NOTATION, routing="ortho")
    b = render(copy.deepcopy(m), notation=NOTATION, routing="ortho")
    assert a.svg == b.svg
    c = render(m, notation=NOTATION, routing="ortho", positions=a.positions)
    assert stability(a.positions, c.positions)["moved"] == 0


def test_ortho_port_chips():
    from d2v.diagram.ports import common_prefix as _common_prefix
    assert _common_prefix(["Gi1/0/1", "Gi1/0/3"]) == "Gi1/0/" and _common_prefix(["eth0", "eth1"]) == "eth"
    assert _common_prefix(["Gi0/1", "Po1"]) == "" and _common_prefix(["Gi0/1"]) == ""
    m = _m("sample_topology_medium.yaml")
    d = render(m, notation=NOTATION, routing="ortho", aggregate=False)
    assert 'class="port"' in d.svg and "<title>GigabitEthernet0/3</title>" in d.svg      # 名前の全体はチップの title に残す
    assert 'data-host="srv-dist-01" data-side="bottom"' in d.svg and ">Gi0/</text>" in d.svg
    assert 'class="port"' not in render(m, notation=NOTATION, aggregate=False).svg       # 今の直線の図には出さない


def test_ortho_widens_nodes_for_ports_at_even_pitch():
    m = _m("sample_topology_large.yaml")
    d = render(m, notation=NOTATION, routing="ortho", view="zone", zone="dc-core", aggregate=False)
    w = d.placement.widths
    assert w.get("spine-01", 0) > 132 and "spine-01" not in render(m, notation=NOTATION, view="zone", zone="dc-core").placement.widths
    assert d.metrics["overlaps"] == 0 and d.metrics["node_hits"] == 0
    # 1 つの辺から出る線の出口は一定の間隔で、機器の幅に収まる
    lk = d.graph.links
    xs = sorted(pts[0][0] if lk[i].a == "spine-01" else pts[-1][0] for i, pts in d.placement.routes.items()
                if "spine-01" in (lk[i].a, lk[i].b) and (pts[0] if lk[i].a == "spine-01" else pts[-1])[1] > d.placement.pos["spine-01"][1])
    gaps = {round(q - p, 3) for p, q in zip(xs, xs[1:])}
    assert len(xs) >= 3 and len(gaps) == 1
    cx = d.placement.pos["spine-01"][0]
    assert cx - w["spine-01"] / 2 <= xs[0] and xs[-1] <= cx + w["spine-01"] / 2


def test_auto_routing_picks_by_link_count():
    n = copy.deepcopy(NOTATION)
    n.pop("split", None)
    # 小さい・中くらいの図は直交、1 枚に詰め込んだ大きい図は直線。決め手は描く線の数だけ
    for name, want in (("sample_topology_small.yaml", "ortho"), ("sample_topology_medium.yaml", "ortho"),
                       ("sample_topology_large.yaml", "straight")):
        m = _m(name)
        d = render(m, notation=n, routing="auto", aggregate=False)
        assert d.metrics["routing"] == want == d.placement.routing, name
        assert d.svg == render(m, notation=n, routing=want, aggregate=False).svg       # 選んだ方式で描いた図そのもの
        a = d.metrics["routing_auto"]
        assert a == {"links": d.metrics["links"], "max_links": 25} and (a["links"] <= 25) == (want == "ortho")
    assert "routing_auto" not in render(_m("sample_topology_medium.yaml"), notation=n).metrics   # auto でなければ無い
    # 大きいモデルでも、分割したゾーンの図は線が少ないので直交
    assert render(_m("sample_topology_large.yaml"), notation=NOTATION, routing="auto", view="zone",
                  zone="dc-core").metrics["routing"] == "ortho"


def test_auto_routing_threshold_from_notation():
    from d2v.diagram import build
    from d2v.diagram.layout import layout
    m = _m("sample_topology_medium.yaml")
    g = build(m, NOTATION, aggregate=False)
    k = len(g.links)
    # 閾値ちょうどまでは直交、1 つ超えたら直線
    assert layout(g, None, routing="auto", auto_max_links=k).routing == "ortho"
    assert layout(g, None, routing="auto", auto_max_links=k - 1).routing == "straight"
    n = copy.deepcopy(NOTATION)
    n["layout"] = {**(n.get("layout") or {}), "routing": "auto", "auto-max-links": k - 1}
    d = render(m, notation=n, aggregate=False)                       # 規約の routing と閾値に従う
    assert d.metrics["routing"] == "straight" and d.metrics["routing_auto"] == {"links": k, "max_links": k - 1}
    assert render(m, notation=n, aggregate=False, routing="ortho").placement.routing == "ortho"   # 引数が優先
    # 前の図が保存した routing (前の版の auto が残した) は使わない
    assert layout(g, {"routing": "straight"}, routing="auto").routing == "ortho"
    with pytest.raises(ValueError):
        render(m, notation=NOTATION, routing="diagonal")


@pytest.mark.parametrize("routing", ["straight", "ortho", "auto"])
def test_saved_positions_keep_nodes_in_place(routing):
    """保存した位置を渡して描き直しても機器は動かない。行を折り返す図・直交で行を広げた図でも。"""
    n = copy.deepcopy(NOTATION)
    n.pop("split", None)
    m = _m("sample_topology_large.yaml")
    for kw in ({"aggregate": False}, {"view": "zone", "zone": "dc-server"}):
        a = render(m, notation=n, routing=routing, **kw)
        b = render(m, notation=n, routing=routing, positions=a.positions, **kw)
        assert stability(a.positions, b.positions)["moved"] == 0 and a.positions == b.positions


def test_ortho_aligns_nodes_so_links_run_straight():
    """直交: 機器を上下の相手の線の出口へ寄せる。まっすぐ下りる線が増え、折れ点が減る。順番と間隔は保つ。"""
    import sys
    lay = sys.modules["d2v.diagram.layout"]
    from d2v.diagram import build

    def stat(pl):
        bends = sum(len(p) - 2 for p in pl.routes.values())
        return bends, sum(1 for p in pl.routes.values() if len(p) == 2 and abs(p[0][0] - p[1][0]) < 0.5)

    for name, straight in (("sample_topology_small.yaml", 5), ("sample_topology_medium.yaml", 4)):
        g = build(_m(name), NOTATION, aggregate=False)
        after = lay.layout(g, None, routing="ortho")
        rounds, lay.ALIGN_ROUNDS = lay.ALIGN_ROUNDS, 0
        try:
            before = lay.layout(g, None, routing="ortho")
        finally:
            lay.ALIGN_ROUNDS = rounds
        (b0, s0), (b1, s1) = stat(before), stat(after)
        assert b1 < b0 and s1 > s0 and s1 >= straight, (name, b0, s0, b1, s1)
        assert after.height <= before.height
        # 行の中の順番は変えず、機器は重ならない
        rows: dict[float, list[tuple[float, str]]] = {}
        for nid, (x, y) in after.pos.items():
            rows.setdefault(y, []).append((x, nid))
        for y, lst in rows.items():
            lst.sort()
            assert [n for _, n in lst] == [n for _, n in sorted((before.pos[n][0], n) for _, n in lst)]
            for (xa, a), (xb, b) in zip(lst, lst[1:]):
                assert xb - xa >= (after.widths.get(a, lay.NODE_W) + after.widths.get(b, lay.NODE_W)) / 2 + lay.GAP_X - 0.2
        assert lay.layout(g, None, routing="ortho").pos == after.pos                 # 決定論
    # 直線の図の位置は変えない
    g = build(_m("sample_topology_medium.yaml"), NOTATION, aggregate=False)
    s = lay.layout(g, None, routing="straight")
    rounds, lay.ALIGN_ROUNDS = lay.ALIGN_ROUNDS, 0
    try:
        assert lay.layout(g, None, routing="straight").pos == s.pos
    finally:
        lay.ALIGN_ROUNDS = rounds


def test_ortho_path_rounds_corners_and_hops_over_crossings():
    """直交の線: 折れ点は丸め、横の区間がほかの線の縦の区間と交わる所は弧でまたぐ。"""
    from d2v.diagram.ortho import path_d
    z = [(0.0, 0.0), (0.0, 50.0), (100.0, 50.0), (100.0, 100.0)]
    d = path_d(z, [])
    assert d == "M0.0,0.0 L0.0,44.0 Q0.0,50.0 6.0,50.0 L94.0,50.0 Q100.0,50.0 100.0,56.0 L100.0,100.0"
    d = path_d(z, [[(40.0, 0.0), (40.0, 100.0)], [(70.0, 60.0), (70.0, 100.0)], [(3.0, 0.0), (3.0, 100.0)]])
    assert d.count(" A4,4 ") == 1 and "L36.0,50.0 A4,4 0 0 1 44.0,50.0" in d       # 交わる 1 本だけ。角のすぐ脇はまたがない
    assert "A4,4 0 0 0 36.0,50.0" in path_d(z[::-1], [[(40.0, 0.0), (40.0, 100.0)]])   # 右から左でも上へふくらむ
    assert path_d([(0.0, 0.0), (0.0, 4.0), (30.0, 4.0)], []).startswith("M0.0,0.0 L0.0,2.0 Q0.0,4.0 2.0,4.0")   # 短い区間は丸みを小さく
    assert path_d([(0.0, 0.0), (30.0, 40.0)], []) == "M0.0,0.0 L30.0,40.0"          # 斜めの線はそのまま
    m = _m("sample_topology_medium.yaml")
    o = render(m, notation=NOTATION, routing="ortho", aggregate=False)
    assert " Q" in o.svg and " A4,4 " in o.svg
    s = render(m, notation=NOTATION, aggregate=False).svg                             # 直線の図は変えない
    assert " A4,4 " not in s and not re.search(r'class="link"[^>]*>(?:<title>[^<]*</title>)?<path d="[^"]*Q', s)


def test_ortho_pair_links_share_a_lane():
    """直交: 冗長の組の A 系・B 系へ行く線は、同じ高さで折れる (左右対称)。"""
    from d2v.diagram import build
    lay = sys.modules["d2v.diagram.layout"]
    g = build(_m("sample_topology_medium.yaml"), NOTATION, aggregate=False)
    pl = lay.layout(g, None, routing="ortho")
    mate = {a: b for a, b in g.pairs} | {b: a for a, b in g.pairs}
    seen = 0
    for i, lk in enumerate(g.links):
        for j, other in enumerate(g.links):
            if j <= i or lk.a != other.a or mate.get(lk.b) != other.b or i not in pl.routes or j not in pl.routes:
                continue
            ys = [sorted({y for (x0, y), (x1, y1) in zip(p, p[1:]) if abs(y - y1) < 0.5}) for p in (pl.routes[i], pl.routes[j])]
            if len(ys[0]) == 1 and len(ys[1]) == 1:
                seen += 1
                assert ys[0] == ys[1], (lk.id, other.id)
    assert seen


def test_ortho_skip_row_link_takes_the_column_with_fewer_crossings():
    """直交: 段を飛ばす線の通り道は、遠回りの長さだけでなく、ほかの線と交わる数も見て選ぶ。"""
    from d2v.diagram import ortho
    n = copy.deepcopy(NOTATION)
    n.pop("split", None)
    m = _m("sample_topology_medium.yaml")
    after = render(m, notation=n, routing="ortho", aggregate=False)
    w, ortho.CROSS_W = ortho.CROSS_W, 0.0
    try:
        before = render(m, notation=n, routing="ortho", aggregate=False)
    finally:
        ortho.CROSS_W = w
    assert after.metrics["crossings"] < before.metrics["crossings"] and after.metrics["crossings"] <= 2
    assert after.metrics["node_hits"] == 0 and after.placement.height <= before.placement.height
    assert render(m, notation=n, routing="ortho", aggregate=False).svg == after.svg      # 決定論


def test_ortho_link_ids_do_not_overlap_other_lines():
    """直交: 線の ID は、ほかの線・機器・先に置いた文字に重ならない所に置く。"""
    from d2v.diagram import ortho
    hits = []
    orig = ortho.LabelPlacer.place

    def spy(self, *a, **k):
        r = orig(self, *a, **k)
        hits.append(self.last_hits)
        return r

    ortho.LabelPlacer.place = spy
    try:
        for name in ("sample_topology_small.yaml", "sample_topology_medium.yaml"):
            d = render(_m(name), notation=NOTATION, routing="ortho", aggregate=False)
            assert d.svg.count('class="lid"') == d.metrics["links"]
    finally:
        ortho.LabelPlacer.place = orig
    assert hits and not any(hits)
    # 今の直線の図の ID の位置は変えない
    assert 'paint-order' not in render(_m("sample_topology_medium.yaml"), notation=NOTATION).svg


@pytest.mark.parametrize("routing", ["straight", "ortho"])
@pytest.mark.parametrize("name", ["sample_topology_medium.yaml", "sample_topology_large.yaml", "sample_enterprise_sites.yaml"])
def test_redraw_with_saved_positions_gives_the_same_svg(name, routing):
    """保存した位置を渡して描き直すと、初回と同じ図になる (幅に余白が付かず、線の座標もずれない)。"""
    n = copy.deepcopy(NOTATION)
    n.pop("split", None)                    # 1 枚に描く (幅の広い図で差が出やすい)
    m = _m(name)
    a = render(m, notation=n, routing=routing)
    b = render(m, notation=n, routing=routing, positions=copy.deepcopy(a.positions))
    assert b.placement.width == a.placement.width
    assert b.svg == a.svg


def test_auto_routing_follows_links_not_nodes():
    """直交が膨らむかどうかは線の数で決まる: 機器が少なくても線が多ければ直線、機器が多くても線が少なければ直交。"""
    from d2v.diagram.synth import enterprise
    n = copy.deepcopy(NOTATION)
    n.pop("split", None)
    dense = render(_m("sample_topology_large.yaml"), notation=n, routing="auto", view="device", device="leaf-01",
                   hops=2, aggregate=False)
    sparse = render(enterprise(15), notation=n, routing="auto")
    assert dense.metrics["nodes"] < sparse.metrics["nodes"]                 # 機器は dense の方が少ない
    assert dense.metrics["links"] > 25 >= sparse.metrics["links"]
    assert dense.metrics["routing"] == "straight" and sparse.metrics["routing"] == "ortho"


def test_ortho_realigns_positions_saved_from_a_straight_drawing():
    """直線で描いて保存した位置を直交に渡すと、固定していない機器は寄せ直す (初回の直交と同じ図)。寄せた後は動かさない。"""
    from d2v.diagram.synth import enterprise
    n = copy.deepcopy(NOTATION)
    n.pop("split", None)
    for m in (_m("sample_topology_medium.yaml"), _m("sample_topology_large.yaml"), enterprise(12)):   # 12 拠点は段を折り返す
        s = render(m, notation=n, routing="straight")
        assert "aligned" not in s.positions
        first = render(m, notation=n, routing="ortho")
        a = render(m, notation=n, routing="ortho", positions=s.positions)
        assert a.svg == first.svg and a.positions["aligned"] is True
        assert render(m, notation=n, routing="ortho", positions=a.positions).svg == a.svg      # 寄せた位置は動かさない
    # 寄せを済ませた位置は、線がまっすぐでなくても動かさない (人がファイルで直した位置など)
    m = _m("sample_topology_medium.yaml")
    moved = copy.deepcopy(first_pos := render(m, notation=n, routing="ortho").positions)
    nid = next(iter(moved["nodes"]))
    moved["nodes"][nid]["x"] += 7
    assert render(m, notation=n, routing="ortho", positions=moved).positions["nodes"][nid]["x"] == first_pos["nodes"][nid]["x"] + 7
    # 人が固定した機器は、寄せ直すときもその位置のまま
    s = render(m, notation=n, routing="straight").positions
    s["nodes"][nid] = {"x": s["nodes"][nid]["x"] + 33, "y": s["nodes"][nid]["y"] + 21, "pinned": True}
    d = render(m, notation=n, routing="ortho", positions=s)
    got = d.positions["nodes"][nid]
    assert (got["x"], got["pinned"]) == (s["nodes"][nid]["x"], True)


def test_realign_brings_neighbours_to_a_pinned_device():
    """寄せ直すとき、人が固定した機器は動かさず、相手をその位置の真上・真下へ寄せる。"""
    n = copy.deepcopy(NOTATION)
    n.pop("split", None)
    m = _m("sample_topology_medium.yaml")
    base = render(m, notation=n, routing="straight").positions
    # 段を離れた所に固定する: 1 本だけつながる上の機器 (router-01) は真上に来る
    s = copy.deepcopy(base)
    s["nodes"]["fw-01"] = {"x": base["nodes"]["fw-01"]["x"] - 200, "y": base["nodes"]["fw-01"]["y"] + 40, "pinned": True}
    d = render(m, notation=n, routing="ortho", positions=s)
    p = d.positions["nodes"]
    assert (p["fw-01"]["x"], p["fw-01"]["y"], p["fw-01"]["pinned"]) == (s["nodes"]["fw-01"]["x"], s["nodes"]["fw-01"]["y"], True)
    assert p["router-01"]["x"] == p["fw-01"]["x"]
    assert d.metrics["overlaps"] == 0 and d.metrics["pair_violations"] == 0
    assert render(m, notation=n, routing="ortho", positions=d.positions).svg == d.svg          # 描き直しても同じ
    # 同じ段の中で右へ動かして固定する: 左右の機器は固定した機器を越えず、重ならない
    s = copy.deepcopy(base)
    s["nodes"]["srv-dist-01"] = {**base["nodes"]["srv-dist-01"], "x": base["nodes"]["srv-dist-01"]["x"] + 150, "pinned": True}
    d = render(m, notation=n, routing="ortho", positions=s)
    p = d.positions["nodes"]
    assert p["srv-dist-01"]["x"] == s["nodes"]["srv-dist-01"]["x"]
    assert p["office-dist-01"]["x"] < p["srv-dist-01"]["x"] and d.metrics["overlaps"] == 0
    assert render(m, notation=n, routing="ortho", positions=d.positions).svg == d.svg


def test_long_title_wraps_inside_the_figure():
    """長い題は、区切りで折り返して図の幅に収める。図の中身と位置は動かさず、上へ広げる。"""
    m = _m("sample_campus_cisco.yaml")
    parts = ["HQ", "L3 (サブネット)", " · ".join(f"ブロック 10.{i}.0.0/16 (policy-{i} 版 1)" for i in range(8))]
    short, long = render(m, notation=NOTATION, title="HQ"), render(m, notation=NOTATION, title=" / ".join(parts))
    size = lambda svg: [int(x) for x in re.search(r'viewBox="(-?\d+) (-?\d+) (\d+) (\d+)"', svg).groups()]
    lines = [(int(y), t) for y, t in re.findall(r'<text x="[^"]+" y="(-?\d+)" style="font-size:14px;font-weight:bold">([^<]*)</text>', long.svg)]
    (x, y, w, h), (x0, y0, w0, h0) = size(long.svg), size(short.svg)
    assert len(lines) > 1 and "".join(t.replace(" ", "") for _, t in lines) == " / ".join(parts).replace(" ", "")
    assert (x, w, y0) == (x0, w0, 0) and y == -19 * (len(lines) - 1) and h == h0 - y
    assert lines[0][0] == y + 22 and lines[-1][0] == 22
    assert all(sum(8.4 if ord(c) < 0x2000 else 14 for c in t) <= w - 24 for _, t in lines)
    assert long.positions == short.positions
