"""CLI 入口：quant-cast run article.md --profile quant_sci"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import List, Optional

import typer

from .core.config import PROJECT_ROOT, load_config
from .core.pipeline import Pipeline
from .core.schemas import Storyboard, TaskState
from .stages import REGISTRY

app = typer.Typer(help="QuantCast：AI 科普短视频自动化工作流", add_completion=False)


def _load_task_profile(task_id: str) -> str:
    """从已有任务状态读取 profile，保证续跑沿用与首次运行一致的配置。"""
    state_path = PROJECT_ROOT / "data" / "runs" / task_id / "task_state.json"
    if state_path.exists():
        return TaskState.load(state_path.parent).profile
    return "quant_sci"


@app.command()
def run(
    input: Path = typer.Argument(..., help="输入文章（Markdown）或商品卡（JSON）"),
    profile: str = typer.Option("quant_sci", "--profile", "-p", help="内容类型 Profile"),
    task_id: Optional[str] = typer.Option(None, "--task-id", help="指定任务 ID（复跑用）"),
    from_stage: Optional[str] = typer.Option(None, "--from-stage",
                                             help="从指定阶段续跑，如 s6_compose"),
    renderer: Optional[str] = typer.Option(None, "--renderer",
                                           help="覆盖渲染器：ffmpeg_card | remotion"),
) -> None:
    """从文章/商品卡生成抖音竖屏视频。"""
    config = load_config(profile)
    if renderer:
        config.raw["video"]["renderer"] = renderer
    pipeline = Pipeline(config, REGISTRY)
    try:
        state = pipeline.run(input_path=input.resolve(), task_id=task_id,
                             from_stage=from_stage)
    except FileNotFoundError as exc:
        typer.secho(f"错误：{exc}", fg=typer.colors.RED)
        raise typer.Exit(1)
    except Exception as exc:  # noqa: BLE001 - 控制台给出友好提示，完整堆栈已写 run.log
        typer.secho(f"运行失败：{exc}", fg=typer.colors.RED)
        if task_id:
            typer.secho(
                f"可断点续跑：quant-cast resume {task_id} --from-stage <阶段>",
                fg=typer.colors.YELLOW)
        raise typer.Exit(1)
    out = PROJECT_ROOT / "data" / "output" / state.task_id / "final.mp4"
    typer.echo(f"\n完成。任务目录: {PROJECT_ROOT / 'data' / 'runs' / state.task_id}")
    typer.echo(f"成片: {out}")


@app.command()
def resume(task_id: str = typer.Argument(..., help="要续跑的任务 ID"),
           from_stage: Optional[str] = typer.Option(None, "--from-stage",
                                                     help="从指定阶段续跑，如 s6_compose"),
           profile: Optional[str] = typer.Option(None, "--profile", "-p",
                                                  help="覆盖任务记录的 profile（默认自动读取）"),
           renderer: Optional[str] = typer.Option(None, "--renderer",
                                                   help="覆盖渲染器：ffmpeg_card | remotion")) -> None:
    """从失败阶段断点续跑已有任务（自动沿用首次运行的 profile）。"""
    profile = profile or _load_task_profile(task_id)
    config = load_config(profile)
    if renderer:
        config.raw["video"]["renderer"] = renderer
    pipeline = Pipeline(config, REGISTRY)
    state = pipeline.run(task_id=task_id, from_stage=from_stage)
    typer.echo(f"续跑完成: {PROJECT_ROOT / 'data' / 'output' / state.task_id / 'final.mp4'}")


def _parse_scalar(val: str):
    """--set 值解析：true/false → 布尔，数字 → int/float，其余原样字符串（含 #hex 色）。"""
    low = val.strip().lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        return val


def _apply_style_overrides(style: dict, pairs: list[str]) -> None:
    """把 `a.b.c=value` 形式的覆盖写入 style 字典，路径不存在时报错。"""
    for pair in pairs:
        if "=" not in pair:
            raise typer.BadParameter(f"--set 需要 key=value 格式：{pair}")
        key, val = pair.split("=", 1)
        node = style
        keys = key.split(".")
        for k in keys[:-1]:
            if not isinstance(node.get(k), dict):
                raise typer.BadParameter(f"--set 路径不存在：{key}")
            node = node[k]
        if keys[-1] not in node:
            raise typer.BadParameter(
                f"--set 键不存在：{key}（可用键见 configs/styles/*.yaml）")
        node[keys[-1]] = _parse_scalar(val)


