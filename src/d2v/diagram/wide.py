"""広域の図 (段 1。設計 4 章・6.3、表記の規約 views.wide-area)。ノードは拠点、線は WAN の回線。

配置 (路線図風、決定論):
- キャリアの網 (回線の network) は、図の真ん中を横に走る「線路」(バス)。網の名前は左端の雲に書く
- 拠点は地域ごとの枠に入れ、線路の上と下に分けて横に並べる (上下で拠点の数がほぼ同じになるように、地域の順に)
- 拠点から、つながる網の線路まで縦の線を下ろし、つながる所に点を打つ (点の無い交わりはつながっていない)
- 2 つの拠点を直につなぐ回線 (network の無い回線) は、拠点の間の弧
- 同じ地域で、同じ拠点の型・同じ回線・同じオーバーレイの組み合わせの拠点が aggregate-over を超えたら 1 つ (×N) にまとめる
- 地域の入れ子 (region の parent) は枠の入れ子。色は、分類の色に収まる最も細かい段の地域で決める
- 横が max-width を超えたら折り返す: 地域を何組か (段) に分け、組ごとに上の列・線路・下の列を描く (線路は組ごとに
  描き直す)。1 つの地域が max-width より広ければ、その地域も分ける (2 つ目からは「(続き)」)。組をまたぐ直の回線は、
  両端に相手の拠点の名前の付いた短い線 (data-link は同じ)
- オーバーレイ (sites/overlay。IPsec・SD-WAN など) は網の線路の下の点線の線路。拠点からオーバーレイの色の点線を下ろす
  (網の線路と交わっても点が無いのでつながらない)。hub は線路の上に菱形。data-overlay
- SD-WAN の色 (overlay の sd-wan/transport。網ごとに 1 つ) は、網の雲の下の札 (data-color)。エッジのシステム IP と
  SD-WAN のサイト ID は機器ごとの値で、拠点が多いと読めないので、文字では出さず拠点・トンネルの説明 (title) に入れる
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
OVERLAY_TYPE = {"ipsec": "IPsec", "gre": "GRE", "dmvpn": "DMVPN", "sd-wan": "SD-WAN", "other": "overlay"}


def wide_sites(model: _D) -> list[str]:
    """広域の図を描けるか: 回線か拠点の一覧が 2 つ以上の拠点にまたがるとき、その拠点の ID。"""
    nm = _nm(model)
    s = (nm.get("sites") or {})
    ids = [str(x["site-id"]) for x in s.get("site") or [] if x.get("site-id")]
    if len(ids) < 2:
        return []
    return ids


def sdwan_site(m: _D) -> str:
    """オーバーレイの参加 (member) の SD-WAN の値: 「SD-WAN site 1・Edge01 10.0.0.1」。値が無ければ空。"""
    out = [f"SD-WAN site {m['sd-wan-site-id']}"] if m.get("sd-wan-site-id") is not None else []
    out += [f"{e.get('device-id')} {e['system-ip']}" for e in m.get("edge") or [] if isinstance(e, dict) and e.get("system-ip")]
    return "・".join(out)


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

    def chain(rid: str) -> list[str]:
        """上の段から葉まで (地域の入れ子)。"""
        if rid == NO_REGION:
            return [NO_REGION]
        out, cur = [], regions.get(rid)
        while cur is not None and len(out) < 8 and str(cur["region-id"]) not in out:
            out.append(str(cur["region-id"]))
            cur = regions.get(str(cur.get("parent") or ""))
        return out[::-1]

    order = list(regions)

    def region_order(rid: str) -> list:
        return [1] if rid == NO_REGION else [0] + [order.index(x) for x in chain(rid)]

    # オーバーレイ: 参加する拠点と役割
    overlays: list[_D] = []
    orole: dict[str, dict[str, str]] = {}          # 拠点 → {オーバーレイ: 役割}
    for o in sd.get("overlay") or []:
        if not o.get("overlay-id"):
            continue
        oid = str(o["overlay-id"])
        topo = str(o.get("topology") or "hub-and-spoke")
        mem = OrderedDict()
        for m in o.get("member") or []:
            if isinstance(m, dict) and m.get("site-id") and str(m["site-id"]) in sites:
                mem[str(m["site-id"])] = str(m.get("role") or ("spoke" if topo == "hub-and-spoke" else "peer"))
        if not mem:
            continue
        sw = o.get("sd-wan") if isinstance(o.get("sd-wan"), dict) else {}
        colors = [{"network": str(t["network"]), "color": str(t["color"]), "restrict": bool(t.get("restrict"))}
                  for t in sw.get("transport") or [] if isinstance(t, dict) and t.get("network") and t.get("color")]
        edges_of = {str(m["site-id"]): sdwan_site(m) for m in o.get("member") or []
                    if isinstance(m, dict) and str(m.get("site-id")) in mem and sdwan_site(m)}
        overlays.append({"id": oid, "name": str(o.get("name") or oid), "type": str(o.get("type") or ""), "topology": topo,
                         "underlay": [str(u) for u in o.get("underlay") or []], "members": mem,
                         "colors": colors, "edges": edges_of})
        for sid, role in mem.items():
            orole.setdefault(sid, {})[oid] = role

    # 拠点ごとの回線とオーバーレイの組み合わせ (まとめの鍵)
    sig: dict[str, tuple] = {}
    for s in sites:
        sig[s] = (tuple(sorted((d["network"], d["role"]) for d in drops if d["site"] == s)),
                  tuple(sorted((orole.get(s) or {}).items())))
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
    oedges: OrderedDict[tuple, _D] = OrderedDict()
    for o in overlays:
        for sid, role in o["members"].items():
            if sid not in owner:
                continue
            key = (owner[sid], o["id"], role)
            e = oedges.setdefault(key, {"node": key[0], "overlay": o["id"], "role": role, "count": 0, "sites": []})
            e["count"] += 1
            e["sites"].append(sid)
    order_nets = sorted(nets, key=lambda n: (-nets[n], natural_key(n)))
    used_r = {n["region"] for n in nodes.values()}
    names = {rid: (NO_REGION if rid == NO_REGION else str(regions[rid].get("name") or rid))
             for rid in {x for r in used_r for x in chain(r)}}
    return {"nodes": nodes, "drops": list(edges.values()), "direct": [d for d in direct if d["a"] in owner and d["b"] in owner],
            "networks": order_nets, "regions": {rid: region_name(rid) for rid in used_r},
            "chains": {rid: chain(rid) for rid in used_r}, "region_names": names,
            "overlays": overlays, "odrops": list(oedges.values()),
            "owner": owner, "dsite": dsite}


def _rows(nodes: _D, rids: list[str], max_w: float) -> list[list[tuple[str, list[str], bool]]]:
    """地域 (の拠点) を列に分ける。列の数は偶数 (組ごとに上と下)。1 列の幅は max_w まで、なるべく同じ幅に。
    1 つの地域が max_w より広ければ分ける。戻り値: 列ごとに (地域, ノード, 続きか)。"""
    per = max(1, int(max_w // SLOT))
    pieces: list[tuple[str, list[str], bool]] = []
    for r in rids:
        ids = [nid for nid, n in nodes.items() if n["region"] == r]
        for k in range(0, len(ids), per):
            pieces.append((r, ids[k:k + per], k > 0))
    width = [SLOT * len(p[1]) + 30 for p in pieces]
    total = sum(width)
    n_rows = max(2, -(-int(total) // int(max_w)))
    n_rows += n_rows % 2
    target = total / n_rows
    rows: list[list] = [[]]
    acc = 0.0
    for p, w in zip(pieces, width):
        over = acc + w > max_w or (acc + w / 2 > target and len(rows) < n_rows)
        if rows[-1] and over:
            rows.append([])
            acc = 0.0
        rows[-1].append(p)
        acc += w
    if len(rows) % 2:
        rows.append([])
    return rows


def render_wide(model: _D, notation: _D, *, overlay: dict[str, Any] | None = None, title: str = "") -> tuple[str, list[str], _D]:
    """広域の図の SVG、注意、意味付け (wide_graph)。"""
    overlay = overlay or {}
    w = wide_graph(model, notation)
    nodes, nets, ovs = w["nodes"], w["networks"], w["overlays"]
    spec = ((notation.get("views") or {}).get("wide-area") or {})
    max_w = float(spec.get("max-width", 2400))
    pal, shapes, links_n = notation["palettes"], notation["shapes"], notation["links"]
    neutral, marks = pal["neutral"], notation.get("status-marks") or {}
    ocol = (pal.get("layer") or {}).get("overlay", "#CC79A7")
    warnings: list[str] = []
    cat = pal["categorical"]
    rids = list(dict.fromkeys(n["region"] for n in nodes.values()))
    chains = w["chains"]
    depth = max((len(chains[r]) for r in rids), default=1)
    rname = w["region_names"]
    # 色: 分類の色に収まる最も細かい段の地域 (葉が多ければ親の段)
    lvl = depth - 1
    while lvl > 0 and len({chains[r][min(lvl, len(chains[r]) - 1)] for r in rids}) > len(cat):
        lvl -= 1
    ckey = {r: chains[r][min(lvl, len(chains[r]) - 1)] for r in rids}
    keys = list(dict.fromkeys(ckey[r] for r in rids))
    kcol = {k: (cat[i] if i < len(cat) else pal["overflow"]) for i, k in enumerate(keys)}
    rcol = {r: kcol[ckey[r]] for r in rids}
    anc_levels = depth - 1                  # 葉の外の枠の段の数
    PAD_S, LBL = 8, 18                      # 外の枠の、名前の無い側・名前の側の幅 (段ごと)
    BOX_H = SITE_H + 40

    rows = _rows(nodes, rids, max_w)
    segs = [(rows[k], rows[k + 1]) for k in range(0, len(rows), 2)]
    if len(segs) > 1:
        warnings.append(f"横に広いので {len(segs)} 組に折り返した (網の線路は組ごとに描き直す)")
    x0 = 150.0
    pos: dict[str, tuple[float, float]] = {}
    seg_of: dict[str, int] = {}
    up_of: dict[str, bool] = {}
    leaf_boxes: list[tuple[str, float, float, float, float, bool, bool]] = []     # (地域, x, y, w, h, 上か, 続きか)
    anc_boxes: list[tuple[str, int, float, float, float, float, bool]] = []       # (地域, 段, x, y, w, h, 上か)
    band: list[tuple[float, float, dict[str, float], dict[str, float]]] = []       # 組ごと (band_top, band_h, 網の y, オーバーレイの y)
    n_bus = max(1, len(nets) + len(ovs))
    band_h = n_bus * BUS_GAP
    y = TOP + 6
    right = x0 + 300

    def place(row: list, y_icon: float, box_top: float, upper: bool, si: int) -> float:
        x = x0
        prev: list[str] | None = None
        for r, ids, cont in row:
            ch = chains[r]
            if prev is not None:
                common = 0
                while common < min(len(ch), len(prev)) - 1 and ch[common] == prev[common]:
                    common += 1
                x += 18 + 2 * PAD_S * (anc_levels - common)
            else:
                x += PAD_S * anc_levels
            bw = SLOT * len(ids)
            for i, nid in enumerate(ids):
                pos[nid] = (x + SLOT / 2 + i * SLOT, y_icon)
                seg_of[nid], up_of[nid] = si, upper
            leaf_boxes.append((r, x - 6, box_top, bw + 12, BOX_H, upper, cont))
            prev = ch
            x += bw + 12
        return x + PAD_S * anc_levels

    for si, (urow, lrow) in enumerate(segs):
        ids_u = {nid for _r, ids, _c in urow for nid in ids}
        ids_l = {nid for _r, ids, _c in lrow for nid in ids}
        pairs = [(w["owner"][d["a"]], w["owner"][d["b"]]) for d in w["direct"]]
        top_extra = 40 if any(a in ids_u and b in ids_u for a, b in pairs) else 0      # 上の列どうしの弧の場所
        low_extra = 40 if any(a in ids_l and b in ids_l for a, b in pairs) else 0
        ub_top = y + top_extra + anc_levels * LBL
        xr1 = place(urow, ub_top + 44, ub_top, True, si)
        band_top = ub_top + BOX_H + anc_levels * PAD_S + BAND_PAD - 22
        bus_y = {n: band_top + BUS_GAP / 2 + i * BUS_GAP for i, n in enumerate(nets)}
        ov_y = {o["id"]: band_top + BUS_GAP / 2 + (len(nets) + i) * BUS_GAP for i, o in enumerate(ovs)}
        band.append((band_top, band_h, bus_y, ov_y))
        y_low = band_top + band_h + BAND_PAD
        lb_top = y_low - 4 + anc_levels * PAD_S
        xr2 = place(lrow, lb_top + 30, lb_top, False, si) if lrow else x0
        right = max(right, xr1, xr2)
        y = lb_top + BOX_H + anc_levels * LBL + 50 + low_extra
    # 外の枠: 列ごと・段ごとに、同じ祖先の続く葉の枠を囲む
    for upper in (True, False):
        rows_boxes: dict[float, list] = {}
        for b in leaf_boxes:
            if b[5] == upper:
                rows_boxes.setdefault(b[2], []).append(b)
        for _yy, bs in rows_boxes.items():
            for lv in range(anc_levels):
                k = anc_levels - lv                       # 葉から外へ何段目か
                run: list = []
                for b in bs + [None]:
                    a = chains[b[0]][lv] if b is not None and len(chains[b[0]]) > lv + 1 else None
                    if run and (a is None or a != run[0][0]):
                        anc, items = run[0][0], [x[1] for x in run]
                        bx = items[0][1] - PAD_S * k
                        bw = items[-1][1] + items[-1][3] - items[0][1] + 2 * PAD_S * k
                        by = items[0][2] - (LBL if upper else PAD_S) * k
                        bh = BOX_H + (LBL + PAD_S) * k
                        anc_boxes.append((anc, lv, bx, by, bw, bh, upper))
                        run = []
                    if a is not None:
                        run.append((a, b))
    width = right + 30
    height = y - 20

    out: list[str] = []
    used: dict[str, set] = {"shape": set(), "link": set(), "zone": set(), "status": set(), "width": set()}
    used_tag = False
    seen_anc: set[str] = set()
    for anc, lv, bx, by, bw, bh, upper in sorted(anc_boxes, key=lambda b: b[1]):
        col = kcol.get(anc, neutral["frame"])
        cont = anc in seen_anc
        seen_anc.add(anc)
        out.append(f'<g class="region parent" data-region="{_e(anc)}"><rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                   f'rx="10" fill="none" stroke="{col}" stroke-width="1.2" stroke-dasharray="6 3"/>'
                   f'<text class="rl" x="{bx + 8:.1f}" y="{(by + 13) if upper else (by + bh - 5):.1f}" fill="{col}">'
                   f'{_e(rname.get(anc, anc))}{" (続き)" if cont else ""}</text></g>')
    for r, bx, by, bw, bh, upper, cont in leaf_boxes:
        out.append(f'<g class="region" data-region="{_e(r)}"><rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                   f'rx="8" fill="none" stroke="{rcol[r]}" stroke-width="1.6"/>'
                   f'<text class="rl" x="{bx + 8:.1f}" y="{(by + 14) if upper else (by + bh - 7):.1f}" fill="{rcol[r]}">'
                   f'{_e(rname.get(r, r) if anc_levels else w["regions"][r])}{" (続き)" if cont else ""}</text></g>')
    # 線路 (網とオーバーレイ)。組ごとに描き直す
    xe = width - 30
    tags: dict[str, list[tuple[str, _D]]] = {}         # 網 → [(オーバーレイの名前, 色)]
    for o in ovs:
        for c in o["colors"]:
            tags.setdefault(c["network"], []).append((o["name"], c))
    for si, (band_top, _bh, bus_y, ov_y) in enumerate(band):
        for n in nets:
            yy = bus_y[n]
            sk = "internet" if n == "internet" and "internet" in shapes else "carrier-network"
            used["shape"].add(sk)
            out.append(f'<g class="node bus" data-external="net:{_e(n)}" data-seg="{si}"><title>{_e(n)}</title>'
                       f'<path d="M{x0 - 40:.1f},{yy:.1f} H{xe:.1f}" stroke="{neutral["frame"]}" stroke-width="5" stroke-linecap="round"/>'
                       f'<g class="icon" stroke="{neutral["frame"]}" color="{neutral["frame"]}" fill="{neutral["fill"]}" stroke-width="1.8">{_icon(shapes[sk], x0 - 100, yy)}</g>'
                       f'<text class="bn" x="{x0 - 70:.1f}" y="{yy - 8:.1f}">{_e(_trim(n, 16))}</text></g>')
            tx = x0 - 140                              # SD-WAN の色は雲の下に並べる (拠点の線・網の名前と重ならない)
            for oname, c in tags.get(n) or []:
                tip = f"{oname} の色: {c['color']} (" + ("restrict: 同じ色の相手とだけトンネルを張る" if c["restrict"]
                                                        else "restrict なし: 違う色の相手ともトンネルを張る") + ")"
                tw = 5.8 * len(c["color"]) + 14
                out.append(f'<g class="color-tag" data-color="{_e(c["color"])}" data-network="{_e(n)}"><title>{_e(tip)}</title>'
                           f'<rect x="{tx:.1f}" y="{yy + 17:.1f}" width="{tw:.1f}" height="17" rx="3" fill="#fff" stroke="{ocol}" stroke-width="1.2"/>'
                           f'<text class="ct" x="{tx + 7:.1f}" y="{yy + 29.5:.1f}">{_e(c["color"])}</text></g>')
                tx += tw + 6
                used_tag = True
        for o in ovs:
            yy = ov_y[o["id"]]
            tip = f"{o['name']} ({o['type'] or 'overlay'}・{o['topology']}" + (f"・{' / '.join(o['underlay'])} の上" if o["underlay"] else "") + ")"
            out.append(f'<g class="node bus overlay" data-overlay="{_e(o["id"])}" data-seg="{si}"><title>{_e(tip)}</title>'
                       f'<path d="M{x0 - 40:.1f},{yy:.1f} H{xe:.1f}" stroke="{ocol}" stroke-width="3" stroke-dasharray="2 4" stroke-linecap="round"/>'
                       f'<rect x="{x0 - 146:.1f}" y="{yy - 10:.1f}" width="104" height="20" rx="10" fill="#fff" stroke="{ocol}" stroke-width="1.4"/>'
                       f'<text class="ot" x="{x0 - 94:.1f}" y="{yy + 4:.1f}" fill="{ocol}">{_e(OVERLAY_TYPE.get(o["type"], o["type"] or "overlay"))}</text>'
                       f'<text class="on" x="{x0 - 30:.1f}" y="{yy - 7:.1f}" fill="{ocol}">{_e(o["name"])}'
                       f'{_e(" (" + " / ".join(o["underlay"]) + " の上)" if o["underlay"] else "")}</text></g>')
    # 縦の線 (拠点 → 網・オーバーレイ)
    per: dict[str, list[tuple[str, _D]]] = {}
    for d in w["drops"]:
        per.setdefault(d["node"], []).append(("net", d))
    oidx = {o["id"]: i for i, o in enumerate(ovs)}
    for d in w["odrops"]:
        per.setdefault(d["node"], []).append(("ov", d))
    for nid, ds in per.items():
        if nid not in pos:
            continue
        ds.sort(key=lambda t: (nets.index(t[1]["network"]), t[1]["role"]) if t[0] == "net" else (len(nets) + oidx[t[1]["overlay"]], ""))
        cx, cy = pos[nid]
        up = up_of[nid]
        _bt, _bh, bus_y, ov_y = band[seg_of[nid]]
        for k, (kind0, d) in enumerate(ds):
            dx = (k - (len(ds) - 1) / 2) * 26
            x = cx + dx
            y1 = cy + (64 if up else -22)          # 上の拠点は名前の下から、下の拠点はアイコンの上から
            if kind0 == "ov":
                y2 = ov_y[d["overlay"]]
                used["link"].add("tunnel")
                hub = d["role"] == "hub"
                mark = (f'<path d="M{x:.1f},{y2 - 8:.1f} L{x + 8:.1f},{y2:.1f} L{x:.1f},{y2 + 8:.1f} L{x - 8:.1f},{y2:.1f} Z" fill="{ocol}"/>'
                        if hub else f'<circle cx="{x:.1f}" cy="{y2:.1f}" r="4" fill="{ocol}"/>')
                ov = next(o for o in ovs if o["id"] == d["overlay"])
                tip = f"{nodes[nid]['name']} — {ov['name']} ({d['role']}{('・' + str(d['count']) + ' 拠点') if d['count'] > 1 else ''})"
                if d["count"] == 1 and ov["edges"].get(d["sites"][0]):
                    tip += f": {ov['edges'][d['sites'][0]]}"
                out.append(f'<g class="link tunnel" data-overlay="{_e(d["overlay"])}" data-role="{_e(d["role"])}" data-from="{_e(nid)}">'
                           f'<title>{_e(tip)}</title><path d="M{x:.1f},{y1:.1f} V{y2:.1f}" fill="none" stroke="{ocol}" stroke-width="1.8" stroke-dasharray="2 3"/>'
                           f'{mark}</g>')
                continue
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
    # 拠点どうしの直の回線 (弧)。組をまたぐときは両端に相手の名前の付いた短い線
    for d in w["direct"]:
        a, b = w["owner"][d["a"]], w["owner"][d["b"]]
        if a not in pos or b not in pos:
            continue
        kind = f"wan-{d['role']}" if f"wan-{d['role']}" in links_n else "wan-primary"
        used["link"].add(kind)
        lw = _width(notation, d["mbps"])
        used["width"].add(lw)
        dash = ' stroke-dasharray="8 5"' if "dashed" in (links_n.get(kind) or {}).get("pattern", "") else ""
        attrs = f'class="link" data-link="{_e(d["id"])}" data-links="{_e(d["id"])}" data-kind="{kind}" data-from="{_e(a)},{_e(b)}"'
        tip = f'{_e(d["id"])}: {_e(d["a"])} — {_e(d["b"])} ({_e(d["service"])}・{_e(d["role"])}{("・" + _bw_text(d["mbps"])) if d["mbps"] else ""})'
        if seg_of[a] != seg_of[b]:
            for me, oth_site in ((a, d["b"]), (b, d["a"])):
                x1, y1 = pos[me]
                up = up_of[me]
                ya = y1 - 22 if up else y1 + 66
                yb = ya - 30 if up else ya + 30
                path = f"M{x1:.1f},{ya:.1f} V{yb:.1f} H{x1 + 40:.1f}"
                out.append(f'<g {attrs}><title>{tip}</title>'
                           f'<path d="{path}" fill="none" stroke="{neutral["line"]}" stroke-width="{lw + 4:.1f}"{dash}/>'
                           f'<path d="{path}" fill="none" stroke="#FFFFFF" stroke-width="{max(1.5, lw):.1f}"/>'
                           f'<text class="lid" x="{x1 + 44:.1f}" y="{yb + 4:.1f}">→ {_e(oth_site)} ({_e(d["service"])} {_e(_bw_text(d["mbps"]))})</text></g>')
            continue
        (x1, y1), (x2, y2) = pos[a], pos[b]
        band_top, bh, _by, _oy = band[seg_of[a]]
        up = up_of[a] and up_of[b]
        down = not up_of[a] and not up_of[b]
        if up or down:
            ya, yb = (y1 - 22, y2 - 22) if up else (y1 + 66, y2 + 66)
            my = (min(ya, yb) - 28 - abs(x2 - x1) / 10) if up else (max(ya, yb) + 28 + abs(x2 - x1) / 10)
            c1y = c2y = my
            lx, lyy = (x1 + x2) / 2, my + (4 if up else 10)
        else:                                  # 上と下の拠点: 線路の帯を斜めに横切る S 字
            ya, yb = (y1 + 64, y2 - 22) if up_of[a] else (y1 - 22, y2 + 64)
            c1y = c2y = band_top + bh / 2
            lx, lyy = (x1 + x2) / 2 + 8, band_top + bh / 2 - 6
        path = f"M{x1:.1f},{ya:.1f} C{x1:.1f},{c1y:.1f} {x2:.1f},{c2y:.1f} {x2:.1f},{yb:.1f}"
        out.append(f'<g {attrs}><title>{tip}</title>'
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
        if not agg:
            tip += "".join(f" / {o['edges'][nid]}" for o in ovs if o["edges"].get(nid))
        label1 = n["name"] if agg else nid
        label2 = n["type_name"] if agg else f"{n['name']}"
        out.append(f'<g class="node site" {attrs}><title>{_e(tip)}</title>'
                   f'<g class="icon" stroke="{rcol[n["region"]]}" fill="{neutral["fill"]}" stroke-width="1.8">{icon}</g>{badge}'
                   f'<text class="nl" x="{cx:.1f}" y="{cy + 34:.1f}">{_e(_trim(label1, 18))}</text>'
                   f'<text class="ns" x="{cx:.1f}" y="{cy + 47:.1f}">{_e(_trim(label2, 18))}</text>'
                   f'<text class="ns" x="{cx:.1f}" y="{cy + 60:.1f}">{_e(("" if agg or not n["type_name"] else n["type_name"] + "・") + "機器 " + str(n["devices"]))}</text></g>')
    if any(len(n["sites"]) > 1 for n in nodes.values()):
        warnings.append("同じ地域で同じ拠点の型・同じ回線の拠点をまとめた: "
                        + "、".join(f"{n['name']}" for n in nodes.values() if len(n["sites"]) > 1))

    extra = []
    if ovs:
        used["link"].discard("tunnel")
        extra = [(f'<path d="M-16,0 H16" stroke="{ocol}" stroke-width="1.8" stroke-dasharray="2 3"/>', "オーバーレイ (トンネル)"),
                 (f'<path d="M0,-7 L7,0 L0,7 L-7,0 Z" fill="{ocol}"/>', "オーバーレイの hub")]
    if used_tag:
        extra.append((f'<rect x="-14" y="-8" width="28" height="16" rx="3" fill="#fff" stroke="{ocol}" stroke-width="1.2"/>', "SD-WAN の色"))
    legend, lh = _legend(notation, used, {}, width, regions={rname.get(k, k): kcol[k] for k in keys}, extra=extra)
    style = (f"text{{font-family:{(notation.get('text') or {}).get('font', 'sans-serif')},'Noto Sans JP',sans-serif;"
             f"font-size:{FONT}px;fill:{neutral['text']}}}.nl,.ns,.bt{{text-anchor:middle}}.nl{{font-weight:bold}}"
             f".ns{{fill:#555}}.rl{{font-weight:bold}}.lid{{fill:#444;font-size:{FONT - 1}px}}"
             f".bn{{font-weight:bold}}.ot{{text-anchor:middle;font-weight:bold;font-size:{FONT - 1}px}}.on{{font-weight:bold;font-size:{FONT - 1}px;paint-order:stroke;stroke:#fff;stroke-width:4px}}.ct{{font-size:{FONT - 1}px}}.badge{{fill:#fff;stroke:{neutral['text']};stroke-width:1.2}}.bt{{font-weight:bold}}.site{{cursor:pointer}}")
    h = height + lh + 20
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" class="d2v-diagram d2v-wide" viewBox="0 0 {width:.0f} {h:.0f}" '
            f'width="{width:.0f}" height="{h:.0f}" data-notation-version="{_e(notation.get("version", ""))}" role="img" '
            f'aria-label="{_e(title or "広域の図")}"><style>{style}</style><rect width="{width:.0f}" height="{h:.0f}" fill="#FFFFFF"/>')
    if title:
        head += f'<text x="12" y="22" style="font-size:{FONT + 3}px;font-weight:bold">{_e(title)}</text>'
    return head + "".join(out) + f'<g transform="translate(0,{height:.1f})">{legend}</g></svg>', warnings, w
