"""インタフェース名の書き方 (短い名前・辺ごとの共通の頭・チップの大きさ)。配置 (ortho) と描画 (svg) の両方が使う。"""

from __future__ import annotations

import re

CHIP_H = 14.0         # チップの高さ
CHIP_CHAR = 6.2       # 文字 1 つの幅の見込み (11 px の字)
CHIP_GAP = 6.0        # 隣のチップとの隙間
PITCH_MIN = 20.0      # 線の出口の間隔の下限

_ABBR = [(r"^TwentyFiveGigE", "Twe"), (r"^HundredGigE", "Hu"), (r"^FortyGigabitEthernet", "Fo"),
         (r"^TenGigabitEthernet", "Te"), (r"^GigabitEthernet", "Gi"), (r"^FastEthernet", "Fa"),
         (r"^Ethernet", "Eth"), (r"^Port-channel", "Po"), (r"^Management", "Mgmt")]


def short_if(name: str) -> str:
    for pat, rep in _ABBR:
        name = re.sub(pat, rep, name)
    return name


def common_prefix(names: list[str]) -> str:
    """1 つの辺のインタフェース名に共通する頭 (Gi1/0/ など)。区切りの記号か、英字と数字の境目で切る。"""
    names = sorted(set(names))
    if len(names) < 2:
        return ""
    p = names[0]
    for n in names[1:]:
        while not n.startswith(p):
            p = p[:-1]
    while p and not (not p[-1].isalnum() or (p[-1].isalpha() and all(n[len(p):][:1].isdigit() for n in names))):
        p = p[:-1]
    return p if len(p) >= 2 and all(len(n) > len(p) for n in names) else ""


def chip_width(text: str) -> float:
    return max(CHIP_H, len(text) * CHIP_CHAR + 6)


def side_layout(names: list[str]) -> tuple[str, float, float]:
    """1 つの辺に並ぶインタフェース名 (もとの名前) から、(共通の頭, 出口の間隔, その辺に要る幅)。
    間隔は辺の中で一定: 最も広いチップが隣と重ならない幅。"""
    short = [short_if(n) for n in names if n]
    pre = common_prefix(short)
    widest = max((chip_width(s[len(pre):]) for s in short), default=CHIP_H)
    pitch = max(PITCH_MIN, widest + CHIP_GAP)
    need = pitch * (len(names) - 1) + widest + 2 * (len(pre) * CHIP_CHAR + 6 if pre else 6)
    return pre, pitch, need
