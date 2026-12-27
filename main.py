#!/usr/bin/env -S uv run python3
"""d2v: iida-network-model YAML → ネットワーク構成図（SVG）生成ツール。

構成図は決定論のレイアウト (d2v.diagram) で描く。LLM と Graphviz は使わない。

サブコマンド:
  （なし）        d2v: YAML → 構成図（`python main.py -i topology.yaml --notation notation.yaml`）
  v2d            vision-to-diagram: 構成図画像 → iida-network-model YAML
  validate       セマンティック検証（design lint）: 設計上の問題を検出
  diff           2 つのトポロジの意味的 diff ＋ 差分図
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table

from d2v.errors import D2VError
from d2v.progress import ProgressEvent
from d2v.web import service
from d2v.web.service import D2VJobError, D2VParams

console = Console()


def main() -> None:
    # v2d サブコマンドは専用ハンドラへ振り分ける（従来の d2v CLI は後方互換のまま維持）
    if len(sys.argv) > 1 and sys.argv[1] == "v2d":
        run_v2d(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        run_serve(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "validate":
        run_validate(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "diff":
        run_diff(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "report":
        run_report(sys.argv[2:])
        return
    run_d2v()

def run_d2v() -> None:
    ap = argparse.ArgumentParser(
        prog="d2v",
        description="iida-network-model YAML からネットワーク構成図 (SVG) を描きます。LLM と Graphviz は使いません。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
使い方の例（examples/ に同梱のトポロジを利用。表記の規約は --notation か .env の D2V_NOTATION_PATH）:
  # 小規模トポロジ（7 ノード）を描く
  python main.py -i examples/sample_topology_small.yaml --notation notation.yaml

  # 直交の配線で描く（auto は図の機器が少なければ直交、多ければ直線）
  python main.py -i examples/sample_topology_medium.yaml --routing ortho

  # 大規模トポロジ（73 ノード）。規約の split.max-nodes を超えると、ゾーンの概要とゾーンごとの図に分ける
  python main.py -i examples/sample_topology_large.yaml

  # 分割せず 1 枚で描く
  python main.py -i examples/sample_topology_large.yaml --no-split

  # spine-01 から 2 ホップ以内の機器だけを描く
  python main.py -i examples/sample_topology_large.yaml --focus spine-01 --hops 2

  # spine-01 と spine-02 の周り（和集合）を描く
  python main.py -i examples/sample_topology_large.yaml --focus spine-01 spine-02

  # 指定したゾーンの図だけを描く（ゾーンごとに 1 枚）
  python main.py -i examples/sample_topology_large.yaml --zone dc-core dc-fabric

  # 画像からトポロジ YAML を生成（v2d サブコマンド。LLM を使う）
  python main.py v2d -i diagram.png
""",
    )
    ap.add_argument(
        "--input", "-i",
        required=True,
        type=Path,
        metavar="TOPOLOGY_YAML",
        help="入力トポロジ YAML ファイルのパス",
    )
    ap.add_argument(
        "--output-dir", "-o",
        type=Path,
        default=Path("output"),
        metavar="DIR",
        help="出力ディレクトリ（デフォルト: output）",
    )
    ap.add_argument(
        "--notation",
        type=Path,
        default=None,
        metavar="NOTATION_YAML",
        help="表記の規約 notation.yaml（省くと .env の D2V_NOTATION_PATH）",
    )
    ap.add_argument(
        "--routing",
        choices=list(service.ROUTINGS),
        default=None,
        help="線の引き方（省くと規約の layout.routing。無ければ straight）。auto は図の機器が少なければ直交、多ければ直線（規約の layout.auto-max-nodes。無ければ 40）",
    )
    ap.add_argument(
        "--site",
        type=str,
        default=None,
        metavar="SITE_ID",
        help="拠点の ID（省くとモデルの機器すべて）",
    )
    ap.add_argument(
        "--no-split",
        action="store_true",
        help="規約の split.max-nodes を超えても分割せず、1 枚の図として描く",
    )
    ap.add_argument(
        "--no-aggregate",
        action="store_true",
        help="端末を ×N にまとめない",
    )
    ap.add_argument(
        "--focus",
        type=str,
        nargs="+",
        default=None,
        metavar="DEVICE_ID",
        help=(
            "注目ノード（device-id）を指定すると、そのノードから --hops ホップ以内の"
            "ノードだけを抜き出した図を 1 枚描く（分割は行わない）。"
            "複数指定（例: --focus spine-01 spine-02）すると、いずれかのノードから"
            "到達できる範囲の和集合を描く。"
            "--hops 0 を指定すると、指定したノードだけ（相互接続のみ）を描く"
        ),
    )
    ap.add_argument(
        "--hops",
        type=int,
        default=1,
        metavar="N",
        help="--focus 指定時に注目ノードから何ホップ先まで含めるか（0 で指定ノードのみ。デフォルト: 1）",
    )
    ap.add_argument(
        "--zone",
        type=str,
        nargs="+",
        default=None,
        metavar="ZONE",
        help=(
            "指定したゾーンの図だけを描く（複数指定するとゾーンごとに 1 枚）。"
            "ほかのゾーンへの線は、外のゾーンの印につながる"
        ),
    )
    ap.add_argument(
        "--precheck",
        action="store_true",
        help=(
            "作図前にセマンティック検証（design lint）を実行し、error があれば"
            "作図せず終了する（`validate` サブコマンド相当の事前チェック）"
        ),
    )
    # 引数なしで実行された場合はエラーにせずヘルプを表示して終了する
    if len(sys.argv) == 1:
        ap.print_help()
        return
    args = ap.parse_args()

    console.print(Panel(
        f"入力ファイル     : [bold cyan]{args.input}[/bold cyan]\n"
        f"出力ディレクトリ : [bold cyan]{args.output_dir}[/bold cyan]\n"
        f"表記の規約       : [bold cyan]{args.notation or '(.env の D2V_NOTATION_PATH)'}[/bold cyan]\n"
        f"線の引き方       : [bold cyan]{args.routing or '(規約のまま)'}[/bold cyan]",
        title="[bold blue]d2v  ネットワーク構成図[/bold blue]",
        expand=False,
    ))

    # ── 事前検証（--precheck）: error があれば作図せず終了 ──────────
    if args.precheck:
        from d2v import validator
        from d2v.parser import load_model

        console.print(Rule("[bold]事前検証（design lint）[/bold]"))
        try:
            model = load_model(args.input)
        except D2VError as e:
            console.print(f"\n[bold red]✗ {e}[/bold red]\n")
            sys.exit(1)
        report = validator.validate(model)
        console.print(validator.render_report(report))
        if report.counts.get("error", 0) > 0:
            console.print(
                "\n[bold red]✗ 設計上の error を検出したため作図を中止しました。"
                "[/bold red] [dim](--precheck)[/dim]\n"
            )
            sys.exit(1)
        console.print()

    # ── 作図（service 経由。single/split/focus/zone を自動判別）──
    params = D2VParams(
        input_path=args.input,
        output_dir=args.output_dir,
        notation=args.notation,
        routing=args.routing,
        site=args.site,
        no_split=args.no_split,
        no_aggregate=args.no_aggregate,
        focus=args.focus,
        hops=args.hops,
        zone=args.zone,
    )
    try:
        result = service.run_d2v_job(params, progress=_cli_progress)
    except (D2VJobError, D2VError) as e:
        console.print(f"\n[bold red]✗ {e}[/bold red]\n")
        sys.exit(1)

    _print_job_summary(args, result)


