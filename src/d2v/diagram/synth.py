"""合成の大規模な企業網のモデル (段階 5 の物差し。乱数を使わず、同じ引数なら同じモデル)。

    python -m d2v.diagram.synth 300 > /tmp/wide300.yaml

- 地域: 東日本 (北海道・東北・関東・甲信越)・西日本 (中部・関西・中国四国・九州)
- 拠点の型: 本社 1・データセンター 2・大規模拠点 (n の 4%)・小規模拠点 (残り)
- 回線: 本社と DC は IP-VPN とインターネット、本社と DC1・DC1 と DC2 は広域イーサネットの直結。
  大規模拠点は IP-VPN (主) とインターネット (予備) を別のルータに。小規模拠点は IP-VPN (主) と、
  5 つに 1 つはモバイル、ほかはインターネットの予備を 1 台のルータに (番号が 97 の倍数の拠点は予備が無い: 型と違う拠点)
- 機器: 拠点ごとにルータ (1〜2 台) とスイッチ 1 台 (本社・DC はコア 2 台)。物理の接続つき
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


def enterprise(n_sites: int = 300) -> dict[str, Any]:
    n_sites = max(5, n_sites)
    n_large = max(1, n_sites * 4 // 100)
    sites: list[dict] = [{"site-id": "HQ", "name": "本社", "site-type": "headquarters", "region": "kanto"},
                         {"site-id": "DC1", "name": "第 1 データセンター", "site-type": "datacenter", "region": "kanto"},
                         {"site-id": "DC2", "name": "第 2 データセンター", "site-type": "datacenter", "region": "kansai"}]
    # 拠点を地域の重みの順に配る (決定論: 重みの累積で割り当てる)
    rest = n_sites - 3
    total = sum(WEIGHT.values())
    seq = [r for r in LEAVES for _ in range(WEIGHT[r])]
    for i in range(rest):
        reg = seq[(i * len(seq)) // rest] if rest else "kanto"
        large = i % max(1, rest // n_large) == 0 and sum(1 for s in sites if s["site-type"] == "branch-large") < n_large
        sid = f"{'L' if large else 'S'}{i + 1:04d}"
        sites.append({"site-id": sid, "name": f"{'支店' if large else '営業所'} {i + 1}",
                      "site-type": "branch-large" if large else "branch-small", "region": reg})
    del total
    devices, conns, circuits = [], [], []

    def dev(did: str, typ: str, role: str, site: str) -> None:
        devices.append({"device-id": did, "device-type": typ, "role": role, "location": {"site-id": site}})

    def conn(a: str, ai: str, b: str, bi: str) -> None:
        conns.append({"connection-id": f"{a}--{b}", "endpoint": [{"device-id": a, "interface-id": ai},
                                                                  {"device-id": b, "interface-id": bi}]})

    def circ(cid: str, svc: str, net: str | None, mbps: int, role: str, *eps: tuple[str, str, str]) -> None:
        c = {"circuit-id": cid, "carrier": "Carrier-A" if svc != "mobile" else "Carrier-C", "service-type": svc,
             "bandwidth-mbps": mbps, "role": role,
             "endpoint": [{"site-id": s, "device-id": d, "interface-id": i} for s, d, i in eps]}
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
    circ("p2p-hq-dc1", "wide-area-ethernet", None, 10000, "primary",
         ("HQ", "hq-rt-01", "GigabitEthernet0/0/1"), ("DC1", "dc1-rt-01", "GigabitEthernet0/0/1"))
    circ("p2p-dc1-dc2", "wide-area-ethernet", None, 10000, "backup",
         ("DC1", "dc1-rt-02", "GigabitEthernet0/0/1"), ("DC2", "dc2-rt-02", "GigabitEthernet0/0/1"))
    return {"network-model": {
        "sites": {"region": [{"region-id": r, "name": n, **({"parent": p} if p else {})} for r, n, p in REGIONS],
                  "site-type": [{"type-id": "headquarters", "name": "本社"}, {"type-id": "datacenter", "name": "データセンター"},
                                {"type-id": "branch-large", "name": "大規模拠点"}, {"type-id": "branch-small", "name": "小規模拠点"}],
                  "site": sites, "circuit": circuits},
        "physical-layer": {"device": devices, "physical-connection": conns}}}


if __name__ == "__main__":
    import yaml
    yaml.safe_dump(enterprise(int(sys.argv[1]) if len(sys.argv) > 1 else 300), sys.stdout, allow_unicode=True, sort_keys=False)
