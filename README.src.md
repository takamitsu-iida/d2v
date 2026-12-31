# d2v ソースコード解説

`d2v`（Diagram to Vision）のソースコードの構成と、各モジュールの役割・中の作りを説明します。
使い方は [README.md](README.md) を見てください。

d2v には次の機能があります。

| 機能 | 入力 → 出力 | LLM |
|------|-------------|-----|
| **構成図**（`d2v.diagram`） | トポロジ YAML ＋ 表記の規約 → SVG | 使わない |
| **validate** | トポロジ YAML → 設計上の問題の一覧 | `--explain` のときだけ |
| **diff** | 2 つのトポロジ YAML → 構造の差分・差分図・影響範囲 | `--summarize` のときだけ |
| **report** | トポロジ YAML → 設計書（Markdown / JSON） | 使わない |
| **v2d**（おまけ） | 構成図の画像 → トポロジ YAML の下書き | 使う（画像の読み取り） |
| **Web GUI** | 上の機能をブラウザから実行 | 機能による |
| **エディタの拡張**（`editor/`） | VS Code で編集中の YAML → プレビュー | 使わない |

構成図は決定論のレイアウトで描きます。同じ入力からは同じ SVG が出ます。Graphviz は使いません。

## 全体の構成

```mermaid
flowchart TD
    subgraph UI[使う側]
        CLI[main.py<br/>CLI]
        WEB[web/app.py<br/>FastAPI と画面]
        EXT[editor/<br/>VS Code 拡張]
    end
    CLI --> SVC[web/service.py<br/>CLI と Web に共通の処理]
    WEB --> JOBS[web/jobs.py<br/>ジョブと SSE]
    JOBS --> SVC
    EXT --> SRV[diagram/serve.py<br/>プレビューの軽いサーバー]
    SRV --> PRV[diagram/preview.py<br/>カーソルの行から図を選ぶ]
    WEB --> PRV
    SVC --> PARSE[parser.py<br/>YAML を読む]
    SVC --> DIA[diagram/<br/>構成図]
    PRV --> DIA
    SVC --> VAL[validator.py]
    SVC --> DIFF[diff.py]
    SVC --> DOC[docgen.py]
    SVC --> V2D[v2d/<br/>画像 → YAML]
    DIFF --> DIA
    V2D -.-> LLM[llm/<br/>OpenAI / Azure / Anthropic / Ollama]
    VAL -.-> LLM
    DIFF -.-> LLM
```

設計の要点は 3 つです。

- **処理は `web/service.py` に集める。** CLI（`main.py`）と Web（`web/app.py`）は、引数を組み立てて `service` を呼ぶだけです。同じ処理を 2 か所に書きません。
- **構成図（`d2v.diagram`）は単独で使える。** 依存は PyYAML だけで、`d2v` のほかのモジュール・LLM・FastAPI を読み込みません。configbrain2 とエディタの拡張は、このパッケージだけを使います。
- **色・形・線の種類はコードに書かない。** すべて表記の規約（`notation.yaml`）から読みます。

## ディレクトリ構成

```
main.py                     ← CLI（構成図・v2d・validate・diff・report・serve）
src/d2v/
├── config.py               ← 設定（.env / 環境変数）
├── errors.py               ← 例外の階層
├── parser.py               ← トポロジ YAML を読む（TopologyModel）
├── progress.py             ← 進捗のイベント（CLI と Web に共通）
├── prompts.py              ← プロンプトのファイルを読む
├── validator.py            ← セマンティック検証（design lint）
├── diff.py                 ← 構造の差分・差分図・影響範囲
├── docgen.py               ← 設計書の生成
├── edit_assist.py          ← カーソルの行から機器を決める（Web の /api/focus/resolve）
├── _graph_utils.py         ← 無向グラフの関節点と橋（validator と diff が使う）
├── diagram/                ← 構成図（決定論。依存は PyYAML だけ）
│   ├── __init__.py         ← 口: load_notation / render / views など
│   ├── __main__.py         ← python -m d2v.diagram（SVG・位置・物差しを書く）
│   ├── semantics.py        ← 意味付け: 段・冗長の組・LAG・端末のまとめ
│   ├── layout.py           ← 配置: 行に置き、交差を減らし、座標を決める
│   ├── ortho.py            ← 直交の配線・線の ID の置き場所・線のパス
│   ├── linelabels.py       ← 直線の配線の、線の ID の置き場所（重なるときだけずらす）
│   ├── ports.py            ← インタフェース名の書き方（チップ）
│   ├── svg.py              ← 描画: 配置と規約から SVG を書く
│   ├── metrics.py          ← 物差し: 交差・重なり・線の長さ・動いた量
│   ├── layers.py           ← レイヤーの重ね（L2・L3・routing・VRF）
│   ├── l2notes.py          ← L2 の図の札（主・ルート）と、番号にしたトランクの VLAN
│   ├── laynotes.py         ← レイヤーの図の収まらない文字を、印（SVI①）と凡例の下の表にする
│   ├── wide.py             ← 広域の図（拠点と回線。路線図風）
│   ├── overlays.py         ← オーバーレイの図（IPsec・SD-WAN・L3VPN・EVPN と、それを運ぶ網）
│   ├── concept.py          ← 構想の図（拠点の型）
│   ├── floors.py           ← フロアの 2.5D
│   ├── preview.py          ← エディタのプレビュー（カーソルの行から図を選ぶ）
│   ├── serve.py            ← プレビューの軽いサーバー
│   └── synth.py            ← 合成の大きなモデル（物差し用）
├── llm/                    ← LLM のプロバイダーの切り替え
│   ├── __init__.py         ← get_llm()
│   ├── base.py             ← LLMClient（chat / chat_with_images）
│   ├── openai_client.py
│   ├── azure_openai_client.py
│   ├── anthropic_client.py
│   └── ollama_client.py
├── v2d/                    ← 画像 → YAML
│   ├── preprocess.py       ← 画像の検証と正規化
│   ├── schema.py           ← 中間表現（ExtractedDiagram）
│   ├── extractor.py        ← vision LLM で画像 → 中間表現
│   ├── refine.py           ← 抽出の結果の整合を直す
│   ├── converter.py        ← 中間表現 → iida-network-model
│   └── pipeline.py         ← 一連の流れ
└── web/                    ← ブラウザの GUI
    ├── app.py              ← FastAPI のルーティングと入力の検証
    ├── service.py          ← CLI と Web に共通の処理
    ├── jobs.py             ← ジョブの管理と SSE
    ├── events.py           ← ジョブの状態とイベントの JSON 化
    └── static/             ← 画面（index.html / app.js / style.css）
editor/                     ← VS Code 拡張（TypeScript）
prompts/                    ← LLM に渡すプロンプト（v2d-extract・design-lint・diagram-diff）
examples/                   ← サンプルのトポロジとポリシー
images/                     ← サンプルを描いた図
tests/                      ← pytest（tests/fixtures/notation.yaml はテスト用の表記の規約）
scripts/check_configbrain.sh ← configbrain2 の、d2v を使うテストを回す
yang/                       ← iida-network-model の YANG（git のサブモジュール）
```

