"""合成の大規模な企業網のモデル (段階 5 の物差し。乱数を使わず、同じ引数なら同じモデル)。

    python -m d2v.diagram.synth 300 > /tmp/wide300.yaml

- 地域: 東日本 (北海道・東北・関東・甲信越)・西日本 (中部・関西・中国四国・九州)
- 拠点の型: 本社 1・データセンター 2・大規模拠点 (n の 4%)・小規模拠点 (残り)
- 回線: 本社と DC は IP-VPN とインターネット、本社と DC1・DC1 と DC2 は広域イーサネットの直結。
  大規模拠点は IP-VPN (主) とインターネット (予備) を別のルータに。小規模拠点は IP-VPN (主) と、
  5 つに 1 つはモバイル、ほかはインターネットの予備を 1 台のルータに (番号が 97 の倍数の拠点は予備が無い: 型と違う拠点)
- 機器: 拠点ごとにルータ (1〜2 台) とスイッチ 1 台 (本社・DC はコア 2 台)。物理の接続つき
- オーバーレイ: SD-WAN (DC1・DC2 が hub、大規模拠点が spoke。IP-VPN とインターネットの上) と、
  インターネット VPN の予備 (本社が hub、予備の回線のある小規模拠点が spoke。IPsec)
- detail="prefecture": 地域の下に 47 の都道府県を置き、拠点を都道府県に配る (地域が 3 段・葉が 47。
  入れ子の枠と折り返しの物差し)

    python -m d2v.diagram.synth 300 prefecture > /tmp/wide300p.yaml
"""

from __future__ import annotations

import sys
from typing import Any

REGIONS = [("east-japan", "東日本", None), ("hokkaido", "北海道", "east-japan"), ("tohoku", "東北", "east-japan"),
           ("kanto", "関東", "east-japan"), ("koshinetsu", "甲信越", "east-japan"),
           ("west-japan", "西日本", None), ("chubu", "中部", "west-japan"), ("kansai", "関西", "west-japan"),
           ("chugoku-shikoku", "中国四国", "west-japan"), ("kyushu", "九州", "west-japan")]
LEAVES = [r[0] for r in REGIONS if r[2]]
WEIGHT = {"hokkaido": 1, "tohoku": 2, "kanto": 6, "koshinetsu": 1, "chubu": 3, "kansai": 4, "chugoku-shikoku": 2, "kyushu": 2}
# 都道府県 (ID・名前・地域・重み)
PREFS = [("hokkaido-p", "北海道", "hokkaido", 4),
         ("aomori", "青森", "tohoku", 1), ("iwate", "岩手", "tohoku", 1), ("miyagi", "宮城", "tohoku", 2),
         ("akita", "秋田", "tohoku", 1), ("yamagata", "山形", "tohoku", 1), ("fukushima", "福島", "tohoku", 1),
         ("ibaraki", "茨城", "kanto", 2), ("tochigi", "栃木", "kanto", 1), ("gunma", "群馬", "kanto", 1),
         ("saitama", "埼玉", "kanto", 4), ("chiba", "千葉", "kanto", 3), ("tokyo", "東京", "kanto", 10),
         ("kanagawa", "神奈川", "kanto", 6),
         ("niigata", "新潟", "koshinetsu", 2), ("yamanashi", "山梨", "koshinetsu", 1), ("nagano", "長野", "koshinetsu", 1),
         ("toyama", "富山", "chubu", 1), ("ishikawa", "石川", "chubu", 1), ("fukui", "福井", "chubu", 1),
         ("gifu", "岐阜", "chubu", 1), ("shizuoka", "静岡", "chubu", 2), ("aichi", "愛知", "chubu", 5),
         ("mie", "三重", "chubu", 1),
         ("shiga", "滋賀", "kansai", 1), ("kyoto", "京都", "kansai", 2), ("osaka", "大阪", "kansai", 6),
         ("hyogo", "兵庫", "kansai", 3), ("nara", "奈良", "kansai", 1), ("wakayama", "和歌山", "kansai", 1),
         ("tottori", "鳥取", "chugoku-shikoku", 1), ("shimane", "島根", "chugoku-shikoku", 1),
         ("okayama", "岡山", "chugoku-shikoku", 1), ("hiroshima", "広島", "chugoku-shikoku", 2),
         ("yamaguchi", "山口", "chugoku-shikoku", 1), ("tokushima", "徳島", "chugoku-shikoku", 1),
         ("kagawa", "香川", "chugoku-shikoku", 1), ("ehime", "愛媛", "chugoku-shikoku", 1), ("kochi", "高知", "chugoku-shikoku", 1),
         ("fukuoka", "福岡", "kyushu", 4), ("saga", "佐賀", "kyushu", 1), ("nagasaki", "長崎", "kyushu", 1),
         ("kumamoto", "熊本", "kyushu", 1), ("oita", "大分", "kyushu", 1), ("miyazaki", "宮崎", "kyushu", 1),
         ("kagoshima", "鹿児島", "kyushu", 1), ("okinawa", "沖縄", "kyushu", 1)]


