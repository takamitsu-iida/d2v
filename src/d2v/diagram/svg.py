"""描画: 配置 (Placement) と表記の規約 (notation) から SVG を書く。色・形・線は規約から読み、ここに書かない。

- 形 = 機器の種類 (規約の shapes)。色 = 図ごとに 1 つの意味 (拠点の図はゾーン)
- 状態は枠と印 (status-marks)。overlay で機器ごとに渡す
- 線の種類 = リンクの種類 (links)、太さ = 帯域 (line-width)
- 要素に data-host・data-link を付け、使う側 (configbrain の画面) がクリックやツールチップを付けられるようにする
- 凡例は図で使った表現だけ。規約の版を書く
"""

from __future__ import annotations

import math
import re
from dataclasses import replace
from html import escape
from typing import Any

from d2v.diagram.ports import CHIP_CHAR, CHIP_H, chip_width, common_prefix, short_if
from d2v.diagram import linelabels
from d2v.diagram.l2notes import text_width
from d2v.diagram.laynotes import layer_notes
from d2v.diagram.layout import ICON_CY, NODE_H, NODE_W, Placement
from d2v.diagram.semantics import Node, SiteGraph, natural_key

_D = dict[str, Any]
STATUS_ORDER = ["fail", "warn", "unsupported", "drift", "added", "removed", "changed", "guessed"]
FONT = 11          # 8 pt を下回らない (規約の text.min-size-pt)


def _e(s: Any) -> str:
    return escape(str(s), quote=True)


