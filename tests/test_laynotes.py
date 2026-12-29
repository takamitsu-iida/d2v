"""レイヤーの図の文字: 収まらない値は短い印 (SVI①・HSRP①・NW①) にして、中身を凡例の下の表に全部書く。黙って落とさない。"""
from __future__ import annotations

import html
import re

import pytest

from d2v.diagram import layers_of, load_notation, ortho, render
from d2v.diagram.l2notes import _trunk, text_width
from d2v.diagram.layers import Detail, LayerInfo
from d2v.diagram.laynotes import SEP, layer_notes

from cases import FIXTURE, models
from test_l2notes import VLANS, _campus

NOTATION = load_notation(FIXTURE)


def _l3(vlans: list[int] = VLANS) -> dict:
    """たすき掛けのコア 2 台に、VLAN ごとの SVI と HSRP。"""
    m = _campus()
    m["network-model"]["layer3-layer"] = {
        "layer3-interface-config": [{"device-id": f"core-sw0{k}", "interface-id": f"Vlan{v}",
                                     "addresses": [{"ip-address": f"10.20.{v % 250}.{k + 1}", "prefix-length": 24}]}
                                    for k in (1, 2) for v in vlans],
        "first-hop-redundancy": [{"device-id": f"core-sw0{k}", "interface-id": f"Vlan{v}", "group-id": v, "protocol": "hsrp",
                                  "virtual-ip-address": f"10.20.{v % 250}.1"} for k in (1, 2) for v in reversed(vlans)]}
    return m


def _visible(svg: str) -> str:
    """図に見える文字だけ (カーソルを合わせたときの説明は除く)。折り返しに左右されないよう、空白を除いてつなぐ。"""
    svg = re.sub(r"<title>.*?</title>|<style>.*?</style>", "", svg, flags=re.S)
    return re.sub(r"\s", "", html.unescape("".join(re.findall(r">([^<>]+)<", svg))))


def _missing(svg: str, info: LayerInfo) -> list[str]:
    """図にも表にも出ていない値。"""
    see = _visible(svg)

    def there(s: str) -> bool:
        return re.sub(r"\s", "", s) in see
    out = [p for t in info.links.values() for p in t.split(" / ")
           if not there(p) and not (info.layer == "l2" and p.startswith("T ") and there(_trunk(p)))]      # 表ではトランクを言葉で書く
    for nid, text in info.nodes.items():
        known = {d.text: d for d in info.details.get(nid, [])}
        for p in filter(None, text.split(SEP)):
            d = known.get(p)
            if there(p) and not (d and d.lossy):
                continue
            full = d.full if d else p.partition("→" if "→" in p else " ")[2] or p      # 印の名前 (先頭の語) を除いた中身
            out += [f"{nid}: {v}" for v in full.split(", ") if not there(v)]
    return out


@pytest.mark.parametrize("routing", ["ortho", "straight"])
def test_long_svi_and_hsrp_go_to_the_table(routing):
    d = render(_l3(), notation=NOTATION, layer="l3", routing=routing)
    see = _visible(d.svg)
    assert "…" not in see and not _missing(d.svg, d.layer)
    for v in VLANS:                                        # VLAN・アドレス・仮想 IP が全部
        for k in (1, 2):
            assert f"VLAN{v}10.20.{v % 250}.{k + 1}/24" in see
        assert f"VLAN{v}10.20.{v % 250}.1" in see
    assert d.svg.count(">SVI① · HSRP①<") == 1 and d.svg.count(">SVI② · HSRP①<") == 1      # 同じ中身は同じ番号
    assert see.index("VLAN10010.20.100.1,") < see.index("VLAN90010.20.150.1")                # 表は VLAN の順


def test_short_values_stay_in_the_figure():
    d = render(_l3([100]), notation=NOTATION, layer="l3", routing="ortho")
    assert ">SVI 100<" in d.svg and ">HSRP 10.20.100.1<" in d.svg and "①" not in d.svg


