"""Mock LLM：无 API key 时让流水线完整可跑。

返回空字符串，触发 s2 的本地确定性降级构建器。
这让"无 key 开发/CI 测试"与"真实生成"共用同一条代码路径。
"""
from __future__ import annotations

from .base import LLMProvider


class MockLLM(LLMProvider):
    name = "mock"

    def chat(self, prompt: str) -> str:
        return ""
