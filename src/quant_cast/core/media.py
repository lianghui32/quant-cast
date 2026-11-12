"""FFmpeg/FFprobe 封装：统一 subprocess 调用与错误处理。"""
from __future__ import annotations

import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path


def _run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"命令失败: {' '.join(cmd)}\n{proc.stderr[-2000:]}")
    return proc


def ffmpeg(args: list[str], cwd: Path | None = None) -> None:
    _run(["ffmpeg", "-hide_banner", "-y", *args], cwd=cwd)


@lru_cache(maxsize=None)
def has_ffmpeg_filter(name: str) -> bool:
    """探测当前 FFmpeg 构建是否支持某滤镜（结果缓存，一次进程只查一次）。"""
    try:
        proc = _run(["ffmpeg", "-hide_banner", "-filters"])
    except Exception:  # noqa: BLE001 - ffmpeg 缺失等环境问题一律视为不支持
        return False
    return bool(re.search(rf"\b{re.escape(name)}\b", proc.stdout))


def ffprobe_json(path: Path) -> dict:
    proc = _run([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ])
    return json.loads(proc.stdout or "{}")


def ffprobe_duration(path: Path) -> float:
    data = ffprobe_json(path)
    return float(data.get("format", {}).get("duration", 0.0))


def ffprobe_streams(path: Path) -> list[dict]:
    return ffprobe_json(path).get("streams", [])
