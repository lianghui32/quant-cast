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
    return "factor_story"


@app.command()
def run(
    input: Path = typer.Argument(..., help="输入文章（Markdown）或商品卡（JSON）"),
    profile: str = typer.Option("factor_story", "--profile", "-p", help="内容类型 Profile"),
    task_id: Optional[str] = typer.Option(None, "--task-id", help="指定任务 ID（复跑用）"),
    from_stage: Optional[str] = typer.Option(None, "--from-stage",
                                             help="从指定阶段续跑，如 s6_compose"),
    renderer: Optional[str] = typer.Option(None, "--renderer",
                                           help="覆盖渲染器：ffmpeg_card | remotion"),
    strict: Optional[bool] = typer.Option(None, "--strict/--no-strict",
                                          help="能力门控：strict 拒绝静默降级（覆盖 runtime.strict）"),
) -> None:
    """从文章/商品卡生成抖音竖屏视频。"""
    config = load_config(profile)
    if renderer:
        config.raw["video"]["renderer"] = renderer
    if strict is not None:
        config.runtime["strict"] = strict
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
    # s8 现在写可读目录名（<日期>_<profile>_<标题>），不再用 task_id 当目录名：
    # 从 publish.json 反查真实产物目录，查不到再退回旧布局。
    out_dir = _published_dir(state.task_id)
    typer.echo(f"\n完成。任务目录: {PROJECT_ROOT / 'data' / 'runs' / state.task_id}")
    if out_dir is not None:
        typer.echo(f"成片: {out_dir / 'final.mp4'}")
        typer.echo(f"封面: {out_dir / 'cover.png'}")
        typer.echo(f"文案: {out_dir / 'publish.json'}")
    else:
        typer.echo(f"成片: {out}")


