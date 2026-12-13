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

from d2v.diagram.layout import Placement, layout
from d2v.diagram.metrics import measure, stability
from d2v.diagram.semantics import SiteGraph, build, site_ids
from d2v.diagram.svg import render_svg

__all__ = ["Diagram", "load_notation", "render", "site_ids", "stability", "build", "layout", "measure"]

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


def load_notation(src: str | Path | dict) -> dict:
    """表記の規約を読む。足りないキーがあれば ValueError。"""
    data = src if isinstance(src, dict) else yaml.safe_load(Path(src).read_text(encoding="utf-8"))
    missing = [k for k in REQUIRED if k not in (data or {})]
    if missing:
        raise ValueError(f"表記の規約に {', '.join(missing)} がありません")
    return data


def render(model: dict, *, notation: dict, site: str | None = None, overlay: dict | None = None,
           positions: dict | None = None, aggregate: bool = True, title: str | None = None) -> Diagram:
    """拠点の図を描く。site を省くとモデルの機器すべて。"""
    g = build(model, notation, site=site, aggregate=aggregate)
    pl = layout(g, positions)
    svg = render_svg(g, pl, notation, overlay=overlay, title=title if title is not None else (site or ""))
    return Diagram(svg=svg, positions=pl.positions, metrics=measure(g, pl), warnings=list(g.warnings),
                   notation_version=str(notation.get("version", "")), graph=g, placement=pl)
