import tempfile
import time
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from quant_cast.api.main import app

client = TestClient(app)


def test_list_tasks():
    r = client.get("/tasks")
    assert r.status_code == 200
    assert "tasks" in r.json()


def test_submit_fails_gracefully_on_bad_input():
    tid = f"api_test_{uuid.uuid4().hex[:6]}"
    r = client.post("/videos", json={
        "input_path": "data/inputs/not_exist.md",
        "profile": "quant_sci",
        "task_id": tid,
    })
    assert r.status_code == 202
    status = None
    for _ in range(30):
        status = client.get(f"/tasks/{tid}").json()["status"]
        if status in ("success", "failed"):
            break
        time.sleep(0.1)
    assert status == "failed"
    assert "error" in client.get(f"/tasks/{tid}").json()


def test_missing_video_returns_404():
    assert client.get("/tasks/definitely_missing/video").status_code == 404


def test_task_persistence_roundtrip(monkeypatch):
    import quant_cast.api.main as m

    tmp = Path(tempfile.mkdtemp(prefix="qc_api_"))
    monkeypatch.setattr(m, "_TASKS_FILE", tmp / "tasks.json")
    saved = dict(m.TASKS)
    m.TASKS.clear()
    try:
        m._create_task("persist_test", {"task_id": "persist_test", "status": "queued"})
        assert (tmp / "tasks.json").exists()
        # 模拟服务重启：清空内存后从磁盘重新加载
        m.TASKS.clear()
        m._load_tasks()
        assert m._get_task("persist_test")["status"] == "queued"
    finally:
        m.TASKS.clear()
        m.TASKS.update(saved)