def _cli_progress(event: ProgressEvent) -> None:
    """service が emit する進捗を rich で表示する。"""
    if event.stage == "topology":
        console.print(Rule("[bold]Step 1  トポロジ解析[/bold]"))
        console.print(event.extra.get("text", ""))
    elif event.stage == "plan":
        total = event.total or 0
        console.print(Rule(f"[bold]Step 2  作図（{total} 枚）[/bold]"))
        if event.extra.get("mode") == "split":
            console.print(
                f"  [yellow]機器の数が規約の split.max-nodes を超えたため、"
                f"ゾーンの概要とゾーンごとの図の {total} 枚に分けます。[/yellow]"
            )
    elif event.stage == "diagram_done":
        for w in event.extra.get("warnings") or []:
            console.print(f"  [yellow]注意 ({event.extra.get('title', '')}): {w}[/yellow]")


def _print_job_summary(args: argparse.Namespace, result: "service.D2VJobResult") -> None:
    """ジョブ完了後のサマリー（図ごとの物差しと出力ファイル）。"""
    summary = Table(title="作図サマリー", show_header=True, header_style="bold")
    summary.add_column("#", style="dim", width=4, justify="center")
    summary.add_column("図", overflow="fold")
    summary.add_column("機器", justify="right")
    summary.add_column("線", justify="right")
    summary.add_column("交差", justify="right")
    summary.add_column("線の引き方")
    summary.add_column("出力ファイル", overflow="fold")
    for i, output in enumerate(result.outputs, start=1):
        m = output.metrics
        summary.add_row(
            str(i), output.title, str(m.get("nodes", "")), str(m.get("links", "")),
            str(m.get("crossings", "")), str(m.get("routing", args.routing or "")), str(output.final_image),
        )
    console.print()
    console.print(summary)
    console.print(Panel(
        f"枚数             : [bold]{len(result.outputs)}[/bold] 枚\n"
        f"出力ディレクトリ : [bold]{args.output_dir}[/bold]",
        title="[bold green]✓ 完了[/bold green]",
        expand=False,
    ))


