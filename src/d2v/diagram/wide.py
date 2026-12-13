"""広域の図 (段 1。設計 4 章・6.3、表記の規約 views.wide-area)。ノードは拠点、線は WAN の回線。

配置 (路線図風、決定論):
- キャリアの網 (回線の network) は、図の真ん中を横に走る「線路」(バス)。網の名前は左端の雲に書く
- 拠点は地域ごとの枠に入れ、線路の上と下に分けて横に並べる (上下で拠点の数がほぼ同じになるように、地域の順に)
- 拠点から、つながる網の線路まで縦の線を下ろし、つながる所に点を打つ (点の無い交わりはつながっていない)
- 2 つの拠点を直につなぐ回線 (network の無い回線) は、拠点の間の弧
- 同じ地域で、同じ拠点の型・同じ回線の組み合わせの拠点が aggregate-over を超えたら 1 つ (×N) にまとめる
- 拠点に data-site (まとめたものは data-sites)・data-type (拠点の型)・data-node。使う側がクリックで拠点の図を開く。
  回線に data-link・data-links (circuit-id)・data-from (線の出る拠点のノード)
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

from d2v.diagram.semantics import NO_SITE, _nm, device_sites, natural_key
from d2v.diagram.svg import FONT, STATUS_ORDER, _bw_text, _e, _icon, _legend, _trim, _width

_D = dict[str, Any]
SLOT = 120            # 拠点の間隔
BUS_GAP = 56          # 線路の間隔 (雲のアイコンが重ならない)
BAND_PAD = 70         # 線路の帯と拠点の間
SITE_H = 86           # 拠点 (アイコン + 名前 3 行)
REGION_PAD = 16
TOP = 44
NO_REGION = "(地域なし)"


def wide_sites(model: _D) -> list[str]:
    """広域の図を描けるか: 回線か拠点の一覧が 2 つ以上の拠点にまたがるとき、その拠点の ID。"""
    nm = _nm(model)
    s = (nm.get("sites") or {})
    ids = [str(x["site-id"]) for x in s.get("site") or [] if x.get("site-id")]
    if len(ids) < 2:
        return []
    return ids


def wide_graph(model: _D, notation: _D) -> _D:
    """広域の図の意味付け: 拠点 (まとめたものを含む)・網・回線。描かずに中身を確かめるため (試験・経路の強調)。"""
    nm = _nm(model)
    sd = nm.get("sites") or {}
    spec = ((notation.get("views") or {}).get("wide-area") or {})
    over = int(spec.get("aggregate-over", 6))
    regions = {str(r["region-id"]): r for r in sd.get("region") or [] if r.get("region-id")}
    types = {str(t["type-id"]): t for t in sd.get("site-type") or [] if t.get("type-id")}
    sites = OrderedDict((str(s["site-id"]), s) for s in sd.get("site") or [] if s.get("site-id"))
    dsite, _guessed = device_sites(model)
    ndev: dict[str, int] = {}
    for _d, s in dsite.items():
        if s != NO_SITE:
            ndev[s] = ndev.get(s, 0) + 1

    # 回線: 網へ (1 端) と、拠点どうし (2 端で network が無い)
    drops: list[_D] = []           # {id, site, network, role, mbps, service}
    direct: list[_D] = []          # {id, a, b, role, mbps, service}
    nets: dict[str, int] = {}
    for c in sd.get("circuit") or []:
        eps = [e for e in c.get("endpoint") or [] if isinstance(e, dict) and e.get("site-id")]
        role = str(c.get("role") or "primary")
        base = {"id": str(c.get("circuit-id") or ""), "role": role, "mbps": c.get("bandwidth-mbps"),
                "service": str(c.get("service-type") or "")}
        if c.get("network"):
            net = str(c["network"])
            for e in eps:
                drops.append({**base, "site": str(e["site-id"]), "network": net})
                nets[net] = nets.get(net, 0) + 1
        elif len(eps) >= 2:
            direct.append({**base, "a": str(eps[0]["site-id"]), "b": str(eps[1]["site-id"])})

    def leaf(sid: str) -> str:
        r = str((sites.get(sid) or {}).get("region") or "")
        return r if r in regions else NO_REGION

    def region_name(rid: str) -> str:
        if rid == NO_REGION:
            return NO_REGION
        r = regions[rid]
        p = regions.get(str(r.get("parent") or ""))
        return f"{r.get('name') or rid}" + (f" ({p.get('name') or p['region-id']})" if p else "")

    def region_order(rid: str) -> list:
        if rid == NO_REGION:
            return [1]
        chain, cur = [], regions.get(rid)
        while cur is not None and len(chain) < 8:
            chain.append(str(cur["region-id"]))
            cur = regions.get(str(cur.get("parent") or ""))
        top = chain[-1]
        order = list(regions)
        return [0, order.index(top), order.index(rid)]

    # 拠点ごとの回線の組み合わせ (まとめの鍵)
    sig: dict[str, tuple] = {}
    for s in sites:
        sig[s] = tuple(sorted((d["network"], d["role"]) for d in drops if d["site"] == s))
    direct_sites = {x for d in direct for x in (d["a"], d["b"])}

    nodes: OrderedDict[str, _D] = OrderedDict()
    for rid in sorted({leaf(s) for s in sites}, key=region_order):
        members = [s for s in sites if leaf(s) == rid]
        groups: OrderedDict[tuple, list[str]] = OrderedDict()
        for s in members:
            key = (str(sites[s].get("site-type") or ""), sig[s]) if s not in direct_sites else ("", (s,))
            groups.setdefault(key, []).append(s)
        for (stype, _sg), ss in groups.items():
            if len(ss) > over and stype:
                nid = f"agg:{rid}:{stype}"
                tname = str((types.get(stype) or {}).get("name") or stype)
                nodes[nid] = {"id": nid, "sites": ss, "region": rid, "name": f"{tname} ×{len(ss)}", "type": stype,
                              "type_name": tname, "devices": sum(ndev.get(x, 0) for x in ss)}
            else:
                for s in ss:
                    st = str(sites[s].get("site-type") or "")
                    nodes[s] = {"id": s, "sites": [s], "region": rid, "name": str(sites[s].get("name") or s), "type": st,
                                "type_name": str((types.get(st) or {}).get("name") or st), "devices": ndev.get(s, 0)}
    owner = {s: nid for nid, n in nodes.items() for s in n["sites"]}
    # まとめたノードの線は、まとめた拠点の線を 1 本に (本数を数える)
    edges: OrderedDict[tuple, _D] = OrderedDict()
    for d in drops:
        if d["site"] not in owner:
            continue
        key = (owner[d["site"]], d["network"], d["role"])
        e = edges.setdefault(key, {**d, "node": key[0], "count": 0, "ids": [], "bws": [], "services": []})
        e["count"] += 1
        e["ids"].append(d["id"])
        e["bws"].append(d["mbps"])
        if d["service"] not in e["services"]:
            e["services"].append(d["service"])
    order_nets = sorted(nets, key=lambda n: (-nets[n], natural_key(n)))
    return {"nodes": nodes, "drops": list(edges.values()), "direct": [d for d in direct if d["a"] in owner and d["b"] in owner],
            "networks": order_nets, "regions": {rid: region_name(rid) for rid in {n["region"] for n in nodes.values()}},
            "owner": owner, "dsite": dsite}


def render_wide(model: _D, notation: _D, *, overlay: dict[str, Any] | None = None, title: str = "") -> tuple[str, list[str], _D]:
    """広域の図の SVG、注意、意味付け (wide_graph)。"""
    overlay = overlay or {}
    w = wide_graph(model, notation)
    nodes, nets = w["nodes"], w["networks"]
    pal, shapes, links_n = notation["palettes"], notation["shapes"], notation["links"]
    neutral, marks = pal["neutral"], notation.get("status-marks") or {}
    warnings: list[str] = []
    cat = pal["categorical"]
    rids = list(dict.fromkeys(n["region"] for n in nodes.values()))
    rcol = {r: (cat[i] if i < len(cat) else pal["overflow"]) for i, r in enumerate(rids)}

    # 地域を上下に分ける (拠点の数がほぼ半分になる所まで上)
    total = len(nodes)
    upper: list[str] = []
    acc = 0
    for r in rids:
        k = sum(1 for n in nodes.values() if n["region"] == r)
        if acc < total / 2 and (acc + k <= total / 2 + 0.5 or not upper):
            upper.append(r)
            acc += k
    lower = [r for r in rids if r not in upper]

    x0 = 150.0
    band_top = TOP + 38 + SITE_H + BAND_PAD + (40 if w["direct"] else 0)
    band_h = max(1, len(nets)) * BUS_GAP
    bus_y = {n: band_top + BUS_GAP / 2 + i * BUS_GAP for i, n in enumerate(nets)}
    pos: dict[str, tuple[float, float]] = {}
    boxes: list[tuple[str, float, float, float, float]] = []

    def place(rlist: list[str], y_icon: float, box_top: float) -> float:
        x = x0
        for r in rlist:
            ids = [nid for nid, n in nodes.items() if n["region"] == r]
            bw = SLOT * len(ids)
            for i, nid in enumerate(ids):
                pos[nid] = (x + SLOT / 2 + i * SLOT, y_icon)
            boxes.append((r, x - 6, box_top, bw + 12, SITE_H + 40))
            x += bw + REGION_PAD + 12
        return x

    xr1 = place(upper, band_top - BAND_PAD - SITE_H + 26, band_top - BAND_PAD - SITE_H - 18)   # 枠の名前は上の枠では上
    y_low = band_top + band_h + BAND_PAD
    xr2 = place(lower, y_low + 26, y_low - 4)                                                 # 下の枠では下
    width = max(xr1, xr2, x0 + 300) + 30
    height = y_low + (SITE_H + 50 if lower else 0) + (40 if w["direct"] else 0)

    out: list[str] = []
    used: dict[str, set] = {"shape": set(), "link": set(), "zone": set(), "status": set(), "width": set()}
    # 地域の枠
    for r, bx, by, bw, bh in boxes:
        out.append(f'<g class="region" data-region="{_e(r)}"><rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                   f'rx="8" fill="none" stroke="{rcol[r]}" stroke-width="1.6"/>'
                   f'<text class="rl" x="{bx + 8:.1f}" y="{(by + 14) if by < band_top else (by + bh - 7):.1f}" fill="{rcol[r]}">'
                   f'{_e(w["regions"][r])}</text></g>')
    # 線路 (網)
    xe = width - 30
    for n in nets:
        y = bus_y[n]
        sk = "internet" if n == "internet" and "internet" in shapes else "carrier-network"
        used["shape"].add(sk)
        out.append(f'<g class="node bus" data-external="net:{_e(n)}"><title>{_e(n)}</title>'
                   f'<path d="M{x0 - 40:.1f},{y:.1f} H{xe:.1f}" stroke="{neutral["frame"]}" stroke-width="5" stroke-linecap="round"/>'
                   f'<g class="icon" stroke="{neutral["frame"]}" fill="{neutral["fill"]}" stroke-width="1.8">{_icon(shapes[sk], x0 - 100, y)}</g>'
                   f'<text class="bn" x="{x0 - 70:.1f}" y="{y - 8:.1f}">{_e(_trim(n, 16))}</text></g>')
    # 縦の線 (拠点 → 網)
    per: dict[str, list[_D]] = {}
    for d in w["drops"]:
        per.setdefault(d["node"], []).append(d)
    for nid, ds in per.items():
        if nid not in pos:
            continue
        ds.sort(key=lambda d: (nets.index(d["network"]), d["role"]))
        cx, cy = pos[nid]
        up = cy < band_top
        for k, d in enumerate(ds):
            dx = (k - (len(ds) - 1) / 2) * 30
            x = cx + dx
            y1 = cy + (64 if up else -22)          # 上の拠点は名前の下から、下の拠点はアイコンの上から
            y2 = bus_y[d["network"]]
            kind = f"wan-{d['role']}" if f"wan-{d['role']}" in links_n else "wan-primary"
            used["link"].add(kind)
            sp = links_n.get(kind) or {}
            lw = _width(notation, d["mbps"])
            used["width"].add(lw)
            pat = sp.get("pattern", "solid")
            dash = ' stroke-dasharray="8 5"' if "dashed" in pat else ""
            col = neutral["line"]
            path = f"M{x:.1f},{y1:.1f} V{y2:.1f}"
            line = (f'<path d="{path}" fill="none" stroke="{col}" stroke-width="{lw + 4:.1f}"{dash}/>'
                    f'<path d="{path}" fill="none" stroke="#FFFFFF" stroke-width="{max(1.5, lw):.1f}"/>'
                    if pat.startswith("double") else f'<path d="{path}" fill="none" stroke="{col}" stroke-width="{lw:.1f}"{dash}/>')
            tip = f"{', '.join(d['ids'][:6])}{' …' if len(d['ids']) > 6 else ''}: {nodes[nid]['name']} — {d['network']} " \
                  f"({'/'.join(d['services'])}・{d['role']}{('・' + _bw_text(d['mbps'])) if d['mbps'] else ''}{('・' + str(d['count']) + ' 回線') if d['count'] > 1 else ''})"
            bws = sorted({x for x in d["bws"] if x})
            bw = (_bw_text(bws[0]) + ("–" + _bw_text(bws[-1]) if len(bws) > 1 else "")) if bws else ""
            lab = bw + (f" ×{d['count']}" if d["count"] > 1 else "")
            ly = y1 + ((14 + 12 * (k % 2)) if up else (-8 - 12 * (k % 2)))     # 隣の線の値と重ねない
            out.append(f'<g class="link" data-link="{_e(d["ids"][0])}" data-links="{_e(",".join(d["ids"]))}" data-kind="{kind}" data-from="{_e(nid)}">'
                       f'<title>{_e(tip)}</title>{line}'
                       f'<circle cx="{x:.1f}" cy="{y2:.1f}" r="4.5" fill="{neutral["frame"]}"/>'
                       f'<text class="lid" x="{x + 6:.1f}" y="{ly:.1f}">{_e(lab)}</text></g>')
    # 拠点どうしの直の回線 (弧)
    for d in w["direct"]:
        a, b = w["owner"][d["a"]], w["owner"][d["b"]]
        if a not in pos or b not in pos:
            continue
        (x1, y1), (x2, y2) = pos[a], pos[b]
        up = y1 < band_top and y2 < band_top
        down = y1 >= band_top and y2 >= band_top
        if up or down:
            ya, yb = (y1 - 22, y2 - 22) if up else (y1 + 66, y2 + 66)
            my = (min(ya, yb) - 28 - abs(x2 - x1) / 10) if up else (max(ya, yb) + 28 + abs(x2 - x1) / 10)
            c1y = c2y = my
            lx, lyy = (x1 + x2) / 2, my + (4 if up else 10)
        else:                                  # 上と下の拠点: 線路の帯を斜めに横切る S 字
            ya, yb = (y1 + 64, y2 - 22) if y1 < band_top else (y1 - 22, y2 + 64)
            c1y = c2y = band_top + band_h / 2
            lx, lyy = (x1 + x2) / 2 + 8, band_top + band_h / 2 - 6
        kind = f"wan-{d['role']}" if f"wan-{d['role']}" in links_n else "wan-primary"
        used["link"].add(kind)
        lw = _width(notation, d["mbps"])
        used["width"].add(lw)
        path = f"M{x1:.1f},{ya:.1f} C{x1:.1f},{c1y:.1f} {x2:.1f},{c2y:.1f} {x2:.1f},{yb:.1f}"
        dash = ' stroke-dasharray="8 5"' if "dashed" in (links_n.get(kind) or {}).get("pattern", "") else ""
        out.append(f'<g class="link" data-link="{_e(d["id"])}" data-links="{_e(d["id"])}" data-kind="{kind}" data-from="{_e(a)},{_e(b)}">'
                   f'<title>{_e(d["id"])}: {_e(d["a"])} — {_e(d["b"])} ({_e(d["service"])}・{_e(d["role"])}{("・" + _bw_text(d["mbps"])) if d["mbps"] else ""})</title>'
                   f'<path d="{path}" fill="none" stroke="{neutral["line"]}" stroke-width="{lw + 4:.1f}"{dash}/>'
                   f'<path d="{path}" fill="none" stroke="#FFFFFF" stroke-width="{max(1.5, lw):.1f}"/>'
                   f'<text class="lid" x="{lx:.1f}" y="{lyy:.1f}" style="text-anchor:middle">'
                   f'{_e(d["service"])} {_e(_bw_text(d["mbps"]))}</text></g>')
    # 拠点
    dev_status: dict[str, set] = {}
    for dev, s in w["dsite"].items():
        st = set((overlay.get(dev) or {}).get("status") or [])
        if st and s in w["owner"]:
            dev_status.setdefault(w["owner"][s], set()).update(st)
    for nid, n in nodes.items():
        cx, cy = pos[nid]
        agg = len(n["sites"]) > 1
        used["shape"].add("site")
        st = [s for s in STATUS_ORDER if s in dev_status.get(nid, set())]
        used["status"].update(st)
        badge = "".join(f'<circle class="badge" cx="{cx + 20 - k * 17:.1f}" cy="{cy - 18:.1f}" r="7.5"/>'
                        f'<text class="bt" x="{cx + 20 - k * 17:.1f}" y="{cy - 14:.1f}">{_e((marks.get(s) or {}).get("badge", "?"))}</text>'
                        for k, s in enumerate(st))
        icon = (f'<g transform="translate(5,-5)" opacity="0.6">{_icon(shapes["site"], cx, cy)}</g>' if agg else "") + _icon(shapes["site"], cx, cy)
        attrs = (f'data-sites="{_e(",".join(n["sites"]))}"' if agg else f'data-site="{_e(nid)}"') + f' data-type="{_e(n["type"])}" data-node="{_e(nid)}"'
        tip = (f"{n['name']} ({n['type_name']}): {', '.join(n['sites'][:20])}{' …' if len(n['sites']) > 20 else ''}" if agg
               else f"{nid} {n['name']} ({n['type_name']})") + f" 機器 {n['devices']}"
        label1 = n["name"] if agg else nid
        label2 = n["type_name"] if agg else f"{n['name']}"
        out.append(f'<g class="node site" {attrs}><title>{_e(tip)}</title>'
                   f'<g class="icon" stroke="{rcol[n["region"]]}" fill="{neutral["fill"]}" stroke-width="1.8">{icon}</g>{badge}'
                   f'<text class="nl" x="{cx:.1f}" y="{cy + 34:.1f}">{_e(_trim(label1, 18))}</text>'
                   f'<text class="ns" x="{cx:.1f}" y="{cy + 47:.1f}">{_e(_trim(label2, 18))}</text>'
                   f'<text class="ns" x="{cx:.1f}" y="{cy + 60:.1f}">{_e(("" if agg else n["type_name"] + "・") + "機器 " + str(n["devices"]))}</text></g>')
    if any(len(n["sites"]) > 1 for n in nodes.values()):
        warnings.append("同じ地域で同じ拠点の型・同じ回線の拠点をまとめた: "
                        + "、".join(f"{n['name']}" for n in nodes.values() if len(n["sites"]) > 1))

    legend, lh = _legend(notation, used, {}, width, regions={w["regions"][r]: rcol[r] for r in rids})
    style = (f"text{{font-family:{(notation.get('text') or {}).get('font', 'sans-serif')},'Noto Sans JP',sans-serif;"
             f"font-size:{FONT}px;fill:{neutral['text']}}}.nl,.ns,.bt{{text-anchor:middle}}.nl{{font-weight:bold}}"
             f".ns{{fill:#555}}.rl{{font-weight:bold}}.lid{{fill:#444;font-size:{FONT - 1}px}}"
             f".bn{{font-weight:bold}}.badge{{fill:#fff;stroke:{neutral['text']};stroke-width:1.2}}.bt{{font-weight:bold}}.site{{cursor:pointer}}")
    h = height + lh + 20
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" class="d2v-diagram d2v-wide" viewBox="0 0 {width:.0f} {h:.0f}" '
            f'width="{width:.0f}" height="{h:.0f}" data-notation-version="{_e(notation.get("version", ""))}" role="img" '
            f'aria-label="{_e(title or "広域の図")}"><style>{style}</style><rect width="{width:.0f}" height="{h:.0f}" fill="#FFFFFF"/>')
    if title:
        head += f'<text x="12" y="22" style="font-size:{FONT + 3}px;font-weight:bold">{_e(title)}</text>'
    return head + "".join(out) + f'<g transform="translate(0,{height:.1f})">{legend}</g></svg>', warnings, w
