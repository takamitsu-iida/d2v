# d2v Focus Preview（VS Code 拡張）

`iida-network-model` の YAML を編集中、**カーソル位置のノード（device）周辺**の
構成図を横のパネルにライブ表示する VS Code 拡張です。
描画は d2v の決定論の構成図 (`d2v.diagram`。LLM・Graphviz 不使用) を使うため、編集のたびに即時・
無料で再描画されます。パネルは 2 つあります: 構成図のプレビュー (カーソルの場所で機器・拠点・構想・広域の図を選ぶ) と
フォーカスプレビュー (カーソルの機器から何ホップ先までかを選ぶ)。どちらも同じ軽いサーバー (下の「サーバー」) を使い、
そのサーバーは拡張が自分で起動・停止します。

## 入れ方 (ふだん使う VS Code に入れる)

拡張を 1 つのファイル (.vsix) にまとめて入れます。一度入れれば、F5 も別のウィンドウも要りません。

```bash
cd editor
npm install                 # 初回だけ
npm run install-local       # d2v-editor.vsix を作って、ふだんの VS Code に入れる (コードを直したらもう一度)
```

入れたら VS Code を開き直し、ユーザー設定 (JSON) に書きます (configbrain2 の場合):

```json
"d2v.pythonPath": "/path/to/configbrain2/.venv/bin/python",
"d2v.notationPath": "/path/to/configbrain2/docs/diagram/notation.yaml",
"d2v.expandCommand": "/path/to/configbrain2/cb model expand - --json --base-dir ${fileDirname}"
```

あとはモデルの YAML を開いて Cmd+Alt+G (構成図のプレビュー) か Cmd+Alt+D (フォーカスプレビュー)。
外すときは拡張の画面で「d2v Focus Preview」をアンインストールします (`code --uninstall-extension d2v.d2v-focus-preview`)。

## 構成図のプレビュー (新しい方、2026-12-13)

決定論の構成図 (`d2v.diagram`。表記の規約・拠点・レイヤー・構想・広域) をカーソルに合わせて描くパネルです。
下の「フォーカスプレビュー」とは別のパネルで、両方使えます。

- カーソルの場所で図が変わります: 機器 → 機器の周り、接続 → 1 つ目の端の周り (両端を強調)、
  layer2-layer / layer3-layer の項目 → 機器の周りに L2 / L3 / routing のレイヤー、
  `sites/site` → その拠点の図、`sites/site-type` → 構想の図、`sites` の region・circuit → 広域の図、
  `sites/overlay`・`layer3-layer/vrf`・`evpn-vxlan` → オーバーレイの図 (トンネルと、それを運ぶ網)
- 図の機器・拠点・拠点の型・回線をクリックすると、その定義の行へ移ります (型紙から作った機器は拠点の行へ)
- レイヤーを選ぶ (カーソルに任せる / なし / l2・l3・routing・vrf:…)、「図を固定」でカーソルを動かしても図を変えない
- 「線」で線の引き方を選ぶ (規約のまま / 直線 / 直交 / auto)。選んだ値は設定 `d2v.routing` に保存され、フォーカスプレビューと共通
- 編集の途中で YAML が読めないときは前の図のまま

### サーバー

依存は PyYAML だけの軽いサーバー (`python -m d2v.diagram.serve`) です (LLM・Graphviz・FastAPI は要りません)。
**拡張が自分で起動・停止します。** 手で起動する必要はありません。

- 起動に使う Python は `d2v.pythonPath` (d2v を入れたもの)。空ならワークスペースの `.venv/bin/python`、無ければ `python3`
- 空いているポートで起動し (ポートの取り合いが起きない)、VS Code を閉じると止めます。VS Code が落ちてもサーバーは残りません
  (標準入力が閉じたら止まる `--exit-on-stdin-close`)
