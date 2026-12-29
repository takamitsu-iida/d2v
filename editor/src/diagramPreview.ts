/**
 * 構成図のプレビュー (決定論の d2v.diagram。表記の規約・拠点・レイヤー・構想・広域)。
 *
 * - カーソルの場所で図を選ぶ: 機器 → 機器の周り、拠点 → 拠点の図、拠点の型 → 構想、地域・回線 → 広域
 * - サーバーは軽い `python -m d2v.diagram.serve`。拡張が自分で起動・停止する (diagramServer.ts)。
 *   d2v.diagramServerUrl を書けばそのサーバー (フルの `python main.py serve` にも同じ /api/diagram/preview)
 * - 拠点の型紙の展開は d2v ではしない。d2v.expandCommand (例: configbrain の `cb model expand - --json`)
 *   を本文を標準入力に渡して呼び、展開したモデルで描く。その指摘は「問題」に拠点の行で出す
 */
import * as vscode from "vscode";
import * as path from "path";
import { spawn } from "child_process";
import { diagramServer } from "./diagramServer";

interface Span { start: number; end: number; }

interface DiagramPreviewResponse {
  svg: string | null;
  view: string | null;
  device: string | null;
  site: string | null;
  layer: string | null;
  focus: string[];
  context: string;
  lines: Record<string, Record<string, number>>;
  device_site: Record<string, string>;
  warnings: string[];
  message: string | null;
  overlay_id?: string | null;
  layers: string[];
  spans: Span[];
}

interface ExpandIssue { level: string; site: string; message: string; }
interface ExpandResult { model: any; expanded: Record<string, string>; manual: Record<string, string>; issues: ExpandIssue[]; }

function looksLikeModel(doc: vscode.TextDocument): boolean {
  return doc.languageId === "yaml" && /^\s*network-model\s*:/m.test(doc.getText());
}

/** ${workspaceFolder}・${file}・${fileDirname} を置き換える。 */
export function substitute(s: string, doc: vscode.TextDocument | undefined): string {
  const ws = (doc && vscode.workspace.getWorkspaceFolder(doc.uri)) ?? vscode.workspace.workspaceFolders?.[0];
  const file = doc?.uri.fsPath ?? "";
  return s
    .replace(/\$\{workspaceFolder\}/g, ws?.uri.fsPath ?? "")
    .replace(/\$\{fileDirname\}/g, file ? path.dirname(file) : "")
    .replace(/\$\{file\}/g, file);
}

function cfg() {
  return vscode.workspace.getConfiguration("d2v");
}


/** 展開のコマンドを本文を標準入力にして実行する (同じ本文なら前の結果)。 */
class Expander {
  private lastKey = "";
  private last: ExpandResult | null = null;
  private lastError: string | null = null;

  async run(doc: vscode.TextDocument): Promise<{ result: ExpandResult | null; error: string | null; used: boolean }> {
    const cmdTpl = String(cfg().get("expandCommand", "")).trim();
    if (!cmdTpl) {
      return { result: null, error: null, used: false };
    }
    const text = doc.getText();
    const cmd = substitute(cmdTpl, doc);
    const key = cmd + "\u0000" + text;
    if (key === this.lastKey) {
      return { result: this.last, error: this.lastError, used: true };
    }
    const cwd = substitute(String(cfg().get("expandCwd", "")) || "${workspaceFolder}", doc) || undefined;
    const timeout = Number(cfg().get("expandTimeoutMs", 15000));
    const out = await new Promise<{ ok: boolean; stdout: string; stderr: string }>((resolve) => {
      const p = spawn(cmd, { shell: true, cwd });
      let stdout = "";
      let stderr = "";
      const timer = setTimeout(() => { p.kill(); stderr += `\n${timeout} ms で打ち切った`; }, timeout);
      p.stdout.on("data", (b) => (stdout += b.toString()));
      p.stderr.on("data", (b) => (stderr += b.toString()));
      p.on("error", (e) => { clearTimeout(timer); resolve({ ok: false, stdout, stderr: String(e) }); });
      p.on("close", (code) => { clearTimeout(timer); resolve({ ok: code === 0, stdout, stderr }); });
      p.stdin.on("error", () => { /* 先に終わったコマンド */ });
      p.stdin.end(text);
    });
    this.lastKey = key;
    if (!out.ok) {
      this.last = null;
      this.lastError = `展開のコマンドが失敗: ${out.stderr.trim().split("\n").slice(-3).join(" / ") || "(出力なし)"}`;
    } else {
      try {
        this.last = JSON.parse(out.stdout) as ExpandResult;
        this.lastError = null;
      } catch {
        this.last = null;
        this.lastError = "展開のコマンドの出力が JSON ではない (--json を付けたか確かめる)";
      }
    }
    return { result: this.last, error: this.lastError, used: true };
  }
}

