"""深化能力单测：运行报告 / 全量规则校验 / 统一执行器 / 在线探测 / 事务 diff / 异步任务池。"""
import json
import shutil
import tempfile
import threading
import time
from pathlib import Path

import pytest

import quant_cast.core.pipeline as pipeline_mod
from quant_cast.core import capabilities as caps_mod
from quant_cast.core.capabilities import capability_summary, probe_capabilities
from quant_cast.core.commands import CommandError, CommandJournal, diff_storyboard
from quant_cast.core.config import AppConfig
from quant_cast.core.context_signal import build_signal
from quant_cast.core.pipeline import Pipeline, STAGE_ORDER
from quant_cast.core.run_report import build_run_report
from quant_cast.core.signal_rules import validate_rules
from quant_cast.mcp.jobs import JobManager


@pytest.fixture
def tmpdir():
    d = Path(tempfile.mkdtemp(prefix="qc_deep_"))
    yield d
    try:
        shutil.rmtree(d, ignore_errors=True)
    except BaseException:
        pass


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("QUANT_CAST_STRICT", raising=False)


def _cfg(**runtime):
    return AppConfig({
        "paths": {"runs": "data/runs", "output": "data/output"},
        "llm": {"provider": "auto", "api_key": "", "base_url": "http://fake/v1"},
        "image": {"provider": "mock"},
        "avatar": {"provider": "mock"},
        "tts": {"provider": "edge_tts"},
        "video": {"renderer": "ffmpeg_card", "width": 1080, "height": 1920,
                  "max_duration_sec": 90},
        "subtitle": {"max_chars_per_line": 14},
        "qc": {"sensitive_words": ["稳赚"], "require_disclaimer": True,
               "disclaimer_text": "内容仅供学习交流", "price_consistency": True},
        "profile_data": {"script": {"max_narration_chars": 280,
                                     "hook_hint": "前 3 秒钩子"},
                         "scene_types": ["hook_text"], "qc_rules": ["sensitive_words"],
                         "corner_badge": "AI 生成"},
        "style_data": {},
        "runtime": {"strict": False, "context_signal": True, "journal": True},
    }, "quant_sci")


def _registry():
    def make(stage):
        def run(ctx):
            ctx.task_dir.joinpath("storyboard.json").write_text(json.dumps({
                "title": "t", "scenes": [{"id": 1, "type": "hook_text",
                                           "narration": f"{stage} 口播"}]}),
                encoding="utf-8")
        return run
    return {s: make(s) for s in STAGE_ORDER}


def _setup(tmpdir, monkeypatch):
    monkeypatch.setattr(pipeline_mod, "PROJECT_ROOT", tmpdir)
    (tmpdir / "data" / "runs").mkdir(parents=True, exist_ok=True)
    return tmpdir / "data" / "runs" / "t1"


