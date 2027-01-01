"""直線の配線で、線の番号 (と、その上か下に添えるレイヤーの値) を置く所を決める。

番号は、線の真ん中の右下に置く (ふだんの位置)。同じ所で交わる線のように、番号どうしが重なるときだけ、後から描く線の番号を
線に沿ってずらす (残すほうも、線に掛かっていて、すぐ脇に空きがあれば離す)。ずらす先は、ほかの線より自分の線に近い所を選び、
空きが無ければ、重なる 2 本を組で決める。重なりの無い図は変わらない。直交の配線は ortho.LabelPlacer が決める。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import NamedTuple

Pt = tuple[float, float]
Box = tuple[float, float, float, float]      # (左, 上, 右, 下)
Cost = tuple[int, int, int]                  # _cost の戻り値

ASCENT, DESCENT = 9.0, 2.0                   # 11 px の字の、ベースラインから上と下
VALUE_DY = 13.0                              # 番号とレイヤーの値の、ベースラインの間隔
TOUCH = 1.0                                  # 文字の幅は見込みなので、これ以下の重なりは触れているだけとみなす
GAP = 4.0                                    # ずらした番号と、自分の線との隙間
CLEAR = 3.0                                  # ずらした番号と、ほかの線・文字との隙間
# 線のどこに置くか。真ん中に近い順。両端の近くはインタフェース名と機器があるので使わない
_ALONG = (0.5, *(0.5 + s * k / 100 for k in range(3, 40, 3) for s in (-1, 1)))
_ENDS = tuple(0.5 + s * k / 100 for k in (42, 45, 48) for s in (-1, 1))      # 角を合わせるときは、さらに端まで (機器と名前は fixed でよける)


class Spot(NamedTuple):
    x: float                                 # 番号の左端
    y: float                                 # 番号のベースライン
    vx: float                                # 値の左端
    left: bool = False                       # 線の左に置いた。右端を揃えて描く (字の幅が見込みと違うフォントでも、自分の線から離れず重ならない)


@dataclass
class LineLabel:
    pts: list[Pt]                            # 線の折れ点
    at: Pt                                   # ふだんの位置 (番号と値の文字の左端, 番号のベースライン)
    width: float                             # 番号の幅
    value_width: float = 0.0                 # レイヤーの値の幅 (無ければ 0)
    value_dy: float = -VALUE_DY              # 番号から見た値の位置 (上が負)
    stroke: float = 1.0                      # 線の太さ

    @property
    def home(self) -> Spot:
        return Spot(*self.at, self.at[0])

    def boxes(self, at: Spot) -> list[Box]:
        x, y, vx, _ = at
        out = [text_box(x, y, self.width)]
        if self.value_width:
            out.append(text_box(vx, y + self.value_dy, self.value_width))
        return out


def text_box(x: float, y: float, width: float) -> Box:
    """左端 x、ベースライン y の文字の箱。"""
    return (x, y - ASCENT, x + width, y + DESCENT)


def value_width(text: str) -> float:
    """レイヤーの値 (太字 11 px) の幅の見込み。Chrome の sans-serif (日本語の環境) で測った幅。ほかのフォントは、これより狭い。
    アドレスは点やコロンが細いので、どの字も同じ幅とみなすと外れる。"""
    return sum(3.1 if c in ".,:" else 3.7 if c == " " else 5.7 if c == "/" else 7.8 if c.isdigit() else
               9.0 if c.isupper() else 7.0 if ord(c) < 0x2000 else 11.0 for c in text)


def meet(p: Box, q: Box, pad: float = 0.0) -> bool:
    return p[0] - pad < q[2] and p[2] + pad > q[0] and p[1] - pad < q[3] and p[3] + pad > q[1]


def line_meets(a: Pt, b: Pt, r: Box, pad: float = 0.0) -> bool:
    """線分 a-b が箱に掛かるか。"""
    t0, t1 = 0.0, 1.0
    for p, d, lo, hi in ((a[0], b[0] - a[0], r[0] - pad, r[2] + pad), (a[1], b[1] - a[1], r[1] - pad, r[3] + pad)):
        if abs(d) < 1e-9:
            if not lo < p < hi:
                return False
            continue
        u, v = sorted(((lo - p) / d, (hi - p) / d))
        t0, t1 = max(t0, u), min(t1, v)
    return t0 < t1


def gap_to(pts: list[Pt], r: Box) -> float:
    """折れ線と箱の隙間 (掛かっていれば 0)。"""
    return min((_seg_gap(a, b, r) for a, b in zip(pts, pts[1:])), default=math.inf)


def _seg_gap(a: Pt, b: Pt, r: Box) -> float:
    if line_meets(a, b, r):
        return 0.0
    ends = (math.hypot(max(r[0] - x, 0.0, x - r[2]), max(r[1] - y, 0.0, y - r[3])) for x, y in (a, b))
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    near = []                                # 箱の角から線分まで
    for x in (r[0], r[2]):
        for y in (r[1], r[3]):
            t = min(1.0, max(0.0, ((x - a[0]) * dx + (y - a[1]) * dy) / n)) if n else 0.0
            near.append(math.hypot(a[0] + t * dx - x, a[1] + t * dy - y))
    return min(*ends, *near)


def _may_reach(a: Pt, b: Pt, r: Box, pad: float) -> bool:
    """線分を囲む箱が、r を pad だけ広げた範囲に入るか (入らなければ、隙間は pad 以上)。"""
    return meet((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])), r, pad)


def place(labels: dict[int, LineLabel], fixed: list[Box], bounds: tuple[float, float],
          curves: list[list[Pt]] | None = None) -> dict[int, Spot]:
    """線 → 番号の位置。fixed: よける物 (機器・インタフェース名・LAG の印など)。bounds: 図の左右の端。
    curves: 番号の無い線 (BGP などのセッションの弧) の折れ点。
    ふだんの位置でどの番号とも重ならないものは動かさない。重なるものは、描く順の早いほうを
    ふだんの位置に残す (後のほうに良い空きが無ければ、2 本を組で決め直す)。"""
    home = {i: lb.boxes(lb.home) for i, lb in labels.items()}
    clash = {i for i in labels for j in labels if i != j and _any_meet(home[i], home[j])}
    at = {i: lb.home for i, lb in labels.items()}
    done = {i: home[i] for i in labels if i not in clash}

    def ranked(i: int, others: dict[int, list[Box]]) -> list[tuple[Cost, Spot, list[Box]]]:
        """ふだんの位置と候補を、良い順に。"""
        texts = [b for bs in others.values() for b in bs]
        out = []
        for p in (labels[i].home, *_cands(labels[i])):
            bs = labels[i].boxes(p)
            out.append((_cost(i, bs, labels, texts, fixed, bounds, curves or []), p, bs))
        return sorted(out, key=lambda c: c[0])

    def best(i: int, others: dict[int, list[Box]]) -> tuple[Cost, Spot]:
        return ranked(i, others)[0][:2]

    for i in labels:
        if i not in clash:
            continue
        hit = [j for j, bs in done.items() if _any_meet(home[i], bs)]
        if hit:
            cost, at[i] = best(i, done)
            pair = [j for j in done if _any_meet(home[i], home[j])]
            if any(cost) and len(pair) == 1:         # 良い空きが無い: 重なる相手も動かして、2 本を組で決める
                j = pair[0]
                rest = {k: bs for k, bs in done.items() if k != j}
                now = _plus(cost, _cost(j, done[j], labels, [b for bs in rest.values() for b in bs], fixed, bounds, curves or []))
                found = _best_pair(ranked(i, rest), ranked(j, rest), now)
                if found:
                    at[i], at[j] = found
                    done[j] = labels[j].boxes(at[j])
        elif _cost(i, home[i], labels, [], [], bounds, curves or [])[2]:      # 重ならないが、線に掛かっている: 空きがあれば離す
            cost, spot = best(i, done)
            if not any(cost):
                at[i] = spot
        done[i] = labels[i].boxes(at[i])
    return at


def _plus(p: Cost, q: Cost) -> Cost:
    return (p[0] + q[0], p[1] + q[1], p[2] + q[2])


def _best_pair(ps: list[tuple[Cost, Spot, list[Box]]], qs: list[tuple[Cost, Spot, list[Box]]], now: Cost) -> tuple[Spot, Spot] | None:
    """2 本の候補 (良い順) の組のうち、いちばん良いもの。now より良い組が無ければ None。"""
    found = None
    for cp, p, bp in ps:
        for cq, q, bq in qs:
            cost = _plus(cp, cq)
            if cost >= now:                          # qs は良い順なので、この先はもっと悪い
                break
            cost = _plus(cost, (sum(meet(a, b, CLEAR) for a in bp for b in bq), 0, 0))
            if cost < now:
                now, found = cost, (p, q)
    return found


def _any_meet(ps: list[Box], qs: list[Box]) -> bool:
    return any(meet(p, q, -TOUCH / 2) for p in ps for q in qs)


def _cost(i: int, boxes: list[Box], labels: dict[int, LineLabel], texts: list[Box], fixed: list[Box],
          bounds: tuple[float, float], curves: list[list[Pt]]) -> Cost:
    """小さいほど良い。(番号どうしの重なり, ほかの物との重なり, 掛かる線と、自分の線より近い線)。同じなら、候補の先のもの (線の真ん中に近い)。"""
    me = labels[i]
    mine = min(gap_to(me.pts, r) for r in boxes)
    whole = (min(r[0] for r in boxes), min(r[1] for r in boxes), max(r[2] for r in boxes), max(r[3] for r in boxes))
    lines = 0
    for j, lb in labels.items():
        if j == i:
            continue
        reach = CLEAR + lb.stroke / 2
        near = [(a, b) for a, b in zip(lb.pts, lb.pts[1:]) if _may_reach(a, b, whole, max(reach, mine))]      # 遠い線は先に除く
        lines += sum(1 for a, b in near if any(line_meets(a, b, r, reach) for r in boxes))
        # 番号と値のかたまりが、自分の線のものに見えるか: 自分の線より近い線があれば、その線のものに見える
        lines += any(_seg_gap(a, b, r) < mine for a, b in near for r in boxes)
    lines += sum(1 for c in curves if any(line_meets(a, b, r, CLEAR) for a, b in zip(c, c[1:]) for r in boxes))
    own = sum(1 for a, b in zip(me.pts, me.pts[1:]) if any(line_meets(a, b, r, me.stroke / 2) for r in boxes))
    out = sum(1 for r in boxes if r[0] < bounds[0] or r[2] > bounds[1])
    return (sum(1 for r in boxes for q in texts if meet(r, q, CLEAR)),
            out + sum(1 for r in boxes for q in fixed if meet(r, q, 1.0)), lines + own)


def _cands(lb: LineLabel) -> list[Spot]:
    """線に沿った候補。どれも、文字の全体が線の片側に、すぐ脇に来る。右側を先に。
    左側に置くときは、番号と値の右端を揃える (短い番号だけが自分の線から離れて、隣の線の番号に見えないように)。
    斜めの線には、文字の角を線のすぐ脇に合わせた候補も足す (中心を合わせると、幅の広い文字は線の端の近くの空きに届かない)。"""
    bs = lb.boxes(Spot(0.0, 0.0, 0.0))
    x0, y0, x1, y1 = min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)
    hw, hh = (x1 - x0) / 2, (y1 - y0) / 2
    top, bottom = min(p[1] for p in lb.pts), max(p[1] for p in lb.pts)
    near = GAP + lb.stroke / 2
    middle, corner = [], []
    for t in (*_ALONG, *_ENDS):
        (px, py), (dx, dy) = _along(lb.pts, t)
        nx, ny = (-dy, dx) if (-dy, dx) > (0.0, 0.0) else (dy, -dx)        # 右向き (横の線では下向き) の法線
        slant = min(abs(nx), abs(ny)) > 0.2
        off = hw * abs(nx) + hh * abs(ny) + near

        def add(to: list[Spot], x: float, y: float, left: bool) -> None:
            if slant and not (top <= y + y0 and y + y1 <= bottom):         # 線の上下の端からはみ出すと、機器の名前の横に来る
                return
            to.append(Spot(x + x1 - lb.width, y, x + x1 - lb.value_width, True) if left else Spot(x, y, x))

        for s in (1, -1):
            left = s < 0 and nx > 0.0
            if t not in _ENDS:
                add(middle, px + s * nx * off - hw - x0, py + s * ny * off - hh - y0, left)
            if slant:
                add(corner, px + s * nx * near - (x0 if s * nx > 0 else x1), py + s * ny * near - (y0 if s * ny > 0 else y1), left)
    return middle + corner


def _along(pts: list[Pt], t: float) -> tuple[Pt, Pt]:
    """折れ線の長さの割合 t の点と、そこの向き (単位ベクトル)。"""
    seg = [(a, b, math.dist(a, b)) for a, b in zip(pts, pts[1:])]
    rest = t * sum(L for _, _, L in seg)
    for a, b, L in seg:
        if L > 0 and rest <= L:
            dx, dy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
            return (a[0] + dx * rest, a[1] + dy * rest), (dx, dy)
        rest -= L
    return pts[-1], (0.0, 1.0)
