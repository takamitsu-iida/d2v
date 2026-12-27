# d2v — Diagram to Vision

YANGモデル（`iida-network-model`）に準拠したネットワークトポロジをYAML形式で定義し、ネットワーク構成図（SVG）に変換するツールです。

構成図は**決定論のレイアウト**（`d2v.diagram`）で描きます。同じ入力からは同じ図が出ます。LLM と Graphviz は使いません。色・形・線の種類は表記の規約（`notation.yaml`）に従い、d2v のコードには持ちません。

逆方向の **v2d（vision-to-diagram）** も同梱しており、構成図の**画像**から YANGモデル
（`iida-network-model`）に準拠したYAMLファイルを生成できます（[v2d のセクション](#v2d--画像からトポロジ-yaml-を生成vision-to-diagram)を参照。こちらは LLM を使います）。

さらに、ネットワーク設計を進めるための 3 つのツールを同梱しています。

- **validate（セマンティック検証 / design lint）**: スキーマ検証を超えて、宙ぶらりんリンク・重複・IP 整合・単一障害点（SPOF）・冗長性・ゾーンポリシーなど**設計そのものの妥当性**を検査します（[validate のセクション](#validate--セマンティック検証design-lint)）。

- **diff（意味的 diff ＋ 差分図）**: 2 つのトポロジ YAML の**構造差分**を検出し、追加/削除/変更を規約の印と色で示した差分図を生成します。機器/リンク障害時の到達不能範囲（blast radius）も算出できます（[diff のセクション](#diff--トポロジの意味的-diff--差分図)）。

- **report（設計書生成）**: トポロジ YAML から**Markdown / JSON 形式の設計書**を生成します。ネットワーク概要・ゾーン構成・デバイス台帳・IF 一覧・物理接続・LAG/VLAN/サブネット・ゾーン間接続マトリクスを一括出力します（[report のセクション](#report--設計書生成)）。

これらの検出・算出・作図はすべて**決定論的（LLM 非依存）**です。LLM を使うのは、v2d の画像の読み取りと、validate の理由付け（`--explain`）・diff の要約（`--summarize`）だけです。

```
YAML (iida-network-model)          notation.yaml (表記の規約)
        │                                 │
        ▼                                 ▼
  diagram/semantics.py   ← 段・冗長の組・LAG・端末のまとめを決める
        │
        ▼
  diagram/layout.py      ← 段ごとの行に置き、交差を減らす
        │                   線の引き方: straight (直線) / ortho (直交) / auto
        ▼
  diagram/svg.py         ← SVG を描く（形 = 機器の種類、色 = ゾーン、凡例は使った表現だけ）
        │
        ▼
  diagram/metrics.py     ← 物差し（交差・重なり・線の長さ）
```

## 必要環境

| 項目 | バージョン |
|------|-----------|
| Python | 3.11 以上 |
| 表記の規約 | `notation.yaml`（configbrain2 の `docs/diagram/notation.yaml` が社内標準の正本。試すだけなら `tests/fixtures/notation.yaml`） |
| LLM API キー | v2d・`--explain`・`--summarize` を使うときだけ（OpenAI / Azure OpenAI / Anthropic / Ollama のいずれか） |

Graphviz は要りません。

<br><br>

## セットアップ

[uv](https://docs.astral.sh/uv/) を使うと、仮想環境の作成と依存インストールを一括で行えます。

```bash
# 1. リポジトリのクローン
git clone https://github.com/takamitsu-iida/d2v.git
cd d2v

# 2. 依存をインストール（.venv を自動作成）
uv sync --extra llm                          # main.py（CLI・validate・diff・report・v2d）
uv sync --extra llm --extra web              # ブラウザ GUI も使う場合
uv sync --extra llm --extra web --extra dev  # 開発（テスト）も行う場合
uv sync                                      # ライブラリ d2v.diagram だけ。依存は PyYAML のみ

# 3. 環境変数ファイルの作成
cp .env.example .env
# .env を編集して D2V_NOTATION_PATH（表記の規約のパス）を設定。LLM を使うなら API キーと LLM_PROVIDER も
```

> extra の名前は `llm` ですが、`main.py` が使う rich・pydantic もここに入っています。構成図を描くだけなら LLM の API キーは要りません。

インストール後は、次のいずれかでコマンドを実行します。

```bash
# 方法 A: 仮想環境を有効化（以降 python main.py … がそのまま使える）
source .venv/bin/activate
python main.py -i examples/sample_topology_small.yaml --notation tests/fixtures/notation.yaml

# 方法 B: 有効化せず uv run で都度実行
uv run python main.py -i examples/sample_topology_small.yaml --notation tests/fixtures/notation.yaml
```

> 本 README のコマンド例は `python main.py …` と記載しています。`uv sync` 後に
> `.venv` を有効化していない場合は、先頭に `uv run` を付けて実行してください。
> また、`.env` に `D2V_NOTATION_PATH` を書いてあれば `--notation` は省けます（以降の例では省いています）。

<details>
<summary>uv を使わず pip でセットアップする場合</summary>

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[llm]'     # GUI も使うなら: pip install -e '.[llm,web]'。ライブラリだけなら pip install -e .
```

</details>

<br>

### `.env` の設定例

```dotenv
# 表記の規約（構成図を描くのに必須。--notation で渡すなら不要）
D2V_NOTATION_PATH=/path/to/notation.yaml

# 以下は LLM を使う機能（v2d・--explain・--summarize）のときだけ
LLM_PROVIDER=openai
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o
```

<br><br>

## 使い方

```bash
python main.py --input examples/sample_topology_small.yaml
```

```
オプション:
  -i, --input TOPOLOGY_YAML   入力 YAML ファイルのパス（必須）
  -o, --output-dir DIR        出力ディレクトリ（デフォルト: output）
  --notation NOTATION_YAML    表記の規約（省くと .env の D2V_NOTATION_PATH）
  --routing {straight,ortho,auto}
                              線の引き方（省くと規約の layout.routing。無ければ straight）
  --site SITE_ID              拠点の ID（省くとモデルの機器すべて）
  --no-split                  規約の split.max-nodes を超えても分割せず、1 枚で描く
  --no-aggregate              端末を ×N にまとめない
  --focus DEVICE_ID [...]     注目ノードから --hops ホップ以内の機器だけを描く
  --hops N                    --focus 指定時に何ホップ先まで含めるか（デフォルト: 1）
  --zone ZONE [ZONE ...]      指定したゾーンの図だけを描く（ゾーンごとに 1 枚）
  --precheck                  作図前に design lint を行い、error があれば描かない
```

出力は SVG です（`<出力ディレクトリ>/<入力の名前>_<図の key>.svg`）。PNG が要るときは、ブラウザや Inkscape などで SVG から変換してください。

<br>

### 線の引き方（`--routing`）

| 値 | 引き方 |
|----|--------|
| `straight` | 機器から機器へ斜めの直線（既定） |
| `ortho` | 縦と横だけの直交。行の間のレーンを等間隔に分け、インタフェース名は機器の辺にチップで並べる |
| `auto` | 図に描く機器が少なければ直交、多ければ直線 |

直交のときは、機器を上下の相手の線の出口の真上・真下へ寄せて、まっすぐ下ろせる線をまっすぐにします（保存した位置のある図は動かしません）。段を飛ばす線は、ほかの線と交わる数の少ない通り道を通します。折れ点は丸め、線どうしの交差は弧でまたぎ、冗長の組の A 系・B 系へ行く線は同じ高さで折ります。

小さい図・中くらいの図は直交が読みやすく、機器が多くて 1 枚に描く図は直線の方が収まります。`auto` はそれを、図に描く機器の数（端末をまとめた後。外の印を含む）で決めます。規約の `layout.auto-max-nodes`（無ければ 40）までなら直交、超えたら直線です。

<br>

### 大規模トポロジの分割（ゾーンの概要＋ゾーンごとの図）

機器の数が規約の `split.max-nodes` を超え、ゾーンが 2 つ以上あると、**ゾーンの概要** 1 枚と**ゾーンごとの図**に分けます。ゾーンの図では、ほかのゾーンへの線は外のゾーンの印につながります。

```bash
python main.py -i examples/sample_topology_large.yaml            # 分割する（73 ノード → 11 枚）
python main.py -i examples/sample_topology_large.yaml --no-split # 1 枚で描く
python main.py -i examples/sample_topology_large.yaml --zone dc-core dc-fabric   # このゾーンの図だけ
```

<br>

### 機器の周りの図（`--focus`）

```bash
python main.py -i examples/sample_topology_large.yaml --focus spine-01            # 直につながる相手まで
python main.py -i examples/sample_topology_large.yaml --focus spine-01 --hops 2   # 2 ホップ先まで
python main.py -i examples/sample_topology_large.yaml --focus spine-01 spine-02   # 2 台の周りの和集合
python main.py -i examples/sample_topology_large.yaml --focus spine-01 spine-02 --hops 0   # 指定した機器だけ
```

<br><br>

## 出力例

[`images/`](images/) の図は、同梱のサンプル（`examples/`）を、テスト用の表記の規約で描いたものです。次のコマンドで同じ図が出ます。

```bash
python main.py -i examples/sample_topology_small.yaml --notation tests/fixtures/notation.yaml --routing auto
```

### 小規模（7 ノード）

`examples/sample_topology_small.yaml`。`--routing auto` で直交になります。インタフェース名は機器の辺のチップに、線の ID（`L001` など）は線の脇に出ます。`?` の印は、段を機器の種類と名前から推測したことを示します。

![小規模トポロジの構成図](images/sample_topology_small.svg)

### 中規模（23 ノード）

`examples/sample_topology_medium.yaml`。上が直交（`--routing auto`）、下が直線（`--routing straight`）です。

![中規模トポロジの構成図（直交）](images/sample_topology_medium.svg)

![中規模トポロジの構成図（直線）](images/sample_topology_medium_straight.svg)

### 大規模（73 ノード）

`examples/sample_topology_large.yaml`。ゾーンの概要 1 枚と、ゾーンごとの図 10 枚に分かれます。

![大規模トポロジのゾーンの概要](images/sample_topology_large_zones.svg)

ゾーンごとの図の例（DC Core と DC Fabric）です。ほかのゾーンへの線は、破線の枠（外のゾーンの印）につながります。

![DC Core ゾーンの図](images/sample_topology_large_zone-dc-core.svg)

![DC Fabric ゾーンの図](images/sample_topology_large_zone-dc-fabric.svg)

| ゾーン | 図 |
|--------|----|
| WAN Edge | [wan-edge](images/sample_topology_large_zone-wan-edge.svg) |
| Security | [security](images/sample_topology_large_zone-security.svg) |
| DC Server | [dc-server](images/sample_topology_large_zone-dc-server.svg) |
| DMZ | [dmz](images/sample_topology_large_zone-dmz.svg) |
| Campus 棟A / 棟B / 棟C | [bldg-a](images/sample_topology_large_zone-campus-bldg-a.svg) / [bldg-b](images/sample_topology_large_zone-campus-bldg-b.svg) / [bldg-c](images/sample_topology_large_zone-campus-bldg-c.svg) |
| Management | [management](images/sample_topology_large_zone-management.svg) |

### 機器の周りの図

`--focus spine-01` で、spine-01 と、直につながる相手だけを描きます。

![spine-01 の周りの図](images/sample_topology_large_focus-spine-01-1hop.svg)

<br><br>

## トポロジ YAML の書き方

YANGモデルに従ってトポロジをYAML形式でを記述します。

YANGモデル定義: [`yang/iida-network-model.yang`](yang/iida-network-model.yang)

```yaml
network-model:
  physical-layer:
    device:
      - device-id: "router-01"
        device-name: "Internet Router"
        device-type: router        # router / switch / server / firewall / host / load-balancer
        zone: wan-edge             # subgraph cluster のゾーン名（任意）
        asn: 65000
        loopback: "10.0.0.1/32"
        interface:
          - interface-id: "GigabitEthernet0/1"
            description: "To Firewall"
            ip-address: "10.1.0.1/30"
      # ... 他のデバイス

    physical-connection:
      - connection-id: "link-01"
        endpoint:
          - device-id: "router-01"
            interface-id: "GigabitEthernet0/1"
          - device-id: "fw-01"
            interface-id: "GigabitEthernet0/0"
      # ... 他のリンク
```

サンプルファイル:
- [`examples/sample_topology_small.yaml`](examples/sample_topology_small.yaml) — 7 ノード / 4 ゾーン
- [`examples/sample_topology_medium.yaml`](examples/sample_topology_medium.yaml) — 23 ノード / 6 ゾーン
- [`examples/sample_topology_large.yaml`](examples/sample_topology_large.yaml) — 73 ノード / 10 ゾーン（自動分割の対象）

<br>

## プロジェクト構成

```
d2v/
├── main.py                        ← CLI エントリポイント
├── src/d2v/
│   ├── diagram/                   ← 決定論の構成図（依存は PyYAML だけ）
│   │   ├── semantics.py           ← 意味付け（段・冗長の組・LAG・端末のまとめ）
│   │   ├── layout.py              ← 配置（直線・直交・auto）
│   │   ├── ortho.py               ← 直交の配線（レーン・通り道・線の ID の置き場所）
│   │   ├── ports.py               ← ポートのチップと出口の間隔
│   │   ├── svg.py                 ← SVG の描画
│   │   ├── metrics.py             ← 物差し
│   │   ├── layers.py / floors.py / wide.py / concept.py  ← レイヤー・フロア・広域・構想の図
│   │   ├── preview.py / serve.py  ← エディタのプレビュー用の軽いサーバー
│   │   └── synth.py
│   ├── config.py                  ← pydantic-settings による設定管理
│   ├── parser.py                  ← YAML → TopologyModel
│   ├── progress.py                ← 進捗イベント定義（CLI/GUI 共通）
│   ├── validator.py               ← セマンティック検証（design lint）
│   ├── diff.py                    ← 意味的 diff・差分図・影響分析（blast radius）
│   ├── docgen.py                  ← 設計書生成
│   ├── edit_assist.py             ← エディタ連携（カーソル行 → 機器）
│   ├── llm/                       ← LLM クライアント層（v2d・--explain・--summarize で使う）
│   ├── web/                       ← ブラウザ GUI（FastAPI）
│   │   ├── app.py                 ← FastAPI アプリ・ルーティング
│   │   ├── service.py             ← 作図・v2d のオーケストレーション（CLI と共通）
│   │   ├── jobs.py                ← 非同期ジョブ管理・SSE 進捗
│   │   ├── events.py              ← ジョブ状態・イベントのシリアライズ
│   │   └── static/                ← SPA（index.html / app.js / style.css）
│   └── v2d/                       ← vision-to-diagram（画像 → YAML）
├── prompts/
│   ├── v2d-extract.md             ← 画像 → 中間表現 抽出プロンプト
│   ├── design-lint.md             ← validate の理由・修正案（--explain）プロンプト
│   └── diagram-diff.md            ← diff の自然言語サマリ（--summarize）プロンプト
├── examples/                      ← サンプルのトポロジとポリシー
├── editor/                        ← VS Code 拡張（構成図のプレビュー）
├── tests/
└── yang/                          ← YANG モデル定義（サブモジュール）
```

<br><br>

## diagram — 決定論の構成図（表記の規約に従う。LLM・Graphviz なし）

`main.py` の作図は `d2v.diagram` を呼んでいます。ライブラリとして直接使うこともでき、その場合の依存は PyYAML だけです (`uv sync` / `pip install -e .`)。表記の規約 (`notation.yaml`) は configbrain2 の `docs/diagram/notation.yaml` が社内標準の正本です。

```bash
python -m d2v.diagram yang/examples/sample_enterprise_sites.yaml --notation tests/fixtures/notation.yaml --all-sites -o output/diagram
python -m d2v.diagram examples/sample_topology_medium.yaml --notation tests/fixtures/notation.yaml --positions output/diagram/sample_topology_medium.positions.json
python -m d2v.diagram examples/sample_topology_medium.yaml --notation tests/fixtures/notation.yaml --routing ortho
```

`python -m d2v.diagram` は SVG のほかに、位置 (`*.positions.json`) と物差し (`*.metrics.json`) も書きます。

- **意味付け** (`semantics.py`): 段は role → device-type (規約の tiers)。role の無いスイッチは名前 (core・dist・acc・spine・leaf など) から、だめなら接続から推測し、推測の印 (?) を付ける。冗長の組 (MLAG・HSRP / VRRP・互いにつながる 2 台・同じ相手の 2 台・名前の番号違い)、LAG を 1 本に、同じ機器につながる同じ種類の端末 3 台以上を ×N に、拠点の図では WAN の回線とキャリアの網 / 相手の拠点
- **配置** (`layout.py`): 段ごとの行に置き、重心法で交差を減らす。組は A 系が左、ゾーンは行の中でまとめる。`positions` (前の出力) を渡すと、ある機器は動かさず、新しい機器だけを空いた所に置く。`pinned: true` は人の手直しとして優先
- **線の引き方** (`layout.py`・`ortho.py`): `routing` は `straight` (斜めの直線。既定)・`ortho` (直交。行の間のレーンを等間隔に分け、機器に当たらない通り道を通す)・`auto` (描く機器が規約の `layout.auto-max-nodes` までなら直交、超えたら直線)
- **描画** (`svg.py`): 形 = 機器の種類、色 = ゾーン、状態は枠と印 (`overlay`)、線の種類 = リンクの種類、太さ = 帯域、凡例は使った表現だけ。要素に `data-host` / `data-link`。`overlay` の `"@links"` に `{connection-id: "added" | "removed"}` を渡すと、線を規約の `palettes.status` の色にする (差分図で使う)
- **物差し** (`metrics.py`): 段の順・組の左右の違反、交差、重なり、線が機器の上を通る数、線の長さ。`stability()` で前の位置からの動き

```python
from d2v.diagram import load_notation, render
d = render(model, notation=load_notation("notation.yaml"), site="HQ",
           overlay={"hq-core-01": {"status": ["warn"], "note": "WARN 2 件"}}, positions=saved, routing="auto")
d.svg, d.positions, d.metrics, d.warnings
```

## v2d — 画像からトポロジ YAML を生成（vision-to-diagram）

d2v の逆変換です。ネットワーク構成図の**画像（PNG / JPEG）**をマルチモーダル LLM で解析し、
`iida-network-model` YAML を生成します。出力は d2v の入力と同一スキーマなので、
**画像 → v2d → YAML → d2v → 図** の往復ループが可能です。

```
構成図画像 (PNG/JPEG)
        │
        ▼
   preprocess.py    ← 向き補正・RGB化・リサイズ・データURL化
        │
        ▼
   extractor.py     ← vision LLM で中間表現（ノード/エッジ/ゾーン）を抽出
        │
        ▼
   refine.py        ← 重複マージ・不整合エッジ除去・zone 補完
        │
        ▼
   converter.py     ← iida-network-model YAML へ変換
        │
        ▼
   evaluate.py      ← 正解との一致率計測 / 構成図に描き直す
```

<br>

### 使い方

```bash
# 画像からトポロジ YAML を生成
python main.py v2d --input diagram.png

# 出力先を指定
python main.py v2d -i diagram.png -o output/v2d

# 正解 YAML を指定して抽出精度を計測
python main.py v2d -i diagram.png -t examples/sample_topology_small.yaml

# 生成した YAML を構成図 (SVG) に描き直し、往復を閉じる
python main.py v2d -i diagram.png --rerender
```

```
オプション:
  -i, --input IMAGE       入力画像ファイル（PNG / JPEG・必須）
  -o, --output-dir DIR    出力ディレクトリ（デフォルト: output/v2d）
  -t, --truth YAML        正解トポロジ YAML（指定すると抽出精度を計測）
      --rerender          生成 YAML を構成図 (SVG) に描き直す（描き直しに LLM は使わない）
      --notation YAML     描き直しに使う表記の規約（省くと .env の D2V_NOTATION_PATH）
```

> v2d は画像入力に対応した LLM が必要です（例: Azure OpenAI gpt-4o / gpt-5.x）。
> `.env` の `LLM_PROVIDER` を vision 対応プロバイダーに設定してください。

<br>

### 出力ファイル

```
output/v2d/
├── <stem>.yaml         ← 抽出した iida-network-model YAML（d2v で再描画可能）
└── <stem>.v2d.json     ← サイドカー（確信度・所見・補正内容・カウント）
```

サイドカー JSON には、総合確信度・ノード/エッジ/ゾーン数・d2v での再パース結果カウント・
整合性補正の内容（マージ/除去）・読み取れなかった箇所の所見・低確信度ノードが記録されます。

### 入力サンプル

[`images/sample_topology_small.png`](images/sample_topology_small.png)（d2v が描いた小規模の図を PNG にしたもの）を v2d の入力に使えます（往復テスト）。

```bash
python main.py v2d -i images/sample_topology_small.png \
  -t examples/sample_topology_small.yaml --rerender
```

<br>

### 対応範囲と制約

**対応**: 矩形ノード＋直線/直交コネクタで描かれた構成図（draw.io / PowerPoint 書き出し /
Graphviz 由来 / d2v 出力）。ホスト名・IP・ポート名・ゾーン枠を持つもの。目安 30 ノード以下。

**制約・非対応**:
- 手描き・写真撮影で歪みや傾きが大きい画像
- 曲線が多用され交差が激しい「蜘蛛の巣」状の配線
- テキストを持たずアイコンだけのノード
- 50 ノード超の大規模図
- 幅 800px 未満（文字認識精度が低下。1200px 以上を推奨）

**既知の限界**: 微小な文字（loopback IP など）は誤読することがあります。読み取れない値は
捏造せず省略し、サイドカーの所見に記録します。構造（ノード・エッジ）は高精度で、
評価では **ノード F1 = 1.00 / エッジ F1 ≥ 0.83** を達成しています。

<br>

### PowerPoint で描く際のガイドライン

draw.io や PowerPoint で図を描いて v2d に渡す場合、以下のルールを守ると認識精度が上がります。

#### ノード（機器の箱）

| ルール | ポイント |
|---|---|
| **1 箱 = 1 機器**、箱をはっきり閉じる | 箱の外縁が曖昧だとノードと認識されない |
| ホスト名を箱の中に書く | `hostname` フィールドの主ソース |
| 機器種別がわかる語をホスト名に含める | `rtr`, `sw`, `fw`, `srv`, `lb` → device_type 自動判定 |
| 管理 IP (loopback) を箱内に書く場合は `/32` 付きで | `loopback: 10.0.0.1/32` として抽出される |
| ポート横の IP は「ポート名 → IP」の順で箱の外に書く | `interfaces[].ip_address` として抽出される |

機器アイコン（絵文字）を使う場合の対応表：

| 絵文字 | device_type |
|---|---|
| 🌐 | router |
| 🔀 🔌 | switch（L3 / L2） |
| 🧱 | firewall |
| 💻 | server / host |

#### エッジ（線）

| ルール | ポイント |
|---|---|
| 線の**両端**にポート名（`Gi0/1` 等）を書く | `source_port` / `target_port` に対応 |
| セグメント IP は線の**中央**に書く | `segment: 10.1.0.0/30` として抽出される |
| 外部・境界への接続は**破線**にする | 境界スタブとして扱われ `style: dashed` になる |
| 線を交差させない／折れ曲がりを少なくする | 交差するとどの線がどのノードにつながるか誤認されやすい |

#### ゾーン（クラスタ枠）

| ルール | ポイント |
|---|---|
| 背景色付きの**閉じた矩形**で機器をまとめる | クラスタ認識の主な手がかり |
| 枠の**見出し**（上端または左上）にゾーン名を書く | `clusters[].label` として抽出される |
| 枠と機器の箱の間に余白を取る | 機器がゾーン外と誤認されるのを防ぐ |

#### 全体

- **フォント 12pt 以上**、背景は白か薄い単色にする（画像は長辺 2048px に縮小される）
- ラベルを重ねない（ポート名とセグメント IP が混同される）
- 凡例・説明テキストは図から離す（notes 扱いになり誤認の原因になることがある）
- **優先度の高い最低限**: ①箱にホスト名（種別を含む語）②線中央にセグメント IP③ゾーンは背景色付き矩形＋見出し名

<br><br>

## validate — セマンティック検証（design lint）

`parser` が行う YAML スキーマ検証（必須フィールド・型）を超えて、**設計そのものの論理的な
妥当性**をルールベースで機械検証します。検出は決定論的（LLM 非依存・追加依存なし）で、
API キー無しでも動作します。CI やコミット前フックにも組み込めます。

```bash
# 基本（構造・一意性・L3・冗長性を検証）
python main.py validate -i examples/sample_topology_small.yaml

# ポリシー（ゾーン間通信・冗長）も併せて検証
python main.py validate -i examples/sample_topology_large.yaml \
  --policy examples/sample_policy.yaml

# 各 issue に LLM で理由・修正案を付与（LLM 使用）
python main.py validate -i examples/sample_topology_small.yaml --explain

# 機械可読な JSON 出力（CI 連携）
python main.py validate -i examples/sample_topology_small.yaml --json
```

```
オプション（validate サブコマンド）:
  -i, --input TOPOLOGY_YAML   検証対象のトポロジ YAML（必須）
  --policy POLICY_YAML        ポリシーファイル（zone-transit / zone-redundancy）を追加検証
  --explain                   各 issue に LLM で理由・修正案を付与
  --json                      結果を JSON で出力（機械可読・CI 連携）
  --strict                    warning も不合格（終了コード 1）として扱う
```

**終了コード**: error があれば 1、warning のみなら 0（`--strict` で warning も 1）。
CI の品質ゲートに使えます。d2v の作図前チェックとしても `python main.py -i topology.yaml --precheck`
で利用でき、error 検出時は作図せず停止します。

**検出ルール（重大度）**

| 分類 | ルール例 | 重大度 |
|------|---------|:------:|
| 構造整合性 | 宙ぶらりんリンク・未定義 device/interface 参照・自己ループ | error |
| 一意性 | device-id / loopback / IP アドレスの重複 | error |
| 一意性 | ASN の共有（iBGP は正常・eBGP は要確認） | info |
| L3 整合性 | サブネット CIDR の重なり・IP がどのサブネットにも属さない | warning |
| 到達性・冗長性 | 孤立ノード・**SPOF（関節点）**・**橋（分断リンク）** | warning |
| ポリシー | ゾーン間通信が FW を迂回・対象ゾーンが冗長でない | error/warning |

ポリシーは YAML で宣言します（[`examples/sample_policy.yaml`](examples/sample_policy.yaml)）。
`zone-transit`（「src→dst は必ず via を経由」）と `zone-redundancy`（「対象は単一障害点でない」）を
記述でき、セレクタは zone 名・device-type のいずれか、または `{zone: .., type: ..}` で指定します。

<br><br>

## diff — トポロジの意味的 diff ＋ 差分図

2 つのトポロジ YAML（変更前 / 変更後）の**構造差分**を検出します。行 diff ではなく、
ノード・エッジ・ゾーン・サブネットの追加/削除やノード属性の変更として捉え、
差分図は、変更前後を重ねた和集合を構成図（`d2v.diagram`）で描き、**追加・削除・変更を規約の枠と印**（`status-marks` の added・removed・changed）で、**足す線・外す線を規約の色**（`palettes.status`。外す線は破線）で示します。

```bash
# 構造差分の表示＋差分図の生成（output/diff/ に SVG を保存）
python main.py diff --before before.yaml --after after.yaml

# LLM で「何がどう変わったか」を自然言語要約（LLM 使用）
python main.py diff -b before.yaml -a after.yaml --summarize

# 構造差分を JSON で出力（差分図は生成しない）
python main.py diff -b before.yaml -a after.yaml --json --no-image
```

```
オプション（diff サブコマンド）:
  -b, --before BEFORE_YAML    変更前のトポロジ YAML（必須）
  -a, --after AFTER_YAML      変更後のトポロジ YAML（必須）
  -o, --output-dir DIR        差分図の出力先（デフォルト: output/diff）
  --summarize                 差分を LLM で自然言語要約
  --notation NOTATION_YAML    差分図に使う表記の規約（省くと .env の D2V_NOTATION_PATH）
  --routing {straight,ortho,auto}  差分図の線の引き方（省くと規約のまま）
  --no-image                  差分図を生成せず構造差分のみ出力
  --json                      構造差分を JSON で出力
  --exit-zero                 差分があっても終了コード 0（既定は差分ありで 1）
```

**終了コード**: 差分ありで 1、差分なし（または `--exit-zero`）で 0。CI の変更検知に使えます。

エッジは**無向・ポート込みの正規化キー**で同一リンクを識別するため、connection-id の
リネームだけでは差分になりません（実際の張替え・相手変更のみ検出）。

**影響分析（blast radius）**: `diff.impact(model, removed_devices=..., removed_edges=...)` で、
ある機器/リンクを落としたときに**到達不能になるノード集合**を算出できます（`validator` の
グラフ表現を共有）。`render_impact_diagram()` で、除いた機器を removed の印、届かなくなる機器を
fail の印、切れる線を破線にした構成図（SVG）を出力できます。


<br><br><br>

## report — 設計書生成

トポロジ YAML から**設計書**（Markdown / JSON）を生成します。
LLM 不要・追加依存なしで決定論的に動作するため、API キーなしで即時に実行できます。

```bash
# Markdown で標準出力に出力
python main.py report -i examples/sample_topology_small.yaml

# JSON 形式で出力
python main.py report -i examples/sample_topology_large.yaml --format json

# セクションを絞って出力（複数指定可）
python main.py report -i examples/sample_topology_medium.yaml \
  --sections overview zones zone_matrix

# ファイルに保存
python main.py report -i examples/sample_topology_large.yaml -o design.md
```

```
オプション（report サブコマンド）:
  -i, --input TOPOLOGY_YAML     対象のトポロジ YAML（必須）
  -o, --output OUTPUT_FILE      出力先ファイル（省略時は標準出力）
  --format {markdown,json}      出力フォーマット（デフォルト: markdown）
  --sections SECTION [...]      出力するセクションを限定
```

**生成されるセクション**

| セクション ID | 内容 |
|---------------|------|
| `overview` | ネットワーク概要（ゾーン数・デバイス数・接続数・サブネット数） |
| `zones` | ゾーン一覧（ゾーン名・所属デバイス数・デバイス ID） |
| `devices` | デバイス台帳（デバイス ID・タイプ・ゾーン・ループバック IP） |
| `interfaces` | インタフェース一覧（device・IF ID・IP アドレス） |
| `connections` | 物理接続一覧（接続 ID・両端 device/IF・IP アドレス） |
| `lags` | LAG 一覧（LAG ID・メンバーIF・接続先） |
| `vlans` | VLAN 一覧（VLAN ID・名前・メンバーIF） |
| `subnets` | サブネット一覧（サブネット名・CIDR・所属 device/IF） |
| `zone_matrix` | ゾーン間接続マトリクス（各ゾーンペアの物理接続数） |

`--sections` で必要な部分だけを抽出できるため、大規模トポロジでも特定の情報を素早く確認できます。

<br><br><br>

## ブラウザ GUI（Web UI）

CLI に加えて、ブラウザ上でパラメータを指定し結果を確認できる Web GUI を同梱しています。
d2v（YAML → 図）・v2d（画像 → YAML）・validate（検証）・diff（差分）・report（設計書）のいずれも GUI から
実行できます。CLI は従来どおり利用できます（GUI はもう 1 つのフロントエンドとして追加されたものです）。

<br>

### セットアップと起動

GUI 用の追加依存（FastAPI / Uvicorn）は optional extra `web` としてまとめています。

```bash
# GUI 依存を含めてインストール
uv sync --extra llm --extra web          # uv の場合
# pip install -e '.[llm,web]'            # pip の場合

# サーバを起動（既定は http://127.0.0.1:8000）
uv run python main.py serve  # または .venv 有効化後に python main.py serve

# ポートやホストを変更する場合
python main.py serve --host 127.0.0.1 --port 8080

# 開発時にコード変更を自動反映
python main.py serve --reload
```

起動後、ブラウザで `http://127.0.0.1:8000` を開きます。

VSCodeで表示する場合は 「表示→ブラウザー」 です。

```
オプション（serve サブコマンド）:
  --host HOST     バインドするホスト（デフォルト: 127.0.0.1）
  -p, --port PORT 待ち受けポート（デフォルト: 8000）
  --reload        コード変更を検知して自動リロード（開発用）
```

<br>

### できること

- **d2v タブ**: サンプル選択 / ファイルアップロード / YAML 貼り付けから入力を選び、
  CLI と同じパラメータ（表記の規約のパス・線の引き方・mode・no-split・focus+hops・zone）を
  指定して描きます。完了後に図（SVG）と物差し（交差・重なりなど）・注意をタブで確認し、
  SVG をダウンロードできます。分割したときは複数の図をタブで切り替えられます。
- **v2d タブ**: 画像をドラッグ&ドロップ（またはファイル選択）してアップロードし、
  抽出した YAML・確信度・所見を表示。正解 YAML を指定すると精度（ノード/エッジ F1 ほか）を
  表形式で表示し、「構成図に描き直す」を有効にすると、描き直した図を元画像と並べて比較できます。
- **検証タブ（design lint）**: サンプル選択 / YAML 貼り付けからセマンティック検証を実行し、
  重大度別に色分けした issue 一覧（ルール/内容/対象）を表示。`strict` と `--explain`（理由・修正案）に対応。
- **diff タブ**: 変更前 / 変更後の YAML（サンプルまたは貼り付け）を比較し、構造差分（追加/削除/変更）と
  色分けした**差分図**を表示。`--summarize` で自然言語要約も得られます。
- **設計書タブ（report）**: サンプル選択 / YAML 貼り付けから設計書（Markdown / JSON）を即時生成し、
  プレビュー表示とダウンロードができます。LLM 不要で即時に完結します。
- **履歴ドロワー**: 当該セッションのジョブをサムネイル付きで一覧し、クリックで結果を再表示。
- **v2d → d2v 連携**: v2d の抽出 YAML をワンクリックで d2v タブへ流し込み、そのまま作図。
- **共有リンク**: 現在の d2v パラメータを URL クエリにコピー。開き直すとフォームへ復元されます。

<br>

### 使い方（操作の流れ）

**d2v（YAML → 図）**

1. ヘッダの「**d2v: YAML → 図**」タブを開きます。
2. 「入力トポロジ」で入力方法を選びます。
   - **サンプル**: 同梱の `examples/*.yaml` から選択（「YAML をプレビュー欄に読み込む」で内容確認可）。
   - **ファイル**: 手元の `.yaml` を選択。
   - **貼り付け**: テキストエリアに YAML を直接貼り付け。
3. 「パラメータ」で表記の規約のパス（サーバーの `.env` に `D2V_NOTATION_PATH` があれば空でよい）・線の引き方・モードを設定します（`auto` は規約の `split.max-nodes` に従って分割/1 枚を決めます）。
   - `focus` を選ぶと注目ノード（device-id）とホップ数、`zone` を選ぶとゾーン名を指定できます。
4. 「**▶ 描く**」を押すと、右側に進捗ログが表示されます。
5. 完了後、**画像 / 物差し** のタブで結果を確認し、SVG をダウンロードできます。
   分割したときは上部のタブ（ゾーンの概要・各ゾーン）で図を切り替えられます。

**v2d（画像 → YAML）**

1. ヘッダの「**v2d: 画像 → YAML**」タブを開きます。
2. 構成図の画像（PNG / JPEG）を点線枠へドラッグ&ドロップ、またはファイル選択します。
3. 必要に応じてオプションを設定します。
   - **正解 YAML**（任意）: 貼り付けると抽出精度（ノード/エッジ F1 ほか）を計測します。
   - **構成図に描き直す**: 抽出した YAML を構成図に描き直し、元画像と並べて比較します（描き直しに LLM は使いません）。
4. 「**▶ 画像から YAML を抽出**」を押すと、抽出サマリ（ノード/エッジ/ゾーン/確信度）が表示されます。
5. **YAML / 所見 / 精度 / 元画像・再描画** のタブで結果を確認し、YAML・サイドカー JSON を
   ダウンロードできます。「**この YAML で d2v 図を生成 →**」で d2v タブへ連携できます。

**設計書（report）**

1. ヘッダの「**設計書**」タブを開きます。
2. 「対象トポロジ」で入力方法を選びます。
   - **サンプル**: 同梱の `examples/*.yaml` から選択。
   - **貼り付け**: テキストエリアに YAML を直接貼り付け。
3. 「フォーマット」で **Markdown** または **JSON** を選びます。
4. 「**▶ 設計書を生成**」を押すと、右側に設計書の内容が即時表示されます。
5. 「ダウンロード」リンクでファイルとして保存できます（`.md` / `.json`）。

<br>

### API（スクリプトから利用する場合）

GUI は下記の REST API 上に構築されています。SSE（`text/event-stream`）で進捗を配信します。

| メソッド | パス | 用途 |
|---------|------|------|
| GET | `/api/meta` | プロバイダ・既定値・サンプル一覧 |
| GET | `/api/examples/{name}` | サンプル YAML の内容 |
| POST | `/api/d2v/jobs` | 作図ジョブ作成（JSON。`notation`・`routing`・`no_split`・`focus`・`hops`・`zone`）→ `job_id` |
| POST | `/api/v2d/jobs` | v2d ジョブ作成（multipart 画像）→ `job_id` |
| POST | `/api/validate` | セマンティック検証（同期）→ issue 一覧 |
| POST | `/api/diff` | 意味的 diff（同期）→ 構造差分＋差分図トークン |
| POST | `/api/report` | 設計書生成（同期）→ Markdown / JSON |
| GET | `/api/diff/image/{token}` | 差分図（SVG） |
| GET | `/api/jobs` | ジョブ一覧（履歴） |
| GET | `/api/jobs/{id}` | ジョブ状態・結果メタ |
| GET | `/api/jobs/{id}/events` | 進捗ストリーム（SSE） |
| GET | `/api/jobs/{id}/image?key=…` | 描いた図（SVG） |
| GET | `/api/jobs/{id}/metrics?key=…` | 物差しと注意（JSON） |
| GET | `/api/jobs/{id}/v2d/yaml` | 抽出 YAML（v2d） |
| GET | `/api/jobs/{id}/v2d/sidecar` | サイドカー JSON（v2d） |
| GET | `/api/jobs/{id}/v2d/original` | アップロード元画像（v2d） |
| GET | `/api/jobs/{id}/v2d/rerender` | 構成図に描き直した図（v2d。SVG） |

```bash
# 例: 設計書を Markdown で取得
curl -s -X POST http://127.0.0.1:8000/api/report \
  -H 'Content-Type: application/json' \
  -d '{"source":"example","example":"sample_topology_small.yaml","format":"markdown"}' \
  | python -c 'import sys,json; print(json.load(sys.stdin)["content"])'

# 例: d2v ジョブを投げて job_id を得る
curl -s -X POST http://127.0.0.1:8000/api/d2v/jobs \
  -H 'Content-Type: application/json' \
  -d '{"source":"example","example":"sample_topology_small.yaml","notation":"/path/to/notation.yaml","routing":"auto"}'

# 例: 画像から YAML を抽出（v2d）
curl -s -X POST http://127.0.0.1:8000/api/v2d/jobs \
  -F "image=@images/sample_topology_small.png;type=image/png"
```

<br>

### セキュリティと運用上の注意

- サーバは既定で **`127.0.0.1`（ローカルのみ）** にバインドします。GUI 自体には認証機構は
  ありません。**外部公開する場合は自己責任**で、リバースプロキシによる認証・TLS 終端などを
  前提としてください（信頼できないネットワークにそのまま晒さないでください）。
- 入力にはサイズ上限（貼り付け YAML 1MB / 画像 12MB）とアップロードの拡張子・MIME 検査が
  あり、サンプル参照はディレクトリ外へのアクセスを禁止しています。
- 同時に実行できるジョブ数には上限があります（既定 4 件）。超過時は 429 を返します。
- 生成物はジョブごとに `output/webui/<job_id>/` に隔離して保存されます。
- 状態はプロセス内メモリに保持するため、サーバ再起動で履歴はリセットされます。


<br><br>

## エディタ連携 — フォーカスプレビュー（VS Code 拡張）

規模の大きい YAML を編集していると全体像を見失いがちです。`editor/` に、
**カーソル位置のノード（device）周辺の構成図をライブ表示**する VS Code 拡張を同梱しています。
レンダリングは決定論経路（LLM 不使用）のため即時・無料で、編集のたびに再描画されます。

### 起動手順

**1. 拡張機能のビルド（初回のみ）**

```bash
cd editor && npm install && npm run compile
```

**2. 拡張開発ホストの起動**

`editor/` フォルダを VS Code で開き（`code d2v/editor`）、**F5** を押します。
新しい VS Code ウィンドウ（拡張開発ホスト）が開きます。

**3. サーバーの起動**

拡張開発ホスト側で、コマンドパレット（`Ctrl+Shift+P`）から
**「d2v: サーバーを起動」** を実行します。
VS Code 内のターミナルで `uv run python main.py serve` が自動的に走ります。

> サーバーに接続できないときは VS Code 通知に **「サーバーを起動」** ボタンが表示されます。
> 起動コマンドは設定 `d2v.serverCommand` で変更できます（デフォルト: `uv run python main.py serve`）。

**4. プレビューを開く**

topology YAML を開いた状態で、以下のいずれかでプレビューを起動します。

| 方法 | 操作 |
|------|------|
| キーボード | `Ctrl+Alt+D`（Mac: `Cmd+Alt+D`） |
| タイトルバー | エディタ右上のアイコンボタン |
| コマンドパレット | `d2v: フォーカスプレビューを開く` |

> **自動表示したい場合**: 設定 `d2v.autoOpenPreview` を `true` にすると、
> topology YAML をアクティブにするだけでプレビューが自動的に開きます。

### プレビューの使い方

- カーソルを動かすと、その device 周辺（N ホップ）の図が自動更新されます。
  同じブロック内の移動は再生成をスキップするため、動作が軽快です。
- **カーソル位置ごとのフォーカス対象：**

  | カーソル位置 | 表示対象 |
  |---|---|
  | `physical-layer.device` 内 | そのデバイス 1 台 |
  | `physical-connection` 内 | 両端デバイス 2 台 |
  | `layer2-layer.link-aggregation` 内 | そのデバイス 1 台 |
  | `layer3-layer.layer3-interface-config` / `first-hop-redundancy` / `routing-config` 内 | そのデバイス 1 台 |

- ホップ数スライダー（0〜3）・追従 ON/OFF・図のノードクリックで YAML 定義行へジャンプ。

### 編集支援機能

- **design lint（波線）**: 保存・オープン時にサーバの `/api/lint` を叩き、設計上の問題を該当行に波線表示。
- **補完**: `device-id:`・`interface-id:` の値を既存定義から補完。
- **スニペット**: `d2v-device` / `d2v-interface` / `d2v-connection` でテンプレートを展開。

詳細は [editor/README.md](editor/README.md) を参照してください。

<br><br>

## ライセンス

MIT

<br><br><br><br>

<hr>

<br><br>

# AIが理解しやすいネットワーク設計書の書き方

ネットワーク設計書を AI に読ませる場合、自然な文章だけで説明するよりも、**設計の意図を文章で、確定した値を構造化データで、関係を表で**記述する方が正確です。人間向けの読みやすさを保ちながら、検索・比較・検証・設定生成にも使える文書を目指します。

この章では、RAG（検索拡張生成）や設計レビューに投入しやすいネットワーク設計書の書き方を示します。構成図は人間が全体像を把握するため、YAML は機械が構造を処理するため、設計書は**なぜその構成にしたか、どの状態を正とするかを伝えるため**に使い分けます。

## 5. 記述の基本原則

### 5.1 事実・意図・未確定事項を分ける

AI は、確定値と計画値、観測値と推測値が同じ段落にあると、それらを同じ確度の情報として扱うことがあります。各情報に状態を付け、1つの箇条書きに複数の意味を混ぜないでください。

| 状態 | 用途 | 記述例 |
|---|---|---|
| `confirmed` | 承認済み・実測済みの事実 | `Core-SW01 の Gi1/0/1 は 10.1.1.2/30` |
| `planned` | これから実装する設計値 | `次期増設で Core-SW02 を追加する` |
| `assumption` | 判断の前提 | `ISP 側は MTU 1500 と仮定する` |
| `unknown` | 未確認・未決定 | `回線の切替時間は未確認` |
| `deprecated` | 廃止予定・現行では使用しない | `旧 VLAN 90 は 2026-10-01 に廃止` |

「たぶん」「必要に応じて」「適切に」のような表現は、条件・判断者・期限を補足できない限り避けます。値が不明な場合は推測せず、`unknown` として確認事項に記録します。

### 5.2 1つの対象に1つの安定した ID を付ける

表示名は変更される可能性がありますが、`device_id`、`interface_id`、`connection_id`、`subnet_id`、`vlan_id` は設計書全体で一意にします。文章、表、YAML、構成図で同じ対象を指すときは必ず同じ ID を使います。

```yaml
device_id: core-sw-01
device_name: Core L3 Switch 01
status: confirmed
```

「コアスイッチ」「Core01」「Core-SW-1」のように同じ機器を複数の呼び方で表すと、AI は別機器として数えたり、差分の対応付けに失敗したりします。略称を使う場合は、文書冒頭の用語集で定義してください。

### 5.3 関係は文章ではなく表または構造化データで表す

「Core-SW01 から FW01 を経由して DMZ に接続する」といった文章だけでは、方向、ポート、IP、経由条件が曖昧です。接続は少なくとも両端を同じ行に置きます。

```yaml
network-model:
  physical-layer:
    physical-connection:
      - connection-id: fw-01__dmz-sw-01
        endpoint:
          - device-id: fw-01
            interface-id: GigabitEthernet0/2
          - device-id: dmz-sw-01
            interface-id: GigabitEthernet0/1
        cable-type: SMF
        length-meters: 30
```

これは `yang/iida-network-model.yang` の `physical-layer/physical-connection` に対応する記述です。`connection-id`、`device-id`、`interface-id` は YANG のキー名に合わせ、接続の両端は `endpoint` の2要素で表します。セグメント、VLAN、ファイアウォールポリシーなどの論理情報は物理接続の属性に追加せず、それぞれ `layer3-layer`、`layer2-layer`、または対応するポリシーモデルで別に記述します。

「接続されている」「冗長化されている」だけで終わらせず、**何と何が、どのインターフェースで、どの条件を共有するか**を記録します。

### 5.4 1つの事実を1箇所だけの正本にする

IP アドレス、VLAN、ポート名などを本文・表・YAMLに個別入力すると、更新漏れが起きます。正本を `iida-network-model` YAML に置く場合は、設計書には「YAML のどの ID を参照するか」を書き、`report` で台帳を生成します。設計意図や運用手順のように YAML で表せない内容だけを本文に持たせます。

```bash
python main.py validate -i topology.yaml
python main.py report -i topology.yaml -o design.md
```

生成物には生成元ファイル、生成日時、コミット ID、検証結果をメタデータとして添えると、AI が古い設計書を現行仕様として扱うリスクを下げられます。

## 6. 推奨する設計書の構成

文書の先頭に短いメタデータを置き、その後に「目的 → 前提 → 全体構成 → 詳細 → 検証 → 変更履歴」の順で記述します。各章は単独で検索されても意味が通るよう、対象サイト・対象バージョン・状態を明記します。

```markdown
# ネットワーク設計書: 東京オフィス

document_id: netdesign-tokyo-001
document_type: network-design
schema: iida-network-model
status: approved
version: 1.2.0
effective_date: 2026-09-01
owner: Network Team
scope: [wan-edge, core, dmz, office]
source_of_truth: examples/tokyo.yaml
related_diagram: output/tokyo/best.svg
keywords: [OSPF, VRRP, LACP, VLAN, DMZ]

## 1. 目的と適用範囲

### 目的
- 東京オフィスの社内 LAN と DMZ を分離する。
- コアスイッチ障害時も office VLAN のデフォルトゲートウェイを維持する。

### 適用範囲外
- ISP 契約、回線料金、サーバ上のアプリケーション設定は対象外。

## 2. 前提・制約・未解決事項

| 種別 | ID | 内容 | 状態 | 確認期限 | 担当 |
|---|---|---|---|---|---|
| 前提 | ASM-001 | ISP 回線の MTU は 1500 | assumption | 2026-09-15 | ISP |
| 未解決 | OPEN-001 | 切替時の想定停止時間 | unknown | 2026-09-20 | Network Team |

## 3. 設計判断

| 判断 ID | 判断 | 理由 | 却下した代替案 |
|---|---|---|---|
| DEC-001 | DMZ と office の境界に fw-01 を置く | east-west 通信を検査するため | L3 スイッチで直接ルーティング |

## 4. トポロジとアドレス設計

<!-- 機器・接続・VLAN・サブネットは YAML を正本とする。 -->

## 5. 通信要件とセキュリティポリシー

| ルール ID | 送信元 | 宛先 | プロトコル/ポート | 許可/拒否 | 経由 | 根拠 |
|---|---|---|---|---|---|---|
| FW-001 | office | dmz | TCP/443 | allow | fw-01 | Web公開要件 |

## 6. 可用性・障害時の振る舞い

| 障害対象 | 期待する振る舞い | 影響範囲 | 復旧条件 |
|---|---|---|---|
| core-sw-01 | VRRP が core-sw-02 に移行 | office VLAN の通信が一時中断 | core-sw-01 復旧後に preempt |

## 7. 検証結果と受入条件

| 検証 ID | コマンド/観点 | 期待結果 | 結果 | 実施日 |
|---|---|---|---|---|
| VAL-001 | `python main.py validate -i topology.yaml` | error 0 | passed | 2026-09-01 |

## 8. 変更履歴

| バージョン | 日付 | 変更内容 | 変更理由 | 承認者 |
|---|---|---|---|---|
| 1.2.0 | 2026-09-01 | DMZ セグメントを追加 | Web サービス移設 | Network Lead |
```

### 6.1 設計判断を独立した表にする

構成図や設定値から「なぜそうしたか」は推測できません。重要な判断には `decision_id` を付け、理由、制約、代替案、影響を明記します。AI にレビューさせるときも、単なる設定ミスと設計上のトレードオフを区別できます。

### 6.2 通信要件は送信元・宛先・条件・経由を固定列で書く

ファイアウォールやルーティングの要件は、「DMZ から内部へ必要な通信を許可」のように書かず、セレクタを分解します。`any` を使う場合は、意図したものか、期限付きの暫定設定かを明記します。

### 6.3 可用性は「冗長化済み」ではなく障害シナリオで書く

機器、リンク、電源、経路のどれを失っても、どの通信が残るかを記載します。SPOF が残る場合は、欠陥として隠さず `risk_id`、影響、受容者、解消予定日を付けます。d2v の `validate` で検出できる SPOF や分断リンクも、設計書の受入条件に含めます。

## 7. AIに誤読させない書式ルール

- 見出しは対象と粒度を表す名詞で付ける（例: `## DMZ ゾーンの通信要件`）。
- 1行に1つの主張を書く。複数条件は表の列または YAML のキーに分ける。
- 単位とマスク長を省略しない（`10 Gbps`、`10.1.0.0/30`、`1500 bytes`）。
- IP、VLAN、ASN、ポート番号、タイマーはバッククォートで囲み、数値を文章中で曖昧にしない。
- 表のセル内に別の表や長い段落を入れず、詳細は ID で別節へリンクする。
- 「上記」「前述」「同様に」だけで参照せず、対象 ID を繰り返し書く。
- 略語は初出で定義する（`SPOF (Single Point of Failure)`）。
- 削除した対象を文書から黙って消さず、`deprecated` または変更履歴に残す。
- 機密情報（共有鍵、秘密鍵、個人情報）は記載せず、保管場所や Secret ID だけを参照する。

## 8. 構成図・YAML・設計書の役割分担

| 媒体 | 得意なこと | 正本にしないもの |
|---|---|---|
| YAML | ID、属性、接続、IP、VLAN、機械検証 | 長い背景説明、判断理由 |
| 構成図 | ゾーン、経路、境界、全体の把握 | 正確な値の唯一の保存場所 |
| Markdown 設計書 | 目的、制約、判断、要件、障害時の振る舞い | YAML と重複する手入力の台帳 |

推奨フローは、設計値を YAML に反映し、`validate` で検証し、`report` で台帳を生成し、d2v で図を更新することです。図から設計値を復元する場合は v2d を使い、抽出結果をそのまま正本にせず、確信度の低い項目をレビューしてから採用します。

## 9. 提出前チェックリスト

- [ ] `document_id`、バージョン、状態、対象範囲、正本の場所がある
- [ ] 機器・IF・接続・VLAN・サブネットに一意な ID がある
- [ ] `confirmed`、`planned`、`assumption`、`unknown` が区別されている
- [ ] すべての接続に両端の device ID と interface ID がある
- [ ] 通信要件に送信元、宛先、プロトコル/ポート、許可/拒否、経由がある
- [ ] 冗長化の説明に障害対象、影響範囲、復旧条件がある
- [ ] 未解決事項に担当者と確認期限がある
- [ ] `python main.py validate -i topology.yaml` を実行し、結果を記録している
- [ ] `report` で生成した台帳と構成図の対象範囲が一致している
- [ ] 秘密情報や推測値を設計書に混入させていない
