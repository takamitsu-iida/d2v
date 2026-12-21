"""ノードのデバイスアイコン（絵文字の代替）。

単一のジオメトリ定義（``_GEOM``）から、ベクター（SVG）とラスタ（PNG）の
両方を生成する。図中のノードには HTML 風ラベルの ``<IMG>`` としてアイコンを
埋め込む。

なぜ両形式が必要か:
    このリポジトリが対象とする Graphviz（2.4x 系）の PNG 出力（cairo）には
    SVG 画像を読み込むプラグイン（rsvg）が無いため、PNG 出力では SVG アイコンを
    ラスタライズできない。そこで PNG 出力用にはラスタの PNG アイコンを用い、
    SVG 出力では :func:`inline_svg_icons` でベクターの SVG をインライン埋め込みして
    自己完結（外部ファイル参照なし）にする。

DOT 内でのアイコン参照は常に ``<type>.png``（フォーマット非依存）とし、
:func:`imagepath_line` が指すアセットディレクトリから解決する。SVG 出力時は
レンダラが ``<image>`` 要素をベクター SVG に置換する。
"""

from __future__ import annotations

import base64
import math
import re
from html import escape
from pathlib import Path

# アイコン資産の配置先（.svg / .png をコミットしておく）
ASSETS_DIR = Path(__file__).resolve().parent / "assets" / "icons"

# アイコンの論理座標系（正方 96x96・左上原点）
CANVAS = 96

# device-type → アイコン種別（DeviceType の全値をカバーし、未知は "unknown"）
DEVICE_TYPES = (
    "router",
    "switch",
    "firewall",
    "server",
    "host",
    "load-balancer",
    "unknown",
)

# 種別ごとの基調色。色相で種別を見分けられる程度に残しつつ、彩度を落として
# 図の中で浮かない落ち着いた色にしてある（白い記号が読める明るさに留める）。
_COLOR: dict[str, str] = {
    "router": "#648DC4",        # 青
    "switch": "#40A56C",        # 緑
    "firewall": "#CB7C76",      # 赤
    "server": "#787A7E",        # グレー
    "host": "#A174C8",          # 紫
    "load-balancer": "#C98845",  # 橙
    "unknown": "#ABAEB1",       # 淡グレー
}


# ---------------------------------------------------------------------------
# 色の派生（立体感を出すための明色・暗色）
# ---------------------------------------------------------------------------
def _mix(hex_color: str, other: tuple[int, int, int], ratio: float) -> str:
    """``hex_color`` を ``other`` へ ``ratio`` だけ寄せた色を返す。"""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    o = other
    mixed = (round(c + (oc - c) * ratio) for c, oc in zip((r, g, b), o))
    return "#" + "".join(f"{c:02X}" for c in mixed)


def _palette(base: str) -> dict[str, str]:
    """基調色から、面ごとの塗り（正面・上面・側面）と記号色を作る。"""
    return {
        "base": base,                              # 正面
        "light": _mix(base, (255, 255, 255), 0.35),  # 上面（光が当たる面）
        "dark": _mix(base, (0, 0, 0), 0.28),        # 側面・胴（影の面）
        "white": "#FFFFFF",                       # 記号（矢印・目地など）
    }


