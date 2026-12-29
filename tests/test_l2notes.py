"""L2 の図: 役割の印の札 (ゲートウェイの主・ルート)、番号にしたトランクの VLAN、文字の重なり。"""
from __future__ import annotations

import copy
import re

import pytest

from d2v.diagram import load_notation, ortho, render

from cases import FIXTURE

NOTATION = load_notation(FIXTURE)
VLANS = [100, 101, 200, 201, 202, 900]


def _campus() -> dict:
    """コア 2 台 (LAG) とフロア 2 台のたすき掛け。トランクはどれも同じ長い VLAN の並び。"""
    names = ("core-sw01", "core-sw02", "floor1-sw01", "floor2-sw01")
    dev = [{"device-id": d, "hostname": d, "name": f"Switch {d}", "device-type": "switch",
            "role": "core" if d.startswith("core") else "access"} for d in names]
    pairs = [("core-sw01", "Gi1/0/1", "core-sw02", "Gi1/0/1"), ("core-sw01", "Gi1/0/2", "core-sw02", "Gi1/0/2"),
             ("core-sw01", "Gi1/0/23", "floor1-sw01", "Gi1/0/23"), ("core-sw01", "Gi1/0/24", "floor2-sw01", "Gi1/0/23"),
             ("core-sw02", "Gi1/0/23", "floor1-sw01", "Gi1/0/24"), ("core-sw02", "Gi1/0/24", "floor2-sw01", "Gi1/0/24")]
    conn = [{"connection-id": f"c{i}", "endpoint": [{"device-id": a, "interface-id": x}, {"device-id": b, "interface-id": y}]}
            for i, (a, x, b, y) in enumerate(pairs)]
    trunk = {"l2-mode": "trunk", "native-vlan": 999, "trunk-vlans": [{"vlan-id": v} for v in VLANS]}
    ports = [(d, "Port-channel1") for d in names[:2]] + [(d, p) for a, x, b, y in pairs[2:] for d, p in ((a, x), (b, y))]
    lag = [{"device-id": d, "lag-id": "Port-channel1", "member-interface": [{"interface-id": "Gi1/0/1"}, {"interface-id": "Gi1/0/2"}]}
           for d in names[:2]]
    return {"network-model": {"physical-layer": {"device": dev, "physical-connection": conn},
                              "layer2-layer": {"link-aggregation": lag,
                                               "layer2-interface-config": [{"device-id": d, "interface-id": p, **trunk} for d, p in ports]}}}


def _mark(kind: str, vlans: list[int], every: bool = False) -> dict:
    return {"mark": kind, "vlans": vlans, "all": every}


def _svg(notes: dict | None = None, **kw) -> str:
    return render(_campus(), notation=kw.pop("notation", NOTATION), layer="l2", notes=notes, **{"routing": "ortho", **kw}).svg


def _pills(svg: str) -> list[str]:
    return re.findall(r'<g class="role"><rect[^>]*/><text[^>]*>([^<]*)</text>', svg.split("凡例")[0])


def test_long_trunks_become_numbers_with_a_table():
    for routing in ("ortho", "straight"):
        svg = _svg(routing=routing)
        assert svg.count("T①") == 6 and "T②" not in svg                      # 線 5 本と表の見出し
        assert ">VLAN 100,101,200-202,900 (ネイティブ 999)<" in svg             # 表には省かずに書く
        assert "T 100,101,200-202,900 n999</title>" in svg                       # 線の説明にも
    n = copy.deepcopy(NOTATION)
    del n["layers"]["l2"]["link-max-chars"], n["role-marks"]                    # 前の版の規約でも描ける
    assert "T①" not in _svg({"marks": {"core-sw01": [_mark("stp-root", [100])]}}, notation=n)


def test_labels_do_not_overlap(monkeypatch):
    hits, orig = [], ortho.LabelPlacer.place_all
    monkeypatch.setattr(ortho.LabelPlacer, "place_all", lambda self, items: (orig(self, items), hits.extend(self.hits.values()))[0])
    for notes in (None, {"marks": {"core-sw01": [_mark("gateway-active", [100]), _mark("stp-root", [200])]}}):
        _svg(notes)
    assert len(hits) == 10 and not any(hits)


def test_label_is_next_to_its_own_line():
    """横の線の上・下に置く文字は、間にほかの線を挟まない (隣の線の文字に見えないように)。"""
    routes = {0: [(0.0, 0.0), (200.0, 0.0)], 1: [(0.0, 10.0), (200.0, 10.0)]}
    p = ortho.LabelPlacer({}, routes, {}, 132, 66)
    at = [c[1] for c in p._cands(1, 300) if c[1][2] == "middle"]          # 線より長い文字: 線の上には載らない
    assert at and all(y > 10 for _x, y, _a in at)


