"""意味付け: モデルから、段・冗長の組・まとめ (×N)・リンクの種類を決める。

配置 (layout.py) と描画 (svg.py) はここで決めた意味だけを使う。決定論で、LLM は使わない。
段は表記の規約 (notation) の tiers / side-bands / tier-fallback に従う。role の無いスイッチだけは
接続から推測し、推測であることを印 (guessed) で示す (規約の「それでも決まらない機器は接続から推測する」)。
"""

from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

_D = dict[str, Any]


def natural_key(s: str) -> list:
    """数字を数として比べる並べ替えのキー (rt-2 < rt-10)。"""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(s))]


@dataclass
class Node:
    id: str
    name: str = ""
    kind: str = "device"          # device | aggregate | external
    type: str = ""                # device-type か、external の種類 (carrier-network・site・internet)
    role: str = ""
    tier: str = ""
    band: str = ""                # side-band の ID (management)。段に入らない
    guessed: bool = False         # 段を推測した
    zone: str = ""
    site: str = ""
    building: str = ""
    floor: str = ""
    floor_level: int | None = None
    l3: bool = False
    members: list[str] = field(default_factory=list)   # aggregate の中身


@dataclass
class Link:
    id: str                       # 図の上の短い ID は layout が振る。ここはもとの ID
    a: str
    b: str
    a_if: str = ""
    b_if: str = ""
    kind: str = "physical"        # physical | lag | wan-primary | wan-backup | tunnel | management
    mbps: int | None = None
    members: int = 1
    source: list[str] = field(default_factory=list)    # もとの connection-id / circuit-id


@dataclass
class SiteGraph:
    nodes: dict[str, Node]
    links: list[Link]
    pairs: list[tuple[str, str]]  # (A 系, B 系)
    tiers: list[str]              # 規約の段の順 (空の段も含む)
    tier_names: dict[str, str]
    bands: list[str]
    band_names: dict[str, str]
    warnings: list[str] = field(default_factory=list)

    def neighbors(self, nid: str, *, skip_management: bool = True) -> set[str]:
        out = set()
        for lk in self.links:
            if skip_management and lk.kind == "management":
                continue
            if lk.a == nid:
                out.add(lk.b)
            elif lk.b == nid:
                out.add(lk.a)
        return out


# ---------------------------------------------------------------------------


def _nm(model: _D) -> _D:
    return model.get("network-model", model) if isinstance(model, dict) else {}


NO_SITE = "(拠点なし)"


def device_sites(model: _D) -> tuple[dict[str, str], set[str]]:
    """機器 → 拠点。location/site-id の無い機器は、物理の接続をたどって site-id のある機器が 1 つの拠点だけなら
    その拠点に入れる (推測。2 つ目の値)。たどれない・拠点が 2 つ以上なら NO_SITE。"""
    nm = _nm(model)
    devs = [d for d in (nm.get("physical-layer") or {}).get("device") or [] if isinstance(d, dict) and d.get("device-id")]
    site = {str(d["device-id"]): str(((d.get("location") or {}).get("site-id")) or "") for d in devs}
    adj: dict[str, set[str]] = defaultdict(set)
    for c in (nm.get("physical-layer") or {}).get("physical-connection") or []:
        eps = [str(e.get("device-id")) for e in c.get("endpoint") or [] if isinstance(e, dict)]
        if len(eps) == 2 and all(e in site for e in eps):
            adj[eps[0]].add(eps[1])
            adj[eps[1]].add(eps[0])
    guessed: set[str] = set()
    out = dict(site)
    for d, s0 in site.items():
        if s0:
            continue
        seen, stack, found = {d}, [d], set()
        while stack:                       # 拠点の無い機器だけを通ってたどる
            x = stack.pop()
            for y in adj[x]:
                if y in seen:
                    continue
                seen.add(y)
                if site[y]:
                    found.add(site[y])
                else:
                    stack.append(y)
        if len(found) == 1:
            out[d] = found.pop()
            guessed.add(d)
        else:
            out[d] = NO_SITE
    return out, guessed


