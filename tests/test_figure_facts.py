"""量化内容包对接：figure 图片块解析 → chart 镜头 + facts 数字保真对账。

对接设计见因子工厂 docs/quantcast-content-export.md §4/§7：
- article.md 里独立成行的 `![caption](path)` 是预渲染数据图表（PNG 已由
  因子工厂侧渲染好），分镜必须原样带上、路径解析到 article 所在目录；
- facts.json 与 article 同目录，QC 对口播/画面上的数值做保真对账——
  LLM 润色只许搬运数字，不许生成新数字。
"""
from pathlib import Path

from quant_cast.core.schemas import (
    ArticleDoc,
    Block,
    BlockType,
    Scene,
    SceneType,
    SceneVisual,
    Storyboard,
)
from quant_cast.stages.s1_parse import parse_markdown
from quant_cast.stages.s2_script_storyboard import (
    _inject_figure_scenes,
    _resolved_figures,
    local_storyboard,
)
from quant_cast.stages.s7_qc import _facts_missing, _load_facts

DISCLAIMER = "内容仅供学习交流，不构成投资建议"

SAMPLE = """# 今天 7 只股票触发入场信号

## 今天的市场

两市成交额 868.19 亿。

![因子净值曲线](figures/nav.png)

## 风险提示

历史回测统计，不构成投资建议。
"""

# 行内图片（不在独立行）不算数据图表卡，按普通段落文本处理
INLINE_SAMPLE = """# 标题

看这张图 ![内嵌图](figures/x.png) 的走势。
"""


def _make_article(tmp_path: Path, with_file: bool = True) -> ArticleDoc:
    (tmp_path / "figures").mkdir(exist_ok=True)
    if with_file:
        # 最小合法 PNG（1×1 白像素）占位——分镜只看存在性，不看像素
        (tmp_path / "figures" / "nav.png").write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
            b"\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
            b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r"
            b"\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
    article = parse_markdown(SAMPLE)
    article.source_path = str(tmp_path / "article.md")
    return article


def test_parse_figure_block():
    article = parse_markdown(SAMPLE)
    figs = article.figures
    assert len(figs) == 1
    assert figs[0].type == BlockType.FIGURE
    assert figs[0].text == "因子净值曲线"
    assert figs[0].path == "figures/nav.png"
    # 图片块不计入口播文本
    assert "figures/nav.png" not in article.plain_text


def test_inline_image_is_not_figure():
    article = parse_markdown(INLINE_SAMPLE)
    assert article.figures == []


def test_resolved_figures_skips_missing(tmp_path: Path):
    article = _make_article(tmp_path, with_file=True)
    resolved = _resolved_figures(article)
    assert len(resolved) == 1
    assert resolved[0][0] == str(tmp_path / "figures" / "nav.png")
    assert resolved[0][1] == "因子净值曲线"
    (tmp_path / "no_file").mkdir()
    missing = _make_article(tmp_path / "no_file", with_file=False)
    assert _resolved_figures(missing) == []


def test_local_storyboard_chart_scene(tmp_path: Path):
    article = _make_article(tmp_path, with_file=True)
    sb = local_storyboard(article, "脚本", DISCLAIMER)
    charts = [s for s in sb.scenes if s.type == SceneType.CHART]
    assert len(charts) == 1
    assert charts[0].visual.image_path == str(tmp_path / "figures" / "nav.png")
    assert charts[0].visual.caption == "因子净值曲线"
    # 免责必须压轴
    assert sb.scenes[-1].type == SceneType.DISCLAIMER


def test_inject_figure_scenes_before_disclaimer(tmp_path: Path):
    article = _make_article(tmp_path, with_file=True)
    sb = Storyboard(
        title="t",
        scenes=[
            Scene(id=1, type=SceneType.HOOK_TEXT, visual=SceneVisual(text="钩子")),
            Scene(id=2, type=SceneType.TEXT_CARD, visual=SceneVisual(body="讲解")),
            Scene(id=3, type=SceneType.DISCLAIMER,
                  visual=SceneVisual(text=DISCLAIMER)),
        ],
    )
    out = _inject_figure_scenes(sb, article)
    types = [s.type.value for s in out.scenes]
    assert types == ["hook_text", "text_card", "chart", "disclaimer"]
    assert out.scenes[2].visual.image_path == str(tmp_path / "figures" / "nav.png")
    # id 连续重排
    assert [s.id for s in out.scenes] == [1, 2, 3, 4]


