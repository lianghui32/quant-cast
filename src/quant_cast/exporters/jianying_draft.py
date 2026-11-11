"""剪映草稿导出器：storyboard + 任务产物 → 剪映 draft_content.json。

「AI 成片 + 剪映精修」混合流程：成片是定稿基线，草稿包给创作者逐镜头微调。
轨道映射（素材全部引用任务目录本机绝对路径，剪映直接读取原文件）：

  主视频轨：compose/scene_XX.mp4（含 Ken Burns/淡入淡出的成片级素材），
            整段静音（volume=0，人声由配音轨承载）；任务缺逐场景视频时
            回退 final.mp4 单段成片（此时不再叠加配音轨，避免双声）。
  配音轨：  audio/scene_XX.mp3，按场景 butt-joint 排布（时长 = 音频真实时长）。
  BGM 轨：  内置垫乐按 32s 循环铺满全片（音量复用 bgm.volume）。
  字幕轨：  final.srt 反向重映射到未收缩时间轴后 import_srt 导入。

草稿时间轴是「未收缩」口径（逐镜首尾相接，总长 = Σ音频时长）；成片经过
xfade 收缩，因此字幕时间戳需按收缩量反向还原，避免每过接点漂移 cross 秒。
不含转场/关键帧——那些正是留给剪映精修的部分。
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ..core.config import PROJECT_ROOT
from ..core.media import ffprobe_duration
from ..core.schemas import Storyboard


def _fmt_srt_time(sec: float) -> str:
    total = max(0, int(round(sec * 1000)))
    h, total = divmod(total, 3600_000)
    m, total = divmod(total, 60_000)
    s, ms = divmod(total, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _cut_points(durations: list[float], cross: float) -> list[float]:
    """xfade 各接点在成片（收缩后）时间轴上的位置，与 s6 _srt_cut_points 同口径。"""
    cuts: list[float] = []
    off = 0.0
    for i in range(1, len(durations)):
        off += durations[i - 1] - cross
        cuts.append(off)
    return cuts


def _unshrink_srt(srt_text: str, cuts: list[float], cross: float) -> str:
    """把字幕时间轴从「成片收缩轴」还原到「未收缩拼接轴」。

    s6 的重映射是 new = old - k*cross（k = 旧时刻前已发生的接点数）；
    此处做逆变换 old = new + k*cross（k = 收缩轴上 ≤ new 的接点数）。
    """
    pattern = re.compile(
        r"^(\d{2}:\d{2}:\d{2},\d{3}) --> (\d{2}:\d{2}:\d{2},\d{3})$", re.MULTILINE)

    def shift(ts: str) -> str:
        h, m, rest = ts.split(":")
        s, ms = rest.split(",")
        t = int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0
        t += sum(1 for c in cuts if c <= t) * cross
        return _fmt_srt_time(t)

    return pattern.sub(lambda mm: f"{shift(mm.group(1))} --> {shift(mm.group(2))}",
                       srt_text)


def _resolve_bgm(bgm_path: str) -> Path | None:
    if not bgm_path:
        return None
    src = Path(bgm_path)
    if not src.is_absolute():
        src = src.resolve() if src.exists() else (PROJECT_ROOT / bgm_path)
    return src if src.exists() else None


def build_draft(storyboard: Storyboard, task_dir: Path, out_dir: Path,
                video_cfg: dict[str, Any], bgm_cfg: dict[str, Any] | None = None,
                draft_folder: str = "", task_id: str = "quantcast") -> dict[str, Any]:
    """构建剪映草稿。返回 {"dir", "content", "mode", "segments"}。

    mode = jianying_folder（直接写入剪映草稿根目录，打开剪映即见）
         | standalone（完整草稿包落到 out_dir/draft/，手动复制进剪映草稿根目录）。
    """
    try:
        from pyJianYingDraft import (AudioMaterial, AudioSegment, DraftFolder, SEC,
                                     ScriptFile, TextSegment, TextStyle, Timerange,
                                     TrackSpec, TrackType, VideoMaterial,
                                     VideoSegment)
    except ImportError as exc:  # pragma: no cover - 由调用方按能力门控先行处理
        raise ImportError(
            "剪映草稿导出需要 pyJianYingDraft：uv sync --extra draft") from exc

    bgm_cfg = bgm_cfg or {}
    w = int(video_cfg.get("width", 1080))
    h = int(video_cfg.get("height", 1920))
    fps = int(video_cfg.get("fps", 30))
    cross = float(video_cfg.get("xfade_duration", 0.4))
    n = len(storyboard.scenes)
    # 每镜跨度以「素材实际时长」为准（视频/音频取交集）：ffmpeg -t 编码的容器时长
    # 与 storyboard 回填值常有毫秒级出入，而 pyJianYingDraft 严格校验
    # target ≤ 素材时长（且其探测口径为 pymediainfo，与 ffprobe 可能不一致），
    # 因此这里直接用 pyJianYingDraft 自己的探测结果，并复用同一 material 对象。
    scene_videos = [task_dir / "compose" / f"scene_{s.id:02d}.mp4"
                    for s in storyboard.scenes]
    per_scene = n > 0 and all(p.exists() for p in scene_videos)
    spans: list[float] = []
    video_mats: list = []
    audio_mats: list = []
    for scene, path in zip(storyboard.scenes, scene_videos):
        d = float(scene.audio_duration or scene.duration_hint)
        vm = None
        am = None
        if per_scene:
            try:
                vm = VideoMaterial(str(path))
                d = min(d, vm.duration / SEC)
            except Exception:  # noqa: BLE001 - 探测失败退回回填时长
                vm = None
        if scene.audio_path and Path(scene.audio_path).exists():
            try:
                am = AudioMaterial(str(scene.audio_path))
                d = min(d, am.duration / SEC)
            except Exception:  # noqa: BLE001
                am = None
        video_mats.append(vm)
        audio_mats.append(am)
        spans.append(max(0.2, d))
    durations = spans                      # 草稿时间轴的唯一事实
    total = sum(durations)
    # 与 s6 同款守卫：满足时成片时间轴是收缩轴，字幕需反向还原
    shrunk = n > 1 and cross > 0 and min(durations) > cross * 2
    cuts = _cut_points(durations, cross) if shrunk else []

    def us(sec: float) -> int:
        return int(round(sec * SEC))

    sf = ScriptFile(w, h, fps, maintrack_adsorb=False)
    sf.append_track(TrackSpec(TrackType.video, name="主视频"))
    sf.append_track(TrackSpec(TrackType.audio, name="配音"))
    sf.append_track(TrackSpec(TrackType.audio, name="BGM"))

    # 主视频轨：优先逐场景成片级素材（整段静音，人声走配音轨）；缺失回退整片
    if per_scene:
        start = 0
        for mat, dur in zip(video_mats, durations):
            sf.add_segment(VideoSegment(mat, Timerange(start, us(dur)),
                                        volume=0.0), track="主视频")
            start += us(dur)
        seg_count = n
    else:
        final = task_dir / "final.mp4"
        if not final.exists():
            raise FileNotFoundError("task_dir 缺少 final.mp4，无法构建草稿视频轨")
        sf.add_segment(VideoSegment(str(final), Timerange(0, us(total))), track="主视频")
        seg_count = 1

    # 配音轨：逐场景 TTS 音频 butt-joint（回退整片模式下跳过，避免与成片音轨双声）
    voice_segments = 0
    if per_scene:
        start = 0
        for mat, dur in zip(audio_mats, durations):
            if mat is not None:
                sf.add_segment(AudioSegment(mat, Timerange(start, us(dur))),
                               track="配音")
                voice_segments += 1
            start += us(dur)

    # BGM 轨：垫乐按素材时长循环铺满未收缩时间轴（音量复用 bgm.volume）
    bgm = _resolve_bgm(str(bgm_cfg.get("path", "")))
    if bgm:
        bgm_dur = ffprobe_duration(bgm)
        volume = float(bgm_cfg.get("volume", 0.2))
        t = 0.0
        while t < total - 1e-6:
            seg_len = min(bgm_dur, total - t)
            sf.add_segment(AudioSegment(str(bgm), Timerange(us(t), us(seg_len)),
                                        source_timerange=Timerange(0, us(seg_len)),
                                        volume=volume), track="BGM")
            t += seg_len

    # 字幕轨：final.srt 反向还原到未收缩时间轴后导入（样式贴近剪映默认导入）
    srt = task_dir / "final.srt"
    if srt.exists():
        unshrunk = _unshrink_srt(srt.read_text(encoding="utf-8"), cuts, cross) \
            if shrunk else srt.read_text(encoding="utf-8")
        import os
        fd, tmp_srt_name = tempfile.mkstemp(suffix=".srt", prefix="qc_draft_")
        os.close(fd)                        # Windows 下必须先关 fd 才能 unlink
        tmp_srt = Path(tmp_srt_name)
        tmp_srt.write_text(unshrunk, encoding="utf-8")
        try:
            sf.import_srt(str(tmp_srt), "字幕", text_style=TextStyle(size=8, align=1))
        finally:
            tmp_srt.unlink(missing_ok=True)
    content_text = sf.dumps()

    # 落盘：create_draft 生成脚手架（draft_content + draft_meta_info），内容以我们为准
    if draft_folder:
        root = Path(draft_folder)
        if not root.exists():
            raise FileNotFoundError(
                f"剪映草稿根目录不存在: {root}（检查 publish.draft_folder 配置，"
                "通常为 AppData/Local/JianyingPro/User Data/Projects/com.lveditor.draft）")
        name = f"quantcast_{task_id}"
        DraftFolder(str(root)).create_draft(name, w, h, fps, allow_replace=True)
        draft_dir = root / name
        _write_content(draft_dir, content_text)
        mode = "jianying_folder"
    else:
        tmp_root = Path(tempfile.mkdtemp(prefix="qc_jy_"))
        try:
            scaffold_root = tmp_root / "df"
            scaffold_root.mkdir(parents=True)   # DraftFolder 要求根目录已存在
            scaffold = DraftFolder(str(scaffold_root))
            scaffold.create_draft("quantcast", w, h, fps, allow_replace=True)
            src_dir = scaffold_root / "quantcast"
            dst = out_dir / "draft"
            dst.mkdir(parents=True, exist_ok=True)
            for f in src_dir.iterdir():
                if f.name == "draft_content.json":
                    continue            # 内容用我们构建的覆盖
                shutil.copy(f, dst / f.name)
            _write_content(dst, content_text)
            draft_dir = dst
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)
        mode = "standalone"

    return {"dir": str(draft_dir), "content": str(draft_dir / "draft_content.json"),
            "mode": mode, "segments": seg_count, "voice_segments": voice_segments,
            "duration_sec": round(total, 2), "subtitle_unshrunk": bool(shrunk)}


def _write_content(draft_dir: Path, content_text: str) -> None:
    """写入 draft_content.json 并做一次 JSON 往返自检（结构损坏比缺失更危险）。"""
    payload = json.loads(content_text)          # 自检：必须是合法 JSON
    (draft_dir / "draft_content.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