## `diagram/` — 構成図

構成図を描く本体です。処理は 4 段で、前の段の結果だけを次の段が使います。

```mermaid
flowchart LR
    M[モデル<br/>YAML の辞書] --> S[semantics.build<br/>意味付け]
    N[notation.yaml<br/>表記の規約] --> S
    S -->|SiteGraph| L[layout.layout<br/>配置]
    P[保存した位置] --> L
    L -->|Placement| R[svg.render_svg<br/>描画]
    N --> R
    L --> X[metrics.measure<br/>物差し]
    R --> D[Diagram<br/>svg・positions・metrics・warnings]
    X --> D
```

### `__init__.py` — 口

外から使う関数はここにあります。

- `load_notation(src)`: 表記の規約を読む。足りないキーがあれば `ValueError`。
- `render(model, notation=…, …)`: 図を 1 枚描いて `Diagram` を返す。`view` で図の種類を選ぶ。
- `views(model, notation=…)`: 描く図の一覧。機器の数が規約の `split.max-nodes` を超え、ゾーンが 2 つ以上あれば、ゾーンの概要とゾーンごとの図に分ける。
- `site_ids` / `layers_of` / `has_layer` / `floor_views` / `has_concept`: モデルから、描ける拠点・レイヤー・フロア・構想を調べる。

`render` の `view` と、使うモジュールの対応は次のとおりです。

| `view` | 図 | 処理 |
|--------|----|------|
| `site`（既定） | 拠点（またはモデル全体）の図 | `semantics.build` → `layout` → `svg` |
| `zones` | ゾーンの概要 | `semantics.zone_overview` で絞ってから同じ |
| `zone` | 1 つのゾーンの図 | `semantics.restrict` で絞ってから同じ |
| `device` | 機器の周りの図 | `semantics.neighborhood` で絞ってから同じ |
| `floor` | 1 フロアの 2D の図 | `semantics.restrict_floor` で絞ってから同じ |
| `floors` | フロアの 2.5D | `floors.render_floors` |
| `wide` | 広域の図 | `wide.render_wide` |
| `concept` | 構想の図 | `concept.render_concept` |

`Diagram` は `svg`（文字列）、`positions`（次に渡す位置）、`metrics`（物差し）、`warnings`（推測した段など）を持ちます。

### `semantics.py` — 意味付け

モデルから、図に描く「意味」を決めます。座標は扱いません。結果は `SiteGraph` です。

- **`Node`**: 機器、まとめた端末（`aggregate`）、外の網（`external`）。段（`tier`）、ゾーン、冗長の組、L3 かどうかを持つ。
- **`Link`**: 線。種類（`physical`・`lag`・`wan-primary`・`wan-backup`・`tunnel`・`management`）、帯域、両端のインタフェース名を持つ。
- **`SiteGraph`**: ノード、線、冗長の組（A 系・B 系）、規約の段の順。

決めることは次の 4 つです。

