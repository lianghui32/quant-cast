"""creator_story Profile：新镜头类型契约/渲染、配图提示词精修、演绎声明 QC。"""
import uuid
from pathlib import Path

import pytest

from quant_cast.core.config import load_config
from quant_cast.core.pipeline import make_context
from quant_cast.core.schemas import Scene, SceneType, SceneVisual, Storyboard
from quant_cast.stages import REGISTRY
from quant_cast.stages.s7_qc import _drama_notice


def test_creator_story_profile_and_prompts():
    cfg = load_config("creator_story")
    # 角标文案由内容定位决定（真实经历分享 / 演绎），不硬编码具体字串
    assert cfg.profile.get("corner_badge")
    assert "chat_dialogue" in cfg.profile.get("scene_types", [])
    assert "require_drama_notice" in cfg["qc"]   # 显式声明即可，值随内容定位调整
    # 三个 prompt 模板存在且变量渲染齐全
    sp = cfg.prompt("script_writer", max_chars=400, hook_hint="x", title="t", body="b")
    assert "第一人称" in sp
    bp = cfg.prompt("storyboard_planner", script="s", formulas="（无）", codes="（无）",
                    disclaimer="演示声明文本")
    assert "chat_dialogue" in bp and "演示声明文本" in bp
    ip = cfg.prompt("image_prompt_refiner", prompt="p", narration="n")
    assert "prompt_zh" in ip


def test_new_scene_types_roundtrip():
    """新镜头类型序列化/反序列化兼容（旧 storyboard.json 不受影响）。"""
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.CHAT_DIALOGUE, visual=SceneVisual(
            messages=[{"speaker": "HR", "text": "I人还是E人？", "side": "left"}])),
        Scene(id=2, type=SceneType.SYSTEM_ALERT, visual=SceneVisual(
            alert_title="卖出信号", alert_body="建议卖出", actions=["执行", "忽略"])),
        Scene(id=3, type=SceneType.SPLIT_SCREEN, visual=SceneVisual(
            left={"label": "机", "lines": ["回测"]},
            right={"label": "人", "lines": ["凌晨三点"]})),
        Scene(id=4, type=SceneType.QUOTE_CARD, visual=SceneVisual(
            quote="金句", quote_sub="转折")),
        Scene(id=5, type=SceneType.STAT_CARD, visual=SceneVisual(
            stats=[{"value": "882", "label": "天"}])),
    ])
    restored = Storyboard.model_validate_json(sb.model_dump_json())
    assert restored.scenes[0].visual.messages[0]["speaker"] == "HR"
    assert restored.scenes[1].visual.actions == ["执行", "忽略"]
    assert restored.scenes[4].visual.stats[0]["value"] == "882"


def _renderer():
    from quant_cast.stages.s6_compose import CardRenderer
    try:
        cfg = load_config("creator_story")
        return CardRenderer(cfg.style, 720, 1280,
                            corner_badge=str(cfg.profile.get("corner_badge", "")))
    except Exception:  # noqa: BLE001 - 缺中文字体的环境跳过渲染类测试
        pytest.skip("缺少配置的中文字体，跳过卡片渲染测试")


