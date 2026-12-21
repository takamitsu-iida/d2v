"""構想の図 (段 0。設計 4 章・4.1、表記の規約 views.concept)。ノードは拠点の型、線は型ごとの回線のつなぎ方。

- 型ごとに、その型の拠点の「つなぎ方」(ルータの台数と、回線の網・role の組み合わせ) を数え、最も多いものを
  その型の標準とする。標準と違う拠点は「型と違う拠点」として数え、注意に出す (設計 4.1 の 2)
- 配置は型紙: 網 (雲) を真ん中の段に、拠点どうしを直につなぐ回線を持つ型 (本社・DC) を上の段に、
  ほかの型を下の段に置く。型は重ねた箱 (規約 shapes.site-type の stacked) に ×N
- 型に data-site-type。使う側がクリックで広域の図の、その型の拠点を強調する
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from typing import Any

from d2v.diagram.semantics import NO_SITE, _nm, device_sites, natural_key
from d2v.diagram.svg import FONT, _bw_text, _e, _icon, _legend, _trim, _width

_D = dict[str, Any]
BOX_W = 210
GAP_X = 60
ROW_GAP = 150
NO_TYPE = "(型なし)"
SVC = {"ip-vpn": "IP-VPN", "internet": "インターネット", "wide-area-ethernet": "広域イーサネット", "mobile": "モバイル",
       "dark-fiber": "ダークファイバ"}


def concept_graph(model: _D) -> _D:
    """型ごとの拠点・標準のつなぎ方・型と違う拠点・型の間の直の回線。"""
    nm = _nm(model)
    sd = nm.get("sites") or {}
    types = OrderedDict((str(t["type-id"]), t) for t in sd.get("site-type") or [] if t.get("type-id"))
    sites = [s for s in sd.get("site") or [] if s.get("site-id")]
    dsite, _g = device_sites(model)
    devs = {str(d["device-id"]): d for d in (nm.get("physical-layer") or {}).get("device") or [] if d.get("device-id")}
    routers: Counter = Counter()
    switches: Counter = Counter()
    for did, s in dsite.items():
        t = str((devs.get(did) or {}).get("device-type") or "")
        if s != NO_SITE:
            (routers if t == "router" else switches if t == "switch" else Counter())[s] += 1
    circ: dict[str, list[tuple[str, str, str]]] = {}
    direct: list[tuple[str, str, _D]] = []
    for c in sd.get("circuit") or []:
        eps = [e for e in c.get("endpoint") or [] if isinstance(e, dict) and e.get("site-id")]
        role = str(c.get("role") or "primary")
        svc = str(c.get("service-type") or "")
        if c.get("network"):
            for e in eps:
                k = (str(c["network"]), role, svc)
                circ.setdefault(str(e["site-id"]), []).append(k)
        elif len(eps) >= 2:
            direct.append((str(eps[0]["site-id"]), str(eps[1]["site-id"]), c))
    ovname: dict[str, str] = {}
    ovs: dict[str, list[tuple[str, str]]] = {}          # 拠点 → [(オーバーレイ, 役割)]
    for o in sd.get("overlay") or []:
        if not o.get("overlay-id"):
            continue
        oid = str(o["overlay-id"])
        ovname[oid] = str(o.get("name") or oid)
        topo = str(o.get("topology") or "hub-and-spoke")
        for m in o.get("member") or []:
            if isinstance(m, dict) and m.get("site-id"):
                ovs.setdefault(str(m["site-id"]), []).append(
                    (oid, str(m.get("role") or ("spoke" if topo == "hub-and-spoke" else "peer"))))
    stype = {str(s["site-id"]): (str(s.get("site-type") or "") if str(s.get("site-type") or "") in types else NO_TYPE)
             for s in sites}

    def pattern(sid: str) -> tuple:
        # サービスは見ない (予備がインターネットかモバイルかは同じつなぎ方として数える)
        # オーバーレイ (と役割) もつなぎ方に入れる (SD-WAN に入っていない拠点は型と違う)
        return (routers[sid], tuple(sorted((n, r) for n, r, _s in circ.get(sid, []))), tuple(sorted(ovs.get(sid, []))))

    out: OrderedDict[str, _D] = OrderedDict()
    for tid in list(types) + [NO_TYPE]:
        ss = [s for s, t in stype.items() if t == tid]
        if not ss:
            continue
        pats = Counter(pattern(s) for s in ss)
        std, _n = sorted(pats.items(), key=lambda kv: (-kv[1], str(kv[0])))[0]
        off = [s for s in ss if pattern(s) != std]
        links: OrderedDict[tuple[str, str], _D] = OrderedDict()
        for s in ss:
            if pattern(s) != std:
                continue
            for n, r, svc in circ.get(s, []):
                e = links.setdefault((n, r), {"network": n, "role": r, "services": [], "mbps": []})
                if svc not in e["services"]:
                    e["services"].append(svc)
        t = types.get(tid) or {}
        out[tid] = {"id": tid, "name": str(t.get("name") or tid), "description": str(t.get("description") or ""),
                    "sites": ss, "off": off, "routers": std[0],
                    "switches": round(sum(switches[s] for s in ss) / len(ss)) if ss else 0,
                    "links": list(links.values()),
                    "overlays": [{"id": o, "name": ovname.get(o, o), "role": r} for o, r in std[2]]}
    # 型ごとの帯域 (標準のつなぎ方の拠点の、その網・role の回線の帯域の範囲)
    for tid, t in out.items():
        for lk in t["links"]:
            vals = sorted({int(c.get("bandwidth-mbps") or 0) for c in sd.get("circuit") or [] if c.get("network") == lk["network"]
                           and str(c.get("role") or "primary") == lk["role"]
                           and any(str(e.get("site-id")) in t["sites"] and str(e.get("site-id")) not in t["off"]
                                   for e in c.get("endpoint") or [] if isinstance(e, dict))} - {0})
            lk["mbps"] = vals
    dlinks: OrderedDict[tuple[str, str, str], _D] = OrderedDict()
    for a, b, c in direct:
        ta, tb = stype.get(a), stype.get(b)
        if ta is None or tb is None:
            continue
        key = (*sorted((ta, tb)), str(c.get("role") or "primary"))
        e = dlinks.setdefault(key, {"a": key[0], "b": key[1], "role": key[2], "services": [], "count": 0, "ids": []})
        svc = str(c.get("service-type") or "")
        if svc not in e["services"]:
            e["services"].append(svc)
        e["count"] += 1
        e["ids"].append(str(c.get("circuit-id")))
    nets = Counter(lk["network"] for t in out.values() for lk in t["links"])
    return {"types": out, "direct": list(dlinks.values()),
            "networks": sorted(nets, key=lambda n: (-nets[n], natural_key(n)))}


def render_concept(model: _D, notation: _D, *, title: str = "") -> tuple[str, list[str], _D]:
    cg = concept_graph(model)
    types, nets = cg["types"], cg["networks"]
    pal, shapes, links_n = notation["palettes"], notation["shapes"], notation["links"]
    neutral, marks = pal["neutral"], notation.get("status-marks") or {}
    warnings: list[str] = []
    in_direct = {x for d in cg["direct"] for x in (d["a"], d["b"])}
    top = [t for t in types if t in in_direct]
    bottom = [t for t in types if t not in in_direct]
    if not top:                                  # 直の回線が無ければ、拠点の少ない型を上に
        k = max(1, len(bottom) // 2)
        top, bottom = bottom[:k], bottom[k:]
    cat = pal["categorical"]
    tcol = {t: (cat[i] if i < len(cat) else pal["overflow"]) for i, t in enumerate(types)}

    box_h = 30 + 16 * (1 + max((len(t["links"]) + len(t["overlays"]) + bool(t["description"]) + bool(t["off"])
                                for t in types.values()), default=0))
    ncols = max(len(top), len(bottom), len(nets), 1)
    width = 60 + ncols * (BOX_W + GAP_X)
    y_top, y_net = 70, 70 + box_h + ROW_GAP
    y_bot = y_net + ROW_GAP
    def row(ids: list[str], y: float) -> dict[str, tuple[float, float]]:
        span = len(ids) * (BOX_W + GAP_X) - GAP_X
        x0 = (width - span) / 2
        return {t: (x0 + i * (BOX_W + GAP_X), y) for i, t in enumerate(ids)}
    box = {**row(top, y_top), **row(bottom, y_bot)}
    def mean_x(n: str) -> float:      # 網は、つながる型の箱の真ん中の平均の順に (線の交差を減らす)
        xs = [box[t][0] for t in box for lk in types[t]["links"] if lk["network"] == n]
        return sum(xs) / len(xs) if xs else 0.0
    nets = sorted(nets, key=lambda n: (mean_x(n), natural_key(n)))
    nspan = len(nets) * (BOX_W + GAP_X) - GAP_X
    npos = {n: ((width - nspan) / 2 + i * (BOX_W + GAP_X) + BOX_W / 2, y_net) for i, n in enumerate(nets)}
    height = (y_bot + box_h + 40) if bottom else (y_net + 60)

    out: list[str] = []
    used: dict[str, set] = {"shape": {"site-type"}, "link": set(), "zone": set(), "status": set(), "width": set()}
    # 型 → 網
    for t, (bx, by) in box.items():
        lks = types[t]["links"]
        up = by < y_net
        for k, lk in enumerate(lks):
            nx, ny = npos[lk["network"]]
            sx = bx + BOX_W / 2 + (k - (len(lks) - 1) / 2) * 26
            sy = by + box_h if up else by
            ey = ny - 22 if up else ny + 22
            kind = f"wan-{lk['role']}" if f"wan-{lk['role']}" in links_n else "wan-primary"
            used["link"].add(kind)
            lw = _width(notation, lk["mbps"][-1] if lk["mbps"] else None)
            used["width"].add(lw)
            pat = (links_n.get(kind) or {}).get("pattern", "solid")
            dash = ' stroke-dasharray="8 5"' if "dashed" in pat else ""
            d = f"M{sx:.1f},{sy:.1f} L{nx + (k - (len(lks) - 1) / 2) * 8:.1f},{ey:.1f}"
            svc = "/".join(SVC.get(s, s) for s in lk["services"])
            bwt = (_bw_text(lk["mbps"][0]) + ("–" + _bw_text(lk["mbps"][-1]) if len(lk["mbps"]) > 1 else "")) if lk["mbps"] else ""
            out.append(f'<g class="link" data-kind="{kind}"><title>{_e(types[t]["name"])} — {_e(lk["network"])}: {_e(svc)} '
                       f'{_e(lk["role"])} {_e(bwt)}</title>'
                       f'<path d="{d}" fill="none" stroke="{neutral["line"]}" stroke-width="{lw + 4:.1f}"{dash}/>'
                       f'<path d="{d}" fill="none" stroke="#FFFFFF" stroke-width="{max(1.5, lw):.1f}"/></g>')
    # 型どうしの直の回線
    for d in cg["direct"]:
        if d["a"] not in box or d["b"] not in box:
            continue
        (ax, ay), (bx2, by2) = box[d["a"]], box[d["b"]]
        kind = f"wan-{d['role']}" if f"wan-{d['role']}" in links_n else "wan-primary"
        used["link"].add(kind)
        dash = ' stroke-dasharray="8 5"' if "dashed" in (links_n.get(kind) or {}).get("pattern", "") else ""
        svc = "/".join(SVC.get(s, s) for s in d["services"])
        if d["a"] == d["b"]:                         # 同じ型どうし (DC1 と DC2): 箱の上の小さな輪
            x, y = ax + BOX_W - 30, ay
            p = f"M{x - 24:.1f},{y:.1f} C{x - 24:.1f},{y - 44:.1f} {x + 24:.1f},{y - 44:.1f} {x + 24:.1f},{y:.1f}"
            lx, ly = x, y - 40
        else:
            x1, x2 = ax + BOX_W / 2, bx2 + BOX_W / 2
            p = f"M{x1:.1f},{ay:.1f} C{x1:.1f},{ay - 50:.1f} {x2:.1f},{by2 - 50:.1f} {x2:.1f},{by2:.1f}"
            lx, ly = (x1 + x2) / 2, min(ay, by2) - 40
        out.append(f'<g class="link" data-kind="{kind}"><title>{_e(", ".join(d["ids"]))}</title>'
                   f'<path d="{p}" fill="none" stroke="{neutral["line"]}" stroke-width="5"{dash}/>'
                   f'<path d="{p}" fill="none" stroke="#FFFFFF" stroke-width="1.5"/>'
                   f'<text class="lid" x="{lx:.1f}" y="{ly:.1f}" style="text-anchor:middle">{_e(svc)}'
                   f'{" ×" + str(d["count"]) if d["count"] > 1 else ""}</text></g>')
    # 網
    for n, (nx, ny) in npos.items():
        sk = "internet" if n == "internet" and "internet" in shapes else "carrier-network"
        used["shape"].add(sk)
        out.append(f'<g class="node" data-external="net:{_e(n)}"><title>{_e(n)}</title>'
                   f'<g class="icon" stroke="{neutral["frame"]}" color="{neutral["frame"]}" fill="{neutral["fill"]}" stroke-width="1.8" '
                   f'transform="translate({nx:.1f},{ny:.1f}) scale(1.4) translate({-nx:.1f},{-ny:.1f})">{_icon(shapes[sk], nx, ny)}</g>'
                   f'<text class="nl" x="{nx:.1f}" y="{ny + 40:.1f}">{_e(n)}</text></g>')
    # 型 (重ねた箱)
    for t, (bx, by) in box.items():
        x = types[t]
        col = tcol[t]
        off = x["off"]
        if off:
            used["status"].add("warn")
            warnings.append(f"拠点の型 {x['name']} と違うつなぎ方の拠点 {len(off)}: {', '.join(off[:10])}{' …' if len(off) > 10 else ''}")
        comp = "・".join(v for v in (f"ルータ {x['routers']}" if x["routers"] else "", f"スイッチ {x['switches']}" if x["switches"] else "") if v)
        stack = "".join(f'<rect x="{bx + k * 5:.1f}" y="{by - k * 5:.1f}" width="{BOX_W}" height="{box_h}" rx="6" '
                        f'fill="#FFFFFF" stroke="{col}" stroke-width="1.6"/>' for k in ((2, 1) if len(x["sites"]) > 1 else ()))
        badge = (f'<circle class="badge" cx="{bx + BOX_W - 8:.1f}" cy="{by + 8:.1f}" r="8"/>'
                 f'<text class="bt" x="{bx + BOX_W - 8:.1f}" y="{by + 12:.1f}">{_e((marks.get("warn") or {}).get("badge", "!"))}</text>') if off else ""
        rows = [(f"{_trim(x['name'], 14)} ×{len(x['sites'])}", "tn"), (comp, "ts")]
        for lk in x["links"]:                    # 標準のつなぎ方 (回線の線には文字を書かず、箱の中に書く)
            svc = "/".join(SVC.get(v, v) for v in lk["services"])
            bwt = (_bw_text(lk["mbps"][0]) + ("–" + _bw_text(lk["mbps"][-1]) if len(lk["mbps"]) > 1 else "")) if lk["mbps"] else ""
            rows.append((f"{'主' if lk['role'] == 'primary' else '予備' if lk['role'] == 'backup' else lk['role']} "
                         f"{svc} {bwt} → {lk['network']}", "ts"))
        for o in x["overlays"]:                  # 標準で参加するオーバーレイ
            rows.append((f"{o['name']} の {o['role']}", "ts ovt"))
        if x["description"]:
            rows.append((_trim(x["description"], 24), "ts td"))
        if off:
            rows.append((f"型と違う拠点 {len(off)}", "ts warnt"))
        lines = [f'<text class="{c}" x="{bx + 12:.1f}" y="{by + 22 + i * 16 + (2 if i else 0):.1f}"'
                 + (f' fill="{col}"' if c == "tn" else "") + f'>{_e(_trim(tx, 28))}</text>' for i, (tx, c) in enumerate(rows)]
        tip = f"{x['name']} ×{len(x['sites'])}: {', '.join(x['sites'][:20])}{' …' if len(x['sites']) > 20 else ''}" + \
              (f"\n{x['description']}" if x["description"] else "") + (f"\n型と違う拠点: {', '.join(off[:20])}" if off else "")
        out.append(f'<g class="node stype" data-site-type="{_e(t)}" data-sites="{_e(",".join(x["sites"]))}" '
                   f'data-off="{_e(",".join(off))}"><title>{_e(tip)}</title>{stack}'
                   f'<rect x="{bx:.1f}" y="{by:.1f}" width="{BOX_W}" height="{box_h}" rx="6" fill="#FFFFFF" stroke="{col}" stroke-width="2"/>'
                   + "".join(lines) + badge + "</g>")

    legend, lh = _legend(notation, used, {}, width)
    style = (f"text{{font-family:{(notation.get('text') or {}).get('font', 'sans-serif')},'Noto Sans JP',sans-serif;"
             f"font-size:{FONT}px;fill:{neutral['text']}}}.nl,.bt{{text-anchor:middle}}.nl{{font-weight:bold}}"
             f".tn{{font-weight:bold;font-size:{FONT + 2}px}}.ts{{fill:#444}}.td{{fill:#777}}.warnt{{fill:#b35900;font-weight:bold}}"
             f".ovt{{fill:{(pal.get('layer') or {}).get('overlay', '#CC79A7')}}}"
             f".lid{{fill:#444;font-size:{FONT - 1}px}}.badge{{fill:#fff;stroke:{neutral['text']};stroke-width:1.2}}"
             f".bt{{font-weight:bold}}.stype{{cursor:pointer}}")
    h = height + lh + 20
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" class="d2v-diagram d2v-concept" viewBox="0 0 {width:.0f} {h:.0f}" '
            f'width="{width:.0f}" height="{h:.0f}" data-notation-version="{_e(notation.get("version", ""))}" role="img" '
            f'aria-label="{_e(title or "構想の図")}"><style>{style}</style><rect width="{width:.0f}" height="{h:.0f}" fill="#FFFFFF"/>')
    if title:
        head += f'<text x="12" y="22" style="font-size:{FONT + 3}px;font-weight:bold">{_e(title)}</text>'
    return head + "".join(out) + f'<g transform="translate(0,{height:.1f})">{legend}</g></svg>', warnings, cg
