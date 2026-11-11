import pytest
from pydantic import ValidationError

from quant_cast.core.schemas import (ALLOWED_TRANSITIONS, ArticleDoc, Block,
                                     BlockType, Scene, SceneType, SceneVisual,
                                     Storyboard)


def test_article_doc_properties():
    article = ArticleDoc(title="t", blocks=[
        Block(type=BlockType.PARAGRAPH, text="正文"),
        Block(type=BlockType.MATH, text="a^2+b^2"),
        Block(type=BlockType.CODE, text="print(1)", language="python"),
    ])
    assert article.formulas == ["a^2+b^2"]
    assert len(article.codes) == 1
    assert "正文" in article.plain_text


def test_storyboard_roundtrip():
    sb = Storyboard(title="测试", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT, narration="钩子。",
              visual=SceneVisual(text="钩子")),
    ])
    restored = Storyboard.model_validate_json(sb.model_dump_json())
    assert restored.scenes[0].type == SceneType.HOOK_TEXT
    assert restored.scenes[0].visual.text == "钩子"


def test_scene_transition_validation():
    """转场字段：默认 auto 交给 s2 分配；大小写归一；白名单外拒绝（fail closed）。"""
    assert Scene(id=1, type=SceneType.TEXT_CARD).transition == "auto"
    assert Scene(id=1, type=SceneType.TEXT_CARD, transition="ZoomIn").transition == "zoomin"
    assert "fade" in ALLOWED_TRANSITIONS and "zoomin" in ALLOWED_TRANSITIONS
    for bad in ("魔幻翻页", "not_a_wipe", ""):
        with pytest.raises(ValidationError):
            Scene(id=1, type=SceneType.TEXT_CARD, transition=bad)
    # 旧 storyboard（无 transition 字段）反序列化走默认 auto，不炸
    legacy = Storyboard.model_validate_json(
        Storyboard(title="旧", scenes=[
            Scene(id=1, type=SceneType.TEXT_CARD, transition="fade")]).model_dump_json())
    assert legacy.scenes[0].transition == "fade"
