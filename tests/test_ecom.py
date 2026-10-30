import json

from quant_cast.core.schemas import ProductInfo
from quant_cast.stages.s1_parse import parse_product_card
from quant_cast.stages.s2_script_storyboard import local_ecom_script, local_ecom_storyboard

CARD = {
    "name": "焕颜水光精华",
    "selling_points": ["熬夜暗沉急救", "7天水润提亮", "质地清爽不黏腻"],
    "price": "¥89",
    "original_price": "¥129",
    "target_audience": "熬夜党",
}

DISCLAIMER = "本内容为广告，效果因人而异"


def test_parse_product_card_json_and_kv():
    p1 = parse_product_card(json.dumps(CARD, ensure_ascii=False))
    assert p1.name == "焕颜水光精华" and p1.price == "¥89"
    kv = "\n".join(f"{k}：{v}" for k, v in
                   [("name", "测试"), ("price", "¥1"), ("卖点", "a"), ("卖点", "b")])
    p2 = parse_product_card(kv)
    assert p2.name == "测试" and p2.selling_points == ["a", "b"]


def test_local_ecom_script_and_storyboard():
    product = ProductInfo(**CARD)
    script = local_ecom_script(product, 200, DISCLAIMER)
    assert len(script) <= 220 and DISCLAIMER in script
    sb = local_ecom_storyboard(product, script, DISCLAIMER)
    types = [s.type.value for s in sb.scenes]
    assert types[0] == "hook_text" and types[-1] == "cta_end"
    assert "product_showcase" in types and "price_tag" in types
    price_scenes = [s for s in sb.scenes if s.type.value == "price_tag"]
    assert all(s.visual.price == "¥89" for s in price_scenes)
