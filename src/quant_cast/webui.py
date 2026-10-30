"""Streamlit WebUI：任务提交 + 预览抽检台 + 断点续跑。

启动：python -m streamlit run src/quant_cast/webui.py
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import streamlit as st

# 注意：streamlit run 将本文件作为独立脚本执行，必须使用绝对导入
from quant_cast.core.config import PROJECT_ROOT, load_config
from quant_cast.core.pipeline import STAGE_ORDER, Pipeline
from quant_cast.core.schemas import StageStatus, Storyboard, TaskState
from quant_cast.stages import REGISTRY

st.set_page_config(page_title="QuantCast 控制台", page_icon="🎬", layout="wide")
st.title("QuantCast · AI 科普短视频工作台")


@st.cache_resource
def get_config(profile: str):
    return load_config(profile)


def list_tasks() -> list[tuple[str, Path, TaskState | None]]:
    runs_dir = PROJECT_ROOT / "data" / "runs"
    if not runs_dir.exists():
        return []
    tasks = []
    for d in sorted(runs_dir.iterdir(), reverse=True):
        state_file = d / "task_state.json"
        state = TaskState.load(d) if state_file.exists() else None
        tasks.append((d.name, d, state))
    return tasks


# ---------------- 侧边栏：新任务 ----------------
with st.sidebar:
    st.header("新建任务")
    profile = st.selectbox("内容 Profile", ["quant_sci", "ecom_selling"])
    source = st.radio("输入方式", ["粘贴文本", "选择示例文章"])
    input_path: Path | None = None
    if source == "粘贴文本":
        text = st.text_area("文章内容（Markdown）", height=220)
        if st.button("开始生成", type="primary", use_container_width=True):
            if text.strip():
                tmp = Path(tempfile.mkdtemp()) / "input.md"
                tmp.write_text(text, encoding="utf-8")
                input_path = tmp
            else:
                st.warning("请先粘贴文章内容")
    else:
        inputs_dir = PROJECT_ROOT / "data" / "inputs"
        samples = (list(inputs_dir.glob("*.md")) + list(inputs_dir.glob("*.json"))
                   if inputs_dir.exists() else [])
        chosen = st.selectbox("示例文章 / 商品卡", [p.name for p in samples] if samples else [])
        if st.button("开始生成", type="primary", use_container_width=True) and chosen:
            input_path = inputs_dir / chosen

    if input_path:
        config = get_config(profile)
        progress = st.progress(0.0, text="排队中…")
        total = len(STAGE_ORDER)
        counter = {"i": 0, "task_id": None}

        def make_stage(name, fn):
            def wrapped(ctx):
                counter["task_id"] = ctx.state.task_id
                progress.progress(counter["i"] / total, text=f"执行中：{name}")
                fn(ctx)
                counter["i"] += 1
                progress.progress(counter["i"] / total, text=f"完成：{name}")
            return wrapped

        pipeline = Pipeline(config, {name: make_stage(name, REGISTRY[name])
                                     for name in STAGE_ORDER if name in REGISTRY})
        try:
            state = pipeline.run(input_path=input_path)
            progress.progress(1.0, text="全部完成")
            st.success(f"任务 {state.task_id} 完成")
            st.rerun()
        except Exception as exc:
            st.error(f"任务失败：{exc}")
            if counter["task_id"]:
                st.info(f"可在右侧任务列表中对 {counter['task_id']} 断点续跑")

# ---------------- 主区：任务列表与预览 ----------------
tasks = list_tasks()
if not tasks:
    st.info("还没有任务。在左侧提交一篇文章开始生成。")
    st.stop()

col_list, col_detail = st.columns([1, 2])
with col_list:
    st.subheader("任务列表")
    options = []
    for name, _, state in tasks:
        if state and state.error:
            badge = "🔴"
        elif state and state.stages and all(v == StageStatus.DONE for v in state.stages.values()):
            badge = "🟢"
        else:
            badge = "🟡"
        options.append(f"{badge} {name}")
    selected = st.radio("选择任务", options, label_visibility="collapsed")
    task_name = selected.split(" ", 1)[1]
    task_dir, task_state = next((d, s) for n, d, s in tasks if n == task_name)

with col_detail:
    st.subheader(f"任务 {task_name}")

    final_mp4 = task_dir / "final.mp4"
    if final_mp4.exists():
        st.video(str(final_mp4))

    if task_state:
        stage_cols = st.columns(len(STAGE_ORDER))
        for col, stage in zip(stage_cols, STAGE_ORDER):
            status = task_state.stages.get(stage, StageStatus.PENDING)
            icon = {StageStatus.DONE: "✅", StageStatus.FAILED: "❌"}.get(status, "⬜")
            col.markdown(f"{icon}<br/><small>{stage}</small>", unsafe_allow_html=True)

        if task_state.error:
            st.error(f"上次失败：{task_state.error}")
            from_stage = st.selectbox("从阶段续跑", STAGE_ORDER)
            if st.button("断点续跑", type="primary"):
                pipeline = Pipeline(get_config(task_state.profile), REGISTRY)
                with st.spinner("续跑中…"):
                    try:
                        pipeline.run(task_id=task_name, from_stage=from_stage)
                        st.success("续跑完成")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"续跑失败：{exc}")

    tab_sb, tab_qc, tab_files = st.tabs(["分镜", "QC 报告", "中间产物"])
    with tab_sb:
        sb_file = task_dir / "storyboard.json"
        if sb_file.exists():
            sb = Storyboard.model_validate_json(sb_file.read_text(encoding="utf-8"))
            st.markdown(f"**标题**：{sb.title}　**标签**：{' '.join('#' + t for t in sb.hashtags)}")
            for scene in sb.scenes:
                with st.expander(f"镜头 {scene.id} · {scene.type.value}"
                                 + (f" · {scene.start:.1f}s-{scene.end:.1f}s" if scene.end else "")):
                    st.write(scene.narration or "（无口播）")
                    if scene.card_path and Path(scene.card_path).exists():
                        st.image(scene.card_path, width=220)
    with tab_qc:
        qc_file = task_dir / "qc_report.json"
        if qc_file.exists():
            report = json.loads(qc_file.read_text(encoding="utf-8"))
            st.markdown("**总体结论**：" + ("✅ 通过" if report["pass"] else "❌ 未通过"))
            for c in report["checks"]:
                st.markdown(f"- {'✅' if c['ok'] else '❌'} `{c['name']}` {c.get('detail', '')}")
        else:
            st.caption("尚未生成 QC 报告")
    with tab_files:
        for p in sorted(task_dir.iterdir()):
            if p.is_file():
                st.caption(f"{p.name} · {p.stat().st_size / 1024:.0f} KB")