def run_v2d(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(
        prog="d2v v2d",
        description="ネットワーク構成図の画像から iida-network-model YAML を生成します。",
    )
    ap.add_argument(
        "--input", "-i",
        required=True,
        type=Path,
        metavar="IMAGE",
        help="入力画像ファイル（PNG / JPEG）",
    )
    ap.add_argument(
        "--output-dir", "-o",
        type=Path,
        default=Path("output/v2d"),
        metavar="DIR",
        help="出力ディレクトリ（デフォルト: output/v2d）",
    )
    ap.add_argument(
        "--truth", "-t",
        type=Path,
        default=None,
        metavar="YAML",
        help="正解トポロジ YAML（指定すると抽出精度を計測する）",
    )
    ap.add_argument(
        "--rerender",
        action="store_true",
        help="生成した YAML を構成図 (SVG) に描き直し、往復を閉じる（描き直しに LLM は使わない）",
    )
    ap.add_argument(
        "--notation",
        type=Path,
        default=None,
        metavar="NOTATION_YAML",
        help="描き直しに使う表記の規約 notation.yaml（省くと .env の D2V_NOTATION_PATH）",
    )
    args = ap.parse_args(argv)

    # 遅延インポート（画像処理系の依存を v2d 実行時のみ読み込む）
    from d2v.v2d import evaluate as v2d_evaluate
    from d2v.v2d import pipeline as v2d_pipeline
    from d2v.v2d.extractor import ExtractionError
    from d2v.v2d.preprocess import ImagePreprocessError

    console.print(Panel(
        f"入力画像         : [bold cyan]{args.input}[/bold cyan]\n"
        f"出力ディレクトリ : [bold cyan]{args.output_dir}[/bold cyan]\n"
        f"精度計測         : "
        + (f"[bold cyan]{args.truth}[/bold cyan]" if args.truth else "[dim]なし[/dim]")
        + "\n再描画           : "
        + ("[bold cyan]あり[/bold cyan]" if args.rerender else "[dim]なし[/dim]"),
        title="[bold blue]v2d  画像 → トポロジ YAML 変換[/bold blue]",
        expand=False,
    ))

    # ── 抽出 → 補正 → YAML 出力 ──────────────────────────────────
    console.print(Rule("[bold]Step 1  画像解析 → YAML 生成[/bold]"))
    console.print("  [dim]vision LLM で構造抽出中...[/dim]")
    try:
        result = v2d_pipeline.run(args.input, args.output_dir)
    except ImagePreprocessError as e:
        console.print(f"\n[bold red]✗ 入力画像エラー:[/bold red] {e}\n")
        sys.exit(1)
    except ExtractionError as e:
        console.print(f"\n[bold red]✗ 抽出エラー:[/bold red] {e}\n")
        sys.exit(1)
    except D2VError as e:
        console.print(f"\n[bold red]✗ {e}[/bold red]\n")
        sys.exit(1)

    # ── 抽出サマリー ──────────────────────────────────────────────
    conf_color = (
        "green" if result.confidence >= 0.8
        else "yellow" if result.confidence >= 0.5
        else "red"
    )
    console.print(Panel(
        f"ノード数         : [bold]{result.node_count}[/bold]\n"
        f"エッジ数         : [bold]{result.edge_count}[/bold]\n"
        f"ゾーン数         : [bold]{result.cluster_count}[/bold]\n"
        f"総合確信度       : [{conf_color}]{result.confidence:.2f}[/{conf_color}]\n"
        f"YAML             : [bold]{result.yaml_path}[/bold]\n"
        f"サイドカー       : [bold]{result.sidecar_path}[/bold]",
        title="[bold green]✓ 抽出完了[/bold green]",
        expand=False,
    ))
    for note in result.diagram.notes[:8]:
        console.print(f"  [dim]· {note}[/dim]")

    # ── 精度計測（正解 YAML があれば） ───────────────────────────
    if args.truth:
        console.print(Rule("[bold]Step 2  抽出精度の計測[/bold]"))
        metrics = v2d_evaluate.evaluate_files(result.yaml_path, args.truth)
        console.print(metrics.summary())

    # ── 再描画（d2v 往復） ────────────────────────────────────────
    if args.rerender:
        console.print(Rule("[bold]Step 3  構成図に描き直す（往復）[/bold]"))
        try:
            image = v2d_evaluate.rerender_with_d2v(
                result.yaml_path,
                args.output_dir / "rerender",
                notation=args.notation,
            )
        except (D2VJobError, D2VError) as e:
            console.print(f"\n[bold red]✗ {e}[/bold red]\n")
            sys.exit(1)
        console.print(Panel(
            f"描き直した図     : [bold]{image}[/bold]",
            title="[bold green]✓ 描き直し完了[/bold green]",
            expand=False,
        ))


# ---------------------------------------------------------------------------
# validate サブコマンド（セマンティック検証 / design lint）
# ---------------------------------------------------------------------------


def run_validate(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(
        prog="d2v validate",
        description="iida-network-model YAML の設計上の問題を検出します（design lint）。",
    )
    ap.add_argument(
        "--input", "-i",
        required=True,
        type=Path,
        metavar="TOPOLOGY_YAML",
        help="検証対象のトポロジ YAML",
    )
    ap.add_argument(
        "--policy",
        type=Path,
        default=None,
        metavar="POLICY_YAML",
        help="ポリシーファイル（zone-transit / zone-redundancy）を追加検証する",
    )
    ap.add_argument(
        "--explain",
        action="store_true",
        help="検出した各 issue に LLM で理由・修正案を付与する（LLM を使用）",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        help="結果を JSON で出力する（機械可読・CI 連携用）",
    )
    ap.add_argument(
        "--strict",
        action="store_true",
        help="warning も不合格（終了コード 1）として扱う",
    )
    args = ap.parse_args(argv)

    from d2v import validator
    from d2v.parser import load_model

    try:
        model = load_model(args.input)
        policies = validator.load_policies(args.policy) if args.policy else None
    except D2VError as e:
        console.print(f"\n[bold red]✗ {e}[/bold red]\n")
        sys.exit(1)

    report = validator.validate(model, policies=policies)

    if args.explain and report.issues:
        try:
            report = validator.explain(report, model)
        except D2VError as e:
            console.print(f"[yellow]説明の生成に失敗しました（検出結果のみ表示）: {e}[/yellow]")

    if args.json:
        console.print_json(report.model_dump_json())
    else:
        console.print(Panel(
            f"入力ファイル : [bold cyan]{args.input}[/bold cyan]"
            + (f"\nポリシー     : [bold cyan]{args.policy}[/bold cyan]" if args.policy else ""),
            title="[bold blue]d2v  セマンティック検証（design lint）[/bold blue]",
            expand=False,
        ))
        console.print(validator.render_report(report))

    sys.exit(0 if report.passed(strict=args.strict) else 1)


# ---------------------------------------------------------------------------
# diff サブコマンド（意味的 diff + 差分図）
# ---------------------------------------------------------------------------


def run_diff(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(
        prog="d2v diff",
        description="2 つのトポロジ YAML の構造差分を検出し、差分図を生成します。",
    )
    ap.add_argument("--before", "-b", required=True, type=Path, metavar="BEFORE_YAML",
                    help="変更前のトポロジ YAML")
    ap.add_argument("--after", "-a", required=True, type=Path, metavar="AFTER_YAML",
                    help="変更後のトポロジ YAML")
    ap.add_argument("--output-dir", "-o", type=Path, default=Path("output/diff"),
                    metavar="DIR", help="差分図の出力先（デフォルト: output/diff）")
    ap.add_argument("--summarize", action="store_true",
                    help="差分を LLM で自然言語要約する（LLM を使用）")
    ap.add_argument("--notation", type=Path, default=None, metavar="NOTATION_YAML",
                    help="差分図に使う表記の規約 notation.yaml（省くと .env の D2V_NOTATION_PATH）")
    ap.add_argument("--routing", choices=list(service.ROUTINGS), default=None,
                    help="差分図の線の引き方（省くと規約の layout.routing）")
    ap.add_argument("--no-image", action="store_true",
                    help="差分図を生成せず、構造差分のみ出力する")
    ap.add_argument("--json", action="store_true",
                    help="構造差分を JSON で出力する")
    ap.add_argument("--exit-zero", action="store_true",
                    help="差分があっても終了コード 0 を返す（既定は差分ありで 1）")
    args = ap.parse_args(argv)

    from d2v import diff as diff_mod
    from d2v.parser import load_model

    try:
        before = load_model(args.before)
        after = load_model(args.after)
    except D2VError as e:
        console.print(f"\n[bold red]✗ {e}[/bold red]\n")
        sys.exit(1)

    topo_diff = diff_mod.compare(before, after)

    if args.summarize and not topo_diff.is_empty():
        try:
            topo_diff = diff_mod.summarize(topo_diff)
        except D2VError as e:
            console.print(f"[yellow]要約の生成に失敗しました（差分のみ表示）: {e}[/yellow]")

    if args.json:
        console.print_json(topo_diff.model_dump_json())
    else:
        console.print(Panel(
            f"変更前 : [bold cyan]{args.before}[/bold cyan]\n"
            f"変更後 : [bold cyan]{args.after}[/bold cyan]",
            title="[bold blue]d2v  トポロジ差分（意味的 diff）[/bold blue]",
            expand=False,
        ))
        console.print(diff_mod.render_diff(topo_diff))

    # 差分図の生成
    if not args.no_image and not topo_diff.is_empty():
        try:
            image = diff_mod.render_diff_diagram(
                before, after, topo_diff, args.output_dir,
                service.resolve_notation(args.notation),
                stem=f"{args.before.stem}__{args.after.stem}", routing=args.routing,
            )
            console.print(Panel(
                f"差分図 : [bold]{image}[/bold]",
                title="[bold green]✓ 差分図を生成しました[/bold green]",
                expand=False,
            ))
        except (D2VJobError, D2VError, ValueError) as e:
            console.print(f"[yellow]差分図の生成に失敗しました: {e}[/yellow]")

    # 終了コード: 差分ありで 1（CI の変更検知用）。--exit-zero で常に 0。
    if args.exit_zero or topo_diff.is_empty():
        sys.exit(0)
    sys.exit(1)


# ---------------------------------------------------------------------------
# serve サブコマンド（ブラウザ GUI: FastAPI + Uvicorn 起動）
# ---------------------------------------------------------------------------


def run_serve(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(
        prog="d2v serve",
        description="ブラウザ GUI（FastAPI）を起動します。",
    )
    ap.add_argument(
        "--host",
        default="127.0.0.1",
        metavar="HOST",
        help="バインドするホスト（デフォルト: 127.0.0.1）。外部公開は自己責任で",
    )
    ap.add_argument(
        "--port", "-p",
        type=int,
        default=8000,
        metavar="PORT",
        help="待ち受けポート（デフォルト: 8000）",
    )
    ap.add_argument(
        "--reload",
        action="store_true",
        help="コード変更を検知して自動リロード（開発用）",
    )
    args = ap.parse_args(argv)

    try:
        import uvicorn
    except ModuleNotFoundError:
        console.print(
            "\n[bold red]✗ GUI に必要な依存がインストールされていません。[/bold red]\n"
            "[dim]次のいずれかを実行してください:[/dim]\n"
            "  [bold]uv sync --extra web[/bold]   [dim]（uv の場合）[/dim]\n"
            "  [bold]pip install -e '.[web]'[/bold]   [dim]（pip の場合）[/dim]\n"
        )
        sys.exit(1)

    url = f"http://{args.host}:{args.port}"
    console.print(Panel(
        f"URL              : [bold cyan]{url}[/bold cyan]\n"
        f"ホスト           : [bold cyan]{args.host}[/bold cyan]\n"
        f"ポート           : [bold cyan]{args.port}[/bold cyan]\n"
        f"自動リロード     : "
        + ("[bold cyan]あり[/bold cyan]" if args.reload else "[dim]なし[/dim]"),
        title="[bold blue]d2v  ブラウザ GUI[/bold blue]",
        expand=False,
    ))
    console.print("  [dim]停止するには Ctrl+C[/dim]\n")

    uvicorn.run(
        "d2v.web.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


# ---------------------------------------------------------------------------
# report サブコマンド（YAML → 設計書抽出）
# ---------------------------------------------------------------------------


def run_report(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(
        prog="d2v report",
        description="iida-network-model YAML から設計書（Markdown / JSON）を生成します。",
    )
    ap.add_argument("--input", "-i", required=True, type=Path, metavar="TOPOLOGY_YAML",
                    help="入力トポロジ YAML")
    ap.add_argument("--output", "-o", type=Path, default=None, metavar="FILE",
                    help="出力先ファイル（省略時は標準出力）")
    ap.add_argument("--format", "-f", choices=["markdown", "json"], default="markdown",
                    help="出力フォーマット（デフォルト: markdown）")
    ap.add_argument("--sections", nargs="+", metavar="SECTION",
                    help="出力するセクションを限定（overview zones devices など）")
    args = ap.parse_args(argv)

    from d2v import docgen
    from d2v.parser import load_model

    try:
        model = load_model(args.input)
    except D2VError as e:
        console.print(f"\n[bold red]✗ {e}[/bold red]\n")
        sys.exit(1)

    data = docgen.extract(model, title=args.input.stem)

    if args.format == "json":
        text = docgen.to_json(data)
    else:
        text = docgen.to_markdown(data, sections=args.sections)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        console.print(f"[bold green]✓ 設計書を出力しました:[/bold green] {args.output}")
    else:
        print(text)


if __name__ == "__main__":
    main()