- **段**: 規約の `tiers`（役割・機器の種類 → 段）に従う。決まらない機器は名前のヒントと接続から推測し、`guessed` の印を付ける（図では `?` の印）。
- **冗長の組**（`_pairs`）: 決め手の強い順に、MLAG の peer、HSRP / VRRP の同じ仮想 IP、同じ段・種類・役割で互いにつながる 2 台、同じ相手を持つ 2 台、名前の末尾の番号だけが違う 2 台。ID の自然な順で先の方が A 系。
- **LAG**: 同じ 2 台の間の LAG のメンバーは、1 本の線（`kind="lag"`、`members` に本数）にする。
- **端末のまとめ**（`_aggregate`）: 同じ機器につながる同じ種類の端末は、規約の `aggregate.endpoint.min` 以上あれば 1 つ（×N）にする。

図を絞る関数もここにあります。`restrict`（1 つのゾーン。外の相手は「→ ゾーン名」の印にまとめる）、`zone_overview`（ゾーンを 1 つのノードに）、`neighborhood`（機器の周り）、`restrict_floor`（1 フロア）。

### `layout.py` — 配置

`SiteGraph` から座標を決めます。杉山法（段に分けた配置）の簡略版です。段は意味付けで決まっているので、段の割り当ての計算はしません。結果は `Placement`（ノードの中心、線の折れ点、行、短い ID、保存する位置）です。

`layout()` は線の引き方（`routing`）を決めて `_layout()` を呼びます。`auto` は、描く線が `auto_max_links`（既定 25。規約の `layout.auto-max-links`）までなら直交、超えたら直線です。直交は線の数だけ行の間を広げるので、膨らむかどうかは機器の数より線の数で決まります。

`_layout()` の手順は次のとおりです。

1. **行に分ける**: 段ごとに機器を集める。管理の帯（`band`）の機器は別にする。
2. **並べる**: 重心法で、上から下・下から上を `SWEEPS` 回くり返し、交差を減らす。冗長の組は 1 つの塊として動かす。
3. **ゾーンをまとめる**: 同じ段の中で、同じゾーンの機器を隣に寄せる。
4. **折り返す**: 段の機器が規約の `layout.max-per-row` を超えたら、同じ段の中で行を折り返す。組は分けない。
5. **座標を決める**: 行ごとに左から詰め、上の段の相手の真下に寄せる。
6. **そろえる**（直交のときだけ。`_align`）: 機器を、上下の相手の線の出口の真上・真下へ寄せる。
7. **線を引く**: 直線なら `_routes` と `_detour`、直交なら `ortho.route`。
8. **短い ID を振る**（`_ids`）: 線に `L001`、名前が 12 文字を超える機器に `N001`。保存した位置にあるものは変えない。

`_align` は、行ごとに次の問題を解きます。寄せたい位置は、相手ごとの「線がまっすぐになる x」の中央値です。行の中の順番・最小の間隔・組の隣り合わせを保ったまま、寄せたい位置との差の 2 乗の和が最小になる位置を求めます（順序つきの回帰。隣どうしをまとめていく方法で解く）。寄せるとポートの並びが変わりうるので、`ALIGN_ROUNDS` 回まで引き直し、折れ点が最も少ない配置を採ります。

**保存した位置**（`positions`）を渡すと、並べ替えと `_align` はしません。保存した機器は同じ位置に置き、新しい機器だけを空いている所に置きます（`_keep_saved`）。`pinned` の付いた位置は、計算の結果より優先します。

ただし直交で、渡された位置に `aligned` の印が無いとき（直線で描いた図の位置など）は、並びの順だけを保存した位置から受け継ぎ、`pinned` の無い機器を `_align` で寄せ直します。`pinned` の機器は動かさず、その相手を固定した位置の真上・真下へ寄せます（同じ行にある固定した機器は、左右の機器が越えない壁にします）。直交で描いた位置には `aligned: true` を付けて返すので、次に描くときは動かしません。

### `ortho.py` — 直交の配線

機器の位置が決まった後に、線を縦・横・縦で引きます。口は `route(g, pos, row_ys, fixed, …)` で、結果は `Ortho`（広げた後の座標、線の折れ点、行の y の対応）です。

```mermaid
flowchart TD
    A[1. 線ごとの形を決める<br/>どの隙間を通るか・段を飛ばすなら通り道] --> B[2. 機器の辺ごとにポートを並べる<br/>相手の x の順に等間隔]
    B --> C[3. 通り道を空いている所へずらす]
    C --> D[4. 隙間ごとにレーンを割り当てる]
    D --> E[5. 入りきらない隙間は行を下へ広げる]
    E --> F[6. 折れ点を出す]
```

