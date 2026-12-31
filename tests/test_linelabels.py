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
_TEXT = re.compile(r'<text class="(lid|if|ll)" x="([-\d.]+)" y="([-\d.]+)"[^>]*>([^<]*)</text>')


def _texts(svg: str) -> list[tuple[str, str, linelabels.Box]]:
    """図の文字 (種類, 文字, 箱)。lid: 線の番号、if: インタフェース名、ll: LAG の ×N。"""
    return [(c, unescape(t), linelabels.text_box(float(x), float(y), text_width(unescape(t), CHIP_CHAR)))
            for c, x, y, t in _TEXT.findall(svg) if t]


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
    vals = [linelabels.text_box(float(x), float(y), text_width(t, CHIP_CHAR))
            for x, y, t in re.findall(r'<text class="ly" x="([-\d.]+)" y="([-\d.]+)"[^>]*>([^<]*)</text>', svg)]
    assert len(vals) == 4
    assert not [1 for k, p in enumerate(vals) for q in vals[k + 1:] if linelabels.meet(p, q)]
    assert not _number_overlaps(svg)


def test_numbers_stay_where_they_are_unless_they_overlap():
    a = linelabels.LineLabel([(0, 0), (0, 100)], (8, 62), 31)
    b = linelabels.LineLabel([(100, 0), (100, 100)], (108, 62), 31)
    assert linelabels.place({0: a, 1: b}, [], (-500, 500)) == {0: a.home, 1: b.home}
    touching = linelabels.LineLabel([(31, 0), (31, 100)], (38.8, 62), 31)       # 0.2 だけ触れる: 見込みの誤差のうち
    assert linelabels.place({0: a, 1: touching}, [], (-500, 500)) == {0: a.home, 1: touching.home}
