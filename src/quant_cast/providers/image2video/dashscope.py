"""DashScope 通义万相图生视频（异步任务模式，与 DashScopeImage 同款链路）。

注意：endpoint / model / 输入字段按公开文档实现（img_url 接受公网 URL 或 base64
data URI）；**首次接入真实 key 时可能需要按实际 API 版本微调**——本实现的提交/轮询/
下载结构与 mock/单元测试已覆盖，真实调用前请先用一个便宜模型试跑一次。
"""
from __future__ import annotations

import base64
import time
from pathlib import Path

import httpx

from .base import I2VProvider


class DashScopeI2V(I2VProvider):
    name = "dashscope"

    def __init__(self, api_key: str, model: str = "wan2.2-i2v-flash",
                 poll_interval: float = 3.0, max_wait: float = 600.0,
                 client: httpx.Client | None = None):
        self.api_key = api_key
        self.model = model
        self.poll_interval = poll_interval
        self.max_wait = max_wait
        self.client = client or httpx.Client(
            base_url="https://dashscope.aliyuncs.com", timeout=60.0)

    def _image_input(self, image_path: Path) -> str:
        """本地图片转 base64 data URI（远端 URL 则原样透传）。"""
        if str(image_path).startswith(("http://", "https://")):
            return str(image_path)
        data = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
        suffix = Path(image_path).suffix.lstrip(".").lower() or "png"
        return f"data:image/{suffix};base64,{data}"

    def generate(self, image_path: Path, prompt: str, out_path: Path,
                 duration: float = 2.0) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        auth = {"Authorization": f"Bearer {self.api_key}"}
        resp = self.client.post(
            "/api/v1/services/aigc/video-generation/video-synthesis",
            headers={**auth, "X-DashScope-Async": "enable", "Content-Type": "application/json"},
            json={"model": self.model,
                  "input": {"prompt": prompt, "img_url": self._image_input(image_path)},
                  "parameters": {"duration": max(1, int(duration))}})
        resp.raise_for_status()
        task_id = resp.json()["output"]["task_id"]

        deadline = time.time() + self.max_wait
        while time.time() < deadline:
            poll = self.client.get(f"/api/v1/tasks/{task_id}", headers=auth)
            poll.raise_for_status()
            status = poll.json()["output"].get("task_status")
            if status == "SUCCEEDED":
                url = poll.json()["output"]["video_url"]
                out_path.write_bytes(self.client.get(url).content)
                return out_path
            if status == "FAILED":
                raise RuntimeError(
                    f"通义万相图生视频失败: {poll.json()['output'].get('message')}")
            time.sleep(self.poll_interval)
        raise TimeoutError("通义万相图生视频超时")
