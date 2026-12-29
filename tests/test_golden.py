"""見た目の変化を捕まえる。図そのもの (SVG) を、前に確かめた基準と比べる。

- tests/golden/diagram.json: サンプル × 図 × レイヤー × 線の引き方の、SVG の要約 (ハッシュ)。広く浅く
- images/*.svg: README に載せている図。SVG ごと比べるので、変わった所は git diff や画像で見られる

意図して見た目を変えたときは、基準を作り直して、差を確かめてからコミットする:

    D2V_UPDATE_GOLDEN=1 uv run --extra dev pytest -q tests/test_golden.py
    git diff --stat tests/golden images

小数は 0.1 に丸めて比べる (OS や Python の版による末尾の桁の違いは見ない)。
"""
from __future__ import annotations

import copy
import json
import os

from d2v.diagram import load_notation, render, views

from cases import FIXTURE, ROOT, cases, digest, models, normalize

UPDATE = bool(os.environ.get("D2V_UPDATE_GOLDEN"))
GOLDEN = ROOT / "tests" / "golden" / "diagram.json"
IMAGES = ROOT / "images"
NOTATION = load_notation(FIXTURE)
HOWTO = "意図した変化なら D2V_UPDATE_GOLDEN=1 で基準を作り直す (tests/test_golden.py の先頭を参照)"


def _nosplit() -> dict:
    n = copy.deepcopy(NOTATION)
    n.pop("split", None)
    return n


def _all_cases():
    yield from cases(NOTATION)
    # 分割しない 1 枚の図 (大きい図の配置と配線) と、保存した位置での描き直し
    n = _nosplit()
    for name in ("topology_medium", "topology_large", "enterprise_sites"):
        for r in ("straight", "ortho", "auto"):
            yield f"{name}/nosplit/-/{r}", models()[name], {"routing": r, "_notation": n}
            yield f"{name}/nosplit-noagg/-/{r}", models()[name], {"routing": r, "aggregate": False, "_notation": n}


def test_diagrams_match_the_golden_digests():
    now = {}
    for key, m, kw in _all_cases():
        kw = dict(kw)
        now[key] = digest(render(m, notation=kw.pop("_notation", NOTATION), **kw).svg)
    if UPDATE:
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(now, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    old = json.loads(GOLDEN.read_text(encoding="utf-8"))
    changed = sorted(k for k in now if k in old and old[k] != now[k])
    added, gone = sorted(set(now) - set(old)), sorted(set(old) - set(now))
    msg = [f"図が変わった: {len(changed)} / {len(now)} 枚"] + [f"  {k}" for k in changed[:30]]
    msg += [f"基準に無い図: {len(added)} 枚"] + [f"  {k}" for k in added[:10]] if added else []
    msg += [f"基準にあって描かなくなった図: {len(gone)} 枚"] + [f"  {k}" for k in gone[:10]] if gone else []
    assert not (changed or added or gone), "\n".join(msg + [HOWTO])


def _images() -> dict[str, tuple[dict, dict]]:
    """README の図: ファイル名 → (モデル, render の引数)。
    `main.py -i <サンプル> --notation tests/fixtures/notation.yaml --routing auto` (題も同じ) で描いたものと同じ。"""
    ms = models()
    lg = ms["topology_large"]
    out = {
        "sample_topology_small.svg": (ms["topology_small"], {"routing": "auto", "title": "構成図"}),
        "sample_topology_medium.svg": (ms["topology_medium"], {"routing": "auto", "title": "構成図"}),
        "sample_topology_medium_straight.svg": (ms["topology_medium"], {"routing": "straight", "title": "構成図"}),
        "sample_topology_large_zones.svg": (lg, {"routing": "auto", "view": "zones", "title": "ゾーンの概要"}),
        "sample_topology_large_focus-spine-01-1hop.svg": (lg, {"routing": "auto", "view": "device", "device": "spine-01",
                                                               "hops": 1, "title": "spine-01 の周り (1 ホップ)"}),
    }
    for f, name, oid, title in (("sample_ipsec_cisco_overlay.ipsec-main", "ipsec_cisco", "overlay:ipsec-main", "拠点間 VPN"),
                                ("sample_srv6_lab_overlay.vrf.CUST-A", "srv6_lab", "vrf:CUST-A", "L3VPN CUST-A"),
                                ("sample_evpn_irb_overlay.evpn", "evpn_irb", "evpn", "EVPN VXLAN"),
                                ("sample_sdwan_lab_overlay.sdwan-main", "sdwan_lab", "overlay:sdwan-main", "SD-WAN")):
        out[f"{f}.svg"] = (ms[name], {"view": "overlay", "overlay_id": oid, "title": f"オーバーレイ {title}"})
    for v in views(lg, notation=NOTATION):
        if v.get("view") == "zone":
            z = v["zone"]
            out[f"sample_topology_large_zone-{z}.svg"] = (lg, {"routing": "auto", "view": "zone", "zone": z, "title": f"ゾーン {z}"})
    return out


def test_readme_images_are_current():
    want = _images()
    assert sorted(want) == sorted(p.name for p in IMAGES.glob("*.svg")), "images/ の SVG と、テストが知っている図の一覧が違う"
    stale = []
    for name, (m, kw) in sorted(want.items()):
        svg = render(m, notation=NOTATION, **kw).svg
        p = IMAGES / name
        if normalize(p.read_text(encoding="utf-8")) != normalize(svg):
            stale.append(name)
            if UPDATE:
                p.write_text(svg, encoding="utf-8")
    assert not stale or UPDATE, "README の図が今のコードと違う: " + ", ".join(stale) + "\n" + HOWTO
