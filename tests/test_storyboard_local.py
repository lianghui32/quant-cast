from quant_cast.stages.s1_parse import parse_markdown
from quant_cast.stages.s2_script_storyboard import local_script, local_storyboard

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
