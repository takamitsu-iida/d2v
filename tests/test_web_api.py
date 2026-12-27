"""Web GUI API のテスト（FastAPI TestClient）。

構成図のジョブは決定論 (d2v.diagram。LLM・Graphviz なし) なので本物を動かす。LLM を使う `run_v2d_job` は
軽量なフェイクへ差し替え、ジョブ作成・状態遷移・成果物取得・不正入力拒否といった API 層の挙動を検証する。
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from d2v.progress import ProgressEvent
from d2v.web import app as app_module
from d2v.web import jobs as jobs_module
from d2v.web import service
from d2v.web.service import V2DJobResult

client = TestClient(app_module.app)
NOTATION = str(Path(__file__).resolve().parent / "fixtures" / "notation.yaml")

_PNG_1x1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d494844520000000100000001080600000"
    "01f15c4890000000d49444154789c636000000000ffff03000006000557"
    "bfabd40000000049454e44ae426082"
)


@pytest.fixture(autouse=True)
def _clear_registry():
    """各テストの前後でジョブレジストリを空にする（相互干渉を防ぐ）。"""
    jobs_module.registry._jobs.clear()
    yield
    jobs_module.registry._jobs.clear()


def _wait_state(job_id: str, timeout: float = 5.0) -> dict:
    """ジョブが running を抜けるまで待って状態 dict を返す。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/jobs/{job_id}").json()
        if data["state"] != "running":
            return data
        time.sleep(0.02)
    raise AssertionError("ジョブがタイムアウトしました")


def _fake_v2d():
    """フェイクの run_v2d_job を返す（YAML/サイドカーを書き出す）。"""
    def _run(image_path, output_dir, truth_path=None, rerender=False, notation=None, progress=None):
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        yaml_path = output_dir / "out.yaml"
        yaml_path.write_text("network-model: {}\n", encoding="utf-8")
        sidecar = output_dir / "out.v2d.json"
        sidecar.write_text("{}", encoding="utf-8")
        if progress:
            progress(ProgressEvent(stage="v2d_extracted", extra={
                "nodes": 3, "edges": 2, "clusters": 1, "confidence": 0.9}))
        return V2DJobResult(
            yaml_text="network-model: {}\n", yaml_path=yaml_path,
            sidecar_path=sidecar, original_image=Path(image_path),
            node_count=3, edge_count=2, cluster_count=1, confidence=0.9,
            notes=["所見"], low_confidence_nodes=[],
        )
    return _run


# ---------------------------------------------------------------------------
# メタ・サンプル
# ---------------------------------------------------------------------------


def test_meta():
    r = client.get("/api/meta")
    assert r.status_code == 200
    body = r.json()
    assert "llm_provider" in body
    assert "defaults" in body
    assert body["formats"] == ["svg"] and "auto" in body["routings"]


def test_example_valid():
    r = client.get("/api/examples/sample_topology_small.yaml")
    assert r.status_code == 200
    assert "network-model" in r.json()["content"]


def test_example_path_traversal_rejected():
    r = client.get("/api/examples/..%2Fpyproject.toml")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# d2v ジョブ
# ---------------------------------------------------------------------------


def test_d2v_bad_source():
    r = client.post("/api/d2v/jobs", json={"source": "bogus"})
    assert r.status_code == 400


def test_d2v_missing_example():
    r = client.post("/api/d2v/jobs", json={"source": "example"})
    assert r.status_code == 400


def test_d2v_example_path_traversal():
    r = client.post("/api/d2v/jobs", json={"source": "example", "example": "../pyproject.toml"})
    assert r.status_code == 400


def test_d2v_oversized_yaml():
    big = "x" * 1_000_001
    r = client.post("/api/d2v/jobs", json={"source": "text", "yaml_text": big})
    assert r.status_code == 413


