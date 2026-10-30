"""本地目录监听触发器：镜像 n8n「监听新文件 → 触发生产」的模式，无需部署 n8n。

用法：python scripts/watch.py --profile quant_sci
- 轮询 data/inputs 下的新 .md/.json 文件
- 新文件 → 调用 FastAPI 提交（WATCH_API_URL 已设置时）或本进程直接运行 Pipeline
- 已处理文件记录到 data/inputs/.watched，避免重复触发
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import typer

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "data" / "inputs"
WATCH_STATE = INPUTS / ".watched.json"

app = typer.Typer(add_completion=False)


def _load_state() -> set[str]:
    if WATCH_STATE.exists():
        return set(json.loads(WATCH_STATE.read_text(encoding="utf-8")))
    return set()


def _save_state(state: set[str]) -> None:
    WATCH_STATE.write_text(json.dumps(sorted(state), ensure_ascii=False), encoding="utf-8")


@app.command()
def watch(profile: str = typer.Option("quant_sci", "--profile", "-p"),
          api_url: str = typer.Option("", "--api-url",
                                      help="设置后走 HTTP 提交，否则本进程直接运行")) -> None:
    seen = _load_state()
    typer.echo(f"监听目录: {INPUTS}（profile={profile}），Ctrl+C 退出")
    while True:
        for f in sorted(INPUTS.glob("*.md")) + sorted(INPUTS.glob("*.json")):
            if f.name.startswith(".") or f.name in seen:
                continue
            if api_url:
                import httpx
                resp = httpx.post(f"{api_url.rstrip('/')}/videos",
                                  json={"input_path": str(f), "profile": profile})
                typer.echo(f"提交 {f.name} → API {resp.status_code}: {resp.json()}")
            else:
                from quant_cast.core.config import load_config
                from quant_cast.core.pipeline import Pipeline
                from quant_cast.stages import REGISTRY

                state = Pipeline(load_config(profile), REGISTRY).run(input_path=f.resolve())
                typer.echo(f"完成 {f.name} → 任务 {state.task_id}")
            seen.add(f.name)
            _save_state(seen)
        time.sleep(5)


if __name__ == "__main__":
    app()
