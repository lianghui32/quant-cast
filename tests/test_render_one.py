"""render-one 单镜头预览命令冒烟测试。

临时任务目录建在 data/runs/zz_test_render_one（该目录为产物目录、不入库），
测试结束自动清理；缺中文字体的环境（如 CI）自动跳过。
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from quant_cast.cli import app
from quant_cast.core.config import PROJECT_ROOT, load_config
from quant_cast.core.schemas import Scene, SceneType, SceneVisual, Storyboard
from quant_cast.stages.s6_compose import CardRenderer

runner = CliRunner()
TASK_ID = "zz_test_render_one"


def _fonts_ok() -> bool:
    try:
        CardRenderer(load_config("quant_sci").style, 720, 1280)
        return True
    except Exception:  # noqa: BLE001 - 缺中文字体
        return False


def _make_task() -> Path:
    task_dir = PROJECT_ROOT / "data" / "runs" / TASK_ID
    sb = Storyboard(title="冒烟测试", scenes=[
        Scene(id=3, type=SceneType.TEXT_CARD,
              visual=SceneVisual(heading="布局升级", text="单镜头预览冒烟测试")),
    ])
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "storyboard.json").write_text(sb.model_dump_json(), encoding="utf-8")
    return task_dir


def test_render_one_default_path():
    if not _fonts_ok():
        pytest.skip("缺少配置的中文字体，跳过卡片渲染测试")
    task_dir = _make_task()
    try:
        result = runner.invoke(app, ["render-one", TASK_ID, "3"])
        assert result.exit_code == 0, result.output
        out = task_dir / "preview" / "scene_03.png"
        assert out.exists()
        cfg = load_config("quant_sci")
        with Image.open(out) as img:
            assert img.size == (cfg.raw["video"]["width"], cfg.raw["video"]["height"])
    finally:
        shutil.rmtree(task_dir, ignore_errors=True)


def test_render_one_scene_name_and_style_override(tmp_path):
    if not _fonts_ok():
        pytest.skip("缺少配置的中文字体，跳过卡片渲染测试")
    task_dir = _make_task()
    try:
        out = tmp_path / "card.png"
        result = runner.invoke(app, [
            "render-one", TASK_ID, "scene_03", "--out", str(out),
            "--set", "colors.background=#123456", "--set", "colors.panel=#123456",
        ])
        assert result.exit_code == 0, result.output
        assert out.exists()
        with Image.open(out) as img:
            px = img.convert("RGB").getpixel((2, 900))  # 左侧留白处应为背景色
        assert px == (0x12, 0x34, 0x56)
    finally:
        shutil.rmtree(task_dir, ignore_errors=True)


def test_render_one_rejects_unknown_scene():
    task_dir = _make_task()
    try:
        result = runner.invoke(app, ["render-one", TASK_ID, "99"])
        assert result.exit_code == 1
        assert "不存在场景" in result.output
        assert "3" in result.output  # 提示可用场景列表
    finally:
        shutil.rmtree(task_dir, ignore_errors=True)


def test_render_one_rejects_bad_set_path(tmp_path):
    task_dir = _make_task()
    try:
        result = runner.invoke(app, [
            "render-one", TASK_ID, "3", "--out", str(tmp_path / "x.png"),
            "--set", "colors.no_such_key=#FFFFFF",
        ])
        assert result.exit_code != 0
        assert "键不存在" in result.output
    finally:
        shutil.rmtree(task_dir, ignore_errors=True)