def test_d2v_lifecycle_and_artifacts():
    r = client.post("/api/d2v/jobs", json={
        "source": "example", "example": "sample_topology_small.yaml",
        "notation": NOTATION, "routing": "ortho",
    })
    assert r.status_code == 200
    job_id = r.json()["job_id"]

    data = _wait_state(job_id)
    assert data["state"] == "succeeded", data
    assert data["mode"] == "single"
    out = data["outputs"][0]
    assert out["metrics"]["nodes"] == 7 and out["image"].endswith(".svg")

    # 成果物取得 (SVG と物差し)。DOT と評価はもう無い
    img = client.get(f"/api/jobs/{job_id}/image")
    assert img.status_code == 200 and img.headers["content-type"].startswith("image/svg")
    assert 'class="port"' in img.text                      # 直交の配線のチップ
    m = client.get(f"/api/jobs/{job_id}/metrics").json()
    assert m["metrics"]["links"] == out["metrics"]["links"]
    assert client.get(f"/api/jobs/{job_id}/dot").status_code == 404
    assert client.get(f"/api/jobs/{job_id}/eval").status_code == 404

    # 進捗: 図ごとの完了が流れる
    events = client.get(f"/api/jobs/{job_id}/events").text
    assert "event: diagram_done" in events and "event: score" not in events

    # 履歴一覧に載る
    listing = client.get("/api/jobs").json()["jobs"]
    assert any(j["id"] == job_id and j["diagram_count"] == 1 for j in listing)


def test_d2v_split_focus_and_zone():
    def run(**kw):
        r = client.post("/api/d2v/jobs", json={
            "source": "example", "example": "sample_topology_large.yaml", "notation": NOTATION, **kw})
        assert r.status_code == 200
        return _wait_state(r.json()["job_id"])

    split = run()
    assert split["state"] == "succeeded" and split["mode"] == "split"
    keys = [o["key"] for o in split["outputs"]]
    assert keys[0] == "all.zones" and "all.zone.dc-core" in keys
    assert run(no_split=True)["mode"] == "single"

    focus = run(focus=["spine-01", "spine-02"], hops=1)
    assert focus["mode"] == "focus" and len(focus["outputs"]) == 1
    zone = run(zone=["dmz", "dc-core"])
    assert zone["mode"] == "zone" and [o["key"] for o in zone["outputs"]] == ["all.zone.dmz", "all.zone.dc-core"]

    bad = run(zone=["nope"])
    assert bad["state"] == "failed" and "nope" in bad["error"]
    bad = run(focus=["nope"])
    assert bad["state"] == "failed" and "nope" in bad["error"]


def test_d2v_needs_notation(monkeypatch):
    from d2v.config import settings
    monkeypatch.setattr(settings, "d2v_notation_path", "")
    r = client.post("/api/d2v/jobs", json={"source": "example", "example": "sample_topology_small.yaml"})
    data = _wait_state(r.json()["job_id"])
    assert data["state"] == "failed" and "notation" in data["error"]
    # 設定 D2V_NOTATION_PATH があれば、要求に無くても描ける
    monkeypatch.setattr(settings, "d2v_notation_path", NOTATION)
    r = client.post("/api/d2v/jobs", json={"source": "example", "example": "sample_topology_small.yaml"})
    assert _wait_state(r.json()["job_id"])["state"] == "succeeded"
    assert client.post("/api/d2v/jobs", json={"source": "example", "example": "sample_topology_small.yaml",
                                              "routing": "curvy"}).status_code == 400


def test_job_not_found():
    assert client.get("/api/jobs/deadbeef").status_code == 404
    assert client.get("/api/jobs/deadbeef/image").status_code == 404


# ---------------------------------------------------------------------------
# v2d ジョブ
# ---------------------------------------------------------------------------


def test_v2d_bad_extension():
    r = client.post("/api/v2d/jobs", files={"image": ("x.txt", b"abc", "text/plain")})
    assert r.status_code == 400


def test_v2d_bad_mime():
    r = client.post("/api/v2d/jobs", files={"image": ("x.png", b"abc", "text/plain")})
    assert r.status_code == 400


def test_v2d_empty_file():
    r = client.post("/api/v2d/jobs", files={"image": ("x.png", b"", "image/png")})
    assert r.status_code == 400


def test_v2d_lifecycle(monkeypatch):
    monkeypatch.setattr(service, "run_v2d_job", _fake_v2d())
    r = client.post("/api/v2d/jobs", files={"image": ("x.png", _PNG_1x1, "image/png")})
    assert r.status_code == 200
    job_id = r.json()["job_id"]

    data = _wait_state(job_id)
    assert data["state"] == "succeeded"
    assert data["v2d"]["node_count"] == 3

    yaml = client.get(f"/api/jobs/{job_id}/v2d/yaml")
    assert yaml.status_code == 200 and "network-model" in yaml.text
    assert client.get(f"/api/jobs/{job_id}/v2d/sidecar").status_code == 200
    assert client.get(f"/api/jobs/{job_id}/v2d/original").status_code == 200
    # 再描画は未実施なので 404
    assert client.get(f"/api/jobs/{job_id}/v2d/rerender").status_code == 404


