"""因子故事版（factor_story）：合并双版 + 去模板化的回归测试。

背景（2026-11-28）：同一支因子出「介绍版 + 实测版」两条同质视频，被抖音判定为
批量发布的低质内容。改为默认只出一版 factor_story（约 2 分钟）：
  钩子 → 在赌什么 → 怎么算 → 回测战绩 → 实盘案例 → 边界风险
本文件锁定三件事：
  1) profile 能加载、默认单版；
  2) 未认领的数据图**均匀散布**在正文里并补解说（不再全堆片尾静默）；
  3) 转场按镜头语义分组分配（不再全池固定轮换）。
"""
from pathlib import Path

from quant_cast.core.config import load_config
from quant_cast.core.schemas import (
    Scene,
    SceneType,
    SceneVisual,
    Storyboard,
)
from quant_cast.stages.s1_parse import parse_markdown
from quant_cast.stages.s2_script_storyboard import (
    _figure_narration,
    _inject_figure_scenes,
    resolve_transitions,
)

DISCLAIMER = "内容仅供学习交流，不构成投资建议"


def _png(tmp_path: Path, name: str) -> str:
    (tmp_path / "figures").mkdir(exist_ok=True)
    p = tmp_path / "figures" / name
    p.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
        b"\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
        b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r"
        b"\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    return str(p)


def _article_with_figs(tmp_path: Path, names: list[str]):
    """构造带 figure 块的 article（figures 是 blocks 的派生 property）。"""
    for n in names:
        _png(tmp_path, n)
    body = "\n".join(f"![{n} 说明](figures/{n})\n" for n in names)
    art = parse_markdown(f"# 测试因子\n\n{body}")
    art.source_path = str(tmp_path / "article.md")
    return art


# ---------------------------------------------------------------- profile

def test_factor_story_profile_loads():
    cfg = load_config("factor_story")
    assert cfg.profile_name == "factor_story"
    assert cfg.profile.get("prompt_pack") == "factor_story"
    # 目标 2 分钟：片长上限 120s（QC 放行上限 = +30）
    assert int(cfg["video"]["max_duration_sec"]) == 120
    # 实盘案例镜头启用，且笔数收紧到 4-6 笔
    assert cfg.profile.get("kline_anim") is True
    assert int(cfg.profile["script"]["max_tape_rows"]) <= 6


def test_factor_story_is_default_single_version():
    import scripts.factor_episode as fe  # type: ignore
    assert fe.DEFAULT_PROFILES == ("factor_story",)


# ---------------------------------------------------------------- 图表散布

def test_figure_narration_never_empty():
    assert "因子净值曲线" in _figure_narration("因子净值曲线")
    assert _figure_narration("") != ""      # 无 caption 也有兜底解说


def test_uncaptured_figures_spread_not_piled_at_tail(tmp_path: Path):
    """未认领的多张图要摊在正文里，不能全堆在免责前静默闪过。"""
    art = _article_with_figs(tmp_path, ["nav.png", "trades.png", "case.png"])
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT, visual=SceneVisual(text="钩子")),
        Scene(id=2, type=SceneType.TEXT_CARD, visual=SceneVisual(body="讲解1")),
        Scene(id=3, type=SceneType.TEXT_CARD, visual=SceneVisual(body="讲解2")),
        Scene(id=4, type=SceneType.TEXT_CARD, visual=SceneVisual(body="讲解3")),
        Scene(id=5, type=SceneType.TEXT_CARD, visual=SceneVisual(body="讲解4")),
        Scene(id=6, type=SceneType.SUMMARY, visual=SceneVisual(points=["收尾"])),
        Scene(id=7, type=SceneType.DISCLAIMER, visual=SceneVisual(text=DISCLAIMER)),
    ])
    out = _inject_figure_scenes(sb, art)
    charts = [i for i, s in enumerate(out.scenes) if s.type == SceneType.CHART]
    assert len(charts) == 3
    # 至少有一张落在收尾（summary）之前，说明不是全堆片尾
    summary_pos = next(i for i, s in enumerate(out.scenes)
                       if s.type == SceneType.SUMMARY)
    assert min(charts) < summary_pos
    # 每张图都带解说（不是静默图卡）
    for i in charts:
        assert out.scenes[i].narration.strip()
    # 免责仍压轴
    assert out.scenes[-1].type == SceneType.DISCLAIMER


def test_silent_caption_chart_gets_narration(tmp_path: Path):
    """LLM 只写 caption、没写口播的 chart 镜头，补图后要补一句解说。"""
    art = _article_with_figs(tmp_path, ["nav.png"])
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT, visual=SceneVisual(text="钩子")),
        Scene(id=2, type=SceneType.CHART, visual=SceneVisual(caption="因子净值曲线")),
        Scene(id=3, type=SceneType.DISCLAIMER, visual=SceneVisual(text=DISCLAIMER)),
    ])
    out = _inject_figure_scenes(sb, art)
    chart = next(s for s in out.scenes if s.type == SceneType.CHART)
    assert chart.visual.image_path.endswith("nav.png")
    assert chart.narration.strip()          # 不再静默


# ---------------------------------------------------------------- 转场语义分组

def test_transitions_grouped_by_scene_semantics():
    """图表走横向揭示、公式走纵向下落——不再全池固定轮换。"""
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT),    # 冲击 → zoomin
        Scene(id=2, type=SceneType.CHART),        # 语义组：横向揭示
        Scene(id=3, type=SceneType.FORMULA),      # 语义组：纵向下落
        Scene(id=4, type=SceneType.CHART),        # 语义组：横向揭示（组内轮换）
        Scene(id=5, type=SceneType.DISCLAIMER),   # 收尾：fade 系
    ])
    pool = ["wipeleft", "slideleft", "smoothleft", "wiperight",
            "slideup", "smoothup", "vertopen", "fade", "fadeblack"]
    resolve_transitions(sb, pool)
    ts = [s.transition for s in sb.scenes]
    assert ts[0] == "zoomin"                       # 冲击型
    assert ts[1] in ("wipeleft", "smoothleft", "slideleft", "wiperight")
    assert ts[2] in ("slideup", "smoothup", "vertopen")
    assert ts[4] in ("fade", "fadeblack")          # 免责收尾


def test_transitions_fall_back_to_pool_when_group_not_in_pool():
    """语义组里的转场都不在 Profile 池内时，回退到池内轮换（池仍是最终约束）。"""
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT),
        Scene(id=2, type=SceneType.CHART),
        Scene(id=3, type=SceneType.CHART),
    ])
    resolve_transitions(sb, ["zoomin"])            # 池里没有横向揭示类
    assert [s.transition for s in sb.scenes] == ["zoomin", "zoomin", "zoomin"]
