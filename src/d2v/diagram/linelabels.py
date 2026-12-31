"""直線の配線で、線の番号 (と、その上か下に添えるレイヤーの値) を置く所を決める。

番号は、線の真ん中の右下に置く (ふだんの位置)。同じ所で交わる線のように、番号どうしが重なるときだけ、後から描く線の番号を
線に沿ってずらす (残すほうも、線に掛かっていて、すぐ脇に空きがあれば離す)。重なりの無い図は変わらない。直交の配線は ortho.LabelPlacer が決める。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Pt = tuple[float, float]
Box = tuple[float, float, float, float]      # (左, 上, 右, 下)
Spot = tuple[float, float, float]            # (番号の左端, 番号のベースライン, 値の左端)

ASCENT, DESCENT = 9.0, 2.0                   # 11 px の字の、ベースラインから上と下
VALUE_DY = 13.0                              # 番号とレイヤーの値の、ベースラインの間隔
TOUCH = 1.0                                  # 文字の幅は見込みなので、これ以下の重なりは触れているだけとみなす
GAP = 4.0                                    # ずらした番号と、自分の線との隙間
CLEAR = 3.0                                  # ずらした番号と、ほかの線・文字との隙間
# 線のどこに置くか。真ん中に近い順。両端の近くはインタフェース名と機器があるので使わない
_ALONG = (0.5, *(0.5 + s * k / 100 for k in range(3, 40, 3) for s in (-1, 1)))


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
        return (*self.at, self.at[0])

    def boxes(self, at: Spot) -> list[Box]:
        x, y, vx = at
        out = [text_box(x, y, self.width)]
        if self.value_width:
            out.append(text_box(vx, y + self.value_dy, self.value_width))
        return out


def text_box(x: float, y: float, width: float) -> Box:
    """左端 x、ベースライン y の文字の箱。"""
    return (x, y - ASCENT, x + width, y + DESCENT)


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


def place(labels: dict[int, LineLabel], fixed: list[Box], bounds: tuple[float, float],
          curves: list[list[Pt]] | None = None) -> dict[int, Spot]:
    """線 → 番号の位置。fixed: よける物 (機器・インタフェース名・LAG の印など)。bounds: 図の左右の端。
    curves: 番号の無い線 (BGP などのセッションの弧) の折れ点。
    ふだんの位置でどの番号とも重ならないものは動かさない。重なるものは、描く順の早いほうを
    ふだんの位置に残す (後のほうに空きが無く、早いほうに空きがあれば逆)。"""
    home = {i: lb.boxes(lb.home) for i, lb in labels.items()}
    clash = {i for i in labels for j in labels if i != j and _any_meet(home[i], home[j])}
    at = {i: lb.home for i, lb in labels.items()}
    done = {i: home[i] for i in labels if i not in clash}

    def best(i: int, others: dict[int, list[Box]]) -> tuple[tuple[int, int, int], Spot]:
        texts = [b for bs in others.values() for b in bs]
        return min(((_cost(i, labels[i].boxes(p), labels, texts, fixed, bounds, curves or []), p) for p in _cands(labels[i])),
                   key=lambda c: c[0])

    for i in labels:
        if i not in clash:
            continue
        hit = [j for j, bs in done.items() if _any_meet(home[i], bs)]
        if hit:
            cost, at[i] = best(i, done)
            if any(cost[:2]) and len(hit) == 1:      # 空きが無い: 重なる相手のほうをずらせば済むなら、そうする
                j = hit[0]
                rest = {k: bs for k, bs in done.items() if k != j}
                cost_j, at_j = best(j, {**rest, i: home[i]})
                if cost_j[:2] < cost[:2]:
                    at[i], at[j] = labels[i].home, at_j
                    done[j] = labels[j].boxes(at_j)
        elif _cost(i, home[i], labels, [], [], bounds, curves or [])[2]:      # 重ならないが、線に掛かっている: 空きがあれば離す
            cost, spot = best(i, done)
            if not any(cost):
                at[i] = spot
        done[i] = labels[i].boxes(at[i])
    return at


def _any_meet(ps: list[Box], qs: list[Box]) -> bool:
    return any(meet(p, q, -TOUCH / 2) for p in ps for q in qs)


def _cost(i: int, boxes: list[Box], labels: dict[int, LineLabel], texts: list[Box], fixed: list[Box],
          bounds: tuple[float, float], curves: list[list[Pt]]) -> tuple[int, int, int]:
    """小さいほど良い。(番号どうしの重なり, ほかの物との重なり, 掛かる線)。同じなら、候補の先のもの (線の真ん中に近い)。"""
    lines = sum(1 for j, lb in labels.items() if j != i for a, b in zip(lb.pts, lb.pts[1:])
                if any(line_meets(a, b, r, CLEAR + lb.stroke / 2) for r in boxes))
    lines += sum(1 for c in curves if any(line_meets(a, b, r, CLEAR) for a, b in zip(c, c[1:]) for r in boxes))
    own = sum(1 for a, b in zip(labels[i].pts, labels[i].pts[1:])
              if any(line_meets(a, b, r, labels[i].stroke / 2) for r in boxes))
    out = sum(1 for r in boxes if r[0] < bounds[0] or r[2] > bounds[1])
    return (sum(1 for r in boxes for q in texts if meet(r, q, CLEAR)),
            out + sum(1 for r in boxes for q in fixed if meet(r, q, 1.0)), lines + own)


def _cands(lb: LineLabel) -> list[Spot]:
    """線に沿った候補。どれも、文字の全体が線の片側に、すぐ脇に来る。右側を先に。
    左側に置くときは、番号と値の右端を揃える (短い番号だけが自分の線から離れて、隣の線の番号に見えないように)。"""
    bs = lb.boxes((0.0, 0.0, 0.0))
    x0, y0, x1, y1 = min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)
    hw, hh = (x1 - x0) / 2, (y1 - y0) / 2
    out = []
    for t in _ALONG:
        (px, py), (dx, dy) = _along(lb.pts, t)
        nx, ny = (-dy, dx) if (-dy, dx) > (0.0, 0.0) else (dy, -dx)        # 右向き (横の線では下向き) の法線
        off = hw * abs(nx) + hh * abs(ny) + GAP + lb.stroke / 2
        for s in (1, -1):
            x, y = px + s * nx * off - hw - x0, py + s * ny * off - hh - y0
            left = s < 0 and nx > 0.0
            out.append((x + x1 - lb.width, y, x + x1 - lb.value_width) if left else (x, y, x))
    return out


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
