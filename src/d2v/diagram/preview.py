"""エディタのプレビュー (VS Code 拡張 editor/ から使う)。YAML の本文とカーソルの行から、描く図を選んで描く。

    from d2v.diagram import preview
    r = preview.preview(text, line, notation=NOTATION, model=expanded)   # model を省くと本文をそのまま使う
    r["svg"], r["view"], r["lines"], r["message"]

カーソルの場所と図:
- physical-layer/device の中 → その機器の周りの図 (view="device")
- physical-connection の中 → 1 つ目の端の機器の周りの図 (両端を focus に)
- layer2-layer / layer3-layer の device-id のある項目 → その機器の周りの図に L2 / L3 / routing のレイヤー
- sites/site の中 → その拠点の図。sites/site-type の中 → 構想の図。sites の region・circuit → 広域の図
- sites/overlay・layer3-layer/vrf・evpn-vxlan の中 → そのオーバーレイの図 (描けないオーバーレイは広域、VRF はモデル全体)
- それ以外 → 決めない (view=None。拡張は前の図のままにする)

拠点の型紙 (site-type/template) の展開は d2v ではしない。使う側 (configbrain の `cb model expand --json`) が展開した
モデルを model に渡す。渡さなければ、機器の無い拠点は「機器がありません」と出す。依存は PyYAML だけ。
"""
from __future__ import annotations

from typing import Any

import yaml

from d2v.diagram import has_concept, has_layer, overlay_views, render
from d2v.diagram.semantics import device_sites

LAYER_OF = {"layer2-layer": "l2", "layer3-interface-config": "l3", "first-hop-redundancy": "l3", "routing-config": "routing"}
SITE_KEYS = {"site": ("site-id", "site"), "site-type": ("type-id", "site-type"), "region": ("region-id", "region"),
             "circuit": ("circuit-id", "circuit"), "overlay": ("overlay-id", "overlay")}


def _get(node: object, key: str) -> "yaml.Node | None":
    if not isinstance(node, yaml.MappingNode):
        return None
    for k, v in node.value:
        if isinstance(k, yaml.ScalarNode) and k.value == key:
            return v
    return None


def _scalar(node: object, key: str) -> str:
    v = _get(node, key)
    return v.value if isinstance(v, yaml.ScalarNode) and v.value else ""


def _items(node: object):
    return node.value if isinstance(node, yaml.SequenceNode) else []


def spans(text: str) -> tuple[list[dict], dict[str, dict[str, int]]]:
    """本文のブロック (行は 1 始まり、[start, end]) と、ID → 定義の行 {"device": {…}, "site": {…}, …}。
    解析できない (編集の途中) なら空。"""
    try:
        root = yaml.compose(text)
    except yaml.YAMLError:
        return [], {}
    nm = _get(root, "network-model")
    if nm is None:
        return [], {}
    out: list[dict] = []
    lines: dict[str, dict[str, int]] = {"device": {}, "site": {}, "site-type": {}, "region": {}, "circuit": {}, "overlay": {}}

    def add(item, **kw):
        out.append({"start": item.start_mark.line + 1, "end": max(item.end_mark.line, item.start_mark.line + 1), **kw})

    phys = _get(nm, "physical-layer")
    for it in _items(_get(phys, "device")):
        did = _scalar(it, "device-id")
        if did:
            add(it, context="device", device=did, focus=[did])
            lines["device"].setdefault(did, _get(it, "device-id").start_mark.line + 1)
    for it in _items(_get(phys, "physical-connection")):
        ends = list(dict.fromkeys(_scalar(e, "device-id") for e in _items(_get(it, "endpoint")) if _scalar(e, "device-id")))
        if ends:
            add(it, context="connection", device=ends[0], focus=ends)
    l2 = _get(nm, "layer2-layer")
    if isinstance(l2, yaml.MappingNode):
        for _, seq in l2.value:
            for it in _items(seq):
                did = _scalar(it, "device-id")
                if did:
                    add(it, context="layer2-layer", device=did, focus=[did], layer="l2")
    l3 = _get(nm, "layer3-layer")
    for key in ("layer3-interface-config", "first-hop-redundancy", "routing-config"):
        for it in _items(_get(l3, key)):
            did = _scalar(it, "device-id")
            if did:
                add(it, context=key, device=did, focus=[did], layer=LAYER_OF[key])
    for it in _items(_get(l3, "vrf")):
        if _scalar(it, "name"):
            add(it, context="vrf", overlay_id=f"vrf:{_scalar(it, 'name')}", focus=[])
    ev = _get(nm, "evpn-vxlan")
    if isinstance(ev, yaml.MappingNode):
        add(ev, context="evpn", overlay_id="evpn", focus=[])
    sites = _get(nm, "sites")
    for key, (idk, kind) in SITE_KEYS.items():
        for it in _items(_get(sites, key)):
            ident = _scalar(it, idk)
            if not ident:
                continue
            lines[kind].setdefault(ident, _get(it, idk).start_mark.line + 1)
            if kind == "site":
                add(it, context="site", site=ident, focus=[])
            elif kind == "site-type":
                add(it, context="site-type", site_type=ident, focus=[])
            else:
                add(it, context=kind, **{kind.replace("-", "_"): ident}, focus=[])
    return out, lines


