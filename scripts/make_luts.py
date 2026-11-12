"""程序生成 3D LUT（.cube）：identity / warm / cool（零第三方素材，可复现）。

用法：uv run python scripts/make_luts.py
产物：assets/luts/{identity,warm,cool}.cube（4×4×4，足够风格化用途）
"""
from __future__ import annotations

from pathlib import Path

SIZE = 4
ASSETS = Path(__file__).resolve().parent.parent / "assets" / "luts"


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def _transform(kind: str, r: float, g: float, b: float) -> tuple[float, float, float]:
    if kind == "identity":
        return r, g, b
    if kind == "warm":          # 提升红、压低蓝：暖调
        return _clamp01(r * 1.12 + 0.03), _clamp01(g * 1.02), _clamp01(b * 0.88)
    if kind == "cool":          # 提升蓝、压低红：冷调
        return _clamp01(r * 0.88), _clamp01(g * 1.02), _clamp01(b * 1.12 + 0.03)
    raise ValueError(kind)


def _write(path: Path, kind: str) -> None:
    lines = [f'TITLE "QuantCast {kind}"', f"LUT_3D_SIZE {SIZE}",
             "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    for b in range(SIZE):
        for g in range(SIZE):
            for r in range(SIZE):
                rgb = _transform(kind, r / (SIZE - 1), g / (SIZE - 1), b / (SIZE - 1))
                lines.append(" ".join(f"{x:.6f}" for x in rgb))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    for kind in ("identity", "warm", "cool"):
        _write(ASSETS / f"{kind}.cube", kind)
        print(f"生成 {kind}.cube")


if __name__ == "__main__":
    main()