def site_ids(model: _D) -> list[str]:
    """図を描ける拠点の ID。sites/site の順、無ければ機器の location/site-id から。拠点のある機器があって、
    どの拠点にも入れられない機器があれば NO_SITE も (拠点がどの機器にも無ければ空 = モデル全体で 1 枚)。"""
    nm = _nm(model)
    listed = [str(s["site-id"]) for s in (nm.get("sites") or {}).get("site") or [] if s.get("site-id")]
    used = []
    for d in (nm.get("physical-layer") or {}).get("device") or []:
        s = str(((d.get("location") or {}).get("site-id")) or "")
        if s and s not in used:
            used.append(s)
    out = [s for s in listed if s in used] + [s for s in used if s not in listed]
    if out and NO_SITE in device_sites(model)[0].values():
        out.append(NO_SITE)
    return out


def _speed_mbps(dev: _D | None, ifname: str) -> int | None:
    for i in (dev or {}).get("interface") or []:
        if i.get("interface-id") == ifname and i.get("port-speed-gbps"):
            return int(i["port-speed-gbps"]) * 1000
    return None


_MGMT_IF = re.compile(r"^(management|mgmt|me\d|fxp0|em0)", re.I)


def build(model: _D, notation: _D, *, site: str | None = None, aggregate: bool = True) -> SiteGraph:
    nm = _nm(model)
    pl = nm.get("physical-layer") or {}
    devices = [d for d in pl.get("device") or [] if isinstance(d, dict) and d.get("device-id")]
    warnings: list[str] = []
    if site:
        where, guessed = device_sites(model)
        devices = [d for d in devices if where.get(str(d["device-id"])) == site]
        g_in = sorted((str(d["device-id"]) for d in devices if str(d["device-id"]) in guessed), key=natural_key)
        if g_in:
            warnings.append(f"拠点 (location/site-id) の無い機器 {', '.join(g_in)} を、つながる機器の拠点 {site} に入れた (推測)")
    dev_map = {str(d["device-id"]): d for d in devices}

    tiers = [t["id"] for t in notation["tiers"]]
    tier_names = {t["id"]: t.get("name", t["id"]) for t in notation["tiers"]}
    bands = [b["id"] for b in notation.get("side-bands") or []]
    band_names = {b["id"]: b.get("name", b["id"]) for b in notation.get("side-bands") or []}
    role_tier = {r: t["id"] for t in notation["tiers"] for r in t.get("roles", [])}
    type_tier = {ty: t["id"] for t in notation["tiers"] for ty in t.get("device-types", [])}
    role_band = {r: b["id"] for b in notation.get("side-bands") or [] for r in b.get("roles", [])}
    fallback = notation.get("tier-fallback") or {}

    # L3 のインタフェースを持つスイッチ (形はそのまま、印 L3)
    l3dev = set()
    for d in devices:
        if any(i.get("ip-address") for i in d.get("interface") or []):
            l3dev.add(str(d["device-id"]))
    for s in (nm.get("layer3-layer") or {}).get("l3-interface") or []:
        if str(s.get("device-id")) in dev_map:
            l3dev.add(str(s["device-id"]))

    nodes: dict[str, Node] = {}
    for d in devices:
        did = str(d["device-id"])
        loc = d.get("location") or {}
        n = Node(id=did, name=str(d.get("device-name") or ""), type=str(d.get("device-type") or ""),
                 role=str(d.get("role") or ""), zone=str(d.get("zone") or ""), site=str(loc.get("site-id") or ""),
                 building=str(loc.get("building") or ""), floor=str(loc.get("floor") or ""),
                 floor_level=loc.get("floor-level"), l3=(d.get("device-type") == "switch" and did in l3dev))
        if n.role in role_band:
            n.band = role_band[n.role]
        elif n.role in role_tier:
            n.tier = role_tier[n.role]
        elif n.type in type_tier:
            n.tier = type_tier[n.type]
        nodes[did] = n

    links = _links(nm, pl, dev_map, nodes, site)

    # role の無いスイッチ・ルータなどの段
    _infer_tiers(nodes, links, tiers, fallback, warnings, _hints(notation))

    pairs = _pairs(nm, nodes, links, tiers)
    g = SiteGraph(nodes=nodes, links=links, pairs=pairs, tiers=tiers, tier_names=tier_names,
                  bands=bands, band_names=band_names, warnings=warnings)
    if aggregate:
        _aggregate(g, notation.get("aggregate") or {})
    return g


