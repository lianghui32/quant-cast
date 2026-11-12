import json
import shutil
import tempfile
from pathlib import Path

import httpx
import pytest

from quant_cast.providers.avatar import create_avatar
from quant_cast.providers.avatar.heygen import HeyGenAvatar
from quant_cast.providers.image import create_image
from quant_cast.providers.image.comfyui import ComfyUIImage
from quant_cast.providers.image.dashscope import DashScopeImage
from quant_cast.providers.image.mock import MockImage


@pytest.fixture
def tmpdir():
    """自定义临时目录：规避环境对 pytest tmp_path 清理的拦截。"""
    d = Path(tempfile.mkdtemp(prefix="qc_test_"))
    yield d
    try:
        shutil.rmtree(d, ignore_errors=True)
    except BaseException:  # 环境 shim 可能抛 SystemExit
        pass


def _client(handler):
    return httpx.Client(base_url="http://fake", transport=httpx.MockTransport(handler))


def test_llm_factory_local_keyless():
    """显式 openai_compatible + 无 key = 本地模型服务（Ollama/LM Studio）直连，不降级。"""
    from quant_cast.providers.llm import create_llm
    from quant_cast.providers.llm.openai_compatible import OpenAICompatibleLLM

    # 显式 provider：无 key 也走真实接口（本地服务没有 key 概念）
    llm = create_llm({"provider": "openai_compatible",
                      "base_url": "http://localhost:11434/v1", "model": "qwen2.5:14b"})
    assert isinstance(llm, OpenAICompatibleLLM)
    assert llm.api_key == "local"  # Bearer 头占位，本地服务不校验
    # auto：无 key 仍然降级 mock（保持既有语义）
    assert not isinstance(create_llm({"provider": "auto"}), OpenAICompatibleLLM)
    # auto：有 key（任意非空占位）走真实接口
    assert isinstance(create_llm({"provider": "auto", "api_key": "ollama"}),
                      OpenAICompatibleLLM)


def test_factory_degradation():
    assert isinstance(create_image({"provider": "mock"}), MockImage)
    assert isinstance(create_image({"provider": "dashscope"}), MockImage)  # 无 key 降级
    assert isinstance(create_image({"provider": "dashscope", "dashscope_api_key": "k"}),
                      DashScopeImage)
    assert create_avatar({"provider": "heygen"}).name == "mock"  # 无 key 降级
    assert create_avatar({"provider": "heygen", "heygen_api_key": "k"}).name == "heygen"


def test_comfyui_generate(tmpdir):
    def handler(request: httpx.Request):
        if request.url.path == "/prompt":
            body = json.loads(request.content)
            assert "QUANTCAST_PROMPT" not in json.dumps(body)  # 占位符已替换
            return httpx.Response(200, json={"prompt_id": "p1"})
        if request.url.path == "/history/p1":
            return httpx.Response(200, json={"p1": {
                "status": {"completed": True},
                "outputs": {"9": {"images": [{"filename": "x.png", "subfolder": "", "type": "output"}]}},
            }})
        if request.url.path == "/view":
            return httpx.Response(200, content=b"PNGDATA")
        return httpx.Response(404)

    wf = tmpdir / "wf.json"
    wf.write_text(json.dumps({"9": {"class_type": "SaveImage"},
                              "2": {"class_type": "CLIPTextEncode",
                                    "inputs": {"text": "QUANTCAST_PROMPT"}}}), encoding="utf-8")
    provider = ComfyUIImage("http://fake", workflow_path=wf, output_node="9",
                            client=_client(handler), poll_interval=0.01)
    out = provider.generate("一只猫", tmpdir / "out.png")
    assert out.read_bytes() == b"PNGDATA"


def test_dashscope_generate(tmpdir):
    def handler(request: httpx.Request):
        if request.url.path == "/api/v1/services/aigc/text2image/image-synthesis":
            return httpx.Response(200, json={"output": {"task_id": "t1"}})
        if request.url.path == "/api/v1/tasks/t1":
            return httpx.Response(200, json={"output": {
                "task_status": "SUCCEEDED", "results": [{"url": "http://img/x.jpg"}]}})
        if request.url.host == "img":
            return httpx.Response(200, content=b"JPEGDATA")
        return httpx.Response(404)

    provider = DashScopeImage("k", client=_client(handler), poll_interval=0.01)
    out = provider.generate("提示词", tmpdir / "out.jpg")
    assert out.read_bytes() == b"JPEGDATA"


def test_heygen_generate(tmpdir):
    def handler(request: httpx.Request):
        if request.url.path == "/v2/video/generate":
            return httpx.Response(200, json={"data": {"video_id": "v1"}})
        if request.url.path == "/v1/video_status.get":
            return httpx.Response(200, json={"data": {"status": "completed",
                                                      "video_url": "http://vid/m.mp4"}})
        if request.url.host == "vid":
            return httpx.Response(200, content=b"MP4DATA")
        return httpx.Response(404)

    provider = HeyGenAvatar("k", client=_client(handler), poll_interval=0.01)
    out = provider.generate("口播脚本", tmpdir / "out.mp4",
                            avatar_id="a1", voice_id="v1")
    assert out.read_bytes() == b"MP4DATA"


def test_mock_providers_generate(tmpdir):
    img = MockImage().generate("测试配图", tmpdir / "m.png", (200, 400))
    assert img.exists() and img.stat().st_size > 0
    av = create_avatar({"provider": "mock"}).generate("测试口播", tmpdir / "m.mp4")
    assert av.exists() and av.stat().st_size > 0


def test_edge_tts_passes_volume_pitch(monkeypatch):
    """EdgeTTS 把 volume/pitch 透传给 Communicate（配音"自信感"参数不丢失）。"""
    import asyncio

    from quant_cast.providers.tts.edge_tts import EdgeTTS

    captured = {}

    class FakeCommunicate:
        def __init__(self, text, voice, **kwargs):
            captured.update(kwargs)
            captured["voice"] = voice

        async def stream(self):
            yield {"type": "audio", "data": b"fake"}
            yield {"type": "WordBoundary", "offset": 0, "duration": 1_000_000}

    import quant_cast.providers.tts.edge_tts as et
    monkeypatch.setattr(et.edge_tts, "Communicate", FakeCommunicate)
    monkeypatch.setattr(et, "ffprobe_duration", lambda p: 1.0)

    provider = EdgeTTS(rate="+12%", volume="+8%", pitch="+2Hz")
    out = Path(tempfile.mkdtemp()) / "v.mp3"
    provider.synthesize("测试", out)
    assert captured["rate"] == "+12%"
    assert captured["volume"] == "+8%"
    assert captured["pitch"] == "+2Hz"
