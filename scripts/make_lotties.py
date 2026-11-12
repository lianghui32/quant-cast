"""程序生成 Lottie 动效示例（零第三方素材，手写 shape-layer JSON，可复现）。

用法：uv run python scripts/make_lotties.py
产物：assets/lotties/{bounce_dot,star_sweep}.json（30fps / 1s 循环，400×400 画布）
"""
from __future__ import annotations

import json
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets" / "lotties"


def _kf(t: int, value: list) -> dict:
    """带缓入缓出贝塞尔的 Lottie 关键帧。"""
    return {"t": t, "s": value,
            "i": {"x": [0.42] * len(value), "y": [1.0] * len(value)},
            "o": {"x": [0.58] * len(value), "y": [0.0] * len(value)}}


def _dot(color: tuple[float, float, float, float], radius: float) -> dict:
    return {"ty": "gr", "nm": "dot", "it": [
        {"ty": "el", "p": {"a": 0, "k": [0, 0]}, "s": {"a": 0, "k": [radius, radius]}},
        {"ty": "fl", "c": {"a": 0, "k": list(color)}, "o": {"a": 0, "k": 100}},
        {"ty": "tr", "p": {"a": 0, "k": [0, 0]}, "a": {"a": 0, "k": [0, 0]},
         "s": {"a": 0, "k": [100, 100]}, "r": {"a": 0, "k": 0}, "o": {"a": 0, "k": 100}},
    ]}


def bounce_dot() -> dict:
    """弹跳圆点：缩放 + 透明度脉冲，中心循环。"""
    return {
        "v": "5.7.4", "fr": 30, "ip": 0, "op": 30, "w": 400, "h": 400,
        "nm": "bounce_dot", "ddd": 0, "assets": [],
        "layers": [{
            "ddd": 0, "ind": 1, "ty": 4, "nm": "dot", "sr": 1,
            "ks": {
                "o": {"a": 1, "k": [_kf(0, [100]), _kf(15, [55]), _kf(30, [100])]},
                "r": {"a": 0, "k": 0},
                "p": {"a": 0, "k": [200, 200, 0]},
                "a": {"a": 0, "k": [0, 0, 0]},
                "s": {"a": 1, "k": [_kf(0, [70, 70]), _kf(15, [130, 130]),
                                    _kf(30, [70, 70])]},
            },
            "ao": 0,
            "shapes": [_dot((0.28, 0.62, 1.0, 1.0), 200)],
            "ip": 0, "op": 30, "st": 0, "bm": 0,
        }],
    }


def star_sweep() -> dict:
    """扫过星标：菱形自左向右滑入再滑出，带透明度渐变。"""
    diamond = {"ty": "gr", "nm": "star", "it": [
        {"ty": "sr", "sy": 1, "p": {"a": 0, "k": [0, 0]},
         "pt": {"a": 0, "k": 4}, "or": {"a": 0, "k": 0},
         "r": {"a": 0, "k": 0}, "s": {"a": 0, "k": [180, 180]},
         "ir": {"a": 0, "k": 0}, "is": {"a": 0, "k": [0, 0]}},
        {"ty": "fl", "c": {"a": 0, "k": [1.0, 0.72, 0.18, 1.0]}, "o": {"a": 0, "k": 100}},
        {"ty": "tr", "p": {"a": 0, "k": [0, 0]}, "a": {"a": 0, "k": [0, 0]},
         "s": {"a": 0, "k": [100, 100]}, "r": {"a": 0, "k": 0}, "o": {"a": 0, "k": 100}},
    ]}
    return {
        "v": "5.7.4", "fr": 30, "ip": 0, "op": 30, "w": 400, "h": 400,
        "nm": "star_sweep", "ddd": 0, "assets": [],
        "layers": [{
            "ddd": 0, "ind": 1, "ty": 4, "nm": "star", "sr": 1,
            "ks": {
                "o": {"a": 1, "k": [_kf(0, [0]), _kf(10, [100]), _kf(22, [100]),
                                    _kf(30, [0])]},
                "r": {"a": 0, "k": 0},
                "p": {"a": 1, "k": [_kf(0, [40, 200, 0]), _kf(15, [200, 200, 0]),
                                    _kf(30, [360, 200, 0])]},
                "a": {"a": 0, "k": [0, 0, 0]},
                "s": {"a": 0, "k": [100, 100]},
            },
            "ao": 0,
            "shapes": [diamond],
            "ip": 0, "op": 30, "st": 0, "bm": 0,
        }],
    }


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    for name, build in (("bounce_dot", bounce_dot), ("star_sweep", star_sweep)):
        out = ASSETS / f"{name}.json"
        out.write_text(json.dumps(build(), ensure_ascii=False), encoding="utf-8")
        print(f"生成 {name}.json")


if __name__ == "__main__":
    main()
