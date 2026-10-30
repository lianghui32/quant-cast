import pytest

from quant_cast.core.schemas import SceneType
from quant_cast.stages.s2_script_storyboard import _build_scenes, _extract_json


def test_extract_json_code_fence():
    raw = '```json\n{"title": "t", "scenes": [{"type": "hook_text"}]}\n```'
    assert _extract_json(raw)["title"] == "t"


def test_extract_json_with_prose():
    raw = '好的，以下是分镜：\n{"title": "t", "scenes": []}\n希望对你有帮助'
    assert _extract_json(raw)["title"] == "t"


def test_extract_json_nested_braces():
    raw = '{"title": "t", "code": "if (a) { b(); }", "scenes": []}'
    data = _extract_json(raw)
    assert "{" in data["code"]


def test_extract_json_no_json():
    with pytest.raises(ValueError):
        _extract_json("没有 JSON 的纯文本")


def test_build_scenes_filters_invalid_types():
    data = {"title": "t", "scenes": [
        {"type": "hook_text", "narration": "a", "visual": {"text": "x"}},
        {"type": "not_a_real_type", "narration": "b", "visual": {}},
        {"type": "code", "narration": "c", "visual": {"code": "print(1)"}},
    ]}
    sb = _build_scenes(data, "默认")
    assert [s.type for s in sb.scenes] == [SceneType.HOOK_TEXT, SceneType.CODE]


def test_build_scenes_empty_raises():
    with pytest.raises(ValueError):
        _build_scenes({"scenes": []}, "t")
    with pytest.raises(ValueError):
        _build_scenes({"scenes": [{"type": "bad"}]}, "t")
