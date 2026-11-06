"""EditCommand 事务日志单测：变更检测、快照、回滚、撤销与错误处理。"""
import json
import shutil
import tempfile
from pathlib import Path

import pytest

from quant_cast.core.commands import CommandError, CommandJournal


@pytest.fixture
def tmpdir():
    d = Path(tempfile.mkdtemp(prefix="qc_cmd_"))
    yield d
    try:
        shutil.rmtree(d, ignore_errors=True)
    except BaseException:
        pass


def _journal_with_three_stages(task_dir: Path) -> CommandJournal:
    j = CommandJournal(task_dir)
    (task_dir / "task_state.json").write_text(json.dumps({
        "task_id": task_dir.name, "profile": "quant_sci", "stages": {},
        "artifacts": {}, "error": None}), encoding="utf-8")
    for i, stage in enumerate(("s1_parse", "s2_storyboard", "s3_assets"), 1):
        j.start(stage)
        (task_dir / "storyboard.json").write_text(f"version-{i}", encoding="utf-8")
        (task_dir / "task_state.json").write_text(json.dumps({
            "task_id": task_dir.name, "profile": "quant_sci",
            "stages": {stage: "done"}}, ensure_ascii=False), encoding="utf-8")
        j.commit(stage)
    return j


def test_commit_records_changes_and_snapshots(tmpdir):
    j = _journal_with_three_stages(tmpdir)
    records = j.history()
    assert [r.stage for r in records] == ["s1_parse", "s2_storyboard", "s3_assets"]
    assert all(r.status == "done" for r in records)
    assert "storyboard.json" in records[0].changed
    assert "storyboard.json" in records[1].changed
    assert (tmpdir / "snapshots" / "002_s2_storyboard" / "storyboard.json").read_text(
        encoding="utf-8") == "version-2"
    assert (tmpdir / "snapshots" / "003_s3_assets" / "task_state.json").exists()


def test_failed_stage_has_no_snapshot(tmpdir):
    j = CommandJournal(tmpdir)
    j.start("s6_compose")
    j.commit("s6_compose", "failed", RuntimeError("ffmpeg boom"))
    rec = j.history()[0]
    assert rec.status == "failed"
    assert rec.snapshot is None
    assert "ffmpeg boom" in rec.error


def test_rollback_dry_run_does_not_modify(tmpdir):
    j = _journal_with_three_stages(tmpdir)
    plan = j.rollback("s3_assets", dry_run=True)
    assert plan["applied"] is False
    assert plan["restore_from"] == "s2_storyboard"
    assert "storyboard.json" in plan["restore"]
    assert (tmpdir / "storyboard.json").read_text(encoding="utf-8") == "version-3"


def test_rollback_restores_previous_state_and_logs(tmpdir):
    j = _journal_with_three_stages(tmpdir)
    plan = j.rollback("s3_assets")
    assert plan["applied"] is True
    assert (tmpdir / "storyboard.json").read_text(encoding="utf-8") == "version-2"
    state = json.loads((tmpdir / "task_state.json").read_text(encoding="utf-8"))
    assert state["stages"] == {"s2_storyboard": "done"}
    last = j.history()[-1]
    assert last.status == "rollback"
    assert last.rollback_to == "s3_assets"


def test_rollback_to_first_stage_clears_stage_state(tmpdir):
    j = _journal_with_three_stages(tmpdir)
    j.rollback("s1_parse")
    assert not (tmpdir / "storyboard.json").exists()
    state = json.loads((tmpdir / "task_state.json").read_text(encoding="utf-8"))
    assert state["stages"] == {}
    assert state["profile"] == "quant_sci"


def test_undo_last_stage(tmpdir):
    j = _journal_with_three_stages(tmpdir)
    plan = j.undo(1)
    assert plan["rollback_to"] == "s3_assets"
    assert (tmpdir / "storyboard.json").read_text(encoding="utf-8") == "version-2"


def test_unknown_rollback_target_raises(tmpdir):
    j = _journal_with_three_stages(tmpdir)
    with pytest.raises(CommandError) as exc:
        j.rollback("s7_qc")
    assert "没有可回滚" in str(exc.value)


def test_empty_journal_undo_raises(tmpdir):
    with pytest.raises(CommandError):
        CommandJournal(tmpdir).undo(1)


def test_summary_exposes_rollback_targets(tmpdir):
    j = _journal_with_three_stages(tmpdir)
    summary = j.summary()
    assert summary["counts"]["done"] == 3
    assert summary["rollback_targets"] == ["s1_parse", "s2_storyboard", "s3_assets"]
    assert all("files_after" in c for c in summary["commands"])


def test_history_skips_corrupted_line(tmpdir):
    j = _journal_with_three_stages(tmpdir)
    with j.file.open("a", encoding="utf-8") as f:
        f.write("{not json}\n")
    assert len(j.history()) == 3
