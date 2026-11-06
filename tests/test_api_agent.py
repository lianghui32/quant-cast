"""REST 新增端点：能力门控预览 / Context Signal / 事务 / 运行报告 / 回滚安全。"""
import json
import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import quant_cast.api.main as main_mod
from quant_cast.api.main import app
from quant_cast.core.commands import CommandJournal
from quant_cast.core.context_signal import ContextSignalStore, build_signal

client = TestClient(app)


@pytest.fixture
def tmpdir():
    d = Path(tempfile.mkdtemp(prefix="qc_api_agent_"))
    yield d
    try:
        shutil.rmtree(d, ignore_errors=True)
    except BaseException:
        pass


def _fake_task(tmpdir, monkeypatch, tid="t_agent_1"):
    """在临时项目根下造一个带完整可观测产物的任务。"""
    monkeypatch.setattr(main_mod, "PROJECT_ROOT", tmpdir)
    run_dir = tmpdir / "data" / "runs" / tid
    run_dir.mkdir(parents=True)
    (run_dir / "task_state.json").write_text(json.dumps({
        "task_id": tid, "profile": "quant_sci",
        "stages": {"s1_parse": "done", "s2_storyboard": "done", "s5_tts": "done"},
        "artifacts": {"storyboard.json": str(run_dir / "storyboard.json")},
        "error": None}, ensure_ascii=False), encoding="utf-8")
    (run_dir / "run_report.json").write_text(json.dumps({
        "schema_version": "1.0", "task_id": tid, "status": "success",
        "explain": "测试运行报告", "commands": {"counts": {"done": 3}},
        "context_signal": {"count": 3, "must_rules": 4},
        "storyboard": {"scene_count": 1, "narration_chars": 12},
        "qc": {"pass": True, "checks": []}, "artifacts": ["storyboard.json"],
    }, ensure_ascii=False), encoding="utf-8")
    (run_dir / "qc_report.json").write_text(
        json.dumps({"pass": True, "checks": [{"name": "context_signal", "ok": True}]}),
        encoding="utf-8")

    journal = CommandJournal(run_dir, max_snapshots=5)
    for stage in ("s1_parse", "s2_storyboard", "s5_tts"):
        journal.start(stage)
        (run_dir / "storyboard.json").write_text(
            json.dumps({"scenes": [{"id": 1, "type": "hook_text", "narration": stage}]}),
            encoding="utf-8")
        journal.commit(stage)

    store = ContextSignalStore(run_dir)
    store.emit(build_signal(main_mod.load_config("quant_sci"), tid, "s5_tts"))
    return tid, run_dir


def test_capabilities_endpoint():
    r = client.get("/capabilities?profile=quant_sci&strict=true&probe=false")
    assert r.status_code == 200
    data = r.json()
    assert data["strict"] is True
    assert data["counts"]["total"] >= 6
    assert all({"name", "mode", "degraded", "reason"} <= set(c)
               for c in data["capabilities"])


def test_context_history_report_endpoints(tmpdir, monkeypatch):
    tid, _ = _fake_task(tmpdir, monkeypatch)

    ctx = client.get(f"/tasks/{tid}/context").json()
    assert ctx["latest"]["stage"] == "s5_tts"
    assert "Context Signal" in ctx["agent_text"]

    hist = client.get(f"/tasks/{tid}/history").json()
    assert hist["counts"]["done"] == 3
    assert hist["rollback_targets"] == ["s1_parse", "s2_storyboard", "s5_tts"]
    assert all("storyboard_diff" in c for c in hist["commands"])

    report = client.get(f"/tasks/{tid}/report").json()
    assert report["explain"] == "测试运行报告"

    qc = client.get(f"/tasks/{tid}/qc").json()
    assert qc["checks"][0]["name"] == "context_signal"


def test_rollback_dry_run_and_running_conflict(tmpdir, monkeypatch):
    tid, _ = _fake_task(tmpdir, monkeypatch)

    dry = client.post(f"/tasks/{tid}/rollback",
                      json={"to_stage": "s5_tts", "dry_run": True})
    assert dry.status_code == 200
    assert dry.json()["applied"] is False
    assert dry.json()["restore_from"] == "s2_storyboard"

    saved = main_mod.TASKS.get(tid)
    main_mod.TASKS[tid] = {"task_id": tid, "status": "running"}
    try:
        conflict = client.post(f"/tasks/{tid}/rollback",
                               json={"to_stage": "s5_tts"})
        assert conflict.status_code == 409
    finally:
        if saved is None:
            main_mod.TASKS.pop(tid, None)
        else:
            main_mod.TASKS[tid] = saved


def test_rollback_resume_dry_run(tmpdir, monkeypatch):
    tid, _ = _fake_task(tmpdir, monkeypatch)
    r = client.post(f"/tasks/{tid}/rollback-resume",
                    json={"to_stage": "s5_tts", "dry_run": True})
    assert r.status_code == 202
    payload = r.json()
    assert payload["dry_run"] is True
    assert payload["resume"] is None
    assert payload["rollback"]["applied"] is False


def test_task_detail_carries_signal(tmpdir, monkeypatch):
    tid, _ = _fake_task(tmpdir, monkeypatch)
    main_mod.TASKS[tid] = {"task_id": tid, "status": "success", "profile": "quant_sci"}
    try:
        detail = client.get(f"/tasks/{tid}").json()
        assert detail["context_signal"]["stage"] == "s5_tts"
        assert detail["context_signal"]["rules"]
    finally:
        main_mod.TASKS.pop(tid, None)