def _trim(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------------------
# 形


def _cloud(cx: float, cy: float, w: float = 54, h: float = 30) -> str:
    x0, y0 = cx - w / 2, cy - h / 2
    return (f'<path d="M{x0 + w * .22:.1f},{y0 + h:.1f} a{h * .32:.1f},{h * .32:.1f} 0 0 1 0,{-h * .6:.1f} '
            f'a{h * .45:.1f},{h * .45:.1f} 0 0 1 {w * .38:.1f},{-h * .22:.1f} '
            f'a{h * .4:.1f},{h * .4:.1f} 0 0 1 {w * .34:.1f},{h * .14:.1f} '
            f'a{h * .32:.1f},{h * .32:.1f} 0 0 1 {w * .05:.1f},{h * .68:.1f} z"/>')


# 立体の形の上面・側面の淡い塗り。色は親の g の color (= 線の色) を薄めて使うので、
# 色の意味 (ゾーン・レイヤー) は線と同じで、種類ごとの色は持たない
_TOP = 'stroke="none" fill="currentColor" fill-opacity="0.14"'
_SIDE = 'stroke="none" fill="currentColor" fill-opacity="0.28"'


def _box3d(x0: float, y0: float, x1: float, y1: float, d: float, dash: str) -> str:
    """正面 (x0,y0)-(x1,y1) に、右上へ奥行き d の上面・側面を付けた箱。

    面ごとの多角形を重ねて線を引くと、鋭い角 (上面と側面の継ぎ目) で線の継ぎ目が
    尖ってはみ出す。そこで塗りは面ごと・線は外形 1 本と内側の稜線に分け、継ぎ目を丸める。
    """
    r = 2.5      # 外形の角の丸み
    outline = (f"M{x0},{y0 + r} L{x0},{y0} L{x0 + d},{y0 - d} L{x1 + d - r},{y0 - d} "
               f"Q{x1 + d},{y0 - d} {x1 + d},{y0 - d + r} L{x1 + d},{y1 - d} L{x1},{y1} "
               f"L{x0 + r},{y1} Q{x0},{y1} {x0},{y1 - r} Z")
    top = f"{x0},{y0} {x0 + d},{y0 - d} {x1 + d},{y0 - d} {x1},{y0}"
    side = f"{x1},{y0} {x1 + d},{y0 - d} {x1 + d},{y1 - d} {x1},{y1}"
    edges = f"M{x0},{y0} H{x1} V{y1} M{x1},{y0} L{x1 + d},{y0 - d}"
    return (f'<path d="{outline}" stroke="none"/>'
            f'<polygon points="{top}" {_TOP}/><polygon points="{side}" {_SIDE}/>'
            f'<g stroke-linejoin="round" stroke-linecap="round" fill="none"{dash}>'
            f'<path d="{outline}"/><path d="{edges}"/></g>')


def _arrow(x0: float, y0: float, x1: float, y1: float, h: float = 3.5) -> str:
    """(x0,y0) から (x1,y1) への矢印 (開いた矢じり) の path の d。"""
    dx, dy = x1 - x0, y1 - y0
    n = math.hypot(dx, dy) or 1.0
    ux, uy = dx / n, dy / n
    bx, by = x1 - ux * h, y1 - uy * h
    w = h * 0.8
    return (f"M{x0:.1f},{y0:.1f} L{x1:.1f},{y1:.1f} "
            f"M{bx - uy * w:.1f},{by + ux * w:.1f} L{x1:.1f},{y1:.1f} L{bx + uy * w:.1f},{by - ux * w:.1f}")


def _icon(shape: _D, cx: float, cy: float) -> str:
    """規約の shapes の 1 項目をアイコンにする (中心 cx, cy)。塗り・線の色は親の g で決める。

    大きさはおよそ幅 44・高さ 34 に収める (ノードの名前の文字に重ならない)。
    cylinder・box-3d・tower・monitor はネットワーク構成図で広く使われる形
    (ルータの円筒、スイッチの平たい箱など) を線で描いたもの。印 (mark) は形の正面
    (face) の中に描く。
    """
    sh = shape.get("shape", "rect")
    dash = ' stroke-dasharray="4 3"' if shape.get("dashed") else ""
    parts = []
    face = (cx - 22, cy - 13, cx + 22, cy + 13)      # 印を描く面 (x0, y0, x1, y1)
    if sh == "circle":
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="16"{dash}/>')
    elif sh == "hexagon":
        pts = " ".join(f"{cx + 20 * math.cos(math.radians(a)):.1f},{cy + 15 * math.sin(math.radians(a)):.1f}"
                       for a in range(0, 360, 60))
        parts.append(f'<polygon points="{pts}"{dash}/>')
    elif sh == "rect-tall":
        parts.append(f'<rect x="{cx - 12}" y="{cy - 17}" width="24" height="34" rx="2"{dash}/>')
    elif sh == "rect-small":
        parts.append(f'<rect x="{cx - 17}" y="{cy - 11}" width="34" height="22" rx="5"{dash}/>')
    elif sh == "cloud":
        parts.append(_cloud(cx, cy))
    elif sh == "house":
        parts.append(f'<polygon points="{cx - 18},{cy - 2} {cx},{cy - 17} {cx + 18},{cy - 2} {cx + 14},{cy - 2} '
                     f'{cx + 14},{cy + 15} {cx - 14},{cy + 15} {cx - 14},{cy - 2}"{dash}/>')
    elif sh == "cylinder":
        # 円筒 (パック型): 胴の側面 → 上面の楕円。印は上面に描く
        rx, ry, top, bot = 22, 8, cy - 7, cy + 8
        parts.append(f'<path d="M{cx - rx},{top} V{bot} A{rx},{ry} 0 0 0 {cx + rx},{bot} V{top}"{dash}/>'
                     f'<path d="M{cx - rx},{top} V{bot} A{rx},{ry} 0 0 0 {cx + rx},{bot} V{top}" {_SIDE}/>'
                     f'<ellipse cx="{cx}" cy="{top}" rx="{rx}" ry="{ry}"{dash}/>'
                     f'<ellipse cx="{cx}" cy="{top}" rx="{rx}" ry="{ry}" {_TOP}/>')
        face = (cx - rx, top - ry, cx + rx, top + ry)
    elif sh == "box-3d":
        # 平たい箱: 正面 + 上面・側面 (スイッチ・ファイアウォール・ロードバランサ)
        x0, y0, x1, y1 = cx - 22, cy - 9, cx + 16, cy + 15
        parts.append(_box3d(x0, y0, x1, y1, 6, dash))
        face = (x0, y0, x1, y1)
    elif sh == "tower":
        # タワー型の筐体 (サーバー)
        x0, y0, x1, y1 = cx - 11, cy - 11, cx + 6, cy + 17
        parts.append(_box3d(x0, y0, x1, y1, 5, dash))
        face = (x0, y0, x1, y1)
    elif sh == "monitor":
        # PC: モニタ + スタンド + 台座 (端末)
        parts.append(f'<rect x="{cx - 20}" y="{cy - 16}" width="40" height="26" rx="2"{dash}/>'
                     f'<rect x="{cx - 16}" y="{cy - 12}" width="32" height="18" {_TOP}/>'
                     f'<path fill="none" d="M{cx - 3},{cy + 10} L{cx - 5},{cy + 15} M{cx + 3},{cy + 10} '
                     f'L{cx + 5},{cy + 15} M{cx - 11},{cy + 16} H{cx + 11}"/>')
        face = (cx - 16, cy - 12, cx + 16, cy + 6)
    else:
        parts.append(f'<rect x="{cx - 22}" y="{cy - 13}" width="44" height="26" rx="3"{dash}/>')
    parts.append(_mark(shape.get("mark"), face))
    return '<g stroke-linejoin="round">' + "".join(parts) + "</g>"


def _mark(mark: Any, face: tuple[float, float, float, float]) -> str:
    """形の正面 face (x0, y0, x1, y1) に描く印。もとの印は幅 44・高さ 26 の面を基準にした絵。"""
    if not mark:
        return ""
    x0, y0, x1, y1 = face
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    sx, sy = (x1 - x0) / 44, (y1 - y0) / 26

    def X(v: float) -> str:
        return f"{cx + v * sx:g}"

    def Y(v: float) -> str:
        return f"{cy + v * sy:g}"

    m = 'class="mk" fill="none"'
    if mark == "arrows-cross":
        return f'<path {m} d="M{X(-8)},{Y(-8)} L{X(8)},{Y(8)} M{X(8)},{Y(-8)} L{X(-8)},{Y(8)}"/>'
    if mark == "arrows-parallel":
        return (f'<path {m} d="M{X(-13)},{Y(-4)} L{X(13)},{Y(-4)} M{X(9)},{Y(-7)} L{X(13)},{Y(-4)} '
                f'L{X(9)},{Y(-1)} M{X(13)},{Y(4)} L{X(-13)},{Y(4)} M{X(-9)},{Y(1)} '
                f'L{X(-13)},{Y(4)} L{X(-9)},{Y(7)}"/>')
    if mark == "brick":
        return (f'<path {m} d="M{X(-22)},{Y(-4)} H{X(22)} M{X(-22)},{Y(5)} H{X(22)} '
                f'M{X(-6)},{Y(-13)} V{Y(-4)} M{X(8)},{Y(-4)} V{Y(5)} M{X(-6)},{Y(5)} V{Y(13)}"/>')
    hx, hy = (x1 - x0) / 2, (y1 - y0) / 2
    if mark == "arrows-x":
        # 上面の X 字の 4 本の矢印 (外向き 2・内向き 2)。ルータの慣習の絵
        ax, ay, bx, by = hx * 0.2, hy * 0.2, hx * 0.72, hy * 0.72
        d = " ".join((_arrow(cx + ax, cy - ay, cx + bx, cy - by), _arrow(cx - ax, cy + ay, cx - bx, cy + by),
                      _arrow(cx - bx, cy - by, cx - ax, cy - ay), _arrow(cx + bx, cy + by, cx + ax, cy + ay)))
        return f'<path {m} d="{d}"/>'
    if mark == "arrows-fan":
        # 1 本の入力が 3 本に分かれる矢印 (負荷分散)
        sx0, hub, ex = cx - hx * 0.8, cx - hx * 0.25, cx + hx * 0.8
        d = (f"M{sx0:.1f},{cy:.1f} H{hub:.1f} "
             + " ".join(_arrow(hub, cy, ex, cy + dy) for dy in (-hy * 0.6, 0, hy * 0.6)))
        return f'<path {m} d="{d}"/><circle cx="{hub:.1f}" cy="{cy:.1f}" r="1.6" fill="currentColor" stroke="none"/>'
    if mark == "bays":
        # ドライブベイ 2 段 + 電源の印 (サーバー)
        l, r = x0 + 3.5, x1 - 3.5
        return (f'<path {m} d="M{l:.1f},{y0 + 5:.1f} H{r:.1f} M{l:.1f},{y0 + 9.5:.1f} H{r:.1f}"/>'
                f'<circle cx="{cx:.1f}" cy="{y1 - 5:.1f}" r="1.6" fill="currentColor" stroke="none"/>')
    return ""


def _shape_key(n: Node, shapes: _D) -> str:
    if n.kind == "external":
        return n.type if n.type in shapes else "carrier-network"
    return n.type if n.type in shapes else "unknown"


# ---------------------------------------------------------------------------


def _zone_colors(g: SiteGraph, pal: _D) -> dict[str, str]:
    zones = sorted({n.zone for n in g.nodes.values() if n.zone}, key=natural_key)
    cat = pal["categorical"]
    return {z: (cat[i] if i < len(cat) else pal["overflow"]) for i, z in enumerate(zones)}


def _width(notation: _D, mbps: int | None) -> float:
    w = notation["line-width"][0]["width"]
    for row in notation["line-width"]:
        if mbps is not None and mbps >= row["min-mbps"]:
            w = row["width"]
    return float(w)


def _bw_text(mbps: int | None) -> str:
    if mbps is None:
        return ""
    return f"{mbps // 1000}G" if mbps >= 1000 and mbps % 1000 == 0 else f"{mbps}M"


def render_svg(g: SiteGraph, pl: Placement, notation: _D, *, overlay: dict[str, Any] | None = None,
               title: str = "", layer: Any = None) -> str:
    """layer (layers.LayerInfo) があれば、色はレイヤー (規約 views.layer: color layer)。レイヤーに入る機器・線だけを
    レイヤーの色に、ほかは灰色にし、線と機器にレイヤーの値を添える。"""
    overlay = overlay or {}
    pal = notation["palettes"]
    neutral = pal["neutral"]
    shapes = notation["shapes"]
    links_n = notation["links"]
    marks = notation.get("status-marks") or {}
    lspec = notation.get("layers") or {}
    lkey = ("overlay" if layer.layer.startswith("vrf:") else layer.layer) if layer is not None else ""
    lcol = (pal.get("layer") or {}).get(lkey, "#0072B2") if layer is not None else ""
    off = str(lspec.get("off-color") or "#c8c8c8")
    zcol = {} if layer is not None else _zone_colors(g, pal)
    name_max = int((notation.get("text") or {}).get("name-max", 24))
    used: dict[str, set] = {"shape": set(), "link": set(), "zone": set(), "status": set(), "width": set()}

    out: list[str] = []
    # レイヤーの文字 (機器の名前の下、最大 2 行)。はみ出す分だけ、機器の枠を下へ広げ、下の段を下げる
    ln = layer_notes(layer, notation)         # 収まらない文字は印にして表へ。L2 は役割の印の札と、番号にしたトランクの VLAN
    names = {nid: _node_labels(pl, nid, g.nodes[nid], name_max) for nid in g.nodes if nid in pl.pos}
    lay = {nid: ln.nodes.get(nid, []) for nid in names}
    over = {nid: max(0.0, (45 if names[nid][1] else 32) + (len(lay[nid]) - 1) * 13 + 7 - (NODE_H / 2 + 2)) if lay[nid] else 0.0
            for nid in names}
    rows = pl.rows
    pl, shift, pill_y = _room_below(pl, ln.pills, names, lay, over)
    # 段の名前 (左)
    for t, y, y_last in rows:
        ly = shift(y_last + NODE_H / 2 + 14)
        out.append(f'<text class="tier" x="{pl.origin_x + 12:.1f}" y="{shift(y) + 4:.1f}">{_e(g.tier_names.get(t, t))}</text>')
        out.append(f'<line class="tierline" x1="{pl.origin_x + 12:.1f}" y1="{ly:.1f}" x2="{pl.origin_x + pl.width - 20:.1f}" '
                   f'y2="{ly:.1f}"/>')
    if pl.band_box:
        x, y, w, h = pl.band_box
        bname = g.band_names.get(g.bands[0], "") if g.bands else ""
        out.append(f'<rect class="band" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}"/>'
                   f'<text class="tier" x="{x + 8:.1f}" y="{y + 16:.1f}">{_e(bname)}</text>')

    # 線。overlay の "@links" は線の状態 ({connection-id: "added"|"removed"}。色は規約の palettes.status、外す線は破線)
    link_status = {str(k): str(v) for k, v in (overlay.get("@links") or {}).items()}
    status_pal = pal.get("status") or {}
    chips: dict[tuple[str, str], list[tuple[float, float, str]]] = {}     # (機器, 辺) → (x, y, インタフェース名)

    def ends_of(i: int, lk: Any) -> list[tuple[float, float]]:      # 枠を広げた機器の下から出す
        pts = pl.routes[i]
        return [(px, py + over[nid]) if over.get(nid) and nid in pl.pos and abs(py - (pl.pos[nid][1] + NODE_H / 2 - 2)) < 0.5
                else (px, py) for (px, py), nid in zip(pts, [lk.a] + [""] * (len(pts) - 2) + [lk.b])]

    placer = None
    if pl.routing == "ortho":                 # 直交: 線の ID は、ほかの線・機器・文字に重ならない所に置く
        from d2v.diagram.ortho import LabelPlacer, path_d
        placer = LabelPlacer(pl.pos, {i: ends_of(i, lk) for i, lk in enumerate(g.links) if pl.routes.get(i)}, pl.widths,
                             NODE_W, NODE_H, {i: (lk.a, lk.b) for i, lk in enumerate(g.links)},
                             below=over, bounds=(pl.origin_x, pl.origin_x + max(pl.width, 560)))

    def texts_of(i: int, lk: Any, kind: str) -> tuple[str, str]:     # 線の ID など, レイヤーの値
        unk = (notation.get("line-width-unknown-label") or "?") if lk.mbps is None and kind != "management" else ""
        cnt = f" ×{lk.members}" if lk.members > 1 and kind != "lag" else ""
        ltxt = ln.refs.get(i) or (layer.links.get(i, "") if layer is not None else "")
        return f"{pl.link_ids.get(i, '')}{unk}{cnt}", ltxt

    spots: dict[int, tuple[float, float, str]] = {}
    if placer is not None:
        items = []
        for i, lk in enumerate(g.links):
            if not pl.routes.get(i):
                continue
            kind = lk.kind if lk.kind in links_n else "physical"
            pts = ends_of(i, lk)
            mx, my = _mid(pts)
            keep = [(mx - 8, my - 16, mx + 34, my + 14)] if kind == "lag" else []      # LAG の印と ×N
            for end, ((x0, y0), (x1, y1), name) in enumerate(((pts[0], pts[1], lk.a_if), (pts[-1], pts[-2], lk.b_if))):
                if name and abs(y1 - y0) < 0.5:       # 同じ行の隣どうしの線: 線の横に書くインタフェース名をよける
                    tx = x0 + (pl.label_at.get((i, end), 16) if x1 > x0 else -pl.label_at.get((i, end), 16)) + 3
                    keep.append((tx - 2, y0 - 7, tx + len(short_if(name)) * CHIP_CHAR + 2, y0 + 7))
            items.append((i, text_width(" ".join(t for t in texts_of(i, lk, kind) if t), CHIP_CHAR), keep))
        spots = placer.place_all(items)

    def if_at(i: int, end: int, p0: tuple[float, float], p1: tuple[float, float]) -> tuple[float, float]:   # インタフェース名
        L = max(1.0, ((p1[0] - p0[0]) ** 2 + (p1[1] - p0[1]) ** 2) ** 0.5)
        at = pl.label_at.get((i, end), 16)
        return p0[0] + (p1[0] - p0[0]) * at / L + 3, p0[1] + (p1[1] - p0[1]) * at / L + 4

    def stroke_of(lk: Any, spec: _D) -> float:
        return float(spec.get("width-fixed") or _width(notation, lk.mbps))

    lids: dict[int, linelabels.Spot] = {}      # 直線: 線の ID の位置。ふだんは線の真ん中の右下、重なるときだけずらす
    if placer is None:
        labels: dict[int, linelabels.LineLabel] = {}
        fixed = [(x - 32, y - NODE_H / 2, x + 32, y + NODE_H / 2 + over[nid]) for nid, (x, y) in pl.pos.items()]
        for nid, (x, y) in pl.pos.items():         # 機器の名前は絵より広いことがある
            tw = max(text_width(t, CHIP_CHAR + 0.6) for t in names[nid])
            fixed.append((x - tw / 2, y + 9, x + tw / 2, y + (34 if names[nid][1] else 21)))
        for i, lk in enumerate(g.links):
            if not pl.routes.get(i):
                continue
            kind = lk.kind if lk.kind in links_n else "physical"
            pts = ends_of(i, lk)
            mx, my = _mid(pts)
            label, ltxt = texts_of(i, lk, kind)
            spec = links_n[kind]
            labels[i] = linelabels.LineLabel(
                pts, (mx + 8, my + 12), text_width(label, CHIP_CHAR), linelabels.value_width(ltxt),
                linelabels.VALUE_DY if kind == "lag" else -linelabels.VALUE_DY,
                stroke_of(lk, spec) + (4 if str(spec.get("pattern", "")).startswith("double") else 0))
            if kind == "lag":                      # LAG の印と ×N
                fixed += [(mx - 13, my - 13, mx + 13, my + 13),
                          linelabels.text_box(mx + 10, my - 6, text_width(f"×{lk.members}", CHIP_CHAR))]
            for end, (p0, p1, name) in enumerate(((pts[0], pts[1], lk.a_if), (pts[-1], pts[-2], lk.b_if))):
                if name:
                    fixed.append(linelabels.text_box(*if_at(i, end, p0, p1), text_width(short_if(name), CHIP_CHAR)))
        curves = []
        for a, b, lab in layer.sessions if layer is not None else []:
            if a in pl.pos and b in pl.pos:
                p0, c, p1 = _session_arc(pl.pos[a], pl.pos[b])
                curves.append([tuple((1 - t) ** 2 * u + 2 * t * (1 - t) * v + t * t * w for u, v, w in zip(p0, c, p1))
                               for t in (k / 16 for k in range(17))])
                fixed.append(linelabels.text_box(*_session_text_at(p0, c, p1), text_width(lab, CHIP_CHAR + 0.6)))
        lids = linelabels.place(labels, fixed, (pl.origin_x, pl.origin_x + max(pl.width, 560)), curves)
    for i, lk in enumerate(g.links):
        if not pl.routes.get(i):
            continue
        kind = lk.kind if lk.kind in links_n else "physical"
        spec = links_n[kind]
        used["link"].add(kind)
        w = stroke_of(lk, spec)
        if not spec.get("width-fixed"):
            used["width"].add(w)
        color = spec.get("color") or neutral["line"]
        if layer is not None:
            color = lcol if i in layer.links else off
        lstat = next((link_status[s] for s in [lk.id, *lk.source] if s in link_status), "")   # 変更の図: 足す線・外す線
        if lstat in status_pal:
            color = status_pal[lstat]
        pts = ends_of(i, lk)
        if placer is not None:                # 直交: 角を丸め、ほかの線との交差は弧でまたぐ
            d = path_d(pts, [p for j, p in pl.routes.items() if j != i])
        else:
            d = f"M{pts[0][0]:.1f},{pts[0][1]:.1f} " + " ".join(f"L{x:.1f},{y:.1f}" for x, y in pts[1:])
        pat = "dashed" if lstat == "removed" else spec.get("pattern", "solid")
        dash = {"dashed": "6 4", "dotted": "1.5 3", "double-dashed": "8 5"}.get(pat, "")
        da = f' stroke-dasharray="{dash}"' if dash else ""
        lid = pl.link_ids.get(i, "")
        tip = f"{lid} {lk.id}: {lk.a} {lk.a_if} — {lk.b} {lk.b_if}".strip()
        if lk.members > 1:
            tip += f" ({'LAG ' if kind == 'lag' else ''}×{lk.members}: {', '.join(lk.source[:12])}{' …' if len(lk.source) > 12 else ''})"
        if lk.mbps:
            tip += f" {_bw_text(lk.mbps)}"
        if i in ln.refs:
            tip += f" {layer.links[i]}"
        sattr = f' data-status="{_e(lstat)}"' if lstat else ""
        seg = [f'<g class="link" data-link="{_e(lk.id)}" data-kind="{kind}"{sattr}><title>{_e(tip)}</title>']
        if pat.startswith("double"):
            seg.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w + 4:.1f}"{da}/>'
                       f'<path d="{d}" fill="none" stroke="#FFFFFF" stroke-width="{max(1.5, w):.1f}"/>')
        else:
            seg.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w:.1f}"{da}/>')
        mx, my = _mid(pts)
        if kind == "lag":
            k = (len(pts) - 1) // 2
            ang = math.degrees(math.atan2(pts[k + 1][1] - pts[k][1], pts[k + 1][0] - pts[k][0]))
            seg.append(f'<ellipse cx="{mx:.1f}" cy="{my:.1f}" rx="5" ry="13" fill="none" stroke="{color}" '
                       f'transform="rotate({ang:.1f} {mx:.1f} {my:.1f})"/>'
                       f'<text class="ll" x="{mx + 10:.1f}" y="{my - 6:.1f}">×{lk.members}</text>')
        label, ltxt = texts_of(i, lk, kind)
        if placer is not None:
            lx, lcy, anchor = spots[i]
            extra = f'<tspan dx="5" fill="{lcol}" font-weight="bold">{_e(ltxt)}</tspan>' if ltxt else ""
            turn = f' transform="rotate(-90 {lx:.1f} {lcy:.1f})"' if anchor == "rotate" else ""
            anchor = "middle" if anchor == "rotate" else anchor
            seg.append(f'<text class="lid" x="{lx:.1f}" y="{lcy + 4:.1f}" text-anchor="{anchor}"{turn} paint-order="stroke" '
                       f'stroke="#FFFFFF" stroke-width="4">{_e(label)}{extra}</text>')
        else:
            lx, lty, vx, left = lids[i]
            end_at = ' text-anchor="end"' if left else ""
            if left:
                lx, vx = lx + labels[i].width, vx + labels[i].value_width
            # ずらした番号は、ほかの線の上に来ても読めるように縁を白く抜く
            lhalo = ' paint-order="stroke" stroke="#FFFFFF" stroke-width="3"' if lids[i] != labels[i].home else ""
            seg.append(f'<text class="lid" x="{lx:.1f}" y="{lty:.1f}"{end_at}{lhalo}>{_e(label)}</text>')
        if placer is None and ltxt:
            ly = lty + (linelabels.VALUE_DY if kind == "lag" else -linelabels.VALUE_DY)      # 線の ID の上 (下は機器に近い側のインタフェース名と重なる)。LAG は上に ×N がある
            seg.append(f'<text class="ly" x="{vx:.1f}" y="{ly:.1f}" fill="{lcol}"{end_at}{lhalo}>{_e(ltxt)}</text>')
        # 両端のインタフェース名
        halo = ' paint-order="stroke" stroke="#FFFFFF" stroke-width="3"' if pl.routing == "ortho" else ""   # 隣の線の上に重なっても読める
        for end, ((x0, y0), (x1, y1), name) in enumerate(((pts[0], pts[1], lk.a_if), (pts[-1], pts[-2], lk.b_if))):
            if name and pl.routing == "ortho" and abs(x1 - x0) < 0.5:
                # 直交: 機器の上下の辺から出る線の名前は、辺に付くチップにまとめて後で描く (_port_chips)
                chips.setdefault(((lk.a, lk.b)[end], "bottom" if y1 > y0 else "top"), []).append((x0, y0, name))
            elif name:
                tx, ty = if_at(i, end, (x0, y0), (x1, y1))
                seg.append(f'<text class="if" x="{tx:.1f}" y="{ty:.1f}"{halo}>{_e(short_if(name))}</text>')
        seg.append("</g>")
        out.append("".join(seg))

    # レイヤーのセッション (BGP など): 機器の間の点線の弧
    if layer is not None:
        for a, b, lab in layer.sessions:
            if a not in pl.pos or b not in pl.pos:
                continue
            (x1, y1), (cx, cy), (x2, y2) = arc = _session_arc(pl.pos[a], pl.pos[b])
            tx, ty = _session_text_at(*arc)
            out.append(f'<g class="session"><title>{_e(f"{lab}: {a} — {b}")}</title>'
                       f'<path d="M{x1:.1f},{y1:.1f} Q{cx:.1f},{cy:.1f} {x2:.1f},{y2:.1f}" fill="none" stroke="{lcol}" '
                       f'stroke-width="1.6" stroke-dasharray="5 4"/>'
                       f'<text class="ly" x="{tx:.1f}" y="{ty:.1f}" fill="{lcol}">{_e(lab)}</text></g>')
        if layer.sessions:
            used["status"].add("__session")

    # 機器
    for nid in sorted(g.nodes, key=natural_key):
        n = g.nodes[nid]
        if nid not in pl.pos:
            continue
        x, y = pl.pos[nid]
        sk = _shape_key(n, shapes)
        used["shape"].add(sk)
        spec = shapes.get(sk) or {}
        col = zcol.get(n.zone)
        if col:
            used["zone"].add(n.zone)
        stroke = col or neutral["frame"]
        if layer is not None:
            stroke = lcol if nid in layer.nodes else off
        fill = neutral["fill"]
        st = overlay.get(nid) or {}
        stats = [s for s in STATUS_ORDER if s in (st.get("status") or [])]
        if n.guessed and "guessed" not in stats:
            stats.append("guessed")
        used["status"].update(stats)
        attrs = (f'data-host="{_e(nid)}"' if n.kind == "device" else
                 f'data-agg="{_e(nid)}"' if n.kind == "aggregate" else f'data-external="{_e(nid)}"')
        if n.type in ("zone", "zone-stub"):      # 概要・ゾーンの図から、そのゾーンの図へ
            attrs += f' data-zone="{_e(n.zone)}"'
        if n.type == "floor-stub":                # フロアの図から、ほかのフロアの図へ
            attrs += f' data-floor="{_e(n.building)}|{_e(n.floor)}"'
        tip = [f"{nid}" + (f" ({n.name})" if n.name and n.name != nid else "")]
        if n.type:
            tip.append(f"種類: {n.type}" + (f" / role: {n.role}" if n.role else ""))
        if n.tier:
            tip.append(f"段: {g.tier_names.get(n.tier, n.tier)}" + (" (推測)" if n.guessed else ""))
        if n.zone:
            tip.append(f"ゾーン: {n.zone}")
        if n.floor:
            tip.append(f"場所: {' '.join(v for v in (n.site, n.building, n.floor) if v)}")
        if n.members:
            tip.append("まとめ: " + ", ".join(n.members[:20]) + (f" ほか {len(n.members) - 20}" if len(n.members) > 20 else ""))
        if st.get("note"):
            tip.append(str(st["note"]))
        tip += ln.tips.get(nid, [])
        cy = y + ICON_CY
        icon = ""
        if n.kind == "aggregate" or spec.get("stacked"):
            icon += f'<g transform="translate(5,-5)" opacity="0.6">{_icon(spec, x, cy)}</g>'
        icon += _icon(spec, x, cy)
        if n.l3:
            icon += f'<text class="l3" x="{x + 24:.1f}" y="{cy + 16:.1f}">L3</text>'
            used["shape"].add("l3")
        frame = ""
        if stats:
            fm = marks.get(stats[0]) or {}
            nw = pl.widths.get(nid, NODE_W)         # 直交の配線では、ポートの多い機器は幅が広い
            fx, fy, fw, fh = x - nw / 2 + 6, y - NODE_H / 2 - 4, nw - 12, NODE_H + 6 + over[nid]
            kind = fm.get("frame", "solid")
            fda = {"dashed": ' stroke-dasharray="6 3"', "dotted": ' stroke-dasharray="1.5 3"'}.get(kind, "")
            sw = 2.5 if kind == "solid-bold" else 1.2
            frame = f'<rect class="frame" x="{fx:.1f}" y="{fy:.1f}" width="{fw:.1f}" height="{fh:.1f}" rx="6" stroke-width="{sw}"{fda}/>'
            if kind == "double":
                frame += f'<rect class="frame" x="{fx - 4:.1f}" y="{fy - 4:.1f}" width="{fw + 8:.1f}" height="{fh + 8:.1f}" rx="8"/>'
            for k, s in enumerate(stats):
                bx = fx + fw - 8 - k * 17
                frame += (f'<circle class="badge" cx="{bx:.1f}" cy="{fy:.1f}" r="7.5"/>'
                          f'<text class="bt" x="{bx:.1f}" y="{fy + 4:.1f}">{_e((marks.get(s) or {}).get("badge", "?"))}</text>')
        label1, label2 = names[nid]
        out.append(f'<g class="node" {attrs}><title>{_e(chr(10).join(tip))}</title>{frame}'
                   f'<g class="icon" stroke="{stroke}" color="{stroke}" fill="{fill}" stroke-width="1.8">{icon}</g>'
                   f'<text class="nl" x="{x:.1f}" y="{y + 19:.1f}">{_e(label1)}</text>'
                   + (f'<text class="ns" x="{x:.1f}" y="{y + 32:.1f}">{_e(label2)}</text>' if label2 else "")
                   + ("".join(f'<text class="ly lyn" x="{x:.1f}" y="{y + (45 if label2 else 32) + k * 13:.1f}" fill="{lcol}">'
                              f'{_e(t)}</text>' for k, t in enumerate(lay[nid]))
                      if layer is not None else "")
                   + _pills(ln.pills.get(nid, []), x, pill_y.get(nid, 0.0), lcol)
                   + "</g>")

    out.extend(_port_chips(chips))        # 機器の枠・名前の上に描く

    legend, lh = _legend(notation, used, zcol, pl.width, layer=(layer.layer, lcol, off) if layer is not None else None,
                         roles=ln.marks, table=ln.table)
    width = max(pl.width, 560)
    height = pl.height + lh + 20
    style = (f"text{{font-family:{(notation.get('text') or {}).get('font', 'sans-serif')},'Noto Sans JP',sans-serif;"
             f"font-size:{FONT}px;fill:{neutral['text']}}}"
             f".tier{{fill:#666;font-weight:bold}}.tierline{{stroke:#e5e5e5;stroke-width:1}}"
             f".band{{fill:#f4f4f4;stroke:#ccc}}.mk{{stroke-width:1.4}}"
             f".nl,.ns,.bt,.lg-c{{text-anchor:middle}}.nl{{font-weight:bold}}.ns{{fill:#555}}"
             f".if,.lid,.ll{{fill:#444}}.lid{{fill:#888}}.l3{{font-size:{FONT - 1}px;font-weight:bold;fill:#333;stroke:none}}"
             f".frame{{fill:none;stroke:{neutral['text']}}}.badge{{fill:#fff;stroke:{neutral['text']};stroke-width:1.2}}"
             f".bt{{font-weight:bold}}.node{{cursor:pointer}}.ly{{font-weight:bold}}.lyn{{text-anchor:middle}}")
    lines = _title_lines(title, width - 24)
    up = TITLE_LINE * max(0, len(lines) - 1)        # 題が 2 行以上なら、図は動かさずに上へ広げる (位置の保存・ほかの図との並びが変わらない)
    height += up
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" class="d2v-diagram" viewBox="{pl.origin_x:.0f} {-up} {width:.0f} {height:.0f}" '
            f'width="{width:.0f}" height="{height:.0f}" data-notation-version="{_e(notation.get("version", ""))}" '
            f'role="img" aria-label="{_e(title or "構成図")}"><style>{style}</style>'
            f'<rect x="{pl.origin_x:.0f}"' + (f' y="{-up}"' if up else "") + f' width="{width:.0f}" height="{height:.0f}" fill="#FFFFFF"/>')
    for i, t in enumerate(lines):
        head += f'<text x="{pl.origin_x + 12:.0f}" y="{22 - up + TITLE_LINE * i}" style="font-size:{FONT + 3}px;font-weight:bold">{_e(t)}</text>'
    return head + "".join(out) + f'<g transform="translate({pl.origin_x:.0f},{pl.height + 10:.1f})">{legend}</g></svg>'