def resolve(text: str, line: int) -> dict:
    """カーソルの行 (1 始まり) から描く図: {"view", "device", "site", "layer", "focus", "context", …}。
    入れ子 (拠点の中の機器など) は内側 (行の範囲の狭いもの) を選ぶ。決まらなければ view=None。"""
    sp, _ = spans(text)
    hit = [s for s in sp if s["start"] <= line <= s["end"]]
    if not hit:
        return {"view": None, "context": "none", "focus": []}
    s = min(hit, key=lambda x: x["end"] - x["start"])
    ctx = s["context"]
    if ctx == "site":
        return {"view": "site", "site": s["site"], "context": ctx, "focus": []}
    if ctx == "site-type":
        return {"view": "concept", "site_type": s["site_type"], "context": ctx, "focus": []}
    if ctx in ("overlay", "vrf", "evpn"):
        return {"view": "overlay", "context": ctx, "focus": [], "overlay_id": s.get("overlay_id") or f"overlay:{s['overlay']}"}
    if ctx in ("region", "circuit"):
        return {"view": "wide", "context": ctx, "focus": [], ctx: s.get(ctx)}
    return {"view": "device", "device": s["device"], "layer": s.get("layer"), "context": ctx, "focus": s["focus"]}


def preview(text: str, line: int | None, *, notation: dict, model: dict | None = None, view: str | None = None,
            device: str | None = None, site: str | None = None, layer: str | None = None,
            overlay_id: str | None = None) -> dict:
    """図を描く。view・device・site・layer・overlay_id を渡せばカーソルより優先 (拡張のボタン・前の図の続き)。
    返す: {"svg", "view", "device", "site", "layer", "focus", "context", "lines", "device_site", "warnings", "message",
    "layers" (描けるレイヤー), "spans" (ブロックの行。拡張が同じブロックの中の移動で描き直さないため)}。
    svg が None のときは message に理由 (拡張は前の図を残す)。"""
    sp, lines = spans(text)
    base: dict[str, Any] = {"svg": None, "view": None, "device": None, "site": None, "layer": None, "overlay_id": None, "focus": [],
                            "context": "none", "lines": lines, "device_site": {}, "warnings": [], "message": None,
                            "layers": [], "spans": [{"start": x["start"], "end": x["end"]} for x in sp]}
    if model is None:
        try:
            model = yaml.safe_load(text)
        except yaml.YAMLError:
            base["message"] = "YAML を読めません (編集の途中)"
            return base
    if not isinstance(model, dict) or not isinstance(model.get("network-model"), dict):
        base["message"] = "network-model がありません"
        return base
    where = resolve(text, line) if line else {"view": None, "focus": [], "context": "none"}
    if view:
        where = {**where, "view": view, "device": device or where.get("device"), "site": site or where.get("site"),
                 "overlay_id": overlay_id or where.get("overlay_id")}
    if layer is not None:
        where["layer"] = layer or None
    if not where.get("view"):
        where["view"] = "site"            # 決まらないときはモデル全体 (拠点が多ければ広域)
        nsite = len(((model["network-model"].get("sites") or {}).get("site")) or [])
        if nsite > 12:
            where["view"] = "wide"
    if where["view"] == "overlay":        # 描けないもの (終端が 1 つ、RT の合わない VRF など) は、EVPN か、広域・モデル全体の図に
        able = {v["overlay_id"] for v in overlay_views(model)}
        if where.get("overlay_id") not in able:
            evpn = where.get("context") == "vrf" and "evpn" in able
            where.update(view="overlay" if evpn else "wide" if where.get("context") == "overlay" else "site",
                         overlay_id="evpn" if evpn else None)
    base.update({k: where.get(k) for k in ("view", "device", "site", "layer", "overlay_id", "focus", "context")})
    base["focus"] = base["focus"] or []
    ds, _ = device_sites(model)
    base["device_site"] = ds
    from d2v.diagram import layers_of
    base["layers"] = layers_of(model)
    v = base["view"]
    try:
        if v == "device":
            did = base["device"] or ""
            if did not in ds:
                base["message"] = f"機器 {did} がモデルにありません"
                return base
            st = ds.get(did) or None
            st = st if st and st in _site_ids(model) else None
            lay = base["layer"] if base["layer"] and has_layer(model, notation=notation, layer=base["layer"], site=st) else None
            d = render(model, notation=notation, site=st, view="device", device=did, layer=lay, title=f"{did} の周り")
            base["layer"] = lay
        elif v == "site":
            sid = base["site"]
            if sid and not any(s == sid for s in ds.values()):
                base["message"] = (f"拠点 {sid} に機器がありません (型紙の拠点なら、拡張の設定 d2v.expandCommand で展開する)")
                return base
            lay = base["layer"] if base["layer"] and has_layer(model, notation=notation, layer=base["layer"], site=sid) else None
            d = render(model, notation=notation, site=sid, layer=lay, title=sid or "")
            base["layer"] = lay
        elif v == "concept":
            if not has_concept(model):
                base["message"] = "構想の図は拠点の型と 2 つ以上の拠点が要る"
                return base
            d = render(model, notation=notation, view="concept")
        elif v == "wide":
            d = render(model, notation=notation, view="wide")
        elif v == "overlay":
            d = render(model, notation=notation, view="overlay", overlay_id=base["overlay_id"])
        else:
            base["message"] = f"知らない図の種類 {v}"
            return base
    except (KeyError, ValueError, TypeError) as e:          # 編集の途中の欠けたモデル
        base["message"] = f"描けません: {e}"
        return base
    base["svg"] = d.svg
    base["warnings"] = list(d.warnings)
    return base