def test_pills():
    both = {"marks": {"core-sw01": [_mark("gateway-active", VLANS, True), _mark("stp-root", [*VLANS, 999], True)]}}
    assert _pills(_svg(both)) == ["主・ルート"]                                   # 全部の VLAN で同じ機器: 番号を省いて 1 つに
    assert _pills(_svg({"marks": {"core-sw01": [_mark("gateway-active", [100, 101]), _mark("stp-root", [100, 101])],
                                  "core-sw02": [_mark("gateway-active", [200]), _mark("stp-root", [900])]}})) \
        == ["主・ルート 100,101", "主 200", "ルート 900"]
    svg = _svg({"marks": {"core-sw01": [_mark("gateway-active", [100, 110, 120, 130, 140])]},
                "undecided": [{"mark": "gateway-active", "vlans": [900], "devices": ["core-sw02"]},
                              {"mark": "stp-root", "vlans": [7], "devices": ["other-site"]}]})
    assert _pills(svg) == ["主 100,110 ほか 3"]
    assert "core-sw01 の主" in svg and ">VLAN 100,110,120,130,140<" in svg         # 縮めた分は表に全部
    assert "設計の値から決まらない: VLAN 900" in svg and "VLAN 7<" not in svg      # ほかの拠点の分は出さない
    assert "STP のルート" not in svg                                             # 凡例は使った印だけ


def test_no_notes_no_marks():
    svg = _svg()
    assert 'class="role"' not in svg and "ゲートウェイの主" not in svg and svg == _svg({})


@pytest.mark.parametrize("routing", ["ortho", "straight"])
def test_pills_only_push_the_rows_below(routing):
    """札の分だけ下の段が下がる。区切り線は凡例に掛からず、保存する位置は変わらない。"""
    notes = {"marks": {"core-sw01": [_mark("gateway-active", [100]), _mark("stp-root", [200])]}}
    a, b = (render(_campus(), notation=NOTATION, layer="l2", routing=routing, notes=x) for x in (None, notes))
    assert a.positions == b.positions

    def lines(svg: str) -> list[float]:
        return [float(y) for y in re.findall(r'class="tierline"[^>]* y1="([\d.]+)"', svg)]

    def legend(svg: str) -> float:
        return float(re.search(r'<g transform="translate\([^,]+,([\d.]+)\)"><text[^>]*>凡例', svg).group(1))
    d = [y - x for x, y in zip(lines(a.svg), lines(b.svg))]
    assert len(d) == 2 and d[0] > 0 and abs(d[0] - d[1]) < 0.2
    assert abs(legend(b.svg) - legend(a.svg) - d[0]) < 0.2 and lines(b.svg)[-1] < legend(b.svg)


def _shared(routes: dict[int, list[tuple[float, float]]]) -> list[tuple]:
    """別の線どうしが同じ所を通る区間 (縦どうし・横どうしで、間が 3 未満、1 より長く並ぶもの)。"""
    segs = [(i, a, b) for i, p in routes.items() for a, b in zip(p, p[1:])]
    out = []
    for k, (i, a, b) in enumerate(segs):
        for j, c, d in segs[k + 1:]:
            for x, y in ((0, 1), (1, 0)):
                if i != j and abs(a[x] - b[x]) < 0.5 and abs(c[x] - d[x]) < 0.5 and abs(a[x] - c[x]) < 3 and \
                        min(max(a[y], b[y]), max(c[y], d[y])) - max(min(a[y], b[y]), min(c[y], d[y])) > 1:
                    out.append((i, j, a, b, c, d))
    return out


@pytest.mark.parametrize("layer", [None, "l2"])
def test_crossed_uplinks_do_not_share_a_path(layer):
    """たすき掛け (上下の口の x がそろう): 別の線が同じ所を通らず、1 回だけ、またぎの弧で交わる。どの線も自分の口から口へ。"""
    d = render(_campus(), notation=NOTATION, routing="ortho", layer=layer)
    routes, g = d.placement.routes, d.graph
    assert not _shared(routes)
    ends = {pts[k] for pts in routes.values() for k in (0, -1)}
    assert len(ends) == 2 * len(routes)                                    # 口は線ごとに別
    for i, lk in enumerate(g.links):
        for nid, (x, _y) in ((lk.a, routes[i][0]), (lk.b, routes[i][-1])):
            assert abs(d.placement.pos[nid][0] - x) <= 66
    cross = [(i, j) for i, p in routes.items() for j, q in routes.items() if i != j
             for (ax, ay), (bx, by) in zip(p, p[1:]) for (cx, cy), (dx, dy) in zip(q, q[1:])
             if ay == by and cx == dx and min(ax, bx) < cx < max(ax, bx) and min(cy, dy) < ay < max(cy, dy)]
    assert len(cross) == 1
    paths = re.findall(r'<g class="link".*?<path d="([^"]+)"', d.svg)
    assert sum(p.count(" A4,4 ") for p in paths) == 1


def test_no_sample_shares_a_path():
    """サンプル全部で、直交の線が同じ所を通らない。"""
    from cases import cases
    bad, n = [], 0
    for key, m, kw in cases(NOTATION, routings=("ortho",)):
        if "/-/" not in key or key.endswith("/-/-"):          # 線はレイヤーによらない。オーバーレイの図は配線が別
            continue
        d = render(m, notation=NOTATION, **kw)
        n += 1
        bad += [(key, *s[:2]) for s in _shared(d.placement.routes)]
    assert n > 50 and not bad