TITLE_LINE = 19


def _title_lines(title: str, room: float) -> list[str]:
    """題を図の幅で折り返す。区切り (" / "・" · ") の後ろだけで折る。1 つの区切りが幅より長ければ、そのまま 1 行にする。"""
    out: list[str] = []
    for tok in re.findall(r".+?(?: / | · |$)", title):
        if out and _title_width((out[-1] + tok).rstrip()) <= room:
            out[-1] += tok
        else:
            out.append(tok)
    return [t.rstrip() for t in out]


def _title_width(s: str) -> float:
    """題 (14px の太字) の幅の見込み。"""
    return sum(8.4 if ord(c) < 0x2000 else 14.0 for c in s)


PILL_H, PILL_GAP = 14.0, 2.0


def _room_below(pl: Placement, pills: dict[str, list[str]], names: dict[str, tuple[str, str]], lay: dict[str, list[str]],
                over: dict[str, float]) -> tuple[Placement, Any, dict[str, float]]:
    """レイヤーの文字と役割の札を機器の名前の下に置く場所を空ける: その段より下 (線・機器・区切り線) を、はみ出す高さだけ下げる。
    (下げた配置, y を下げる関数, 機器 → 札の上端)。over (機器の枠が下へ伸びた高さ) に札の分を足す。
    横の並びと段の順は変えないので、ほかのレイヤーの図と同じ配置に見える。保存する位置 (pl.positions) も変えない。"""
    room: dict[float, float] = {}
    for nid, h in over.items():
        if h > 0:
            room[pl.pos[nid][1]] = max(room.get(pl.pos[nid][1], 0.0), h)
    off: dict[str, float] = {}
    for nid, ps in pills.items():
        if nid not in pl.pos:
            continue
        off[nid] = (45 if names[nid][1] else 32) + 13 * (len(lay[nid]) - 1) + 5
        need = max(0.0, off[nid] + len(ps) * (PILL_H + PILL_GAP) + 3 - (NODE_H / 2 + 2))
        y = pl.pos[nid][1]
        room[y] = max(room.get(y, 0.0), need)
        over[nid] = max(over[nid], need)

    def shift(y: float) -> float:
        return y + sum(h for y0, h in room.items() if y > y0 + NODE_H / 2 - 1)

    if not room:
        return pl, shift, {}
    pos = {n: (x, shift(y)) for n, (x, y) in pl.pos.items()}
    box = pl.band_box
    new = replace(pl, pos=pos, rows=[(t, shift(a), shift(b)) for t, a, b in pl.rows],
                  routes={i: [(x, shift(y)) for x, y in pts] for i, pts in pl.routes.items()}, height=shift(pl.height),
                  band_box=(box[0], shift(box[1]), box[2], shift(box[1] + box[3]) - shift(box[1])) if box else box)
    return new, shift, {n: pos[n][1] + o for n, o in off.items()}


