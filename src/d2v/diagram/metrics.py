"""物差し: 配置が表記の規約を守っているかと、図としてのきれいさを数える (configbrain2 docs/diagram/design.md 9 章)。

規約: 段の順 (上の段ほど上)・冗長の組 (A 系が左)。きれいさ: 線の交差・ノードの重なり・線の長さ。
安定性: 前の位置と比べて、どれだけ動いたか。
"""

from __future__ import annotations

from typing import Any

from d2v.diagram.layout import NODE_H, NODE_W, Placement
from d2v.diagram.semantics import SiteGraph


def _cross(p1, p2, p3, p4) -> bool:
    def ccw(a, b, c):
        return (c[1] - a[1]) * (b[0] - a[0]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2 = ccw(p3, p4, p1), ccw(p3, p4, p2)
    d3, d4 = ccw(p1, p2, p3), ccw(p1, p2, p4)
    return (d1 * d2 < 0) and (d3 * d4 < 0)


def measure(g: SiteGraph, pl: Placement) -> dict[str, Any]:
    pos = pl.pos
    order = {t: i for i, t in enumerate(g.tiers)}
    # 段の順: 線の両端で、上の段の機器が下にあるもの
    tier_viol = 0
    for lk in g.links:
        a, b = g.nodes.get(lk.a), g.nodes.get(lk.b)
        if not a or not b or a.band or b.band or a.tier == b.tier:
            continue
        hi, lo = (a, b) if order[a.tier] < order[b.tier] else (b, a)
        if pos[hi.id][1] >= pos[lo.id][1]:
            tier_viol += 1
    pair_viol = sum(1 for a, b in g.pairs if a in pos and b in pos and pos[a][0] >= pos[b][0])
    segs = [(i, a, b) for i, pts in pl.routes.items() for a, b in zip(pts, pts[1:])]
    crossings = 0
    for k, (i, a1, a2) in enumerate(segs):
        for j, b1, b2 in segs[k + 1:]:
            la, lb = g.links[i], g.links[j]
            if i == j or {la.a, la.b} & {lb.a, lb.b}:
                continue
            if _cross(a1, a2, b1, b2):
                crossings += 1
    ids = list(pos)
    overlaps = 0
    for k, u in enumerate(ids):
        for v in ids[k + 1:]:
            if abs(pos[u][0] - pos[v][0]) < (pl.widths.get(u, NODE_W) + pl.widths.get(v, NODE_W)) / 2 - 1 and abs(pos[u][1] - pos[v][1]) < NODE_H - 1:
                overlaps += 1
    # 線が両端以外の機器の箱の上を通るもの (段を飛ばす線で起きる)
    hits = 0
    for i, pts in pl.routes.items():
        lk = g.links[i]
        for nid, (x, y) in pos.items():
            if nid in (lk.a, lk.b):
                continue
            hit = False
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                for t in (k / 20 for k in range(0, 21)):
                    px, py = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
                    if abs(px - x) < pl.widths.get(nid, NODE_W) / 2 - 30 and abs(py - y) < NODE_H / 2 - 8:
                        hit = True
                        break
                if hit:
                    break
            hits += hit
    length = sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for p in pl.routes.values() for a, b in zip(p, p[1:]))
    return {"nodes": len(g.nodes), "links": len(g.links), "tier_violations": tier_viol,
            "pair_violations": pair_viol, "crossings": crossings, "overlaps": overlaps, "node_hits": hits,
            "link_length": round(length, 1), "guessed": sum(1 for n in g.nodes.values() if n.guessed)}


def stability(before: dict[str, Any], after: dict[str, Any], *, moved_px: float = 1.0) -> dict[str, Any]:
    """2 つの保存した位置 (render の positions) を比べ、両方にある機器の動いた量を出す。"""
    b, a = before.get("nodes") or {}, after.get("nodes") or {}
    common = sorted(set(b) & set(a))
    d = [((a[k]["x"] - b[k]["x"]) ** 2 + (a[k]["y"] - b[k]["y"]) ** 2) ** 0.5 for k in common]
    return {"common": len(common), "moved": sum(1 for x in d if x > moved_px),
            "mean_shift": round(sum(d) / len(d), 1) if d else 0.0, "max_shift": round(max(d), 1) if d else 0.0}