- **隙間とレーン**: 行と行の間を、線の横の区間が通る帯にする。帯の中を `PITCH`（10）間隔のレーンに分ける。機器の辺からレーンまでは `RESERVE`（40）空ける（ポートのチップの分）。
- **レーンの順**（`_lanes`）: 座標ではなく関係で決める。ある線の縦の区間が、別の線の横の区間を横切らない順にする。両立しない組は、制約の少ない線から置く。横の区間が重ならない線は同じレーンに入れる。
- **重なりを解く**（`_untangle`）: たすき掛けで上下の出口の x がそろうと、上下の順が輪になり、別の線の縦の区間が同じ所を通ってしまう。その隙間だけ、片方の線を口の近くで 1 段ずらし（`DOGLEG`）、交わりを 1 回にする。重なりの無い隙間は何も変えない。
- **冗長の組の対称**: A 系へ行く線と B 系へ行く線は、ほかの線の順を崩さない範囲で同じレーンにそろえる。
- **段を飛ばす線の通り道**（`_column`）: 間の段の機器に当たらない縦の通り道（機器の真下、機器の間、段の外）から 1 本選ぶ。遠回りの長さに、交わる線 1 本あたり `CROSS_W`（300）を足して比べる。ほかの段を飛ばす線の通り道が決まった後で、2 回選び直す。
- **機器の幅**（`node_widths`）: ポートが辺に並びきらない機器は、配置の前に幅を広げる。
- **対象外**: 同じ行の隣どうしの線、管理の帯の機器の線、人が固定した機器の線は、直線のときと同じ引き方のまま。

配線のほかに、描画が使う 2 つの部品があります。

- **`LabelPlacer`**: 線の ID の置き場所を決める。候補（横の区間の上、縦の区間の右・左、その外側、縦書き、線のすぐ上・下）を順に試し、ほかの線・機器・先に置いた文字と重ならない最初の所を採る。空きが無ければ、先に置いた文字を 1 つどかして両方とも置ける所を探し（`place_all`）、それも無ければ、重なりの最も少ない所。図の左右へはみ出す所と、文字の白抜きがまたぎの弧に掛かる所も避ける。
- **`path_d`**: 折れ点の列から SVG のパスを作る。折れ点を半径 `CORNER`（6）で丸め、横の区間がほかの線の縦の区間と交わる所は、半径 `HOP`（4）の弧でまたぐ。

### `ports.py` — インタフェース名の書き方

直交の図では、インタフェース名を機器の辺に小さな札（チップ）で並べます。配置と描画の両方が使うので、別のモジュールにしてあります。

- `short_if`: 名前を短くする（`GigabitEthernet1/0/1` → `Gi1/0/1`）。
- `common_prefix`: 1 つの辺の名前に共通する頭（`Gi1/0/`）。頭は 1 回だけ書き、チップには残りを書く。
- `side_layout`: 1 つの辺の名前から、共通の頭・出口の間隔・その辺に要る幅を出す。

### `svg.py` — 描画

`Placement` と表記の規約から SVG を書きます。口は `render_svg(g, pl, notation, overlay=…, layer=…)` です。

- **形** = 機器の種類（規約の `shapes`）。**色** = 図ごとに 1 つの意味（拠点の図ではゾーン）。
- **線の種類** = リンクの種類（規約の `links`）。**太さ** = 帯域（規約の `line-width`）。
- **状態**は枠と印（規約の `status-marks`）。`overlay` で機器ごとに `{"status": [...], "note": ...}` を渡す。`overlay["@links"]` に `{connection-id: "added" | "removed"}` を渡すと、線を状態の色にする（外す線は破線）。差分図が使う。
- **凡例**は、その図で使った表現だけを載せる。規約の版も書く。
- 要素に `data-host`・`data-link`・`data-status` を付ける。使う側（configbrain の画面、エディタの拡張）が、クリックやツールチップを付けられる。

直交のときは、線のパスに `ortho.path_d`、線の ID の位置に `ortho.LabelPlacer` を使います。直線のときは折れ線のままです。直線の線の ID は、線の真ん中の右下に置きます。ID どうし（添えたレイヤーの値も含む）が重なるときだけ、`linelabels.place` が線に沿ってずらします。ほかの ID、機器・インタフェース名・LAG の印、線の順に避け、ずらした文字は縁を白く抜きます。重なりの無い図は変わりません。

### `metrics.py` — 物差し

配置の良し悪しを数えます。`measure(g, pl)` は、段の順の違反、冗長の組の違反、線の交差、ノードの重なり、線が機器を通る数、線の長さを返します。`stability(before, after)` は、2 つの保存した位置を比べて、機器の動いた量を返します。

テストは、この数で配置の規則（段の順、A 系が左、機器が重ならない、保存した位置から動かない）を確かめています。

### そのほかの図