def _pills(texts: list[str], x: float, top: float, color: str) -> str:
    out = []
    for k, t in enumerate(texts):
        w = text_width(t, 6.6) + 10
        y = top + k * (PILL_H + PILL_GAP)
        out.append(f'<g class="role"><rect x="{x - w / 2:.1f}" y="{y:.1f}" width="{w:.1f}" height="{PILL_H:.0f}" rx="4" fill="{color}"/>'
                   f'<text x="{x:.1f}" y="{y + PILL_H - 3.2:.1f}" text-anchor="middle" style="fill:#fff;font-weight:bold">{_e(t)}</text></g>')
    return "".join(out)


def _port_chips(chips: dict[tuple[str, str], list[tuple[float, float, str]]]) -> list[str]:
    """機器の辺ごとに、インタフェース名をチップにして並べる (直交の配線)。同じ頭は辺の左に 1 度だけ書き、チップには
    残りだけを書く。隣と重なるチップは 2 段目に置く。"""
    out: list[str] = []
    for (nid, side), lst in sorted(chips.items()):
        lst = sorted(lst)
        names = [short_if(n) for _, _, n in lst]
        pre = common_prefix(names)
        sign = 1 if side == "bottom" else -1
        right = [-1e9, -1e9]
        first: tuple[float, float] | None = None
        seg = [f'<g class="ports" data-host="{_e(nid)}" data-side="{side}">']
        if len(lst) > 1:                    # 出口をつなぐ細い線 (どの機器のポートかが分かるように)
            ry = lst[0][1]
            seg.append(f'<path d="M{lst[0][0]:.1f},{ry:.1f} H{lst[-1][0]:.1f}" stroke="#999" stroke-width="1" fill="none"/>')
        for (x, y, full), name in zip(lst, names):
            text = name[len(pre):]
            w = chip_width(text)
            row = 0 if x - w / 2 >= right[0] + 2 else 1
            right[row] = x + w / 2
            top = y + sign * (5 + row * (CHIP_H + 1)) - (CHIP_H if sign < 0 else 0)
            if first is None:
                first = (x - w / 2, top)
            seg.append(f'<g class="port"><title>{_e(full)}</title>'
                       f'<rect x="{x - w / 2:.1f}" y="{top:.1f}" width="{w:.1f}" height="{CHIP_H:.0f}" rx="3" '
                       f'fill="#FFFFFF" stroke="#777" stroke-width="0.8"/>'
                       f'<text x="{x:.1f}" y="{top + CHIP_H - 3.5:.1f}" text-anchor="middle" fill="#222">{_e(text)}</text></g>')
        if pre and first:
            seg.append(f'<text x="{first[0] - 3:.1f}" y="{first[1] + CHIP_H - 3.5:.1f}" text-anchor="end" fill="#666" '
                       f'paint-order="stroke" stroke="#FFFFFF" stroke-width="3">{_e(pre)}</text>')
        seg.append("</g>")
        out.append("".join(seg))
    return out


