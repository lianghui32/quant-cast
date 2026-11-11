"""分镜编辑器 API 测试：字段级 PATCH（白名单/校验/事务留痕）+ 单卡预览与文件服务。"""
import json
import shutil
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quant_cast.api.main import app

client = TestClient(app)


def _make_task(scenes: int = 3) -> str:
    """在 data/runs 下构造一个带 storyboard.json 的最小任务（API 直接读磁盘）。"""
    tid = f"editor_{uuid.uuid4().hex[:8]}"
    d = Path("data/runs") / tid
    d.mkdir(parents=True, exist_ok=True)
    (d / "task_state.json").write_text(json.dumps({
        "task_id": tid, "profile": "quant_sci", "stages": {"s5_tts": "done"},
        "artifacts": {}, "error": None}, ensure_ascii=False), encoding="utf-8")
    (d / "storyboard.json").write_text(json.dumps({
        "title": "测试", "hashtags": [], "meta": {},
        "scenes": [{"id": i, "type": "text_card", "narration": f"第{i}句口播。",
                    "visual": {"heading": f"标题{i}", "body": "正文", "text": "文本"},
                    "duration_hint": 3.0, "voice_id": "narrator", "transition": "auto"}
                   for i in range(1, scenes + 1)],
    }, ensure_ascii=False), encoding="utf-8")
    return tid


def _cleanup(tid: str) -> None:
    shutil.rmtree(Path("data/runs") / tid, ignore_errors=True)


def test_patch_update_narration_and_visual():
    tid = _make_task()
    try:
        r = client.patch(f"/runs/{tid}/storyboard", json={
            "scene_id": 1, "op": "update",
            "fields": {"narration": "改后的口播。",
                       "visual": {"heading": "新标题", "caption": "图注"}}})
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] and data["resume_from"] == "s5_tts"     # 口播变更 → 重配音
        sb = json.loads((Path("data/runs") / tid / "storyboard.json")
                        .read_text(encoding="utf-8"))
        assert sb["scenes"][0]["narration"] == "改后的口播。"
        assert sb["scenes"][0]["visual"]["heading"] == "新标题"
        assert sb["scenes"][0]["visual"]["caption"] == "图注"
        # 事务留痕：伪阶段 edit_storyboard 已入日志且带快照（可回滚）
        hist = client.get(f"/tasks/{tid}/history").json()
        rec = next(c for c in hist["commands"] if c["stage"] == "edit_storyboard")
        assert rec["status"] == "done" and rec["snapshot"]
    finally:
        _cleanup(tid)


def test_patch_visual_only_needs_s6():
    tid = _make_task()
    try:
        r = client.patch(f"/runs/{tid}/storyboard", json={
            "scene_id": 2, "op": "update",
            "fields": {"visual": {"body": "新正文"}, "transition": "zoomin"}})
        assert r.status_code == 200
        assert r.json()["resume_from"] == "s6_compose"            # 纯视觉 → 直接重渲
    finally:
        _cleanup(tid)


def test_patch_validations():
    tid = _make_task()
    try:
        base = f"/runs/{tid}/storyboard"
        assert client.patch(base, json={"scene_id": 9, "op": "update",
                                        "fields": {"narration": "x"}}).status_code == 404
        assert client.patch(base, json={"scene_id": 1, "op": "update",
                                        "fields": {"evil": 1}}).status_code == 400
        assert client.patch(base, json={"scene_id": 1, "op": "update",
                                        "fields": {"transition": "魔幻"}}).status_code == 400
        assert client.patch(base, json={"scene_id": 1, "op": "update",
                                        "fields": {"narration": "  "}}).status_code == 400
        assert client.patch(base, json={"scene_id": 1, "op": "update",
                                        "fields": {"duration_hint": "abc"}}).status_code == 400
        assert client.patch(base, json={"scene_id": 1, "op": "frobnicate"}).status_code == 400
    finally:
        _cleanup(tid)


def test_patch_delete_renumbers_and_guard():
    tid = _make_task()
    try:
        r = client.patch(f"/runs/{tid}/storyboard", json={"scene_id": 2, "op": "delete"})
        assert r.status_code == 200
        sb = json.loads((Path("data/runs") / tid / "storyboard.json")
                        .read_text(encoding="utf-8"))
        assert [s["id"] for s in sb["scenes"]] == [1, 2]           # 删除后重编号连续
        assert all(s["narration"] != "第2句口播。" for s in sb["scenes"])
        # 删到只剩一个镜头 → 再删最后一个镜头被拒绝（保留删除后重编号语义：只剩 id=1）
        client.patch(f"/runs/{tid}/storyboard", json={"scene_id": 1, "op": "delete"})
        assert client.patch(f"/runs/{tid}/storyboard",
                            json={"scene_id": 1, "op": "delete"}).status_code == 400
    finally:
        _cleanup(tid)


def test_preview_card_and_file_serving():
    tid = _make_task()
    try:
        r = client.post(f"/runs/{tid}/preview-card", json={"scene_id": 1})
        if r.status_code == 400 and "渲染失败" in r.json().get("detail", ""):
            pytest.skip("缺中文字体环境，跳过单卡预览渲染断言")
        assert r.status_code == 200
        img = client.get(r.json()["url"])
        assert img.status_code == 200
        assert img.headers["content-type"].startswith("image/")
        # 非法 style 覆盖键 / 不存在的镜头 → 400/404
        bad = client.post(f"/runs/{tid}/preview-card",
                          json={"scene_id": 1, "set_overrides": ["colors.nope=#fff"]})
        assert bad.status_code == 400
        assert client.post(f"/runs/{tid}/preview-card",
                           json={"scene_id": 99}).status_code == 404
    finally:
        _cleanup(tid)
