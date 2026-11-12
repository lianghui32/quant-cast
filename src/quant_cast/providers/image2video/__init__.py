"""图生视频 provider 工厂：off | mock | dashscope | comfyui（无 key/配置自动降级 mock）。"""
from __future__ import annotations

from pathlib import Path

from .base import I2VProvider


def create_image2video(cfg: dict, width: int = 1080, height: int = 1920) -> I2VProvider:
    """按配置构造 i2v provider；off 表示功能关闭（调用方应直接跳过）。"""
    provider = str(cfg.get("provider", "off"))
    if provider == "dashscope" and cfg.get("dashscope_api_key"):
        from .dashscope import DashScopeI2V
        return DashScopeI2V(cfg["dashscope_api_key"],
                            model=cfg.get("model", "wan2.2-i2v-flash"))
    if provider == "comfyui":
        workflow = cfg.get("workflow_path")
        from .comfyui import ComfyUII2V
        return ComfyUII2V(cfg.get("comfyui_url", "http://127.0.0.1:8188"),
                          workflow_path=Path(workflow) if workflow else None,
                          output_node=str(cfg.get("output_node", "9")),
                          fps=int(cfg.get("fps", 30)))
    if provider == "off":
        raise ValueError("image2video.provider=off 表示功能关闭，不应构造 provider")
    from .mock import MockI2V
    return MockI2V()
