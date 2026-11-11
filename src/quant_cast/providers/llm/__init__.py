from .base import LLMProvider
from .mock import MockLLM
from .openai_compatible import OpenAICompatibleLLM


def create_llm(cfg: dict) -> LLMProvider:
    """provider=auto：有 API key 走真实接口，否则 mock（本地确定性降级）。"""
    provider = cfg.get("provider", "auto")
    if provider == "mock":
        return MockLLM()
    if provider == "openai_compatible":
        # 显式指定 = 一定走真实接口：本地模型服务（Ollama / LM Studio / vLLM）
        # 常常没有 key 概念，不该被「无 key → mock」的降级吞掉
        return OpenAICompatibleLLM(
            base_url=cfg.get("base_url", "https://api.deepseek.com/v1"),
            api_key=cfg.get("api_key", "local"),
            model=cfg.get("model", "deepseek-chat"),
            timeout=cfg.get("timeout", 60),
        )
    if provider == "auto" and cfg.get("api_key"):
        return OpenAICompatibleLLM(
            base_url=cfg.get("base_url", "https://api.deepseek.com/v1"),
            api_key=cfg["api_key"],
            model=cfg.get("model", "deepseek-chat"),
            timeout=cfg.get("timeout", 60),
        )
    return MockLLM()
