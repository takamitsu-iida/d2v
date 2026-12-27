"""トポロジの意味的 diff（構造差分）。

2 つの ``TopologyModel``（変更前 / 変更後）を比較し、行 diff ではなく
**構造的な変化**（ノード・エッジ・ゾーン・サブネットの追加/削除、ノード属性変更）を
``TopologyDiff`` として決定論的に算出する。

方針:
- 差分計算は純 Python・決定論的（LLM 非依存）。
- ノードは ``device-id``、サブネットは ``subnet-id``/prefix を安定キーに追跡する。
- エッジは **無向・ポート込みの正規化キー**（端点の {device-id, interface-id} 集合）で
  同一物理リンクを識別する。connection-id は表示ラベルにのみ使う（リネームで
  差分が発生しないようにするため）。

差分図と影響範囲の図は、決定論の構成図 (``d2v.diagram``) に状態を重ねて描く (Graphviz は使わない)。
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from pydantic import BaseModel, Field
from rich.console import Group, RenderableType
from rich.text import Text

from d2v._graph_utils import make_edge_key
from d2v.parser import TopologyModel

_YamlDict = dict[str, Any]

# ノード属性比較の対象フィールド（表示順）。
_NODE_FIELDS: tuple[str, ...] = ("device-type", "zone", "asn", "loopback", "interfaces")


# ---------------------------------------------------------------------------
# データモデル
# ---------------------------------------------------------------------------


class AttrChange(BaseModel):
    """ノード属性 1 件の変更。"""

    field: str            # 変更フィールド（device-type / zone / asn / loopback / interfaces）
    before: str | None
    after: str | None


class NodeChange(BaseModel):
    """既存ノードの属性変更。"""

    device_id: str
    changes: list[AttrChange]


class TopologyDiff(BaseModel):
    """2 トポロジ間の構造差分。"""

    nodes_added: list[str] = Field(default_factory=list)
    nodes_removed: list[str] = Field(default_factory=list)
    nodes_changed: list[NodeChange] = Field(default_factory=list)
    edges_added: list[str] = Field(default_factory=list)
    edges_removed: list[str] = Field(default_factory=list)
    zones_added: list[str] = Field(default_factory=list)
    zones_removed: list[str] = Field(default_factory=list)
    subnets_added: list[str] = Field(default_factory=list)
    subnets_removed: list[str] = Field(default_factory=list)
    summary: str = ""  # LLM 要約（Phase 2 で充填）

    def is_empty(self) -> bool:
        """構造変化が 1 件も無ければ True。"""
        return not (
            self.nodes_added
            or self.nodes_removed
            or self.nodes_changed
            or self.edges_added
            or self.edges_removed
            or self.zones_added
            or self.zones_removed
            or self.subnets_added
            or self.subnets_removed
        )


# ---------------------------------------------------------------------------
# 比較ヘルパ
# ---------------------------------------------------------------------------


def _iface_ids(dev: _YamlDict) -> set[str]:
    return {
        i.get("interface-id")
        for i in dev.get("interface", []) or []
        if i.get("interface-id")
    }


def _fmt(value: object) -> str | None:
    """属性値を比較・表示用の文字列に正規化する（None はそのまま）。"""
    if value is None:
        return None
    return str(value)


def _node_attrs(dev: _YamlDict) -> dict[str, str | None]:
    """ノードの比較対象属性を取り出す。"""
    ifaces = ", ".join(sorted(_iface_ids(dev)))
    return {
        "device-type": _fmt(dev.get("device-type")),
        "zone": _fmt(dev.get("zone")),
        "asn": _fmt(dev.get("asn")),
        "loopback": _fmt(dev.get("loopback")),
        "interfaces": ifaces or None,
    }


def _edge_label(conn: _YamlDict) -> str:
    """接続の表示ラベル（connection-id 優先、無ければ端点から合成）。"""
    cid = conn.get("connection-id")
    if cid:
        return str(cid)
    parts: list[str] = []
    for ep in conn.get("endpoint", []) or []:
        did = ep.get("device-id", "?")
        iid = ep.get("interface-id", "")
        parts.append(f"{did}[{iid}]" if iid else str(did))
    return " <-> ".join(parts)


def _edge_map(model: TopologyModel) -> dict[frozenset, str]:
    """接続キー → 表示ラベルの辞書を返す。"""
    result: dict[frozenset, str] = {}
    for conn in model.connections:
        key = make_edge_key(conn)
        if key is not None:
            result.setdefault(key, _edge_label(conn))
    return result


def _zone_set(model: TopologyModel) -> set[str]:
    return {
        z for dev in model.devices if (z := dev.get("zone"))
    }


def _subnet_map(model: TopologyModel) -> dict[str, str]:
    """サブネットキー（subnet-id 優先、無ければ prefix）→ 表示ラベル。"""
    result: dict[str, str] = {}
    for sn in model.subnets:
        prefix = sn.get("prefix")
        sid = sn.get("subnet-id")
        key = str(sid) if sid else (str(prefix) if prefix else None)
        if key is None:
            continue
        label = str(sid) if sid else str(prefix)
        if prefix and sid:
            label = f"{sid} ({prefix})"
        result.setdefault(key, label)
    return result


# ---------------------------------------------------------------------------
# 比較本体
# ---------------------------------------------------------------------------


def _compare_nodes(
    before: TopologyModel, after: TopologyModel
) -> tuple[list[str], list[str], list[NodeChange]]:
    before_ids = set(before.device_map)
    after_ids = set(after.device_map)
    nodes_added = sorted(after_ids - before_ids)
    nodes_removed = sorted(before_ids - after_ids)
    nodes_changed: list[NodeChange] = []
    for did in sorted(before_ids & after_ids):
        b_attrs = _node_attrs(before.device_map[did])
        a_attrs = _node_attrs(after.device_map[did])
        changes = [
            AttrChange(field=f, before=b_attrs[f], after=a_attrs[f])
            for f in _NODE_FIELDS
            if b_attrs[f] != a_attrs[f]
        ]
        if changes:
            nodes_changed.append(NodeChange(device_id=did, changes=changes))
    return nodes_added, nodes_removed, nodes_changed


def _compare_edges(
    before: TopologyModel, after: TopologyModel
) -> tuple[list[str], list[str]]:
    before_edges = _edge_map(before)
    after_edges = _edge_map(after)
    return (
        sorted(label for key, label in after_edges.items() if key not in before_edges),
        sorted(label for key, label in before_edges.items() if key not in after_edges),
    )


def _compare_zones(
    before: TopologyModel, after: TopologyModel
) -> tuple[list[str], list[str]]:
    before_zones = _zone_set(before)
    after_zones = _zone_set(after)
    return sorted(after_zones - before_zones), sorted(before_zones - after_zones)


def _compare_subnets(
    before: TopologyModel, after: TopologyModel
) -> tuple[list[str], list[str]]:
    before_subnets = _subnet_map(before)
    after_subnets = _subnet_map(after)
    return (
        sorted(label for key, label in after_subnets.items() if key not in before_subnets),
        sorted(label for key, label in before_subnets.items() if key not in after_subnets),
    )


def compare(before: TopologyModel, after: TopologyModel) -> TopologyDiff:
    """2 つのトポロジモデルを比較し ``TopologyDiff`` を返す。"""
    nodes_added, nodes_removed, nodes_changed = _compare_nodes(before, after)
    edges_added, edges_removed = _compare_edges(before, after)
    zones_added, zones_removed = _compare_zones(before, after)
    subnets_added, subnets_removed = _compare_subnets(before, after)
    return TopologyDiff(
        nodes_added=nodes_added,
        nodes_removed=nodes_removed,
        nodes_changed=nodes_changed,
        edges_added=edges_added,
        edges_removed=edges_removed,
        zones_added=zones_added,
        zones_removed=zones_removed,
        subnets_added=subnets_added,
        subnets_removed=subnets_removed,
    )


# ---------------------------------------------------------------------------
# LLM 自然言語サマリ（Phase 2: --summarize）
# ---------------------------------------------------------------------------


def summarize(diff: TopologyDiff, llm: Any | None = None) -> TopologyDiff:
    """構造差分に LLM で自然言語サマリを付与する（``summary`` を充填して返す）。

    差分の**内容だけ**を言語化する（捏造禁止はプロンプトで担保）。変化なしの
    ときは LLM を呼ばず、差分をそのまま返す。LLM 応答が空でも構造差分は不変。
    """
    if diff.is_empty():
        return diff

    if llm is None:
        from d2v.llm import get_llm

        llm = get_llm()

    from d2v.prompts import load_prompt

    payload = diff.model_dump(exclude={"summary"})
    system = load_prompt("diagram-diff.md")
    user = (
        "## 構造差分（JSON）\n\n```json\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}\n```"
    )
    response = llm.chat(system=system, user=user)
    text = _strip_code_fence(response).strip()
    return diff.model_copy(update={"summary": text})


def _strip_code_fence(text: str) -> str:
    """先頭・末尾のコードフェンス（```）を取り除く。"""
    m = re.search(r"```(?:\w+)?\s*(.*?)```", text, re.DOTALL)
    return m.group(1) if m else text


# ---------------------------------------------------------------------------
# rich 整形
# ---------------------------------------------------------------------------

_ADD_STYLE = "green"
_DEL_STYLE = "red"
_CHG_STYLE = "yellow"


def render_diff(diff: TopologyDiff) -> RenderableType:
    """差分を rich renderable（＋/−/~ 記号つき）に整形する。"""
    if diff.is_empty():
        return Text("= 構造上の変化はありません。", style="bold green")

    summary = Text()
    summary.append("差分サマリ  ", style="bold")
    summary.append(
        f"+ノード {len(diff.nodes_added)}  -ノード {len(diff.nodes_removed)}  "
        f"~ノード {len(diff.nodes_changed)}  ",
    )
    summary.append(f"+エッジ {len(diff.edges_added)}  -エッジ {len(diff.edges_removed)}")

    body = Text()

    def _lines(title: str, items: list[str], sign: str, style: str) -> None:
        if not items:
            return
        body.append(f"\n{title}\n", style="bold")
        for item in items:
            body.append(f"  {sign} ", style=style)
            body.append(f"{item}\n")

    _lines("ノード追加", diff.nodes_added, "+", _ADD_STYLE)
    _lines("ノード削除", diff.nodes_removed, "-", _DEL_STYLE)

    if diff.nodes_changed:
        body.append("\nノード変更\n", style="bold")
        for nc in diff.nodes_changed:
            body.append("  ~ ", style=_CHG_STYLE)
            body.append(f"{nc.device_id}\n")
            for ch in nc.changes:
                body.append(
                    f"      {ch.field}: {ch.before} → {ch.after}\n", style="dim"
                )

    _lines("エッジ追加", diff.edges_added, "+", _ADD_STYLE)
    _lines("エッジ削除", diff.edges_removed, "-", _DEL_STYLE)
    _lines("ゾーン追加", diff.zones_added, "+", _ADD_STYLE)
    _lines("ゾーン削除", diff.zones_removed, "-", _DEL_STYLE)
    _lines("サブネット追加", diff.subnets_added, "+", _ADD_STYLE)
    _lines("サブネット削除", diff.subnets_removed, "-", _DEL_STYLE)

    renderables: list[RenderableType] = [summary, body]
    if diff.summary:
        renderables.append(Text(f"\n{diff.summary}", style="italic"))
    return Group(*renderables)


# ---------------------------------------------------------------------------
# 差分図: 変更前後を重ねた和集合を、決定論の構成図 (d2v.diagram) で描く
# ---------------------------------------------------------------------------


def _raw(model: TopologyModel) -> _YamlDict:
    """構成図に渡す生の YAML (dict)。読んだままがあればその写し、無ければ TopologyModel から組み立てる。"""
    if model.raw:
        return copy.deepcopy(model.raw)
    return {"network-model": {
        "physical-layer": {"device": copy.deepcopy(model.devices),
                           "physical-connection": copy.deepcopy(model.connections)},
        "layer2-layer": {"link-aggregation": copy.deepcopy(model.lags), "vlan": copy.deepcopy(model.vlans)},
        "layer3-layer": {"ip-subnet": copy.deepcopy(model.subnets)},
    }}


def diff_union(
    before: TopologyModel, after: TopologyModel, diff: TopologyDiff
) -> tuple[_YamlDict, dict[str, Any]]:
    """変更前後を重ねた **和集合のモデル** と、構成図に渡す状態 (overlay) を返す。

    和集合は変更後を土台にし、外した機器と線を変更前から足す。overlay は機器ごとの状態
    (規約 status-marks の added・removed・changed) と、``"@links"`` に線ごとの状態 (added・removed)。
    """
    raw = _raw(after)
    phys = raw.setdefault("network-model", {}).setdefault("physical-layer", {})
    devices = phys.setdefault("device", [])
    conns = phys.setdefault("physical-connection", [])

    overlay: dict[str, Any] = {}
    for did in diff.nodes_added:
        overlay[did] = {"status": ["added"], "note": "追加"}
    for did in diff.nodes_removed:
        overlay[did] = {"status": ["removed"], "note": "削除"}
        if did in before.device_map:
            devices.append(copy.deepcopy(before.device_map[did]))
    for nc in diff.nodes_changed:
        overlay[nc.device_id] = {
            "status": ["changed"],
            "note": "変更: " + "; ".join(f"{c.field}: {c.before} → {c.after}" for c in nc.changes),
        }

    before_keys = {k: c for c in before.connections if (k := make_edge_key(c)) is not None}
    after_keys = {k: c for c in after.connections if (k := make_edge_key(c)) is not None}
    links: dict[str, str] = {}
    used = {str(c.get("connection-id")) for c in conns}
    for key, conn in after_keys.items():
        if key not in before_keys and conn.get("connection-id"):
            links[str(conn["connection-id"])] = "added"
    for n, (key, conn) in enumerate(sorted(
            ((k, c) for k, c in before_keys.items() if k not in after_keys),
            key=lambda kc: str(kc[1].get("connection-id")))):
        c = copy.deepcopy(conn)
        cid = str(c.get("connection-id") or f"removed-{n}")
        if cid in used:                       # 変更後に同じ ID の別の線がある
            cid = f"{cid} (削除)"
        c["connection-id"] = cid
        used.add(cid)
        conns.append(c)
        links[cid] = "removed"
    if links:
        overlay["@links"] = links
    return raw, overlay


def render_diff_diagram(
    before: TopologyModel,
    after: TopologyModel,
    diff: TopologyDiff,
    output_dir,
    notation: _YamlDict,
    stem: str = "diff",
    routing: str | None = None,
):
    """差分図 (SVG) を描いて保存する。足す・外す・変わる機器は規約の枠と印、足す線・外す線は色と破線。

    Args:
        notation: 表記の規約 (d2v.diagram.load_notation の結果)。

    Returns:
        生成した SVG ファイルの Path。
    """
    from pathlib import Path

    from d2v.diagram import render

    raw, overlay = diff_union(before, after, diff)
    d = render(raw, notation=notation, overlay=overlay, aggregate=False, title="差分 (変更前 → 変更後)", routing=routing)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{stem}.svg"
    path.write_text(d.svg, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 影響分析（Phase 3: blast radius）
# ---------------------------------------------------------------------------


class ImpactReport(BaseModel):
    """機器/リンクの除去による到達性への影響。"""

    removed_devices: list[str] = Field(default_factory=list)
    removed_edges: list[str] = Field(default_factory=list)  # "a <-> b" ラベル
    reachable: list[str] = Field(default_factory=list)      # 最大連結成分（到達可能に残る）
    unreachable: list[str] = Field(default_factory=list)    # 分断され到達不能になるノード
    components: int = 0                                      # 除去後の残存連結成分数

    def is_isolating(self) -> bool:
        """除去により到達不能ノードが生じるなら True。"""
        return bool(self.unreachable)


def _components(adj: dict[str, set[str]]) -> list[set[str]]:
    """無向グラフの連結成分を列挙する。"""
    seen: set[str] = set()
    comps: list[set[str]] = []
    for start in adj:
        if start in seen:
            continue
        comp: set[str] = set()
        stack = [start]
        seen.add(start)
        while stack:
            u = stack.pop()
            comp.add(u)
            for v in adj[u]:
                if v not in seen:
                    seen.add(v)
                    stack.append(v)
        comps.append(comp)
    return comps


def impact(
    model: TopologyModel,
    *,
    removed_devices: list[str] | None = None,
    removed_edges: list[tuple[str, str]] | None = None,
) -> ImpactReport:
    """指定した機器/リンクを落としたときの到達不能範囲（blast radius）を算出する。

    ``validator`` と同じ無向グラフ（``_build_graph``）を共有し、除去後の残存グラフの
    連結成分を求める。最大成分を「到達可能に残るコア」とし、そこから切り離された
    ノードを到達不能（分断された影響範囲）として返す。
    """
    from d2v._graph_utils import build_graph

    removed_dev_set = set(removed_devices or [])
    removed_edge_pairs = [tuple(e) for e in (removed_edges or [])]

    # 元グラフを可変コピーして除去を適用する
    adj = {k: set(v) for k, v in build_graph(model).items()}

    edge_labels: list[str] = []
    for a, b in removed_edge_pairs:
        if a in adj:
            adj[a].discard(b)
        if b in adj:
            adj[b].discard(a)
        edge_labels.append(f"{a} <-> {b}")

    for d in removed_dev_set:
        adj.pop(d, None)
    for neighbors in adj.values():
        neighbors -= removed_dev_set

    comps = _components(adj)
    if comps:
        # 最大成分を到達可能コアとする（同数なら最小 device-id を含む成分を優先＝決定的）
        core = min(comps, key=lambda c: (-len(c), sorted(c)[0]))
    else:
        core = set()

    remaining = set(adj)
    return ImpactReport(
        removed_devices=sorted(removed_dev_set),
        removed_edges=sorted(edge_labels),
        reachable=sorted(core),
        unreachable=sorted(remaining - core),
        components=len(comps),
    )


def render_impact(report: ImpactReport) -> RenderableType:
    """影響分析結果を rich テキストに整形する。"""
    body = Text()
    body.append("影響分析（blast radius）\n", style="bold")
    removed = report.removed_devices + report.removed_edges
    body.append("除去: ", style="bold")
    body.append((", ".join(removed) or "（なし）") + "\n")
    if not report.unreachable:
        body.append("到達不能になるノードはありません（冗長経路あり）。", style="green")
    else:
        body.append(
            f"到達不能 {len(report.unreachable)} 台: ", style="bold red"
        )
        body.append(", ".join(report.unreachable) + "\n", style="red")
        body.append(f"（残存連結成分: {report.components}）", style="dim")
    return body


def impact_overlay(model: TopologyModel, report: ImpactReport) -> dict[str, Any]:
    """影響範囲を構成図に重ねる状態 (overlay): 除いた機器は removed、届かなくなる機器は fail、切れる線は removed。"""
    removed = set(report.removed_devices)
    removed_pairs = {frozenset(lbl.split(" <-> ")) for lbl in report.removed_edges}
    overlay: dict[str, Any] = {did: {"status": ["removed"], "note": "除去"} for did in report.removed_devices}
    for did in report.unreachable:
        overlay[did] = {"status": ["fail"], "note": "到達不能"}
    links: dict[str, str] = {}
    for conn in model.connections:
        if make_edge_key(conn) is None or not conn.get("connection-id"):
            continue
        eps = conn.get("endpoint", [])
        a, b = eps[0].get("device-id"), eps[1].get("device-id")
        if a in removed or b in removed or frozenset((a, b)) in removed_pairs:
            links[str(conn["connection-id"])] = "removed"
    if links:
        overlay["@links"] = links
    return overlay


def render_impact_diagram(
    model: TopologyModel,
    report: ImpactReport,
    output_dir,
    notation: _YamlDict,
    stem: str = "impact",
    routing: str | None = None,
):
    """影響範囲を重ねた構成図 (SVG) を描いて保存する。"""
    from pathlib import Path

    from d2v.diagram import render

    d = render(_raw(model), notation=notation, overlay=impact_overlay(model, report), aggregate=False,
               title="影響範囲", routing=routing)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{stem}.svg"
    path.write_text(d.svg, encoding="utf-8")
    return path