- d2v のコードが変わると (`/api/health` の `code` と `code_now` が違う) 起動し直すので、古いコードのサーバーが残りません
- 起動できないとき (d2v の無い Python など) は、出力パネルの「d2v 構成図のサーバー」に理由が出ます。
  直したら「d2v: 構成図のサーバーを起動し直す」

自分で起動したサーバーを使うときだけ、`d2v.diagramServerUrl` にその URL を書きます (拡張は起動しません):

```bash
python -m d2v.diagram.serve --notation /path/to/configbrain2/docs/diagram/notation.yaml   # 既定 http://127.0.0.1:8001
```

フルの `python main.py serve` にも同じ `/api/diagram/preview`・`/api/focus/preview` があります。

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
| `d2v.notationPath` | (空) | 表記の規約。空ならサーバーの `--notation` |
| `d2v.expandCommand` | (空) | 型紙を展開するコマンド (`${workspaceFolder}`・`${file}`・`${fileDirname}` が使える) |
| `d2v.expandCwd` | (空 = `${workspaceFolder}`) | 展開のコマンドを実行するフォルダ |
| `d2v.expandTimeoutMs` | 15000 | 展開を打ち切るまで |

開くのは「d2v: 構成図のプレビューを開く」(Mac は Cmd+Alt+G、ほかは Ctrl+Alt+G) かエディタ右上のボタンです。

## 仕組み

```
VS Code エディタ (YAML) ──カーソル/本文──▶ 拡張 ──▶ python -m d2v.diagram.serve (拡張が起動)
   ▲                                                  │ POST /api/diagram/preview・/api/focus/preview
   └────── ノードクリックで定義行へジャンプ ◀── SVG ──┘
```

## 前提

フォーカスプレビューも構成図のプレビューと同じ軽いサーバー (上の「サーバー」。拡張が起動する) と
表記の規約 (`d2v.notationPath`) を使います (2026-12-14 から。前は Graphviz で描いていた)。
フォーカスプレビューの図は構成図の「機器の周り」と同じ描き方で、ホップ数と、接続の中なら両端の 2 台を注目にできる点が違います。

design lint (波線) だけは FastAPI のフルのサーバーの `/api/lint` を使います (`d2v.serverUrl`)。

```bash
# リポジトリルートで
uv sync --extra web         # 初回のみ
python main.py serve        # 既定 http://127.0.0.1:8000 (design lint 用。フルのサーバーにも /api/focus/preview がある)
```

## ビルドと実行（拡張そのものを開発するとき）

ふだん使うだけなら上の「入れ方」で足ります。拡張のコードを直しながら試すときは、まず依存をインストールしてビルドします。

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

> サーバーは拡張が起動します (「サーバー」の項)。設定 `d2v.pythonPath` と `d2v.notationPath` を書いておいてください。

## 使い方

- YAML 内でカーソルを動かすと、その device 周辺の図が自動更新されます。
- `physical-connection` の中にカーソルを置くと、その**両端 2 台**が対象になります。
- パネル上部の **ホップ**スライダーで表示範囲（0〜3 ホップ）を切り替えられます。注目の機器は光ります。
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
| `d2v.serverUrl` | `http://127.0.0.1:8000` | フルの d2v serve のベース URL (design lint) |
| `d2v.hops` | `1` | 何ホップ先まで表示するか（0～3。0 で指定ノードのみ） |
| `d2v.routing` | `""` | 線の引き方。空 (規約のまま)・`straight` (直線)・`ortho` (直交)・`auto` (図の線が少なければ直交)。パネルの「線」で選ぶと保存される |
| `d2v.follow` | `true` | カーソル追従の ON/OFF |
| `d2v.debounceMs` | `250` | 更新までの待ち時間（ミリ秒） |
| `d2v.pythonPath` | (空) | 構成図のサーバーを動かす Python (d2v を入れたもの)。空なら `.venv/bin/python`、無ければ `python3` |
| `d2v.diagramServerUrl` | (空) | 空なら拡張がサーバーを起動する。自分で起動したサーバーを使うときだけ URL |
