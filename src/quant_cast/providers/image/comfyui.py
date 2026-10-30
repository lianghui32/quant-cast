"""ComfyUI 图像 Provider：HTTP API 模式（本机 / 云 GPU 实例均可）。

- 提交 prompt.json 工作流 → 轮询 /history → 下载出图
- 工作流模板用占位符注入 prompt / 尺寸 / seed，详见 configs/comfyui/illustration_workflow.json
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

from .base import ImageProvider


class ComfyUIImage(ImageProvider):
    name = "comfyui"

    def __init__(self, base_url: str, workflow_path: Path | None = None,
                 output_node: str = "9", poll_interval: float = 2.0,
                 max_wait: float = 300.0, client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.workflow_path = workflow_path
        self.output_node = output_node
        self.poll_interval = poll_interval
        self.max_wait = max_wait
        self.client = client or httpx.Client(base_url=self.base_url, timeout=30.0)

    def _load_workflow(self) -> dict:
        if self.workflow_path is None:
            raise ValueError("未配置 ComfyUI workflow_path")
        raw = self.workflow_path.read_text(encoding="utf-8")
        return json.loads(raw)

    def _inject(self, workflow: dict, prompt: str, size: tuple[int, int],
                negative_prompt: str = "") -> dict:
        """把占位符替换为实际值（兼容字符串型 node id 的 API 格式工作流）。"""
        raw = json.dumps(workflow)
        raw = (raw.replace("QUANTCAST_PROMPT", prompt)
                  .replace("QUANTCAST_NEGATIVE", negative_prompt)
                  .replace("QUANTCAST_WIDTH", str(size[0]))
                  .replace("QUANTCAST_HEIGHT", str(size[1]))
                  .replace("QUANTCAST_SEED", str(int(time.time()) % 1_000_000)))
        return json.loads(raw)

    def generate(self, prompt: str, out_path: Path,
                 size: tuple[int, int] = (1080, 1920),
                 negative_prompt: str = "") -> Path:
        workflow = self._inject(self._load_workflow(), prompt, size, negative_prompt)
        r = self.client.post("/prompt", json={"prompt": workflow})
        r.raise_for_status()
        prompt_id = r.json()["prompt_id"]

        images: list[dict] = []
        deadline = time.time() + self.max_wait
        while time.time() < deadline:
            h = self.client.get(f"/history/{prompt_id}").json()
            entry = h.get(prompt_id, {})
            outputs = entry.get("outputs", {})
            node_out = outputs.get(self.output_node, {})
            if "images" in node_out and node_out["images"]:
                images = node_out["images"]
                break
            if entry.get("status", {}).get("completed") is False:
                time.sleep(self.poll_interval)
                continue
            time.sleep(self.poll_interval)
        if not images:
            raise TimeoutError("ComfyUI 生成超时或未产出图像")

        img = images[0]
        content = self.client.get("/view", params={
            "filename": img["filename"], "subfolder": img.get("subfolder", ""),
            "type": img.get("type", "output"),
        }).content
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(content)
        return out_path