# ---------------------------------------------------------------------------
# ジオメトリ定義
#
# ネットワーク構成図で広く使われる図記号の語彙に倣う:
#   router        … 円筒（パック型）の上面に X 字の 4 本矢印
#   switch        … 平たい箱の正面に左右逆向きの矢印
#   firewall      … 立体のレンガ壁
#   server        … タワー型筐体（ドライブベイ + LED）
#   host          … PC（モニタ + スタンド）
#   load-balancer … 箱の正面に 1 → 3 へ分かれる矢印
#   unknown       … 無地の立方体
# いずれも塗りつぶしの筐体に白い記号を載せ、上面を明るく・側面を暗くして
# 立体に見せる。表示は 26px 程度と小さいため、記号は太く少なくしてある。
#
# 各プリミティブは dict（色は "base" / "light" / "dark" / "white" か #RRGGBB）:
#   {"t": "rrect",   "xy": (x0, y0, x1, y1), "r": 半径, "fill": 塗り}
#   {"t": "ellipse", "xy": (cx, cy), "rx": 横半径, "ry": 縦半径, "fill": 塗り}
#   {"t": "poly",    "pts": [(x, y), ...], "fill": 塗り}
#   {"t": "line",    "xy": (x0, y0, x1, y1), "w": 線幅, "stroke": 線色, "cap": "round"|"butt"}
#   {"t": "arrow",   "xy": (x0, y0, x1, y1), "w": 線幅, "head": 矢じりの長さ, "stroke": 色}
#   {"t": "circle",  "xy": (cx, cy), "r": 半径, "fill": 塗り}
# arrow は描画時に line + poly（矢じり）へ展開する。終点が矢じりの先端。
# ---------------------------------------------------------------------------
def _box(x0: float, y0: float, x1: float, y1: float, depth: float) -> list[dict]:
    """正面 (x0,y0)-(x1,y1) と右上へ奥行き ``depth`` の上面・側面を持つ箱。"""
    d = depth
    return [
        {"t": "poly", "pts": [(x0, y0), (x0 + d, y0 - d), (x1 + d, y0 - d), (x1, y0)],
         "fill": "light"},
        {"t": "poly", "pts": [(x1, y0), (x1 + d, y0 - d), (x1 + d, y1 - d), (x1, y1)],
         "fill": "dark"},
        {"t": "rrect", "xy": (x0, y0, x1, y1), "r": 0, "fill": "base"},
    ]


def _geom(t: str) -> list[dict]:
    """種別 t のアイコンを構成するプリミティブ列を返す。"""
    W = "white"
    if t == "router":
        # 円筒: 底面 → 胴 → 上面 の順に重ね、上面に X 字の矢印（外向き 2・内向き 2）
        cx, top, bot, rx, ry = 48, 38, 60, 41, 16
        return [
            {"t": "ellipse", "xy": (cx, bot), "rx": rx, "ry": ry, "fill": "dark"},
            {"t": "rrect", "xy": (cx - rx, top, cx + rx, bot), "r": 0, "fill": "dark"},
            {"t": "ellipse", "xy": (cx, top), "rx": rx, "ry": ry, "fill": "base"},
            {"t": "arrow", "xy": (55, 34, 74, 27), "w": 5, "head": 10, "stroke": W},
            {"t": "arrow", "xy": (41, 42, 22, 49), "w": 5, "head": 10, "stroke": W},
            {"t": "arrow", "xy": (22, 27, 41, 34), "w": 5, "head": 10, "stroke": W},
            {"t": "arrow", "xy": (74, 49, 55, 42), "w": 5, "head": 10, "stroke": W},
        ]
    if t == "switch":
        # 平たい箱 + 正面に右向き・左向きの矢印（L2 の転送）
        return _box(6, 38, 74, 74, 14) + [
            {"t": "arrow", "xy": (14, 49, 66, 49), "w": 5, "head": 11, "stroke": W},
            {"t": "arrow", "xy": (66, 63, 14, 63), "w": 5, "head": 11, "stroke": W},
        ]
    if t == "firewall":
        # 立体のレンガ壁: 正面に白い目地（横 2 本 + 千鳥の縦目地）
        x0, y0, x1, y1 = 10, 30, 74, 82
        rows = (y0, 47, 65, y1)
        prims = _box(x0, y0, x1, y1, 14)
        for y in rows[1:3]:
            prims.append({"t": "line", "xy": (x0, y, x1, y), "w": 3.5, "stroke": W,
                          "cap": "butt"})
        for (ya, yb), xs in zip(zip(rows, rows[1:]), ((42,), (26, 58), (42,))):
            for x in xs:
                prims.append({"t": "line", "xy": (x, ya, x, yb), "w": 3.5, "stroke": W,
                              "cap": "butt"})
        return prims
    if t == "server":
        # タワー筐体: ドライブベイ 2 段 + 電源 LED
        return _box(24, 24, 62, 86, 12) + [
            {"t": "line", "xy": (31, 37, 55, 37), "w": 5, "stroke": W},
            {"t": "line", "xy": (31, 49, 55, 49), "w": 5, "stroke": W},
            {"t": "circle", "xy": (43, 73), "r": 4.5, "fill": W},
        ]
    if t == "host":
        # PC: モニタ（明るい画面）+ スタンド + 台座
        return [
            {"t": "rrect", "xy": (8, 12, 88, 64), "r": 6, "fill": "base"},
            {"t": "rrect", "xy": (15, 19, 81, 57), "r": 2, "fill": "light"},
            {"t": "poly", "pts": [(40, 64), (56, 64), (60, 76), (36, 76)], "fill": "dark"},
            {"t": "rrect", "xy": (24, 75, 72, 84), "r": 3, "fill": "base"},
        ]
    if t == "load-balancer":
        # 箱 + 正面に 1 本の入力が 3 本へ分かれる矢印（負荷分散）
        return _box(6, 34, 74, 82, 14) + [
            {"t": "line", "xy": (13, 58, 30, 58), "w": 5, "stroke": W},
            {"t": "circle", "xy": (30, 58), "r": 5, "fill": W},
            {"t": "arrow", "xy": (30, 58, 67, 42), "w": 4.5, "head": 10, "stroke": W},
            {"t": "arrow", "xy": (30, 58, 67, 58), "w": 4.5, "head": 10, "stroke": W},
            {"t": "arrow", "xy": (30, 58, 67, 74), "w": 4.5, "head": 10, "stroke": W},
        ]
    # unknown: 無地の立方体
    return _box(18, 34, 64, 80, 16)