- **`layers.py`**: 拠点の図と同じ配置の上に、1 つのレイヤーを色で重ねる。`l2`（VLAN）、`l3`（サブネット・SVI・仮想 IP）、`routing`（OSPF・IS-IS・BGP・SD-WAN）、`vrf:<名前>`（L3VPN）。モデルの値だけを読み、推測しない。
- **`l2notes.py`**: L2 の図の文字を短くする。規約の `layers.l2.link-max-chars` を超えるトランクは `T①` のような番号にし、中身を凡例の下の表に書く。役割の印（ゲートウェイの主・STP のルート。規約の `role-marks`）は、機器の名前の下の札にする。どの機器が主・ルートかは d2v では決めず、呼び出し側が `render(notes={"marks": …, "undecided": …})` で渡す。札の高さの分だけ、下の段を下げて描く（保存する位置は変えない）。
- **`laynotes.py`**: どのレイヤーにも共通の、文字の収め方。機器の名前の下（2 行。フロアの 2.5D は 1 行）に収まる値はそのまま書き、収まらなければ、長いものから `SVI①`・`HSRP①`・`Lo①` のような印にして、中身（VLAN・アドレス・仮想 IP）を凡例の下の表に全部書く。線の文字は 26 文字を超えたら `NW①` などにする。同じ種類で同じ中身は同じ番号。途中で切って「…」にはしない。中身は `layers.py` が `LayerInfo.details` で渡す（無ければ、先頭の語を印の名前にする）。機器の文字の行数だけ、下の段を下げて描く（`svg._room_below`）。
- **`wide.py`**: 広域の図。ノードは拠点、線は WAN の回線。キャリアの網を横に走る線路として描き、拠点を地域の枠に入れて上下に並べる（路線図風）。同じ条件の拠点が多ければ ×N にまとめ、横に長ければ折り返す。
- **`overlays.py`**: オーバーレイの図（`view="overlay"`、`overlay_id`）。`overlay_views()` が描けるものの一覧を、`overlay_graph()` がモデルから終端・線路（トンネル）・アンダーレイを取り出し、`render_overlay()` が描く。L3VPN と EVPN のアンダーレイは、両端がグローバルの表の L3 の口である線をたどり、行き止まりの機器を落として決める。`render` の引数 `overlay`（機器の状態）とは別のもの。
- **`concept.py`**: 構想の図。ノードは拠点の型。型ごとに、最も多い「つなぎ方」を標準とし、標準と違う拠点を注意に出す。
- **`floors.py`**: フロアの 2.5D。建物ごとにフロアの面を斜めにして積む。面の中は 2D のまま。
- **`synth.py`**: 合成の大きな企業網のモデルを作る（`python -m d2v.diagram.synth 300`）。乱数は使わない。広域の図の物差しに使う。

### `preview.py` と `serve.py` — エディタのプレビュー

- **`preview.py`**: YAML の本文とカーソルの行から、描く図を選んで描く。機器の中なら機器の周りの図、`sites/site` の中なら拠点の図、`site-type` の中なら構想の図、回線や地域の中なら広域の図、`sites/overlay`・`vrf`・`evpn-vxlan` の中ならオーバーレイの図。`focus()` は、カーソルの機器から `hops` 本の線でたどれる相手の図（フォーカスプレビュー）。
- **`serve.py`**: `preview` を HTTP で呼べるようにした軽いサーバー（`python -m d2v.diagram.serve --notation …`）。標準ライブラリの `http.server` だけで動き、127.0.0.1 で待ち受ける。線の引き方は、要求の `routing`、起動時の `--routing`、規約の `layout.routing` の順に優先する。`/api/health` は、起動したときのコードの印と今の印を返す（拡張が、コードが変わったことを知って起動し直す）。

## `main.py` — CLI

`main()` が `sys.argv[1]` を見て、サブコマンドへ振り分けます。

| サブコマンド | 関数 | 処理 |
|--------------|------|------|
| （なし） | `run_d2v()` | 構成図を描く。`service.run_d2v_job()` を呼ぶ |
| `v2d` | `run_v2d()` | 画像 → YAML。`service.run_v2d_job()` |
| `validate` | `run_validate()` | セマンティック検証。`validator.validate()` |
| `diff` | `run_diff()` | 差分と差分図。`diff.compare()`・`diff.render_diff_diagram()` |
| `report` | `run_report()` | 設計書。`docgen.extract()`・`to_markdown()` / `to_json()` |
| `serve` | `run_serve()` | Web GUI を uvicorn で起動（既定は 127.0.0.1） |

表示には `rich` を使います。`_cli_progress()` が `service` の進捗のイベントを受けて見出しを出し、`_print_job_summary()` が最後に図ごとの物差しの表を出します。

ライブラリの層は `sys.exit` を呼ばず、`errors.py` の例外（`D2VError` とその子）を投げます。`main.py` はそれを捕まえて赤字で表示し、終了コード 1 で終わります。

## `web/service.py` — CLI と Web に共通の処理

- **`resolve_notation(path)`**: 表記の規約を読む。`path` が無ければ設定 `D2V_NOTATION_PATH`。どちらも無ければ `D2VJobError`。
- **`run_d2v_job(params, progress)`**: 構成図を描く。`D2VParams`（入力・出力先・規約・線の引き方・拠点・分割しない・まとめない・`focus`・`hops`・`zone`）から、次のどれかを選ぶ。

  | モード | 条件 | 描く図 |
  |--------|------|--------|
  | `focus` | `focus` がある | 機器の周りの図 1 枚 |
  | `zone` | `zone` がある | 指定したゾーンごとに 1 枚 |
  | `overlay` | `overlay` がある | 指定したオーバーレイごとに 1 枚（空なら全部） |
  | `split` | `views()` が 2 枚以上を返す | ゾーンの概要とゾーンごとの図 |
  | `single` | それ以外 | 1 枚 |

  図は `<出力先>/<入力の名前>_<図の key>.svg` に書く。結果は `D2VJobResult`（`DiagramOutput` のリスト。図ごとに SVG のパス・物差し・注意）。
