"""テストで描く図の一覧 (見た目のテストと、規約の正本のテストが使う)。

case は (キー, モデル, render に渡す引数)。キーは「サンプル名/図の key/レイヤー/線の引き方」。
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Iterator

import yaml

from d2v.diagram import layers_of, overlay_views, site_ids, views

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "yang" / "examples"
FIXTURE = ROOT / "tests" / "fixtures" / "notation.yaml"
# 規約の正本 (configbrain2 の社内標準)。手元に無ければ、正本を使うテストは飛ばす (GitHub の CI には無い)
SOURCE = Path(os.environ.get("D2V_NOTATION_SOURCE") or Path.home() / "git" / "configbrain2" / "docs" / "diagram" / "notation.yaml")

_NUM = re.compile(r"-?\d+\.\d+(?:e-?\d+)?")


def models() -> dict[str, dict]:
    """構成図を描けるサンプル (network-model を持つもの)。"""
    out = {}
    for p in sorted(EXAMPLES.glob("sample_*.yaml")):
        m = yaml.safe_load(p.read_text(encoding="utf-8"))
        if isinstance(m, dict) and "network-model" in m:
            out[p.stem.removeprefix("sample_")] = m
    return out


def cases(notation: dict, routings: tuple[str | None, ...] = ("straight", "ortho")) -> Iterator[tuple[str, dict, dict[str, Any]]]:
    """サンプル × 拠点 × 規約が分ける図 × レイヤー × 線の引き方。routing が None なら規約のまま。"""
    for name, m in models().items():
        for site in [None, *site_ids(m)]:
            for v in views(m, notation=notation, site=site):
                kw = {k: v[k] for k in ("view", "zone", "floor") if v.get(k)}
                if site:                                   # views() の戻り値に site は無いので、ここで渡す
                    kw["site"] = site
                for layer in [None, *layers_of(m)]:
                    for r in routings:
                        key = "/".join([name, v["key"], layer or "-", r or "notation"])
                        yield key, m, {**kw, **({"layer": layer} if layer else {}), **({"routing": r} if r else {})}
        for v in overlay_views(m):                         # オーバーレイの図。線の引き方・レイヤーは無い
            yield f"{name}/{v['key']}/-/-", m, {"view": "overlay", "overlay_id": v["overlay_id"]}


def normalize(svg: str) -> str:
    """小数を 0.1 に丸める (OS や Python の版で末尾の桁が変わっても、同じ図は同じ文字列になるように)。"""
    def fix(mo: re.Match) -> str:
        s = f"{round(float(mo.group()), 1):.1f}"
        return "0.0" if s == "-0.0" else s
    return _NUM.sub(fix, svg)


def digest(svg: str) -> str:
    return hashlib.sha256(normalize(svg).encode("utf-8")).hexdigest()[:16]