def _expand(prims: list[dict]) -> list[dict]:
    """``arrow`` を line + 矢じりの poly へ展開する。"""
    out: list[dict] = []
    for p in prims:
        if p["t"] != "arrow":
            out.append(p)
            continue
        x0, y0, x1, y1 = p["xy"]
        head = p.get("head", 10)
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy) or 1.0
        ux, uy = dx / length, dy / length      # 進行方向
        nx, ny = -uy, ux                       # 法線
        bx, by = x1 - ux * head, y1 - uy * head  # 矢じりの付け根
        half = head * 0.62
        out.append({"t": "line", "xy": (x0, y0, bx + ux, by + uy), "w": p.get("w", 4),
                    "stroke": p.get("stroke"), "cap": "butt"})
        out.append({"t": "poly", "fill": p.get("stroke"), "pts": [
            (round(x1, 2), round(y1, 2)),
            (round(bx + nx * half, 2), round(by + ny * half, 2)),
            (round(bx - nx * half, 2), round(by - ny * half, 2)),
        ]})
    return out


def _color(value: object, pal: dict[str, str]) -> str | None:
    """色名を実色へ解決する。None は「描かない」。"""
    if value is None:
        return None
    v = str(value)
    return pal.get(v, v)


def _prims(device_type: str) -> tuple[list[dict], dict[str, str]]:
    t = device_type if device_type in _COLOR else "unknown"
    return _expand(_geom(t)), _palette(_COLOR[t])


def _fmt(v: float) -> str:
    """SVG 座標の数値表記（整数は小数点なし）。"""
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


