"""オーバーレイの図 (view="overlay")。1 つのオーバーレイを 1 枚に描く。

真ん中に終端の機器のカード、上にオーバーレイ (トンネル)、下にアンダーレイ (トンネルを運ぶ網) を置く。
同じ機器を上下で見比べれば「論理のつなぎ方」と「実際に通る網」が分かる。

オーバーレイの ID:
- overlay:<overlay-id>  sites/overlay (IPsec・GRE・DMVPN・SD-WAN)。トンネルは tunnel の行と、topology・member から決まる組。
                        SD-WAN は網の色 (transport/color) ごとに 1 本の線路。下は underlay の網への回線
- vrf:<名前>            L3VPN。RT の合う PE の間の VRF を 1 本の線路で。PE に RD・SRv6 のロケーター。下は PE の間の機器と線
- evpn                  EVPN VXLAN。VNI ごとに 1 本の線路。下は VTEP の間の機器と線

線路は横の線。機器から下ろした線が線路につながる所には点 (hub は菱形) を付ける。点の無い交わりはつながっていない
(広域の図と同じ決まり)。色・形・線は表記の規約から読む。モデルの値だけを使い、書かれていない値は推測しない。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from d2v.diagram.layers import _ends, _net, _nm
from d2v.diagram.ports import short_if
from d2v.diagram.semantics import build, natural_key
from d2v.diagram.svg import (FONT, STATUS_ORDER, _bw_text, _e, _icon, _legend, _shape_key, _trim, _width)
from d2v.diagram.wide import OVERLAY_TYPE

_D = dict[str, Any]
TOPOLOGY = {"hub-and-spoke": "ハブ & スポーク", "full-mesh": "フルメッシュ", "point-to-point": "1 対 1"}
MAX_TUNNELS = 12          # これを超えるトンネルは 1 本の線路にまとめる
MAX_ENDS = 12             # 終端がこれを超えたら、同じ役割・同じ網の終端を ×N にまとめる
MAX_NETS = 4              # カードに書く、つながる網の数


@dataclass
class End:
    """終端 (機器。機器の書かれていない拠点は拠点、まとめたものは ×N)。"""
    id: str
    name: str
    kind: str = "device"                                  # device | site | aggregate
    type: str = ""
    sub: str = ""                                         # 拠点の名前と役割
    hub: bool = False
    facts: list[str] = field(default_factory=list)        # オーバーレイの値 (RD・ロケーターなど)
    nets: list[str] = field(default_factory=list)         # この終端の先の網
    members: list[str] = field(default_factory=list)


@dataclass
class Track:
    """線路。ends が 2 つなら 1 本のトンネル、3 つ以上なら共通の線路。labels は端に書く値。"""
    id: str
    name: str
    ends: list[str]
    labels: dict[str, str] = field(default_factory=dict)
    tip: str = ""
    level: int = 0


@dataclass
class Drop:
    """終端から網への回線。"""
    end: str
    network: str
    lines: list[str]
    kind: str
    mbps: int | None
    id: str


@dataclass
class Overlay:
    id: str
    title: str
    summary: list[str] = field(default_factory=list)
    ends: dict[str, End] = field(default_factory=dict)
    tracks: list[Track] = field(default_factory=list)
    drops: list[Drop] = field(default_factory=list)
    networks: dict[str, str] = field(default_factory=dict)      # 網 → 添える文字 (SD-WAN の色)
    transit: dict[str, tuple[Any, str]] = field(default_factory=dict)    # 間の機器 → (Node, 添える文字)
    links: list[tuple[Any, str]] = field(default_factory=list)           # (Link, サブネット)
    warnings: list[str] = field(default_factory=list)


def _s(v: Any) -> str:
    return "" if v is None else str(v)


def _some(names: list[str], n: int = 6) -> str:
    return ", ".join(names[:n]) + (f" ほか {len(names) - n}" if len(names) > n else "")


def _list(v: Any) -> list:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _rt_ok(v: _D) -> bool:
    return bool(set(map(str, v.get("route-target-import") or [])) & set(map(str, v.get("route-target-export") or [])))


def overlay_views(model: _D) -> list[_D]:
    """描けるオーバーレイの一覧: {"view": "overlay", "overlay_id", "name", "key"}。終端が 2 つ以上あるものだけ。
    EVPN の L3 VNI になっている VRF は EVPN の図に入るので、VRF の図は作らない。"""
    nm = _nm(model)
    out: list[tuple[str, str]] = []
    for o in _list((nm.get("sites") or {}).get("overlay")):
        if o.get("overlay-id") and len(_list(o.get("member"))) >= 2:
            out.append((f"overlay:{o['overlay-id']}", _s(o.get("name") or o["overlay-id"])))
    ev = nm.get("evpn-vxlan") or {}
    has_evpn = len(_list(ev.get("vtep"))) >= 2 and bool(_list(ev.get("l2vni")) or _list(ev.get("l3vni")))
    if has_evpn:
        out.append(("evpn", "EVPN VXLAN"))
    tenant = {_s(x.get("vrf")) for x in _list(ev.get("l3vni"))} if has_evpn else set()
    for v in _list((nm.get("layer3-layer") or {}).get("vrf")):
        n = _s(v.get("name"))
        if n and n not in tenant and len(_list(v.get("device"))) >= 2 and _rt_ok(v):
            out.append((f"vrf:{n}", f"L3VPN {n}"))
    return [{"view": "overlay", "overlay_id": i, "name": n, "key": f"overlay.{i.removeprefix('overlay:').replace(':', '.')}"}
            for i, n in out]


# ---------------------------------------------------------------------------
# モデル → Overlay


class _Model:
    """何度も引く表。"""

    def __init__(self, model: _D, notation: _D) -> None:
        self.nm = _nm(model)
        self.g = build(model, notation, aggregate=False)
        self.l3 = self.nm.get("layer3-layer") or {}
        self.dev = {_s(d.get("device-id")): d for d in _list((self.nm.get("physical-layer") or {}).get("device"))}
        self.ifs: dict[str, dict[str, _D]] = defaultdict(dict)
        for x in _list(self.l3.get("layer3-interface-config")):
            self.ifs[_s(x.get("device-id"))][_s(x.get("interface-id"))] = x
        self.rt = {_s(x.get("device-id")): x for x in _list(self.l3.get("routing-config"))}
        sd = self.nm.get("sites") or {}
        self.site = {_s(x.get("site-id")): _s(x.get("name") or x.get("site-id")) for x in _list(sd.get("site"))}
        self.circuits = _list(sd.get("circuit"))
        self.peer: dict[tuple[str, str], list[str]] = defaultdict(list)     # (機器, インタフェース) → 相手の機器
        for i, lk in enumerate(self.g.links):
            for d, names in _ends(self.nm, self.g, i):
                for f in names:
                    self.peer[(d, f)].append(lk.b if d == lk.a else lk.a)

    def end(self, did: str, **kw: Any) -> End:
        n = self.g.nodes.get(did)
        return End(id=did, name=did, type=n.type if n else "", **kw)

    def loopback(self, did: str) -> str:
        v = (self.dev.get(did) or {}).get("loopback")
        v = v if isinstance(v, str) else next((x for x in v or [] if isinstance(x, str)), "") if isinstance(v, list) else ""
        if not v:
            for f, x in sorted(self.ifs[did].items(), key=lambda kv: natural_key(kv[0])):
                if f.lower().startswith("loopback") and _list(x.get("addresses")):
                    v = _s(x["addresses"][0].get("ip-address"))
                    break
        return v.split("/")[0]

    def locator(self, did: str, use: str) -> str:
        sr = (self.rt.get(did) or {}).get("srv6") or {}
        locs = {_s(x.get("name")): _s(x.get("prefix")) for x in _list(sr.get("locator"))}
        name = _s(sr.get(use))
        return f"SRv6 {name} {locs[name]}" if name in locs else ""

    def nets(self, did: str, keep: Any) -> list[str]:
        """この機器の、keep(名前, 設定) に合うインタフェースのサブネットと、その先の機器。"""
        out = []
        for f, x in sorted(self.ifs[did].items(), key=lambda kv: natural_key(kv[0])):
            if f.lower().startswith("loopback") or not keep(f, x):
                continue
            subs = [n for n in (_net(a) for a in _list(x.get("addresses"))) if n]
            peers = sorted(set(self.peer.get((did, f), [])), key=natural_key)
            if subs or peers:
                to = f" → {', '.join(peers[:2])}{' …' if len(peers) > 2 else ''}" if peers else ""
                out.append(f"{short_if(f)} {' / '.join(subs) if subs else ''}".strip() + to)
        return out


def overlay_graph(model: _D, notation: _D, overlay_id: str) -> Overlay:
    m = _Model(model, notation)
    if overlay_id == "evpn":
        ov = _evpn(m)
    elif overlay_id.startswith("vrf:"):
        ov = _vpn(m, overlay_id[4:])
    else:
        ov = _site_overlay(m, overlay_id.removeprefix("overlay:"))
    if len(ov.ends) < 2:
        raise ValueError(f"オーバーレイ {overlay_id} は、終端が 2 つ以上ないので描けません")
    _collapse(ov)
    return ov


def _crypto(x: _D, group: str, prefix: str) -> str:
    parts = ["/".join(map(str, x.get(k) or [])) for k in ("encryption", "integrity")]
    g = x.get(group)
    parts.append(prefix + "/".join(map(str, g if isinstance(g, list) else [g])) if g else "")
    return " ".join(p for p in parts if p)


def _site_overlay(m: _Model, oid: str) -> Overlay:
    o = next((x for x in _list((m.nm.get("sites") or {}).get("overlay")) if _s(x.get("overlay-id")) == oid), None)
    if o is None:
        raise ValueError(f"オーバーレイ {oid} はモデルにありません")
    typ, topo = _s(o.get("type")), _s(o.get("topology") or "hub-and-spoke")
    under = [_s(x) for x in o.get("underlay") or []]
    ov = Overlay(id=f"overlay:{oid}", title=_s(o.get("name") or oid))
    ov.summary.append(" · ".join(x for x in (OVERLAY_TYPE.get(typ, typ), TOPOLOGY.get(topo, topo),
                                            f"{' / '.join(under)} の上" if under else "") if x))
    ips = o.get("ipsec") or {}
    if ips:
        ov.summary.append(" · ".join(x for x in (
            f"IKEv{ips.get('ike-version', 2)} {_crypto(ips.get('ike') or {}, 'dh-group', 'DH')}".strip(),
            f"ESP {_crypto(ips['esp'], 'pfs-group', 'PFS')}" if ips.get("esp") else "",
            f"MTU {ips['tunnel-mtu-bytes']}" if ips.get("tunnel-mtu-bytes") else "",
            f"MSS {ips['tunnel-tcp-mss']}" if ips.get("tunnel-tcp-mss") else "") if x))

    # 終端: member の edge の機器。edge が無ければ拠点そのもの (どの機器で終端するかはモデルに無い)
    where: dict[str, str] = {}
    for mb in _list(o.get("member")):
        sid, role = _s(mb.get("site-id")), _s(mb.get("role") or "spoke")
        edges = [e for e in _list(mb.get("edge")) if _s(e.get("device-id")) in m.dev]
        for e in edges or [None]:
            sub = " · ".join(x for x in (m.site.get(sid, sid), role if topo == "hub-and-spoke" else "") if x)
            if e is None:
                x = End(id=f"site:{sid}", name=m.site.get(sid, sid), kind="site", type="site",
                        sub=role if topo == "hub-and-spoke" else "", hub=role == "hub")
            else:
                x = m.end(_s(e["device-id"]), sub=sub, hub=role == "hub")
                x.facts = [t for t in (f"system-ip {e['system-ip']}" if e.get("system-ip") else "",
                                       f"SD-WAN site {mb['sd-wan-site-id']}" if mb.get("sd-wan-site-id") is not None else "") if t]
            ov.ends[x.id] = x
            where[x.id] = sid
    bare = list(m.site.get(where[i], where[i]) for i, x in ov.ends.items() if x.kind == "site")
    if bare:
        ov.warnings.append(f"{_some(bare)}: トンネルを終端する機器 (member/edge) が書かれていないので、拠点で描いた")
    listed = _list(o.get("tunnel"))
    for t in listed:                                   # member に無い機器が tunnel に書かれていれば足す
        for k in ("a", "b"):
            d = _s((t.get(k) or {}).get("device-id"))
            if d in m.dev and d not in ov.ends:
                s = _s((m.dev[d].get("location") or {}).get("site-id"))
                ov.ends[d], where[d] = m.end(d, sub=m.site.get(s, s)), s

    # 下: underlay の網への回線
    out_ifs: set[tuple[str, str]] = set()
    colors = {_s(t.get("network")): t for t in _list((o.get("sd-wan") or {}).get("transport")) if t.get("color")}
    for c in m.circuits:
        net = _s(c.get("network"))
        if not net or (under and net not in under):
            continue
        for e in _list(c.get("endpoint")):
            d, f = _s(e.get("device-id")), _s(e.get("interface-id"))
            end = d if d in ov.ends else f"site:{_s(e.get('site-id'))}"
            if end not in ov.ends:
                continue
            out_ifs.add((d, f))
            x = m.ifs[d].get(f) or {}
            ad = [_s(a.get("ip-address")) for a in _list(x.get("addresses")) if a.get("ip-address")]
            lines = [" ".join(t for t in (d if ov.ends[end].kind == "site" else "", short_if(f)) if t),
                     ad[0] if ad else "DHCP" if x.get("dhcp-client") else "", _bw_text(c.get("bandwidth-mbps"))]
            ov.drops.append(Drop(end, net, [t for t in lines if t], f"wan-{c.get('role') or 'primary'}",
                                 c.get("bandwidth-mbps"), _s(c.get("circuit-id"))))
            ov.networks.setdefault(net, _s((colors.get(net) or {}).get("color")))
    order = {n: i for i, n in enumerate(under)}
    ov.networks = dict(sorted(ov.networks.items(), key=lambda kv: order.get(kv[0], 99)))
    lost = [x.name for x in ov.ends.values() if x.id not in {d.end for d in ov.drops}]
    if ov.drops and lost:
        ov.warnings.append(f"{_some(lost)}: underlay の網への回線 (sites/circuit) がモデルに無い")

    # 上: トンネル
    tun_ifs = {(_s((t.get(k) or {}).get("device-id")), _s((t.get(k) or {}).get("interface-id"))) for t in listed for k in ("a", "b")}
    if typ == "sd-wan" and any(n in colors for n in ov.networks):
        for n in ov.networks:
            t = colors.get(n)
            ends = list(dict.fromkeys(d.end for d in ov.drops if d.network == n))
            if t and len(ends) >= 2:
                same = "同じ色の相手とだけ" if t.get("restrict") else "違う色の相手とも"
                ov.tracks.append(Track(f"color:{t['color']}", f"{t['color']} ({same})", ends, tip=f"{n} の上。{same}トンネルを張る"))
    else:
        _tunnels(m, o, ov, listed, where, topo)
    for x in ov.ends.values():
        if x.kind == "device":
            x.nets = m.nets(x.id, lambda f, c, d=x.id: (d, f) not in out_ifs and (d, f) not in tun_ifs)
            for i, t in enumerate(x.nets):             # VRF の中の網には VRF の名前を添える
                f = next((c for n, c in m.ifs[x.id].items() if t.split(" ")[0] == short_if(n)), {})
                if f.get("vrf"):
                    x.nets[i] = f"{t} (VRF {f['vrf']})"
    if not ov.drops:
        _transit(m, ov)
    return ov


def _tunnels(m: _Model, o: _D, ov: Overlay, listed: list[_D], where: dict[str, str], topo: str) -> None:
    done: set[frozenset[str]] = set()
    for t in listed:
        a, b = t.get("a") or {}, t.get("b") or {}
        da, db = _s(a.get("device-id")), _s(b.get("device-id"))
        if da not in ov.ends or db not in ov.ends or da == db:
            ov.warnings.append(f"トンネル {t.get('tunnel-id')}: 端の機器 {da or '?'}・{db or '?'} がモデルに揃っていない")
            continue
        done.add(frozenset((da, db)))
        how = _route_over(m, (da, a), (db, b))
        key = _s(t.get("secret-ref") or (o.get("ipsec") or {}).get("secret-ref"))
        ov.tracks.append(Track(_s(t.get("tunnel-id")), " · ".join(x for x in (_s(t.get("tunnel-id")), how) if x), [da, db],
                               {d: " ".join(x for x in (_s(e.get("interface-id")), _s(e.get("address"))) if x) for d, e in ((da, a), (db, b))},
                               tip=f"鍵の名前 {key}" if key else ""))
    # tunnel に無い組は topology から決まる (口の名前・アドレスはモデルに無い)
    ids = list(ov.ends)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if where.get(a) == where.get(b) or frozenset((a, b)) in done:
                continue
            if topo == "hub-and-spoke" and ov.ends[a].hub == ov.ends[b].hub:
                continue
            ov.tracks.append(Track(f"{a}--{b}", "", [a, b], tip="topology から決まるトンネル (tunnel の行は無い)"))


def _route_over(m: _Model, a: tuple[str, _D], b: tuple[str, _D]) -> str:
    """トンネルの向こうの網をどう知るか: トンネルの口の OSPF・IS-IS、相手のトンネルの口に向けた静的経路。"""
    out: list[str] = []
    for (d, e), (_, o) in ((a, b), (b, a)):
        f = _s(e.get("interface-id"))
        r = (m.ifs[d].get(f) or {}).get("routing") or {}
        if r.get("ospf-area") is not None:
            out.append(f"OSPF a{r['ospf-area']}")
        if r.get("isis-enabled"):
            out.append("IS-IS")
        far = _s(o.get("address")).split("/")[0]
        if any(_s(s.get("device-id")) == d and _s(s.get("next-hop")) in {far, f} - {""} for s in _list(m.l3.get("static-route"))):
            out.append("静的経路")
    return " / ".join(dict.fromkeys(out))


def _vpn(m: _Model, name: str) -> Overlay:
    v = next((x for x in _list(m.l3.get("vrf")) if _s(x.get("name")) == name), None)
    if v is None:
        raise ValueError(f"VRF {name} はモデルにありません")
    ov = Overlay(id=f"vrf:{name}", title=f"L3VPN {name}")
    if not _rt_ok(v):
        raise ValueError(f"VRF {name} は、import と export の RT が合わないので L3VPN の図にできません")
    for d in _list(v.get("device")):
        did = _s(d.get("device-id"))
        if did not in m.dev:
            continue
        x = m.end(did, facts=[t for t in (f"RD {d['rd']}" if d.get("rd") else "", m.locator(did, "bgp-locator"),
                                          f"Lo {m.loopback(did)}" if m.loopback(did) else "") if t])
        x.nets = m.nets(did, lambda f, c: _s(c.get("vrf")) == name)
        ov.ends[did] = x
    srv6 = bool(ov.ends) and all(m.locator(d, "bgp-locator") for d in ov.ends)
    exp, imp = v.get("route-target-export") or [], v.get("route-target-import") or []
    rt = f"RT {','.join(map(str, exp))}" if set(exp) == set(imp) else f"RT export {','.join(map(str, exp))} / import {','.join(map(str, imp))}"
    ov.summary.append(" · ".join(x for x in ("L3VPN over SRv6" if srv6 else "L3VPN", rt, " / ".join(v.get("address-family") or [])) if x))
    ov.tracks.append(Track(f"vrf:{name}", f"VRF {name}" + (" (SRv6)" if srv6 else ""), list(ov.ends), tip=rt))
    _transit(m, ov)
    return ov


def _evpn(m: _Model) -> Overlay:
    ev = m.nm.get("evpn-vxlan") or {}
    ov = Overlay(id="evpn", title="EVPN VXLAN")
    vlans = {_s(x.get("vlan-id")): x for x in _list(ev.get("l2vni"))}
    access = {(_s(x.get("device-id")), _s(x.get("interface-id"))): _s(x.get("access-vlan"))
              for x in _list((m.nm.get("layer2-layer") or {}).get("layer2-interface-config")) if x.get("access-vlan")}
    for t in _list(ev.get("vtep")):
        did = _s(t.get("device-id"))
        if did in m.dev:
            ov.ends[did] = m.end(did, facts=[f"VTEP {m.loopback(did)}" if m.loopback(did) else "VTEP"])
    ov.summary.append(" · ".join(x for x in (f"VTEP {len(ov.ends)} 台", f"BUM は {ev.get('replication', 'ingress')} replication",
                                            f"anycast GW の MAC {ev['anycast-gateway-mac']}" if ev.get("anycast-gateway-mac") else "") if x))
    for x in _list(ev.get("l3vni")):
        ov.tracks.append(Track(f"l3vni:{x.get('vni')}", f"L3VNI {x.get('vni')} · VRF {x.get('vrf')}", list(ov.ends),
                               tip=f"VLAN {x.get('vlan-id')} (VRF の中継)"))
    for x in _list(ev.get("l2vni")):
        gw = f" · GW {x['gateway']}" if x.get("gateway") else ""
        ov.tracks.append(Track(f"l2vni:{x.get('vni')}", f"VNI {x.get('vni')} · VLAN {x.get('vlan-id')}{gw}", list(ov.ends),
                               tip=f"VRF {x['vrf']}" if x.get("vrf") else "ブリッジだけ"))
    _transit(m, ov)
    for did, x in ov.ends.items():                   # VTEP の先の機器と、その口の VLAN
        for (d, f), peers in sorted(m.peer.items(), key=lambda kv: natural_key(kv[0][1])):
            if d != did:
                continue
            for p in peers:
                if p in ov.transit or p in ov.ends or m.g.nodes[p].band == "management":
                    continue
                vl = access.get((d, f), "")
                x.nets.append(f"{short_if(f)} → {p}" + (f" (VLAN {vl})" if vl else "") + (" ※VNI なし" if vl and vl not in vlans else ""))
    return ov


def _transit(m: _Model, ov: Overlay) -> None:
    """終端の間の機器と線。両端がグローバルの表の L3 の口の線をたどる (そういう線が無ければ、端末の線を除く全部)。
    終端でない行き止まりの機器は落とす。"""
    cand: list[tuple[int, Any]] = []
    for i, lk in enumerate(m.g.links):
        if lk.kind == "management" or "external" in (m.g.nodes[lk.a].kind, m.g.nodes[lk.b].kind):
            continue
        ends = [[m.ifs[d][f] for f in names if f in m.ifs[d]] for d, names in _ends(m.nm, m.g, i)]
        if any(c.get("vrf") for cs in ends for c in cs):
            continue
        cand.append((i, lk) if all(ends) else (-1 - i, lk))
    use = [(i, lk) for i, lk in cand if i >= 0] or [
        (-1 - i, lk) for i, lk in cand if "endpoint" not in (m.g.nodes[lk.a].tier, m.g.nodes[lk.b].tier)]
    while True:
        deg: dict[str, set[str]] = defaultdict(set)
        for _, lk in use:
            deg[lk.a].add(lk.b)
            deg[lk.b].add(lk.a)
        dead = {d for d, ps in deg.items() if d not in ov.ends and len(ps) < 2}
        if not dead:
            break
        use = [(i, lk) for i, lk in use if lk.a not in dead and lk.b not in dead]
    seen, todo = set(ov.ends), list(ov.ends)         # 終端から届く範囲だけ
    while todo:
        for p in deg.get(todo.pop(), ()):
            if p not in seen:
                seen.add(p)
                todo.append(p)
    for i, lk in use:
        if lk.a not in seen:
            continue
        subs = [n for d, names in _ends(m.nm, m.g, i) for f in names
                for n in (_net(a) for a in _list((m.ifs[d].get(f) or {}).get("addresses"))) if n]
        ov.links.append((lk, next(iter(dict.fromkeys(subs)), "")))
        for d in (lk.a, lk.b):
            if d not in ov.ends:
                ov.transit[d] = (m.g.nodes[d], m.locator(d, "isis-locator") or (f"Lo {m.loopback(d)}" if m.loopback(d) else ""))
    lost = [e for e in ov.ends if e not in deg]
    if lost:
        ov.warnings.append(f"{_some(lost)}: アンダーレイの線がモデルに無い")


def _collapse(ov: Overlay) -> None:
    """終端が多いとき、同じ役割で、下の網・つながる線路が同じ終端を ×N に、多いトンネルを 1 本の線路にまとめる。"""
    pair = [t for t in ov.tracks if ":" not in t.id or t.id.startswith("site:")]     # トンネル (線路は種類: で始まる)
    if len(pair) > MAX_TUNNELS:
        keep = [t for t in ov.tracks if t not in pair]
        ends = [e for e in ov.ends if any(e in t.ends for t in pair)]
        ov.tracks = keep + [Track("tunnels", f"トンネル {len(pair)} 本", ends, tip="、".join(t.name or " — ".join(t.ends) for t in pair[:30])
                                  + (" …" if len(pair) > 30 else ""))]
    if len(ov.ends) <= MAX_ENDS or any(len(t.ends) == 2 for t in ov.tracks):
        return
    groups: dict[tuple, list[str]] = defaultdict(list)
    for e, x in ov.ends.items():
        under = tuple(sorted({(d.network, d.kind) for d in ov.drops if d.end == e}))
        near = tuple(sorted({(lk.b if lk.a == e else lk.a) for lk, _ in ov.links if e in (lk.a, lk.b)}))
        groups[(x.hub, x.kind, x.type, under, near, tuple(t.id for t in ov.tracks if e in t.ends))].append(e)
    to: dict[str, str] = {}
    for ids in groups.values():
        if len(ids) < 3 or ov.ends[ids[0]].hub:
            continue
        if len(ids) == len(ov.ends):                  # 全部が同じ形なら、1 つ目は残す (線路の両端が要る)
            ids = ids[1:]
        first = ov.ends[ids[0]]
        aid = f"agg:{ids[0]}"
        names = [ov.ends[i].name for i in ids]
        unit = "拠点" if first.kind == "site" else first.type or "機器"
        ov.ends[aid] = End(aid, f"{unit} ×{len(ids)}", "aggregate", first.type, sub=first.sub.split(" · ")[-1] if first.hub or "spoke" in first.sub else "",
                           nets=[f"{names[0]} 〜 {names[-1]}"], members=names)
        to.update({i: aid for i in ids})
    if not to:
        return
    ov.ends = {e: x for e, x in ov.ends.items() if e not in to}
    for t in ov.tracks:
        t.ends = list(dict.fromkeys(to.get(e, e) for e in t.ends))
    seen: dict[tuple, Drop] = {}
    for d in ov.drops:
        if d.end in to:
            d = Drop(to[d.end], d.network, [], d.kind, d.mbps, f"{d.id} など")
        seen.setdefault((d.end, d.network, d.kind, *([] if d.end.startswith("agg:") else [d.id])), d)
    ov.drops = list(seen.values())
    from dataclasses import replace
    links: dict[tuple, tuple[Any, str]] = {}
    for lk, sub in ov.links:
        if lk.a in to or lk.b in to:
            n = replace(lk, a=to.get(lk.a, lk.a), b=to.get(lk.b, lk.b), a_if="" if lk.a in to else lk.a_if, b_if="" if lk.b in to else lk.b_if)
            if n.a != n.b:
                links.setdefault((n.a, n.b), (n, ""))
        else:
            links[(lk.id,)] = (lk, sub)
    ov.links = list(links.values())


# ---------------------------------------------------------------------------
# 描画


def _tw(s: str) -> float:
    """文字の幅の見込み (11 px。全角は 11、半角は 6.3)。"""
    return sum(11.0 if ord(c) > 0x2E7F or c in "→※×〜" else 6.3 for c in s)


def _columns(ov: Overlay) -> list[str]:
    """終端の並び。hub があれば真ん中に置く (スポークへの線が左右に分かれて短くなる)。"""
    hubs = [e for e, x in ov.ends.items() if x.hub]
    rest = [e for e, x in ov.ends.items() if not x.hub]
    if not hubs or not rest:
        return list(ov.ends)
    k = len(rest) // 2
    return rest[:k] + hubs + rest[k:]


def render_overlay(model: _D, notation: _D, overlay_id: str, *, overlay: _D | None = None,
                   title: str | None = None) -> tuple[str, list[str], Overlay]:
    """オーバーレイの図の SVG、注意、中身。overlay は機器の状態 (render と同じ形)。"""
    ov = overlay_graph(model, notation, overlay_id)
    status = overlay or {}
    pal, shapes, links_n = notation["palettes"], notation["shapes"], notation["links"]
    neutral, marks = pal["neutral"], notation.get("status-marks") or {}
    ocol = (pal.get("layer") or {}).get("overlay", "#CC79A7")
    used: dict[str, set] = {"shape": set(), "link": set(), "zone": set(), "status": set(), "width": set()}
    cols = _columns(ov)
    ci = {e: i for i, e in enumerate(cols)}
    multi = {t.id: len(t.ends) > 2 or not t.labels and t.id.partition(":")[0] in ("vrf", "color", "l2vni", "l3vni") or t.id == "tunnels"
             for t in ov.tracks}

    # --- 寸法 -------------------------------------------------------------
    body = {}
    for e, x in ov.ends.items():
        nets = x.nets[:MAX_NETS] + ([f"ほか {len(x.nets) - MAX_NETS}"] if len(x.nets) > MAX_NETS else [])
        body[e] = [(t, True) for t in x.facts] + [(t, False) for t in nets]
    body = {e: [(_trim(t, 46), c) for t, c in ls] for e, ls in body.items()}
    cw = max([176.0] + [24 + _tw(t) for ls in body.values() for t, _ in ls]
             + [84 + max(_tw(x.name) * 1.1, _tw(x.sub)) for x in ov.ends.values()])
    ch = 58 + 15 * max(len(ls) for ls in body.values()) + (4 if any(body.values()) else 0)
    by_end: dict[str, list[Track]] = defaultdict(list)
    for t in ov.tracks:
        t.ends.sort(key=lambda e: ci[e])
        for e in t.ends:
            by_end[e].append(t)
    # 段: 短いものを下に。線路 (全部の終端が乗る) はその上に、並びの順で
    lanes: list[list[tuple[int, int]]] = []
    for t in sorted((t for t in ov.tracks if not multi[t.id]), key=lambda t: (ci[t.ends[-1]] - ci[t.ends[0]], ci[t.ends[0]])):
        a, b = ci[t.ends[0]], ci[t.ends[-1]]
        t.level = next((k for k, ln in enumerate(lanes) if all(b <= p or a >= q for p, q in ln)), len(lanes))
        lanes += [[]] if t.level == len(lanes) else []
        lanes[t.level].append((a, b))
    for t in reversed([t for t in ov.tracks if multi[t.id]]):
        t.level = len(lanes)
        lanes.append([(0, len(cols))])

    # 上の口の順: 左へ行くトンネルは遠いほど内側、右へ行くトンネルは遠いほど内側 (低い線路の文字を横切らない)
    def port_key(e: str, t: Track) -> tuple:
        if multi[t.id]:
            return (1, t.level)
        left = t.ends[-1] == e
        return (0, t.level) if left else (2, -t.level)
    PORT = 16.0
    port: dict[tuple[str, str], float] = {}
    for e, ts in by_end.items():
        ts.sort(key=lambda t: port_key(e, t))
        for k, t in enumerate(ts):
            port[(e, t.id)] = (k - (len(ts) - 1) / 2) * PORT
    spread = max((len(ts) - 1) * PORT for ts in by_end.values()) if by_end else 0.0
    cw = max(cw, spread + 30)
    drops: dict[str, list[Drop]] = defaultdict(list)
    nets = list(ov.networks)
    for d in ov.drops:
        drops[d.end].append(d)
    for ds in drops.values():
        ds.sort(key=lambda d: (nets.index(d.network), d.kind))
    nd = max((len(ds) for ds in drops.values()), default=0)
    dl = max((_tw(s) for d in ov.drops for s in d.lines), default=0.0) + 10      # 回線に添える文字の幅
    dstep = dl + 6 if nd > 2 else 30.0
    busy = len(ov.links) > 16                          # 線が多いときは、サブネットと口の名前は線の説明だけに
    room = 14.0 if busy else 12 + max((_tw(short_if(f)) for lk, _ in ov.links for f in (lk.a_if, lk.b_if)), default=14.0)
    fan: dict[str, int] = defaultdict(int)             # 終端・間の機器ごとの線の数 (口の名前が並ぶだけの幅が要る)
    for lk, _s0 in ov.links:
        for d in (lk.a, lk.b):
            fan[d] += 1
    cw = max([cw] + [n * room + 12 for d, n in fan.items() if d in ci])
    direct = [(lk, s) for lk, s in ov.links if lk.a in ci and lk.b in ci and abs(ci[lk.a] - ci[lk.b]) == 1]
    gap = 44.0
    if direct:                                         # 隣どうしの直結は、カードの横に引く。文字の分だけ離す
        gap = max(gap, 40 + max(max(_tw(s), _tw(short_if(lk.a_if)) + _tw(short_if(lk.b_if)) + 12) for lk, s in direct))
    pitch = cw + gap
    pitch = max(pitch, (nd - 1) * dstep + (2 if nd > 1 else 1) * dl + 24)
    for t in ov.tracks:
        span = max(1, ci[t.ends[-1]] - ci[t.ends[0]])
        if t.labels:
            pitch = max(pitch, (sum(_tw(s) for s in t.labels.values()) + 48 + spread) / span)
        pitch = max(pitch, _tw(t.name) + 24 + (spread if multi[t.id] else 0))
    X0 = 150.0                                         # 左の見出しの幅
    xs = {e: X0 + max(cw, pitch) / 2 + i * pitch for e, i in ci.items()}
    right = max(xs.values()) + max(cw, pitch) / 2 + 16
    top = 34.0 + 16 * len(ov.summary) + 8
    LANE = 42.0
    lane_y = lambda lv: top + 28 + (len(lanes) - 1 - lv) * LANE               # noqa: E731
    cy0 = top + 28 + len(lanes) * LANE                 # カードの上の辺
    cy1 = cy0 + ch
    out: list[str] = []

    # --- アンダーレイの機器の配置: 終端からの段数ごとに 1 行 ------------------
    tpos: dict[str, tuple[float, float]] = {}
    adj: dict[str, set[str]] = defaultdict(set)
    for lk, _ in ov.links:
        adj[lk.a].add(lk.b)
        adj[lk.b].add(lk.a)
    rows: list[list[str]] = []
    seen, cur = set(ci), set(ci)
    while cur := {p for d in cur for p in adj[d] if p not in seen}:
        seen |= cur
        rows.append(list(cur))
    slot = max([150.0] + [_tw(max(n.id, note, key=_tw)) + 28 for n, note in ov.transit.values()] + [n * room + 16 for d, n in fan.items() if d in ov.transit])
    ROW, STUB, FOOT = 150.0, 22.0, 52.0 if any(note for _, note in ov.transit.values()) else 40.0                  # 行の間、口から真下 (真上) に出す長さ、機器の下の口の位置
    ux = lambda d: xs[d] if d in xs else tpos[d][0]                            # noqa: E731
    mid = (min(xs.values()) + max(xs.values())) / 2
    for r, ids in enumerate(rows):
        want = {d: (lambda ps: sum(ps) / len(ps) if ps else mid)([ux(p) for p in adj[d] if p in xs or p in tpos]) for d in ids}
        ids.sort(key=lambda d: (round(want[d], 1), natural_key(d)))
        px: list[float] = []
        for d in ids:
            px.append(max(want[d], px[-1] + slot) if px else want[d])
        shift = sum(want[d] - p for d, p in zip(ids, px)) / len(ids)
        for d, p in zip(ids, px):
            tpos[d] = (p + shift, cy1 + 130 + r * ROW)
    if tpos:
        lo = min(x for x, _ in tpos.values()) - slot / 2
        if lo < X0:                                    # 左の見出しに掛かるなら全体を右へ
            dx = X0 - lo
            tpos = {d: (x + dx, y) for d, (x, y) in tpos.items()}
            xs = {e: x + dx for e, x in xs.items()}
            right += dx
        right = max(right, max(x for x, _ in tpos.values()) + slot / 2 + 16)
    far = [(lk, s) for lk, s in ov.links if lk.a in ci and lk.b in ci and abs(ci[lk.a] - ci[lk.b]) > 1]
    text_h = 15 * max([2] + [len(d.lines) for d in ov.drops]) + 6
    bus0 = cy1 + 34 + text_h
    if tpos:
        ubot = max(y for _, y in tpos.values()) + 60
    else:
        ubot = bus0 + 46 * max(0, len(nets) - 1) + 34 if nets else cy1 + 40
    far_y = ubot
    ubot += 22 * len(far) + (8 if far else 0)

    # --- 帯と見出し -------------------------------------------------------
    def band(y: float, h: float, color: str, op: float, name: str, sub: str = "") -> None:
        out.append(f'<rect x="12" y="{y:.1f}" width="{right - 24:.1f}" height="{h:.1f}" rx="8" fill="{color}" fill-opacity="{op}"/>'
                   f'<text class="lane" x="24" y="{y + 20:.1f}">{_e(name)}</text>'
                   + (f'<text class="bs" x="24" y="{y + 35:.1f}">{_e(sub)}</text>' if sub else ""))
    band(top, cy0 - top - 6, ocol, 0.10, "オーバーレイ", "論理のつなぎ方")
    band(cy1 + 6, ubot - cy1 - 6, neutral["frame"], 0.09, "アンダーレイ", "実際に通る網")
    out.append(f'<text class="lane" x="24" y="{cy0 + 20:.1f}">終端の機器</text>')

    # --- アンダーレイ: 網と回線 --------------------------------------------
    nety = {n: bus0 + i * 46 for i, n in enumerate(nets)}
    for n, y in nety.items():
        sk = "internet" if n == "internet" and "internet" in shapes else "carrier-network"
        used["shape"].add(sk)
        tag = ov.networks[n]
        out.append(f'<g class="node bus" data-external="net:{_e(n)}"><title>{_e(n)}</title>'
                   f'<path d="M{X0 - 58:.1f},{y:.1f} H{right - 28:.1f}" stroke="{neutral["frame"]}" stroke-width="5" stroke-linecap="round"/>'
                   f'<g class="icon" stroke="{neutral["frame"]}" color="{neutral["frame"]}" fill="{neutral["fill"]}" stroke-width="1.8">{_icon(shapes[sk], 58, y)}</g>'
                   f'<text class="nm" x="{X0 - 54:.1f}" y="{y - 8:.1f}">{_e(_trim(n, 16))}</text>'
                   + (f'<text class="ov" x="{X0 - 54:.1f}" y="{y + 17:.1f}">{_e(tag)}</text>' if tag else "") + "</g>")
    for e, ds in drops.items():
        for k, d in enumerate(ds):
            x, y = xs[e] + (k - (len(ds) - 1) / 2) * dstep, nety[d.network]
            kind = d.kind if d.kind in links_n else "wan-primary" if "wan-primary" in links_n else "physical"
            left = len(ds) == 2 and k == 0
            tx = "".join(f'<text class="if halo" x="{x + (-7 if left else 7):.1f}" y="{cy1 + 20 + j * 15:.1f}"'
                         f'{" text-anchor=" + chr(34) + "end" + chr(34) if left else ""}>{_e(s)}</text>' for j, s in enumerate(d.lines))
            out.append(f'<g class="link" data-link="{_e(d.id)}" data-kind="{kind}"><title>{_e(f"{d.id}: {ov.ends[e].name} — {d.network}")}</title>'
                       + _stroke(f"M{x:.1f},{cy1:.1f} V{y:.1f}", kind, d.mbps, notation, used)
                       + f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="{neutral["line"]}"/>{tx}</g>')

    # --- アンダーレイ: 間の機器と線 ------------------------------------------
    ports: dict[str, list[tuple[float, int, int]]] = defaultdict(list)          # 終端・機器の辺ごとに、線の出る位置をずらす
    dn = {id(lk) for lk, _ in direct}
    for i, (lk, _s2) in enumerate(ov.links):
        if id(lk) in dn:
            continue
        for k, (d, o) in enumerate(((lk.a, lk.b), (lk.b, lk.a))):
            ports[f"{d}|{'t' if d in tpos and (o in xs or tpos[o][1] < tpos[d][1]) else 'b'}"].append((ux(o), i, k))
    at: dict[tuple[int, int], float] = {}
    for key, ps in ports.items():
        d = key.split("|")[0]
        ps.sort()
        for j, (_x, i, k) in enumerate(ps):
            at[(i, k)] = ux(d) + (j - (len(ps) - 1) / 2) * room
    sides: dict[tuple[str, str], int] = defaultdict(int)
    fk = 0
    for i, (lk, sub) in enumerate(ov.links):
        kind = lk.kind if lk.kind in links_n else "physical"
        if id(lk) in dn:
            a, b = sorted((lk.a, lk.b), key=lambda d: ci[d])
            key = (a, b)
            y = cy0 + 34 + sides[key] * 34
            sides[key] += 1
            pts = [(xs[a] + cw / 2, y), (xs[b] - cw / 2, y)]
            names = [lk.a_if, lk.b_if] if a == lk.a else [lk.b_if, lk.a_if]
        else:
            a, b = lk.a, lk.b
            down = [d in xs or not any(q[1:] == (i, k) for q in ports.get(f"{d}|t", [])) for k, d in enumerate((a, b))]
            pa, pb = [(at[(i, k)], cy1 if d in xs else tpos[d][1] + (FOOT if down[k] else -24)) for k, d in enumerate((a, b))]
            if (a in xs) and (b in xs):                 # 離れた終端どうしの直結: 下を回す
                fy = far_y + 10 + fk * 22
                fk += 1
                pts = [pa, (pa[0], fy), (pb[0], fy), pb]
            elif a in tpos and b in tpos and tpos[a][1] == tpos[b][1]:           # 同じ行: 隣は横に
                l, r = sorted((a, b), key=lambda d: tpos[d][0])
                pts = [(tpos[l][0] + 30, tpos[l][1]), (tpos[r][0] - 30, tpos[r][1])]
                if any(tpos[l][0] < x < tpos[r][0] and y == tpos[l][1] for x, y in tpos.values()):
                    pts = [pts[0], ((pts[0][0] + pts[1][0]) / 2, tpos[l][1] + 62), pts[1]]
            else:
                pts = [pa, (pa[0], pa[1] + (STUB if down[0] else -STUB)), (pb[0], pb[1] + (STUB if down[1] else -STUB)), pb]
            names = [lk.a_if, lk.b_if]
        tip = f"{lk.id}: {lk.a} {lk.a_if} — {lk.b} {lk.b_if}" + (f" {sub}" if sub else "") + (f" ×{lk.members}" if lk.members > 1 else "")
        seg = [f'<g class="link" data-link="{_e(lk.id)}" data-kind="{kind}"><title>{_e(tip)}</title>',
               _stroke("M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts), kind, lk.mbps, notation, used)]
        side = id(lk) in dn
        if not busy:
            for end, ((x0, y0), (x1, y1), f) in enumerate(((pts[0], pts[1], names[0]), (pts[-1], pts[-2], names[1]))):
                if not f:
                    continue
                if side:
                    seg.append(f'<text class="if halo" x="{x0 + (4 if end == 0 else -4):.1f}" y="{y0 + 14:.1f}" '
                               f'text-anchor="{"start" if end == 0 else "end"}">{_e(short_if(f))}</text>')
                else:
                    dy = 18.0 if y1 > y0 else -8.0 if y1 < y0 else 14.0          # 口から真下 (真上) に出る所の右
                    seg.append(f'<text class="if halo" x="{x0 + (5 if x1 >= x0 else -5):.1f}" y="{y0 + dy:.1f}" '
                               f'text-anchor="{"start" if x1 >= x0 else "end"}">{_e(short_if(f))}</text>')
        if sub and not busy:
            j = (len(pts) - 1) // 2
            sx, sy = (pts[j][0] + pts[j + 1][0]) / 2, (pts[j][1] + pts[j + 1][1]) / 2
            seg.append(f'<text class="sn halo" x="{sx:.1f}" y="{sy + (-6 if side or len(pts) > 2 else 4):.1f}">{_e(sub)}</text>')
        out.append("".join(seg) + "</g>")
    for key, ps in ports.items():                       # 間の機器の口をつなぐ細い線 (どの機器の口かが分かるように)
        d, side = key.split("|")
        if d in tpos and len(ps) > 1:
            xx = [at[(i, k)] for _x, i, k in ps]
            out.append(f'<path d="M{min(xx):.1f},{tpos[d][1] + (FOOT if side == "b" else -24):.1f} H{max(xx):.1f}" stroke="#999" stroke-width="1" fill="none"/>')
    for d, (n, note) in ov.transit.items():
        x, y = tpos[d]
        sk = _shape_key(n, shapes)
        used["shape"].add(sk)
        fw = max(92.0, _tw(d) + 16, _tw(note) + 16)                 # 名前と添え字の外を囲む
        fr = _frame(status.get(d), marks, used, x - fw / 2, y - 30, fw, 84 if note else 70)
        out.append(f'<g class="node" data-host="{_e(d)}"><title>{_e(d + (chr(10) + note if note else ""))}</title>{fr}'
                   f'<g class="icon" stroke="{neutral["frame"]}" color="{neutral["frame"]}" fill="{neutral["fill"]}" stroke-width="1.8">{_icon(shapes[sk], x, y)}</g>'
                   f'<text class="nm c halo" x="{x:.1f}" y="{y + 32:.1f}">{_e(d)}</text>'
                   + (f'<text class="if c halo" x="{x:.1f}" y="{y + 46:.1f}">{_e(note)}</text>' if note else "") + "</g>")

    # --- オーバーレイ: 線路 ------------------------------------------------
    tun = links_n.get("tunnel") or {}
    dash = {"dashed": "6 4", "dotted": "2 4"}.get(str(tun.get("pattern", "dotted")), "")
    da = f' stroke-dasharray="{dash}"' if dash else ""
    hubs = False
    for t in ov.tracks:
        y = lane_y(t.level)
        px = [(e, xs[e] + port[(e, t.id)]) for e in t.ends]
        seg = [f'<g class="link tunnel" data-tunnel="{_e(t.id)}" data-ends="{_e(" ".join(t.ends))}">'
               f'<title>{_e(chr(10).join(s for s in (t.name or t.id, " — ".join(ov.ends[e].name for e in t.ends[:12]), t.tip) if s))}</title>',
               f'<path d="M{px[0][1]:.1f},{y:.1f} H{px[-1][1]:.1f}" fill="none" stroke="{ocol}" stroke-width="3" stroke-linecap="round"{da}/>']
        for e, x in px:
            seg.append(f'<path d="M{x:.1f},{y:.1f} V{cy0:.1f}" fill="none" stroke="{ocol}" stroke-width="1.8"{da}/>')
            if ov.ends[e].hub:
                hubs = True
                seg.append(f'<path d="M{x:.1f},{y - 8:.1f} l8,8 l-8,8 l-8,-8 Z" fill="{ocol}"/>')
            else:
                seg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="{ocol}"/>')
        if t.name:                                      # 名前は、線路の真ん中に近い「列の間」に (ほかの線路から下りる線が無い)
            a, b = ci[t.ends[0]], ci[t.ends[-1]]
            g = (a + b - 1) // 2 if b > a else a
            nx = (xs[cols[g]] + xs[cols[min(g + 1, len(cols) - 1)]]) / 2
            seg.append(f'<text class="ov c halo" x="{nx:.1f}" y="{y - 8:.1f}">{_e(t.name)}</text>')
        for (e, x), anchor, dx in ((px[0], "start", 9), (px[-1], "end", -9)):
            if t.labels.get(e):
                seg.append(f'<text class="if halo" x="{x + dx:.1f}" y="{y + 17:.1f}" text-anchor="{anchor}">{_e(t.labels[e])}</text>')
        out.append("".join(seg) + "</g>")

    # --- 終端のカード ------------------------------------------------------
    for e, x in ov.ends.items():
        cx = xs[e]
        l = cx - cw / 2
        node = _Shape(x.type, "aggregate" if x.kind == "aggregate" else x.kind)
        sk = _shape_key(node, shapes)
        used["shape"].add(sk)
        attr = f'data-host="{_e(e)}"' if x.kind == "device" else f'data-site="{_e(e[5:])}"' if x.kind == "site" else f'data-agg="{_e(e)}"'
        back = f'<rect x="{l + 5:.1f}" y="{cy0 - 5:.1f}" width="{cw:.1f}" height="{ch:.1f}" rx="8" class="card"/>' if x.kind == "aggregate" else ""
        tip = [x.name + (f" ({x.sub})" if x.sub else ""), *x.facts, *x.nets, "、".join(x.members[:30])]
        fr = _frame(status.get(e), marks, used, l - 4, cy0 - 4, cw + 8, ch + 8)
        note = (status.get(e) or {}).get("note")
        tip += [str(note)] if note else []
        out.append(f'<g class="node" {attr}><title>{_e(chr(10).join(s for s in tip if s))}</title>{back}{fr}'
                   f'<rect class="card" x="{l:.1f}" y="{cy0:.1f}" width="{cw:.1f}" height="{ch:.1f}" rx="8"/>'
                   f'<g class="icon" stroke="{neutral["frame"]}" color="{neutral["frame"]}" fill="{neutral["fill"]}" stroke-width="1.8">'
                   f'{_icon(shapes[sk], l + 38, cy0 + 30)}</g>'
                   f'<text class="nm" x="{l + 74:.1f}" y="{cy0 + (27 if x.sub else 34):.1f}">{_e(x.name)}</text>'
                   + (f'<text class="bs" x="{l + 74:.1f}" y="{cy0 + 42:.1f}">{_e(x.sub)}</text>' if x.sub else "")
                   + "".join(f'<text class="{"ov" if c else "nt"}" x="{l + 12:.1f}" y="{cy0 + 68 + j * 15:.1f}">{_e(t)}</text>'
                             for j, (t, c) in enumerate(body[e])) + "</g>")

    # --- 凡例・枠 ----------------------------------------------------------
    extra = [(f'<path d="M-16,0 H16" stroke="{ocol}" stroke-width="3"{da}/><circle r="4.5" fill="{ocol}"/>', "トンネル")]
    if hubs:
        extra.append((f'<path d="M0,-8 l8,8 l-8,8 l-8,-8 Z" fill="{ocol}"/>', "ハブ"))
    legend, lh = _legend(notation, used, {}, right, extra=extra)
    width, height = max(right, 560.0), ubot + 14 + lh + 8
    font = (notation.get("text") or {}).get("font", "sans-serif")
    style = (f"text{{font-family:{font},'Noto Sans JP',sans-serif;font-size:{FONT}px;fill:{neutral['text']}}}"
             f".lane{{font-weight:bold;fill:#444}}.bs{{fill:#666}}.nm{{font-weight:bold}}.c,.sn,.bt{{text-anchor:middle}}.ov{{fill:{ocol};font-weight:bold}}"
             f".if{{fill:#444}}.sn{{fill:#666}}.halo{{paint-order:stroke;stroke:#fff;stroke-width:3px;stroke-linejoin:round}}"
             f".card{{fill:{neutral['fill']};stroke:{neutral['frame']};stroke-width:1.4}}"
             f".frame{{fill:none;stroke:{neutral['text']}}}.badge{{fill:#fff;stroke:{neutral['text']};stroke-width:1.2}}.bt{{font-weight:bold}}"
             f".node{{cursor:pointer}}")
    name = title if title else ov.title
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" class="d2v-diagram" viewBox="0 0 {width:.0f} {height:.0f}" width="{width:.0f}" '
            f'height="{height:.0f}" data-notation-version="{_e(notation.get("version", ""))}" data-overlay="{_e(ov.id)}" role="img" '
            f'aria-label="{_e(name)}"><style>{style}</style><rect width="{width:.0f}" height="{height:.0f}" fill="#FFFFFF"/>'
            f'<text x="12" y="22" style="font-size:{FONT + 3}px;font-weight:bold">{_e(name)}</text>'
            + "".join(f'<text class="bs" x="12" y="{40 + i * 16}">{_e(s)}</text>' for i, s in enumerate(ov.summary)))
    return head + "".join(out) + f'<g transform="translate(0,{ubot + 14:.1f})">{legend}</g></svg>', ov.warnings, ov


@dataclass
class _Shape:
    """形を選ぶのに要る値だけ (_shape_key に渡す)。"""
    type: str
    kind: str
    role: str = ""


def _stroke(d: str, kind: str, mbps: int | None, notation: _D, used: dict[str, set]) -> str:
    """規約の線の種類と帯域の太さで引いた線。"""
    spec = notation["links"][kind]
    used["link"].add(kind)
    w = float(spec.get("width-fixed") or _width(notation, mbps))
    if not spec.get("width-fixed"):
        used["width"].add(w)
    color = spec.get("color") or notation["palettes"]["neutral"]["line"]
    pat = str(spec.get("pattern", "solid"))
    dash = {"dashed": "6 4", "dotted": "1.5 3", "double-dashed": "8 5"}.get(pat, "")
    da = f' stroke-dasharray="{dash}"' if dash else ""
    if pat.startswith("double"):
        return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w + 4:.1f}"{da}/>'
                f'<path d="{d}" fill="none" stroke="#FFFFFF" stroke-width="{max(1.5, w):.1f}"/>')
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w:.1f}"{da}/>'


def _frame(st: _D | None, marks: _D, used: dict[str, set], x: float, y: float, w: float, h: float) -> str:
    """機器の状態の枠と印 (規約の status-marks)。"""
    stats = [s for s in STATUS_ORDER if s in ((st or {}).get("status") or [])]
    if not stats:
        return ""
    used["status"].update(stats)
    kind = (marks.get(stats[0]) or {}).get("frame", "solid")
    da = {"dashed": ' stroke-dasharray="6 3"', "dotted": ' stroke-dasharray="1.5 3"'}.get(kind, "")
    out = f'<rect class="frame" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="10" stroke-width="{2.5 if kind == "solid-bold" else 1.2}"{da}/>'
    if kind == "double":
        out += f'<rect class="frame" x="{x - 4:.1f}" y="{y - 4:.1f}" width="{w + 8:.1f}" height="{h + 8:.1f}" rx="12"/>'
    for k, s in enumerate(stats):
        bx = x + w - 12 - k * 17
        out += (f'<circle class="badge" cx="{bx:.1f}" cy="{y:.1f}" r="7.5"/>'
                f'<text class="bt" x="{bx:.1f}" y="{y + 4:.1f}">{_e((marks.get(s) or {}).get("badge", "?"))}</text>')
    return out
