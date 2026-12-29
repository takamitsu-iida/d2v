"""L2 の図の文字を短くする: 長いトランクの VLAN は番号 (T①) に、役割の印 (ゲートウェイの主・ルート) は札に。
図に書ききれないものは、凡例の下の表 (見出し, 中身) に全部書く (黙って落とさない)。

どの機器が主・ルートかは解かない。呼び出し側が render の notes で渡す (layers.annotate)。文字・上限は規約の role-marks と
layers.l2.link-max-chars。規約に無ければ何もしない (前の版の規約でも描ける)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from d2v.diagram.layers import LayerInfo, vlan_text
from d2v.diagram.semantics import natural_key

_D = dict[str, Any]


@dataclass
class L2Notes:
    refs: dict[int, str] = field(default_factory=dict)             # g.links の番号 → 番号に置き換えた文字 (T①)
    pills: dict[str, list[str]] = field(default_factory=dict)      # 機器 → 札の文字
    tips: dict[str, list[str]] = field(default_factory=dict)       # 機器 → 説明 (VLAN を全部)
    marks: list[str] = field(default_factory=list)                 # 使った印 (規約の role-marks の ID。凡例に出す)
    table: list[tuple[str, str]] = field(default_factory=list)     # 凡例の下の表


def _circled(n: int) -> str:
    for lo, hi, base in ((1, 20, 0x2460), (21, 35, 0x3251), (36, 50, 0x32B1)):
        if lo <= n <= hi:
            return chr(base + n - lo)
    return f"({n})"


def text_width(s: str, char: float) -> float:
    """文字の幅の見込み。丸つき数字・日本語は全角。"""
    return sum(char if ord(c) < 0x2000 else 11.0 for c in s)


def _short(vlans: list[int], limit: int) -> str:
    """番号の並びを limit 文字までに。収まらなければ先頭のいくつかと「ほか N」(N は VLAN の数)。"""
    full = vlan_text(vlans)
    if not limit or len(full) <= limit:
        return full
    head: list[int] = []
    for k in range(1, len(vlans)):
        if len(vlan_text(vlans[:k])) + len(f" ほか {len(vlans) - k}") > limit:
            break
        head = vlans[:k]
    head = head or vlans[:1]
    return f"{vlan_text(head)} ほか {len(vlans) - len(head)}"


def _trunk(text: str) -> str:
    """表に書くトランクの中身: "T 10,20 n99" → "VLAN 10,20 (ネイティブ 99)"。"""
    vlans, _, native = text[2:].partition(" n")
    return f"VLAN {vlans}" + (f" (ネイティブ {native})" if native else "")


def l2_notes(layer: LayerInfo | None, notation: _D) -> L2Notes:
    out = L2Notes()
    if layer is None or layer.layer != "l2":
        return out
    spec = notation.get("role-marks") or {}
    limit = int(spec.get("scope-max-chars") or 0)
    rows: list[tuple[str, str]] = []
    for nid in sorted(layer.marks, key=natural_key):
        got = [(m["mark"], sorted(m.get("vlans") or []), bool(m.get("all"))) for m in layer.marks[nid] if m.get("mark") in spec]
        groups: list[tuple[list[str], list[int], bool]] = []
        for mark, vlans, every in got:                 # VLAN が同じ印は 1 つの札に
            same = next((g for g in groups if (g[2] and every) or (g[2] == every and g[1] == vlans)), None)
            if same:
                same[0].append(mark)
            else:
                groups.append(([mark], vlans, every))
            out.marks += [mark] if mark not in out.marks else []
            out.tips.setdefault(nid, []).append(f"{spec[mark]['name']}: VLAN {vlan_text(vlans)}")
        for ids, vlans, every in groups:
            tag = "・".join(str(spec[i]["tag"]) for i in ids)
            text = "" if every else _short(vlans, limit)
            out.pills.setdefault(nid, []).append(f"{tag} {text}".strip())
            if text and text != vlan_text(vlans):
                rows.append((f"{nid} の{tag}", f"VLAN {vlan_text(vlans)}"))
    out.marks.sort(key=list(spec).index)
    for x in layer.undecided:
        if x.get("mark") in spec and x.get("vlans"):
            rows.append(("印なし", f"{spec[x['mark']]['name']}が設計の値から決まらない: VLAN {vlan_text(x['vlans'])}"))

    cap = int(((notation.get("layers") or {}).get("l2") or {}).get("link-max-chars") or 0)
    seen: dict[str, str] = {}
    for i, text in sorted(layer.links.items()):
        if not cap or len(text) <= cap or "T " not in text:
            continue
        parts = []
        for p in text.split(" / "):
            if p.startswith("T "):
                p = seen.setdefault(p, "T" + _circled(len(seen) + 1))
            parts.append(p)
        out.refs[i] = " / ".join(parts)
    out.table = [(ref, _trunk(full)) for full, ref in seen.items()] + rows
    return out
