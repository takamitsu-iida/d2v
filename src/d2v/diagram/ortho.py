"""直交の配線 (実験。layout.routing: ortho)。線を縦・横・縦に引き、同じ隙間を通る線を等間隔に並べる。

- 行と行の間の隙間を、線の横の区間が通る帯にする。帯の中のレーン (高さ) を線ごとに割り当てる
- レーンの順は座標ではなく関係で決める: ある線の縦の区間が別の線の横の区間を横切らない順 (チャネル配線の縦の制約)。
  両立しない組 (もともと交差する線) は、順の早い方を優先する
- 横の区間が重ならない線は同じレーンに入れる。レーンの間隔は一定 (PITCH)。入りきらない隙間は行を下へ広げる
- 段を飛ばす線は、間の段の機器に当たらない縦の通り道 (機器の間か段の外) を 1 本選んで通す。
  遠回りが短く、ほかの線と交わる数の少ない所を選ぶ
- 線の出口は機器の辺に一定の間隔で並べる。並びきらない機器は幅を広げる (node_widths。配置の前に決める)
- 冗長の組の A 系・B 系へ行く線は、ほかの線の順を崩さない範囲で同じレーンにそろえる (左右対称)
- 描くとき (path_d): 折れ点は丸め、横の区間がほかの線の縦の区間と交わる所は弧でまたぐ
- 同じ行の隣どうしの線、管理の帯の機器・人が固定した機器の線は、もとの描き方 (layout._routes) のまま

口: route(g, pos, row_ys, fixed) -> Ortho。pos は行を広げた後の座標。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from d2v.diagram.ports import side_layout
from d2v.diagram.semantics import SiteGraph, natural_key

PITCH = 10.0          # レーンの間隔
RESERVE = 40.0        # 機器の辺からレーンまで (インタフェース名のチップ 2 段の分)
LANE_GAP = 8.0        # 同じレーンに入れる線どうしの横の隙間
LABEL_NEAR = 14.0     # インタフェース名の位置 (機器の辺から)
EPS = 0.5
CORNER = 6.0          # 折れ点の丸みの半径
CROSS_W = 300.0       # 段を飛ばす線の通り道: 交わる線 1 本を、この長さの遠回りと同じに数える (0 なら両端に近い所を選ぶだけ)
HOP = 4.0             # 交差のまたぎ (横の線が縦の線をまたぐ弧) の半径


@dataclass
class Ortho:
    pos: dict[str, tuple[float, float]]
    routes: dict[int, list[tuple[float, float]]]          # 直交で引いた線だけ
    ymap: dict[float, float]                              # 行の y: 広げる前 → 後
    label_at: dict[tuple[int, int], float] = field(default_factory=dict)   # (線, 端 0/1) → 辺からの距離
    attach: dict[tuple[int, str], float] = field(default_factory=dict)     # (線, 機器) → 線の出る x
    direct: set[int] = field(default_factory=set)         # 隣り合う行を結ぶ線 (両端の x がそろえば、まっすぐ下りる)


def _sides(g: SiteGraph, rows: list[list[str]]) -> dict[tuple[str, str], list[str]]:
    """機器の辺 (上・下) ごとに、そこから出る線のインタフェース名。rows は行ごとの機器 (左から)。route と同じ決め方。"""
    at = {nid: (r, k) for r, ids in enumerate(rows) for k, nid in enumerate(ids)}
    out: dict[tuple[str, str], list[str]] = {}
    for lk in g.links:
        if lk.a not in at or lk.b not in at:
            continue
        (ra, ka), (rb, kb) = at[lk.a], at[lk.b]
        if ra == rb:
            if abs(ka - kb) <= 1 or len(rows) < 2:
                continue
            sa = sb = "bottom" if ra + 1 < len(rows) else "top"
        else:
            sa, sb = ("bottom", "top") if ra < rb else ("top", "bottom")
        out.setdefault((lk.a, sa), []).append(lk.a_if)
        out.setdefault((lk.b, sb), []).append(lk.b_if)
    return out


def node_widths(g: SiteGraph, rows: list[list[str]], node_w: float) -> dict[str, float]:
    """線の出口を一定の間隔で並べるのに、もとの幅 node_w では足りない機器の幅。"""
    out: dict[str, float] = {}
    for (nid, _side), names in _sides(g, rows).items():
        need = side_layout(names)[2]
        if need > max(node_w, out.get(nid, 0.0)):
            out[nid] = need
    return out


def route(g: SiteGraph, pos: dict[str, tuple[float, float]], row_ys: list[float], fixed: set[str],
          node_w: float, node_h: float, widths: dict[str, float] | None = None) -> Ortho:
    half = {nid: (widths or {}).get(nid, node_w) / 2 for nid in pos}
    ys = sorted({round(y, 1) for y in row_ys})
    row_of: dict[str, int] = {}
    for nid, (_, y) in pos.items():
        if nid in fixed or g.nodes[nid].band:
            continue
        for k, ry in enumerate(ys):
            if abs(y - ry) < 1:
                row_of[nid] = k
    row_x: dict[int, list[tuple[float, str]]] = {}
    for nid, k in row_of.items():
        row_x.setdefault(k, []).append((pos[nid][0], nid))
    for lst in row_x.values():
        lst.sort()
    order = sorted((i for i, lk in enumerate(g.links) if lk.a in row_of and lk.b in row_of),
                   key=lambda i: natural_key(g.links[i].id))

    # 1) 線ごとの形: どの隙間を通るか、どの辺から出るか、段を飛ばすならどの通り道か
    col_x: dict[str, float] = {}                     # 通り道の鍵 → x (初めは候補の位置。後で空いている所へずらす)
    plan: dict[int, dict] = {}
    # 隙間ごとの、そこを通る線の (上の端の x, 下の端の x)。通り道を選ぶとき、交わる線を数えるのに使う
    through: dict[int, list[tuple[float, float]]] = {}
    for i in order:
        ra, rb = sorted((row_of[g.links[i].a], row_of[g.links[i].b]))
        if rb == ra + 1:
            u, v = (g.links[i].a, g.links[i].b) if row_of[g.links[i].a] == ra else (g.links[i].b, g.links[i].a)
            through.setdefault(ra, []).append((pos[u][0], pos[v][0]))

    def legs(xa: float, xb: float, ra: int, rb: int, x: float) -> list[tuple[int, float, float]]:
        """段を飛ばす線が通り道 x を通るときの、隙間ごとの (隙間, 上の端の x, 下の端の x)。"""
        return [(gp, xa if gp == ra else x, xb if gp == rb - 1 else x) for gp in range(ra, rb)]

    def crossings(xa: float, xb: float, ra: int, rb: int, x: float) -> int:
        """通り道 x を通ると交わる線の数: 同じ隙間で、上の端と下の端の左右が入れ替わる線。"""
        return sum(1 for gp, t, b in legs(xa, xb, ra, rb, x) for t2, b2 in through.get(gp, ())
                   if (t - t2) * (b - b2) < -EPS)

    leg_of: dict[int, list[tuple[int, float, float]]] = {}

    def pick(i: int, p: dict) -> None:
        """段を飛ばす線 i の通り道を選ぶ (選び直すときは、前の通り道を数から外す)。"""
        a, b, ra, rb = p["a"], p["b"], p["ra"], p["rb"]
        for gp, t, bt in leg_of.pop(i, []):
            through[gp].remove((t, bt))
        cost = (lambda x: crossings(pos[a][0], pos[b][0], ra, rb, x)) if CROSS_W else None
        p["col"] = _column(i, a, b, range(ra + 1, rb), pos, row_x, half, col_x, cost)
        x = col_x[p["col"][1]] if p["col"][0] == "x" else pos[p["col"][1]][0]
        leg_of[i] = legs(pos[a][0], pos[b][0], ra, rb, x)
        for gp, t, bt in leg_of[i]:                   # ほかの線が、この線との交差も数える
            through.setdefault(gp, []).append((t, bt))

    for i in order:
        lk = g.links[i]
        a, b = (lk.a, lk.b) if (row_of[lk.a], pos[lk.a][0]) <= (row_of[lk.b], pos[lk.b][0]) else (lk.b, lk.a)
        ra, rb = row_of[a], row_of[b]
        if ra == rb:
            between = [n for x, n in row_x[ra] if pos[a][0] < x < pos[b][0]]
            if not between:
                continue                              # 隣どうしは、もとの水平の線
            if ra + 1 < len(ys):
                plan[i] = {"kind": "u", "a": a, "b": b, "gap": ra, "side": "bottom"}
            elif ra > 0:
                plan[i] = {"kind": "u", "a": a, "b": b, "gap": ra - 1, "side": "top"}
            continue
        p = {"kind": "z", "a": a, "b": b, "ra": ra, "rb": rb, "col": None}
        if rb > ra + 1:
            pick(i, p)
        plan[i] = p
    # ほかの段を飛ばす線の通り道が決まったので、それとの交差も数えて選び直す
    for _ in range(2 if CROSS_W else 0):
        for i, p in plan.items():
            if p["kind"] == "z" and p["col"] is not None:
                pick(i, p)

    # 2) 機器の辺ごとに、線の出る位置 (相手の x の順に広げる)
    far: dict[tuple[str, str], list[tuple[float, int]]] = {}

    def other(p: dict, nid: str) -> float:
        c = p.get("col")
        if c and c[0] == "x":
            return col_x[c[1]]
        return pos[p["b"] if nid == p["a"] else p["a"]][0]

    for i, p in plan.items():
        if p["kind"] == "u":
            far.setdefault((p["a"], p["side"]), []).append((pos[p["b"]][0], i))
            far.setdefault((p["b"], p["side"]), []).append((pos[p["a"]][0], i))
        else:
            far.setdefault((p["a"], "bottom"), []).append((other(p, p["a"]), i))
            far.setdefault((p["b"], "top"), []).append((other(p, p["b"]), i))
    attach: dict[tuple[int, str], float] = {}
    label_at: dict[tuple[int, int], float] = {}
    for (nid, _sd), lst in far.items():
        lst.sort()
        k = len(lst)
        _pre, step, _need = side_layout([g.links[i].a_if if g.links[i].a == nid else g.links[i].b_if for _, i in lst])
        for j, (_, i) in enumerate(lst):
            attach[(i, nid)] = pos[nid][0] + (j - (k - 1) / 2) * step       # 辺の真ん中に、一定の間隔で
            end = 0 if g.links[i].a == nid else 1
            label_at[(i, end)] = LABEL_NEAR

    # 通り道を、ほかの縦の区間 (機器から出る線・ほかの通り道) と重ならない所へずらす
    taken: list[tuple[float, int, int]] = []          # (x, 上の行, 下の行): その行の間を縦に通る
    for i, p in plan.items():
        if p["kind"] == "u":
            r = p["gap"]
            taken += [(attach[(i, p["a"])], r, r + 1), (attach[(i, p["b"])], r, r + 1)]
        elif p["col"] is not None and p["col"][0] == "n":
            taken.append((attach[(i, p["col"][1])], p["ra"], p["rb"]))
            far_end = p["b"] if p["col"][1] == p["a"] else p["a"]
            r = row_of[far_end]
            taken.append((attach[(i, far_end)], r - 1, r) if far_end == p["b"] else (attach[(i, far_end)], r, r + 1))
        else:
            taken += [(attach[(i, p["a"])], p["ra"], p["ra"] + 1), (attach[(i, p["b"])], p["rb"] - 1, p["rb"])]
    for i, p in plan.items():
        if p["kind"] != "z" or p["col"] is None or p["col"][0] != "x":
            continue
        key, ra, rb = p["col"][1], p["ra"], p["rb"]
        xs = [(x, half[n]) for r in range(ra + 1, rb) for x, n in row_x.get(r, [])]
        x0 = col_x[key]
        for k in range(0, 2001):                     # 近い順に。機器の間が埋まっていれば隣の間へ、最後は段の外へ
            x = x0 + ((k + 1) // 2) * PITCH * (1 if k % 2 else -1)
            if all(abs(x - nx) >= hw + 6 for nx, hw in xs) and \
                    all(abs(x - tx) >= PITCH - EPS for tx, lo, hi in taken if lo < rb and ra < hi):
                col_x[key] = x
                break
        taken.append((col_x[key], ra, rb))

    # 3) 隙間ごとの線 (縦の端 2 つと、その間の横の区間)
    def col_of(i: int, c: tuple[str, str]) -> float:
        return attach[(i, c[1])] if c[0] == "n" else col_x[c[1]]

    nets: dict[int, list[tuple[int, float, str, float, str]]] = {}     # 隙間 → (線, x1, 向き1, x2, 向き2)
    for i, p in plan.items():
        if p["kind"] == "u":
            d = "up" if p["side"] == "bottom" else "down"
            nets.setdefault(p["gap"], []).append((i, attach[(i, p["a"])], d, attach[(i, p["b"])], d))
            continue
        xa, xb = attach[(i, p["a"])], attach[(i, p["b"])]
        if p["col"] is None:
            nets.setdefault(p["ra"], []).append((i, xa, "up", xb, "down"))
        else:
            xc = col_of(i, p["col"])
            p["xc"] = xc
            nets.setdefault(p["ra"], []).append((i, xa, "up", xc, "down"))
            nets.setdefault(p["rb"] - 1, []).append((i, xc, "up", xb, "down"))

    # 4) レーンの割り当て
    lane: dict[tuple[int, int], int] = {}             # (隙間, 線) → レーン
    lanes_in: dict[int, int] = {}
    mate = {a: b for a, b in g.pairs} | {b: a for a, b in g.pairs}
    by_ends: dict[frozenset[str], list[int]] = {}
    for i in plan:
        by_ends.setdefault(frozenset((g.links[i].a, g.links[i].b)), []).append(i)
    twin: dict[int, list[int]] = {}                   # 線 → 冗長の組で鏡写しになる線 (A 系の線と B 系の線)
    for i in plan:
        a, b = g.links[i].a, g.links[i].b
        m = frozenset((mate.get(a, a), mate.get(b, b)))
        if m != frozenset((a, b)):
            twin[i] = [j for j in by_ends.get(m, []) if j != i]
    for gp, lst in nets.items():
        lanes_in[gp] = _lanes(gp, lst, lane, twin)

    # 5) 入りきらない隙間は、下の行を広げる
    extra = [0.0] * len(ys)
    for gp in range(len(ys) - 1):
        have = ys[gp + 1] - ys[gp] - node_h + 4
        need = 2 * RESERVE + max(0, lanes_in.get(gp, 0) - 1) * PITCH
        extra[gp + 1] = extra[gp] + max(0.0, need - have)
    ymap = {ry: ry + extra[k] for k, ry in enumerate(ys)}
    out_pos = {nid: ((x, y + extra[row_of[nid]]) if nid in row_of else (x, y)) for nid, (x, y) in pos.items()}
    ny = [ymap[ry] for ry in ys]

    def lane_y(gp: int, i: int) -> float:
        top, bot = ny[gp] + node_h / 2 - 2, ny[gp + 1] - node_h / 2 + 2
        n = lanes_in.get(gp, 1)
        return (top + bot) / 2 + (lane[(gp, i)] - (n - 1) / 2) * PITCH

    # 6) 折れ点
    routes: dict[int, list[tuple[float, float]]] = {}
    for i, p in plan.items():
        if p["kind"] == "u":
            gp = p["gap"]
            edge = (ny[gp] + node_h / 2 - 2) if p["side"] == "bottom" else (ny[gp + 1] - node_h / 2 + 2)
            xa, xb, y = attach[(i, p["a"])], attach[(i, p["b"])], lane_y(gp, i)
            pts = [(xa, edge), (xa, y), (xb, y), (xb, edge)]
        else:
            xa, xb = attach[(i, p["a"])], attach[(i, p["b"])]
            ya, yb = ny[p["ra"]] + node_h / 2 - 2, ny[p["rb"]] - node_h / 2 + 2
            pts = [(xa, ya)]
            if p["col"] is None:
                pts += _jog(xa, xb, lane, p["ra"], i, lane_y)
            else:
                xc = p["xc"]
                pts += _jog(xa, xc, lane, p["ra"], i, lane_y)
                pts += _jog(xc, xb, lane, p["rb"] - 1, i, lane_y)
            pts.append((xb, yb))
        if g.links[i].a != p["a"]:
            pts.reverse()
        routes[i] = _clean(pts)
    return Ortho(pos=out_pos, routes=routes, ymap=ymap, label_at=label_at, attach=attach,
                 direct={i for i, p in plan.items() if p["kind"] == "z" and p["col"] is None})


def _jog(x1: float, x2: float, lane: dict[tuple[int, int], int], gp: int, i: int, lane_y) -> list[tuple[float, float]]:
    if (gp, i) not in lane:
        return []                                     # まっすぐ下りる
    y = lane_y(gp, i)
    return [(x1, y), (x2, y)]


def _clean(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """続けて同じ点と、一直線に並ぶ途中の点を除く。"""
    out: list[tuple[float, float]] = []
    for p in pts:
        if out and abs(out[-1][0] - p[0]) < EPS and abs(out[-1][1] - p[1]) < EPS:
            continue
        while len(out) >= 2 and ((abs(out[-2][0] - out[-1][0]) < EPS and abs(out[-1][0] - p[0]) < EPS) or
                                 (abs(out[-2][1] - out[-1][1]) < EPS and abs(out[-1][1] - p[1]) < EPS)):
            out.pop()
        out.append(p)
    return out


def _column(i: int, a: str, b: str, rows: range, pos: dict[str, tuple[float, float]],
            row_x: dict[int, list[tuple[float, str]]], half: dict[str, float],
            col_x: dict[str, float], cost=None) -> tuple[str, str]:
    """段を飛ばす線の縦の通り道。('n', 機器) はその機器の真下・真上をまっすぐ、('x', 鍵) は機器の間か段の外。
    cost(x) (その x を通ると交わる線の数) があれば、遠回りの長さに、交わる線 1 本あたり CROSS_W を足して比べる。"""
    xs = [(x, half[n]) for r in rows for x, n in row_x.get(r, [])]

    def free(x: float, reach: float = 0.0) -> bool:
        return all(abs(x - nx) >= hw + 8 + reach for nx, hw in xs)

    xa, xb = pos[a][0], pos[b][0]
    cands: list[tuple[float, int, float, tuple[str, str]]] = []
    for rank, nid in enumerate((a, b)):
        if free(pos[nid][0], half[nid]):                # 線の出る位置は機器の中心から左右にずれる
            cands.append((abs(xa - xb), rank, pos[nid][0], ("n", nid)))
    fixed_x = []
    if xs:
        fixed_x += [min(x - hw for x, hw in xs) - 14, max(x + hw for x, hw in xs) + 14]
    for r in rows:
        row = [(x, half[n]) for x, n in row_x.get(r, [])]
        fixed_x += [((p + hp) + (q - hq)) / 2 for (p, hp), (q, hq) in zip(row, row[1:])]
    for x in fixed_x:
        if free(x):
            cands.append((abs(x - xa) + abs(x - xb), 2, x, ("x", "")))
    _, _, x, col = min(cands, key=lambda c: (round(c[0] + (cost(c[2]) * CROSS_W if cost else 0), 3), c[1], c[2]))
    if col[0] == "n":
        return col
    key = f"c{i}"
    col_x[key] = x
    return ("x", key)


def _lanes(gp: int, lst: list[tuple[int, float, str, float, str]], lane: dict[tuple[int, int], int],
           twin: dict[int, list[int]] | None = None) -> int:
    """1 つの隙間の線にレーンを割り当て、レーンの数を返す。まっすぐ下りる線はレーンを使わない。
    twin (冗長の組で鏡写しになる線) は、ほかの線の順を崩さずにできるなら同じレーンにそろえる。"""
    nets = [(i, min(x1, x2), max(x1, x2), ((x1, d1), (x2, d2))) for i, x1, d1, x2, d2 in lst if abs(x1 - x2) >= EPS]
    nets.sort(key=lambda n: (n[1], n[2], n[0]))
    n = len(nets)
    above: list[set[int]] = [set() for _ in range(n)]       # above[v] = v より上に置く線
    for u in range(n):
        for v in range(n):
            if u == v:
                continue
            _, lo, hi, _ = nets[v]
            for x, d in nets[u][3]:
                if lo + EPS < x < hi - EPS:
                    # u の縦の区間が v の横の区間の範囲にある: 上から来るなら u が上、下へ行くなら u が下
                    (above[v] if d == "up" else above[u]).add(u if d == "up" else v)
            for x, d in nets[u][3]:
                for x2, d2 in nets[v][3]:
                    if d == "up" and d2 == "down" and abs(x - x2) < 3:
                        above[v].add(u)                       # 同じ x の縦の区間が重ならないように
    # 上から順に取り出す。輪になったら、残りの制約が最も少ない線を先に置く (その組は交差する)
    left = set(range(n))
    seq: list[int] = []
    while left:
        pick = min(left, key=lambda v: (len(above[v] & left), v))
        seq.append(pick)
        left.discard(pick)
    placed: dict[int, int] = {}
    rows: list[list[tuple[float, float]]] = []
    for v in seq:
        _, lo, hi, _ = nets[v]
        ln = max((placed[u] + 1 for u in above[v] if u in placed), default=0)
        while True:
            if ln >= len(rows):
                rows.append([])
            if not any(lo < h + LANE_GAP and l - LANE_GAP < hi for l, h in rows[ln]):
                break
            ln += 1
        rows[ln].append((lo, hi))
        placed[v] = ln
    # 鏡写しの線を同じレーンにそろえる (A 系の線と B 系の線が左右対称になる)
    idx = {nets[v][0]: v for v in range(n)}
    below: list[set[int]] = [set() for _ in range(n)]
    for v in range(n):
        for u in above[v]:
            below[u].add(v)

    def fits(v: int, ln: int) -> bool:
        _, lo, hi, _ = nets[v]
        return all(placed[u] < ln for u in above[v] if u != v) and all(placed[u] > ln for u in below[v] if u != v) and \
            not any(placed[u] == ln and nets[u][1] < hi + LANE_GAP and lo - LANE_GAP < nets[u][2] for u in range(n) if u != v)

    for v in range(n):
        for j in (twin or {}).get(nets[v][0], []):
            u = idx.get(j)
            if u is None or u < v or placed[u] == placed[v]:
                continue
            lo_v, hi_v = (v, u) if placed[v] < placed[u] else (u, v)      # レーンの数は増やさない: 片方をもう片方へ
            if fits(lo_v, placed[hi_v]):
                placed[lo_v] = placed[hi_v]
            elif fits(hi_v, placed[lo_v]):
                placed[hi_v] = placed[lo_v]
    used = sorted(set(placed.values()))
    for v, ln in placed.items():
        lane[(gp, nets[v][0])] = used.index(ln)
    return len(used)


def path_d(pts: list[tuple[float, float]], others: list[list[tuple[float, float]]],
           corner: float = CORNER, hop: float = HOP) -> str:
    """直交の線の SVG のパス。折れ点は丸め、横の区間がほかの線の縦の区間と交わる所は弧でまたぐ
    (つながっていない交差だと分かるように)。縦・横でない区間のある線は、折れ線のまま。"""
    if any(abs(a[0] - b[0]) > EPS and abs(a[1] - b[1]) > EPS for a, b in zip(pts, pts[1:])):
        return f"M{pts[0][0]:.1f},{pts[0][1]:.1f} " + " ".join(f"L{x:.1f},{y:.1f}" for x, y in pts[1:])
    vert = [(a[0], min(a[1], b[1]), max(a[1], b[1])) for o in others for a, b in zip(o, o[1:]) if abs(a[0] - b[0]) <= EPS]
    n = len(pts)
    seglen = [abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(pts, pts[1:])]
    rad = [0.0] + [min(corner, seglen[k - 1] / 2, seglen[k] / 2) for k in range(1, n - 1)] + [0.0]   # 点ごとの丸み
    out = [f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"]
    for k in range(n - 1):
        (ax, ay), (bx, by) = pts[k], pts[k + 1]
        if abs(ay - by) <= EPS:                       # 横: またぎを入れる
            sg = 1.0 if bx > ax else -1.0
            x0, x1 = ax + sg * (rad[k] + hop + 1), bx - sg * (rad[k + 1] + hop + 1)
            xs = sorted({round(x, 1) for x, y0, y1 in vert if min(x0, x1) <= x <= max(x0, x1) and y0 + 1 < ay < y1 - 1},
                        reverse=sg < 0)
            last = None
            for x in xs:
                if last is not None and abs(x - last) < 2 * hop + 1:
                    continue                          # 近すぎる 2 本目はまたがない (弧が重なる)
                out.append(f"L{x - sg * hop:.1f},{ay:.1f} A{hop:g},{hop:g} 0 0 {1 if sg > 0 else 0} {x + sg * hop:.1f},{ay:.1f}")
                last = x
            ex, ey = bx - sg * rad[k + 1], by
        else:
            sg = 1.0 if by > ay else -1.0
            ex, ey = bx, by - sg * rad[k + 1]
        out.append(f"L{ex:.1f},{ey:.1f}")
        if rad[k + 1] > 0:                            # 次の区間へ、角を丸めて曲がる
            cx, cy = pts[k + 2]
            dx = (cx > bx) - (cx < bx) if abs(cx - bx) > EPS else 0
            dy = (cy > by) - (cy < by) if abs(cy - by) > EPS else 0
            out.append(f"Q{bx:.1f},{by:.1f} {bx + dx * rad[k + 1]:.1f},{by + dy * rad[k + 1]:.1f}")
    return " ".join(out)


class LabelPlacer:
    """線の ID などの文字を、ほかの線・機器・ポートのチップ・先に置いた文字に重ならない所に置く。

    横の区間があれば、その線の上に文字を載せる (線は文字の下で白く抜く)。レーンの間隔は文字の高さより狭いので、
    線の脇には置けない。横の区間が無い (まっすぐ下りる) 線は、縦の区間の右か左、両脇がふさがっていれば
    線の上に縦書き。空いている所が無ければ、重なりの最も少ない所。線を描く順に呼ぶ (先に置いた文字を後の線がよける)。
    """

    H = 12.0          # 文字の高さ

    def __init__(self, pos: dict[str, tuple[float, float]], routes: dict[int, list[tuple[float, float]]],
                 widths: dict[str, float], node_w: float, node_h: float,
                 ends: dict[int, tuple[str, str]] | None = None) -> None:
        self.segs = [(i, min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
                     for i, pts in routes.items() for a, b in zip(pts, pts[1:])]
        # 機器と、その上下のチップの帯
        self.nodes = {n: (x - widths.get(n, node_w) / 2, y - node_h / 2 - 22, x + widths.get(n, node_w) / 2, y + node_h / 2 + 22)
                      for n, (x, y) in pos.items()}
        self.boxes: list[tuple[float, float, float, float]] = []      # 先に置いた文字
        self.routes = routes
        self.ends = ends or {}

    def _hits(self, i: int, r: tuple[float, float, float, float], extra: list[tuple[float, float, float, float]],
              own: bool = False) -> int:
        """own: 線の両端の機器の枠は数えない (隣どうしの機器の間の文字は、両方の枠の幅に入る)。"""
        x0, y0, x1, y1 = r
        skip = self.ends.get(i, ()) if own else ()
        boxes = [b for n, b in self.nodes.items() if n not in skip] + self.boxes + extra
        n = sum(1 for j, a, b, c, d in self.segs if j != i and a < x1 and c > x0 and b < y1 and d > y0)
        n += 3 * sum(1 for a, b, c, d in boxes if a < x1 and c > x0 and b < y1 and d > y0)
        return n

    def place(self, i: int, width: float, extra: list[tuple[float, float, float, float]] | None = None
              ) -> tuple[float, float, str]:
        """線 i の文字 (幅 width) の位置。(x, y, 'middle'|'start'|'end'|'rotate')。y は文字の高さの真ん中。
        'rotate' は (x, y) を中心に、下から上へ読む縦書き。"""
        pts = self.routes[i]
        extra = list(extra or [])
        segs = sorted(zip(pts, pts[1:]), key=lambda s: -(abs(s[0][0] - s[1][0]) + abs(s[0][1] - s[1][1])))
        h = self.H / 2
        cands: list[tuple[tuple[float, float, float, float], tuple[float, float, str]]] = []
        beside: set[int] = set()                      # 線のすぐ上・下の候補 (両端の機器の枠を数えない)
        for (ax, ay), (bx, by) in segs:               # 横の区間: 線の上に載せる
            if abs(ay - by) > EPS:
                continue
            lo, hi = min(ax, bx) + width / 2 + 6, max(ax, bx) - width / 2 - 6
            for t in (0.5, 0.3, 0.7, 0.15, 0.85, 0.0, 1.0):
                if hi < lo:
                    break
                cx = lo + (hi - lo) * t
                cands.append(((cx - width / 2 - 2, ay - h, cx + width / 2 + 2, ay + h), (cx, ay, "middle")))
        for (ax, ay), (bx, by) in segs:               # 縦の区間: 線の右、だめなら左
            if abs(ax - bx) > EPS:
                continue
            lo, hi = min(ay, by) + h + 2, max(ay, by) - h - 2
            for t in (0.5, 0.3, 0.7, 0.15, 0.85):
                if hi < lo:
                    break
                cy = lo + (hi - lo) * t
                cands.append(((ax + 3, cy - h, ax + 7 + width, cy + h), (ax + 5, cy, "start")))
                cands.append(((ax - 7 - width, cy - h, ax - 3, cy + h), (ax - 5, cy, "end")))
        for (ax, ay), (bx, by) in segs:               # すぐ脇がふさがっているとき (LAG の印など): その外側
            if abs(ax - bx) > EPS:
                continue
            lo, hi = min(ay, by) + h + 2, max(ay, by) - h - 2
            if hi >= lo:
                cy = (lo + hi) / 2
                cands.append(((ax + 36, cy - h, ax + 40 + width, cy + h), (ax + 38, cy, "start")))
                cands.append(((ax - 40 - width, cy - h, ax - 36, cy + h), (ax - 38, cy, "end")))
        for (ax, ay), (bx, by) in segs:               # 縦の区間で両脇がふさがっているとき: 線の上に縦書き
            if abs(ax - bx) > EPS:
                continue
            lo, hi = min(ay, by) + width / 2 + 6, max(ay, by) - width / 2 - 6
            for t in (0.5, 0.3, 0.7):
                if hi < lo:
                    break
                cy = lo + (hi - lo) * t
                cands.append(((ax - h, cy - width / 2 - 2, ax + h, cy + width / 2 + 2), (ax, cy, "rotate")))
        for (ax, ay), (bx, by) in segs:               # 横の区間に載せられないとき: 線のすぐ上か下
            if abs(ay - by) > EPS:
                continue
            cx = (ax + bx) / 2
            for dy in (-h - 9, h + 9):
                beside.add(len(cands))
                cands.append(((cx - width / 2 - 2, ay + dy - h, cx + width / 2 + 2, ay + dy + h), (cx, ay + dy, "middle")))
        if not cands:                                 # 斜めの線など: 真ん中の右
            (ax, ay), (bx, by) = segs[0]
            cands.append((((ax + bx) / 2 + 6, (ay + by) / 2 - h, (ax + bx) / 2 + 8 + width, (ay + by) / 2 + h),
                          ((ax + bx) / 2 + 8, (ay + by) / 2, "start")))
        best = None
        for k, (rect, at) in enumerate(cands):
            n = self._hits(i, rect, extra, own=k in beside)
            if best is None or n < best[0]:
                best = (n, rect, at)
            if n == 0:
                break
        assert best is not None
        self.boxes.append(best[1])
        self.last_hits = best[0]
        return best[2]
