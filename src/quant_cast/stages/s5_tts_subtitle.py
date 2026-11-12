"""s5 配音与字幕：逐场景 TTS → 真实时长回填 storyboard → 生成全局 SRT。

音画同步关键实践：画面时长以音频实际时长为准，而非脚本估算。
多角色对话分音：聊天框镜头（narration 为空且 visual.messages 非空）按
profile.voice_speakers 的 speaker→voice 映射逐句换音色合成，段内拼接为单条
音频；带旁白的混合内容镜头保持单音色读旁白（旁白是唯一事实，不丢内容）。
"""
from __future__ import annotations

from pathlib import Path

from ..core.media import ffprobe_duration
from ..core.pipeline import Context
from ..core.schemas import Scene, Storyboard
from ..providers.asr import create_asr
from ..providers.tts import create_tts
from ..providers.tts.base import SubtitleCue


def _fmt_srt_time(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


_SENT_END_PUNCT = ("。", "！", "？", "；", "，", "、", "：", ".", "!", "?", ";", ",", ":")


def _merge_cues(cues: list[SubtitleCue], max_chars: int) -> list[SubtitleCue]:
    """把词级 cue 合并为句级字幕行：句末标点或字数上限触发断行，避免单字刷屏与超长行。"""
    merged: list[SubtitleCue] = []
    buf_text, buf_start, buf_end = "", 0.0, 0.0
    for cue in cues:
        if not buf_text:
            buf_start = cue.start
        buf_text += cue.text
        buf_end = cue.end
        if buf_text.endswith(_SENT_END_PUNCT) or len(buf_text) >= max_chars:
            merged.append(SubtitleCue(start=buf_start, end=buf_end, text=buf_text.strip()))
            buf_text = ""
    if buf_text.strip():
        merged.append(SubtitleCue(start=buf_start, end=buf_end, text=buf_text.strip()))
    return merged


def _calibrate_cues(cues: list[SubtitleCue], asr_cues: list[SubtitleCue],
                    threshold: float) -> tuple[list[SubtitleCue], float]:
    """用 ASR 词级时间戳校准 TTS 词级 cue：首词对齐估计整段漂移，超阈值才平移。

    对齐策略：把两侧词文本归一（去空白）后，找 TTS 第一个能命中 ASR 词表的词，
    漂移 = 该词 ASR 时刻 - TTS 时刻；对不上时尝试首词前缀匹配（分词差异兜底）。
    返回（校准后 cues, 实际应用的漂移秒；0 = 未平移）。
    """
    import re

    def norm(t: str) -> str:
        return re.sub(r"\s+", "", t)

    if not cues or not asr_cues:
        return cues, 0.0
    asr_start = {norm(c.text): c.start for c in asr_cues if norm(c.text)}
    delta = None
    for c in cues:
        key = norm(c.text)
        if key and key in asr_start:
            delta = asr_start[key] - c.start
            break
    if delta is None:
        head = norm(cues[0].text)[:2]
        if head:
            for c in asr_cues:
                if norm(c.text).startswith(head):
                    delta = c.start - cues[0].start
                    break
    if delta is None:
        # 文本完全对不上（如繁简差异/分词差异）→ 首 cue 时间差兜底：
        # 两条时间轴都从音频起点起算，首词起点之差即整段漂移（语言无关）。
        delta = asr_cues[0].start - cues[0].start
    if delta is None or abs(delta) < threshold:
        return cues, 0.0
    shifted = [SubtitleCue(start=max(0.0, c.start + delta),
                           end=max(0.0, c.end + delta), text=c.text) for c in cues]
    return shifted, delta


def _dialogue_lines(scene: Scene) -> list[tuple[str, str]]:
    """聊天框镜头的 (speaker, text) 对话分段（visual.messages 非空时）。"""
    return [(str(m.get("speaker") or ""), str(m.get("text") or ""))
            for m in (scene.visual.messages or [])
            if str(m.get("text") or "").strip()]


def _synthesize_dialogue(tts, lines: list[tuple[str, str]], voices: dict,
                         speaker_map: dict, out_path: Path,
                         max_chars: int) -> tuple[float, list[SubtitleCue]]:
    """多角色对话合成：逐句换音色，段内拼接为单条音频；cue 首行带说话人前缀。

    返回（累计时长, 场景相对时间的 cue 列表）。未映射 speaker 回退 narrator。
    """
    import shutil
    import tempfile

    segments: list[Path] = []
    cues: list[SubtitleCue] = []
    cursor = 0.0
    with tempfile.TemporaryDirectory(prefix="qc_dlg_") as tmp:
        tmp_dir = Path(tmp)
        for i, (speaker, text) in enumerate(lines):
            voice_id = speaker_map.get(speaker, "narrator")
            res = tts.synthesize(text, tmp_dir / f"seg_{i:02d}.mp3",
                                 voice=voices.get(voice_id) or voices.get("narrator"))
            merged = _merge_cues(res.cues, max_chars)
            if merged and speaker:
                merged[0] = SubtitleCue(start=merged[0].start, end=merged[0].end,
                                        text=f"{speaker}：{merged[0].text}")
            cues.extend(SubtitleCue(start=c.start + cursor, end=c.end + cursor,
                                    text=c.text) for c in merged)
            cursor += res.duration
            segments.append(Path(res.audio_path))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if len(segments) == 1:
            shutil.copy(segments[0], out_path)
        else:
            # 段间拼接：同 provider 输出规格一致，concat copy 与 _concat_audio 同款口径
            lst = out_path.parent / f"{out_path.stem}_list.txt"
            lst.write_text("".join(f"file '{p}'\n" for p in segments), encoding="utf-8")
            ffmpeg_concat(lst, out_path)
            lst.unlink()
    return cursor, cues


def ffmpeg_concat(lst: Path, out_path: Path) -> None:
    """把分段清单无损拼接为单条音频（延迟导入避免测试桩环境强依赖）。"""
    from ..core.media import ffmpeg
    ffmpeg(["-f", "concat", "-safe", "0", "-i", lst.name, "-c", "copy",
            out_path.name], cwd=lst.parent)


def run(ctx: Context) -> None:
    storyboard = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    tts = create_tts(ctx.config["tts"])
    max_chars = ctx.config["subtitle"].get("max_chars_per_line", 14)
    # ASR 字幕校准（可选）：faster-whisper 对每段配音做词级对齐，漂移超阈值才平移
    tts_cfg = ctx.config.get("tts", {}) or {}
    calibrator = None
    if tts_cfg.get("asr_calibration"):
        try:
            calibrator = create_asr(tts_cfg)
        except Exception as exc:  # noqa: BLE001 - 未安装/模型不可用 → 使用 TTS 原生时间戳
            ctx.logger.warning("ASR 校准不可用（%s），使用 TTS 原生时间戳", exc)
    drift_threshold = float(tts_cfg.get("asr_drift_threshold", 0.2))
    # 多角色配音：scene.voice_id → profile.voices 映射（narrator 为默认音色）
    voices = ctx.config.profile.get("voices", {})
    # 对话分音：speaker 显示名 → voices 音色键；仅 narration 为空的纯对话镜头启用
    speaker_map = ctx.config.profile.get("voice_speakers", {}) or {}

    audio_dir = ctx.task_dir / "audio"
    all_cues: list[SubtitleCue] = []
    cursor = 0.0

    for scene in storyboard.scenes:
        lines = _dialogue_lines(scene) if speaker_map else []
        if lines and not scene.narration.strip():
            # 纯对话镜头：逐句换音色合成（字幕首行带说话人前缀）
            audio_path = audio_dir / f"scene_{scene.id:02d}.mp3"
            duration, cues = _synthesize_dialogue(
                tts, lines, voices, speaker_map, audio_path, max_chars)
            scene.audio_path = str(audio_path)
            try:
                probed = ffprobe_duration(audio_path)
                if probed > 0:
                    duration = probed      # 拼接后以真实文件时长为准
            except Exception as exc:  # noqa: BLE001 - 探测失败退回累计时长
                ctx.logger.warning("对话音频时长探测失败，使用累计时长（%s）", exc)
            scene.audio_duration = duration
            for cue in cues:
                all_cues.append(SubtitleCue(start=cue.start + cursor,
                                            end=cue.end + cursor, text=cue.text))
        elif not scene.narration.strip():
            # 无口播镜头：使用时长占位，生成静默间隔
            scene.audio_duration = scene.duration_hint
        else:
            voice = voices.get(scene.voice_id) or voices.get("narrator")
            out_path = audio_dir / f"scene_{scene.id:02d}.mp3"
            result = tts.synthesize(scene.narration, out_path, voice=voice)
            scene.audio_path = result.audio_path
            scene.audio_duration = result.duration
            cues = result.cues
            if calibrator is not None:
                try:
                    asr_cues = calibrator.transcribe(Path(result.audio_path))
                    cues, drift = _calibrate_cues(cues, asr_cues, drift_threshold)
                    if drift:
                        ctx.logger.info("镜头 %d ASR 校准平移 %.3fs", scene.id, drift)
                except Exception as exc:  # noqa: BLE001 - 校准失败不影响成片
                    ctx.logger.warning("ASR 校准跳过（镜头 %d）: %s", scene.id, exc)
            for cue in _merge_cues(cues, max_chars):
                all_cues.append(SubtitleCue(start=cue.start + cursor,
                                            end=cue.end + cursor, text=cue.text))
        scene.start = cursor
        scene.end = cursor + (scene.audio_duration or scene.duration_hint)
        cursor = scene.end

    # 全局 SRT
    srt_lines = []
    for i, cue in enumerate(all_cues, 1):
        srt_lines.append(f"{i}\n{_fmt_srt_time(cue.start)} --> {_fmt_srt_time(cue.end)}\n{cue.text}\n")
    (ctx.task_dir / "final.srt").write_text("\n".join(srt_lines), encoding="utf-8")

    ctx.save_json_artifact("storyboard.json", storyboard)
    ctx.logger.info("配音完成：%d 个镜头，总时长 %.1f 秒，字幕 %d 条",
                    len(storyboard.scenes), cursor, len(all_cues))