export class DiagramPreviewPanel {
  public static current: DiagramPreviewPanel | undefined;
  private readonly panel: vscode.WebviewPanel;
  private readonly disposables: vscode.Disposable[] = [];
  private readonly expander = new Expander();
  private sourceUri: vscode.Uri | undefined;
  private lines: Record<string, Record<string, number>> = {};
  private deviceSite: Record<string, string> = {};
  private lastText = "";
  private lastSpanKey = "";
  private lastSpans: Span[] = [];
  /** 人が選んだレイヤー (undefined はカーソルに任せる、"" はなし)。 */
  private layer: string | undefined;
  /** 図を固定しているときの、固定した図。 */
  private pinned: { view: string | null; device: string | null; site: string | null; overlay_id: string | null } | null = null;
  private timer: NodeJS.Timeout | undefined;
  private notified = false;

  static createOrShow(context: vscode.ExtensionContext, diagnostics: vscode.DiagnosticCollection): DiagramPreviewPanel {
    if (DiagramPreviewPanel.current) {
      DiagramPreviewPanel.current.panel.reveal(vscode.ViewColumn.Beside, true);
      return DiagramPreviewPanel.current;
    }
    const panel = vscode.window.createWebviewPanel(
      "d2vDiagramPreview", "d2v 構成図",
      { viewColumn: vscode.ViewColumn.Beside, preserveFocus: true },
      { enableScripts: true, retainContextWhenHidden: true }
    );
    DiagramPreviewPanel.current = new DiagramPreviewPanel(panel, context, diagnostics);
    return DiagramPreviewPanel.current;
  }

  private constructor(panel: vscode.WebviewPanel, private readonly context: vscode.ExtensionContext,
                      private readonly diagnostics: vscode.DiagnosticCollection) {
    this.panel = panel;
    this.panel.webview.html = this.html();
    this.panel.onDidDispose(() => this.dispose(), null, this.disposables);
    this.panel.webview.onDidReceiveMessage((m) => this.onMessage(m), null, this.disposables);
  }

  /** 編集・カーソルの移動で呼ぶ (待ってから描く)。 */
  schedule(force = false): void {
    if (this.timer) {
      clearTimeout(this.timer);
    }
    const ms = Number(cfg().get("debounceMs", 250));
    this.timer = setTimeout(() => void this.update(force), ms);
  }

  private editor(): vscode.TextEditor | undefined {
    const active = vscode.window.activeTextEditor;
    if (active && looksLikeModel(active.document)) {
      this.sourceUri = active.document.uri;
      return active;
    }
    return this.sourceUri
      ? vscode.window.visibleTextEditors.find((e) => e.document.uri.toString() === this.sourceUri!.toString())
      : undefined;
  }