def _node_labels(pl: Placement, nid: str, n: Any, name_max: int) -> tuple[str, str]:
    """機器の名前の 2 行 (1 行目: 短い ID か名前、2 行目: 名前。無ければ空)。"""
    label1 = pl.short_ids.get(nid, nid) if n.kind == "device" else _trim(n.name, name_max)
    if n.kind == "device" and label1 != nid:
        label1 = f"{label1} {_trim(nid, name_max)}"     # 短い ID に置き換えたときは ID も並べる
        label2 = _trim(n.name, name_max) if n.name else ""
    else:
        label2 = _trim(n.name, name_max) if n.kind == "device" and n.name and n.name != label1 else ""
    return label1, label2


def _fold(text: str, room: float) -> list[str]:
    """幅 room に収まる行に分ける。値の並び (「, 」で区切る) は値の間で切り、それでも長い値は「,」か空白で切る。"""
    out = [""]
    toks = [t for v in re.findall(r".+?(?:, |$)", text)
            for t in ([v] if text_width(v, 6.6) <= room else re.findall(r"[^, ]+[, ]*", v))]
    for tok in toks:
        if out[-1] and text_width(out[-1] + tok, 6.6) > room:
            out.append("")
        out[-1] += tok
    return out


def _session_arc(a: tuple[float, float], b: tuple[float, float]
                 ) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    """機器 a, b の間のセッションの弧 (始点, 2 次ベジェの制御点, 終点)。"""
    (x1, y1), (x2, y2) = (a[0], a[1] + ICON_CY), (b[0], b[1] + ICON_CY)
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    L = max(1.0, ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5)
    bend = min(80.0, 30 + L / 6)
    cx, cy = mx - (y2 - y1) / L * bend, my + (x2 - x1) / L * bend
    if cy > my:                       # 弧は上へ膨らませる (線の真ん中の ID・値と重ならないように)
        cx, cy = 2 * mx - cx, 2 * my - cy
    return (x1, y1), (cx, cy), (x2, y2)