- **`run_v2d_job(…)`**: 画像から YAML を抽出し、求められれば構成図に描き直す。
- **`ValidateHandler` / `DiffHandler` / `LintHandler` / `ReportHandler`**: Web の API から呼ぶ、検証・差分・lint・設計書の処理。

進捗は `progress.ProgressEvent` を `emit` します。段階は `topology`（読んだ）、`plan`（何枚描くか）、`diagram_start`・`diagram_done`（図ごと）、`job_done` です。CLI は `rich` の表示に、Web は SSE に流します。

## `web/` — ブラウザの GUI

バックエンドは FastAPI、画面はビルドの要らない静的なページ（素の JavaScript）です。

- **`app.py`**: ルーティングと入力の検証（大きさの上限、拡張子と MIME、パスのたどり防止）。主な API は次のとおり。

  | API | 内容 |
  |-----|------|
  | `POST /api/d2v/jobs` | 構成図のジョブを作る |
  | `POST /api/v2d/jobs` | v2d のジョブを作る（画像のアップロード） |
  | `GET /api/jobs/{id}` ・ `/events` | 状態、進捗の SSE |
  | `GET /api/jobs/{id}/image` ・ `/metrics` | 図（SVG）、物差し |
  | `GET /api/jobs/{id}/v2d/…` | v2d の YAML・サイドカー・元の画像・描き直した図 |
  | `POST /api/validate` ・ `/api/lint` | 検証、design lint |
  | `POST /api/diff` ・ `GET /api/diff/image/{token}` | 差分、差分図 |
  | `POST /api/report` | 設計書 |
  | `POST /api/diagram/preview` ・ `/api/focus/preview` | エディタのプレビュー（`serve.py` と同じ処理） |
  | `GET /api/meta` ・ `/api/examples/{name}` | 画面の初期値、サンプル |

- **`jobs.py`**: メモリ上の `JobRegistry` と `Job`。ジョブは `ThreadPoolExecutor` の別のスレッドで実行する。進捗は `threading.Condition` とイベントのリストで SSE に渡すので、後からつないでも全部のイベントを受け取れる。同時に動かせる数は設定 `webui_max_active_jobs` で、超えると `JobBusyError`（HTTP 429）。成果物は `output/webui/<job_id>/` に分ける。
- **`events.py`**: ジョブの状態（`queued`・`running`・`succeeded`・`failed`）と、イベントの JSON 化。
- **`static/`**: 画面。`app.js` がフォーム、`EventSource` による SSE の受信、結果の表示、履歴を受け持つ。

## `parser.py` — トポロジ YAML を読む

- **`TopologyModel`**: 読んだトポロジ。`devices`・`connections`・`subnets`・`device_map`・`lags` と、YAML そのままの `raw` を持つ。構成図には `raw` を渡す（`d2v.diagram` は辞書を直に読む）。
- **`load_model(path)`**: YAML を読んで `TopologyModel` を返す。必須の項目が無ければ `TopologyParseError`。
- **`build_text(…)`**: 機器・接続・サブネットを文章に整える。`validate --explain` が LLM に渡し、作図のジョブが進捗のイベント（読んだトポロジ）に載せる。

`validator`・`diff`・`docgen` は `TopologyModel` を使い、`d2v.diagram` は `raw`（辞書）を使います。

## `validator.py` — セマンティック検証

スキーマの検証を超えて、設計そのものの妥当性を調べます。検出は決定論です。

- **ルールの登録**: `@rule` を付けた関数が 1 つのルール。`validate(model, policies=…)` が全部を実行して `ValidationReport`（`ValidationIssue` のリスト）を返す。
- **構造と一意性**: 端点の欠けた接続、存在しない機器・インタフェースへの参照、自己ループ、ID の重複、重複した接続。
- **L3 の整合**: IP アドレスの重複、サブネットの重なり、サブネットに属さないアドレス、P2P リンクの両端の不一致。
- **到達性と冗長性**: 孤立した機器、単一障害点（関節点）、橋のリンク。`_graph_utils` の Tarjan の DFS で求める。並行のリンク（LAG）は橋に数えない。
- **ポリシー**（`load_policies`）: ゾーンの間の通信が指定の機器を経由すること（`ZoneTransitPolicy`）、指定の機器が冗長であること（`ZoneRedundancyPolicy`）。YAML で宣言する。
- **`explain(report, model, llm)`**: 検出した問題に、LLM で理由と修正案を付ける。問題の集合は変えない。

## `diff.py` — 構造の差分

2 つの `TopologyModel` を比べ、行の差分ではなく構造の変化を出します。

