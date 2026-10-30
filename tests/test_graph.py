from quant_cast.orchestration.graph import (build_graph, route_approve, route_qc)


def test_graph_structure():
    g = build_graph()
    nodes = set(g.nodes.keys())
    assert {"s1_parse", "s2_storyboard", "s5_tts", "s6_compose",
            "qc", "approve", "publish", "fail", "abort"} <= nodes


def test_routing():
    assert route_qc({"qc_pass": True}) == "approve"
    assert route_qc({"qc_pass": False}) == "fail"
    assert route_approve({"approved": True}) == "publish"
    assert route_approve({"approved": False}) == "abort"
