"""d2v 生成オーケストレーション（CLI・Web GUI 共通）。

構成図は決定論のレイアウト (``d2v.diagram``。LLM・Graphviz なし) で描く。1 枚・分割・機器の周り・ゾーンを
ここで振り分け、UI 非依存の純関数として提供する。進捗は ``ProgressCallback`` 経由で emit し、
CLI は rich 表示へ、Web GUI は SSE へ橋渡しする。

検証エラーは ``D2VJobError`` を送出する（CLI は捕捉して赤字表示＋終了、
Web はエラーレスポンスに変換する）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from d2v import parser
from d2v.progress import ProgressCallback, ProgressEvent, emit

ROUTINGS = ("straight", "ortho", "auto")


class D2VJobError(Exception):
    """ユーザー起因の検証エラー（不正なパラメータ・存在しないノード/ゾーン等）。"""


def resolve_notation(path: str | Path | None = None) -> dict:
    """表記の規約 (notation.yaml) を読む。path が無ければ設定 D2V_NOTATION_PATH (.env)。

    d2v は色・形・線をコードに持たないので、規約が無ければ描けない (D2VJobError)。
    """
    from d2v.diagram import load_notation

    src = str(path) if path else ""
    if not src:
        from d2v.config import settings
        src = settings.d2v_notation_path
    if not src:
        raise D2VJobError(
            "表記の規約 (notation.yaml) がありません。--notation で渡すか、"
            ".env の D2V_NOTATION_PATH に書いてください。"
        )
    try:
        return load_notation(Path(src).expanduser())
    except (OSError, ValueError) as e:
        raise D2VJobError(f"表記の規約を読めません ({src}): {e}") from e


# ---------------------------------------------------------------------------
# パラメータ・結果モデル
# ---------------------------------------------------------------------------


@dataclass
class D2VParams:
    """d2v ジョブのパラメータ（CLI 引数と 1:1 対応）。"""

    input_path: Path
    output_dir: Path = Path("output")
    notation: Path | None = None       # 表記の規約。None なら設定 D2V_NOTATION_PATH
    routing: str | None = None         # 線の引き方 straight / ortho / auto。None なら規約の layout.routing
    site: str | None = None            # 拠点の ID。None ならモデルの機器すべて
    no_split: bool = False             # 規約の split.max-nodes を超えても 1 枚で描く
    no_aggregate: bool = False         # 端末を ×N にまとめない
    focus: list[str] | None = None
    hops: int = 1
    zone: list[str] | None = None
    overlay: list[str] | None = None   # オーバーレイの図だけを描く。ID のリスト (空なら全部)。None なら構成図に足して描く

    @property
    def stem(self) -> str:
        return self.input_path.stem


@dataclass
class DiagramOutput:
    """生成された 1 枚の図の成果物。"""

    key: str            # "all" / "all.zones" / "all.zone.<ゾーン>" / "focus-..." など
    title: str
    final_image: Path   # SVG
    metrics: dict[str, Any] = field(default_factory=dict)   # 物差し (d2v.diagram.metrics)
    warnings: list[str] = field(default_factory=list)


@dataclass
class D2VJobResult:
    """ジョブ全体の結果。"""

    mode: str                       # "single" / "split" / "focus" / "zone" / "overlay"
    outputs: list[DiagramOutput]
    output_dir: Path
    topology_text: str = ""


@dataclass
class V2DJobResult:
    """v2d ジョブ（画像 → YAML）の結果。"""

    yaml_text: str
    yaml_path: Path
    sidecar_path: Path
    original_image: Path
    node_count: int
    edge_count: int
    cluster_count: int
    confidence: float
    notes: list[str] = field(default_factory=list)
    low_confidence_nodes: list[dict] = field(default_factory=list)
    rerender_image: Path | None = None


# ---------------------------------------------------------------------------
# メイン API
# ---------------------------------------------------------------------------


def run_d2v_job(
    params: D2VParams,
    progress: ProgressCallback | None = None,
) -> D2VJobResult:
    """構成図を描く（single / split / focus / zone / overlay を自動判別）。

    Raises:
        D2VJobError: パラメータ検証に失敗した場合。
    """
    from d2v.diagram import build, overlay_views, render, views
    from d2v.diagram.semantics import zones as zones_of

    if params.routing is not None and params.routing not in ROUTINGS:
        raise D2VJobError(f"routing は {' / '.join(ROUTINGS)} のどれかを指定してください。")
    if params.focus is not None and params.zone is not None:
        raise D2VJobError(
            "--focus と --zone は同時に指定できません。どちらか一方を指定してください。"
        )
    if params.overlay is not None and (params.focus is not None or params.zone is not None or params.site):
        raise D2VJobError("--overlay は --focus・--zone・--site と同時に指定できません (モデル全体から描きます)。")
    notation = resolve_notation(params.notation)

    # ── トポロジ解析 ─────────────────────────────────────────────
    model = parser.load_model(params.input_path)
    topology_text = parser.build_text(
        model.devices, model.connections, model.subnets, model.device_map, model.lags
    )
    emit(progress, ProgressEvent(
        stage="topology", message="トポロジ解析完了",
        extra={"text": topology_text},
    ))
    raw = model.raw
    aggregate = not params.no_aggregate
    base = params.site or "all"

    ovs = [(v["key"], f"オーバーレイ {v['name']}", {"view": "overlay", "overlay_id": v["overlay_id"]}) for v in overlay_views(raw)]

    # ── モード判別 → 図のリスト決定 (key, title, render の引数) ──
    plans: list[tuple[str, str, dict[str, Any]]]
    if params.focus is not None:
        mode = "focus"
        if params.hops < 0:
            raise D2VJobError("--hops は 0 以上を指定してください。")
        missing = [fid for fid in params.focus if fid not in model.device_map]
        if missing or not params.focus:
            available = ", ".join(sorted(model.device_map)) or "(なし)"
            raise D2VJobError(
                f"注目ノード {', '.join(missing) or '(指定なし)'} がトポロジに存在しません。"
                f" 利用可能な device-id: {available}"
            )
        ids = list(params.focus)
        plans = [(
            f"focus-{'-'.join(ids)}-{params.hops}hop",
            f"{', '.join(ids)} の周り ({params.hops} ホップ)",
            {"view": "device", "device": ids if len(ids) > 1 or params.hops != 1 else ids[0], "hops": params.hops},
        )]
    elif params.zone is not None:
        mode = "zone"
        known = zones_of(build(raw, notation, site=params.site, aggregate=aggregate))
        missing = [z for z in params.zone if z not in known]
        if missing or not params.zone:
            raise D2VJobError(
                f"ゾーン {', '.join(missing) or '(指定なし)'} がトポロジに存在しません。"
                f" 利用可能なゾーン: {', '.join(known) or '(なし)'}"
            )
        plans = [(f"{base}.zone.{z}", f"ゾーン {z}", {"view": "zone", "zone": z}) for z in params.zone]
    elif params.overlay is not None:
        mode = "overlay"
        by_id = {kw["overlay_id"]: (key, title, kw) for key, title, kw in ovs}
        ids = [i if i in by_id else f"overlay:{i}" for i in params.overlay] or list(by_id)      # sites/overlay は overlay-id だけでもよい
        missing = [i.removeprefix("overlay:") for i in ids if i not in by_id]
        if missing or not ids:
            raise D2VJobError(
                (f"オーバーレイ {', '.join(missing)} は描けません。" if missing else "モデルに描けるオーバーレイがありません。")
                + f" 描けるオーバーレイ: {', '.join(i.removeprefix('overlay:') for i in by_id) or '(なし)'}"
            )
        plans = [by_id[i] for i in dict.fromkeys(ids)]
    else:
        vs = ([{"view": "site", "zone": None, "key": base}] if params.no_split
              else views(raw, notation=notation, site=params.site, aggregate=aggregate))
        mode = "split" if len(vs) > 1 else "single"
        plans = [(
            v["key"],
            "ゾーンの概要" if v["view"] == "zones" else (f"ゾーン {v['zone']}" if v["zone"] else "構成図"),
            {"view": v["view"], "zone": v["zone"]},
        ) for v in vs]
        if not params.site:                # オーバーレイがあれば、1 つにつき 1 枚を足す (拠点の図には入れない)
            plans += ovs

    emit(progress, ProgressEvent(
        stage="plan", message=f"モード: {mode}", total=len(plans), extra={"mode": mode},
    ))

    # ── 実行 ─────────────────────────────────────────────────────
    params.output_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[DiagramOutput] = []
    for idx, (key, title, kw) in enumerate(plans):
        emit(progress, ProgressEvent(
            stage="diagram_start", iteration=idx, total=len(plans), message=title,
            extra={"key": key, "title": title, "mode": mode},
        ))
        try:
            d = render(raw, notation=notation, site=params.site, aggregate=aggregate,
                       title=" / ".join(x for x in (params.site, title) if x),
                       routing=params.routing, **kw)
        except ValueError as e:
            raise D2VJobError(str(e)) from e
        path = params.output_dir / f"{params.stem}_{_safe(key)}.svg"
        path.write_text(d.svg, encoding="utf-8")
        output = DiagramOutput(key=key, title=title, final_image=path,
                               metrics=dict(d.metrics), warnings=list(d.warnings))
        outputs.append(output)
        emit(progress, ProgressEvent(
            stage="diagram_done", iteration=idx, total=len(plans), message=f"{title} 完了",
            extra={"key": key, "title": title, "image": str(path), "metrics": output.metrics,
                   "warnings": output.warnings},
        ))

    emit(progress, ProgressEvent(
        stage="job_done", message="ジョブ完了", total=len(outputs),
        extra={"mode": mode, "output_dir": str(params.output_dir)},
    ))
    return D2VJobResult(mode=mode, outputs=outputs, output_dir=params.output_dir, topology_text=topology_text)


def _safe(key: str) -> str:
    """ファイル名に使えない文字を置き換える。"""
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in key)


# ---------------------------------------------------------------------------
# v2d ジョブ（画像 → YAML）
# ---------------------------------------------------------------------------


def run_v2d_job(
    image_path: Path,
    output_dir: Path,
    rerender: bool = False,
    notation: str | Path | None = None,
    progress: ProgressCallback | None = None,
) -> V2DJobResult:
    """画像から iida-network-model YAML を抽出し、任意で構成図に描き直す。

    Args:
        image_path: 入力画像。
        output_dir: 出力ディレクトリ（ジョブ専用）。
        rerender: True なら構成図 (d2v.diagram) で描き直す（LLM なし）。
        notation: 描き直しに使う表記の規約。None なら設定 D2V_NOTATION_PATH。
        progress: 進捗コールバック。
    """
    # 画像処理系は遅延インポート（v2d 実行時のみ読み込む）
    from d2v.v2d import pipeline as v2d_pipeline

    # ── 抽出 → 補正 → YAML 化 ────────────────────────────────────
    emit(progress, ProgressEvent(stage="v2d_extract", message="画像を解析中（vision LLM）..."))
    result = v2d_pipeline.run(image_path, output_dir)
    emit(progress, ProgressEvent(
        stage="v2d_extracted", message="抽出完了",
        extra={
            "nodes": result.node_count,
            "edges": result.edge_count,
            "clusters": result.cluster_count,
            "confidence": result.confidence,
        },
    ))

    low_conf = [
        {"id": n.id, "hostname": n.hostname, "confidence": n.confidence}
        for n in result.diagram.nodes
        if n.confidence < 0.7
    ]

    # ── 再描画（d2v 往復） ────────────────────────────────────────
    rerender_image: Path | None = None
    if rerender:
        emit(progress, ProgressEvent(stage="v2d_rerender_start", message="d2v で再描画中..."))
        rerender_image = v2d_pipeline.rerender_with_d2v(
            result.yaml_path, output_dir / "rerender", notation=notation
        )
        emit(progress, ProgressEvent(
            stage="v2d_rerender", message="再描画完了",
            extra={"image": str(rerender_image)},
        ))

    emit(progress, ProgressEvent(stage="job_done", message="ジョブ完了"))
    return V2DJobResult(
        yaml_text=result.yaml_text,
        yaml_path=result.yaml_path,
        sidecar_path=result.sidecar_path,
        original_image=image_path,
        node_count=result.node_count,
        edge_count=result.edge_count,
        cluster_count=result.cluster_count,
        confidence=result.confidence,
        notes=list(result.diagram.notes),
        low_confidence_nodes=low_conf,
        rerender_image=rerender_image,
    )


# ---------------------------------------------------------------------------
# Web ハンドラクラス（app.py 薄いルータから委譲される / HTTP 非依存）
# ---------------------------------------------------------------------------

_WEB_ROOT = Path(__file__).resolve().parent.parent.parent.parent


class ValidateHandler:
    """セマンティック検証のビジネスロジック。"""

    def handle(self, model, explain: bool, strict: bool) -> dict:
        from d2v import validator

        report = validator.validate(model)
        explain_error: str | None = None
        if explain and report.issues:
            try:
                report = validator.explain(report, model)
            except Exception as e:  # noqa: BLE001
                explain_error = f"説明の生成に失敗しました: {e}"
        return {
            "ok": report.ok,
            "passed": report.passed(strict=strict),
            "counts": report.counts,
            "issues": [i.model_dump() for i in report.issues],
            "explain_error": explain_error,
        }


class DiffHandler:
    """意味的 diff のビジネスロジック。"""

    def handle(
        self,
        before_model,
        after_model,
        summarize: bool,
        image: bool,
        notation: str | None = None,
        store_image: Callable[[str, Path], None] | None = None,
    ) -> dict:
        import uuid

        from d2v import diff as diff_mod

        topo_diff = diff_mod.compare(before_model, after_model)
        summary_error: str | None = None
        if summarize and not topo_diff.is_empty():
            try:
                topo_diff = diff_mod.summarize(topo_diff)
            except Exception as e:  # noqa: BLE001
                summary_error = f"要約の生成に失敗しました: {e}"

        image_token: str | None = None
        image_error: str | None = None
        if image and not topo_diff.is_empty():
            image_token = uuid.uuid4().hex
            out_dir = _WEB_ROOT / "output" / "webui" / "diff" / image_token
            try:
                img = diff_mod.render_diff_diagram(
                    before_model, after_model, topo_diff, out_dir,
                    resolve_notation(notation), stem="diff",
                )
                if store_image is not None:
                    store_image(image_token, img)
            except Exception as e:  # noqa: BLE001
                image_token = None
                image_error = f"差分図を描けません: {e}"

        return {
            "diff": topo_diff.model_dump(),
            "is_empty": topo_diff.is_empty(),
            "image_token": image_token,
            "format": "svg",
            "image_error": image_error,
            "summary_error": summary_error,
        }


class LintHandler:
    """design lint のビジネスロジック。"""

    def handle(self, model, text: str, strict: bool) -> dict:
        from d2v import edit_assist, validator

        report = validator.validate(model)
        sym = edit_assist.symbol_lines(text)
        issues: list[dict] = []
        for iss in report.issues:
            line: int | None = None
            for t in iss.targets:
                if t in sym:
                    line = sym[t]
                    break
            issues.append({
                "rule": iss.rule, "severity": iss.severity,
                "message": iss.message, "targets": iss.targets, "line": line,
            })
        return {
            "ok": report.ok,
            "passed": report.passed(strict=strict),
            "counts": report.counts,
            "issues": issues,
        }


class ReportHandler:
    """設計書生成のビジネスロジック。"""

    def handle(self, model, title: str, fmt: str, sections: list[str] | None) -> dict:
        from d2v import docgen

        data = docgen.extract(model, title=title)
        content = docgen.to_json(data) if fmt == "json" else docgen.to_markdown(data, sections=sections)
        return {"format": fmt, "content": content, "title": title}