  private async update(force: boolean): Promise<void> {
    const ed = this.editor();
    if (!ed) {
      this.post({ type: "status", message: "iida-network-model の YAML を開いてください" });
      return;
    }
    const doc = ed.document;
    const text = doc.getText();
    const line = ed.selection.active.line + 1;
    // 同じ本文で、同じブロックの中の移動なら描き直さない
    const inner = this.lastSpans.filter((s) => s.start <= line && line <= s.end)
      .sort((a, b) => (a.end - a.start) - (b.end - b.start))[0];
    const spanKey = inner ? `${inner.start}-${inner.end}` : "none";
    if (!force && text === this.lastText && (spanKey === this.lastSpanKey || this.pinned)) {
      return;
    }
    this.post({ type: "loading" });
    const ex = await this.expander.run(doc);
    const body: any = {
      yaml_text: text, line,
      model: ex.result?.model ?? undefined,
      notation: substitute(String(cfg().get("notationPath", "")), doc) || undefined,
    };
    const routing = String(cfg().get("routing", "") || "");
    if (routing) {
      body.routing = routing;
    }
    if (this.layer !== undefined) {
      body.layer = this.layer;
    }
    if (this.pinned) {
      Object.assign(body, this.pinned);
    }
    let res: DiagramPreviewResponse;
    let url: string;
    try {
      url = await diagramServer.ensure();
    } catch (e) {
      this.post({ type: "error", message: `構成図のサーバーを起動できません: ${(e as Error).message}` });
      if (!this.notified) {
        this.notified = true;
        void vscode.window.showErrorMessage("d2v: 構成図のサーバーを起動できません", "ログを見る", "設定を開く")
          .then((a) => {
            if (a === "ログを見る") { diagramServer.showLog(); }
            if (a === "設定を開く") { void vscode.commands.executeCommand("workbench.action.openSettings", "d2v.pythonPath"); }
          });
      }
      return;
    }
    try {
      const r = await fetch(`${url}/api/diagram/preview`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      if (!r.ok) {
        const msg = await r.json().then((j: any) => j.message ?? j.detail).catch(() => "");
        this.post({ type: "status", message: `サーバー: HTTP ${r.status} ${msg ?? ""}`, keep: true });
        return;
      }
      res = (await r.json()) as DiagramPreviewResponse;
    } catch {
      const own = !diagramServer.external();
      this.post({ type: "error", message: own
        ? `構成図のサーバーにつながりません (${url})。「d2v: 構成図のサーバーを起動し直す」`
        : `構成図のサーバーにつながりません (${url})。設定 d2v.diagramServerUrl のサーバーが動いているか確かめてください` });
      if (!this.notified) {
        this.notified = true;
        void vscode.window.showWarningMessage(`d2v: 構成図のサーバーにつながりません (${url})`, own ? "起動し直す" : "設定を開く")
          .then((a) => {
            if (a === "起動し直す") { void vscode.commands.executeCommand("d2v.startDiagramServer"); }
            if (a === "設定を開く") { void vscode.commands.executeCommand("workbench.action.openSettings", "d2v.diagramServerUrl"); }
          });
      }
      return;
    }
    this.notified = false;
    this.lastText = text;
    this.lastSpans = res.spans ?? [];
    this.lastSpanKey = spanKey;
    this.lines = res.lines ?? {};
    this.deviceSite = res.device_site ?? {};
    this.setDiagnostics(doc, ex.result, ex.error);
    this.post({
      type: "preview", data: res, pinned: !!this.pinned, layerChosen: this.layer, routing,
      expand: ex.used ? (ex.error ? `展開: ${ex.error}` : `展開: 型紙の拠点 ${Object.keys(ex.result?.expanded ?? {}).length}`) : "",
    });
  }

  /** 展開の指摘を「問題」に。拠点の指摘はその拠点の行、それ以外は 1 行目。 */
  private setDiagnostics(doc: vscode.TextDocument, ex: ExpandResult | null, error: string | null): void {
    const out: vscode.Diagnostic[] = [];
    const at = (site: string) => {
      const ln = Math.max(0, ((site && this.lines.site?.[site]) || 1) - 1);
      return doc.lineAt(Math.min(ln, doc.lineCount - 1)).range;
    };
    const sev = (lv: string) => lv === "ERROR" ? vscode.DiagnosticSeverity.Error
      : lv === "WARN" ? vscode.DiagnosticSeverity.Warning : vscode.DiagnosticSeverity.Information;
    for (const i of ex?.issues ?? []) {
      const d = new vscode.Diagnostic(at(i.site), i.message, sev(i.level));
      d.source = "d2v (型紙)";
      out.push(d);
    }
    if (error) {
      const d = new vscode.Diagnostic(at(""), error, vscode.DiagnosticSeverity.Warning);
      d.source = "d2v (型紙)";
      out.push(d);
    }
    this.diagnostics.set(doc.uri, out);
  }

  private async onMessage(m: any): Promise<void> {
    switch (m?.type) {
      case "jump": {
        const kind = String(m.kind ?? "");
        const id = String(m.id ?? "");
        let ln = this.lines[kind]?.[id];
        if (!ln && kind === "device" && this.deviceSite[id]) {
          ln = this.lines.site?.[this.deviceSite[id]];     // 型紙から作った機器は拠点の行へ
        }
        if (ln && this.sourceUri) {
          const doc = await vscode.workspace.openTextDocument(this.sourceUri);
          const ed = await vscode.window.showTextDocument(doc, { viewColumn: vscode.ViewColumn.One });
          const pos = new vscode.Position(ln - 1, 0);
          ed.selection = new vscode.Selection(pos, pos);
          ed.revealRange(new vscode.Range(pos, pos), vscode.TextEditorRevealType.InCenter);
        }
        break;
      }
      case "layer":
        this.layer = m.value === "auto" ? undefined : String(m.value ?? "");
        this.schedule(true);
        break;
      case "routing":        // 設定 d2v.routing に保存する (設定が変わると描き直す)
        await cfg().update("routing", ["straight", "ortho", "auto"].includes(m.value) ? m.value : "",
          vscode.ConfigurationTarget.Global);
        this.schedule(true);
        break;
      case "pin":
        this.pinned = m.value ? { view: m.view ?? null, device: m.device ?? null, site: m.site ?? null, overlay_id: m.overlay_id ?? null } : null;
        this.schedule(true);
        break;
      case "refresh":
        this.lastText = "";
        this.schedule(true);
        break;
    }
  }

  private post(msg: any): void {
    void this.panel.webview.postMessage(msg);
  }

  private html(): string {
    const w = this.panel.webview;
    const nonce = Array.from({ length: 32 }, () => "abcdefghijklmnopqrstuvwxyz0123456789"[Math.floor(Math.random() * 36)]).join("");
    const js = w.asWebviewUri(vscode.Uri.joinPath(this.context.extensionUri, "media", "diagram.js"));
    const css = w.asWebviewUri(vscode.Uri.joinPath(this.context.extensionUri, "media", "diagram.css"));
    const csp = [`default-src 'none'`, `img-src ${w.cspSource} data:`, `style-src ${w.cspSource} 'unsafe-inline'`,
      `script-src 'nonce-${nonce}'`, `font-src ${w.cspSource}`].join("; ");
    return `<!DOCTYPE html><html lang="ja"><head><meta charset="UTF-8" />
<meta http-equiv="Content-Security-Policy" content="${csp}" /><link href="${css}" rel="stylesheet" /><title>d2v 構成図</title></head>
<body><div id="toolbar"><span id="view"></span>
<label>レイヤー <select id="layer"><option value="auto">カーソルに任せる</option><option value="">なし</option></select></label>
<label>線 <select id="routing"><option value="">規約のまま</option><option value="straight">直線</option><option value="ortho">直交</option><option value="auto">auto</option></select></label>
<label><input type="checkbox" id="pin" /> 図を固定</label><button id="refresh">再読込</button></div>
<div id="status"></div><div id="diagram"><div class="hint">iida-network-model の YAML でカーソルを動かすと図が出ます。</div></div>
<script nonce="${nonce}" src="${js}"></script></body></html>`;
  }

  dispose(): void {
    DiagramPreviewPanel.current = undefined;
    if (this.timer) {
      clearTimeout(this.timer);
    }
    this.panel.dispose();
    while (this.disposables.length) {
      this.disposables.pop()?.dispose();
    }
  }
}

/** 拡張の activate から呼ぶ: コマンドとイベントを登録する。 */
export function registerDiagramPreview(context: vscode.ExtensionContext): void {
  const diagnostics = vscode.languages.createDiagnosticCollection("d2v-sites");
  context.subscriptions.push(
    diagnostics,
    diagramServer,
    vscode.commands.registerCommand("d2v.openDiagramPreview", () => {
      DiagramPreviewPanel.createOrShow(context, diagnostics).schedule(true);
    }),
    vscode.commands.registerCommand("d2v.startDiagramServer", async () => {
      if (diagramServer.external()) {
        void vscode.window.showInformationMessage(
          "d2v: 設定 d2v.diagramServerUrl のサーバーを使っています。拡張に起動させるには、この設定を空にしてください。");
        return;
      }
      try {
        const url = await diagramServer.restart();
        void vscode.window.showInformationMessage(`d2v: 構成図のサーバーを起動し直しました (${url})`);
        DiagramPreviewPanel.current?.schedule(true);
      } catch (e) {
        diagramServer.showLog();
        void vscode.window.showErrorMessage(`d2v: ${(e as Error).message}`);
      }
    }),
    vscode.window.onDidChangeTextEditorSelection((e) => {
      if (DiagramPreviewPanel.current && looksLikeModel(e.textEditor.document)) {
        DiagramPreviewPanel.current.schedule();
      }
    }),
    vscode.workspace.onDidChangeTextDocument((e) => {
      if (DiagramPreviewPanel.current && looksLikeModel(e.document)) {
        DiagramPreviewPanel.current.schedule();
      }
    }),
    vscode.window.onDidChangeActiveTextEditor(() => DiagramPreviewPanel.current?.schedule(true)),
    vscode.workspace.onDidCloseTextDocument((doc) => diagnostics.delete(doc.uri)),
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration("d2v")) {
        diagramServer.reset();
        DiagramPreviewPanel.current?.schedule(true);
      }
    })
  );
}

export function disposeDiagramPreview(): void {
  DiagramPreviewPanel.current?.dispose();
}
