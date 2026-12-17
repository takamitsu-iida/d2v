/**
 * 構成図のサーバー (`python -m d2v.diagram.serve`) を拡張が自分で起動・停止・起動し直す。
 *
 * - 設定 d2v.diagramServerUrl が空 (既定) なら、拡張が空いているポートでサーバーを子のプロセスとして起動する。
 *   VS Code を閉じる (拡張が止まる) と一緒に止める。利用者はサーバーを意識しなくてよい
 * - d2v のコードが変わったら (/api/health の code と code_now が違う) 起動し直す
 * - Python は d2v.pythonPath。空ならワークスペースの .venv/bin/python、無ければ python3
 * - d2v.diagramServerUrl を書いたら、そのサーバー (自分で起動したもの) を使い、拡張は起動しない
 */
import * as vscode from "vscode";
import * as fs from "fs";
import * as path from "path";
import { spawn, ChildProcess } from "child_process";

interface Health { ok: boolean; code?: string; code_now?: string; }

/** 自分で起動したサーバーのコードが変わっていないかを確かめる間隔 (ミリ秒)。 */
const CHECK_INTERVAL = 3000;
const START_TIMEOUT = 15000;

function cfg() {
  return vscode.workspace.getConfiguration("d2v");
}

async function health(url: string, timeoutMs = 1500): Promise<Health | null> {
  const ac = new AbortController();
  const t = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const r = await fetch(`${url}/api/health`, { signal: ac.signal });
    if (!r.ok) {
      return null;
    }
    return (await r.json()) as Health;
  } catch {
    return null;
  } finally {
    clearTimeout(t);
  }
}

/** Python の場所: 設定、ワークスペースの .venv、python3 の順。 */
function pythonPath(): string {
  const set = String(cfg().get("pythonPath", "")).trim();
  if (set) {
    const ws = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ?? "";
    return set.replace(/\$\{workspaceFolder\}/g, ws);
  }
  for (const f of vscode.workspace.workspaceFolders ?? []) {
    for (const rel of [".venv/bin/python", ".venv/Scripts/python.exe"]) {
      const p = path.join(f.uri.fsPath, rel);
      if (fs.existsSync(p)) {
        return p;
      }
    }
  }
  return process.platform === "win32" ? "python" : "python3";
}

export class DiagramServer implements vscode.Disposable {
  private proc: ChildProcess | undefined;
  private url: string | undefined;
  private starting: Promise<string> | undefined;
  private lastCheck = 0;
  /** 起動に失敗した理由。設定を変えるか起動し直すまで、同じ失敗を繰り返さない。 */
  private failed: string | undefined;
  private readonly out = vscode.window.createOutputChannel("d2v 構成図のサーバー");

  /** 設定でサーバーを決めているか (そのときは拡張は起動しない)。 */
  external(): string | undefined {
    const u = String(cfg().get("diagramServerUrl", "")).trim().replace(/\/$/, "");
    return u || undefined;
  }

  /** 使うサーバーの URL。拡張が起動するときは、動いていなければ起動し、コードが変わっていれば起動し直す。 */
  async ensure(): Promise<string> {
    const ext = this.external();
    if (ext) {
      return ext;
    }
    if (this.failed) {
      throw new Error(this.failed);
    }
    if (this.starting) {
      return this.starting;
    }
    if (this.url && this.proc && this.proc.exitCode === null) {
      if (Date.now() - this.lastCheck < CHECK_INTERVAL) {
        return this.url;
      }
      this.lastCheck = Date.now();
      const h = await health(this.url);
      if (h?.ok && (!h.code || h.code === h.code_now)) {
        return this.url;
      }
      this.log(h ? "d2v のコードが変わったので起動し直します" : "サーバーが応答しないので起動し直します");
    }
    this.starting = this.start().finally(() => { this.starting = undefined; });
    return this.starting;
  }

  /** 起動し直す (コマンド「d2v: 構成図のサーバーを起動し直す」)。 */
  async restart(): Promise<string> {
    this.failed = undefined;
    this.stop();
    return this.ensure();
  }

  /** 設定が変わったとき: 前の失敗を忘れる (Python の場所を直したなど)。 */
  reset(): void {
    this.failed = undefined;
  }

  showLog(): void {
    this.out.show(true);
  }

  private log(s: string): void {
    this.out.appendLine(`[${new Date().toLocaleTimeString()}] ${s}`);
  }

  private stop(): void {
    if (this.proc && this.proc.exitCode === null) {
      this.proc.kill();
    }
    this.proc = undefined;
    this.url = undefined;
  }

  private start(): Promise<string> {
    this.stop();
    const py = pythonPath();
    // 標準入力はつないだままにする: 拡張 (VS Code) が落ちてパイプが閉じたら、サーバーも止まる
    const args = ["-m", "d2v.diagram.serve", "--port", "0", "--exit-on-stdin-close"];
    this.log(`起動: ${py} ${args.join(" ")}`);
    return new Promise<string>((resolve, reject) => {
      let p: ChildProcess;
      try {
        p = spawn(py, args, { stdio: ["pipe", "pipe", "pipe"], env: { ...process.env, PYTHONUNBUFFERED: "1" } });
      } catch (e) {
        reject(this.fail(`Python を起動できません (${py}): ${e}`));
        return;
      }
      this.proc = p;
      let stderr = "";
      let done = false;
      const timer = setTimeout(() => {
        if (!done) {
          done = true;
          p.kill();
          reject(this.fail(`${START_TIMEOUT / 1000} 秒たってもサーバーが起動しません`));
        }
      }, START_TIMEOUT);
      p.stdout?.on("data", (b: Buffer) => {
        const s = b.toString();
        this.out.append(s);
        const m = s.match(/http:\/\/127\.0\.0\.1:(\d+)\//);
        if (m && !done) {
          done = true;
          clearTimeout(timer);
          this.url = `http://127.0.0.1:${m[1]}`;
          this.lastCheck = Date.now();
          this.log(`起動しました: ${this.url}`);
          resolve(this.url);
        }
      });
      p.stderr?.on("data", (b: Buffer) => {
        const s = b.toString();
        stderr += s;
        this.out.append(s);
      });
      p.on("error", (e) => {
        if (!done) {
          done = true;
          clearTimeout(timer);
          reject(this.fail(`Python を起動できません (${py}): ${e.message}。設定 d2v.pythonPath を確かめてください`));
        }
      });
      p.on("exit", (code) => {
        this.log(`サーバーが終わりました (終了コード ${code})`);
        if (this.proc === p) {
          this.proc = undefined;
          this.url = undefined;
        }
        if (!done) {
          done = true;
          clearTimeout(timer);
          const tail = stderr.trim().split("\n").slice(-2).join(" / ");
          const hint = /No module named/.test(stderr)
            ? `。この Python (${py}) に d2v が入っていません。設定 d2v.pythonPath に d2v を入れた Python を書いてください`
            : "";
          reject(this.fail(`サーバーが起動できません: ${tail || `終了コード ${code}`}${hint}`));
        }
      });
    });
  }

  private fail(msg: string): Error {
    this.failed = msg;
    this.log(msg);
    return new Error(msg);
  }

  dispose(): void {
    this.stop();
    this.out.dispose();
  }
}

/** 拡張に 1 つ。activate で作り、deactivate (dispose) でサーバーを止める。 */
export const diagramServer = new DiagramServer();