def _site_ids(model: dict) -> set[str]:
    return {str(s.get("site-id")) for s in ((model["network-model"].get("sites") or {}).get("site") or [])
            if isinstance(s, dict) and s.get("site-id")} | set(device_sites(model)[0].values())


def focus(text: str, line: int | None, *, notation: dict, hops: int = 1, focus_ids: list[str] | None = None,
          model: dict | None = None) -> dict:
    """フォーカスプレビュー: カーソルの機器 (接続の中なら両端) と、そこから hops 本の線でたどれる相手の図。
    カーソルが機器・接続の外なら、上で最も近い機器・接続のブロック。描き方は機器の周りの図と同じ (Graphviz は使わない)。
    返す形は前の /api/focus/preview と同じ: {"svg", "focus", "context", "hops", "device_lines", "not_found", "message",
    "spans" (行は 1 始まり、[start, end])}。svg が None のときは message に理由 (拡張は前の図を残す)。"""
    from d2v import edit_assist

    hops = max(0, min(int(hops), 5))
    spans_raw, device_lines = edit_assist._parse_spans(text)
    base: dict[str, Any] = {"svg": None, "focus": list(focus_ids or []), "context": "explicit", "hops": hops,
                            "device_lines": device_lines, "not_found": [], "message": None, "warnings": [],
                            "spans": [{"start": s.start + 1, "end": s.end, "focus_ids": s.focus_ids} for s in spans_raw]}
    if not base["focus"] and line:
        res = edit_assist.resolve_focus(text, line)
        base["focus"], base["context"] = list(res.focus_ids), res.context
    if not base["focus"]:
        base["message"] = "注目する機器を決められません (機器か接続の中にカーソルを置く)"
        return base
    if model is None:
        try:
            model = yaml.safe_load(text)
        except yaml.YAMLError:
            base["message"] = "YAML を読めません (編集の途中)"
            return base
    if not isinstance(model, dict) or not isinstance(model.get("network-model"), dict):
        base["message"] = "network-model がありません"
        return base
    ds, _ = device_sites(model)
    missing = [f for f in base["focus"] if f not in ds]
    if missing:
        base["not_found"] = missing
        base["message"] = f"モデルに無い機器: {', '.join(missing)}"
        return base
    title = "・".join(base["focus"]) + (f" の周り ({hops} ホップ)" if hops != 1 else " の周り")
    try:
        d = render(model, notation=notation, view="device", device=base["focus"], hops=hops, title=title)
    except (KeyError, ValueError, TypeError) as e:          # 編集の途中の欠けたモデル
        base["message"] = f"描けません: {e}"
        return base
    base["svg"] = d.svg
    base["warnings"] = list(d.warnings)
    return base
