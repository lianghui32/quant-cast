"""分层配置加载：base.yaml + profile + style，支持 ${ENV_VAR:default} 环境变量展开。"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[3]

_ENV_PATTERN = re.compile(r"\$\{(\w+)(?::([^}]*))?\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        def _sub(m: re.Match) -> str:
            # 环境变量"存在但为空"视同未设置，回退默认值（如 .env 里的空 BGM_PATH=）
            return os.environ.get(m.group(1)) or m.group(2) or ""
        return _ENV_PATTERN.sub(_sub, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    return _expand_env(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class AppConfig:
    """轻量配置对象：属性式访问 + 原始 dict 兜底。"""

    def __init__(self, data: dict, profile_name: str):
        self._data = data
        self.profile_name = profile_name
        self._signal_block = ""    # 当前阶段的 Context Signal prompt 块（Pipeline 设置）

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    @property
    def raw(self) -> dict:
        return self._data

    @property
    def profile(self) -> dict:
        return self._data.get("profile_data", {})

    @property
    def style(self) -> dict:
        return self._data.get("style_data", {})

    # —— Agent 原生能力开关（默认全部兼容旧行为）—— #

    @property
    def runtime(self) -> dict:
        return self._data.setdefault("runtime", {})

    @property
    def strict(self) -> bool:
        """能力门控：QUANT_CAST_STRICT 环境变量可全局覆盖配置。"""
        env = os.environ.get("QUANT_CAST_STRICT")
        if env is not None:
            return env.strip().lower() in ("1", "true", "yes", "on")
        return bool(self.runtime.get("strict", False))

    @property
    def journal_enabled(self) -> bool:
        return bool(self.runtime.get("journal", True))

    @property
    def context_signal_enabled(self) -> bool:
        return bool(self.runtime.get("context_signal", True))

    @property
    def signal_enforce(self) -> bool:
        """Context Signal 的 must 规则是否在 s7 升级为硬门禁。"""
        return bool(self.runtime.get("signal_enforce", False))

    def set_signal_block(self, block: str) -> None:
        self._signal_block = block or ""

    @property
    def signal_block(self) -> str:
        return self._signal_block

    def prompt(self, template_name: str, **variables: Any) -> str:
        """加载 prompt 模板并用 string.Template 风格 $var 替换。

        自动追加当前阶段的 Context Signal 约束块，让所有 LLM 调用无需改模板
        即可获得「该怎么剪」的上下文（未启用时为空串，行为完全不变）。
        """
        from string import Template

        pack = self.profile.get("prompt_pack", self.profile_name)
        path = PROJECT_ROOT / "configs" / "prompts" / pack / f"{template_name}.j2"
        if not path.exists():
            raise FileNotFoundError(f"prompt 模板不存在: {path}")
        rendered = Template(path.read_text(encoding="utf-8")).safe_substitute(**variables)
        return rendered + self._signal_block


def load_config(profile: str = "quant_sci") -> AppConfig:
    load_dotenv(PROJECT_ROOT / ".env", override=True)
    base = _load_yaml(PROJECT_ROOT / "configs" / "base.yaml")
    profile_data = _load_yaml(PROJECT_ROOT / "configs" / "profiles" / f"{profile}.yaml")
    style_name = profile_data.get("style", "quant_dark")
    style_data = _load_yaml(PROJECT_ROOT / "configs" / "styles" / f"{style_name}.yaml")
    merged = _deep_merge(base, {})
    # 允许 profile 覆盖 qc / tts / image / avatar / subtitle / script / video 等基础配置
    # （如电商广告法词表、专属风险提示、字幕样式预设、逐笔实录节奏参数、成片时长上限）
    # 注意 script 与 video 必须在列：profile 里配的 trade_window_days / sec_per_trade /
    # max_duration_sec 若被丢掉，会静默回落到 base 默认值，表现为「配置改了却没效果」。
    for key in ("qc", "tts", "image", "avatar", "subtitle", "script", "video"):
        if key in profile_data:
            merged[key] = _deep_merge(merged.get(key, {}), profile_data[key])
    merged["profile_data"] = profile_data
    merged["style_data"] = style_data
    return AppConfig(merged, profile)