def _links(nm: _D, pl: _D, dev_map: dict[str, _D], nodes: dict[str, Node], site: str | None) -> list[Link]:
    # LAG の所属: (device-id, interface-id) → lag-id
    member: dict[tuple[str, str], str] = {}
    for lag in (nm.get("layer2-layer") or {}).get("link-aggregation") or []:
        for m in lag.get("member-interface") or []:
            member[(str(lag.get("device-id")), str(m.get("interface-id")))] = str(lag.get("lag-id"))

    groups: dict[tuple, list] = defaultdict(list)
    singles: list[Link] = []
    for c in pl.get("physical-connection") or []:
        eps = [e for e in c.get("endpoint") or [] if isinstance(e, dict)]
        if len(eps) != 2:
            continue
        a, b = (str(eps[0].get("device-id")), str(eps[1].get("device-id")))
        if a not in nodes or b not in nodes:
            continue
        ai, bi = str(eps[0].get("interface-id") or ""), str(eps[1].get("interface-id") or "")
        sp = [s for s in (_speed_mbps(dev_map.get(a), ai), _speed_mbps(dev_map.get(b), bi)) if s]
        lk = Link(id=str(c.get("connection-id") or f"{a}:{ai}-{b}:{bi}"), a=a, b=b, a_if=ai, b_if=bi,
                  mbps=min(sp) if sp else None, source=[str(c.get("connection-id") or "")])
        mgmt = (nodes[a].band == "management" or nodes[b].band == "management"
                or _MGMT_IF.match(ai) or _MGMT_IF.match(bi))
        if mgmt:
            lk.kind = "management"
        lag = eps[0].get("lag-ref") or member.get((a, ai)) or eps[1].get("lag-ref") or member.get((b, bi))
        if lag and not mgmt:
            key = tuple(sorted([a, b])) + (str(lag),)
            groups[key].append(lk)
        else:
            singles.append(lk)
    for key, ms in groups.items():
        ms.sort(key=lambda x: natural_key(x.id))
        first = ms[0]
        sp = [m.mbps for m in ms if m.mbps]
        singles.append(Link(id=first.id, a=first.a, b=first.b, a_if=key[2], b_if="", kind="lag", mbps=sum(sp) if len(sp) == len(ms) else None,
                            members=len(ms), source=[m.id for m in ms]))

    # WAN の回線: この拠点の端からキャリアの網 / 相手の拠点へ
    if site:
        for c in (nm.get("sites") or {}).get("circuit") or []:
            eps = [e for e in c.get("endpoint") or [] if isinstance(e, dict)]
            mine = [e for e in eps if str(e.get("site-id")) == site]
            if not mine:
                continue
            e = mine[0]
            dev = str(e.get("device-id") or "")
            if dev not in nodes:
                continue
            if c.get("network"):
                xid, xtype, xname = f"net:{c['network']}", "carrier-network", str(c["network"])
            else:
                other = [o for o in eps if o is not e]
                if not other:
                    continue
                xid, xtype, xname = f"site:{other[0].get('site-id')}", "site", str(other[0].get("site-id"))
            if xid not in nodes:
                nodes[xid] = Node(id=xid, name=xname, kind="external", type=xtype, tier="external")
            role = c.get("role") or "primary"
            singles.append(Link(id=str(c.get("circuit-id")), a=xid, b=dev, a_if="", b_if=str(e.get("interface-id") or ""),
                                kind=f"wan-{role}", mbps=c.get("bandwidth-mbps"), source=[str(c.get("circuit-id"))]))
    singles.sort(key=lambda x: natural_key(x.id))
    return singles


def _hints(notation: _D) -> list[tuple[re.Pattern, str]]:
    """規約の tier-guess.name-hints (v0.2)。無ければ同じ中身の既定。"""
    rows = (notation.get("tier-guess") or {}).get("name-hints")
    if not rows:
        return _NAME_HINTS
    out = []
    for h in rows:
        words = "|".join(re.escape(str(w)) for w in h.get("words") or [])
        if words and h.get("tier"):
            out.append((re.compile(rf"(^|[^a-z])({words})(\d*)([^a-z]|$)", re.I), str(h["tier"])))
    return out