def test_run_report_on_success(tmpdir, monkeypatch):
    run_dir = _setup(tmpdir, monkeypatch)
    Pipeline(_cfg(), _registry()).run(task_id="t1")

    report = json.loads((run_dir / "run_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "success"
    assert report["strict"] is False
    assert report["capabilities"]["counts"]["total"] >= 6
    assert report["commands"]["counts"]["done"] == 7
    assert report["commands"]["rollback_targets"] == STAGE_ORDER
    assert report["context_signal"]["count"] == 7
    assert report["context_signal"]["must_rules"] > 0
    assert report["storyboard"]["scene_count"] == 1
    assert "阶段" in report["explain"] and "must" in report["explain"]
    assert len(report["commands"]["timeline"]) == 7


def test_run_report_on_failure(tmpdir, monkeypatch):
    run_dir = _setup(tmpdir, monkeypatch)
    registry = _registry()

    def boom(ctx):
        raise RuntimeError("合成失败")
    registry["s6_compose"] = boom

    with pytest.raises(RuntimeError):
        Pipeline(_cfg(), registry).run(task_id="t1")
    report = json.loads((run_dir / "run_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "failed"
    assert "合成失败" in report["error"]
    assert "中途失败" in report["explain"]


def test_validate_rules_flags_must_violations():
    sig = build_signal(_cfg(), "t1", "s7_qc")
    bad = {
        "narration_chars": 9999, "sensitive_hits": ["稳赚"],
        "has_disclaimer": False, "prices": {"9.9", "19.9"},
        "drama_notice_ok": False, "max_subtitle_chars": 99,
        "duration": 999.0, "scene_types": ["unknown"], "corner_badge": False,
    }
    result = validate_rules(sig, bad)
    assert len(result["violations"]) >= 4
    assert any("qc.sensitive_words" in v for v in result["violations"])
    assert any("qc.require_disclaimer" in v for v in result["violations"])
    assert result["checked"] > 0

    good = {**bad, "narration_chars": 100, "sensitive_hits": [],
            "has_disclaimer": True, "prices": {"9.9"},
            "max_subtitle_chars": 10, "duration": 30.0,
            "scene_types": ["hook_text"], "corner_badge": True}
    assert validate_rules(sig, good)["violations"] == []


def test_graph_node_uses_shared_executor(monkeypatch):
    import quant_cast.orchestration.graph as graph

    calls = []
    monkeypatch.setattr(graph, "load_config", lambda name: _cfg())
    monkeypatch.setattr(graph, "make_context", lambda *a, **k: object())
    monkeypatch.setattr(graph, "execute_stage",
                        lambda ctx, name, fn, **kw: calls.append((name, kw)))
    node = graph._make_node("s1_parse")
    assert node({"profile": "quant_sci", "task_id": "t", "input_path": "x.md"}) == {}
    assert calls[0][0] == "s1_parse"


def test_qc_node_does_not_write_failed_state(monkeypatch):
    import quant_cast.orchestration.graph as graph

    seen = []
    monkeypatch.setattr(graph, "load_config", lambda name: _cfg())
    monkeypatch.setattr(graph, "make_context", lambda *a, **k: type(
        "C", (), {"logger": type("L", (), {"warning": lambda self, *a: None})()})())
    monkeypatch.setattr(graph, "execute_stage",
                        lambda ctx, name, fn, **kw: seen.append(kw))
    assert graph.qc_node({"profile": "quant_sci", "task_id": "t",
                          "input_path": "x.md"})["qc_pass"] is True
    assert seen == [{"record_state": False}]


def test_probe_skips_paid_endpoints(monkeypatch):
    cfg = _cfg()
    cfg.raw["llm"]["api_key"] = "sk-test"
    captured = []

    def fake_probe(url, timeout, headers=None):
        captured.append(url)
        return {"url": url, "reachable": True, "status_code": 200, "latency_ms": 3}

    monkeypatch.setattr(caps_mod, "_http_probe", fake_probe)
    health = probe_capabilities(cfg)
    assert captured and captured[0].endswith("/models")
    assert health["probes"]["llm"]["reachable"] is True
    assert "avatar" in "".join(health["skipped"])


def test_probe_failure_marks_capability_unavailable(monkeypatch):
    cfg = _cfg()
    cfg.raw["llm"]["api_key"] = "sk-test"
    monkeypatch.setattr(caps_mod, "_http_probe", lambda *a, **k: {
        "url": "http://fake/v1/models", "reachable": False,
        "status_code": None, "latency_ms": 5, "error": "connect failed"})
    summary = capability_summary(cfg, probe=True)
    llm = next(c for c in summary["capabilities"] if c["name"] == "llm")
    assert llm["mode"] == "unavailable" and llm["degraded"] is True
    assert "在线探测" in llm["reason"]
    assert summary["health"] is not None


def test_storyboard_diff_details():
    before = {"scene_count": 2, "ids": [1, 2], "types": {"1": "hook_text", "2": "text_card"},
              "narration_chars": 20, "timed": 0}
    after = {"scene_count": 3, "ids": [1, 2, 3],
             "types": {"1": "hook_text", "2": "illustration", "3": "summary"},
             "narration_chars": 35, "timed": 3}
    diff = diff_storyboard(before, after)
    assert diff["change"] == "updated"
    assert diff["scenes_added"] == [3]
    assert diff["narration_chars"]["delta"] == 15
    assert diff["type_changes"][0]["id"] == 2
    assert diff["timed_scenes"]["after"] == 3
    assert diff_storyboard(None, after)["change"] == "created"
    assert diff_storyboard(None, None) is None


def test_snapshot_pruning_blocks_old_rollback(tmpdir):
    j = CommandJournal(tmpdir, max_snapshots=2)
    for i in range(4):
        j.start(f"s{i}")
        (tmpdir / "storyboard.json").write_text(str(i), encoding="utf-8")
        j.commit(f"s{i}")
    assert len([p for p in (tmpdir / "snapshots").iterdir() if p.is_dir()]) == 2
    with pytest.raises(CommandError, match="已被清理"):
        j.rollback("s2")


def test_job_manager_cancel(tmpdir):
    gate = threading.Event()
    jobs = JobManager()

    def fn(job):
        gate.wait(timeout=2)
        return {"ok": True}

    job = jobs.submit(fn, task_id="job_t1")
    assert jobs.cancel(job.job_id) is True
    gate.set()
    for _ in range(40):
        if job.status in ("succeeded", "cancelled", "failed"):
            break
        time.sleep(0.05)
    assert job.status == "cancelled"
    assert jobs.get(job.job_id).to_dict()["job_id"] == job.job_id


def test_build_run_report_is_pure(tmpdir, monkeypatch):
    run_dir = _setup(tmpdir, monkeypatch)
    ctx = pipeline_mod.make_context(_cfg(), "t1")
    before = sorted(p.name for p in run_dir.iterdir())
    payload = build_run_report(ctx)
    assert payload["schema_version"] == "1.0"
    assert sorted(p.name for p in run_dir.iterdir()) == before  # 不写文件
