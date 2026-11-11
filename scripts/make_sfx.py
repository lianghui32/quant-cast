"""程序合成接缝音效资产：whoosh / pop / ding（零第三方素材，免版权口径与 BGM 一致）。

用法：uv run python scripts/make_sfx.py
产物：assets/sfx/whoosh.m4a / pop.m4a / ding.m4a
"""
from __future__ import annotations

import math
import random
import struct
import subprocess
import wave
from pathlib import Path

SR = 44100
ASSETS = Path(__file__).resolve().parent.parent / "assets" / "sfx"


def _write_wav(path: Path, samples: list[float]) -> None:
    """峰值归一到 0.6 后写 16bit 立体声 WAV（双声道同相）。"""
    peak = max(1e-9, max(abs(s) for s in samples))
    gain = 0.6 / peak
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        frames = bytearray()
        for s in samples:
            v = int(max(-1.0, min(1.0, s * gain)) * 32767)
            frames += struct.pack("<hh", v, v)
        w.writeframes(bytes(frames))


def _encode(m4a: Path) -> None:
    wav = m4a.with_suffix(".wav")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", wav.name, "-c:a", "aac", "-b:a", "128k", m4a.name],
                   cwd=wav.parent, check=True)
    wav.unlink()


def whoosh() -> list[float]:
    """噪声 + 一阶低通扫频（300→3200→250Hz）+ 快起缓落包络：转场「嗖」。"""
    n = int(SR * 0.5)
    random.seed(7)                     # 固定种子：资产可复现，diff 稳定
    out, lp = [], 0.0
    for i in range(n):
        t = i / SR
        fc = 300 + 2900 * math.sin(math.pi * min(1.0, t / 0.5)) ** 1.5
        alpha = 1.0 - math.exp(-2 * math.pi * fc / SR)
        lp += alpha * (random.uniform(-1, 1) - lp)
        env = math.exp(-abs(t - 0.22) * 9) * (t / 0.22 if t < 0.22 else 1.0)
        out.append(lp * env)
    return out


def pop() -> list[float]:
    """短促下滑正弦（700→180Hz）+ 指数衰减：价格 / CTA「啵」。"""
    n = int(SR * 0.16)
    out, phase = [], 0.0
    for i in range(n):
        t = i / SR
        f = 180 + 520 * math.exp(-t * 22)
        phase += 2 * math.pi * f / SR
        out.append(math.sin(phase) * math.exp(-t * 26))
    return out


def ding() -> list[float]:
    """双分音金属感铃声（G6+D7+C8）指数衰减：总结要点「叮」。"""
    n = int(SR * 0.6)
    out = []
    for i in range(n):
        t = i / SR
        env = math.exp(-t * 7)
        s = (math.sin(2 * math.pi * 1568 * t) * 0.6
             + math.sin(2 * math.pi * 2349 * t) * 0.25
             + math.sin(2 * math.pi * 3136 * t) * 0.15)
        out.append(s * env * 0.4)
    return out


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    for name, fn in (("whoosh", whoosh), ("pop", pop), ("ding", ding)):
        _write_wav(ASSETS / f"{name}.wav", fn())
        _encode(ASSETS / f"{name}.m4a")
        print(f"生成 {name}.m4a")


if __name__ == "__main__":
    main()