def test_inject_dedupes_and_drops_bogus_charts(tmp_path: Path):
    article = _make_article(tmp_path, with_file=True)
    real = str(tmp_path / "figures" / "nav.png")
    sb = Storyboard(
        title="t",
        scenes=[
            Scene(id=1, type=SceneType.HOOK_TEXT, visual=SceneVisual(text="钩子")),
            # LLM 编造的不存在图片 → 必须剔除
            Scene(id=2, type=SceneType.CHART,
                  visual=SceneVisual(image_path=str(tmp_path / "figures" / "ghost.png"))),
            # 同路径已入镜 → 不重复
            Scene(id=3, type=SceneType.CHART,
                  visual=SceneVisual(image_path=real, caption="因子净值曲线")),
            Scene(id=4, type=SceneType.DISCLAIMER,
                  visual=SceneVisual(text=DISCLAIMER)),
        ],
    )
    out = _inject_figure_scenes(sb, article)
    charts = [s for s in out.scenes if s.type == SceneType.CHART]
    assert len(charts) == 1
    assert charts[0].visual.image_path == real


def test_inject_binds_caption_chart_in_place(tmp_path: Path):
    """LLM 只写了 caption 的 chart 镜头要就地绑图，保留位置与口播（实测版靠这个）。"""
    article = _make_article(tmp_path, with_file=True)
    real = str(tmp_path / "figures" / "nav.png")
    sb = Storyboard(
        title="t",
        scenes=[
            Scene(id=1, type=SceneType.HOOK_TEXT, visual=SceneVisual(text="钩子")),
            # 占位 chart：只有 caption，没有路径，且夹在讲解中间
            Scene(id=2, type=SceneType.CHART,
                  narration="看这条曲线，一年涨了两成",
                  visual=SceneVisual(caption="因子净值曲线")),
            Scene(id=3, type=SceneType.TEXT_CARD, visual=SceneVisual(body="讲解")),
            Scene(id=4, type=SceneType.DISCLAIMER, visual=SceneVisual(text=DISCLAIMER)),
        ],
    )
    out = _inject_figure_scenes(sb, article)
    assert [s.type.value for s in out.scenes] == [
        "hook_text", "chart", "text_card", "disclaimer"]
    chart = out.scenes[1]
    assert chart.visual.image_path == real
    assert chart.narration == "看这条曲线，一年涨了两成"
    assert chart.visual.caption == "因子净值曲线"


def test_facts_missing_matches_display_and_allow():
    facts_doc = {
        "facts": [
            {"id": "a", "value": 14, "display": "14", "unit": "条"},
            {"id": "b", "value": 0.623, "display": "62.3%", "unit": "%"},
            {"id": "c", "value": 0.042, "display": "+4.20%", "unit": "%"},
            {"id": "d", "value": 868.19, "display": "868.19", "unit": "亿"},
        ],
        "allow": [{"token": "300", "reason": "指数名称 沪深300"}],
    }

    class _S:
        def __init__(self, narration, visual=None):
            self.narration = narration
            self.visual = visual or SceneVisual()

    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT, narration="今天有 14 条信号",
              visual=SceneVisual(text="钩子")),
        Scene(id=2, type=SceneType.TEXT_CARD,
              narration="胜率 62.3%，平均超额 -4.20%，沪深300 收跌",
              visual=SceneVisual(body="成交额 868.19 亿")),
    ])
    assert _facts_missing(sb, facts_doc) == []
    # 未登记数值被抓出（LLM 编数 / 模板漏登记）
    sb.scenes[1].narration = "胜率 99.9%，日均超额 1.23%"
    assert _facts_missing(sb, facts_doc) == ["99.9%", "1.23%"]


def test_load_facts(tmp_path: Path):
    (tmp_path / "facts.json").write_text(
        '{"facts": [{"id": "a", "display": "14"}]}', encoding="utf-8")
    doc = _load_facts(str(tmp_path / "article.md"))
    assert doc and doc["facts"][0]["display"] == "14"
    # 无 facts.json → None（非量化内容包，规则跳过）
    assert _load_facts(str(tmp_path / "missing" / "article.md")) is None


def test_stock_code_hits():
    from quant_cast.stages.s7_qc import _stock_code_hits

    def _sb(scenes_text):
        scenes = [Scene(id=i + 1, type=SceneType.TEXT_CARD,
                        narration=t, visual=SceneVisual())
                  for i, t in enumerate(scenes_text)]
        return Storyboard(title="t", scenes=scenes)

    sb = _sb(["今天 14 个量化因子发出了历史信号", "沪深300 收跌"])
    assert _stock_code_hits(sb) == []
    sb = _sb(["乙股 sh600002 触发信号", "另有 SZ000001 同步触发"])
    hits = _stock_code_hits(sb)
    assert hits == ["sh600002", "sz000001"], hits
