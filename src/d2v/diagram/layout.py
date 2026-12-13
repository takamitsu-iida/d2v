"""配置: 意味付けの結果 (SiteGraph) から座標を決める。自前の段に分けた配置 (Sugiyama 法の簡略版)。

- 段 (tier) が上下の位置。段は意味付けで先に決まるので、層の割り当ての計算は要らない
- 段の中の並べ方は重心法で交差を減らす。冗長の組は 1 つの塊として動かし、A 系を左に置く
- 保存した位置 (positions) があれば、並べ方の初めの順に使う (少しの変更で図が大きく動かない)。
  pinned の位置は、計算の結果より優先する (人の手直し)
- 決定論: 同じ入力から同じ座標。並べ替えの同点は ID の自然な順で決める

配置の口: 入力は SiteGraph と保存した位置、出力は Placement (座標と線の折れ点)。
中身の手法を elk.js に差し替えても、描画・位置の保存は変えない (configbrain2 docs/diagram/design.md 6.3.1)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from d2v.diagram.semantics import Link, SiteGraph, natural_key

NODE_W = 132          # ノードの箱 (アイコンと 2 行の文字)
NODE_H = 66
GAP_X = 36
ROW_H = 150
BAND_GAP = 120
MARGIN = 40
LABEL_W = 110         # 左の段の名前
SWEEPS = 4
ICON_CY = -12         # ノードの中心からアイコンの中心まで


@dataclass
class Placement:
    pos: dict[str, tuple[float, float]]                 # ノードの中心
    routes: dict[int, list[tuple[float, float]]]        # links の添え字 → 折れ点
    rows: list[tuple[str, float]]                       # (段の ID, y)
    band_box: tuple[float, float, float, float] | None  # 管理の帯 (x, y, w, h)
    width: float
    height: float
    origin_x: float                                     # 図の左端 (保存した位置より左に新しい機器を置いたとき負)
    short_ids: dict[str, str]                           # ノードの短い ID
    link_ids: dict[int, str]                            # links の添え字 → L001
    positions: dict[str, Any] = field(default_factory=dict)   # 保存する形


def _blocks(row: list[str], pair_of: dict[str, str]) -> list[list[str]]:
    seen: set[str] = set()
    out = []
    for nid in row:
        if nid in seen:
            continue
        mate = pair_of.get(nid)
        if mate and mate in row:
            blk = sorted([nid, mate], key=lambda x: (0 if pair_of.get("@A:" + x) else 1))
            out.append(blk)
            seen.update(blk)
        else:
            out.append([nid])
            seen.add(nid)
    return out


def layout(g: SiteGraph, positions: dict[str, Any] | None = None) -> Placement:
    saved = (positions or {}).get("nodes") or {}
    pair_of: dict[str, str] = {}
    for a, b in g.pairs:
        pair_of[a], pair_of[b] = b, a
        pair_of["@A:" + a] = "A"

    rows: dict[str, list[str]] = {t: [] for t in g.tiers}
    band: list[str] = []
    for n in g.nodes.values():
        if n.band:
            band.append(n.id)
        else:
            rows.setdefault(n.tier or g.tiers[-1], []).append(n.id)
    order = [t for t in g.tiers if rows.get(t)]

    # 初めの順: 保存した x、無ければ (ゾーン, ID の自然な順)
    def init_key(nid: str):
        s = saved.get(nid)
        return (0, float(s["x"]), "", []) if s else (1, 0.0, g.nodes[nid].zone, natural_key(nid))

    for t in order:
        rows[t].sort(key=init_key)

    adj: dict[str, set[str]] = {nid: set() for nid in g.nodes}
    for lk in g.links:
        if lk.kind != "management":
            adj[lk.a].add(lk.b)
            adj[lk.b].add(lk.a)

    # 重心法: 上から下、下から上を繰り返す。保存した位置のある図は初めの順を保つ (動かさない)
    def reorder(t: str, ref: set[str]) -> None:
        idx = {nid: i for r in order for i, nid in enumerate(rows[r])}
        blocks = _blocks(rows[t], pair_of)

        def bary(blk: list[str], pos0: int) -> float:
            xs = [(idx[v] + 0.5) / len(rows[g.nodes[v].tier]) for u in blk for v in adj[u]
                  if v in idx and g.nodes[v].tier in ref]
            return sum(xs) / len(xs) if xs else (pos0 + 0.5) / len(blocks)

        keyed = sorted(((bary(b, i), i, b) for i, b in enumerate(blocks)), key=lambda k: (round(k[0], 6), k[1]))
        rows[t] = [nid for _, _, b in keyed for nid in b]

    if not saved:
        for _ in range(SWEEPS):
            for i, t in enumerate(order[1:], start=1):
                reorder(t, set(order[:i]))
            for i in range(len(order) - 2, -1, -1):
                reorder(order[i], set(order[i + 1:]))
    # ゾーンは段の中でまとめる (色 = ゾーンの図で、同じ色が散らばらないように)。
    # ゾーンの順は、そのゾーンの機器の並びの位置の平均
    if not saved:
        zpos: dict[str, list[float]] = {}
        for t in order:
            for i, nid in enumerate(rows[t]):
                zpos.setdefault(g.nodes[nid].zone, []).append((i + 0.5) / len(rows[t]))
        zrank = {z: (sum(v) / len(v), natural_key(z)) for z, v in zpos.items()}
        for t in order:
            blocks = _blocks(rows[t], pair_of)
            keyed = sorted(enumerate(blocks), key=lambda kb: (zrank[g.nodes[kb[1][0]].zone], kb[0]))
            rows[t] = [nid for _, b in keyed for nid in b]
    # 組は隣どうし、A 系が左
    for t in order:
        rows[t] = [nid for b in _blocks(rows[t], pair_of) for nid in b]

    # 座標: 段ごとに左から詰め、上の段の相手の真下に寄せる
    pos: dict[str, tuple[float, float]] = {}
    step = NODE_W + GAP_X
    for ri, t in enumerate(order):
        y = MARGIN + 30 + ri * ROW_H + NODE_H / 2
        ids = rows[t]
        want = []
        for nid in ids:
            ups = [pos[v][0] for v in adj[nid] if v in pos]
            want.append(sum(ups) / len(ups) if ups else None)
        xs: list[float] = []
        cur = None
        for i, nid in enumerate(ids):
            w = want[i]
            x = (cur + step) if cur is not None else (w if w is not None else 0.0)
            if w is not None and (cur is None or w > cur + step):
                x = w
            # 組の B 系は A 系のすぐ右
            if pair_of.get(nid) and i > 0 and ids[i - 1] == pair_of[nid]:
                x = cur + step
            xs.append(x)
            cur = x
        # 寄せすぎて右に流れた段は、寄せたい位置との差の平均だけ左へ戻す
        ds = [xs[i] - want[i] for i in range(len(ids)) if want[i] is not None]
        if ds:
            shift = sum(ds) / len(ds)
            xs = [x - shift for x in xs]
        else:
            mid = (xs[0] + xs[-1]) / 2
            xs = [x - mid for x in xs]
        for nid, x in zip(ids, xs):
            pos[nid] = (x, y)

    # 人が動かした位置を優先する
    for nid, s in saved.items():
        if nid in pos and s.get("pinned"):
            pos[nid] = (float(s["x"]), float(s["y"]))

    # 全体を右へずらして左端をそろえる
    if pos:
        minx = min(x for x, _ in pos.values()) - NODE_W / 2
        dx = MARGIN + LABEL_W - minx
        pos = {k: (x + dx, y) for k, (x, y) in pos.items()}
    maxx = max((x for x, _ in pos.values()), default=MARGIN + LABEL_W) + NODE_W / 2
    maxy = max((y for _, y in pos.values()), default=MARGIN) + NODE_H / 2

    band_box = None
    if band:
        band.sort(key=natural_key)
        bx = maxx + BAND_GAP
        for i, nid in enumerate(band):
            pos[nid] = (bx + NODE_W / 2 + 16, MARGIN + 30 + NODE_H / 2 + i * (NODE_H + 40))
        for nid, s in saved.items():
            if nid in band and s.get("pinned"):
                pos[nid] = (float(s["x"]), float(s["y"]))
        bh = max(maxy, max(pos[n][1] for n in band) + NODE_H / 2) - MARGIN + 16
        band_box = (bx, MARGIN, NODE_W + 32, bh)
        maxx = bx + NODE_W + 32
        maxy = max(maxy, MARGIN + bh)

    if saved:
        pos = _keep_saved(g, pos, saved, adj)
        maxx = max(maxx, max(x for x, _ in pos.values()) + NODE_W / 2 + (32 if band_box else 0))
        maxy = max(maxy, max(y for _, y in pos.values()) + NODE_H / 2)
    routes = _routes(g, pos)
    short, lids = _ids(g, positions)
    ox = min(0.0, min((x for x, _ in pos.values()), default=0.0) - NODE_W / 2 - MARGIN - LABEL_W)
    out = Placement(pos=pos, routes=routes,
                    rows=[(t, MARGIN + 30 + i * ROW_H + NODE_H / 2) for i, t in enumerate(order)],
                    band_box=band_box, width=maxx + MARGIN - ox, height=maxy + MARGIN, origin_x=ox,
                    short_ids=short, link_ids=lids)
    out.positions = {
        "version": 1,
        "nodes": {nid: {"x": round(x, 1), "y": round(y, 1),
                        "pinned": bool(saved.get(nid, {}).get("pinned"))} for nid, (x, y) in sorted(pos.items())},
        "short-ids": short,
        "link-ids": {g.links[i].id: v for i, v in lids.items()},
    }
    return out


def _keep_saved(g: SiteGraph, pos: dict[str, tuple[float, float]], saved: dict[str, Any],
                adj: dict[str, set[str]]) -> dict[str, tuple[float, float]]:
    """保存した位置のある機器はその位置のまま (段が変わったときは y だけ新しい段)。
    新しい機器は、同じ段の空いている所のうち、相手の x に最も近い所に置く。"""
    out: dict[str, tuple[float, float]] = {}
    for nid, (x, y) in pos.items():
        s = saved.get(nid)
        if s:
            out[nid] = (float(s["x"]), float(s["y"]) if s.get("pinned") else y)
    step = NODE_W + GAP_X
    for nid in sorted((n for n in pos if n not in out), key=natural_key):
        y = pos[nid][1]
        nb = [out[v][0] for v in adj.get(nid, ()) if v in out]
        want = sum(nb) / len(nb) if nb else pos[nid][0]
        taken = [x for x, yy in out.values() if abs(yy - y) < NODE_H]
        best = None
        for k in range(0, 200):
            for cand in ((want + k * step / 4), (want - k * step / 4)):
                if all(abs(cand - t) >= step - 0.5 for t in taken):
                    best = cand
                    break
            if best is not None:
                break
        out[nid] = (best if best is not None else want, y)
    return out    # 左にはみ出しても動かさない (図の原点 origin_x を左へ広げる)


def _routes(g: SiteGraph, pos: dict[str, tuple[float, float]]) -> dict[int, list[tuple[float, float]]]:
    """線の折れ点。線は機器の上の辺・下の辺から出し、同じ辺から出る線は相手の x の順に広げる
    (ポートの位置。インタフェース名が重ならないように)。同じ段の間は下に膨らむ 3 点。"""
    side: dict[tuple[str, str], list[tuple[float, int]]] = {}
    ends: dict[int, tuple[str, str, str, str]] = {}
    for i, lk in enumerate(g.links):
        if lk.a not in pos or lk.b not in pos:
            continue
        (xa, ya), (xb, yb) = pos[lk.a], pos[lk.b]
        if abs(ya - yb) < 1:
            sa, sb = ("right", "left") if xa < xb else ("left", "right")
        else:
            sa, sb = ("bottom", "top") if ya < yb else ("top", "bottom")
        ends[i] = (lk.a, sa, lk.b, sb)
        side.setdefault((lk.a, sa), []).append((xb, i))
        side.setdefault((lk.b, sb), []).append((xa, i))
    attach: dict[tuple[int, str], float] = {}
    span = NODE_W * 0.7
    for (nid, sd), lst in side.items():
        if sd in ("left", "right"):
            for j, (_, i) in enumerate(sorted(lst, key=lambda t: t[1])):
                attach[(i, nid)] = j * 8.0
            continue
        lst.sort(key=lambda t: (t[0], t[1]))
        k = len(lst)
        for j, (_, i) in enumerate(lst):
            attach[(i, nid)] = pos[nid][0] + (0.0 if k == 1 else -span / 2 + span * j / (k - 1))
    routes: dict[int, list[tuple[float, float]]] = {}
    for i, (a, sa, b, sb) in ends.items():
        def pt(nid: str, sd: str) -> tuple[float, float]:
            if sd in ("left", "right"):   # 同じ段の隣どうしは、アイコンの横から水平に
                return (pos[nid][0] + (26 if sd == "right" else -26), pos[nid][1] + ICON_CY + attach[(i, nid)])
            y = pos[nid][1] + (NODE_H / 2 - 2 if sd == "bottom" else -NODE_H / 2 + 2)
            return (attach[(i, nid)], y)
        routes[i] = [pt(a, sa), pt(b, sb)]
    return routes


def _ids(g: SiteGraph, positions: dict[str, Any] | None) -> tuple[dict[str, str], dict[int, str]]:
    """機器とリンクの短い ID (ShowNet 式)。保存したものがあれば変えない。"""
    old_s = dict((positions or {}).get("short-ids") or {})
    old_l = dict((positions or {}).get("link-ids") or {})
    short: dict[str, str] = {}
    used = set(old_s.values())
    n = 1
    for nid in sorted(g.nodes, key=natural_key):
        if nid in old_s:
            short[nid] = old_s[nid]
        elif len(nid) <= 12 and nid not in used:
            short[nid] = nid
        else:
            while f"N{n:03d}" in used:
                n += 1
            short[nid] = f"N{n:03d}"
            used.add(short[nid])
    lids: dict[int, str] = {}
    usedl = set(old_l.values())
    m = 1
    for i, lk in sorted(enumerate(g.links), key=lambda t: natural_key(t[1].id)):
        if lk.id in old_l:
            lids[i] = old_l[lk.id]
            continue
        while f"L{m:03d}" in usedl:
            m += 1
        lids[i] = f"L{m:03d}"
        usedl.add(lids[i])
    return short, lids


def link_by_index(g: SiteGraph, i: int) -> Link:
    return g.links[i]
