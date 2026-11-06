from quant_cast.providers.tts.base import SubtitleCue
from quant_cast.stages.s5_tts_subtitle import _merge_cues
from quant_cast.stages.s7_qc import _find_sensitive_hits


def test_sensitive_single_char_avoids_temporal_words():
    words = ["最", "第一", "绝对"]
    # "最近/最后" 属时间/顺序语义，不应误伤
    assert _find_sensitive_hits("最近行情波动较大", words) == []
    assert _find_sensitive_hits("最后再强调一点", words) == []
    # 真正的广告法极限表述仍应命中
    assert _find_sensitive_hits("这款产品最强", words) == ["最"]
    assert _find_sensitive_hits("绝对有效", words) == ["绝对"]


def test_sensitive_multi_char_substring():
    assert _find_sensitive_hits("销量第一", ["第一"]) == ["第一"]
    assert _find_sensitive_hits("承诺稳赚", ["稳赚", "无风险"]) == ["稳赚"]
    # 去重：同一词多处命中只保留一次
    assert _find_sensitive_hits("稳赚稳赚", ["稳赚"]) == ["稳赚", "稳赚"]


def test_sensitive_negation_prefix_is_exempt():
    words = ["荐股", "带单"]
    # "不荐股/非荐股" 属合规免责表述，不应误伤
    assert _find_sensitive_hits("本账号只讲科普，不荐股、不推产品", words) == []
    assert _find_sensitive_hits("非荐股内容，仅供学习", words) == []
    # 复合否定（否定词 + 动词字）：同样豁免
    assert _find_sensitive_hits("不是荐股，不推产品", words) == []
    assert _find_sensitive_hits("我不会带单，请放心", words) == []
    # 真正的荐股/带单表述仍应命中
    assert _find_sensitive_hits("想跟单的私聊我荐股", words) == ["荐股"]
    assert _find_sensitive_hits("我们提供带单服务", words) == ["带单"]
    # 否定词与敏感词被分隔时不豁免，避免漏判
    assert _find_sensitive_hits("我们不做别的，荐股请私聊", words) == ["荐股"]


def test_merge_cues_breaks_at_punctuation():
    cues = [
        SubtitleCue(start=0.0, end=0.4, text="你"),
        SubtitleCue(start=0.4, end=0.8, text="好"),
        SubtitleCue(start=0.8, end=1.0, text="。"),
        SubtitleCue(start=1.0, end=1.4, text="世界"),
    ]
    merged = _merge_cues(cues, max_chars=14)
    assert merged[0].text == "你好。"
    assert merged[1].text == "世界"
