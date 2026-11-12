"""ComfyUI 图生视频：上传图片 → 注入工作流模板 → 提交 → 轮询 → 下载。

工作流模板（configs/comfyui/i2v_workflow.json）占位符：
    QUANTCAST_FILENAME  上传后的图片文件名（LoadImage 节点）
    QUANTCAST_PROMPT    提示词（CLIPTextEncode）
    QUANTCAST_WIDTH/HEIGHT/LENGTH  视频宽高与帧数
模板节点连线依赖本机 ComfyUI 的 wan 图生视频工作流，首次使用请按实际节点微调。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

from .base import I2VProvider


class ComfyUII2V(I2VProvider):
    name = "comfyui"

    def __init__(self, base_url: str, workflow_path: Path | None = None,
                 output_node: str = "9", fps: int = 30,
                 poll_interval: float = 2.0, max_wait: float = 900.0,
                 client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.workflow_path = workflow_path
        self.output_node = output_node
        self.fps = fps
        self.poll_interval = poll_interval
        self.max_wait = max_wait
        self.client = client or httpx.Client(base_url=self.base_url, timeout=60.0)

    def _load_workflow(self) -> dict:
        if not self.workflow_path:
            raise ValueError("未配置 ComfyUI i2v workflow_path")
        return json.loads(Path(self.workflow_path).read_text(encoding="utf-8"))

    def _upload(self, image_path: Path) -> str:
        """上传图片到 ComfyUI input 目录，返回服务端文件名。"""
        resp = self.client.post("/upload/image",
                                files={"image": (image_path.name,
                                                 image_path.read_bytes())})
        resp.raise_for_status()
        return resp.json()["name"]

    def _inject(self, workflow: dict, filename: str, prompt: str,
                width: int, height: int, length: int) -> dict:
        text = json.dumps(workflow)
        text = (text.replace("QUANTCAST_FILENAME", filename)
                .replace("QUANTCAST_PROMPT", prompt)
                .replace("QUANTCAST_WIDTH", str(width))
                .replace("QUANTCAST_HEIGHT", str(height))
                .replace("QUANTCAST_LENGTH", str(length)))
        return json.loads(text)

    def generate(self, image_path: Path, prompt: str, out_path: Path,
                 duration: float = 2.0) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        filename = self._upload(Path(image_path))
        length = max(int(duration * self.fps), 1)
        workflow = self._inject(self._load_workflow(), filename, prompt, 1080, 1920,
                                length)
        resp = self.client.post("/prompt", json={"prompt": workflow})
        resp.raise_for_status()
        prompt_id = resp.json()["prompt_id"]

        deadline = time.time() + self.max_wait
        while time.time() < deadline:
            poll = self.client.get(f"/history/{prompt_id}")
            poll.raise_for_status()
            outputs = poll.json().get(prompt_id, {}).get("outputs", {})
            images = outputs.get(self.output_node, {}).get("images") or []
            if images:
                first = images[0]
                dl = self.client.get("/view", params={
                    "filename": first["filename"],
                    "subfolder": first.get("subfolder", ""),
                    "type": first.get("type", "output")})
                dl.raise_for_status()
                out_path.write_bytes(dl.content)
                return out_path
            time.sleep(self.poll_interval)
        raise TimeoutError("ComfyUI 图生视频超时或未产出视频")