def test_floors_use_the_same_marks():
    m = _l3()
    for x in m["network-model"]["physical-layer"]["device"]:
        x["location"] = {"building": "A", "floor": "2F" if x["device-id"].startswith("core") else "1F"}
    d = render(m, notation=NOTATION, view="floors", layer="l3")
    assert "SVI①" in d.svg and "…" not in _visible(d.svg) and not _missing(d.svg, d.layer)


def test_labels_do_not_overlap(monkeypatch):
    """機器の下の文字の分だけ下の段が下がり、線の番号が口の名前・機器の文字・ほかの線に掛からない。"""
    hits, orig = [], ortho.LabelPlacer.place_all
    monkeypatch.setattr(ortho.LabelPlacer, "place_all", lambda self, items: (orig(self, items), hits.extend(self.hits.values()))[0])
    for vs in (VLANS, [100]):
        d = render(_l3(vs), notation=NOTATION, layer="l3", routing="ortho")
        rows = sorted({float(y) for y in re.findall(r'class="lyn?[^"]*" x="[^"]+" y="([\d.]+)"', d.svg)})
        chips = [float(y) for y in re.findall(r'<g class="port"><title>[^<]*</title><rect x="[^"]+" y="([\d.]+)"', d.svg)]
        assert rows and min(y for y in chips) > max(rows)                       # コアの文字の下に口の名前
    assert len(hits) == 10 and not any(hits)
    a, b = (render(_l3(vs), notation=NOTATION, layer=x, routing="ortho") for vs, x in ((VLANS, None), (VLANS, "l3")))
    assert a.positions == b.positions                                             # 保存する位置は変えない


def test_marks_any_layer():
    """どのレイヤーでも: 長いものから印に。欠ける値 (lossy) は短くても印に。行が足りなくても落とさない。"""
    info = LayerInfo("routing", nodes={"r1": "OSPF 1 · BGP AS65000 · eBGP→AS1 ほか 1", "r2": "OSPF 1", "r3": SEP.join(f"値{c} {'x' * 30}" for c in "abcdefgh")},
                     links={0: "OSPF a0", 1: "OSPF a0 / OSPF a100 / biz-internet"})
    info.details["r1"] = [Detail("eBGP→AS1 ほか 1", "eBGP", "192.0.2.1 (AS1), 192.0.2.2 (AS2)", lossy=True)]
    ln = layer_notes(info, NOTATION)
    assert SEP.join(ln.nodes["r1"]) == "OSPF 1 · BGP AS65000 · eBGP①" and ln.nodes["r2"] == ["OSPF 1"]
    assert SEP.join(ln.nodes["r3"]) == SEP.join(f"値{c}①" for c in "abcdefgh")
    assert ln.refs == {1: "経路①"}
    t = dict(ln.table)
    assert t["eBGP①"] == "192.0.2.1 (AS1), 192.0.2.2 (AS2)" and t["経路①"] == info.links[1] and t["値h①"] == "x" * 30


SAMPLES = models()


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_samples_drop_nothing(name):
    """サンプル全部のレイヤーで、モデルから読んだ値が図か表に必ず出る。"""
    m = SAMPLES[name]
    for layer in layers_of(m):
        d = render(m, notation=NOTATION, layer=layer)
        if not d.layer.empty:
            assert not _missing(d.svg, d.layer), layer


def test_legend_names_do_not_reach_the_next_mark():
    svg = render(_l3(), notation=NOTATION, layer="l3", routing="ortho").svg
    leg = svg[svg.index(">凡例"):]
    marks = [(float(x), float(y)) for x, y in re.findall(r'<g transform="translate\(([\d.]+),([\d.]+)\)">', leg)]
    names = [(float(x), float(y) - 4, t) for x, y, t in re.findall(r'</g><text x="([\d.]+)" y="([\d.]+)">([^<]+)</text>', leg)]
    assert any("に入る" in t for *_, t in names)
    for x, y, t in names:
        assert not [mx for mx, my in marks if my == y and x < mx and mx - 16 < x + text_width(t, 6.6)], t
