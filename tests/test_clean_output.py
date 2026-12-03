"""clean_output 的三重保护：只搬不删 / 写盘跳过 / 完整性跳过。

回归背景：曾用「按 publish.json 的 mtime 排序」在命令行临时清理，误删了正在
写入的成片——出片异步，final.mp4 落盘最慢，按 mtime 判断时成了「旧版本」，
整个目录被当重复删掉，final.mp4 永久丢失（后从 data/runs 留底才捞回）。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import clean_output as co  # noqa: E402


def _make_version(root: Path, group: str, ver: str, *, mtime: float,
                  files: tuple[str, ...] = co.REQUIRED_FILES,
                  profile: str = "factor_backtest") -> Path:
    """造一个版本目录，可指定包含哪些文件与 final.mp4 的 mtime。"""
    d = root / group / ver
    d.mkdir(parents=True, exist_ok=True)
    for name in files:
        p = d / name
        if name == "publish.json":
            p.write_text(json.dumps({"profile": profile}), encoding="utf-8")
        else:
            p.write_bytes(b"x" * 32)
        os.utime(p, (mtime, mtime))
    return d


@pytest.fixture
def out_root(tmp_path, monkeypatch):
    """把 OUTPUT_ROOT / TRASH_ROOT 指到临时目录。

    同时把 ffprobe 打桩：测试造的是 32 字节占位文件，真 ffprobe 读不出时长，
    会被完整性保护跳过（保护本身没问题，但那样就测不到去重逻辑了）。
    """
    root = tmp_path / "output"
    root.mkdir()
    monkeypatch.setattr(co, "OUTPUT_ROOT", root)
    monkeypatch.setattr(co, "TRASH_ROOT", root / "_trash")
    monkeypatch.setattr(co, "_probe_duration", lambda p: 120.0)
    return root


def test_dry_run_moves_nothing(out_root):
    old = time.time() - 7200
    _make_version(out_root, "2026-11-26_A", "因子实测版", mtime=old)
    _make_version(out_root, "2026-11-26_A", "因子实测版_2", mtime=old + 60)

    assert co.main([]) == 0
    assert (out_root / "2026-11-26_A" / "因子实测版").is_dir()
    assert (out_root / "2026-11-26_A" / "因子实测版_2").is_dir()


def test_apply_moves_old_version_to_trash_keeps_newest(out_root, monkeypatch):
    old = time.time() - 7200
    _make_version(out_root, "2026-11-26_A", "因子实测版", mtime=old)
    newest = _make_version(out_root, "2026-11-26_A", "因子实测版_2", mtime=old + 60)
    monkeypatch.setattr(co, "TRASH_ROOT", out_root / "_trash")

    assert co.main(["--apply"]) == 0
    # 新的留在原地
    assert newest.is_dir()
    # 旧的没被删，而是进了回收站（只搬不删）
    trashed = list((out_root / "_trash").rglob("publish.json"))
    assert len(trashed) == 1
    assert trashed[0].parent.name == "因子实测版"
    assert (trashed[0].parent / "final.mp4").is_file()


def test_recently_written_version_is_skipped(out_root):
    """正在写入的目录绝不能被动 —— 这是上次丢成片的直接原因。"""
    now = time.time()
    fresh = _make_version(out_root, "2026-11-26_A", "因子实测版_2", mtime=now)
    old = _make_version(out_root, "2026-11-26_A", "因子实测版", mtime=now - 7200)

    groups, skipped = co._collect(recent_sec=600)
    # 活跃目录被排除在比较之外
    assert all(fresh != d for items in groups.values() for d, _ in items)
    assert any(fresh == d for d, _ in skipped)
    assert any("正在出片" in why for _, why in skipped)
    # 于是旧的反而成了「唯一完整且静止」的版本，不会被搬走
    assert old.is_dir()


def test_incomplete_version_is_skipped(out_root):
    """缺 final.mp4 的目录不参与比较，且告警。"""
    old = time.time() - 7200
    broken = _make_version(out_root, "2026-11-26_A", "因子实测版",
                           mtime=old, files=("publish.json", "cover.png"))
    _make_version(out_root, "2026-11-26_A", "因子实测版_2", mtime=old + 60)

    groups, skipped = co._collect(recent_sec=0)
    assert any(broken == d for d, _ in skipped)
    assert any("缺文件" in why for _, why in skipped)
    assert all(broken != d for items in groups.values() for d, _ in items)


def test_zero_duration_is_skipped(out_root, monkeypatch):
    """final.mp4 读不出时长（损坏/未写完）也要跳过。"""
    old = time.time() - 7200
    d = _make_version(out_root, "2026-11-26_A", "因子实测版", mtime=old)
    monkeypatch.setattr(co, "_probe_duration", lambda p: 0.0)

    _groups, skipped = co._collect(recent_sec=0)
    assert any(d == x for x, _ in skipped)
    assert any("读不出时长" in why for _, why in skipped)


def test_trash_itself_is_never_rescanned(out_root):
    """回收站里的目录不能再被当成候选，否则会无限套娃。"""
    old = time.time() - 7200
    _make_version(out_root, "_trash", "20261126_x/A/因子实测版", mtime=old)
    _make_version(out_root, "2026-11-26_A", "因子实测版", mtime=old)

    groups, _skipped = co._collect(recent_sec=0)
    for items in groups.values():
        for d, _ in items:
            assert "_trash" not in d.parts


def test_different_profiles_are_not_deduped(out_root):
    """介绍版与实测版是不同 profile，不能互相淘汰。"""
    old = time.time() - 7200
    _make_version(out_root, "2026-11-26_A", "因子介绍版", mtime=old,
                  profile="quant_sci")
    _make_version(out_root, "2026-11-26_A", "因子实测版", mtime=old + 60,
                  profile="factor_backtest")

    keep, move = co._plan(co._collect(recent_sec=0)[0])
    assert len(keep) == 2
    assert not move