def _infer_tiers(nodes: dict[str, Node], links: list[Link], tiers: list[str], fallback: _D,
                 warnings: list[str], hints: list[tuple[re.Pattern, str]] | None = None) -> None:
    adj: dict[str, set[str]] = defaultdict(set)
    for lk in links:
        if lk.kind != "management":
            adj[lk.a].add(lk.b)
            adj[lk.b].add(lk.a)
    # role の無いルータなど (スイッチ以外) は規約の tier-fallback
    for n in nodes.values():
        if not n.tier and not n.band and n.type != "switch":
            if n.type in fallback:
                n.tier = fallback[n.type]
            else:
                n.tier, n.guessed = "access", True
                warnings.append(f"{n.id}: device-type が無いので段を推測した (アクセス)")
    open_sw = [n for n in nodes.values() if not n.tier and not n.band]
    if not open_sw:
        return
    # 名前の慣習 (core・spine・dist・acc・leaf など) が分かるものは名前から (推測の印は付ける)
    by_name = []
    for n in open_sw:
        t = _tier_from_name(n.id + " " + n.name, hints)
        if t:
            n.tier, n.guessed = t, True
            by_name.append(n)
    if by_name:
        warnings.append("role の無いスイッチの段を名前から推測した: " + ", ".join(
            f"{n.id}={n.tier}" for n in sorted(by_name, key=lambda n: natural_key(n.id))))
    open_sw = [n for n in open_sw if not n.tier]
    if not open_sw:
        return
    # 上の段 (コアより上) を起点に、接続の段数を測る
    core_i = tiers.index("core") if "core" in tiers else 0
    top = [n.id for n in nodes.values() if n.tier and tiers.index(n.tier) <= core_i]
    if not top:
        top = [max(open_sw, key=lambda n: (len(adj[n.id]), [-ord(c) for c in n.id])).id]
    depth: dict[str, int] = {t: 0 for t in top}
    q = deque(sorted(top, key=natural_key))
    while q:
        u = q.popleft()
        for v in sorted(adj[u], key=natural_key):
            if v not in depth and nodes[v].kind != "external":
                depth[v] = depth[u] + 1
                q.append(v)
    is_sw = {n.id for n in open_sw}
    upper: dict[str, str] = {}
    for n in open_sw:
        d = depth.get(n.id)
        if d is None:
            upper[n.id] = fallback.get("switch", "access")
            continue
        below = [v for v in adj[n.id] if v in is_sw and depth.get(v, -1) > d]
        upper[n.id] = "" if below else "access"
    rest = [n for n in open_sw if upper[n.id] == ""]
    min_d = min((depth[n.id] for n in rest), default=0)
    for n in open_sw:
        t = upper[n.id] or ("core" if depth[n.id] == min_d else "distribution")
        n.tier, n.guessed = t, True
    warnings.append("role の無いスイッチの段を接続から推測した: " + ", ".join(
        f"{n.id}={n.tier}" for n in sorted(open_sw, key=lambda n: natural_key(n.id))))


_NAME_HINTS = [(re.compile(r"(^|[^a-z])(core|spine|cr)([^a-z]|$)", re.I), "core"),
               (re.compile(r"(^|[^a-z])(dist|distribution|agg|aggr)([^a-z]|$)", re.I), "distribution"),
               (re.compile(r"(^|[^a-z])(acc|access|leaf|edge-sw|floor\d*|fl\d+)([^a-z]|$)", re.I), "access")]


def _tier_from_name(text: str, hints: list[tuple[re.Pattern, str]] | None = None) -> str:
    for pat, tier in hints or _NAME_HINTS:
        if pat.search(text):
            return tier
    return ""


