"""novel Profile：配置/提示词包加载、无 key 本地降级分镜构建、镜头类型合法。"""
import uuid

from quant_cast.core.config import load_config
from quant_cast.core.schemas import SceneType
from quant_cast.stages.s1_parse import parse_markdown
from quant_cast.stages.s2_script_storyboard import (
    local_novel_script,
    local_novel_storyboard,
)

_SAMPLE = """# 雪落无声（第一章 · 村口）

腊月二十八，雪下了一整夜。

父亲站在村口的老槐树下，肩头落了厚厚一层白。

"出去了，就别回头。"他说。

有些路，一旦走了，就回不了头。
"""


def test_novel_profile_and_prompts():
    cfg = load_config("novel")
    assert cfg.profile.get("profile") == "novel"
    assert "illustration" in cfg.profile.get("scene_types", [])
    assert cfg.profile.get("cover_illustration") is True
    # 小说不应强加演绎/金融声明门禁
    assert cfg["qc"].get("require_disclaimer") is False
    assert cfg["qc"].get("require_drama_notice") is False
    assert cfg.prompt("script_writer", max_chars=400, hook_hint="x",
                      title="t", body="b")
    assert "hook_text" in cfg.prompt("storyboard_planner", script="s")
    assert "prompt_zh" in cfg.prompt("image_prompt_refiner", prompt="p", narration="n")


def test_novel_local_fallback_builds_valid_scenes():
    cfg = load_config("novel")
    art = parse_markdown(_SAMPLE)
    mc = cfg.profile.get("script", {}).get("max_narration_chars", 400)
    script = local_novel_script(art, mc)
    sb = local_novel_storyboard(
        art, script, cover_illustration=bool(cfg.profile.get("cover_illustration")))
    types = [s.type for s in sb.scenes]
    # 首镜钩子、封面配图、末镜追更引导
    assert types[0] == SceneType.HOOK_TEXT
    assert SceneType.ILLUSTRATION in types
    assert types[-1] == SceneType.CTA_END
    # 所有镜头类型都必须在渲染器支持范围内（枚举内）
    assert all(isinstance(t, SceneType) for t in types)
