"""python -m d2v.diagram <モデル.yaml> --notation <notation.yaml> [--site <ID>|--all-sites] [-o <出力>]

拠点の図の SVG と、位置 (positions.json)・物差し (metrics.json) を書く。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from d2v.diagram import load_notation, render, site_ids, views


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m d2v.diagram", description="決定論の構成図 (拠点の図)")
    ap.add_argument("model")
    ap.add_argument("--notation", required=True, help="表記の規約 (notation.yaml)")
    ap.add_argument("--site", help="拠点の ID (省くとモデルの機器すべて)")
    ap.add_argument("--all-sites", action="store_true", help="拠点ごとに 1 枚ずつ")
    ap.add_argument("--positions", help="保存した位置 (図の key → 位置 の JSON。前の出力の *.positions.json をまとめたもの)")
    ap.add_argument("--no-aggregate", action="store_true", help="端末を ×N にまとめない")
    ap.add_argument("--routing", choices=["straight", "ortho", "auto"],
                    help="線の引き方 (省くと規約の layout.routing。無ければ straight)。auto は図の機器が少なければ直交、多ければ直線 (規約の layout.auto-max-nodes。無ければ 40)")
    ap.add_argument("-o", "--out", default="output/diagram", help="出力のフォルダ")
    a = ap.parse_args(argv)

    model = yaml.safe_load(Path(a.model).read_text(encoding="utf-8"))
    notation = load_notation(a.notation)
    saved = json.loads(Path(a.positions).read_text(encoding="utf-8")) if a.positions else {}
    targets = site_ids(model) if a.all_sites else [a.site]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(a.model).stem
    jobs = [(s, v) for s in targets for v in views(model, notation=notation, site=s, aggregate=not a.no_aggregate)]
    for s, v in jobs:
        name = f"{stem}_{v['key']}"
        title = " / ".join(x for x in (s, "ゾーンの概要" if v["view"] == "zones" else v["zone"]) if x)
        d = render(model, notation=notation, site=s, positions=saved.get(v["key"]) if a.positions else None,
                   aggregate=not a.no_aggregate, view=v["view"], zone=v["zone"], title=title, routing=a.routing)
        (out / f"{name}.svg").write_text(d.svg, encoding="utf-8")
        (out / f"{name}.positions.json").write_text(json.dumps(d.positions, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / f"{name}.metrics.json").write_text(json.dumps(d.metrics, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{out / (name + '.svg')}  {d.metrics}")
        for w in d.warnings:
            print(f"  注意: {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
