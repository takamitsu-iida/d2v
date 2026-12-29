"""フロアの 2.5D (設計 6.5、表記の規約 view-2_5d)。建物ごとにフロアの面を斜めにして下から積み、建物を横に並べる。

- 選べるのは、同じ建物の機器が 2 つ以上のフロアに分かれている建物だけ (floor_buildings)。既定は 2D
- 面の中は 2D のまま (段の順に左から並べる)。視点は固定、文字は水平
- フロアをまたぐ線は縦の線 (links.riser)、建物の間の線は横の線 (links.inter-building)
- フロアの無い機器は「フロア不明」の面 (一番上、点線、注意)
- 面に data-floor="<建物>|<フロア>" を付ける (使う側がクリックでそのフロアの 2D の図を開く)。機器には data-on (載る面)
- layer を付けると 2D と同じレイヤーの色・値・セッションを重ねる。経路の強調は使う側 (data-host・data-link) で
"""

from __future__ import annotations

import math
from typing import Any

from d2v.diagram.l2notes import l2_notes
from d2v.diagram.layout import ICON_CY
from d2v.diagram.semantics import NO_FLOOR, SiteGraph, floor_of, natural_key
from d2v.diagram.svg import FONT, STATUS_ORDER, _bw_text, _e, _icon, _legend, _pills, _shape_key, _trim, _width

_D = dict[str, Any]
SLOT = 150            # 面の中の機器の間隔
PLANE_H = 78          # 面の見かけの高さ (奥行き × scale-y)
PAD = 60              # 面の左右の余白
LABEL_W = 70          # 左のフロアの名前
TOP = 56


def floor_buildings(g: SiteGraph) -> list[str]:
    """2.5D を選べる建物 (機器が 2 つ以上のフロアに分かれている。フロア不明は数えない)。"""
    floors: dict[str, set[str]] = {}
    for nid, n in g.nodes.items():
        if n.kind == "external":
            continue
        b, f, _lv = floor_of(g, nid)
        if f != NO_FLOOR:
            floors.setdefault(b, set()).add(f)
    return sorted((b for b, fs in floors.items() if len(fs) >= 2), key=natural_key)


