from .base import ImageProvider
from .comfyui import ComfyUIImage
from .dashscope import DashScopeImage
from .mock import MockImage


def create_image(cfg: dict) -> ImageProvider:
    """provider 工厂：mock | comfyui | dashscope；无 key 自动降级 mock。"""
    provider = cfg.get("provider", "mock")
    if provider == "comfyui":
        return ComfyUIImage(
            base_url=cfg.get("comfyui_url", "http://127.0.0.1:8188"),
            workflow_path=cfg.get("workflow_path"),
            output_node=str(cfg.get("output_node", "9")),
        )
    if provider == "dashscope" and cfg.get("dashscope_api_key"):
        return DashScopeImage(cfg["dashscope_api_key"], model=cfg.get("model", "wanx2.1-t2i-turbo"))
    return MockImage()