# ---------------------------------------------------------------------------
# SVG 生成
# ---------------------------------------------------------------------------
def render_svg_inner(device_type: str) -> str:
    """アウター ``<svg>`` を除いた内側要素だけを返す（インライン埋め込み用）。"""
    prims, pal = _prims(device_type)
    f = _fmt
    parts: list[str] = []
    for p in prims:
        kind = p["t"]
        fill = _color(p.get("fill"), pal) or "none"
        if kind == "rrect":
            x0, y0, x1, y1 = p["xy"]
            r = p.get("r", 0)
            rr = f' rx="{f(r)}" ry="{f(r)}"' if r else ""
            parts.append(
                f'<rect x="{f(x0)}" y="{f(y0)}" width="{f(x1 - x0)}" '
                f'height="{f(y1 - y0)}"{rr} fill="{fill}"/>'
            )
        elif kind == "ellipse":
            cx, cy = p["xy"]
            parts.append(
                f'<ellipse cx="{f(cx)}" cy="{f(cy)}" rx="{f(p["rx"])}" '
                f'ry="{f(p["ry"])}" fill="{fill}"/>'
            )
        elif kind == "poly":
            pts = " ".join(f"{f(x)},{f(y)}" for x, y in p["pts"])
            parts.append(f'<polygon points="{pts}" fill="{fill}"/>')
        elif kind == "line":
            x0, y0, x1, y1 = p["xy"]
            stroke = _color(p.get("stroke"), pal) or pal["base"]
            parts.append(
                f'<line x1="{f(x0)}" y1="{f(y0)}" x2="{f(x1)}" y2="{f(y1)}" '
                f'stroke="{stroke}" stroke-width="{f(p.get("w", 4))}" '
                f'stroke-linecap="{p.get("cap", "round")}"/>'
            )
        elif kind == "circle":
            cx, cy = p["xy"]
            parts.append(
                f'<circle cx="{f(cx)}" cy="{f(cy)}" r="{f(p["r"])}" fill="{fill}"/>'
            )
    return "".join(parts)


def render_svg(device_type: str) -> str:
    """完全な SVG 文書（96x96）を返す。"""
    inner = render_svg_inner(device_type)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{CANVAS}" '
        f'height="{CANVAS}" viewBox="0 0 {CANVAS} {CANVAS}">'
        f"{inner}</svg>\n"
    )


# ---------------------------------------------------------------------------
# PNG 生成（Pillow）
# ---------------------------------------------------------------------------
def render_png(device_type: str, size: int = 384) -> "Image.Image":  # noqa: F821
    """透過 PNG の Pillow Image を返す（ラスタ・高解像度）。

    Pillow の描画はアンチエイリアスしないため、4 倍で描いてから縮小する。
    """
    from PIL import Image, ImageDraw

    prims, pal = _prims(device_type)
    ss = 4
    big = size * ss
    scale = big / CANVAS
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    def s(v: float) -> float:
        return v * scale

    for p in prims:
        kind = p["t"]
        fill = _color(p.get("fill"), pal)
        if kind == "rrect":
            x0, y0, x1, y1 = p["xy"]
            box = [s(x0), s(y0), s(x1), s(y1)]
            if p.get("r", 0):
                draw.rounded_rectangle(box, radius=s(p["r"]), fill=fill)
            else:
                draw.rectangle(box, fill=fill)
        elif kind == "ellipse":
            cx, cy = p["xy"]
            rx, ry = p["rx"], p["ry"]
            draw.ellipse([s(cx - rx), s(cy - ry), s(cx + rx), s(cy + ry)], fill=fill)
        elif kind == "poly":
            draw.polygon([(s(x), s(y)) for x, y in p["pts"]], fill=fill)
        elif kind == "line":
            x0, y0, x1, y1 = p["xy"]
            stroke = _color(p.get("stroke"), pal) or pal["base"]
            w = max(1, int(round(s(p.get("w", 4)))))
            draw.line([s(x0), s(y0), s(x1), s(y1)], fill=stroke, width=w)
            if p.get("cap", "round") == "round":
                r = w / 2
                for cx, cy in ((s(x0), s(y0)), (s(x1), s(y1))):
                    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=stroke)
        elif kind == "circle":
            cx, cy = p["xy"]
            r = p["r"]
            draw.ellipse([s(cx - r), s(cy - r), s(cx + r), s(cy + r)], fill=fill)
    return img.resize((size, size), Image.LANCZOS)


