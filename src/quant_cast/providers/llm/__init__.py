from .base import LLMProvider
from .mock import MockLLM
from .openai_compatible import OpenAICompatibleLLM


def create_llm(cfg: dict) -> LLMProvider:
    """provider=auto：有 API key 走真实接口，否则 mock（本地确定性降级）。"""
    provider = cfg.get("provider", "auto")
    if provider == "mock":
        return MockLLM()
    if provider in ("auto", "openai_compatible") and cfg.get("api_key"):
        return OpenAICompatibleLLM(
            base_url=cfg.get("base_url", "https://api.deepseek.com/v1"),
            api_key=cfg["api_key"],
            model=cfg.get("model", "deepseek-chat"),
            timeout=cfg.get("timeout", 60),
        )
    return MockLLM()