def _session_text_at(p0: tuple[float, float], c: tuple[float, float], p1: tuple[float, float]) -> tuple[float, float]:
    return ((p0[0] + p1[0]) / 2 + c[0]) / 2, ((p0[1] + p1[1]) / 2 + c[1]) / 2


def _mid(pts: list[tuple[float, float]]) -> tuple[float, float]:
    """折れ線の長さの真ん中の点。"""
    seg = [((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 for a, b in zip(pts, pts[1:])]
    half, acc = sum(seg) / 2, 0.0
    for (a, b), L in zip(zip(pts, pts[1:]), seg):
        if acc + L >= half and L > 0:
            t = (half - acc) / L
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        acc += L
    return pts[0]


_SHAPE_NAMES = {"router": "ルータ", "switch": "スイッチ", "firewall": "ファイアウォール", "load-balancer": "ロードバランサ",
                "server": "サーバー", "host": "端末", "unknown": "種類なし", "carrier-network": "キャリアの網",
                "internet": "インターネット", "site": "拠点", "l3": "L3 スイッチ (印)",
                "zone": "ゾーン (×機器の数)", "zone-stub": "外のゾーンへ", "floor-stub": "ほかのフロアへ",
                "site-type": "拠点の型 (×拠点の数)"}
_LINK_NAMES = {"physical": "物理", "lag": "LAG", "wan-primary": "回線 (主)", "wan-backup": "回線 (予備)",
               "tunnel": "トンネル", "management": "管理", "riser": "フロアをまたぐ線", "inter-building": "建物の間の線"}
_STATUS_NAMES = {"fail": "FAIL", "warn": "WARN", "guessed": "推測", "added": "追加", "removed": "削除",
                 "drift": "ずれ", "unsupported": "部品なし", "changed": "変更"}


def _legend(notation: _D, used: dict[str, set], zcol: dict[str, str], width: float,
            layer: tuple[str, str, str] | None = None, regions: dict[str, str] | None = None,
            extra: list[tuple[str, str]] | None = None, roles: list[str] | None = None,
            table: list[tuple[str, str]] | None = None) -> tuple[str, float]:
    """図で使った表現だけの凡例と、その高さ。extra: 図に固有の項目 (記号の SVG, 名前)。roles: 使った役割の印 (規約の
    role-marks の ID)。table: 図に書ききれず番号などにしたもの (見出し, 中身)。凡例の下に 1 行ずつ、長ければ折り返す。"""
    shapes, links_n, marks = notation["shapes"], notation["links"], notation.get("status-marks") or {}
    items: list[str] = []
    col_w, x, y, row = 150, 12, 18, 0
    cells: list[tuple[str, str]] = []
    for k in [s for s in shapes if s in used["shape"]] + (["l3"] if "l3" in used["shape"] else []):
        if k == "l3":
            g = '<text class="l3" x="0" y="4">L3</text>'
        else:
            g = f'<g stroke="#666" color="#666" fill="#fff" stroke-width="1.5" transform="scale(0.55)">{_icon(shapes[k], 0, 0)}</g>'
        cells.append((g, _SHAPE_NAMES.get(k, k)))
    for k in [k for k in links_n if k in used["link"]]:
        spec = links_n[k]
        pat = spec.get("pattern", "solid")
        dash = {"dashed": "6 4", "dotted": "1.5 3", "double-dashed": "8 5"}.get(pat, "")
        da = f' stroke-dasharray="{dash}"' if dash else ""
        color = spec.get("color") or notation["palettes"]["neutral"]["line"]
        if pat.startswith("double"):
            g = (f'<path d="M-16,0 H16" stroke="{color}" stroke-width="5"{da}/>'
                 f'<path d="M-16,0 H16" stroke="#fff" stroke-width="1.5"/>')
        else:
            g = f'<path d="M-16,0 H16" stroke="{color}" stroke-width="1.5"{da}/>'
        cells.append((g, _LINK_NAMES.get(k, k)))
    for w in sorted(used["width"]):
        lo = [r for r in notation["line-width"] if float(r["width"]) == w]
        lab = f"{_bw_text(lo[0]['min-mbps']) or '0'} 以上" if lo and lo[0]["min-mbps"] else "1G 未満・不明"
        cells.append((f'<path d="M-16,0 H16" stroke="#333" stroke-width="{w}"/>', f"帯域 {lab}"))
    for z in sorted(used["zone"], key=natural_key):
        cells.append((f'<rect x="-10" y="-7" width="20" height="14" fill="#fff" stroke="{zcol[z]}" stroke-width="2"/>',
                      f"ゾーン {z}"))
    for rname, rc in (regions or {}).items():
        cells.append((f'<rect x="-10" y="-7" width="20" height="14" rx="3" fill="#fff" stroke="{rc}" stroke-width="2"/>',
                      f"地域 {rname}"))
    if layer:
        name, col, off = layer
        base, _, sub = name.partition(":")
        lname = ((notation.get("layers") or {}).get(base) or {}).get("name", base) + (f" {sub}" if sub else "")
        cells.append((f'<path d="M-16,0 H16" stroke="{col}" stroke-width="2.5"/>', f"{lname} に入る"))
        cells.append((f'<path d="M-16,0 H16" stroke="{off}" stroke-width="2.5"/>', "入らない"))
        if "__session" in used["status"]:
            cells.append((f'<path d="M-16,0 H16" stroke="{col}" stroke-width="1.6" stroke-dasharray="5 4"/>',
                          "VPN (RT の合う PE)" if base == "vrf" else "セッション (BGP)"))
    for r in roles or []:
        spec = notation["role-marks"][r]
        cells.append((_pills([str(spec["tag"])], 0, -PILL_H / 2, layer[1] if layer else "#666"), str(spec["name"])))
    cells += extra or []
    for s in [s for s in STATUS_ORDER if s in used["status"]]:
        cells.append((f'<circle r="7.5" fill="#fff" stroke="#000"/><text class="bt" y="4">{_e(marks.get(s, {}).get("badge", "?"))}</text>',
                      _STATUS_NAMES.get(s, s)))
    per_row = max(1, int((max(width, 560) - 24) // col_w))
    i = 0                                     # 次の升目。隣の見本に掛かる長い名前は 2 升以上使う
    for g, lab in cells:
        span = min(per_row, max(1, math.ceil((text_width(lab, 6.6) + 44) / col_w)))
        if i % per_row + span > per_row:
            i += per_row - i % per_row
        cx, cy = x + (i % per_row) * col_w + 20, y + 14 + (i // per_row) * 26
        items.append(f'<g transform="translate({cx},{cy})">{g}</g><text x="{cx + 24}" y="{cy + 4}">{_e(lab)}</text>')
        i += span
    rows = (i + per_row - 1) // per_row
    h = y + 14 + rows * 26 + 8
    tx = x + max([28.0, *(text_width(name, 7.6) + 9 for name, _ in table or [])])      # 中身の左端をそろえる
    for name, text in table or []:
        room = max(width, 560) - 24 - tx
        for k, line in enumerate(_fold(text, room)):
            items.append((f'<text x="{x}" y="{h:.1f}" style="font-weight:bold">{_e(name)}</text>' if k == 0 else "")
                         + f'<text x="{tx:.1f}" y="{h:.1f}">{_e(line)}</text>')
            h += 16
    ver = (notation.get("legend") or {}).get("show-version", True)
    head = f'<text x="{x}" y="{y}" style="font-weight:bold">凡例' + (
        f' (表記の規約 v{_e(notation.get("version", ""))})' if ver else "") + "</text>"
    return head + "".join(items), h
