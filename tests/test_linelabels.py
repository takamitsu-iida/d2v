"""直線の配線の、線の番号の置き場所 (d2v.diagram.linelabels): 番号どうしが重ならない。重ならない図は変えない。"""
from __future__ import annotations

import re
from html import unescape

import pytest

from d2v.diagram import linelabels, load_notation, render, site_ids, views
from d2v.diagram.l2notes import text_width
from d2v.diagram.layers import LAYERS
from d2v.diagram.ports import CHIP_CHAR

from cases import FIXTURE, models

NOTATION = load_notation(FIXTURE)
_TEXT = re.compile(r'<text class="(lid|if|ll|ly)" x="([-\d.]+)" y="([-\d.]+)"([^>]*)>([^<]*)</text>')


def _texts(svg: str) -> list[tuple[str, str, linelabels.Box]]:
    """図の文字 (種類, 文字, 箱)。lid: 線の番号、if: インタフェース名、ll: LAG の ×N、ly: レイヤーの値。"""
    out = []
    for c, x, y, attrs, t in _TEXT.findall(svg):
        if t:
            w = text_width(unescape(t), CHIP_CHAR)
            out.append((c, unescape(t), linelabels.text_box(float(x) - (w if 'text-anchor="end"' in attrs else 0), float(y), w)))
    return out


def _number_overlaps(svg: str) -> list[tuple[str, str]]:
    ids = [(t, b) for c, t, b in _texts(svg) if c == "lid"]
    return [(t, u) for k, (t, p) in enumerate(ids) for u, q in ids[k + 1:] if linelabels.meet(p, q, -0.55)]


def _hq(**kw) -> str:
    return render(models()["ipsec_backup"], notation=NOTATION, site="HQ", routing="straight", **kw).svg


def test_numbers_of_crossing_lines_are_apart():
    """HQ: internet—hq-rt-02 (L002) と wan-main—hq-rt-01 (L003) は真ん中で交わる。番号は重ならず、ほかの文字・線にも掛からない。"""
    d = render(models()["ipsec_backup"], notation=NOTATION, site="HQ", routing="straight")
    texts = _texts(d.svg)
    ids = {t: b for c, t, b in texts if c == "lid"}
    assert set(ids) == {"L001?", "L002?", "L003?", "L004?"}
    assert not _number_overlaps(d.svg)
    for num in ("L002?", "L003?"):
        assert not [t for c, t, b in texts if t != num and linelabels.meet(ids[num], b)]
        assert not [i for i, pts in d.placement.routes.items() for a, b in zip(pts, pts[1:])
                    if linelabels.line_meets(a, b, ids[num], 2.5)]      # 二重線の太さの半分


@pytest.mark.parametrize("name", sorted(models()))
def test_numbers_do_not_overlap_in_any_site(name):
    """サンプルの全体と拠点ごとの図、レイヤーごと。"""
    m = models()[name]
    bad = {}
    for site in [None, *site_ids(m)]:
        for v in views(m, notation=NOTATION, site=site):
            for layer in (None, *LAYERS):
                svg = render(m, notation=NOTATION, site=site, view=v["view"], zone=v["zone"], layer=layer, routing="straight").svg
                if _number_overlaps(svg):
                    bad[f"{v['key']}/{layer}"] = _number_overlaps(svg)
    assert not bad


@pytest.mark.parametrize("aggregate", [True, False])
def test_numbers_do_not_overlap_in_a_dense_diagram(aggregate):
    n = {k: v for k, v in NOTATION.items() if k != "split"}
    assert not _number_overlaps(render(models()["topology_large"], notation=n, routing="straight", aggregate=aggregate).svg)


def test_layer_values_move_with_the_number():
    svg = _hq(layer="l3")
    vals = [b for c, _, b in _texts(svg) if c == "ly"]
    assert len(vals) == 4
    assert not [1 for k, p in enumerate(vals) for q in vals[k + 1:] if linelabels.meet(p, q)]
    assert not _number_overlaps(svg)


def test_numbers_stay_where_they_are_unless_they_overlap():
    a = linelabels.LineLabel([(0, 0), (0, 100)], (8, 62), 31)
    b = linelabels.LineLabel([(100, 0), (100, 100)], (108, 62), 31)
    assert linelabels.place({0: a, 1: b}, [], (-500, 500)) == {0: a.home, 1: b.home}
    touching = linelabels.LineLabel([(31, 0), (31, 100)], (38.8, 62), 31)       # 0.2 だけ触れる: 見込みの誤差のうち
    assert linelabels.place({0: a, 1: touching}, [], (-500, 500)) == {0: a.home, 1: touching.home}


@pytest.mark.parametrize("name", ["ipsec_backup", "ipsec_backup_bgp", "ipsec_backup_static"])
@pytest.mark.parametrize("layer", [None, *LAYERS])
def test_texts_of_crossing_lines_are_next_to_their_own_line(name, layer, monkeypatch):
    """HQ の交差する 2 本: 番号も値 (サブネット) も、ほかの線に載らず、番号と値のかたまりは自分の線にいちばん近い。"""
    seen = []
    orig = linelabels.place

    def spy(labels, *a, **kw):
        at = orig(labels, *a, **kw)
        seen.append((labels, at))
        return at

    monkeypatch.setattr(linelabels, "place", spy)
    render(models()[name], notation=NOTATION, site="HQ", layer=layer, routing="straight")
    (labels, at), = seen
    for i, lb in labels.items():
        gap = {j: min(linelabels.gap_to(o.pts, box) for box in lb.boxes(at[i])) for j, o in labels.items()}
        others = [g for j, g in gap.items() if j != i]
        assert min(others) > 2.5                          # 二重線の太さの半分: 線に載らない
        assert gap[i] < min(others)


def test_gap_to_a_box():
    box = (10.0, 10.0, 20.0, 20.0)
    assert linelabels.gap_to([(0, 15), (30, 15)], box) == 0                     # 掛かる
    assert linelabels.gap_to([(0, 0), (0, 30)], box) == pytest.approx(10)       # 左の脇
    assert linelabels.gap_to([(0, 10), (10, 0)], box) == pytest.approx(50 ** 0.5)     # 角がいちばん近い


def test_texts_on_the_left_are_right_aligned():
    """線の左に置く文字は、右端を線の脇に揃える (広いフォントでも線に重ならず、狭いフォントでも離れない)。"""
    a = linelabels.LineLabel([(0, 0), (0, 100)], (8, 62), 31, 80)
    spots = linelabels._cands(a)
    assert {s.left for s in spots} == {True, False}
    for s in spots:
        num, val = a.boxes(s)
        assert num[2] == pytest.approx(val[2]) and num[2] < 0 if s.left else num[0] == val[0] > 0
