"""HeyGen 数字人 Provider（云端 API）。"""
from __future__ import annotations

import time
from pathlib import Path

import httpx

from .base import AvatarProvider


class HeyGenAvatar(AvatarProvider):
    name = "heygen"

    def __init__(self, api_key: str, poll_interval: float = 5.0,
                 max_wait: float = 600.0, client: httpx.Client | None = None):
        self.api_key = api_key
        self.poll_interval = poll_interval
        self.max_wait = max_wait
        self.client = client or httpx.Client(base_url="https://api.heygen.com", timeout=30.0)

    def _headers(self) -> dict:
        return {"X-Api-Key": self.api_key, "Content-Type": "application/json"}

    def generate(self, script: str, out_path: Path,
                 avatar_id: str | None = None, voice_id: str | None = None) -> Path:
        if not avatar_id or not voice_id:
            raise ValueError("HeyGen 需要 avatar_id 与 voice_id")
        r = self.client.post(
            "/v2/video/generate", headers=self._headers(),
            json={"video_inputs": [{
                "character": {"type": "avatar", "avatar_id": avatar_id, "avatar_style": "normal"},
                "voice": {"type": "text", "input_text": script, "voice_id": voice_id},
            }]},
        )
        r.raise_for_status()
        video_id = r.json()["data"]["video_id"]

        url = None
        deadline = time.time() + self.max_wait
        while time.time() < deadline:
            s = self.client.get("/v1/video_status.get", headers=self._headers(),
                                params={"video_id": video_id}).json()
            status = s["data"]["status"]
            if status == "completed":
                url = s["data"]["video_url"]
                break
            if status == "failed":
                raise RuntimeError(f"HeyGen 生成失败: {s['data'].get('error')}")
            time.sleep(self.poll_interval)
        if not url:
            raise TimeoutError("HeyGen 生成超时")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(self.client.get(url).content)
        return out_path
