"""通义万相（DashScope）文生图 Provider。"""
from __future__ import annotations

import time
from pathlib import Path

import httpx

from .base import ImageProvider


class DashScopeImage(ImageProvider):
    name = "dashscope"

    def __init__(self, api_key: str, model: str = "wanx2.1-t2i-turbo",
                 poll_interval: float = 2.0, max_wait: float = 300.0,
                 client: httpx.Client | None = None):
        self.api_key = api_key
        self.model = model
        self.poll_interval = poll_interval
        self.max_wait = max_wait
        self.client = client or httpx.Client(
            base_url="https://dashscope.aliyuncs.com", timeout=30.0)

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    def generate(self, prompt: str, out_path: Path,
                 size: tuple[int, int] = (1080, 1920),
                 negative_prompt: str = "") -> Path:
        inp: dict = {"prompt": prompt}
        if negative_prompt:
            inp["negative_prompt"] = negative_prompt
        r = self.client.post(
            "/api/v1/services/aigc/text2image/image-synthesis",
            headers={**self._headers(), "X-DashScope-Async": "enable",
                     "Content-Type": "application/json"},
            json={"model": self.model, "input": inp,
                  "parameters": {"size": f"{size[0]}*{size[1]}", "n": 1}},
        )
        r.raise_for_status()
        task_id = r.json()["output"]["task_id"]

        url = None
        deadline = time.time() + self.max_wait
        while time.time() < deadline:
            t = self.client.get(f"/api/v1/tasks/{task_id}", headers=self._headers()).json()
            status = t["output"]["task_status"]
            if status == "SUCCEEDED":
                url = t["output"]["results"][0]["url"]
                break
            if status == "FAILED":
                raise RuntimeError(f"通义万相生成失败: {t['output'].get('message')}")
            time.sleep(self.poll_interval)
        if not url:
            raise TimeoutError("通义万相生成超时")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(self.client.get(url).content)
        return out_path