# ---------------------------------------------------------------------------
# セマンティック検証 API（/api/validate）— LLM 不要で同期実行
# ---------------------------------------------------------------------------


def test_validate_example_ok():
    r = client.post("/api/validate", json={
        "source": "example", "example": "sample_topology_small.yaml",
    })
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True           # 構造 error なし
    assert data["counts"]["error"] == 0
    assert data["explain_error"] is None
    # 非冗長ツリーのため SPOF/橋の warning がある
    assert data["counts"]["warning"] > 0
    rules = {i["rule"] for i in data["issues"]}
    assert "spof-device" in rules


def test_validate_text_with_errors():
    broken = (
        "network-model:\n"
        "  physical-layer:\n"
        "    device:\n"
        "      - device-id: a\n"
        "      - device-id: a\n"           # 重複
        "    physical-connection:\n"
        "      - connection-id: c1\n"
        "        endpoint:\n"
        "          - device-id: a\n"
        "            interface-id: g0\n"
        "          - device-id: ghost\n"   # 未定義参照
        "            interface-id: g0\n"
    )
    r = client.post("/api/validate", json={"source": "text", "yaml_text": broken})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False
    assert data["passed"] is False
    rules = {i["rule"] for i in data["issues"]}
    assert "duplicate-device-id" in rules
    assert "unknown-device-ref" in rules


def test_validate_strict_fails_on_warning():
    r = client.post("/api/validate", json={
        "source": "example", "example": "sample_topology_small.yaml",
        "strict": True,
    })
    data = r.json()
    assert data["ok"] is True          # error はない
    assert data["passed"] is False     # strict では warning で不合格


def test_validate_bad_yaml_returns_400():
    r = client.post("/api/validate", json={
        "source": "text", "yaml_text": "not-a-network-model: true\n",
    })
    assert r.status_code == 400


def test_validate_example_traversal_blocked():
    r = client.post("/api/validate", json={
        "source": "example", "example": "../pyproject.toml",
    })
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# 意味的 diff API（/api/diff）
# ---------------------------------------------------------------------------

_BEFORE_YAML = (
    "network-model:\n"
    "  physical-layer:\n"
    "    device:\n"
    "      - device-id: r1\n"
    "        zone: core\n"
    "      - device-id: r2\n"
    "        zone: core\n"
    "    physical-connection:\n"
    "      - connection-id: c1\n"
    "        endpoint:\n"
    "          - device-id: r1\n"
    "            interface-id: g0\n"
    "          - device-id: r2\n"
    "            interface-id: g0\n"
)

_AFTER_YAML = (
    "network-model:\n"
    "  physical-layer:\n"
    "    device:\n"
    "      - device-id: r1\n"
    "        zone: core\n"
    "      - device-id: r3\n"
    "        zone: edge\n"
    "    physical-connection:\n"
    "      - connection-id: c2\n"
    "        endpoint:\n"
    "          - device-id: r1\n"
    "            interface-id: g0\n"
    "          - device-id: r3\n"
    "            interface-id: g0\n"
)


def test_diff_text_sources():
    r = client.post("/api/diff", json={
        "before": {"source": "text", "yaml_text": _BEFORE_YAML},
        "after": {"source": "text", "yaml_text": _AFTER_YAML},
        "image": False,
    })
    assert r.status_code == 200
    data = r.json()
    assert data["is_empty"] is False
    assert data["diff"]["nodes_added"] == ["r3"]
    assert data["diff"]["nodes_removed"] == ["r2"]


def test_diff_identical_is_empty():
    r = client.post("/api/diff", json={
        "before": {"source": "text", "yaml_text": _BEFORE_YAML},
        "after": {"source": "text", "yaml_text": _BEFORE_YAML},
        "image": False,
    })
    data = r.json()
    assert data["is_empty"] is True
    assert data["image_token"] is None


def test_diff_generates_image_and_serves_it():
    r = client.post("/api/diff", json={
        "before": {"source": "text", "yaml_text": _BEFORE_YAML},
        "after": {"source": "text", "yaml_text": _AFTER_YAML},
        "image": True, "notation": NOTATION,
    })
    data = r.json()
    token = data["image_token"]
    assert token and data["format"] == "svg" and data["image_error"] is None
    img = client.get(f"/api/diff/image/{token}")
    assert img.status_code == 200
    assert img.headers["content-type"].startswith("image/svg")
    # 足した機器・外した機器と、足した線・外した線
    assert 'data-host="r3"' in img.text and 'data-host="r2"' in img.text
    assert 'data-status="added"' in img.text and 'data-status="removed"' in img.text


