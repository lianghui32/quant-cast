"""集成测试：Pipeline 三层 Agent 能力协同，且关闭开关后完全回到旧行为。"""
import shutil
import tempfile
from pathlib import Path

import pytest

import quant_cast.core.pipeline as pipeline_mod
from quant_cast.core.capabilities import CapabilityUnavailable
from quant_cast.core.commands import CommandJournal
from quant_cast.core.config import AppConfig
from quant_cast.core.context_signal import ContextSignalStore
from quant_cast.core.pipeline import Pipeline, STAGE_ORDER


@pytest.fixture
def tmpdir():
    d = Path(tempfile.mkdtemp(prefix="qc_agent_"))
    yield d
    try:
        shutil.rmtree(d, ignore_errors=True)
    except BaseException:
        pass


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("QUANT_CAST_STRICT", raising=False)


def _cfg(**runtime):
    data = {
        "paths": {"runs": "data/runs", "output": "data/output"},
        "llm": {"provider": "auto", "api_key": ""},
        "image": {"provider": "mock"},
        "avatar": {"provider": "mock"},
        "tts": {"provider": "edge_tts"},
        "video": {"renderer": "ffmpeg_card", "width": 1080, "height": 1920},
        "qc": {"sensitive_words": ["稳赚"], "require_disclaimer": True,
               "disclaimer_text": "内容仅供学习交流"},
        "profile_data": {"script": {"max_narration_chars": 280},
                         "scene_types": ["hook_text"]},
        "style_data": {},
        "runtime": {"strict": False, "context_signal": True, "journal": True},
    }
    data["runtime"].update(runtime)
    return AppConfig(data, "quant_sci")


def _registry(seen):
    def make(stage):
        def run(ctx):
            seen.append((stage, ctx.signal.stage if ctx.signal else None,
                         "Context Signal" in ctx.config.signal_block))
            (ctx.task_dir / "storyboard.json").write_text(stage, encoding="utf-8")
        return run
    return {stage: make(stage) for stage in STAGE_ORDER}


def _setup(tmpdir, monkeypatch):
    monkeypatch.setattr(pipeline_mod, "PROJECT_ROOT", tmpdir)
    (tmpdir / "data" / "runs").mkdir(parents=True, exist_ok=True)
    return tmpdir / "data" / "runs" / "t1"


def test_pipeline_emits_signal_journal_and_blocks(tmpdir, monkeypatch):
    run_dir = _setup(tmpdir, monkeypatch)
    cfg = _cfg()
    seen: list[tuple] = []
    state = Pipeline(cfg, _registry(seen)).run(task_id="t1")

    assert len(state.stages) == 7
    assert all(v.value == "done" for v in state.stages.values())
    assert [s[0] for s in seen] == STAGE_ORDER
    assert all(s[1] == s[0] and s[2] for s in seen), "每个阶段都应收到自己的 Signal 与 prompt 块"

    store = ContextSignalStore(run_dir)
    assert len(store.all()) == 7
    assert store.latest().stage == "s8_publish"
    assert store.get("s2_storyboard").next_stage == "s3_assets"
    assert (run_dir / "context_signal.json").exists()

    journal = CommandJournal(run_dir)
    summary = journal.summary()
    assert summary["counts"]["done"] == 7
    assert summary["rollback_targets"] == STAGE_ORDER
    assert "storyboard.json" in journal.history()[0].changed


def test_strict_fails_before_creating_task_dir(tmpdir, monkeypatch):
    monkeypatch.setattr(pipeline_mod, "PROJECT_ROOT", tmpdir)
    (tmpdir / "data" / "runs").mkdir(parents=True, exist_ok=True)
    with pytest.raises(CapabilityUnavailable):
        Pipeline(_cfg(strict=True), {}).run(task_id="t2")
    assert not (tmpdir / "data" / "runs" / "t2").exists()


def test_switches_off_restore_legacy_behaviour(tmpdir, monkeypatch):
    run_dir = _setup(tmpdir, monkeypatch)
    cfg = _cfg(context_signal=False, journal=False)
    seen: list[tuple] = []
    Pipeline(cfg, _registry(seen)).run(task_id="t1")

    assert all(s[1] is None and not s[2] for s in seen)
    assert cfg.signal_block == ""
    assert not (run_dir / "context_signal.json").exists()
    assert not (run_dir / "command_journal.jsonl").exists()
    assert not (run_dir / "snapshots").exists()


def test_failed_stage_is_recorded_as_failed_command(tmpdir, monkeypatch):
    run_dir = _setup(tmpdir, monkeypatch)
    seen: list[tuple] = []
    registry = _registry(seen)

    def boom(ctx):
        raise RuntimeError("合成失败")
    registry["s6_compose"] = boom

    with pytest.raises(RuntimeError, match="合成失败"):
        Pipeline(_cfg(), registry).run(task_id="t1")

    records = CommandJournal(run_dir).history()
    assert len(records) == 5                      # 4 个成功阶段 + 1 条 failed
    assert records[-1].stage == "s6_compose"
    assert records[-1].status == "failed"
    assert "合成失败" in records[-1].error
    assert len(ContextSignalStore(run_dir).all()) == 5


def test_journal_rollback_then_rerun_from_stage(tmpdir, monkeypatch):
    run_dir = _setup(tmpdir, monkeypatch)
    seen: list[tuple] = []
    pipeline = Pipeline(_cfg(), _registry(seen))
    pipeline.run(task_id="t1")

    CommandJournal(run_dir).rollback("s6_compose")
    assert (run_dir / "storyboard.json").read_text(encoding="utf-8") == "s5_tts"
    seen.clear()
    pipeline.run(task_id="t1", from_stage="s6_compose")
    assert [s[0] for s in seen] == ["s6_compose", "s7_qc", "s8_publish"]
    assert CommandJournal(run_dir).summary()["counts"]["rollback"] == 1
