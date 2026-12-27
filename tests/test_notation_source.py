"""表記の規約の正本 (configbrain2 の docs/diagram/notation.yaml) と、テスト用の写し (tests/fixtures/notation.yaml)。

規約は 2 か所にある。正本だけを変えると、d2v のテストは通るのに本番の図が崩れることがありうるので、
正本が手元にあるときは、(1) 写しとの差が決めたものだけか、(2) 正本でサンプルが全部描けるか、を確かめる。
正本が無い所 (GitHub の CI) では飛ばす。正本の場所は環境変数 D2V_NOTATION_SOURCE で変えられる。
"""
from __future__ import annotations

import pytest

from d2v.diagram import load_notation, render

from cases import FIXTURE, SOURCE, cases

pytestmark = pytest.mark.skipif(not SOURCE.exists(), reason=f"規約の正本が無い: {SOURCE}")

# 写しと正本で違ってよい項目 (キーの道筋 → 正本の値)。違いを増やすときは、ここに理由と一緒に足す
ALLOWED = {
    "layout.routing": "auto",     # 正本は auto。写しは既定 (直線) のままにして、テストが線の引き方を引数で選ぶ
}


def _flat(d, pre=""):
    out = {}
    for k, v in (d or {}).items():
        key = f"{pre}.{k}" if pre else str(k)
        if isinstance(v, dict):
            out.update(_flat(v, key))
        else:
            out[key] = v
    return out


def test_fixture_matches_the_source_except_known_differences():
    src, fix = _flat(load_notation(SOURCE)), _flat(load_notation(FIXTURE))
    diff = {k: (fix.get(k, "(無い)"), src.get(k, "(無い)")) for k in sorted(set(src) | set(fix)) if src.get(k) != fix.get(k)}
    unexpected = {k: v for k, v in diff.items() if k not in ALLOWED or v[1] != ALLOWED[k]}
    assert not unexpected, "写しと正本が違う (写し, 正本): " + repr(unexpected)
    stale = sorted(k for k in ALLOWED if k not in diff)
    assert not stale, f"ALLOWED に、もう違っていない項目がある: {stale}"


def test_every_sample_draws_cleanly_with_the_source():
    n = load_notation(SOURCE)
    bad = []
    for key, m, kw in cases(n, routings=(None,)):          # 線の引き方は正本のまま
        try:
            d = render(m, notation=n, **kw)
        except Exception as e:                               # noqa: BLE001 どの図で落ちたかを集める
            bad.append(f"{key}: {type(e).__name__}: {e}")
            continue
        mt = d.metrics
        if not d.svg.startswith("<svg") or mt.get("overlaps") or mt.get("tier_violations") or mt.get("pair_violations"):
            bad.append(f"{key}: overlaps={mt.get('overlaps')} tier={mt.get('tier_violations')} pair={mt.get('pair_violations')}")
    assert not bad, "\n".join(bad)
