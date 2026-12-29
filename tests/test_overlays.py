"""オーバーレイの図 (d2v.diagram.overlays)。トンネルと、それを運ぶ網。"""
from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET

import pytest

from d2v.diagram import load_notation, overlay_views, preview, render
from d2v.diagram.overlays import overlay_graph
from d2v.web.service import D2VJobError, D2VParams, run_d2v_job

from cases import EXAMPLES, FIXTURE, models

NOTATION = load_notation(FIXTURE)
MODELS = models()


def _ids(name: str) -> list[str]:
    return [v["overlay_id"] for v in overlay_views(MODELS[name])]


def _many(n: int, topology: str) -> dict:
    """拠点 n の IPsec。tunnel の行は無い。"""
    m = copy.deepcopy(MODELS["ipsec_cisco"])
    nm, ids = m["network-model"], [f"S{i}" for i in range(n)]
    nm["physical-layer"]["device"] = [{"device-id": f"rt-{i}", "device-type": "router"} for i in ids]
    nm["sites"]["site"] = [{"site-id": i} for i in ids]
    nm["sites"]["circuit"] = [{"circuit-id": f"c-{i}", "network": "internet", "endpoint": [
        {"site-id": i, "device-id": f"rt-{i}", "interface-id": "GigabitEthernet2"}]} for i in ids]
    nm["sites"]["overlay"][0].update(topology=topology, tunnel=[], member=[
        {"site-id": i, "role": "hub" if i == "S0" and topology == "hub-and-spoke" else "spoke", "edge": [{"device-id": f"rt-{i}"}]} for i in ids])
    return m


def test_views_list_only_drawable_overlays():
    assert _ids("ipsec_cisco") == ["overlay:ipsec-main"]
    assert _ids("srv6_lab") == ["vrf:CUST-A"]
    assert _ids("evpn_irb") == ["evpn"]                    # TENANT-A は L3 VNI として EVPN の図に入る
    assert _ids("sdwan_lab") == ["overlay:sdwan-main"]     # サービス VPN の VRF は RT が無いので L3VPN ではない
    assert _ids("topology_large") == []


def test_ipsec_tunnels_and_circuits():
    ov = overlay_graph(MODELS["ipsec_cisco"], NOTATION, "overlay:ipsec-main")
    assert {t.id: set(t.ends) for t in ov.tracks} == {"hq-osaka": {"hq-rt-01", "osaka-rt-01"}, "hq-nagoya": {"hq-rt-01", "nagoya-rt-01"}}
    t = {t.id: t for t in ov.tracks}
    assert t["hq-osaka"].labels["osaka-rt-01"] == "Tunnel10 172.31.0.2/30"
    assert "静的経路" in t["hq-osaka"].name and "OSPF a0" in t["hq-nagoya"].name
    assert {(d.end, d.network) for d in ov.drops} == {(e, "internet") for e in ov.ends}
    assert ov.ends["hq-rt-01"].hub and ov.ends["hq-rt-01"].nets == ["Gi3 10.1.0.0/24"]      # 外側の口・トンネルの口は入らない
    assert not ov.warnings


def test_ipsec_dhcp_site_and_no_secret_in_the_picture():
    d = render(MODELS["ipsec_dialup"], notation=NOTATION, view="overlay", overlay_id="overlay:ipsec-main")
    assert ">DHCP<" in d.svg and "IKEv2 aes-256 sha256 DH14" in d.svg


def test_tunnels_without_rows_follow_the_topology():
    hub = overlay_graph(_many(4, "hub-and-spoke"), NOTATION, "overlay:ipsec-main")
    assert len(hub.tracks) == 3 and all("rt-S0" in t.ends for t in hub.tracks)
    assert len(overlay_graph(_many(4, "full-mesh"), NOTATION, "overlay:ipsec-main").tracks) == 6
    # tunnel の行がある組は、二重に引かない
    m = copy.deepcopy(MODELS["ipsec_cisco"])
    m["network-model"]["sites"]["overlay"][0]["tunnel"].pop()
    assert len(overlay_graph(m, NOTATION, "overlay:ipsec-main").tracks) == 2


def test_member_without_edge_is_drawn_as_a_site():
    ov = overlay_graph(MODELS["enterprise_sites"], NOTATION, "overlay:ipsec-backup")
    assert {x.kind for x in ov.ends.values()} == {"site"} and any("member/edge" in w for w in ov.warnings)


def test_many_ends_are_collapsed():
    ov = overlay_graph(_many(40, "hub-and-spoke"), NOTATION, "overlay:ipsec-main")
    assert len(ov.ends) == 2 and len(ov.tracks) == 1 and "39 本" in ov.tracks[0].name
    assert len(next(x for x in ov.ends.values() if x.kind == "aggregate").members) == 39
    ov = overlay_graph(_many(40, "full-mesh"), NOTATION, "overlay:ipsec-main")            # 全部同じ形でも線路の両端が残る
    assert len(ov.ends) == 2 and len(ov.tracks[0].ends) == 2


def test_srv6_l3vpn_shows_locators_and_the_core():
    ov = overlay_graph(MODELS["srv6_lab"], NOTATION, "vrf:CUST-A")
    assert "L3VPN over SRv6" in ov.summary[0] and list(ov.ends) == ["PE1", "PE2"]
    assert "SRv6 MAIN fcbb:bb00:1::/48" in ov.ends["PE1"].facts and "RD 65000:101" in ov.ends["PE1"].facts
    assert list(ov.transit) == ["P1"] and {lk.id for lk, _ in ov.links} == {"PE1-P1", "PE2-P1", "PE1-PE2"}   # CE への線は入らない
    assert ov.ends["PE1"].nets[0].endswith("→ CE1")


