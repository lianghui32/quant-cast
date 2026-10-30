from quant_cast.stages.s1_parse import parse_markdown


def test_parse_markdown_blocks():
    text = """# 标题

## 小节

这是一段正文，包含行内公式 $x+y$ 。

$$
a = b + c
$$

```python
print("hello")
```
"""
    article = parse_markdown(text)
    assert article.title == "标题"
    types = [b.type.value for b in article.blocks]
    assert "heading" in types and "paragraph" in types
    assert "math" in types and "code" in types
    code = next(b for b in article.blocks if b.type.value == "code")
    assert code.text == 'print("hello")'
    math_blocks = [b.text for b in article.blocks if b.type.value == "math"]
    assert "x+y" in math_blocks and "a = b + c" in math_blocks


def test_inline_math_removed_from_paragraph():
    text = "动量定义是 $P_t$ 与 $P_{t-20}$ 之比。"
    article = parse_markdown(text)
    para = next(b for b in article.blocks if b.type.value == "paragraph")
    assert "$" not in para.text
    math_blocks = [b.text for b in article.blocks if b.type.value == "math"]
    assert "P_t" in math_blocks and "P_{t-20}" in math_blocks