def _pairs(nm: _D, nodes: dict[str, Node], links: list[Link], tiers: list[str]) -> list[tuple[str, str]]:
    """冗長の組。決め手の強い順に: MLAG の peer → HSRP / VRRP の同じ仮想 IP の 2 台 → 同じ段・種類・役割で
    互いにつながり相手を共有する 2 台 → 同じ相手 (互いを除く) を持つのがちょうど 2 台 → 名前の末尾の番号だけが違う 2 台。
    組の中は ID の自然な順で、先が A 系 (左)。"""
    adj: dict[str, set[str]] = defaultdict(set)
    for lk in links:
        if lk.kind != "management":
            adj[lk.a].add(lk.b)
            adj[lk.b].add(lk.a)
    used: set[str] = set()
    pairs: list[tuple[str, str]] = []

    def add(a: str, b: str) -> None:
        if a in used or b in used or a == b or a not in nodes or b not in nodes:
            return
        a, b = sorted([a, b], key=natural_key)
        pairs.append((a, b))
        used.update([a, b])

    for lag in (nm.get("layer2-layer") or {}).get("link-aggregation") or []:
        add(str(lag.get("device-id")), str((lag.get("mlag") or {}).get("peer-device-id") or ""))
    vip: dict[str, set[str]] = defaultdict(set)
    for f in (nm.get("layer3-layer") or {}).get("first-hop-redundancy") or []:
        if f.get("virtual-ip-address"):
            vip[str(f["virtual-ip-address"])].add(str(f.get("device-id")))
    for v in sorted(vip):
        if len(vip[v]) == 2:
            add(*sorted(vip[v], key=natural_key))

    devs = sorted((n for n in nodes.values() if n.kind == "device" and n.tier and n.tier != "endpoint"),
                  key=lambda n: natural_key(n.id))

    def same_kind(x: Node, y: Node) -> bool:
        return x.tier == y.tier and x.type == y.type and x.role == y.role

    for i, x in enumerate(devs):
        for y in devs[i + 1:]:
            if same_kind(x, y) and y.id in adj[x.id] and (adj[x.id] - {y.id}) & (adj[y.id] - {x.id}):
                add(x.id, y.id)
    # 同じ相手・名前の番号で決めるのは、アクセスより上の段だけ (アクセスの兄弟は冗長ではないことが多い)
    upper = [x for x in devs if x.tier in tiers and "access" in tiers and tiers.index(x.tier) < tiers.index("access")]
    groups: dict[tuple, list[str]] = defaultdict(list)
    for x in upper:
        others = frozenset(v for v in adj[x.id] if not (nodes[v].kind == "device" and same_kind(nodes[v], x)))
        if others:
            groups[(x.tier, x.type, x.role, others)].append(x.id)
    for key in sorted(groups, key=lambda k: natural_key(groups[k][0])):
        if len(groups[key]) == 2:
            add(*groups[key])
    stems: dict[tuple, list[str]] = defaultdict(list)
    for x in upper:
        m = re.match(r"^(.*?)[-_]?\d+$", x.id)
        if m and m.group(1):
            stems[(x.tier, x.type, x.role, m.group(1))].append(x.id)
    for key in sorted(stems, key=lambda k: natural_key(stems[k][0])):
        if len(stems[key]) == 2:
            add(*stems[key])
    return pairs


def _aggregate(g: SiteGraph, rule: _D) -> None:
    """同じ機器につながる同じ種類の端末を ×N にまとめる (規約の aggregate.endpoint)。"""
    mn = int((rule.get("endpoint") or {}).get("min", 3))
    adj: dict[str, list[Link]] = defaultdict(list)
    for lk in g.links:
        adj[lk.a].append(lk)
        adj[lk.b].append(lk)
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for n in g.nodes.values():
        if n.kind != "device" or n.tier != "endpoint":
            continue
        ls = [lk for lk in adj[n.id] if lk.kind != "management"]
        peers = {lk.b if lk.a == n.id else lk.a for lk in ls}
        if len(peers) == 1:
            groups[(next(iter(peers)), n.type)].append(n.id)
    for (parent, typ), ids in sorted(groups.items()):
        if len(ids) < mn:
            continue
        ids.sort(key=natural_key)
        aid = f"agg:{parent}:{typ}"
        first = g.nodes[ids[0]]
        g.nodes[aid] = Node(id=aid, name=f"{typ} ×{len(ids)}", kind="aggregate", type=typ, tier=first.tier,
                            zone=first.zone, site=first.site, members=ids)
        drop = set(ids)
        sp = [lk.mbps for lk in g.links if (lk.a in drop or lk.b in drop) and lk.mbps]
        g.links = [lk for lk in g.links if lk.a not in drop and lk.b not in drop]
        g.links.append(Link(id=f"{aid}", a=parent, b=aid, kind="physical", mbps=min(sp) if sp else None,
                            source=ids))
        for i in ids:
            del g.nodes[i]
    g.links.sort(key=lambda x: natural_key(x.id))


# ---------------------------------------------------------------------------
# 大きな図の分割 (規約 v0.2 の split): ゾーンの概要と、ゾーンごとの図

NO_ZONE = "(ゾーンなし)"


def zones(g: SiteGraph) -> list[str]:
    """図の機器のゾーン (段の上から順。同じ段の中は名前の自然な順)。ゾーンの無い機器があれば NO_ZONE も。"""
    first: dict[str, int] = {}
    for n in g.nodes.values():
        if n.kind == "external":
            continue
        z = n.zone or NO_ZONE
        ti = g.tiers.index(n.tier) if n.tier in g.tiers else len(g.tiers)
        first[z] = min(first.get(z, ti), ti)
    return sorted(first, key=lambda z: (first[z], natural_key(z)))


