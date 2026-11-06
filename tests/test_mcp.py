"""MCP Server 单测：JSON-RPC 握手、工具上架、每次响应携带 Context Signal、错误隔离。"""
import json

import pytest

from quant_cast.mcp.server import DEFAULT_PROTOCOL, MCPServer, TOOLS, call_tool


@pytest.fixture
def server():
    return MCPServer()


def _request(msg_id, method, params=None):
    return {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}


def test_initialize_echoes_supported_client_version(server):
    resp = server.handle(_request(1, "initialize", {
        "protocolVersion": "2025-06-18",
        "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}))
    assert resp["id"] == 1
    assert resp["result"]["protocolVersion"] == "2025-06-18"
    assert resp["result"]["serverInfo"]["name"] == "quant-cast"
    assert "tools" in resp["result"]["capabilities"]
    assert "Context Signal" in resp["result"]["instructions"]


def test_initialize_falls_back_for_unknown_version(server):
    resp = server.handle(_request(2, "initialize", {"protocolVersion": "1999-01-01"}))
    assert resp["result"]["protocolVersion"] == DEFAULT_PROTOCOL


def test_notifications_and_ping(server):
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle(_request(3, "ping"))["result"] == {}


def test_tools_list_exposes_full_surface(server):
    resp = server.handle(_request(4, "tools/list"))
    names = {t["name"] for t in resp["result"]["tools"]}
    assert {"list_profiles", "list_capabilities", "run_video", "resume_task",
            "run_batch", "get_task", "get_context_signal", "get_qc_report",
            "get_command_history", "rollback_task"} <= names
    assert names == {t["name"] for t in TOOLS}
    assert all("inputSchema" in t and "description" in t for t in TOOLS)


def _call(server, name, args=None, msg_id=10):
    return server.handle(_request(msg_id, "tools/call", {"name": name, "arguments": args or {}}))


def test_every_tool_response_carries_context_signal(server):
    resp = _call(server, "list_profiles")
    result = resp["result"]
    assert result.get("isError") is not True
    signal = result["_meta"]["contextSignal"]
    assert signal["schema_version"] == "1.0"
    assert signal["rules"]
    assert result["structuredContent"]["contextSignal"] == signal
    assert "Context Signal" in result["content"][0]["text"]
    assert "quant_sci" in json.dumps(result["content"][0]["text"], ensure_ascii=False)


def test_capabilities_tool(server):
    result = _call(server, "list_capabilities", {"profile": "quant_sci"})["result"]
    assert "strict" in result["content"][0]["text"]
    assert result["_meta"]["contextSignal"]["profile"] == "quant_sci"


def test_tool_error_is_returned_not_raised(server):
    result = _call(server, "get_task", {"task_id": "__no_such_task__"})["result"]
    assert result["isError"] is True
    assert "工具执行失败" in result["content"][0]["text"]


def test_path_traversal_task_id_is_rejected(server):
    result = _call(server, "get_task", {"task_id": "../../etc/passwd"})["result"]
    assert result["isError"] is True
    assert "非法 task_id" in result["content"][0]["text"]


def test_unknown_tool_and_method(server):
    assert _call(server, "no_such_tool")["result"]["isError"] is True
    assert server.handle(_request(5, "no/such/method"))["error"]["code"] == -32601


def test_resources(server):
    listed = server.handle(_request(6, "resources/list"))["result"]["resources"]
    uris = {r["uri"] for r in listed}
    # 静态资源恒在；动态任务资源随 data/runs 内容变化，只做子集断言
    assert {"quantcast://capabilities", "quantcast://profiles", "quantcast://jobs"} <= uris
    read = server.handle(_request(7, "resources/read", {
        "uri": "quantcast://capabilities"}))["result"]["contents"]
    assert json.loads(read[0]["text"])["counts"]["total"] > 0
    jobs = server.handle(_request(8, "resources/read", {
        "uri": "quantcast://jobs"}))["result"]["contents"]
    assert "jobs" in json.loads(jobs[0]["text"])


def test_prompts(server):
    listed = server.handle(_request(11, "prompts/list"))["result"]["prompts"]
    assert {"generate_quant_video", "audit_last_run", "strict_production_check"} <= {
        p["name"] for p in listed}
    got = server.handle(_request(12, "prompts/get", {
        "name": "generate_quant_video",
        "arguments": {"input_path": "data/inputs/demo.md"},
    }))["result"]["messages"]
    assert "demo.md" in got[0]["content"]["text"]
    assert "error" in server.handle(_request(13, "prompts/get", {"name": "nope"}))


def test_async_jobs_and_cancellation(server, monkeypatch):
    from quant_cast.mcp import server as srv

    def fake_pipeline(args, job, manager):
        job.task_id = "async_1"
        return {"task_id": "async_1"}

    import time

    monkeypatch.setattr(srv, "_run_pipeline_job", fake_pipeline)
    submitted = _call(server, "submit_video", {"input_text": "测试"}, msg_id=20)
    assert submitted["result"].get("isError") is not True
    job_id = submitted["result"]["structuredContent"]["result"]["job_id"]
    payload = {}
    for _ in range(40):
        info = _call(server, "get_job", {"job_id": job_id}, msg_id=21)
        payload = info["result"]["structuredContent"]["result"]
        if payload["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.05)
    assert payload["status"] == "succeeded"
    assert payload["task_id"] == "async_1"
    assert _call(server, "list_jobs", {}, msg_id=22)["result"]["structuredContent"]["result"]["total"] >= 1
    assert _call(server, "cancel_job", {"job_id": "missing"}, msg_id=23)["result"]["isError"] is True


def test_doctor_without_network(server):
    result = _call(server, "doctor", {"probe": False, "profile": "quant_sci"}, msg_id=24)["result"]
    assert result.get("isError") is not True
    payload = result["structuredContent"]["result"]
    assert "python" in payload["environment"]
    assert payload["health"] is None


def test_new_tools_are_listed(server):
    names = {t["name"] for t in server.handle(_request(25, "tools/list"))["result"]["tools"]}
    assert {"submit_video", "get_job", "cancel_job", "list_jobs", "doctor",
            "get_run_report"} <= names


def test_call_tool_profiles_directly():
    payload, task_id = call_tool("list_profiles", {})
    assert task_id is None
    assert "quant_sci" in {p["name"] for p in payload["profiles"]}


def test_invalid_request(server):
    assert server.handle({"jsonrpc": "2.0", "id": 8})["error"]["code"] == -32600
