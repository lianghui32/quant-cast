"""图生视频 provider 测试：httpx.MockTransport 全链路、工厂降级、mock 产物可播。"""
import json
import importlib
from pathlib import Path

import httpx
import pytest

from quant_cast.providers.image2video import create_image2video

i2v = importlib.import_module("quant_cast.providers.image2video.dashscope")


def _client(handler):
    return httpx.Client(base_url="http://fake", transport=httpx.MockTransport(handler))


def _make_image(tmp_path: Path) -> Path:
    from PIL import Image
    img = tmp_path / "in.png"
    Image.new("RGB", (720, 1280), (90, 140, 220)).save(img)
    return img


def test_dashscope_i2v_full_chain(tmp_path):
    """MockTransport 全链路：提交 → 轮询 SUCCEEDED → 下载视频字节。"""
    def handler(request: httpx.Request):
        if request.url.path == "/api/v1/services/aigc/video-generation/video-synthesis":
            body = json.loads(request.content)
            assert body["model"] == "wan-i2v-test"
            assert body["input"]["img_url"].startswith("data:image/png;base64,")
            assert body["parameters"]["duration"] == 2
            return httpx.Response(200, json={"output": {"task_id": "t9"}})
        if request.url.path == "/api/v1/tasks/t9":
            return httpx.Response(200, json={"output": {
                "task_status": "SUCCEEDED",
                "video_url": "http://cdn/x.mp4"}})
        if request.url.host == "cdn":
            return httpx.Response(200, content=b"MP4DATA")
        return httpx.Response(404)

    provider = i2v.DashScopeI2V("k", model="wan-i2v-test",
                                client=_client(handler), poll_interval=0.01)
    img = _make_image(tmp_path)
    out = provider.generate(img, "镜头缓慢推近", tmp_path / "out.mp4", duration=2.0)
    assert out == tmp_path / "out.mp4" and out.read_bytes() == b"MP4DATA"


def test_dashscope_i2v_failure(tmp_path):
    def handler(request: httpx.Request):
        if request.url.path.endswith("video-synthesis"):
            return httpx.Response(200, json={"output": {"task_id": "tf"}})
        return httpx.Response(200, json={"output": {"task_status": "FAILED",
                                                    "message": "参数错误"}})
    provider = i2v.DashScopeI2V("k", client=_client(handler), poll_interval=0.01)
    with pytest.raises(RuntimeError, match="参数错误"):
        provider.generate(_make_image(tmp_path), "p", tmp_path / "o.mp4")


def test_factory_degrades_without_key():
    """dashscope 无 key → mock；off → 拒绝构造。"""
    assert create_image2video({"provider": "dashscope"}).name == "mock"
    with pytest.raises(ValueError):
        create_image2video({"provider": "off"})


def test_mock_i2v_real_playable(tmp_path):
    """mock 产物是真实可探测的 mp4（时长≈duration）。"""
    from quant_cast.core.media import ffprobe_duration

    provider = create_image2video({"provider": "mock"})
    out = provider.generate(_make_image(tmp_path), "p", tmp_path / "m.mp4", duration=1.5)
    assert abs(ffprobe_duration(out) - 1.5) < 0.3


def test_comfyui_i2v_placeholder_and_poll(tmp_path):
    """ComfyUI：上传图片 → 注入占位符 → 轮询 → 下载视频。"""
    def handler(request: httpx.Request):
        if request.url.path == "/upload/image":
            return httpx.Response(200, json={"name": "in.png"})
        if request.url.path == "/prompt":
            body = json.loads(request.content)
            assert "QUANTCAST_FILENAME" not in json.dumps(body["prompt"])
            return httpx.Response(200, json={"prompt_id": "p1"})
        if request.url.path == "/history/p1":
            return httpx.Response(200, json={"p1": {"outputs": {"9": {"images": [
                {"filename": "v.webp", "subfolder": "", "type": "output"}]}}}})
        if request.url.path == "/view":
            return httpx.Response(200, content=b"WEBPDATA")
        return httpx.Response(404)

    workflow = tmp_path / "wf.json"
    workflow.write_text(json.dumps({"1": {"inputs": {"image": "QUANTCAST_FILENAME"}}}),
                        encoding="utf-8")
    from quant_cast.providers.image2video.comfyui import ComfyUII2V
    provider = ComfyUII2V("http://fake", workflow_path=workflow,
                              client=_client(handler), poll_interval=0.01)
    assert provider.name == "comfyui"
    out = provider.generate(_make_image(tmp_path), "p", tmp_path / "c.mp4", duration=2.0)
    assert out.read_bytes() == b"WEBPDATA"


def test_s6_i2v_scene_branch(tmp_path):
    """s6：illustration 场景带 video_path 时走视频素材分支（音画同长）。"""
    from types import SimpleNamespace

    from PIL import Image

    from quant_cast.core.config import load_config
    from quant_cast.core.media import ffprobe_duration, ffmpeg
    from quant_cast.core.schemas import Scene, SceneType, SceneVisual

    s6 = importlib.import_module("quant_cast.stages.s6_compose")
    cfg = load_config("quant_sci")
    cfg.raw["video"]["width"], cfg.raw["video"]["height"], cfg.raw["video"]["fps"] = 320, 568, 30
    ctx = SimpleNamespace(config=cfg, logger=SimpleNamespace(warning=lambda *a, **k: None))

    img = _make_image(tmp_path)
    src_video = tmp_path / "i2v.mp4"
    ffmpeg(["-i", str(img), "-vf",
            "zoompan=z='min(zoom+0.0010,1.15)':d=45:fps=30", "-frames:v", "45",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", src_video.name], cwd=tmp_path)

    scene = Scene(id=3, type=SceneType.ILLUSTRATION,
                  visual=SceneVisual(prompt="配图", video_path=str(src_video)),
                  duration_hint=1.5)
    scene.audio_duration = 1.5
    out = s6._avatar_scene_video(ctx, scene, tmp_path, src_attr="video_path")
    assert abs(ffprobe_duration(out) - 1.5) < 0.2