def restrict(g: SiteGraph, zone: str) -> SiteGraph:
    """1 つのゾーンの図。ゾーンの外の相手は、相手のゾーンと段ごとに 1 つの印 (→ ゾーン名) にまとめる。"""
    inside = {nid for nid, n in g.nodes.items() if n.kind != "external" and (n.zone or NO_ZONE) == zone}
    return _restrict(g, inside, lambda o: (o.zone or NO_ZONE, o.zone or NO_ZONE), "zone-stub")


NO_FLOOR = "フロア不明"


def floor_of(g: SiteGraph, nid: str) -> tuple[str, str, int | None]:
    """機器の (建物, フロア, floor-level)。まとめた端末でフロアが無ければ、つながる機器のもの。無ければ NO_FLOOR。"""
    n = g.nodes[nid]
    if not n.floor and n.kind == "aggregate":
        for lk in g.links:
            if nid in (lk.a, lk.b):
                o = g.nodes[lk.b if lk.a == nid else lk.a]
                if o.floor:
                    return (o.building, o.floor, o.floor_level)
    return (n.building, n.floor or NO_FLOOR, n.floor_level if n.floor else None)


def restrict_floor(g: SiteGraph, building: str, floor: str) -> SiteGraph:
    """1 つのフロアの 2D の図 (2.5D の面をクリックした先)。ほかのフロアの相手は、フロアと段ごとの印 (→ 2F) に。"""
    inside = {nid for nid, n in g.nodes.items() if n.kind != "external" and floor_of(g, nid)[:2] == (building, floor)}
    def group(o: Node) -> tuple[str, str]:
        b, f, _lv = floor_of(g, o.id)
        return f"{b}|{f}", " ".join(x for x in (b if b != building else "", f) if x)
    return _restrict(g, inside, group, "floor-stub")


def _restrict(g: SiteGraph, inside: set[str], group, stub: str) -> SiteGraph:
    """inside の機器の図。外の相手は group(相手) = (まとめの鍵, 名前) と段ごとに 1 つの印 (→ 名前) にまとめる。
    印の種類 stub: zone-stub (鍵はゾーン) か floor-stub (鍵は "建物|フロア")。"""
    nodes: dict[str, Node] = {nid: g.nodes[nid] for nid in inside}
    links: list[Link] = []
    stub_links: dict[tuple[str, str], Link] = {}
    for lk in g.links:
        ia, ib = lk.a in inside, lk.b in inside
        if ia and ib:
            links.append(lk)
            continue
        if not (ia or ib):
            continue
        me, other = (lk.a, lk.b) if ia else (lk.b, lk.a)
        o = g.nodes[other]
        if o.kind == "external":        # キャリアの網・相手の拠点はそのまま
            nodes[other] = o
            links.append(lk)
            continue
        oz, oname = group(o)
        sid = f"zone:{oz}@{o.tier or o.band}"
        if sid not in nodes:
            fb, _, ff = oz.partition("|") if stub == "floor-stub" else ("", "", "")
            nodes[sid] = Node(id=sid, name=f"→ {oname}", kind="external", type=stub, tier=o.tier, band=o.band,
                              zone=oz if stub == "zone-stub" else "", building=fb, floor=ff)
        key = (me, sid)
        if key in stub_links:            # 同じ機器から同じ印へは 1 本 (本数は members に)
            stub_links[key].members += 1
            stub_links[key].source.append(lk.id)
            continue
        nl = Link(id=f"{lk.id}", a=me if ia else sid, b=sid if ia else me,
                  a_if=lk.a_if if ia else "", b_if="" if ia else lk.b_if, kind=lk.kind, mbps=lk.mbps,
                  members=1, source=[lk.id])
        stub_links[key] = nl
        links.append(nl)
    for lk in links:                    # 印へまとめた線は LAG ではないので、本数は名前で出す
        if lk.members > 1 and lk.kind != "lag":
            lk.kind = "physical"
    pairs = [(a, b) for a, b in g.pairs if a in inside and b in inside]
    return SiteGraph(nodes=nodes, links=sorted(links, key=lambda x: natural_key(x.id)), pairs=pairs,
                     tiers=g.tiers, tier_names=g.tier_names, bands=g.bands, band_names=g.band_names,
                     warnings=list(g.warnings))


