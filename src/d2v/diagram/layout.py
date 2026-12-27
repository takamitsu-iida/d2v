"""配置: 意味付けの結果 (SiteGraph) から座標を決める。自前の段に分けた配置 (Sugiyama 法の簡略版)。

- 段 (tier) が上下の位置。段は意味付けで先に決まるので、層の割り当ての計算は要らない
- 段の中の並べ方は重心法で交差を減らす。冗長の組は 1 つの塊として動かし、A 系を左に置く
- 保存した位置 (positions) があれば、並べ方の初めの順に使う (少しの変更で図が大きく動かない)。
  pinned の位置は、計算の結果より優先する (人の手直し)
- 直交の配線のときは、機器を上下の相手の線の出口へ寄せる (_align)。まっすぐ下ろせる線がまっすぐになる。
  直線で描いた図の位置を渡されたときも、人が固定していない機器は寄せ直す (寄せた位置には aligned の印が付く)。
  寄せを済ませた位置のある図は寄せない (機器を動かさない)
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
ALIGN_ROUNDS = 3      # 直交: 機器を相手の線の出口へ寄せる回数 (寄せると出口の並びが変わりうるので、引き直して確かめる)
ALIGN_SWEEPS = 8      # 直交: 1 回の中で、行を上から下・下から上へなぞる回数
ICON_CY = -12         # ノードの中心からアイコンの中心まで


@dataclass
class Placement:
    pos: dict[str, tuple[float, float]]                 # ノードの中心
    routes: dict[int, list[tuple[float, float]]]        # links の添え字 → 折れ点
    rows: list[tuple[str, float, float]]                # (段の ID, 最初の行の y, 最後の行の y)
    band_box: tuple[float, float, float, float] | None  # 管理の帯 (x, y, w, h)
    width: float
    height: float
    origin_x: float                                     # 図の左端 (保存した位置より左に新しい機器を置いたとき負)
    short_ids: dict[str, str]                           # ノードの短い ID
    link_ids: dict[int, str]                            # links の添え字 → L001
    widths: dict[str, float] = field(default_factory=dict)   # 幅が NODE_W と違う機器 (直交の配線で、ポートの多い機器)
    routing: str = "straight"                           # 線の引き方: straight (斜めの直線) | ortho (直交。ortho.py)
    auto: dict[str, Any] = field(default_factory=dict)  # routing="auto" で選んだときの根拠 (線の数と閾値)
    label_at: dict[tuple[int, int], float] = field(default_factory=dict)   # (線, 端 0/1) → インタフェース名の辺からの距離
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


# routing="auto": 描く線 (まとめた後) がこの数までなら直交、超えたら直線。
# 直交は線の数だけ行の間を広げるので、膨らむかどうかは機器の数より線の数で決まる。169 通りの図で比べると、
# 24 本までは面積がほぼ増えず交差も増えない。35 本を超えると、ほとんどの図で面積が 1.3 倍を超えて交差も増える
AUTO_MAX_LINKS = 25


def layout(g: SiteGraph, positions: dict[str, Any] | None = None, *, max_per_row: int = 0,
           routing: str = "straight", auto_max_links: int = AUTO_MAX_LINKS) -> Placement:
    """routing: "straight" (斜めの直線) | "ortho" (直交) | "auto" (図の線の数で決める)。
    auto は、描く線が auto_max_links までなら直交、超えたら直線 (線の少ない図は直交が読みやすく、線の多い図は
    直交だと行の間に線が入りきらず膨らむ)。選んだ根拠は Placement.auto に入る。"""
    if routing != "auto":
        return _layout(g, positions, max_per_row=max_per_row, routing=routing)
    n = len(g.links)
    pl = _layout(g, positions, max_per_row=max_per_row, routing="ortho" if n <= auto_max_links else "straight")
    pl.auto = {"links": n, "max_links": auto_max_links}
    return pl


def _layout(g: SiteGraph, positions: dict[str, Any] | None = None, *, max_per_row: int = 0,
            routing: str = "straight") -> Placement:
    saved = (positions or {}).get("nodes") or {}
    # 直交の配線で行を下へ広げた図の位置は、広げる前の y に戻して読む (段が変わったかどうかを、広げる前の行で比べる)
    back = {round(float(b), 1): float(a) for a, b in (positions or {}).get("rows") or []}
    if back:
        saved = {k: s if s.get("pinned") else {**s, "y": back.get(round(float(s["y"]), 1), s["y"])} for k, s in saved.items()}
    # 直交で、保存した位置が直交の寄せを済ませていない (直線で描いた図の位置、寄せの無い版の位置) ときは、
    # 人が固定していない機器を寄せ直す。並びの順は保存した位置のまま。済ませた印 (aligned) のある位置は動かさない
    realign = routing == "ortho" and bool(saved) and not (positions or {}).get("aligned")
    grown: list[list[float]] = []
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
        if s and realign:        # 折り返した段は行ごとに (x だけで並べると、行をまたいで混ざる)
            return (0, float(s["y"]), float(s["x"]), [])
        return (0, 0.0, float(s["x"]), []) if s else (1, 0.0, 0.0, g.nodes[nid].zone, natural_key(nid))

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

    # 長い段は折り返す (規約の layout.max-per-row)。組は折り返しで分けない
    lines: list[tuple[str, list[str]]] = []
    for t in order:
        ids = rows[t]
        if max_per_row and len(ids) > max_per_row:
            chunk: list[str] = []
            for blk in _blocks(ids, pair_of):
                if chunk and len(chunk) + len(blk) > max_per_row:
                    lines.append((t, chunk))
                    chunk = []
                chunk += blk
            if chunk:
                lines.append((t, chunk))
        else:
            lines.append((t, ids))

    # 直交の配線では、線の出口を一定の間隔で並べられるだけ機器の幅を広げる
    widths: dict[str, float] = {}
    if routing == "ortho":
        from d2v.diagram import ortho
        widths = ortho.node_widths(g, [ids for _, ids in lines], NODE_W)

    def step_of(u: str, v: str) -> float:          # 隣り合う機器の中心の間
        return (widths.get(u, NODE_W) + widths.get(v, NODE_W)) / 2 + GAP_X

    # 座標: 段ごとに左から詰め、上の段の相手の真下に寄せる
    pos: dict[str, tuple[float, float]] = {}
    row_y: dict[str, list[float]] = {}
    for ri, (t, ids) in enumerate(lines):
        y = MARGIN + 30 + ri * ROW_H + NODE_H / 2
        row_y.setdefault(t, []).append(y)
        want = []
        for nid in ids:
            ups = [pos[v][0] for v in adj[nid] if v in pos]
            want.append(sum(ups) / len(ups) if ups else None)
        xs: list[float] = []
        cur = None
        for i, nid in enumerate(ids):
            w = want[i]
            step = step_of(ids[i - 1], nid) if i else 0.0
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

    # 直交の配線: 上下の相手と線の出口の x をそろえ、まっすぐ下ろせる線をまっすぐにする。
    # 出口の位置は相手の並びで決まり、寄せると変わりうるので、数回くり返して折れ曲がりの最も少ない配置を採る
    if routing == "ortho" and (not saved or realign) and pos:
        ys0 = [y for ys in row_y.values() for y in ys]
        # 人が固定した機器は初めからその位置に置き、周りの機器をその位置に合わせて寄せる。
        # 固定した位置は図の座標なので、先に左端をそろえてから寄せる (寄せた後は全体をずらさない)
        pins = {nid: (float(s["x"]), float(s["y"])) for nid, s in saved.items() if nid in pos and s.get("pinned")}
        if pins:
            dx0 = MARGIN + LABEL_W - min(x - widths.get(k, NODE_W) / 2 for k, (x, _) in pos.items())
            pos = {k: pins.get(k) or (round(x + dx0, 1), y) for k, (x, y) in pos.items()}
        best = None
        for k in range(ALIGN_ROUNDS + 1):
            o = ortho.route(g, pos, ys0, set(pins), NODE_W, NODE_H, widths)
            score = (sum(len(p) - 2 for p in o.routes.values()),
                     round(sum(abs(b[0] - a[0]) for p in o.routes.values() for a, b in zip(p, p[1:])), 1), k)
            if best is None or score < best[0]:
                best = (score, pos)
            if k < ALIGN_ROUNDS:
                pos = _align(g, [ids for _, ids in lines], pos, o, pair_of, step_of, pins)
        pos = best[1]

    # 人が動かした位置を優先する
    for nid, s in saved.items():
        if nid in pos and s.get("pinned"):
            pos[nid] = (float(s["x"]), float(s["y"]))

    # 全体を右へずらして左端をそろえる
    if pos:
        minx = min(x - widths.get(k, NODE_W) / 2 for k, (x, _) in pos.items())
        dx = 0.0 if realign and any(s.get("pinned") for s in saved.values()) else MARGIN + LABEL_W - minx
        # 保存する位置と同じ 0.1 の刻みに丸める (保存した位置で描き直しても、線の座標まで同じ図になるように)
        pos = {k: (round(x + dx, 1), y) for k, (x, y) in pos.items()}
    # 保存した位置のある機器はその位置に戻す。図の幅と右の帯は、戻した後の位置から決める
    # (戻す前の仮の配置の幅を使うと、右に余白が付く)
    if realign:
        for nid, s in saved.items():
            if nid in pos and s.get("pinned"):
                pos[nid] = (float(s["x"]), float(s["y"]))
    elif saved and pos:
        pos = _keep_saved(g, pos, saved, adj, row_y, widths)
    maxx = max((x + widths.get(k, NODE_W) / 2 for k, (x, _) in pos.items()), default=MARGIN + LABEL_W + NODE_W / 2)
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

    label_at: dict[tuple[int, int], float] = {}
    if routing == "ortho":
        # 直交の配線 (実験)。線の数だけ行の間を広げるので、座標・段の y・図の高さも受け取り直す
        from d2v.diagram import ortho
        pinned = {nid for nid, s in saved.items() if s.get("pinned")}
        o = ortho.route(g, pos, [y for ys in row_y.values() for y in ys], pinned, NODE_W, NODE_H, widths)
        pos, label_at = o.pos, o.label_at
        grown = [[a, b] for a, b in sorted(o.ymap.items()) if abs(a - b) > 0.05]
        row_y = {t: [o.ymap.get(round(y, 1), y) for y in ys] for t, ys in row_y.items()}
        maxy = max(maxy, max((y for _, y in pos.values()), default=MARGIN) + NODE_H / 2)
        if band_box:
            band_box = (band_box[0], band_box[1], band_box[2], max(band_box[3], maxy - MARGIN + 16))
            maxy = max(maxy, MARGIN + band_box[3])
        routes = {**_detour(_routes(g, pos), pos, g), **o.routes}
    else:
        routes = _detour(_routes(g, pos), pos, g)
    short, lids = _ids(g, positions)
    ox = min(0.0, min((x for x, _ in pos.values()), default=0.0) - NODE_W / 2 - MARGIN - LABEL_W)
    out = Placement(pos=pos, routes=routes,
                    rows=[(t, ys[0], ys[-1]) for t, ys in row_y.items()],
                    band_box=band_box, width=maxx + MARGIN - ox, height=maxy + MARGIN, origin_x=ox,
                    short_ids=short, link_ids=lids, widths=widths, routing=routing, label_at=label_at)
    out.positions = {
        "version": 1,
        "nodes": {nid: {"x": round(x, 1), "y": round(y, 1),
                        "pinned": bool(saved.get(nid, {}).get("pinned"))} for nid, (x, y) in sorted(pos.items())},
        "short-ids": short,
        "link-ids": {g.links[i].id: v for i, v in lids.items()},
    }
    if routing == "ortho":
        out.positions["aligned"] = True        # 直交の寄せを済ませた位置 (次に描くときは動かさない)
    if grown:
        out.positions["rows"] = grown          # 行の y: 広げる前 → 後
    return out


def _align(g: SiteGraph, rows: list[list[str]], pos: dict[str, tuple[float, float]], o: Any,
           pair_of: dict[str, str], step_of, pins: dict[str, tuple[float, float]] | None = None
           ) -> dict[str, tuple[float, float]]:
    """行ごとに、機器を「相手の線の出口の真上・真下」へ寄せる (Sugiyama 法の座標の割り当て。Brandes–Köpf と同じねらい)。
    寄せたい位置は、隣り合う行の相手ごとの「線がまっすぐになる x」の中央値 (奇数なら 1 本がまっすぐ、偶数なら左右対称)。
    行の中の順番と最小の間隔、組の隣り合わせは保ち、寄せたい位置との差の 2 乗の和が最小になる位置を採る。
    pins (人が固定した機器 → 位置) は動かさない。固定した機器へ行く線は機器の中心を結ぶ直線なので、
    相手はその x の真上・真下へ寄せる。同じ行にある固定した機器は、左右の機器が越えない壁にする。"""
    pins = pins or {}
    x = {nid: p[0] for nid, p in pos.items()}
    ends: dict[str, list[tuple[int, str]]] = {}
    for i in sorted(o.direct):
        lk = g.links[i]
        ends.setdefault(lk.a, []).append((i, lk.b))
        ends.setdefault(lk.b, []).append((i, lk.a))

    to_pin: dict[str, list[float]] = {}
    for lk in g.links:
        if lk.kind != "management":
            for u, v in ((lk.a, lk.b), (lk.b, lk.a)):
                if v in pins and u not in pins and u in x:
                    to_pin.setdefault(u, []).append(pins[v][0])

    def want(u: str) -> float | None:
        ts = sorted([x[v] + (o.attach[(i, v)] - pos[v][0]) - (o.attach[(i, u)] - pos[u][0]) for i, v in ends.get(u, ())]
                    + to_pin.get(u, []))
        if not ts:
            return None
        m = len(ts) // 2
        return ts[m] if len(ts) % 2 else (ts[m - 1] + ts[m]) / 2

    def settle(ids: list[str]) -> None:
        free = [n for n in ids if n not in pins]
        if not free:
            return
        y = pos[free[0]][1]
        ids = [n for n in ids if n not in pins or abs(pins[n][1] - y) < 1]      # 行を離れた固定の機器は数えない
        c = [0.0]
        for k in range(1, len(ids)):
            c.append(c[-1] + step_of(ids[k - 1], ids[k]))
        at = {nid: k for k, nid in enumerate(ids)}
        pool: list[list[float]] = []               # [重みつきの和, 重み, 機器の数]。z = x - c は左から右へ減らない
        for blk in _blocks(ids, pair_of):
            ws = [(want(n), at[n]) for n in blk]
            tg = [w - c[k] for w, k in ws if w is not None]
            if tg:
                cur = [sum(tg), float(len(tg)), len(blk)]
            else:                                   # 相手のいない機器は今の位置に (ほかの機器を引っぱらない重みで)
                cur = [sum(x[n] - c[at[n]] for n in blk) / len(blk) * 1e-6, 1e-6, len(blk)]
            pool.append(cur)
            while len(pool) > 1 and pool[-2][0] / pool[-2][1] > pool[-1][0] / pool[-1][1]:
                b = pool.pop()
                pool[-1] = [pool[-1][0] + b[0], pool[-1][1] + b[1], pool[-1][2] + b[2]]
        walls = [(at[n], pins[n][0] - c[at[n]]) for n in ids if n in pins]
        k = 0
        for s, w, n in pool:
            for nid in ids[k:k + int(n)]:
                z = s / w
                if nid in pins:
                    z = pins[nid][0] - c[at[nid]]
                elif walls:
                    lo = max((zp for kp, zp in walls if kp < at[nid]), default=z)
                    hi = min((zp for kp, zp in walls if kp > at[nid]), default=z)
                    z = min(max(z, lo), max(hi, lo))
                x[nid] = z + c[at[nid]]
            k += int(n)

    for _ in range(ALIGN_SWEEPS):
        for ids in rows:
            settle(ids)
        for ids in reversed(rows):
            settle(ids)
    return {nid: (round(x[nid], 1), p[1]) for nid, p in pos.items()}


def _keep_saved(g: SiteGraph, pos: dict[str, tuple[float, float]], saved: dict[str, Any],
                adj: dict[str, set[str]], row_y: dict[str, list[float]] | None = None,
                widths: dict[str, float] | None = None) -> dict[str, tuple[float, float]]:
    """保存した位置のある機器はその位置のまま (段が変わったときは y だけ新しい段)。
    新しい機器は、同じ段の空いている所のうち、相手の x に最も近い所に置く。"""
    out: dict[str, tuple[float, float]] = {}
    for nid, (x, y) in pos.items():
        s = saved.get(nid)
        if s:
            ys = (row_y or {}).get(g.nodes[nid].tier) or []
            same_tier = any(abs(float(s["y"]) - v) < 1 for v in ys)     # 段が変わっていなければ y も前のまま
            out[nid] = (float(s["x"]), float(s["y"]) if s.get("pinned") or same_tier else y)
    step = NODE_W + GAP_X
    for nid in sorted((n for n in pos if n not in out), key=natural_key):
        y = pos[nid][1]
        nb = [out[v][0] for v in adj.get(nid, ()) if v in out]
        want = sum(nb) / len(nb) if nb else pos[nid][0]
        wd = widths or {}
        taken = [(x, (wd.get(nid, NODE_W) + wd.get(o, NODE_W)) / 2 + GAP_X) for o, (x, yy) in out.items() if abs(yy - y) < NODE_H]
        best = None
        for k in range(0, 200):
            for cand in ((want + k * step / 4), (want - k * step / 4)):
                if all(abs(cand - t) >= need - 0.5 for t, need in taken):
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


def _detour(routes: dict[int, list[tuple[float, float]]], pos: dict[str, tuple[float, float]],
            g: SiteGraph) -> dict[int, list[tuple[float, float]]]:
    """段を飛ばす線が、間の段の機器の上を通らないようにする。間の段ごとに、線がその段の機器の箱に
    当たるなら、その段の機器の間の隙間 (か段の両端の外) のうち、線に最も近い所を通る中継点を足す。"""
    rows: dict[float, list[float]] = {}
    for nid, (x, y) in pos.items():
        if not g.nodes[nid].band:
            rows.setdefault(round(y, 1), []).append(x)
    ys = sorted(rows)
    half = NODE_W / 2 - 18          # 箱のうち線が当たると困る幅 (アイコンと文字)
    out: dict[int, list[tuple[float, float]]] = {}
    for i, pts in routes.items():
        if len(pts) != 2:
            out[i] = pts
            continue
        (x1, y1), (x2, y2) = pts
        if abs(y2 - y1) < 1:
            out[i] = pts
            continue
        lo, hi = (y1, y2) if y1 < y2 else (y2, y1)
        mids = [y for y in ys if lo + NODE_H / 2 < y < hi - NODE_H / 2]
        if y1 > y2:
            mids.reverse()
        path = [pts[0]]
        cx, cy = x1, y1
        for k, y in enumerate(mids):
            # 今の点から終点へまっすぐ引いたときの、この段での x
            t = (y - cy) / (y2 - cy) if abs(y2 - cy) > 1e-6 else 0.0
            x = cx + (x2 - cx) * t
            xs = sorted(rows[y])
            if all(abs(x - nx) >= half for nx in xs):
                continue
            gaps = [xs[0] - NODE_W / 2 - 12, xs[-1] + NODE_W / 2 + 12]
            gaps += [(a + b) / 2 for a, b in zip(xs, xs[1:])]
            gx = min(gaps, key=lambda v: (abs(v - x), v))
            path.append((gx, y))
            cx, cy = gx, y
        path.append(pts[1])
        out[i] = path
    return out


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