def render_floors(g: SiteGraph, notation: _D, *, overlay: dict[str, Any] | None = None, title: str = "",
                  layer: Any = None) -> tuple[str, list[str]]:
    """2.5D の SVG と注意。建物ごとに積み、横に並べる (2 フロア以上の建物と、そこへつながる建物・外の網)。
    layer (layers.LayerInfo) があれば、2D と同じくレイヤーに入る機器・線だけをレイヤーの色にし、値とセッションを重ねる。"""
    overlay = overlay or {}
    spec = notation.get("view-2_5d") or {}
    proj = spec.get("projection") or {}
    skew = math.radians(float(proj.get("skew-deg", 30)))
    pitch = float(spec.get("plane-gap", 140))
    dx = PLANE_H * math.tan(skew) * 1.6          # 面の奥の辺を右へずらす量
    pal, shapes, links_n = notation["palettes"], notation["shapes"], notation["links"]
    lkey = ("overlay" if layer.layer.startswith("vrf:") else layer.layer) if layer is not None else ""
    lcol = (pal.get("layer") or {}).get(lkey, "#0072B2") if layer is not None else ""
    off = str((notation.get("layers") or {}).get("off-color") or "#c8c8c8")
    neutral, marks = pal["neutral"], notation.get("status-marks") or {}
    warnings: list[str] = []
    tiers = {t: i for i, t in enumerate(g.tiers)}

    where = {nid: floor_of(g, nid) for nid, n in g.nodes.items() if n.kind != "external"}
    blds = sorted({b for b, _f, _l in where.values()}, key=natural_key)
    unknown = sorted((nid for nid, (b, f, _l) in where.items() if f == NO_FLOOR), key=natural_key)
    if unknown:
        warnings.append(f"フロアの無い機器 {', '.join(unknown)} を「{NO_FLOOR}」の面にまとめた")

    # 建物ごとのフロア (下から: floor-level の小さい順、無ければ名前の順。フロア不明は一番上)
    planes: dict[str, list[tuple[str, int | None]]] = {}
    for b in blds:
        fl = {(f, lv) for bb, f, lv in where.values() if bb == b}
        known = sorted((x for x in fl if x[0] != NO_FLOOR),
                       key=lambda x: (x[1] if x[1] is not None else 10 ** 6, natural_key(x[0])))
        planes[b] = known + ([(NO_FLOOR, None)] if any(f == NO_FLOOR for f, _ in fl) else [])
    nmax = max(len(v) for v in planes.values()) if planes else 0
    has_ext = any(n.kind == "external" for n in g.nodes.values())
    y0 = TOP + (110 if has_ext else 0)

    # 面と機器の位置
    pos: dict[str, tuple[float, float]] = {}
    plane_of_floor: dict[tuple[str, str], tuple[float, float, float]] = {}
    bld_right: dict[str, float] = {}
    plane_box: list[tuple[str, str, float, float, float]] = []    # (建物, フロア, x, y, 幅)
    x = LABEL_W + 20.0
    for b in blds:
        per = {f: sorted((nid for nid, (bb, ff, _l) in where.items() if bb == b and ff == f),
                         key=lambda i: (tiers.get(g.nodes[i].tier, 99), natural_key(i))) for f, _ in planes[b]}
        w = max(2 * PAD + SLOT * max(1, max(len(v) for v in per.values())), 360)
        for k, (f, _lv) in enumerate(planes[b]):
            # 一番下のフロアを一番下に (k=0 が下)。建物ごとにフロアの数が違っても、下をそろえる
            py = y0 + (nmax - 1 - k) * pitch
            plane_box.append((b, f, x, py, w))
            plane_of_floor[(b, f)] = (x, py, w)
            ids = per[f]
            start = x + (w - SLOT * len(ids)) / 2 + SLOT / 2
            for i, nid in enumerate(ids):
                u = start + i * SLOT
                pos[nid] = (u + dx * 0.45, py + PLANE_H * 0.55)
        bld_right[b] = x + w + dx
        x += w + dx + 70
    ext = sorted((nid for nid, n in g.nodes.items() if n.kind == "external"), key=natural_key)
    for i, nid in enumerate(ext):
        pos[nid] = (LABEL_W + 20 + PAD + i * SLOT + dx * 0.45, TOP + 40)
    width = max(x, LABEL_W + 40 + SLOT * len(ext)) + 20
    height = y0 + nmax * pitch + 10

    out: list[str] = []
    used: dict[str, set] = {"shape": set(), "link": set(), "zone": set(), "status": set(), "width": set()}
    # 面 (下から描く)
    for b, f, px, py, w in sorted(plane_box, key=lambda r: -r[3]):
        unk = f == NO_FLOOR
        pts = f"{px},{py + PLANE_H} {px + w},{py + PLANE_H} {px + w + dx},{py} {px + dx},{py}"
        dash = ' stroke-dasharray="6 4"' if unk else ""
        out.append(f'<g class="plane" data-floor="{_e(b)}|{_e(f)}"><title>{_e(" ".join(x for x in (b, f) if x))} (クリックでこのフロアの図)</title>'
                   f'<polygon points="{pts}" fill="#f3f6fa" fill-opacity="0.92" stroke="#9aa5b5" stroke-width="1.2"{dash}/>'
                   f'<text class="fl" x="{px - 8:.1f}" y="{py + PLANE_H / 2 + 4:.1f}">{_e(f)}{" ⚠" if unk else ""}</text></g>')
    for b in blds:
        bx = next(r[2] for r in plane_box if r[0] == b)
        out.append(f'<text class="bl" x="{bx + dx:.1f}" y="{y0 - 14:.1f}">{_e(b or "(建物なし)")}</text>')

    crowd: dict[tuple[str, str], int] = {}
    for b0, f0, _l in where.values():
        crowd[(b0, f0)] = crowd.get((b0, f0), 0) + 1

    lane: dict[tuple[str, str], int] = {}
    gap_used: dict[str, list[str]] = {}
    back: dict[tuple[str, str], int] = {}
    side: dict[float, list[str]] = {}

    ln = l2_notes(layer, notation)            # L2: 役割の印の札と、番号にしたトランクの VLAN

    # 線 (面の上に、機器の下に)
    for li, lk in enumerate(g.links):
        if lk.a not in pos or lk.b not in pos:
            continue
        fa, fb = where.get(lk.a), where.get(lk.b)
        kind = lk.kind if lk.kind in links_n else "physical"
        if fa and fb and fa[0] != fb[0]:
            kind = "inter-building" if "inter-building" in links_n else kind
        elif fa and fb and fa[1] != fb[1] and kind in ("physical", "lag"):
            kind = "riser" if "riser" in links_n and kind == "physical" else kind
        sp = links_n.get(kind) or {}
        used["link"].add(kind)
        w = float(sp.get("width-fixed") or _width(notation, lk.mbps))
        if not sp.get("width-fixed"):
            used["width"].add(w)
        color = sp.get("color") or neutral["line"]
        if layer is not None:
            color = lcol if li in layer.links else off
        (x1, y1), (x2, y2) = pos[lk.a], pos[lk.b]
        y1, y2 = y1 + ICON_CY, y2 + ICON_CY
        pat = sp.get("pattern", "solid")
        da = {"dashed": ' stroke-dasharray="6 4"', "dotted": ' stroke-dasharray="1.5 3"'}.get(pat, "")
        if kind == "riser" or (fa and fb and fa[1] != fb[1] and kind == "lag"):
            # フロアをまたぐ線は縦 (縦の幹線が一目で分かる)。縦の部分は機器の多いフロアの機器の真上・真下に置き、
            # 横の部分は機器の少ないフロアに置く (機器の多いフロアの線と重ねない)
            ca, cb = crowd.get(fa[:2], 0), crowd.get(fb[:2], 0)
            (vx, vy), (hx, hy) = ((x1, y1), (x2, y2)) if ca >= cb else ((x2, y2), (x1, y1))
            # 間のフロアの機器の上を通るなら、縦の部分を脇の通り道へずらす (機器と重ねない)
            lo, hi = sorted((vy, hy))
            lx = vx
            for k in range(1, 8):
                if not any(lo + 5 < p[1] + ICON_CY < hi - 5 and abs(p[0] - lx) < 32 for n, p in pos.items()
                           if n not in (lk.a, lk.b)):
                    break
                lx = vx + 40 * k + 4 * len(side.setdefault(vx, []))
            if lx != vx:
                side[vx].append(lk.id)
                pts = [(vx, vy), (lx, vy), (lx, hy), (hx, hy)]
            else:
                pts = [(vx, vy), (vx, hy), (hx, hy)] if abs(vx - hx) > 2 else [(vx, vy), (hx, hy)]
        elif fa and fb and fa[0] != fb[0]:
            # 建物の間: 面の手前の通り道へ下り、建物の間の隙間で高さを変え、相手の面の通り道から上がる (横の線)
            ka = lane.setdefault(fa[:2], 0)
            kb = lane.setdefault(fb[:2], 0)
            lane[fa[:2]] += 1
            lane[fb[:2]] += 1
            ca_y = _front(plane_of_floor[fa[:2]]) - 5 * ka
            cb_y = _front(plane_of_floor[fb[:2]]) - 5 * kb
            left, right = (fa, fb) if x1 < x2 else (fb, fa)
            gx = bld_right[left[0]] + 35 + 5 * len(gap_used.setdefault(left[0], []))
            gap_used[left[0]].append(lk.id)
            pts = [(x1, y1), (x1, ca_y), (gx, ca_y), (gx, cb_y), (x2, cb_y), (x2, y2)]
        elif fa and fb and fa == fb and _between(pos, where, fa, x1, x2, lk):
            # 同じ面で、間に機器がある: 面の奥の通り道を通る (手前は建物の間の線に使う)
            k = back.setdefault(fa[:2], 0)
            back[fa[:2]] += 1
            cy = plane_of_floor[fa[:2]][1] + 9 + 5 * k
            pts = [(x1, y1), (x1, cy), (x2, cy), (x2, y2)]
        else:
            pts = [(x1, y1), (x2, y2)]
        d = "M" + " L".join(f"{px:.1f},{py:.1f}" for px, py in pts)
        mx, my = _mid(pts)
        lab = (f'<text class="ly" x="{mx + 6:.1f}" y="{my - 4:.1f}" fill="{lcol}">{_e(ln.refs.get(li) or _trim(layer.links[li], 26))}</text>'
               if layer is not None and layer.links.get(li) else "")
        tip = f"{lk.id}: {lk.a} {lk.a_if} — {lk.b} {lk.b_if}".strip() + (f" {_bw_text(lk.mbps)}" if lk.mbps else "") \
            + (f" {layer.links[li]}" if li in ln.refs else "")
        extra = (f'<text class="ll" x="{mx + 6:.1f}" y="{my + 12:.1f}">×{lk.members}</text>' if lk.members > 1 else "") + lab
        out.append(f'<g class="link" data-link="{_e(lk.id)}" data-kind="{kind}"><title>{_e(tip)}</title>'
                   f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w:.1f}"{da}/>{extra}</g>')

    # レイヤーのセッション (BGP・L3VPN): 機器の間の点線の弧 (上へ膨らませる)
    if layer is not None:
        for a, b, lab in layer.sessions:
            if a not in pos or b not in pos:
                continue
            (x1, y1), (x2, y2) = pos[a], pos[b]
            y1, y2 = y1 + ICON_CY - 14, y2 + ICON_CY - 14
            mx, my = (x1 + x2) / 2, min(y1, y2) - 30 - abs(x2 - x1) / 8
            out.append(f'<g class="session"><title>{_e(f"{lab}: {a} — {b}")}</title>'
                       f'<path d="M{x1:.1f},{y1:.1f} Q{mx:.1f},{my:.1f} {x2:.1f},{y2:.1f}" fill="none" stroke="{lcol}" '
                       f'stroke-width="1.6" stroke-dasharray="5 4"/>'
                       f'<text class="ly lyn" x="{mx:.1f}" y="{(my + min(y1, y2)) / 2 - 2:.1f}" fill="{lcol}">{_e(lab)}</text></g>')
        if layer.sessions:
            used["status"].add("__session")

    # 機器 (文字は水平)
    for nid in sorted(pos, key=natural_key):
        n = g.nodes[nid]
        cx, cy = pos[nid]
        sk = _shape_key(n, shapes)
        used["shape"].add(sk)
        st = [s for s in STATUS_ORDER if s in ((overlay.get(nid) or {}).get("status") or [])]
        used["status"].update(st)
        badge = "".join(f'<circle class="badge" cx="{cx + 22 - k * 17:.1f}" cy="{cy + ICON_CY - 18:.1f}" r="7.5"/>'
                        f'<text class="bt" x="{cx + 22 - k * 17:.1f}" y="{cy + ICON_CY - 14:.1f}">{_e((marks.get(s) or {}).get("badge", "?"))}</text>'
                        for k, s in enumerate(st))
        attrs = f'data-host="{_e(nid)}"' if n.kind == "device" else f'data-external="{_e(nid)}"'
        if nid in where:                           # どの面の機器か (使う側が経路の通るフロアを引く)
            attrs += f' data-on="{_e(where[nid][0])}|{_e(where[nid][1])}"'
        icon = (f'<g transform="translate(5,-5)" opacity="0.6">{_icon(shapes.get(sk) or {}, cx, cy + ICON_CY)}</g>'
                if n.kind == "aggregate" else "") + _icon(shapes.get(sk) or {}, cx, cy + ICON_CY)
        name = n.name if n.kind != "device" else nid
        stroke = (lcol if nid in layer.nodes else off) if layer is not None else neutral["frame"]
        lyl = (f'<text class="ly lyn" x="{cx:.1f}" y="{cy + 32:.1f}" fill="{lcol}">{_e(_trim(layer.nodes[nid], 28))}</text>'
               if layer is not None and layer.nodes.get(nid) else "")
        out.append(f'<g class="node" {attrs}><title>{_e(nid)}{(" (" + _e(n.name) + ")") if n.name and n.name != nid else ""}{_e("".join(chr(10) + t for t in ln.tips.get(nid, [])))}</title>'
                   f'<g class="icon" stroke="{stroke}" color="{stroke}" fill="{neutral["fill"]}" stroke-width="1.8">{icon}</g>{badge}'
                   f'<text class="nl" x="{cx:.1f}" y="{cy + 19:.1f}">{_e(_trim(name, 22))}</text>{lyl}{_pills(ln.pills.get(nid, []), cx, cy + (37 if lyl else 24), lcol)}</g>')

    legend, lh = _legend(notation, used, {}, width, layer=(layer.layer, lcol, off) if layer is not None else None,
                         roles=ln.marks, table=ln.table)
    style = (f"text{{font-family:{(notation.get('text') or {}).get('font', 'sans-serif')},'Noto Sans JP',sans-serif;"
             f"font-size:{FONT}px;fill:{neutral['text']}}}.nl,.bt{{text-anchor:middle}}.nl{{font-weight:bold}}"
             f".fl{{text-anchor:end;font-weight:bold;fill:#555}}.bl{{font-weight:bold;font-size:{FONT + 2}px}}"
             f".ll{{fill:#444}}.mk{{stroke-width:1.4}}.badge{{fill:#fff;stroke:{neutral['text']};stroke-width:1.2}}"
             f".bt{{font-weight:bold}}.node,.plane{{cursor:pointer}}.ly{{font-weight:bold;font-size:{FONT - 1}px}}.lyn{{text-anchor:middle}}")
    h = height + lh + 20
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" class="d2v-diagram d2v-2_5d" viewBox="0 0 {width:.0f} {h:.0f}" '
            f'width="{width:.0f}" height="{h:.0f}" data-notation-version="{_e(notation.get("version", ""))}" role="img" '
            f'aria-label="{_e(title or "フロアの図")}"><style>{style}</style><rect width="{width:.0f}" height="{h:.0f}" fill="#FFFFFF"/>')
    if title:
        head += f'<text x="12" y="22" style="font-size:{FONT + 3}px;font-weight:bold">{_e(title)}</text>'
    return head + "".join(out) + f'<g transform="translate(0,{height:.1f})">{legend}</g></svg>', warnings


def _front(box: tuple[float, float, float]) -> float:
    """面の手前の通り道の y (機器の名前の下、面の手前の辺の少し上)。"""
    _x, py, _w = box
    return py + PLANE_H - 5


def _between(pos: dict, where: dict, fl: tuple, x1: float, x2: float, lk) -> bool:
    lo, hi = sorted((x1, x2))
    return any(where.get(n) == fl and lo + 1 < p[0] < hi - 1 for n, p in pos.items() if n not in (lk.a, lk.b))


def _mid(pts: list[tuple[float, float]]) -> tuple[float, float]:
    """折れ線の長さの真ん中の点 (値を書く場所)。"""
    segs = [(a, b, ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5) for a, b in zip(pts, pts[1:])]
    half, acc = sum(L for _a, _b, L in segs) / 2, 0.0
    for a, b, L in segs:
        if acc + L >= half and L > 0:
            t = (half - acc) / L
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        acc += L
    return pts[0]