def _published_dir(task_id: str):
    """扫 data/output/*/publish.json 找 task_id 匹配的产物目录。"""
    out_root = PROJECT_ROOT / "data" / "output"
    if not out_root.is_dir():
        return None
    fallback = None
    for pub in out_root.glob("*/publish.json"):
        try:
            meta = json.loads(pub.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if meta.get("task_id") != task_id:
            continue
        recheck = pub.parent
        if (recheck / "final.mp4").exists():
            return recheck
        fallback = fallback or recheck
    return fallback


@app.command()
def resume(task_id: str = typer.Argument(..., help="要续跑的任务 ID"),
           from_stage: Optional[str] = typer.Option(None, "--from-stage",
                                                     help="从指定阶段续跑，如 s6_compose"),
           profile: Optional[str] = typer.Option(None, "--profile", "-p",
                                                  help="覆盖任务记录的 profile（默认自动读取）"),
           renderer: Optional[str] = typer.Option(None, "--renderer",
                                                   help="覆盖渲染器：ffmpeg_card | remotion"),
           strict: Optional[bool] = typer.Option(None, "--strict/--no-strict",
                                                 help="能力门控：拒绝静默降级")) -> None:
    """从失败阶段断点续跑已有任务（自动沿用首次运行的 profile）。"""
    profile = profile or _load_task_profile(task_id)
    config = load_config(profile)
    if renderer:
        config.raw["video"]["renderer"] = renderer
    if strict is not None:
        config.runtime["strict"] = strict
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
    out_dir = _published_dir(task_id)
    where = f"{out_dir}"
    typer.echo(f"任务目录: data/runs/{task_id}  产物: {where}/")


@app.command()
def run_batch(
    inputs: List[Path] = typer.Argument(..., help="输入文件列表（多个）"),
    profile: str = typer.Option("ecom_selling", "--profile", "-p"),
    glob_pattern: Optional[str] = typer.Option(None, "--glob",
                                               help="按通配符批量匹配，如 *.json"),
    strict: Optional[bool] = typer.Option(None, "--strict/--no-strict",
                                          help="能力门控：拒绝静默降级"),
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
    if strict is not None:
        config.runtime["strict"] = strict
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


# ---------------- Agent 原生能力：能力门控 / Context Signal / 事务 / MCP ----------------

def _cli_task_dir(task_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", task_id):
        raise typer.BadParameter(f"非法 task_id：{task_id}")
    return PROJECT_ROOT / "data" / "runs" / task_id


@app.command("capabilities")
def show_capabilities(
    profile: str = typer.Option("quant_sci", "--profile", "-p"),
    as_json: bool = typer.Option(False, "--json", help="输出 JSON，供脚本 / Agent 消费"),
    probe: bool = typer.Option(False, "--probe", help="额外做只读在线健康检查"),
) -> None:
    """查看能力门控状态：哪些能力真实可用、哪些会静默降级、strict 下是否阻断。"""
    from .core.capabilities import capability_summary

    summary = capability_summary(load_config(profile), probe=probe)
    if as_json:
        typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
        return
    typer.echo(f"Profile: {profile}  |  strict={summary['strict']} ({summary['strict_source']})")
    for c in summary["capabilities"]:
        color = typer.colors.GREEN if c["available"] else typer.colors.YELLOW
        mark = "OK" if c["available"] else "!!"
        typer.secho(f"  [{mark}] {c['name']:<9} {c['mode']:<12} {c['label']}  ({c['provider']})",
                    fg=color)
        typer.echo(f"        {c['reason']}")
        if c["remediation"]:
            typer.echo(f"        修复：{c['remediation']}")
    counts = summary["counts"]
    typer.echo(f"\n合计 {counts['total']} 项：真实 {counts['real']} / mock {counts['mock']} / "
               f"不可用 {counts['unavailable']} / 会降级 {counts['degraded']}")
    health = summary.get("health")
    if health:
        typer.echo("\n在线探测（只读端点，不产生费用）：")
        for name, result in health["probes"].items():
            mark = "OK" if result["reachable"] else "!!"
            typer.echo(f"  [{mark}] {name:<8} HTTP {result['status_code']} "
                       f"{result['latency_ms']}ms  {result['url']}")
            if result.get("error"):
                typer.echo(f"        {result['error']}")
        typer.echo("  跳过：" + "；".join(health["skipped"]))
    typer.secho("[!] strict 下这些能力会阻断运行，不产出占位内容"
                if summary["would_block"] else "strict 未开启：降级允许（原有行为）",
                fg=typer.colors.YELLOW if summary["would_block"] else typer.colors.GREEN)


@app.command("doctor")
def doctor(
    profile: str = typer.Option("quant_sci", "--profile", "-p"),
    no_probe: bool = typer.Option(False, "--no-probe", help="跳过在线探测，只做静态检查"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """环境诊断：Python / FFmpeg / Provider / 端点可达性 / Profile / strict 一次查完。"""
    import shutil
    import sys

    from .core.capabilities import capability_summary

    cfg = load_config(profile)
    summary = capability_summary(cfg, probe=not no_probe)
    env = {
        "python": sys.version.split()[0],
        "ffmpeg": shutil.which("ffmpeg") or "NOT FOUND",
        "ffprobe": shutil.which("ffprobe") or "NOT FOUND",
        "profiles": [p.stem for p in sorted(
            (PROJECT_ROOT / "configs" / "profiles").glob("*.yaml"))],
        "runtime": dict(cfg.runtime),
        "project_root": str(PROJECT_ROOT),
    }
    report = {"environment": env, **summary}
    if as_json:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        return
    typer.echo(f"Python {env['python']}  |  project_root {env['project_root']}")
    typer.echo(f"ffmpeg:  {env['ffmpeg']}\nffprobe: {env['ffprobe']}")
    typer.echo(f"Profile: {', '.join(env['profiles'])}")
    typer.echo(f"runtime: {env['runtime']}")
    typer.echo(f"\n能力: {summary['counts']['real']} 真实 / "
               f"{summary['counts']['mock']} mock / "
               f"{summary['counts']['unavailable']} 不可用 / "
               f"{summary['counts']['degraded']} 会降级")
    for c in summary["capabilities"]:
        if not c["available"] or c["degraded"]:
            typer.secho(f"  [!!] {c['name']}: {c['reason']}", fg=typer.colors.YELLOW)
            if c["remediation"]:
                typer.echo(f"       修复：{c['remediation']}")
    health = summary.get("health")
    if health:
        for name, result in health["probes"].items():
            typer.echo(f"  [{'OK' if result['reachable'] else '!!'}] {name}: "
                       f"HTTP {result['status_code']} {result['latency_ms']}ms "
                       f"{result.get('error', '')}")
    typer.secho("\n诊断完成：可用 quant-cast capabilities --probe 查看详情，"
                "或 quant-cast run ... --strict 启用 fail-closed。",
                fg=typer.colors.GREEN)


@app.command("context")
def show_context(
    task_id: str = typer.Argument(..., help="任务 ID"),
    stage: Optional[str] = typer.Option(None, "--stage", help="指定阶段，如 s2_storyboard"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """查看任务的 Context Signal：当前阶段该遵守什么规则、哪些能力不可用、下一步做什么。"""
    from .core.context_signal import ContextSignalStore

    store = ContextSignalStore(_cli_task_dir(task_id))
    sig = store.get(stage) if stage else store.latest()
    if sig is None:
        typer.secho(f"任务 {task_id} 没有{f'阶段 {stage} 的 ' if stage else ''}Context Signal",
                    fg=typer.colors.RED)
        raise typer.Exit(1)
    if as_json:
        typer.echo(sig.model_dump_json(indent=2))
        return
    typer.echo(sig.to_agent_text())
    typer.echo("\n全部规则：")
    for r in sig.rules:
        typer.echo(f"  [{r.severity:<6}/{r.source:<10}] {r.id}: {r.text}")
    typer.echo(f"\n能力状态: {sig.capabilities}")
    typer.echo(f"不可用能力: {', '.join(sig.unavailable_capabilities) or '无'}")
    typer.echo(f"已有产物: {', '.join(sig.artifact_refs) or '无'}")


@app.command("history")
def show_history(
    task_id: str = typer.Argument(..., help="任务 ID"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """查看 EditCommand 事务日志：每阶段的耗时、变更产物、快照与可回滚目标。"""
    from .core.commands import CommandJournal

    summary = CommandJournal(_cli_task_dir(task_id)).summary()
    if as_json:
        typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
        return
    typer.echo(f"任务 {task_id}：共 {summary['counts']['total']} 条命令")
    for c in summary["commands"]:
        typer.echo(f"  #{c['seq']:03d}  {c['stage']:<13} {c['status']:<9} "
                   f"{c['duration_ms']:>7}ms  变更 {len(c['changed']):>2} 个产物  "
                   f"快照 {c['snapshot'] or '-'}")
        diff = c.get("storyboard_diff")
        if diff and diff.get("change") != "unchanged":
            nc = diff.get("narration_chars") or {}
            delta = nc.get("delta", 0) if isinstance(nc, dict) else 0
            typer.echo(f"        分镜 {diff.get('change')}: 场景 {diff.get('scene_count')} "
                       f"口播 {delta:+d} 字"
                       + (f" 新增镜头 {diff['scenes_added']}" if diff.get("scenes_added") else "")
                       + (f" 回填时间轴 {diff.get('timed_scenes')}" if diff.get("timed_scenes") else ""))
        if c["error"]:
            typer.secho(f"        {c['error']}", fg=typer.colors.RED)
    typer.echo(f"可回滚阶段: {', '.join(summary['rollback_targets']) or '无'}"
               f"（快照上限 {summary.get('max_snapshots', 50)} 份）")


@app.command("rollback")
def rollback(
    task_id: str = typer.Argument(..., help="任务 ID"),
    to_stage: Optional[str] = typer.Option(None, "--to", help="回滚到该阶段执行之前，如 s6_compose"),
    undo: int = typer.Option(0, "--undo", help="撤销最近 N 个成功阶段（与 --to 二选一）"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只预览将删除/恢复的文件"),
) -> None:
    """回滚契约类产物（storyboard / 脚本 / QC / Signal / task_state），可配合 resume 重跑。"""
    from .core.commands import CommandError, CommandJournal

    if not to_stage and undo <= 0:
        typer.secho("请指定 --to <阶段> 或 --undo <N>（可用 quant-cast history 查看）",
                    fg=typer.colors.RED)
        raise typer.Exit(1)
    journal = CommandJournal(_cli_task_dir(task_id))
    try:
        plan = journal.undo(undo, dry_run) if undo else journal.rollback(to_stage, dry_run)
    except CommandError as exc:
        typer.secho(f"回滚失败：{exc}", fg=typer.colors.RED)
        raise typer.Exit(1)
    typer.echo(json.dumps(plan, ensure_ascii=False, indent=2))
    typer.secho("已预览（未改动）" if dry_run else
                "已回滚；可用 quant-cast resume <task_id> --from-stage <阶段> 重跑",
                fg=typer.colors.YELLOW if dry_run else typer.colors.GREEN)


@app.command("mcp")
def mcp_server(
    transport: str = typer.Option("stdio", "--transport", "-t", help="stdio | http"),
    port: int = typer.Option(8765, "--port", help="HTTP 传输端口（仅 http 生效）"),
    token: Optional[str] = typer.Option(None, "--token", envvar="QUANT_CAST_MCP_TOKEN",
                                         help="HTTP 传输鉴权 token"),
) -> None:
    """启动 MCP Server：默认 stdio；--transport http 供远程 Agent / n8n 调用。"""
    from .mcp import serve

    if transport not in ("stdio", "http"):
        typer.secho("--transport 只支持 stdio 或 http", fg=typer.colors.RED)
        raise typer.Exit(1)
    serve(transport=transport, port=port, token=token)


if __name__ == "__main__":
    app()