def test_evpn_has_one_track_per_vni():
    ov = overlay_graph(MODELS["evpn_irb"], NOTATION, "evpn")
    assert [t.id for t in ov.tracks] == ["l3vni:50001", "l2vni:10010", "l2vni:10020"]
    assert set(ov.transit) == {"spine01", "spine02"} and "Gi1/0/3 → host01 (VLAN 10)" in ov.ends["leaf01"].nets


def test_sdwan_has_one_track_per_color():
    ov = overlay_graph(MODELS["sdwan_lab"], NOTATION, "overlay:sdwan-main")
    assert [t.id for t in ov.tracks] == ["color:biz-internet", "color:mpls"] and len(ov.drops) == 4


@pytest.mark.parametrize("name", [n for n in MODELS if overlay_views(MODELS[n])])
def test_svg_is_well_formed_and_deterministic(name):
    for v in overlay_views(MODELS[name]):
        kw = dict(notation=NOTATION, view="overlay", overlay_id=v["overlay_id"])
        d = render(MODELS[name], **kw)
        root = ET.fromstring(d.svg)
        assert d.svg == render(MODELS[name], **kw).svg
        w = float(root.get("width"))
        cards = [e for e in root.iter() if e.get("class") == "card"]
        assert len(cards) >= 2 and all(0 <= float(c.get("x")) and float(c.get("x")) + float(c.get("width")) <= w for c in cards)
        xs = sorted((float(c.get("x")), float(c.get("width"))) for c in cards)
        assert all(a + aw < b for (a, aw), (b, _) in zip(xs, xs[1:]))          # カードは重ならない


def test_status_marks_and_unknown_ids():
    d = render(MODELS["srv6_lab"], notation=NOTATION, view="overlay", overlay_id="vrf:CUST-A", overlay={"P1": {"status": ["fail"]}})
    assert 'class="badge"' in d.svg
    for bad in ("overlay:nope", "vrf:nope", ""):
        with pytest.raises(ValueError):
            render(MODELS["srv6_lab"], notation=NOTATION, view="overlay", overlay_id=bad)


def test_job_adds_overlays_and_can_draw_only_them(tmp_path):
    p = dict(input_path=EXAMPLES / "sample_ipsec_cisco.yaml", output_dir=tmp_path, notation=FIXTURE)
    r = run_d2v_job(D2VParams(**p))
    assert [o.key for o in r.outputs] == ["all", "overlay.ipsec-main"] and all(o.final_image.exists() for o in r.outputs)
    for ids in ([], ["ipsec-main"], ["overlay:ipsec-main"]):
        assert [o.key for o in run_d2v_job(D2VParams(**p, overlay=ids)).outputs] == ["overlay.ipsec-main"]
    assert [o.key for o in run_d2v_job(D2VParams(**p, site="HQ")).outputs] == ["HQ"]
    with pytest.raises(D2VJobError, match="ipsec-main"):
        run_d2v_job(D2VParams(**p, overlay=["nope"]))


@pytest.mark.parametrize("name, key, oid", [("ipsec_cisco", "- overlay-id: ipsec-main", "overlay:ipsec-main"),
                                           ("srv6_lab", '- name: "CUST-A"', "vrf:CUST-A"), ("evpn_irb", "vni: 10010", "evpn")])
def test_preview_follows_the_cursor(name, key, oid):
    text = (EXAMPLES / f"sample_{name}.yaml").read_text(encoding="utf-8")
    line = next(i for i, ln in enumerate(text.splitlines(), 1) if key in ln)
    r = preview.preview(text, line, notation=NOTATION)
    assert (r["view"], r["overlay_id"]) == ("overlay", oid) and re.search(r'data-overlay="', r["svg"])
    pinned = preview.preview(text, 1, notation=NOTATION, view="overlay", overlay_id=oid)       # 固定した図
    assert pinned["svg"] == r["svg"]


def test_preview_falls_back_when_the_overlay_cannot_be_drawn():
    text = (EXAMPLES / "sample_ipsec_cisco.yaml").read_text(encoding="utf-8")
    r = preview.preview(text, 1, notation=NOTATION, view="overlay", overlay_id="overlay:nope")
    assert r["svg"] and r["view"] != "overlay"


def _rules(svg: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", re.search(r"<style>(.*?)</style>", svg, re.S)[1]):
        for x in sel.split(","):
            out.setdefault(x.strip(), {}).update(dict(d.split(":", 1) for d in body.split(";") if d and not d.startswith("cursor:")))
    return {k: v for k, v in out.items() if v}


@pytest.mark.parametrize(("view", "kw"), [("concept", {}), ("wide", {}), ("site", {"site": "HQ"}), ("floors", {"site": "HQ"})])
def test_styles_do_not_leak_between_inline_figures(view, kw):
    """1 つのページに図を並べて埋め込むと、<style> は互いに効く。同じ名前のクラスが違う見た目を持たないこと。"""
    m = MODELS["enterprise_sites"]
    a = render(m, notation=NOTATION, view="overlay", overlay_id="overlay:ipsec-backup").svg
    b = render(m, notation=NOTATION, view=view, **kw).svg
    ra, rb = _rules(a), _rules(b)
    for svg, own, other in ((a, ra, rb), (b, rb, ra)):
        used = {"." + c for v in re.findall(r'class="([^"]+)"', svg) for c in v.split()}
        assert not [s for s in used & set(other) if other[s] != own.get(s)]
