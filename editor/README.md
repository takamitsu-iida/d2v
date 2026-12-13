# d2v Focus Preview（VS Code 拡張）

`iida-network-model` の YAML を編集中、**カーソル位置のノード（device）周辺**の
構成図を横のパネルにライブ表示する VS Code 拡張です。
レンダリングは d2v の**決定論経路（LLM 不使用）**を使うため、編集のたびに即時・
無料で再描画されます。

## 構成図のプレビュー (新しい方、2026-12-13)

決定論の構成図 (`d2v.diagram`。表記の規約・拠点・レイヤー・構想・広域) をカーソルに合わせて描くパネルです。
下の「フォーカスプレビュー」(Graphviz の経路) とは別のパネルで、両方使えます。

- カーソルの場所で図が変わります: 機器 → 機器の周り、接続 → 1 つ目の端の周り (両端を強調)、
  layer2-layer / layer3-layer の項目 → 機器の周りに L2 / L3 / routing のレイヤー、
  `sites/site` → その拠点の図、`sites/site-type` → 構想の図、`sites` の region・circuit・overlay → 広域の図
- 図の機器・拠点・拠点の型・回線をクリックすると、その定義の行へ移ります (型紙から作った機器は拠点の行へ)
- レイヤーを選ぶ (カーソルに任せる / なし / l2・l3・routing・vrf:…)、「図を固定」でカーソルを動かしても図を変えない
- 編集の途中で YAML が読めないときは前の図のまま

### サーバー

依存は PyYAML だけの軽いサーバーです (LLM・Graphviz・FastAPI は要りません)。

```bash
python -m d2v.diagram.serve --notation /path/to/configbrain2/docs/diagram/notation.yaml   # 既定 http://127.0.0.1:8001
```

コマンドパレットの「d2v: 構成図のサーバーを起動」でも起動できます (`d2v.diagramServerCommand`・`d2v.diagramServerCwd`)。
フルの `python main.py serve` にも同じ `/api/diagram/preview` があるので、`d2v.diagramServerUrl` をそちらに向けてもかまいません。
その場合は `d2v.notationPath` で表記の規約を渡します。

### 拠点の型紙

拠点の型紙 (`site-type/template`) の展開は d2v ではしません。展開するコマンドを `d2v.expandCommand` に書くと、
本文 (保存前のもの) を標準入力に渡して呼び、返ってきた展開済みのモデルで描きます。configbrain なら:

```json
"d2v.expandCommand": "/path/to/configbrain2/cb model expand - --json --base-dir ${fileDirname}",
"d2v.notationPath": "/path/to/configbrain2/docs/diagram/notation.yaml"
```

型紙を使えない (値が無い・食い違い) ときや、手で書いた拠点と型紙の差は「問題」パネルに拠点の行で出ます。
書かなければ、型紙の拠点は「機器がありません」と出ます。

| 設定 | 既定 | 中身 |
|---|---|---|
| `d2v.diagramServerUrl` | `http://127.0.0.1:8001` | 構成図のサーバー |
| `d2v.notationPath` | (空) | 表記の規約。空ならサーバーの `--notation` |
| `d2v.expandCommand` | (空) | 型紙を展開するコマンド (`${workspaceFolder}`・`${file}`・`${fileDirname}` が使える) |
| `d2v.expandCwd` | (空 = `${workspaceFolder}`) | 展開のコマンドを実行するフォルダ |
| `d2v.expandTimeoutMs` | 15000 | 展開を打ち切るまで |

開くのは「d2v: 構成図のプレビューを開く」(Mac は Cmd+Alt+G、ほかは Ctrl+Alt+G) かエディタ右上のボタンです。

## 仕組み

```
VS Code エディタ (YAML) ──カーソル/本文──▶ 拡張 ──▶ d2v serve
   ▲                                                  │ POST /api/focus/preview
   └────── ノードクリックで定義行へジャンプ ◀── SVG ──┘
```

## 前提

拡張はローカルで動く d2v の Web サーバ（FastAPI）に接続します。先にサーバを
起動してください。

```bash
# リポジトリルートで
uv sync --extra llm --extra web   # 初回のみ (サーバーは LLM と Graphviz の経路も読み込む)
python main.py serve        # 既定 http://127.0.0.1:8000
```

別ポートで動かす場合は、拡張設定 `d2v.serverUrl` を合わせてください。

## ビルドと実行（開発）

まず依存をインストールしてビルドします。

```bash
cd editor
npm install
npm run compile
```

次に **VS Code のウィンドウで `editor/` フォルダをルートとして開きます**
（ファイル > フォルダーを開く… で `editor/` を選択。リポジトリ全体ではなく
`editor/` 単体を開くのがポイントです）。

そのウィンドウで **F5** を押すと、この拡張を読み込んだ新しい VS Code ウィンドウ
（＝「拡張開発ホスト」）が別途起動します。F5 は通常デバッグ用のキーですが、
`editor/.vscode/launch.json` に「Run Extension」設定があるため、拡張の開発起動に
割り当てられています。デバッグ実行ビュー（Ctrl+Shift+D）上部で **「Run Extension」**
を選んで緑の再生ボタンを押しても同じです。

> 初回は F5 前に自動でビルド（`npm: compile`）が走ります。ビルドエラーがあると
> 拡張ホストが起動しないので、その場合は「問題」パネル（Ctrl+Shift+M）を確認して
> ください。

起動した**拡張開発ホストのウィンドウ側で**、`iida-network-model` の YAML
（例: `examples/sample_topology_small.yaml`）を開き、コマンドパレット
（Ctrl+Shift+P）から **「d2v: フォーカスプレビューを開く」** を実行します。
YAML ファイルを開いているときは、エディタ右上のタイトルバーのボタンからも
起動できます。

> 忘れずに、事前に別ターミナルで `python main.py serve` を起動しておいてください
> （「前提」の項を参照）。サーバが動いていないとプレビューは表示されません。

## 使い方

- YAML 内でカーソルを動かすと、その device 周辺の図が自動更新されます。
- `physical-connection` の中にカーソルを置くと、その**両端 2 台**が対象になります。
- パネル上部の **ホップ**スライダーで表示範囲（1〜3 ホップ）を切り替えられます。
- **追従**チェックで自動更新の ON/OFF を切り替えられます（`d2v.toggleFollow` でも可）。
- 図の**ノードをクリック**すると、対応する device の定義行へジャンプします。
- 編集途中で YAML が未完成のときは直前の図を保持し、「解析待ち」を表示します。

## 編集支援機能

プレビューに加えて、YAML 編集を助ける機能を提供します。

- **design lint（波線）**: 保存・オープン時にサーバの `/api/lint` を叩き、宙ぶらりん
  リンク・重複・IP 整合・単一障害点（SPOF）などの設計上の問題を該当行に波線表示します。
- **補完**: `device-id:` / `interface-id:` の値を、ドキュメント内の既存定義から補完します
  （`physical-connection` の endpoint 記述で特に有効）。
- **スニペット**: `d2v-device` / `d2v-interface` / `d2v-connection` を入力すると、
  device / interface / 接続のテンプレートを展開します。

## 設定

| 設定キー | 既定値 | 説明 |
|----------|--------|------|
| `d2v.serverUrl` | `http://127.0.0.1:8000` | d2v serve のベース URL |
| `d2v.hops` | `1` | 何ホップ先まで表示するか（0～3。0 で指定ノードのみ） |
| `d2v.follow` | `true` | カーソル追従の ON/OFF |
| `d2v.debounceMs` | `250` | 更新までの待ち時間（ミリ秒） |