def test_new_card_types_render(tmp_path):
    """5 类新卡型 + 合规角标渲染冒烟：产 PNG 不抛异常。"""
    renderer = _renderer()
    cases = [
        Scene(id=1, type=SceneType.CHAT_DIALOGUE, visual=SceneVisual(
            heading="与HR的对话",
            messages=[{"speaker": "HR", "text": "你是I人还是E人？", "side": "left"},
                      {"speaker": "我", "text": "I人，但我可以学", "side": "right"}])),
        Scene(id=2, type=SceneType.SYSTEM_ALERT, visual=SceneVisual(
            alert_title="卖出信号", alert_body="策略建议：立即卖出",
            actions=["执行", "忽略"])),
        Scene(id=3, type=SceneType.SPLIT_SCREEN, visual=SceneVisual(
            left={"label": "机", "lines": ["回测系统运行中"]},
            right={"label": "人", "lines": ["凌晨三点，感觉下一个板块要起飞"]})),
        Scene(id=4, type=SceneType.QUOTE_CARD, visual=SceneVisual(
            quote="我的因子能跑赢80%的基金经理", quote_sub="但跑不赢我自己的手")),
        Scene(id=5, type=SceneType.STAT_CARD, visual=SceneVisual(
            heading="求职战绩",
            stats=[{"value": "43", "label": "场面试"}, {"value": "0", "label": "通过"}])),
    ]
    for scene in cases:
        out = tmp_path / f"card_{scene.id}.png"
        renderer.render(scene, out)
        assert out.exists() and out.stat().st_size > 0


def test_s3_refiner_degrades_without_llm(monkeypatch):
    """LLM 不可用时精修降级：原提示词保留、mock provider 仍出图，不阻断。

    必须把 LLM 显式打桩成「抛异常」，不能依赖运行环境没有 key——
    开发机配了 .env 里的 LLM_API_KEY 时，真 LLM 会成功精修，这条断言就假失败。
    """
    import importlib

    s3 = importlib.import_module("quant_cast.stages.s3_assets")

    class BrokenLLM:
        def chat(self, prompt: str) -> str:
            raise RuntimeError("LLM 不可用（测试打桩）")

    monkeypatch.setattr(s3, "create_llm", lambda cfg: BrokenLLM())

    config = load_config("creator_story")
    ctx = make_context(config, "s3cs_" + uuid.uuid4().hex[:6])
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.ILLUSTRATION, narration="深夜盯盘",
              visual=SceneVisual(prompt="深夜房间剪影"))])
    ctx.save_json_artifact("storyboard.json", sb)
    REGISTRY["s3_assets"](ctx)

    restored = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    v = restored.scenes[0].visual
    assert v.image_path and Path(v.image_path).exists()
    assert v.prompt == "深夜房间剪影"
    assert v.prompt_en == "" and v.negative_prompt == ""


def test_s3_refiner_backfills_prompts(monkeypatch):
    """LLM 可用时精修回填 prompt_zh / prompt_en / negative_prompt 三件套。"""
    import importlib

    s3 = importlib.import_module("quant_cast.stages.s3_assets")

    config = load_config("creator_story")
    ctx = make_context(config, "s3cr_" + uuid.uuid4().hex[:6])
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.ILLUSTRATION, narration="深夜盯盘",
              visual=SceneVisual(prompt="深夜房间剪影"))])
    ctx.save_json_artifact("storyboard.json", sb)

    class FakeLLM:
        def chat(self, prompt: str) -> str:
            return ('{"prompt_zh": "精修中文", '
                    '"prompt_en": "refined english --ar 9:16", '
                    '"negative_prompt": "text, watermark"}')

    monkeypatch.setattr(s3, "create_llm", lambda cfg: FakeLLM())
    REGISTRY["s3_assets"](ctx)

    restored = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    v = restored.scenes[0].visual
    assert v.prompt == "精修中文"
    assert v.prompt_en.startswith("refined english")
    assert "watermark" in v.negative_prompt


def test_drama_notice_rule():
    """演绎声明三件套：角标 + 叠甲卡 + 结尾声明，缺一即 FAIL。"""
    cfg = load_config("creator_story")
    good = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.DISCLAIMER, visual=SceneVisual(text="叠甲")),
        Scene(id=2, type=SceneType.CTA_END, narration="关注我，仅供娱乐，不构成投资建议"),
    ])
    ok, detail = _drama_notice(cfg, good)
    assert ok and "结尾声明=有" in detail

    bad = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.TEXT_CARD, narration="普通叙事，没有声明"),
    ])
    ok2, _ = _drama_notice(cfg, bad)
    assert not ok2