def zone_overview(g: SiteGraph) -> SiteGraph:
    """ゾーンを 1 つのノードにした概要の図。段はゾーンの中で最も上の段、線はゾーンの間の接続の本数。"""
    zs = zones(g)
    member: dict[str, str] = {}
    nodes: dict[str, Node] = {}
    for z in zs:
        ms = [n for n in g.nodes.values() if n.kind != "external" and (n.zone or NO_ZONE) == z]
        top = min(ms, key=lambda n: (g.tiers.index(n.tier) if n.tier in g.tiers else 99))
        cnt = sum(len(n.members) or 1 for n in ms)
        zid = f"zone:{z}"
        nodes[zid] = Node(id=zid, name=f"{z} ×{cnt}", kind="aggregate", type="zone", tier=top.tier,
                          band=top.band if all(n.band for n in ms) else "", zone=z,
                          members=sorted((n.id for n in ms), key=natural_key))
        for n in ms:
            member[n.id] = zid
    for n in g.nodes.values():
        if n.kind == "external":
            nodes[n.id] = n
            member[n.id] = n.id
    agg: dict[tuple[str, str], Link] = {}
    for lk in g.links:
        a, b = member.get(lk.a), member.get(lk.b)
        if not a or not b or a == b:
            continue
        key = tuple(sorted([a, b]))
        if key not in agg:
            agg[key] = Link(id=f"{key[0]}__{key[1]}", a=key[0], b=key[1], kind=lk.kind if lk.kind.startswith("wan") else
                            ("management" if lk.kind == "management" else "physical"), mbps=lk.mbps, members=0, source=[])
        x = agg[key]
        x.members += lk.members
        x.source.append(lk.id)
        x.mbps = (x.mbps or 0) + (lk.mbps or 0) if lk.mbps and x.mbps is not None else None
    return SiteGraph(nodes=nodes, links=sorted(agg.values(), key=lambda x: natural_key(x.id)), pairs=[],
                     tiers=g.tiers, tier_names=g.tier_names, bands=g.bands, band_names=g.band_names,
                     warnings=list(g.warnings))


# ---------------------------------------------------------------------------
# 機器の周りの図 (段 3): 1 台と、直につながる相手。組の相手も入れる

def neighborhood(g: SiteGraph, nid: "str | list[str]", hops: int = 1) -> SiteGraph:
    """注目の機器 nid (1 台か複数) と、そこから hops 本の線でたどれる相手 (まとめた端末・外の網を含む)。
    注目の機器の組の相手は、つながっていなくても入れる。hops=0 は注目の機器と組の相手だけ。
    残す線は、内側から外へたどった線 (いちばん外側の機器どうしの線は入れない) と、組の 2 台の間の線。"""
    def find(x: str) -> str:
        if x in g.nodes:
            return x
        hit = [k for k, n in g.nodes.items() if x in (n.members or [])]
        if not hit:
            raise KeyError(f"図に機器 {x} がありません")
        return hit[0]

    focus = [find(x) for x in ([nid] if isinstance(nid, str) else list(nid))]
    if not focus:
        raise KeyError("注目の機器がありません")
    h = max(0, int(hops))
    dist = {f: 0 for f in focus}
    frontier = list(focus)
    for d in range(1, h + 1):
        nxt = []
        for lk in g.links:
            for x, y in ((lk.a, lk.b), (lk.b, lk.a)):
                if x in frontier and y not in dist:
                    dist[y] = d
                    nxt.append(y)
        frontier = nxt
    links = [lk for lk in g.links if lk.a in dist and lk.b in dist and min(dist[lk.a], dist[lk.b]) < h]
    keep = set(dist) | {y for a, b in g.pairs for x, y in ((a, b), (b, a)) if x in focus}
    # 組の 2 台の間の線は残す (冗長の様子が分かるように)
    links += [lk for lk in g.links if lk not in links and {lk.a, lk.b} <= keep and
              any({lk.a, lk.b} == {a, b} for a, b in g.pairs)]
    nodes = {k: g.nodes[k] for k in keep}
    pairs = [(a, b) for a, b in g.pairs if a in keep and b in keep]
    return SiteGraph(nodes=nodes, links=sorted(links, key=lambda x: natural_key(x.id)), pairs=pairs,
                     tiers=g.tiers, tier_names=g.tier_names, bands=g.bands, band_names=g.band_names,
                     warnings=[])
