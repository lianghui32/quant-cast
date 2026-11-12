"""剪映草稿导出测试：轨道结构、字幕反向还原（与 s6 重映射互逆）、独立草稿包落盘。"""
import json
import shutil
from pathlib import Path

import pytest

from quant_cast.core.media import ffmpeg
from quant_cast.core.schemas import Scene, SceneType, SceneVisual, Storyboard
from quant_cast.exporters.jianying_draft import _cut_points, _unshrink_srt, build_draft

pytest.importorskip("pyJianYingDraft", reason="需 uv sync --extra draft 安装 pyJianYingDraft")

if shutil.which("ffmpeg") is None:  # 测试需生成真实音视频素材供 pymediainfo 探测
    pytest.skip("缺少 ffmpeg，跳过剪映草稿导出测试", allow_module_level=True)


DURATIONS = [1.0, 1.5, 1.2]      # 三镜；xfade 0.4 → 收缩轴 cuts = [0.6, 1.7]


def _make_task(tmp: Path, srt_text: str) -> tuple[Path, Storyboard]:
    """合成带真实音视频产物的任务目录（音视频可被 pymediainfo 探测）。"""
    task = tmp / "task"
    (task / "audio").mkdir(parents=True)
    (task / "compose").mkdir(parents=True)
    scenes = []
    for i, dur in enumerate(DURATIONS, 1):
        sid = f"{i:02d}"
        audio = task / "audio" / f"scene_{sid}.mp3"
        video = task / "compose" / f"scene_{sid}.mp4"
        ffmpeg(["-f", "lavfi", "-i", f"sine=frequency={440 + i * 60}:duration={dur}",
                "-c:a", "libmp3lame", "-q:a", "6", audio.name], cwd=audio.parent)
        ffmpeg(["-f", "lavfi", "-i", f"color=c=0x0E1420:s=320x568:d={dur}:r=30",
                "-f", "lavfi", "-i", f"sine=frequency={440 + i * 60}:duration={dur}",
                "-t", f"{dur}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", video.name],
               cwd=video.parent)
        scenes.append(Scene(id=i, type=SceneType.TEXT_CARD,
                            audio_path=str(audio), audio_duration=dur,
                            duration_hint=dur))
    (task / "final.srt").write_text(srt_text, encoding="utf-8")
    (task / "final.mp4").write_bytes(b"")   # 占位：per_scene 路径不读它
    return task, Storyboard(title="t", scenes=scenes)


def test_unshrink_srt_inverse_of_s6_retime():
    """反向还原与 s6 的收缩重映射必须严格互逆（字幕在两套时间轴间无损往返）。"""
    from quant_cast.stages.s6_compose import _retime_srt_for_cuts

    durations = DURATIONS * 3
    cuts_shrunk = _cut_points(durations, 0.4)                  # 收缩轴接点（逆变换基准）
    cuts_old = [sum(durations[:i]) for i in range(1, len(durations))]  # 未收缩轴（正变换基准）
    shrunk_srt = ("1\n00:00:00,800 --> 00:00:02,600\n第一条\n"
                  "2\n00:00:03,000 --> 00:00:04,000\n第二条\n")
    unshrunk = _unshrink_srt(shrunk_srt, cuts_shrunk, 0.4)
    assert _retime_srt_for_cuts(unshrunk, cuts_old, 0.4) == shrunk_srt


def test_build_draft_standalone_package(tmp_path):
    """独立草稿包：四轨道齐备、段落按场景排布、字幕时间戳已反向还原。"""
    # 收缩轴字幕：cue 在 0.8s（接缝1=0.6 之后）→ 未收缩轴应为 1.2s
    task, sb = _make_task(tmp_path, "1\n00:00:00,800 --> 00:00:01,300\n测试字幕\n")
    out_dir = tmp_path / "out"
    info = build_draft(sb, task, out_dir,
                       video_cfg={"width": 1080, "height": 1920, "fps": 30,
                                  "xfade_duration": 0.4},
                       bgm_cfg={}, draft_folder="", task_id="t1")

    assert info["mode"] == "standalone" and info["segments"] == 3
    assert info["voice_segments"] == 3
    content_path = Path(info["content"])
    assert content_path.exists()
    assert (Path(info["dir"]) / "draft_meta_info.json").exists()   # 剪映可识别的完整脚手架
    content = json.loads(content_path.read_text(encoding="utf-8"))

    tracks = {t["type"]: t for t in content["tracks"]}
    assert set(tracks) >= {"video", "audio", "text"}
    # 主视频 3 段（逐场景静音素材）+ 配音 3 段 + 字幕 1 条（时间戳 0.8 → 1.2s）
    assert len(tracks["video"]["segments"]) == 3
    audio_segs = sum(len(t["segments"]) for t in content["tracks"]
                     if t["type"] == "audio")
    assert audio_segs == 3                                          # 无 BGM 配置 → 仅配音轨
    text_track = tracks["text"]
    assert len(text_track["segments"]) == 1
    # final.srt 即未收缩轴，与草稿 butt-joint 时间轴一致：cue 原样透传（不再偏移）
    assert text_track["segments"][0]["target_timerange"]["start"] == 800_000
    assert content["duration"] == int(round(sum(DURATIONS) * 1_000_000))


def test_build_draft_with_bgm_loop(tmp_path):
    """BGM 循环铺满：素材短于成片时按素材时长分段循环（音量复用 bgm.volume）。"""
    from quant_cast.core.media import ffprobe_duration

    task, sb = _make_task(tmp_path, "")
    bgm = task / "bgm.mp3"
    ffmpeg(["-f", "lavfi", "-i", "sine=frequency=220:duration=0.8",
            "-c:a", "libmp3lame", "-q:a", "6", bgm.name], cwd=task)
    out_dir = tmp_path / "out"
    info = build_draft(sb, task, out_dir,
                       video_cfg={"width": 1080, "height": 1920, "fps": 30,
                                  "xfade_duration": 0.4},
                       bgm_cfg={"path": str(bgm), "volume": 0.2},
                       draft_folder="", task_id="t2")
    content = json.loads(Path(info["content"]).read_text(encoding="utf-8"))
    bgm_segs = [seg for t in content["tracks"] if t["type"] == "audio"
                for seg in t["segments"] if t.get("name") == "BGM"]
    assert bgm_segs, "BGM 轨应有循环分段"
    # 循环分段总长必须铺满全片（3.7s）；mp3 容器时长有编码填充，断言不脆依赖精确值
    total_us = int(round(sum(DURATIONS) * 1_000_000))
    assert sum(s["target_timerange"]["duration"] for s in bgm_segs) == total_us
    bgm_dur_us = int(round(ffprobe_duration(bgm) * 1_000_000))
    assert all(s["target_timerange"]["duration"] <= bgm_dur_us for s in bgm_segs)
    assert len(bgm_segs) >= 2                                          # 0.8s 素材必循环