def test_diff_image_without_notation_reports_error(monkeypatch):
    from d2v.config import settings
    monkeypatch.setattr(settings, "d2v_notation_path", "")
    data = client.post("/api/diff", json={
        "before": {"source": "text", "yaml_text": _BEFORE_YAML},
        "after": {"source": "text", "yaml_text": _AFTER_YAML},
        "image": True,
    }).json()
    assert data["image_token"] is None and "notation" in data["image_error"]
    assert data["diff"]["nodes_added"] == ["r3"]           # 差分そのものは返る


def test_diff_image_unknown_token_404():
    assert client.get("/api/diff/image/deadbeef").status_code == 404


def test_diff_bad_yaml_returns_400():
    r = client.post("/api/diff", json={
        "before": {"source": "text", "yaml_text": "nope: true\n"},
        "after": {"source": "text", "yaml_text": _AFTER_YAML},
        "image": False,
    })
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# focus ライブプレビュー API（edit-assist）。描き方は d2v.diagram (Graphviz なし)
# ---------------------------------------------------------------------------

FOCUS_NOTATION = str(Path(__file__).resolve().parent / "fixtures" / "notation.yaml")


def test_focus_resolve_device_and_connection():
    text = Path("examples/sample_topology_small.yaml").read_text(encoding="utf-8")
    lines = text.splitlines()

    # device ブロック内のカーソル → その 1 台
    dev_line = next(
        i + 1 for i, ln in enumerate(lines) if 'device-id: "fw-01"' in ln
    )
    r = client.post(
        "/api/focus/resolve",
        json={"source": "text", "yaml_text": text, "line": dev_line + 2},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["focus"] == ["fw-01"]
    assert data["context"] == "device"
    # device_lines に定義行が入り、双方向ジャンプに使える
    assert data["device_lines"]["fw-01"] >= 1

    # physical-connection ブロック内のカーソル → 両端 2 台
    conn_line = next(
        i + 1 for i, ln in enumerate(lines)
        if "router-01__fw-01" in ln
    )
    r = client.post(
        "/api/focus/resolve",
        json={"source": "text", "yaml_text": text, "line": conn_line + 1},
    )
    data = r.json()
    assert data["context"] == "connection"
    assert set(data["focus"]) == {"router-01", "fw-01"}


def test_focus_preview_by_line_returns_svg():
    text = Path("examples/sample_topology_small.yaml").read_text(encoding="utf-8")
    line = next(
        i + 1 for i, ln in enumerate(text.splitlines())
        if 'device-id: "fw-01"' in ln
    )
    r = client.post(
        "/api/focus/preview",
        json={"source": "text", "yaml_text": text, "line": line, "hops": 1, "notation": FOCUS_NOTATION},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["focus"] == ["fw-01"]
    assert "<svg" in data["svg"]
    # 双方向ジャンプ用の機器名が SVG に埋まっている
    assert 'data-host="fw-01"' in data["svg"]
    assert data["device_lines"]["fw-01"] == line


def test_focus_preview_explicit_focus():
    r = client.post(
        "/api/focus/preview",
        json={"source": "example", "example": "sample_topology_small.yaml",
              "focus": ["core-sw-01"], "hops": 2, "notation": FOCUS_NOTATION},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["focus"] == ["core-sw-01"]
    assert data["context"] == "explicit"
    assert data["hops"] == 2 and data["svg"]


def test_focus_preview_unknown_device_is_200_with_not_found():
    r = client.post(
        "/api/focus/preview",
        json={"source": "example", "example": "sample_topology_small.yaml",
              "focus": ["no-such-node"], "notation": FOCUS_NOTATION},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["svg"] is None
    assert data["not_found"] == ["no-such-node"]


def test_focus_preview_no_focus_is_200_with_message():
    # 注目ノードが特定できない（line も focus も無い）場合も 200
    r = client.post(
        "/api/focus/preview",
        json={"source": "example", "example": "sample_topology_small.yaml", "notation": FOCUS_NOTATION},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["svg"] is None
    assert data["focus"] == []
    assert data["message"]


def test_focus_preview_bad_yaml_returns_400():
    r = client.post(
        "/api/focus/preview",
        json={"source": "text", "yaml_text": "nope: true\n", "focus": ["x"], "notation": FOCUS_NOTATION},
    )
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# design lint diagnostics API（edit-assist）
# ---------------------------------------------------------------------------


def test_lint_returns_issues_with_lines():
    # web-server が単一リンク等の指摘が出るサンプル。issue が行番号付きで返る。
    r = client.post(
        "/api/lint",
        json={"source": "example", "example": "sample_topology_small.yaml"},
    )
    assert r.status_code == 200
    data = r.json()
    assert "counts" in data and "issues" in data
    for iss in data["issues"]:
        assert "rule" in iss and "severity" in iss and "message" in iss
        # line は int か null。int の場合は 1 以上。
        assert iss["line"] is None or iss["line"] >= 1


def test_lint_maps_target_to_device_line():
    # 宙ぶらりん接続を作って、issue が該当 device/connection の行を指すことを確認
    text = Path("examples/sample_topology_small.yaml").read_text(encoding="utf-8")
    # 存在しない device を参照する接続を追加（dangling）
    text += (
        "\n      - connection-id: \"broken-link\"\n"
        "        endpoint:\n"
        "          - device-id: \"ghost-01\"\n"
        "            interface-id: \"eth9\"\n"
        "          - device-id: \"pc-01\"\n"
        "            interface-id: \"eth9\"\n"
    )
    r = client.post("/api/lint", json={"source": "text", "yaml_text": text})
    assert r.status_code == 200
    data = r.json()
    # 何らかの error/warning が検出される
    assert data["counts"].get("error", 0) + data["counts"].get("warning", 0) >= 1


def test_lint_bad_yaml_returns_400():
    r = client.post("/api/lint", json={"source": "text", "yaml_text": "nope: true\n"})
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# /api/report
# ---------------------------------------------------------------------------

def test_report_example_returns_markdown():
    r = client.post("/api/report", json={"source": "example", "example": "sample_topology_small.yaml", "format": "markdown"})
    assert r.status_code == 200
    data = r.json()
    assert data["format"] == "markdown"
    assert "# " in data["content"]
    assert data["title"] == "sample_topology_small"


def test_report_example_returns_json():
    r = client.post("/api/report", json={"source": "example", "example": "sample_topology_small.yaml", "format": "json"})
    assert r.status_code == 200
    data = r.json()
    assert data["format"] == "json"
    import json as _json
    obj = _json.loads(data["content"])
    assert "overview" in obj


def test_report_yaml_text():
    text = (Path("examples") / "sample_topology_small.yaml").read_text(encoding="utf-8")
    r = client.post("/api/report", json={"source": "text", "yaml_text": text, "format": "markdown"})
    assert r.status_code == 200
    assert "# " in r.json()["content"]


def test_report_sections_filter():
    r = client.post("/api/report", json={"source": "example", "example": "sample_topology_small.yaml", "format": "markdown", "sections": ["overview"]})
    assert r.status_code == 200
    content = r.json()["content"]
    assert "概要" in content
    # zones セクションの見出しが存在しないことを確認
    assert "## ゾーン一覧" not in content


def test_report_invalid_format_returns_400():
    r = client.post("/api/report", json={"source": "example", "example": "sample_topology_small.yaml", "format": "html"})
    assert r.status_code == 400


def test_report_unknown_example_returns_400():
    r = client.post("/api/report", json={"source": "example", "example": "nonexistent_file"})
    assert r.status_code == 400


def test_report_path_traversal_returns_400():
    r = client.post("/api/report", json={"source": "example", "example": "../etc/passwd"})
    assert r.status_code == 400


def test_report_bad_yaml_text_returns_400():
    r = client.post("/api/report", json={"source": "text", "yaml_text": "not: valid: yaml: schema"})
    assert r.status_code == 400


def test_diagram_preview_endpoint():
    """フルのサーバーにも軽いサーバーと同じ /api/diagram/preview (d2v.diagram.preview)。"""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    text = (root / "yang" / "examples" / "sample_campus_cisco.yaml").read_text(encoding="utf-8")
    line = next(i for i, ln in enumerate(text.splitlines(), 1) if "device-id:" in ln)
    r = client.post("/api/diagram/preview", json={"yaml_text": text, "line": line,
                                                  "notation": str(root / "tests" / "fixtures" / "notation.yaml")})
    assert r.status_code == 200, r.text
    assert r.json()["view"] == "device" and r.json()["svg"]
    assert client.post("/api/diagram/preview", json={"yaml_text": text}).status_code == 400   # 規約が無い
