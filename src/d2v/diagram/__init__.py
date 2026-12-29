"""決定論の構成図 (拠点の図、段 2)。LLM と Graphviz を使わない。依存は PyYAML だけ。

    from d2v.diagram import load_notation, render, site_ids
    d = render(model, notation=load_notation("notation.yaml"), site="HQ",
               overlay={"core-01": {"status": ["warn"], "note": "WARN 2 件"}}, positions=saved)
    d.svg          # SVG の文字列 (要素に data-host / data-link)
    d.positions    # 次に渡す位置 (保存して、人が pinned を付けられる)
    d.metrics      # 物差し (metrics.measure)
    d.warnings     # 推測した段など

表記の規約 (notation) は configbrain2 の docs/diagram/notation.yaml (社内標準)。d2v は色・形・線をコードに持たない。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from d2v.diagram.layers import LAYERS, LayerInfo, annotate, vrf_names
from d2v.diagram.floors import floor_buildings, render_floors
from d2v.diagram.concept import concept_graph, render_concept
from d2v.diagram.wide import render_wide, wide_graph, wide_sites
from d2v.diagram.overlays import overlay_views, render_overlay
from d2v.diagram.layout import Placement, layout
from d2v.diagram.metrics import measure, stability
from d2v.diagram.semantics import NO_FLOOR, NO_SITE, NO_ZONE, SiteGraph, device_sites, floor_of, restrict_floor, build, neighborhood, restrict, site_ids, zone_overview, zones
from d2v.diagram.svg import render_svg

__all__ = ["Diagram", "load_notation", "render", "views", "site_ids", "stability", "build", "layout", "measure",
           "NO_ZONE", "NO_SITE", "LAYERS", "has_layer", "device_sites", "vrf_names", "layers_of", "floor_views", "NO_FLOOR", "wide_sites", "wide_graph", "concept_graph", "has_concept",
           "overlay_views"]

REQUIRED = ("version", "tiers", "shapes", "palettes", "links", "line-width")


@dataclass
class Diagram:
    svg: str
    positions: dict[str, Any]
    metrics: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    notation_version: str = ""
    graph: SiteGraph | None = None
    placement: Placement | None = None
    layer: LayerInfo | None = None


def load_notation(src: str | Path | dict) -> dict:
    """表記の規約を読む。足りないキーがあれば ValueError。"""
    data = src if isinstance(src, dict) else yaml.safe_load(Path(src).read_text(encoding="utf-8"))
    missing = [k for k in REQUIRED if k not in (data or {})]
    if missing:
        raise ValueError(f"表記の規約に {', '.join(missing)} がありません")
    return data


def views(model: dict, *, notation: dict, site: str | None = None, aggregate: bool = True) -> list[dict]:
    """描く図の一覧。機器が規約の split.max-nodes を超え、ゾーンが 2 つ以上あれば、ゾーンの概要とゾーンごとの図に分ける。
    それぞれ {"view": "site"|"zones"|"zone", "zone": …, "key": 保存の名前}。"""
    g = build(model, notation, site=site, aggregate=aggregate)
    mx = int(((notation.get("split") or {}).get("max-nodes")) or 0)
    base = site or "all"
    zs = zones(g)
    if not mx or len(g.nodes) <= mx or len(zs) < 2:
        return [{"view": "site", "zone": None, "key": base}]
    return [{"view": "zones", "zone": None, "key": f"{base}.zones"}] + [
        {"view": "zone", "zone": z, "key": f"{base}.zone.{z}"} for z in zs]


def render(model: dict, *, notation: dict, site: str | None = None, overlay: dict | None = None,
           positions: dict | None = None, aggregate: bool = True, title: str | None = None,
           view: str = "site", zone: str | None = None, device: "str | list[str] | None" = None, layer: str | None = None,
           building: str | None = None, floor: str | None = None, hops: int = 1, notes: dict | None = None,
           routing: str | None = None, overlay_id: str | None = None) -> Diagram:
    """拠点の図を描く。site を省くとモデルの機器すべて。view="zones" はゾーンの概要、view="zone" は 1 つのゾーン、
    view="device" は機器 device と直につながる相手 (段 3。端末はまとめない)。device に複数の機器、hops に 0 か 2 以上を
    渡すと、その機器たちから hops 本の線でたどれる相手まで (エディタのフォーカスプレビュー)。
    layer (l2・l3・routing) を付けると、同じ配置の上にそのレイヤーを重ねる (layers.py)。notes はレイヤーに呼び出し側が
    添える文字 ({"subnets": {サブネット: 文字}, "nodes": {機器: 文字}}。layers.annotate)。
    view="floors" はフロアの 2.5D (floors.py。位置は保存しない)、view="floor" は building・floor の 1 フロアの 2D。
    view="wide" は広域の図 (段 1。拠点と回線。wide.py)。
    view="overlay" はオーバーレイの図 (overlays.py)。overlay_id は overlay_views が返す ID (overlay:<ID>・vrf:<名前>・evpn)。
    引数の overlay (機器の状態) とは別のもの。
    routing は線の引き方: "straight" (斜めの直線。既定)・"ortho" (直交。実験。ortho.py)・"auto" (描く線が
    少なければ直交、多ければ直線。layout.layout)。省くと規約の layout.routing。auto の閾値は規約の layout.auto-max-links
    (無ければ 25)。auto のとき、選んだ方式と根拠は metrics の routing・routing_auto に入る。"""
    if view == "concept":          # 構想 (段 0。concept.py)。拠点の型ごと
        svg, warn, cg = render_concept(model, notation, title=title or "")
        return Diagram(svg=svg, positions={}, metrics={"types": len(cg["types"]), "networks": len(cg["networks"]),
                                                      "off_type": sum(len(t["off"]) for t in cg["types"].values())},
                       warnings=warn, notation_version=str(notation.get("version", "")), graph=None)
    if view == "wide":             # 広域 (段 1。wide.py)。拠点の図の意味付けは使わない
        svg, warn, wg = render_wide(model, notation, overlay=overlay, title=title or "")
        return Diagram(svg=svg, positions={}, metrics={"nodes": len(wg["nodes"]), "links": len(wg["drops"]) + len(wg["direct"]),
                                                      "networks": len(wg["networks"])},
                       warnings=warn, notation_version=str(notation.get("version", "")), graph=None)
    if view == "overlay":          # オーバーレイ (overlays.py)。モデル全体から描く (site は使わない)
        svg, warn, ov = render_overlay(model, notation, overlay_id or "", overlay=overlay, title=title)
        return Diagram(svg=svg, positions={}, metrics={"nodes": len(ov.ends) + len(ov.transit), "links": len(ov.drops) + len(ov.links),
                                                      "tunnels": len(ov.tracks)},
                       warnings=warn, notation_version=str(notation.get("version", "")), graph=None)
    g = build(model, notation, site=site, aggregate=aggregate and view != "device")
    if view == "floors":
        li = annotate(model, g, layer, notes) if layer else None
        svg, warn = render_floors(g, notation, overlay=overlay, title=title if title is not None else (site or ""), layer=li)
        return Diagram(svg=svg, positions={}, metrics={"nodes": len(g.nodes), "links": len(g.links)},
                       warnings=list(g.warnings) + warn, notation_version=str(notation.get("version", "")), graph=g,
                       layer=li)
    if view == "floor":
        g = restrict_floor(g, building or "", floor or "")
    elif view == "device":
        g = neighborhood(g, device or "", hops)
    elif view == "zones":
        g = zone_overview(g)
    elif view == "zone":
        g = restrict(g, zone or NO_ZONE)
    lay = notation.get("layout") or {}
    want = str(routing or lay.get("routing") or "straight")
    if want not in ("straight", "ortho", "auto"):
        raise ValueError(f"routing は straight・ortho・auto のどれか: {want}")
    auto = {"auto_max_links": int(lay["auto-max-links"])} if lay.get("auto-max-links") else {}
    pl = layout(g, positions, max_per_row=int(lay.get("max-per-row") or 0), routing=want, **auto)
    info = annotate(model, g, layer, notes) if layer else None
    svg = render_svg(g, pl, notation, overlay=overlay, title=title if title is not None else (site or ""), layer=info)
    metrics = measure(g, pl)
    if want == "auto":
        metrics.update(routing=pl.routing, routing_auto=pl.auto)
    return Diagram(svg=svg, positions=pl.positions, metrics=metrics, warnings=list(g.warnings),
                   notation_version=str(notation.get("version", "")), graph=g, placement=pl, layer=info)


def has_layer(model: dict, *, notation: dict, layer: str, site: str | None = None, view: str = "site",
              zone: str | None = None) -> bool:
    """その図にレイヤーの値があるか (無ければレイヤーの図を作らない)。"""
    g = build(model, notation, site=site, aggregate=True)
    if view == "zone":
        g = restrict(g, zone or NO_ZONE)
    elif view == "zones":
        return False
    return not annotate(model, g, layer).empty


def layers_of(model: dict) -> list[str]:
    """描けるレイヤーの名前: l2・l3・routing と、モデルの VRF ごとの vrf:<名前>。"""
    return list(LAYERS) + [f"vrf:{n}" for n in vrf_names(model)]


def floor_views(model: dict, *, notation: dict, site: str | None = None) -> list[dict]:
    """フロアの図の一覧: 2.5D を選べる建物があれば {"view": "floors"} と、その建物のフロアごとの {"view": "floor"}。
    無ければ空 (既定は 2D。2.5D は選べるときだけ)。"""
    g = build(model, notation, site=site)
    blds = floor_buildings(g)
    if not blds:
        return []
    base = site or "all"
    out = [{"view": "floors", "key": f"{base}.floors", "building": None, "floor": None}]
    seen = set()
    for nid, n in sorted(g.nodes.items(), key=lambda kv: (kv[1].floor_level if kv[1].floor_level is not None else 10 ** 6)):
        if n.kind == "external":
            continue
        b, f, _lv = floor_of(g, nid)
        if b in blds and (b, f) not in seen:
            seen.add((b, f))
            out.append({"view": "floor", "key": f"{base}.floor.{b}.{f}", "building": b, "floor": f})
    return out


def has_concept(model: dict) -> bool:
    """構想の図を描けるか: 拠点の型があり、拠点が 2 つ以上あるとき。"""
    from d2v.diagram.semantics import _nm
    sd = (_nm(model).get("sites") or {})
    return bool(sd.get("site-type")) and len([s for s in sd.get("site") or [] if s.get("site-id")]) >= 2
