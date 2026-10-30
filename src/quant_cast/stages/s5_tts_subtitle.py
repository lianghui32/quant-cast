"""s5 配音与字幕：逐场景 TTS → 真实时长回填 storyboard → 生成全局 SRT。

音画同步关键实践：画面时长以音频实际时长为准，而非脚本估算。
"""
from __future__ import annotations

from ..core.pipeline import Context
from ..core.schemas import Storyboard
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


def run(ctx: Context) -> None:
    storyboard = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    tts = create_tts(ctx.config["tts"])
    max_chars = ctx.config["subtitle"].get("max_chars_per_line", 14)
    # 多角色配音：scene.voice_id → profile.voices 映射（narrator 为默认音色）
    voices = ctx.config.profile.get("voices", {})

    audio_dir = ctx.task_dir / "audio"
    all_cues: list[SubtitleCue] = []
    cursor = 0.0

    for scene in storyboard.scenes:
        if not scene.narration.strip():
            # 无口播镜头：使用时长占位，生成静默间隔
            scene.audio_duration = scene.duration_hint
        else:
            voice = voices.get(scene.voice_id) or voices.get("narrator")
            out_path = audio_dir / f"scene_{scene.id:02d}.mp3"
            result = tts.synthesize(scene.narration, out_path, voice=voice)
            scene.audio_path = result.audio_path
            scene.audio_duration = result.duration
            for cue in _merge_cues(result.cues, max_chars):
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