- **`compare(before, after)`**: `TopologyDiff`（機器・線・ゾーン・サブネットの追加と削除、機器の属性の変更）。機器は `device-id`、線は「両端の機器とインタフェースの組」で同じものと見なす（`connection-id` を変えただけでは差分にならない）。
- **`diff_union(before, after, diff)`**: 変更前と変更後を重ねた和集合のモデルと、構成図に渡す状態（`overlay`）を作る。足す機器は `added`、外す機器は `removed`、変わる機器は `changed`。線は `overlay["@links"]` に入れる。
- **`render_diff_diagram(…)`**: 和集合のモデルを `d2v.diagram` で描き、SVG を保存する。
- **`impact(model, …)`**: 指定した機器や線を落としたときに届かなくなる範囲（`ImpactReport`）。
- **`impact_overlay` / `render_impact_diagram`**: 影響範囲を構成図に重ねる。
- **`summarize(diff, llm)`**: 差分を LLM で文章にまとめる。

## `docgen.py` — 設計書

`extract(model, title)` が `TopologyModel` から設計書のデータ（概要、ゾーン、機器の台帳、インタフェース、物理の接続、LAG・VLAN・サブネット、ゾーンの間の接続の表）を作り、`to_markdown(data, sections)` か `to_json(data)` で書き出します。

## `v2d/` — 画像 → YAML（おまけ）

構成図の画像から `iida-network-model` の YAML の下書きを作ります。読み取りにはマルチモーダルの LLM を使います。すでにある図を YAML に移すときの補助で、精度は求めていません（精度を測る仕組みは持ちません）。

```mermaid
flowchart LR
    I[画像] --> P[preprocess<br/>検証と正規化] --> E[extractor<br/>vision LLM] --> R[refine<br/>整合を直す] --> C[converter<br/>YAML にする] --> Y[YAML とサイドカー]
    Y -.-> V[rerender_with_d2v<br/>構成図に描き直す]
```

- **`preprocess.py`**: 画像の検証（拡張子・存在・壊れていないか）と正規化（向きの補正、RGB 化、最大の辺を `v2d_max_image_dim` に縮める、base64 のデータ URL にする）。
- **`schema.py`**: 中間表現 `ExtractedDiagram`（`nodes`・`edges`・`clusters`・`notes`・`confidence`）。Pydantic で定義。
- **`extractor.py`**: `prompts/v2d-extract.md` で vision LLM を呼び、JSON を取り出して検証する。
- **`refine.py`**: 同じホスト名の統合、定義の無い参照の除去、自己ループと重複の線の除去、クラスタからのゾーンの補完、孤立したノードの検出。直した内容は `RefineReport` に残す。
- **`converter.py`**: 中間表現を `iida-network-model` の辞書と YAML にする。
- **`pipeline.py`**: 上を順に実行する `run(image_path, output_dir)`。成果物は `<名前>.yaml` と `<名前>.v2d.json`（確信度・所見・直した内容）。`rerender_with_d2v()` は、抽出した YAML を `service.run_d2v_job()` で描き直す（元の画像と見比べる用。LLM は使わない）。

## `llm/` — LLM のプロバイダー

- **`base.py`**: `LLMClient`。`chat(system, user)` と、画像つきの `chat_with_images(system, user, image_data_urls)`。
- **`__init__.py`**: `get_llm()`。設定 `llm_provider` に応じてクライアントを作る。API キーが無ければ `LLMConfigError`。
- **各クライアント**: OpenAI、Azure OpenAI（`api-key` ヘッダーの REST。429 のときは間隔を広げて再試行）、Anthropic、Ollama（OpenAI 互換の API）。

LLM を使うのは、v2d の画像の読み取り、`validate --explain`、`diff --summarize` の 3 か所だけです。プロンプトは `prompts/` の Markdown で、`prompts.load_prompt()` が読みます。

## `config.py` — 設定

`pydantic-settings` で、`.env` と環境変数から読みます。

| 項目 | 内容 |
|------|------|
| `llm_provider` と各プロバイダーのキー・モデル | LLM の選択 |
| `llm_max_tokens`・`max_retries` | 生成の上限、再試行の回数 |
| `d2v_notation_path` | 表記の規約の場所（`--notation` を省いたときに使う） |
| `v2d_max_image_dim` | vision LLM に渡す画像の最大の辺 |
| `webui_max_yaml_bytes`・`webui_max_active_jobs` | Web GUI の入力の上限、同時に動かすジョブの数 |

`d2v.diagram` は `config` を読みません。

## `editor/` — VS Code 拡張

TypeScript で書いた拡張です。YAML の編集中に、カーソルの位置の図を横のパネルに出します。

- **`src/extension.ts`**: 拡張の本体。フォーカスプレビューのパネル、design lint（Web の `/api/lint` を呼んで波線を出す）、YANG に基づく補完、コマンドの登録。
- **`src/diagramPreview.ts`**: 構成図のプレビューのパネル。カーソルの行と本文を `/api/diagram/preview` に送り、SVG を表示する。レイヤーの選択、図の固定、線の引き方の選択（設定 `d2v.routing`）を受け持つ。
- **`src/diagramServer.ts`**: `python -m d2v.diagram.serve` を拡張が自分で起動・停止する。空いているポートで起動し、d2v のコードが変わったら起動し直す。設定 `d2v.diagramServerUrl` を書くと、起動せずにそのサーバーを使う。
- **`src/yangParser.ts`**: YANG を読んで、補完に使うノードの名前と列挙の値を取り出す。
- **`media/`**: パネルの中で動くスクリプトとスタイル。SVG の `data-host`・`data-link` を使って、図の機器をクリックすると YAML のその行へ飛ぶ。