def enterprise(n_sites: int = 300, detail: str = "region") -> dict[str, Any]:
    n_sites = max(5, n_sites)
    pref = detail == "prefecture"
    n_large = max(1, n_sites * 4 // 100)
    sites: list[dict] = [{"site-id": "HQ", "name": "本社", "site-type": "headquarters", "region": "tokyo" if pref else "kanto"},
                         {"site-id": "DC1", "name": "第 1 データセンター", "site-type": "datacenter", "region": "saitama" if pref else "kanto"},
                         {"site-id": "DC2", "name": "第 2 データセンター", "site-type": "datacenter", "region": "osaka" if pref else "kansai"}]
    # 拠点を地域の重みの順に配る (決定論: 重みの累積で割り当てる)
    rest = n_sites - 3
    total = sum(WEIGHT.values())
    seq = ([p for p, _n, _r, w in PREFS for _ in range(w)] if pref else [r for r in LEAVES for _ in range(WEIGHT[r])])
    for i in range(rest):
        reg = seq[(i * len(seq)) // rest] if rest else "kanto"
        large = i % max(1, rest // n_large) == 0 and sum(1 for s in sites if s["site-type"] == "branch-large") < n_large
        sid = f"{'L' if large else 'S'}{i + 1:04d}"
        sites.append({"site-id": sid, "name": f"{'支店' if large else '営業所'} {i + 1}",
                      "site-type": "branch-large" if large else "branch-small", "region": reg})
    del total
    devices, conns, circuits = [], [], []
    sdwan, ipsec = [], []
    ifs: dict[str, list[str]] = {}       # 機器のインタフェース (接続と回線で使うもの。validate_yang の leafref)

    def dev(did: str, typ: str, role: str, site: str) -> None:
        devices.append({"device-id": did, "device-type": typ, "role": role, "location": {"site-id": site}})
        ifs.setdefault(did, [])

    def use(d: str, i: str) -> None:
        if i not in ifs.setdefault(d, []):
            ifs[d].append(i)

    def conn(a: str, ai: str, b: str, bi: str) -> None:
        use(a, ai)
        use(b, bi)
        conns.append({"connection-id": f"{a}--{b}", "endpoint": [{"device-id": a, "interface-id": ai},
                                                                  {"device-id": b, "interface-id": bi}]})

    def circ(cid: str, svc: str, net: str | None, mbps: int, role: str, *eps: tuple[str, str, str]) -> None:
        c = {"circuit-id": cid, "carrier": "Carrier-A" if svc != "mobile" else "Carrier-C", "service-type": svc,
             "bandwidth-mbps": mbps, "role": role,
             "endpoint": [{"site-id": s, "device-id": d, "interface-id": i} for s, d, i in eps]}
        for _s, d, i in eps:
            use(d, i)
        if net:
            c["network"] = net
        circuits.append(c)

    for s in sites:
        sid, st = s["site-id"], s["site-type"]
        k = sid.lower()
        if st in ("headquarters", "datacenter"):
            for j in (1, 2):
                dev(f"{k}-rt-0{j}", "router", "border", sid)
                dev(f"{k}-core-0{j}", "switch", "core", sid)
                conn(f"{k}-rt-0{j}", "GigabitEthernet0/0/2", f"{k}-core-0{j}", "TenGigabitEthernet1/1/1")
            conn(f"{k}-core-01", "TenGigabitEthernet1/1/2", f"{k}-core-02", "TenGigabitEthernet1/1/2")
            circ(f"vpn-{k}", "ip-vpn", "ipvpn-a", 1000, "primary", (sid, f"{k}-rt-01", "GigabitEthernet0/0/0"))
            circ(f"inet-{k}", "internet", "internet", 1000, "backup", (sid, f"{k}-rt-02", "GigabitEthernet0/0/0"))
        elif st == "branch-large":
            for j in (1, 2):
                dev(f"{k}-rt-0{j}", "router", "border", sid)
                conn(f"{k}-rt-0{j}", "GigabitEthernet0/0/2", f"{k}-sw-01", f"GigabitEthernet1/0/{j}")
            dev(f"{k}-sw-01", "switch", "access", sid)
            circ(f"vpn-{k}", "ip-vpn", "ipvpn-a", 200, "primary", (sid, f"{k}-rt-01", "GigabitEthernet0/0/0"))
            circ(f"inet-{k}", "internet", "internet", 200, "backup", (sid, f"{k}-rt-02", "GigabitEthernet0/0/0"))
            sdwan.append({"site-id": sid})
        else:
            dev(f"{k}-rt-01", "router", "border", sid)
            dev(f"{k}-sw-01", "switch", "access", sid)
            conn(f"{k}-rt-01", "GigabitEthernet0/0/2", f"{k}-sw-01", "GigabitEthernet1/0/1")
            circ(f"vpn-{k}", "ip-vpn", "ipvpn-a", 100, "primary", (sid, f"{k}-rt-01", "GigabitEthernet0/0/0"))
            if int(sid[1:]) % 97 == 0:          # 型と違う拠点 (予備の回線が無い。構想の図の物差し)
                continue
            mobile = int(sid[1:]) % 5 == 0
            circ(f"bk-{k}", "mobile" if mobile else "internet", "internet", 50 if mobile else 100, "backup",
                 (sid, f"{k}-rt-01", "GigabitEthernet0/0/1"))
            ipsec.append({"site-id": sid})
    circ("p2p-hq-dc1", "wide-area-ethernet", None, 10000, "primary",
         ("HQ", "hq-rt-01", "GigabitEthernet0/0/1"), ("DC1", "dc1-rt-01", "GigabitEthernet0/0/1"))
    circ("p2p-dc1-dc2", "wide-area-ethernet", None, 10000, "backup",
         ("DC1", "dc1-rt-02", "GigabitEthernet0/0/1"), ("DC2", "dc2-rt-02", "GigabitEthernet0/0/1"))
    for d in devices:
        d["interface"] = [{"interface-id": i} for i in ifs.get(d["device-id"], [])]
    regions = [{"region-id": r, "name": n, **({"parent": p} if p else {})} for r, n, p in REGIONS]
    if pref:
        regions += [{"region-id": p, "name": n, "parent": r} for p, n, r, _w in PREFS]
    overlays = [{"overlay-id": "sdwan", "name": "SD-WAN", "type": "sd-wan", "topology": "hub-and-spoke",
                 "underlay": ["ipvpn-a", "internet"],
                 "member": [{"site-id": "DC1", "role": "hub"}, {"site-id": "DC2", "role": "hub"}] + sdwan},
                {"overlay-id": "inet-vpn", "name": "インターネット VPN (予備)", "type": "ipsec", "topology": "hub-and-spoke",
                 "underlay": ["internet"], "member": [{"site-id": "HQ", "role": "hub"}] + ipsec}]
    return {"network-model": {
        "sites": {"region": regions,
                  "site-type": [{"type-id": "headquarters", "name": "本社"}, {"type-id": "datacenter", "name": "データセンター"},
                                {"type-id": "branch-large", "name": "大規模拠点"}, {"type-id": "branch-small", "name": "小規模拠点"}],
                  "site": sites, "circuit": circuits, "overlay": overlays},
        "physical-layer": {"device": devices, "physical-connection": conns}}}


if __name__ == "__main__":
    import yaml
    yaml.safe_dump(enterprise(int(sys.argv[1]) if len(sys.argv) > 1 else 300, sys.argv[2] if len(sys.argv) > 2 else "region"),
                   sys.stdout, allow_unicode=True, sort_keys=False)
