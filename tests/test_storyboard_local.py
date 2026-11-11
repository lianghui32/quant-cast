from quant_cast.core.schemas import Scene, SceneType, Storyboard
from quant_cast.stages.s1_parse import parse_markdown
from quant_cast.stages.s2_script_storyboard import (local_script, local_storyboard,
                                                    resolve_transitions)

SAMPLE = """# 动量因子入门

## 定义

动量因子衡量过去一段时间的涨跌强度。

$$
Mom = P_t / P_{t-20} - 1
$$

```python
df["mom"] = df["close"].pct_change(20)
```
"""

DISCLAIMER = "内容仅供学习交流，不构成投资建议"


def test_local_script_and_storyboard():
    article = parse_markdown(SAMPLE)
    script = local_script(article, 280, DISCLAIMER)
    assert len(script) <= 300
    assert DISCLAIMER in script
    sb = local_storyboard(article, script, DISCLAIMER)
    types = [s.type.value for s in sb.scenes]
    assert types[0] == "hook_text"
    assert "formula" in types and "code" in types
    assert types[-1] == "disclaimer"
    # 所有口播拼接应覆盖脚本主干（首句在 hook、末句在 disclaimer）
    assert sb.scenes[0].narration
    full = "".join(s.narration for s in sb.scenes)
    assert DISCLAIMER[:8] in full


def test_resolve_transitions_pool_impact_and_rotation():
    """转场池分配：冲击型镜头走专属转场（含首镜 hook）；其余首镜 fade、按池轮换。"""
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT),      # 冲击型首镜 → zoomin（强开场）
        Scene(id=2, type=SceneType.TEXT_CARD),      # 池[0]
        Scene(id=3, type=SceneType.PRICE_TAG),      # 冲击型 → slideup
        Scene(id=4, type=SceneType.SUMMARY),        # 池[1]
    ])
    resolve_transitions(sb, ["wipeleft", "zoomin"])
    assert [s.transition for s in sb.scenes] == ["zoomin", "wipeleft", "slideup", "zoomin"]


def test_resolve_transitions_defaults_and_invalid_pool():
    """未启用池 → 全 fade；非法池元素剔除；显式指定的转场不被覆盖。"""
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.TEXT_CARD, transition="circleopen"),  # 人工指定
        Scene(id=2, type=SceneType.SUMMARY),
    ])
    resolve_transitions(sb, [])
    assert [s.transition for s in sb.scenes] == ["circleopen", "fade"]

    sb2 = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.TEXT_CARD),
        Scene(id=2, type=SceneType.SUMMARY),
        Scene(id=3, type=SceneType.TEXT_CARD),
    ])
    resolve_transitions(sb2, ["魔幻", "slideleft"])   # 笔误元素剔除，轮换不断
    assert [s.transition for s in sb2.scenes] == ["fade", "slideleft", "slideleft"]