拡張が使うサーバーは `diagram/serve.py` だけです（design lint を除く）。LLM も FastAPI も要りません。

## 変更するときの入口

| やりたいこと | 変える所 |
|--------------|----------|
| 色・形・線の種類・段の定義を変える | 表記の規約（`notation.yaml`）。コードは変えない |
| 段や冗長の組の決め方を変える | `diagram/semantics.py`（`_infer_tiers`・`_pairs`） |
| 機器の並べ方・位置を変える | `diagram/layout.py`（`_layout`・`_align`） |
| 直交の線の通し方を変える | `diagram/ortho.py`（`route`・`_lanes`・`_column`） |
| 線の ID の置き場所を変える | 直交: `diagram/ortho.py`（`LabelPlacer.place`）、直線: `diagram/linelabels.py`（`place`） |
| 線の見た目（丸み・またぎ）を変える | `diagram/ortho.py`（`path_d`・`CORNER`・`HOP`） |
| 機器や凡例の描き方を変える | `diagram/svg.py` |
| 新しい種類の図を足す | `diagram/` にモジュールを足し、`diagram/__init__.py` の `render` に `view` を足す |
| 検証のルールを足す | `validator.py` に `@rule` を付けた関数を足す |
| CLI と Web の両方の流れを変える | `web/service.py` |
| Web の API・画面を変える | `web/app.py`・`web/static/` |
| LLM のプロバイダーを足す | `llm/` に `LLMClient` の実装を足し、`get_llm()` に分岐を足す |
| v2d の抽出・変換を変える | `prompts/v2d-extract.md`・`v2d/extractor.py`・`refine.py`・`converter.py` |
| エディタのプレビューで選ぶ図を変える | `diagram/preview.py`（`resolve`） |

## テスト

`tests/` に pytest のテストがあります。LLM は使いません（使う所はモックにしています）。

```bash
uv run --extra llm --extra dev --extra web pytest -q
```

| ファイル | 確かめること |
|----------|--------------|
| `test_diagram.py` | 構成図。段の順、冗長の組、端末のまとめ、分割、保存した位置、直線・直交・auto、線の ID、角の丸めとまたぎ、レイヤー、広域・構想・フロア |
| `test_overlays.py` | オーバーレイの図。描ける一覧、トンネル・線路・アンダーレイ、まとめ、CLI のジョブ、プレビュー |
| `test_diagram_preview.py` | エディタのプレビュー。カーソルの行から選ぶ図、サーバーの `routing` |
| `test_diff.py` | 構造の差分、和集合のモデル、差分図、影響範囲 |
| `test_validator.py` | 検証のルール、ポリシー、`explain` |
| `test_docgen.py` | 設計書の各節 |
| `test_edit_assist.py` | カーソルの行から機器を決める |
| `test_v2d_*.py` | v2d の前処理・抽出・整合の補正・変換 |
| `test_web_api.py` | Web の API。ジョブの作成と状態、成果物、不正な入力の拒否 |
| `test_golden.py` | 見た目の変化。サンプルの図 516 枚の要約（`tests/golden/diagram.json`）と、README の図（`images/*.svg`）を、今のコードで描いた図と比べる |
| `test_linelabels.py` | 直線の図の線の ID。サンプル全部の全体・拠点・レイヤーの図で、ID どうしが重ならないこと、重ならなければ動かさないこと |
| `test_l2notes.py` | L2 の図の札（主・ルート）と番号にしたトランク。文字が重ならないこと、札の分だけ下の段が下がること、渡さなければ何も出ないこと。直交の線どうしが同じ所を通らないこと（たすき掛けと、サンプル全部） |
| `test_laynotes.py` | レイヤーの図の収まらない文字。印と表、サンプル全部のレイヤーで値が図か表に必ず出ること、文字が重ならないこと、凡例の名前が隣の見本に掛からないこと |
| `test_notation_source.py` | 表記の規約の正本と写しの差が決めたものだけか、正本でサンプルが全部描けるか（正本が手元に無ければ飛ばす） |

テスト用の表記の規約は `tests/fixtures/notation.yaml` です。社内標準の正本は configbrain2 の `docs/diagram/notation.yaml` にあります。`test_notation_source.py` は、正本を `~/git/configbrain2` から読みます（場所は環境変数 `D2V_NOTATION_SOURCE` で変えられます）。写しと違ってよい項目は、このテストの `ALLOWED` に書きます。

**見た目を意図して変えたとき**は、基準を作り直し、差を確かめてからコミットします。README の図は SVG ごと置き換わるので、変わった所を画像で見られます。

```bash
D2V_UPDATE_GOLDEN=1 uv run --extra llm --extra dev --extra web pytest -q tests/test_golden.py
git diff --stat tests/golden images
```

**configbrain2 への影響**は、`d2v.diagram` を変えたら master に入れる前に確かめます。configbrain2 の、d2v を使うテストを、この作業ツリーのコードで回します（2 分ほど）。

```bash
scripts/check_configbrain.sh
```