def write_assets(directory: Path | None = None) -> Path:
    """全種別の ``.svg`` と ``.png`` を生成して書き出す（開発時の再生成用）。"""
    out = Path(directory) if directory is not None else ASSETS_DIR
    out.mkdir(parents=True, exist_ok=True)
    for t in DEVICE_TYPES:
        (out / f"{t}.svg").write_text(render_svg(t), encoding="utf-8")
        render_png(t).save(out / f"{t}.png")
    return out


# ---------------------------------------------------------------------------
# DOT / ラベル生成ヘルパ
# ---------------------------------------------------------------------------
def icon_type(device_type: object) -> str:
    """任意の device-type を既知のアイコン種別へ正規化する。"""
    t = str(device_type or "").strip().lower()
    return t if t in _COLOR else "unknown"


def icon_filename(device_type: object) -> str:
    """DOT の ``<IMG SRC=...>`` に使うファイル名（常に PNG・フォーマット非依存）。"""
    return f"{icon_type(device_type)}.png"


def imagepath_line() -> str:
    """DOT グラフ属性 ``imagepath`` の 1 行（末尾セミコロン付き）。"""
    return f'    imagepath="{ASSETS_DIR}";'


def html_label(
    device_type: object,
    lines: list[str],
    *,
    icon_px: int = 26,
    small_from: int = 1,
) -> str:
    """アイコン付き HTML 風ラベル（``label=<...>`` に渡す ``<...>`` 全体）を返す。

    Args:
        device_type: デバイス種別（アイコン選択に使用）。
        lines: 表示するテキスト行（先頭行は主ラベル、以降は補助情報）。
        icon_px: アイコンの表示サイズ（px）。
        small_from: このインデックス以降の行を小さめフォントで表示する。

    Returns:
        ``<...>`` を含む HTML 風ラベル文字列。
    """
    src = icon_filename(device_type)
    rows = [
        f'<TR><TD FIXEDSIZE="TRUE" WIDTH="{icon_px}" HEIGHT="{icon_px}">'
        f'<IMG SRC="{src}" SCALE="TRUE"/></TD></TR>'
    ]
    for i, text in enumerate(lines):
        cell = escape(str(text), quote=True)
        if i >= small_from:
            cell = f'<FONT POINT-SIZE="8">{cell}</FONT>'
        rows.append(f"<TR><TD>{cell}</TD></TR>")
    return (
        '<<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="0" CELLPADDING="1">'
        + "".join(rows)
        + "</TABLE>>"
    )


# ---------------------------------------------------------------------------
# レンダラ用ポストプロセス
# ---------------------------------------------------------------------------
# Graphviz が出力した SVG 内の <image ... xlink:href="TYPE.png" .../> にマッチ
_IMAGE_RE = re.compile(
    r'<image\b([^>]*?)xlink:href="([^"]+?\.png)"([^>]*?)/>',
    re.IGNORECASE,
)
_ATTR_RE = re.compile(r'(\w[\w:-]*)\s*=\s*"([^"]*)"')


def inline_svg_icons(svg_text: str) -> str:
    """SVG 出力中の ``<image href="TYPE.png">`` をベクター SVG に置換する。

    外部ファイル参照を排し、アイコンをベクターで自己完結させる。既知の種別名に
    一致しない画像参照はそのまま残す。
    """

    def _repl(m: re.Match[str]) -> str:
        attrs = dict(_ATTR_RE.findall(m.group(1) + " " + m.group(3)))
        href = m.group(2)
        stem = Path(href).stem
        if stem not in _COLOR:
            return m.group(0)
        x = attrs.get("x", "0")
        y = attrs.get("y", "0")
        w = attrs.get("width", str(CANVAS)).rstrip("px")
        h = attrs.get("height", str(CANVAS)).rstrip("px")
        inner = render_svg_inner(stem)
        # ネストした <svg> と viewBox で 96x96 → 指定ボックスへ自動スケール
        return (
            f'<svg x="{x}" y="{y}" width="{w}" height="{h}" '
            f'viewBox="0 0 {CANVAS} {CANVAS}" '
            f'preserveAspectRatio="xMidYMid meet">{inner}</svg>'
        )

    return _IMAGE_RE.sub(_repl, svg_text)


