"""因子工厂内容包对接（/videos/from-factorfactory）单元测试。

- 导出 glue：子进程 stdout 解析（成功/空榜/未就绪/失败/无路径）；
- ff_dir：环境变量覆盖 + 无效目录报错；
- 端点任务流：非法 program 400；导出（stub）→ 流水线（stub）→ success；
  /runs 列表可见；重复提交 409。

子进程与真实流水线在测试里全部 stub——本文件验证的是编排契约与状态机，
端到端成片由真实冒烟覆盖（见因子工厂 docs/quantcast-content-export.md）。
"""
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quant_cast.api import main as api_main
from quant_cast.api.main import app

client = TestClient(app)


@pytest.fixture()
def tmp_pack(tmp_path):
    pack = tmp_path / "pack"
    pack.mkdir()
    (pack / "article.md").write_text("# 测试文章\n\n## 风险提示\n\n不构成投资建议。\n",
                                     encoding="utf-8")
    return pack


def test_parse_pack_dir(tmp_path, monkeypatch):
    called = {}

    def fake_run(args, **kw):
        called["args"] = args

        class P:
            returncode = 0
            stdout = f"[x] 内容包已写出：{tmp_path / 'pack'}\n"
            stderr = ""

        return P()

    monkeypatch.setattr(api_main.subprocess, "run", fake_run)
    pack = api_main._export_pack(Path("/ff"), "factor_focus", "auto",
                                 tmp_path / "out", True, lambda line: None)
    assert pack == tmp_path / "pack"
    joined = " ".join(called["args"])
    assert "--program factor_focus" in joined
    assert "--target auto" in joined
    assert "--no-douyin-safe" not in joined


def test_parse_pack_dir_no_safe_flag(tmp_path, monkeypatch):
    """douyin_safe=False 时必须显式带 --no-douyin-safe（保留个股，仅 B 站等渠道）。"""
    called = {}

    def fake_run(args, **kw):
        called["args"] = args

        class P:
            returncode = 3
            stdout = ""
            stderr = ""

        return P()

    monkeypatch.setattr(api_main.subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="没有可导出内容"):
        api_main._export_pack(Path("/ff"), "factor_focus", "auto",
                              tmp_path / "o", False, lambda line: None)
    assert "--no-douyin-safe" in " ".join(called["args"])


def test_parse_pack_dir_exit_codes(tmp_path, monkeypatch):
    def _runner(code):
        class P:
            returncode = code
            stdout = ""
            stderr = ""

        return P()

    monkeypatch.setattr(api_main.subprocess, "run", lambda a, **kw: _runner(3))
    with pytest.raises(ValueError, match="没有可导出内容"):
        api_main._export_pack(Path("/ff"), "daily_signals", "auto",
                              tmp_path / "o", True, lambda line: None)
    monkeypatch.setattr(api_main.subprocess, "run", lambda a, **kw: _runner(4))
    with pytest.raises(ValueError, match="数据未就绪"):
        api_main._export_pack(Path("/ff"), "daily_signals", "auto",
                              tmp_path / "o", True, lambda line: None)
    monkeypatch.setattr(api_main.subprocess, "run", lambda a, **kw: _runner(1))
    with pytest.raises(ValueError, match="导出失败"):
        api_main._export_pack(Path("/ff"), "daily_signals", "auto",
                              tmp_path / "o", True, lambda line: None)
    # exit 0 但没有包路径行 → CLI 版本不匹配
    monkeypatch.setattr(api_main.subprocess, "run", lambda a, **kw: _runner(0))
    with pytest.raises(ValueError, match="未找到内容包路径"):
        api_main._export_pack(Path("/ff"), "daily_signals", "auto",
                              tmp_path / "o", True, lambda line: None)


def test_ff_dir_env_override(tmp_path, monkeypatch):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "export_quantcast.py").write_text("#", encoding="utf-8")
    monkeypatch.setenv("QUANT_CAST_FF_DIR", str(tmp_path))
    assert api_main._ff_dir() == tmp_path
    monkeypatch.setenv("QUANT_CAST_FF_DIR", str(tmp_path / "empty"))
    with pytest.raises(Exception):
        api_main._ff_dir()




def test_task_id_validation_blocks_base_escape():
    """task_id=「..」（含 URL 编码 %2E%2E）曾把文件端点基目录抬到 data/，
    读到 api_tasks.json——现在明文与编码形态都必须被拒。"""
    for path in ("/runs/../file?name=api_tasks.json",
                 "/runs/%2E%2E/file?name=api_tasks.json"):
        r = client.get(path)
        assert r.status_code in (400, 404), (path, r.status_code, len(r.content))


def test_token_gate(monkeypatch):
    monkeypatch.setenv("QUANT_CAST_API_TOKEN", "s3cret")
    r = client.get("/tasks")
    assert r.status_code == 401
    r = client.get("/tasks", headers={"X-API-Token": "s3cret"})
    assert r.status_code == 200
    assert client.get("/").status_code == 200  # 控制台首页豁免
    monkeypatch.delenv("QUANT_CAST_API_TOKEN")
    assert client.get("/tasks").status_code == 200


def test_endpoint_invalid_program():
    r = client.post("/videos/from-factorfactory",
                    json={"program": "daily_signals", "target": "auto"})
    assert r.status_code == 400


def test_endpoint_flow_with_stubs(tmp_path, monkeypatch):
    pack = tmp_path / "pack"
    pack.mkdir()
    article = pack / "article.md"
    article.write_text("# t", encoding="utf-8")

    def fake_export(ff_dir, program, target, out_root, douyin_safe, log_cb):
        log_cb("模拟导出完成")
        return pack

    monkeypatch.setattr(api_main, "_export_pack", fake_export)
    ran = {}

    def fake_pipeline(task_id, input_path, profile, opts=None):
        ran["task_id"] = task_id
        ran["input_path"] = input_path
        api_main._update_task(task_id, status="success")

    monkeypatch.setattr(api_main, "_run_pipeline", fake_pipeline)

    tid = f"ff_test_{uuid.uuid4().hex[:6]}"
    r = client.post("/videos/from-factorfactory",
                    json={"program": "factor_focus", "target": "momentum_20d",
                          "task_id": tid})
    assert r.status_code == 202

    import time

    status = None
    detail = {}
    for _ in range(50):
        detail = client.get(f"/tasks/{tid}").json()
        status = detail.get("status")
        if status == "success":
            break
        time.sleep(0.1)
    assert status == "success", detail
    assert ran["task_id"] == tid
    assert Path(ran["input_path"]) == article
    ids = [x["task_id"] for x in client.get("/runs").json()["runs"]]
    assert tid in ids


def test_endpoint_conflict_while_running(tmp_path, monkeypatch):
    import threading

    pack = tmp_path / "pack"
    pack.mkdir()
    (pack / "article.md").write_text("# t", encoding="utf-8")
    monkeypatch.setattr(api_main, "_export_pack", lambda *a, **k: pack)
    gate = threading.Event()

    def fake_pipeline(task_id, input_path, profile, opts=None):
        gate.wait(timeout=5)
        api_main._update_task(task_id, status="success")

    monkeypatch.setattr(api_main, "_run_pipeline", fake_pipeline)
    tid = f"ff_test_{uuid.uuid4().hex[:6]}"
    r1 = client.post("/videos/from-factorfactory",
                     json={"program": "factor_focus", "target": "auto", "task_id": tid})
    assert r1.status_code == 202
    r2 = client.post("/videos/from-factorfactory",
                     json={"program": "factor_focus", "target": "auto", "task_id": tid})
    assert r2.status_code == 409
    gate.set()
