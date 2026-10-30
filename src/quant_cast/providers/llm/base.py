"""LLM 抽象基类：换供应商不改业务代码。"""
from __future__ import annotations

from abc import ABC, abstractmethod


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    def chat(self, prompt: str) -> str:
        """输入渲染后的 prompt，返回文本。失败应抛异常，由调用方决定降级。"""
