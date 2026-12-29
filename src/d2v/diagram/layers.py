"""レイヤーの重ね (段 3、表記の規約 views.layer・layers)。拠点の図と同じ配置の上に、1 つのレイヤーを色で重ねる。

- l2      リンクに VLAN (アクセス A 10 / トランク T 10,20 n999)。機器は VLAN を持つものを色に
- l3      リンクにサブネット (両端のアドレスのあるインタフェース)。機器に SVI・Loopback・HSRP / VRRP の仮想 IP
- routing リンクに OSPF のエリア・IS-IS。機器にプロセス (OSPF 1・BGP AS・IS-IS のタグ)。BGP のセッションを点線で。
          SD-WAN (sites/overlay の sd-wan) は、エッジにシステム IP と SD-WAN のサイト ID、回線に色
- vrf:<名前>  1 つの VRF (L3VPN)。VRF のインタフェースのリンクにサブネット、PE に RD・RT、VRF の先の端末にゲートウェイ。
          RT の合う PE の間に VPN の点線の弧 (アンダーレイの線は灰色のまま。VPN がその上を通ることを示す)

モデルの値だけを読み、推測しない。レイヤーに当たる物が無ければ空 (図を作らない)。
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Any

from d2v.diagram.ports import short_if
from d2v.diagram.semantics import SiteGraph, natural_key

_D = dict[str, Any]
LAYERS = ("l2", "l3", "routing")
LAYER_NAMES = {"l2": "L2 (VLAN)", "l3": "L3 (サブネット)", "routing": "ルーティング"}


@dataclass(frozen=True)
class Detail:
    """機器に添える値 1 つ。図に収まらないとき、tag を印に、full を表に書く (laynotes.py)。"""
    text: str                 # 図に直接書く文字 (LayerInfo.nodes の「 · 」の間と同じ)
    tag: str                  # 印の名前 (SVI・HSRP)
    full: str                 # 中身の全部
    lossy: bool = False       # text だけでは中身が欠ける (必ず印と表にする)


@dataclass
class LayerInfo:
    layer: str
    nodes: dict[str, str] = field(default_factory=dict)          # 機器 → 添える文字 (空でもレイヤーに入る)
    links: dict[int, str] = field(default_factory=dict)          # g.links の番号 → 線に添える文字
    sessions: list[tuple[str, str, str]] = field(default_factory=list)   # (機器, 機器, 文字) 点線
    marks: dict[str, list[_D]] = field(default_factory=dict)     # 機器 → 役割の印 (呼び出し側が渡す。l2notes.py)
    undecided: list[_D] = field(default_factory=list)            # 印を決められなかったもの (同上)
    details: dict[str, list[Detail]] = field(default_factory=dict)       # 機器 → 文字の中身 (無いものは文字がそのまま中身)

    @property
    def empty(self) -> bool:
        return not (self.links or self.sessions or any(self.nodes.values()))


def _nm(model: _D) -> _D:
    return model.get("network-model", model) if isinstance(model, dict) else {}


def vlan_text(ids: list[int]) -> str:
    """VLAN の番号を 10-12,20 のように縮める。"""
    ids = sorted(set(ids))
    out, i = [], 0
    while i < len(ids):
        j = i
        while j + 1 < len(ids) and ids[j + 1] == ids[j] + 1:
            j += 1
        out.append(str(ids[i]) if j - i < 2 else f"{ids[i]}-{ids[j]}")
        if j - i == 1:
            out.append(str(ids[j]))
        i = j + 1
    return ",".join(out)


def _ends(nm: _D, g: SiteGraph, i: int) -> list[tuple[str, list[str]]]:
    """リンクの両端の (機器, そのインタフェースの名前の候補 [物理, 属する LAG])。"""
    lk = g.links[i]
    member: dict[tuple[str, str], str] = {}
    for lag in (nm.get("layer2-layer") or {}).get("link-aggregation") or []:
        for m in lag.get("member-interface") or []:
            member[(str(lag.get("device-id")), str(m.get("interface-id")))] = str(lag.get("lag-id"))
    conns = {str(c.get("connection-id")): c for c in (nm.get("physical-layer") or {}).get("physical-connection") or []}
    names: dict[str, set[str]] = {lk.a: set(), lk.b: set()}
    for src in lk.source or [lk.id]:
        c = conns.get(str(src))
        for e in (c or {}).get("endpoint") or []:
            d, f = str(e.get("device-id")), str(e.get("interface-id") or "")
            if d in names and f:
                names[d].add(f)
                if e.get("lag-ref"):
                    names[d].add(str(e["lag-ref"]))
                if (d, f) in member:
                    names[d].add(member[(d, f)])
    for d, f in ((lk.a, lk.a_if), (lk.b, lk.b_if)):
        if f:
            names[d].add(f)
    return [(d, sorted(v)) for d, v in names.items()]


def _l2(nm: _D, g: SiteGraph) -> LayerInfo:
    info = LayerInfo("l2")
    cfg = {(str(x.get("device-id")), str(x.get("interface-id"))): x
           for x in (nm.get("layer2-layer") or {}).get("layer2-interface-config") or []}
    for i, lk in enumerate(g.links):
        labs = []
        for d, ifs in _ends(nm, g, i):
            c = next((cfg[(d, f)] for f in ifs if (d, f) in cfg), None)
            if not c or c.get("l2-mode") in (None, "layer3"):
                continue
            if c.get("l2-mode") == "trunk":
                v = [int(t.get("vlan-id")) for t in c.get("trunk-vlans") or [] if t.get("vlan-id") is not None]
                s = "T " + (vlan_text(v) if v else "all") + (f" n{c['native-vlan']}" if c.get("native-vlan") else "")
            else:
                s = f"A {c.get('access-vlan') or c.get('vlan-id') or '?'}"
            if s not in labs:
                labs.append(s)
            info.nodes.setdefault(d, "")
        if labs:
            info.links[i] = " / ".join(labs)
    for (d, _f) in cfg:
        if d in g.nodes:
            info.nodes.setdefault(d, "")
    return info


def _addrs(nm: _D) -> dict[tuple[str, str], list[_D]]:
    out: dict[tuple[str, str], list[_D]] = {}
    for x in (nm.get("layer3-layer") or {}).get("layer3-interface-config") or []:
        out[(str(x.get("device-id")), str(x.get("interface-id")))] = x.get("addresses") or []
    return out


def _net(a: _D) -> str:
    try:
        return str(ipaddress.ip_interface(f"{a['ip-address']}/{a['prefix-length']}").network)
    except (KeyError, ValueError):
        return ""


def _addr(a: _D) -> str:
    return f"{a['ip-address']}/{a['prefix-length']}" if a.get("prefix-length") is not None else str(a["ip-address"])


def _if_name(f: str) -> str:
    return f"VLAN {f[4:]}" if f.lower().startswith("vlan") and f[4:].isdigit() else short_if(f)


def _l3(nm: _D, g: SiteGraph) -> LayerInfo:
    info = LayerInfo("l3")
    addrs = _addrs(nm)
    for i, lk in enumerate(g.links):
        nets: list[str] = []
        for d, ifs in _ends(nm, g, i):
            for f in ifs:
                for a in addrs.get((d, f)) or []:
                    n = _net(a)
                    if n and n not in nets:
                        nets.append(n)
                    info.nodes.setdefault(d, "")
        if nets:
            info.links[i] = " / ".join(nets)
    svi: dict[str, dict[int, list[str]]] = {}
    lo: dict[str, list[str]] = {}
    for (d, f), xs in addrs.items():
        if d not in g.nodes:
            continue
        if f.lower().startswith("vlan") and f[4:].isdigit():
            svi.setdefault(d, {})[int(f[4:])] = [_addr(a) for a in xs if a.get("ip-address")]
        elif f.lower().startswith("loopback") and xs:
            lo.setdefault(d, []).extend(f"Lo{f[8:]} {a.get('ip-address')}" for a in xs)
    for dv in (nm.get("physical-layer") or {}).get("device") or []:
        d, v = str(dv.get("device-id")), dv.get("loopback")
        if d in g.nodes and isinstance(v, str) and d not in lo:
            lo[d] = [f"Lo {v}"]
    fh: dict[str, dict[str, list[tuple[str, str]]]] = {}               # 機器 → 方式 → (インタフェース, 仮想 IP)
    for x in (nm.get("layer3-layer") or {}).get("first-hop-redundancy") or []:
        d = str(x.get("device-id"))
        if d in g.nodes:
            fh.setdefault(d, {}).setdefault(str(x.get("protocol") or "fhrp").upper(), []).append(
                (_if_name(str(x.get("interface-id") or "")), str(x.get("virtual-ip-address") or "(仮想 IP なし)")))
    for d in sorted(set(svi) | set(lo) | set(fh), key=natural_key):
        ds = [Detail(f"SVI {vlan_text(list(svi[d]))}", "SVI",
                     ", ".join(f"VLAN {v} {' '.join(svi[d][v]) or '(アドレスなし)'}" for v in sorted(svi[d])))] if d in svi else []
        ds += [Detail(t, "Lo", t.removeprefix("Lo ")) for t in lo.get(d, [])]
        ds += [Detail(f"{proto} {','.join(ip for _, ip in vs)}", proto, ", ".join(f"{f} {ip}".strip() for f, ip in sorted(vs, key=lambda v: natural_key(v[0]))))
               for proto, vs in fh.get(d, {}).items()]
        info.nodes[d] = " · ".join(x.text for x in ds)
        info.details[d] = ds
    return info


def _routing(nm: _D, g: SiteGraph) -> LayerInfo:
    info = LayerInfo("routing")
    l3 = nm.get("layer3-layer") or {}
    rt = {(str(x.get("device-id")), str(x.get("interface-id"))): x.get("routing") or {}
          for x in l3.get("layer3-interface-config") or []}
    for i, lk in enumerate(g.links):
        labs = []
        for d, ifs in _ends(nm, g, i):
            for f in ifs:
                r = rt.get((d, f)) or {}
                if r.get("ospf-area") is not None:
                    s = f"OSPF a{r['ospf-area']}"
                elif r.get("isis-enabled"):
                    s = "IS-IS"
                else:
                    continue
                if s not in labs:
                    labs.append(s)
                info.nodes.setdefault(d, "")
        if labs:
            info.links[i] = " / ".join(labs)
    owner: dict[str, str] = {}
    for (d, _f), xs in _addrs(nm).items():
        for a in xs:
            if a.get("ip-address"):
                owner[str(a["ip-address"])] = d
    for dv in (nm.get("physical-layer") or {}).get("device") or []:      # 機器の loopback (yang の device/loopback)
        for v in ([dv.get("loopback")] if isinstance(dv.get("loopback"), str) else dv.get("loopback") or []):
            if isinstance(v, str):
                owner.setdefault(v.split("/")[0], str(dv.get("device-id")))
    asn: dict[str, Any] = {}
    for x in l3.get("routing-config") or []:
        d = str(x.get("device-id"))
        if d not in g.nodes:
            continue
        parts = []
        if x.get("ospf"):
            parts.append(f"OSPF {x['ospf'].get('process-id', '')}".strip())
        if x.get("isis"):
            parts.append(f"IS-IS {x['isis'].get('tag', '')}".strip())
        if x.get("bgp"):
            asn[d] = x["bgp"].get("local-asn")
            parts.append(f"BGP AS{asn[d]}")
        if x.get("srv6"):
            parts.append("SRv6")
        info.nodes[d] = " · ".join(parts)
    seen: set[tuple[str, str]] = set()
    ext: dict[str, dict[str, list[tuple[str, str]]]] = {}              # 機器 → iBGP・eBGP → (相手のアドレス, AS)
    for x in l3.get("routing-config") or []:
        d = str(x.get("device-id"))
        if d not in g.nodes:
            continue
        for nb in (x.get("bgp") or {}).get("neighbor") or []:
            peer = owner.get(str(nb.get("neighbor-address")))
            pas = nb.get("peer-asn")
            kind = "iBGP" if pas is not None and pas == asn.get(d) else "eBGP"
            if peer and peer in g.nodes and peer != d:
                key = tuple(sorted([d, peer]))
                if key not in seen:
                    seen.add(key)
                    info.sessions.append((key[0], key[1], kind))
            else:
                ext.setdefault(d, {}).setdefault(kind, []).append((str(nb.get("neighbor-address") or ""), f"AS{pas}"))
    for s in l3.get("bgp-session") or []:
        eps = [str(e.get("device-id")) for e in s.get("endpoint") or []]
        if len(eps) == 2 and all(e in g.nodes for e in eps):
            key = tuple(sorted(eps))
            if key not in seen:
                seen.add(key)
                info.sessions.append((key[0], key[1], "iBGP" if s.get("type") == "ibgp" else "eBGP"))
    for d, xs in ext.items():
        ds = [Detail(f"{kind}→{ps[0][1]}" + (f" ほか {len(ps) - 1}" if len(ps) > 1 else ""), kind,
                     ", ".join(f"{ip} ({pas})".strip() for ip, pas in ps), lossy=len(ps) > 1) for kind, ps in xs.items()]
        info.nodes[d] = " · ".join(x for x in (info.nodes.get(d, ""), *(x.text for x in ds)) if x)
        info.details[d] = ds
    _sdwan(nm, g, info)
    return info


def _sdwan(nm: _D, g: SiteGraph, info: LayerInfo) -> None:
    """SD-WAN のオーバーレイ: エッジに「SD-WAN 10.0.0.1 · site 1」、エッジの回線に、その網の色。"""
    sd = nm.get("sites") or {}
    circ = {str(c.get("circuit-id")): c for c in sd.get("circuit") or [] if isinstance(c, dict)}
    for o in sd.get("overlay") or []:
        sw = o.get("sd-wan") if isinstance(o, dict) else None
        if not isinstance(sw, dict):
            continue
        color = {str(t.get("network")): str(t["color"]) for t in sw.get("transport") or [] if isinstance(t, dict) and t.get("color")}
        edges: set[str] = set()
        for m in o.get("member") or []:
            for e in (m.get("edge") or [] if isinstance(m, dict) else []):
                d = str(e.get("device-id"))
                if d not in g.nodes:
                    continue
                edges.add(d)
                parts = [f"SD-WAN {e['system-ip']}" if e.get("system-ip") else "SD-WAN"]
                if m.get("sd-wan-site-id") is not None:
                    parts.append(f"site {m['sd-wan-site-id']}")
                info.nodes[d] = " · ".join(x for x in (info.nodes.get(d, ""), *parts) if x)
        for i, lk in enumerate(g.links):
            if not edges & {lk.a, lk.b}:
                continue
            cs = [color[str(circ[s].get("network"))] for s in lk.source if s in circ and str(circ[s].get("network")) in color]
            labs = [x for x in [info.links.get(i, ""), *dict.fromkeys(cs)] if x]
            if labs:
                info.links[i] = " / ".join(labs)


def vrf_names(model: _D) -> list[str]:
    """モデルの VRF の名前 (layer3-layer/vrf の順)。"""
    return [str(v["name"]) for v in (_nm(model).get("layer3-layer") or {}).get("vrf") or [] if v.get("name")]


def _vrf(nm: _D, g: SiteGraph, name: str) -> LayerInfo:
    info = LayerInfo(f"vrf:{name}")
    l3 = nm.get("layer3-layer") or {}
    v = next((x for x in l3.get("vrf") or [] if str(x.get("name")) == name), None)
    if v is None:
        return info
    ifs = {(str(x.get("device-id")), str(x.get("interface-id"))): x.get("addresses") or []
           for x in l3.get("layer3-interface-config") or [] if str(x.get("vrf") or "") == name}
    pe: dict[str, str] = {}
    for d in v.get("device") or []:
        did = str(d.get("device-id"))
        if did in g.nodes:
            pe[did] = " · ".join(x for x in (f"RD {d['rd']}" if d.get("rd") else "",
                                            f"RT {','.join(map(str, v.get('route-target-export') or []))}"
                                            if v.get("route-target-export") else "") if x)
    gw = {str(h.get("device-id")): str(h.get("default-gateway") or "") for h in l3.get("host-config") or []}
    for i, lk in enumerate(g.links):
        nets: list[str] = []
        hit = False
        for d, names in _ends(nm, g, i):
            for f in names:
                if (d, f) in ifs:
                    hit = True
                    for a in ifs[(d, f)]:
                        n = _net(a)
                        if n and n not in nets:
                            nets.append(n)
        if not hit:
            continue
        info.links[i] = " / ".join(nets)
        for d in (lk.a, lk.b):
            if d in pe:
                continue
            info.nodes.setdefault(d, f"GW {gw[d]}" if gw.get(d) else "")
    info.nodes.update(pe)
    # VPN: 互いの RT が合う PE の組 (片方の export を他方が import する)
    imp, exp = set(map(str, v.get("route-target-import") or [])), set(map(str, v.get("route-target-export") or []))
    ps = sorted(pe, key=natural_key)
    if imp & exp:
        for k, a in enumerate(ps):
            for b in ps[k + 1:]:
                info.sessions.append((a, b, f"L3VPN {name}"))
    return info


def annotate(model: _D, g: SiteGraph, layer: str, notes: _D | None = None) -> LayerInfo:
    """notes は呼び出し側が添える文字 (d2v は意味を解かない): {"subnets": {サブネット: 文字}, "nodes": {機器: 文字}}。
    "marks": {機器: [{"mark": 規約の role-marks の ID, "vlans": [番号], "all": 全部の VLAN か}]} と
    "undecided": [{"mark": ID, "vlans": [番号], "devices": [機器]}] は、L2 の図の役割の印 (l2notes.py が札にする)。
    subnets はリンクのサブネットの後ろに、nodes は機器の文字の後ろに足す (例: configbrain のアドレスポリシーの部分の名前)。"""
    nm = _nm(model)
    if layer.startswith("vrf:"):
        info = _vrf(nm, g, layer[4:])
    elif layer not in LAYERS:
        raise ValueError(f"レイヤー {layer} はありません ({', '.join(LAYERS)}・vrf:<名前>)")
    else:
        info = {"l2": _l2, "l3": _l3, "routing": _routing}[layer](nm, g)
    return _add_notes(info, g, notes) if notes else info


def _add_notes(info: LayerInfo, g: SiteGraph, notes: _D) -> LayerInfo:
    subs = {str(k): str(v) for k, v in (notes.get("subnets") or {}).items() if v}
    if subs:
        for i, text in list(info.links.items()):
            info.links[i] = " / ".join(f"{t} {subs[t]}" if t in subs else t for t in text.split(" / "))
    for d, text in (notes.get("nodes") or {}).items():
        if d in g.nodes and text:
            info.nodes[d] = " · ".join(x for x in (info.nodes.get(d), str(text)) if x)
    for d, ms in (notes.get("marks") or {}).items():
        if d in g.nodes and ms:
            info.marks[d] = list(ms)
            info.nodes.setdefault(d, "")
    info.undecided = [x for x in notes.get("undecided") or [] if any(d in g.nodes for d in x.get("devices") or [])]
    return info
