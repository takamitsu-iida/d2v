"""レイヤーの図の文字が図に収まらないとき、短い印 (SVI①・HSRP①・NW①) にして、中身を凡例の下の表に全部書く。

L2 のトランクと役割の印は l2notes.py。ここはそれに、どのレイヤーにも共通の 2 つを足す:
- 機器の文字 (LayerInfo.nodes): 決まった行数に収まれば、そのまま書く。収まらなければ、長いものから印にする
- 線の文字 (LayerInfo.links): LINK_MAX 文字を超えたら印にする
同じ種類で同じ中身は同じ番号。図に書く短い文字だけでは中身が欠けるもの (LayerInfo.details の lossy) は、必ず印にする。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from d2v.diagram.l2notes import L2Notes, circled, l2_notes
from d2v.diagram.layers import Detail, LayerInfo
from d2v.diagram.semantics import natural_key

_D = dict[str, Any]
SEP = " · "
LINK_MAX = 26         # 線の文字の上限
_LINK_TAG = {"l3": "NW", "vrf": "NW", "l2": "VLAN", "routing": "経路"}


@dataclass
class LayerNotes(L2Notes):
    nodes: dict[str, list[str]] = field(default_factory=dict)      # 機器 → 名前の下に書く行


def wrap(parts: list[str], width: int) -> list[str]:
    """並んだ値を「 · 」でつないで、width 文字に収まる行に分ける (1 つの値は切らない)。"""
    out: list[str] = []
    for p in parts:
        if out and len(out[-1]) + len(SEP) + len(p) <= width:
            out[-1] += SEP + p
        else:
            out.append(p)
    return out


def _split(text: str) -> Detail:
    """中身の分かっていない文字: 先頭の語 (OSPF・RD・部分 など) を印の名前にする。"""
    m = re.match(r"([^\s→①-⑳]{1,8})(?:\s+|(?=→))(.+)$", text)
    return Detail(text, m[1], m[2]) if m else Detail(text, "注", text)


def _parts(layer: LayerInfo, nid: str) -> list[Detail]:
    """機器の文字を、種類ごとの (図に書く文字, 印の名前, 中身) に分ける。同じ種類が続けば 1 つの印にまとめる。"""
    known = {d.text: d for d in layer.details.get(nid, [])}
    return [known.get(p) or _split(p) for p in layer.nodes.get(nid, "").split(SEP) if p]


def layer_notes(layer: LayerInfo | None, notation: _D, *, width: int = 20, lines: int = 2) -> LayerNotes:
    """width・lines: 機器の名前の下に書ける文字数と行数。1 つの値だけの行は 2 文字まではみ出してよい。"""
    out = LayerNotes(**vars(l2_notes(layer, notation)))
    if layer is None:
        return out
    seen: dict[tuple[str, str], str] = {}
    count: dict[str, int] = {}
    rows: dict[str, list[tuple[str, str]]] = {}                    # 印の名前 → 表の行 (種類ごとに番号の順で並べる)

    def ref(tag: str, full: str) -> str:
        if (tag, full) not in seen:
            count[tag] = count.get(tag, 0) + 1
            seen[(tag, full)] = f"{tag}{circled(count[tag])}"
            rows.setdefault(tag, []).append((seen[(tag, full)], full))
        return seen[(tag, full)]

    for nid in sorted(layer.nodes, key=natural_key):
        parts = _parts(layer, nid)
        marked = {d.tag for d in parts if d.lossy}

        def shown(final: bool = False) -> list[str]:
            res: list[str] = []
            for k, d in enumerate(parts):
                if d.tag not in marked:
                    res.append(d.text)
                elif all(x.tag != d.tag for x in parts[:k]):      # 同じ種類は 1 つの印に
                    full = ", ".join(dict.fromkeys(x.full for x in parts if x.tag == d.tag))
                    res.append(ref(d.tag, full) if final else d.tag + "①")
            return res

        def fits() -> bool:
            ls = wrap(shown(), width)
            return len(ls) <= lines and all(len(t) <= width + 2 for t in ls)

        size = {t: sum(len(d.text) for d in parts if d.tag == t) for t in {d.tag for d in parts}}
        while not fits() and set(size) - marked:
            marked.add(min(set(size) - marked, key=lambda t: (-size[t], t)))
        out.nodes[nid] = wrap(shown(final=True), width)
        out.tips[nid] = out.tips.get(nid, []) + [f"{t}: " + ", ".join(dict.fromkeys(d.full for d in parts if d.tag == t))
                                                 for t in dict.fromkeys(d.tag for d in parts) if t in marked]
    tag = _LINK_TAG.get(layer.layer.partition(":")[0], "値")
    for i, text in sorted(layer.links.items()):
        if len(out.refs.get(i, text)) > LINK_MAX:
            out.refs[i] = ref(tag, text)
    out.table += [r for rs in rows.values() for r in rs]
    return out