# ---------------------------------------------------------------------------
# LLM 生成 DOT へのアイコン注入
# ---------------------------------------------------------------------------
# ノード文中の d2vtype="TYPE"（アイコン用の機械可読属性）
_D2VTYPE_RE = re.compile(r'\s*,?\s*d2vtype\s*=\s*"([^"]*)"')
# label="..."（エスケープされた \" と \n を含みうる）
_LABEL_RE = re.compile(r'label\s*=\s*"((?:\\.|[^"\\])*)"')


def _label_to_lines(raw: str) -> list[str]:
    r"""DOT のラベル文字列（``\n`` 区切り・``\"`` エスケープ）を行リストへ。"""
    # \n（改行指定）で分割してから、その他のエスケープを戻す
    parts = re.split(r"\\n", raw)
    out: list[str] = []
    for part in parts:
        text = part.replace('\\"', '"').replace("\\\\", "\\").strip()
        if text:
            out.append(text)
    return out or [raw]


def inject_icons_into_dot(dot_code: str) -> str:
    """LLM 生成 DOT に含まれる ``d2vtype="..."`` 付きノードへアイコンを注入する。

    LLM には（HTML ラベルを直接書かせるのではなく）各ノードへ機械可読な
    ``d2vtype="router"`` 属性と通常の ``label="..."`` を付けさせる。本関数がそれを
    決定論的にアイコン付き HTML ラベルへ変換するため、DOT の妥当性を損ねにくい。

    - ``d2vtype`` を持たないノードは変更しない。
    - 変換に失敗した場合は元のノード文をそのまま残す（グレースフル）。
    """
    if "d2vtype" not in dot_code:
        return dot_code

    def _convert_stmt(stmt: str) -> str:
        mt = _D2VTYPE_RE.search(stmt)
        if not mt:
            return stmt
        dtype = mt.group(1)
        # d2vtype 属性を除去
        stmt2 = _D2VTYPE_RE.sub("", stmt, count=1)
        ml = _LABEL_RE.search(stmt2)
        if not ml:
            return stmt2
        lines = _label_to_lines(ml.group(1))
        html = html_label(dtype, lines)
        return stmt2[: ml.start()] + f"label={html}" + stmt2[ml.end():]

    # 属性リスト [ ... ] を持つ文を対象に変換する
    out: list[str] = []
    i = 0
    n = len(dot_code)
    while i < n:
        lb = dot_code.find("[", i)
        if lb == -1:
            out.append(dot_code[i:])
            break
        rb = _matching_bracket(dot_code, lb)
        if rb == -1:
            out.append(dot_code[i:])
            break
        # 文の開始（直前の ; か { か改行）からブラケット閉じまでを 1 文とみなす
        start = max(
            dot_code.rfind(";", i, lb),
            dot_code.rfind("{", i, lb),
            dot_code.rfind("}", i, lb),
        ) + 1
        out.append(dot_code[i:start])
        stmt = dot_code[start : rb + 1]
        out.append(_convert_stmt(stmt))
        i = rb + 1
    return "".join(out)


def _matching_bracket(s: str, open_idx: int) -> int:
    """``s[open_idx]`` の ``[`` に対応する ``]`` の位置を返す（文字列内は無視）。"""
    depth = 0
    in_str = False
    esc = False
    for j in range(open_idx, len(s)):
        c = s[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return j
    return -1
