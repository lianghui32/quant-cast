from quant_cast.core.schemas import (ArticleDoc, Block, BlockType, Scene,
                                     SceneType, SceneVisual, Storyboard)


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