@app.command("render-one")
def render_one(
    task_id: str = typer.Argument(..., help="已有任务 ID（读取其 storyboard.json）"),
    scene: str = typer.Argument(..., help="场景编号，如 3 / 03 / scene_03"),
    out: Path | None = typer.Option(
        None, "--out", help="输出 PNG 路径（默认 data/runs/<task_id>/preview/scene_XX.png）"),
    set_overrides: list[str] | None = typer.Option(
        None, "--set", help="覆盖 style 键（点路径），如 colors.background=#0B1020，可多次"),
    profile: str | None = typer.Option(
        None, "--profile", "-p", help="覆盖任务记录的 profile（默认自动读取）"),
) -> None:
    """单镜头预览：秒级渲染一张卡片 PNG（不触发 LLM/TTS/合成）。"""
    from .stages.s6_compose import CardRenderer

    task_dir = PROJECT_ROOT / "data" / "runs" / task_id
    sb_file = task_dir / "storyboard.json"
    if not sb_file.exists():
        typer.secho(f"错误：任务 {task_id} 没有 storyboard.json，请先运行生成（quant-cast run ...）",
                    fg=typer.colors.RED)
        raise typer.Exit(1)
    storyboard = Storyboard.model_validate_json(sb_file.read_text(encoding="utf-8"))

    m = re.search(r"\d+", scene)
    if not m:
        typer.secho(f"错误：无法从「{scene}」解析场景编号", fg=typer.colors.RED)
        raise typer.Exit(1)
    sid = int(m.group())
    matches = [s for s in storyboard.scenes if s.id == sid]
    if not matches:
        ids = ", ".join(str(s.id) for s in storyboard.scenes)
        typer.secho(f"错误：分镜中不存在场景 {sid}（可用：{ids}）", fg=typer.colors.RED)
        raise typer.Exit(1)

    config = load_config(profile or _load_task_profile(task_id))
    style = config.raw.setdefault("style_data", {})
    if set_overrides:
        _apply_style_overrides(style, list(set_overrides))

    out_path = out or task_dir / "preview" / f"scene_{sid:02d}.png"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        renderer = CardRenderer(style, config.raw["video"]["width"],
                                config.raw["video"]["height"],
                                corner_badge=str(config.profile.get("corner_badge", "")))
        renderer.render(matches[0], out_path,
                        progress=(storyboard.scenes.index(matches[0]) + 1,
                                  len(storyboard.scenes)))
    except Exception as exc:  # noqa: BLE001 - 常见为缺中文字体，给出友好提示
        typer.secho(f"渲染失败：{exc}", fg=typer.colors.RED)
        raise typer.Exit(1)
    typer.echo(f"已渲染: {out_path}")


@app.command("profiles")
def list_profiles() -> None:
    """列出可用的内容类型 Profile。"""
    profiles_dir = PROJECT_ROOT / "configs" / "profiles"
    typer.echo("可用 Profile（--profile 取值）：")
    for p in sorted(profiles_dir.glob("*.yaml")):
        typer.echo(f"  - {p.stem}")


@app.command()
def run_graph(
    input: Path = typer.Argument(..., help="输入文件"),
    profile: str = typer.Option("quant_sci", "--profile", "-p"),
    task_id: Optional[str] = typer.Option(None, "--task-id"),
    approval: str = typer.Option("manual", "--approval",
                                 help="manual=发布前人工批准；auto=自动通过"),
) -> None:
    """用 LangGraph 状态图运行：QC 条件路由 + checkpoint 断点续跑 + 人工审核。"""
    import time

    from langgraph.types import Command

    from .orchestration.graph import compile_graph

    graph = compile_graph()
    task_id = task_id or time.strftime("%Y%m%d_%H%M%S")
    thread = {"configurable": {"thread_id": task_id}}
    initial = {"task_id": task_id, "profile": profile,
               "input_path": str(input.resolve()), "approval": approval}
    for chunk in graph.stream(initial, config=thread):
        if "__interrupt__" in chunk:
            ok = typer.confirm("质检通过，是否发布该视频？", default=True)
            graph.invoke(Command(resume={"approve": ok}), config=thread)
            typer.echo("已批准发布" if ok else "已终止，未发布")
            break
    typer.echo(f"任务目录: data/runs/{task_id}  产物: data/output/{task_id}/")


@app.command()
def run_batch(
    inputs: List[Path] = typer.Argument(..., help="输入文件列表（多个）"),
    profile: str = typer.Option("ecom_selling", "--profile", "-p"),
    glob_pattern: Optional[str] = typer.Option(None, "--glob",
                                               help="按通配符批量匹配，如 *.json"),
) -> None:
    """批量生产：依次处理多个输入，输出汇总报告。"""
    files: list[Path] = list(inputs)
    if glob_pattern:
        inputs_dir = PROJECT_ROOT / "data" / "inputs"
        files += sorted(inputs_dir.glob(glob_pattern))
    # 去重（同一文件可能既在参数中、又被 glob 命中），仅保留存在的文件
    files = list(dict.fromkeys(f.resolve() for f in files if f.exists()))
    if not files:
        typer.echo("未提供任何有效的输入文件")
        raise typer.Exit(1)

    config = load_config(profile)
    batch_id = time.strftime("%Y%m%d_%H%M%S")
    report: dict = {"batch_id": batch_id, "profile": profile, "total": len(files),
                    "results": []}

    for i, f in enumerate(files, 1):
        typer.echo(f"\n[{i}/{len(files)}] 处理 {f.name}")
        pipeline = Pipeline(config, REGISTRY)
        try:
            state = pipeline.run(input_path=f.resolve())
            report["results"].append({"input": str(f), "task_id": state.task_id,
                                      "status": "success"})
        except Exception as exc:  # noqa: BLE001 - 单个失败不阻断批量
            report["results"].append({"input": str(f), "task_id": None,
                                      "status": "failed", "error": str(exc)})
            typer.echo(f"  失败: {exc}")

    ok = sum(1 for r in report["results"] if r["status"] == "success")
    out_dir = PROJECT_ROOT / "data" / "output" / f"batch_{batch_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    typer.echo(f"\n批量完成：{ok}/{len(files)} 成功，报告见 data/output/batch_{batch_id}/report.json")


if __name__ == "__main__":
    app()
