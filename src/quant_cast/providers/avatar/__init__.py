from .base import AvatarProvider
from .heygen import HeyGenAvatar
from .mock import MockAvatar


def create_avatar(cfg: dict) -> AvatarProvider:
    """provider 工厂：mock | heygen；无 key 自动降级 mock。"""
    provider = cfg.get("provider", "mock")
    if provider == "heygen" and cfg.get("heygen_api_key"):
        return HeyGenAvatar(cfg["heygen_api_key"])
    return MockAvatar()
