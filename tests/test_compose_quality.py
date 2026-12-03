import numpy as np
import pytest

from quant_cast.core.config import load_config
from quant_cast.core.schemas import Scene, SceneType, SceneVisual, Storyboard
from quant_cast.stages.s6_compose import CardRenderer, _hex_luma, _subtitle_style


def test_hex_luma():
    assert _hex_luma("#000000") == 0.0
    assert _hex_luma("#FFFFFF") == 255.0
    assert _hex_luma("#0E1420") < 128      # 深色背景
    assert _hex_luma("#FFF6EC") > 128      # 浅色背景


def test_profile_script_overrides_reach_config():
    """profile 的 script 段必须合并进最终配置。

    回归背景：load_config 只合并 qc/tts/image/avatar/subtitle，script 被丢掉，
    于是 profile 里配的 sec_per_trade / trade_window_days 全部静默回落到代码内
    默认值——表现为「改了配置却没效果」，排查成本很高。
    """
    cfg = load_config("factor_backtest")
    script = cfg.get("script", {})
    assert script.get("sec_per_trade") == 5.5
    assert script.get("max_tape_rows") == 14
    assert script.get("trade_window_days") == 365


def test_profile_script_does_not_leak_across_profiles():
    """另一支 profile 没配 script 时，不该继承 factor_backtest 的值。"""
    cfg = load_config("quant_sci")
    assert cfg.get("script", {}).get("sec_per_trade") is None


def test_profile_video_duration_override():
    """实测版是 2 分钟长片，介绍版仍是 1 分钟级——时长上限必须按 profile 隔离。

    QC 的放行上限是 max_duration_sec + 30（见 s7_qc），实测版 129s 成片
    要求这个值至少 100。
    """
    assert load_config("factor_backtest").get("video", {}).get("max_duration_sec") == 120
    assert load_config("quant_sci").get("video", {}).get("max_duration_sec") == 90


def test_video_seconds_reads_real_duration(tmp_path):
    """拼接时长必须按镜头视频的真实时长算，不能用旁白时长。

    回归背景：逐笔实录镜头刻意长于旁白（旁白讲完动画继续演），若 xfade 偏移
    按旁白算，镜头后半段会被整段丢弃——成片比镜头总和短一大截（实测 122s → 70s）。
    """
    import subprocess
    from quant_cast.stages.s6_compose import _video_seconds
    src = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=3.5",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
        capture_output=True, check=True)
    assert abs(_video_seconds(src) - 3.5) < 0.2


def test_video_seconds_returns_zero_on_bad_input(tmp_path):
    """读不到时长时返回 0.0，让调用方回退到旁白时长而不是崩掉。"""
    from quant_cast.stages.s6_compose import _video_seconds
    assert _video_seconds(tmp_path / "not-a-video.mp4") == 0.0
    junk = tmp_path / "junk.mp4"
    junk.write_text("not a video", encoding="utf-8")
    assert _video_seconds(junk) == 0.0


def test_subtitle_colour_adapts_to_background():
    dark = load_config("quant_sci")        # quant_dark 背景 #0E1420（深）
    bright = load_config("ecom_selling")   # promo_bright 背景 #FFF6EC（浅）
    assert "&H00FFFFFF" in _subtitle_style(dark)     # 深背景 → 白字
    assert "&H00141414" in _subtitle_style(bright)   # 浅背景 → 深字
    # 抖音经典预设：粗描边 + 阴影
    assert "Outline=3" in _subtitle_style(dark)
    # 电商走综艺大字预设（zongyi）：更大字号加粗 + 加重阴影
    zongyi = _subtitle_style(bright)
    assert "FontSize=18" in zongyi and "Outline=4" in zongyi
    assert "Shadow=2" in zongyi and "Bold=1" in zongyi


def test_subtitle_preset_resolution_and_overrides():
    """字幕预设：douyin=历史输出；预设切换/显式覆盖/未知回退/null 解钉全部正确。"""
    from quant_cast.core.config import AppConfig
    from quant_cast.stages.s6_compose import SUBTITLE_PRESETS

    def _cfg(subtitle):
        return AppConfig({
            "paths": {"runs": "data/runs", "output": "data/output"},
            "video": {"renderer": "ffmpeg_card", "width": 1080, "height": 1920},
            "subtitle": subtitle,
            "profile_data": {}, "runtime": {"strict": False},
            "style_data": {"colors": {"background": "#0E1420"}},   # 深色背景
        }, "quant_sci")

    # douyin 预设 = 历史输出（含自动主色），字段序与旧实现一致
    s = _subtitle_style(_cfg({"preset": "douyin", "max_chars_per_line": 14}))
    assert s == ("FontName=Microsoft YaHei,FontSize=15,PrimaryColour=&H00FFFFFF,"
                 "OutlineColour=&H80000000,BackColour=&H80000000,BorderStyle=1,"
                 "Outline=3,Shadow=1,Alignment=2,MarginV=30")
    # 科技蓝：钉死白字 + 亮蓝描边（#58A6FF 的 BGR 序）
    s_keji = _subtitle_style(_cfg({"preset": "keji"}))
    assert "PrimaryColour=&H00FFFFFF" in s_keji
    assert "OutlineColour=&H00FF8658" in s_keji and "Shadow=0" in s_keji
    # 显式字段覆盖预设；null = 解钉回落自动色
    s_over = _subtitle_style(_cfg({"preset": "keji", "font_size": 11, "shadow": None}))
    assert "FontSize=11" in s_over and "Shadow=0" in s_over      # null 解钉回预设值
    # 未知预设回退 douyin（配置笔误不炸流水线）
    assert "FontSize=15" in _subtitle_style(_cfg({"preset": "魔幻字幕"}))
    # 浅色背景 + 未钉主色 → 自动深字
    cfg_bright = AppConfig({
        "paths": {}, "video": {"renderer": "ffmpeg_card"}, "subtitle": {"preset": "zongyi"},
        "profile_data": {}, "runtime": {"strict": False},
        "style_data": {"colors": {"background": "#FFF6EC"}},
    }, "quant_sci")
    assert "PrimaryColour=&H00141414" in _subtitle_style(cfg_bright)
    assert len(SUBTITLE_PRESETS) == 4


def _renderer(w: int = 720, h: int = 1280) -> CardRenderer:
    try:
        return CardRenderer(load_config("quant_sci").style, w, h)
    except Exception:  # noqa: BLE001 - 缺中文字体的环境跳过渲染类测试
        pytest.skip("缺少配置的中文字体，跳过卡片渲染测试")


def test_illustration_image_never_enters_caption_band(tmp_path):
    """回归：插画卡片图片不得侵入底部标签带（旧实现说明条与配图重叠）。"""
    from PIL import Image

    src = tmp_path / "src.png"
    Image.new("RGB", (720, 1280), (255, 0, 0)).save(src)   # 纯红，便于检测越界

    renderer = _renderer()
    scene = Scene(id=1, type=SceneType.ILLUSTRATION,
                  visual=SceneVisual(prompt="动量因子科普封面", image_path=str(src)))
    out = tmp_path / "card.png"
    renderer.render(scene, out)

    card = Image.open(out).convert("RGB")
    w, h = card.size
    tag_h = int(renderer.font_small.size * renderer.line_spacing * 2)
    band = np.asarray(card.crop((0, h - tag_h, w, h)))
    top = np.asarray(card.crop((0, 0, w, h - tag_h)))
    red = np.array((255, 0, 0), dtype=np.uint8)
    # 标签带内只允许背景色与标签文字，绝不出现图片像素（纯红）
    assert not (band == red).all(axis=-1).any()
    # 图片本身确实被渲染进了上部区域
    assert (top == red).all(axis=-1).any()


def test_illustration_without_image_falls_back_to_panel(tmp_path):
    """无配图时应渲染占位面板（含提示词），且不抛异常。"""
    renderer = _renderer()
    scene = Scene(id=1, type=SceneType.ILLUSTRATION,
                  visual=SceneVisual(prompt="未生成时的提示词"))
    out = tmp_path / "card.png"
    renderer.render(scene, out)
    assert out.exists() and out.stat().st_size > 0


def test_mixed_text_run_splitting():
    """等宽字体 CJK 回退：混排文本按字符类别正确切分（含全角标点）。"""
    assert CardRenderer._runs_by_font("最终值: 91.85\n20日收益: -3.38%") == [
        (True, "最终值"), (False, ": 91.85\n20"),
        (True, "日收益"), (False, ": -3.38%"),
    ]
    assert CardRenderer._is_cjk("中") and CardRenderer._is_cjk("：")
    assert not CardRenderer._is_cjk("A") and not CardRenderer._is_cjk("9")


def test_code_output_mixed_font_render(tmp_path):
    """回归：运行结果卡混排文本用回退字体绘制，不再出现等宽字体豆腐块。"""
    from PIL import Image

    renderer = _renderer()
    scene = Scene(id=1, type=SceneType.CODE_OUTPUT,
                  visual=SceneVisual(heading="回测结果",
                                     output_text="最终值: 91.85\n20日收益: -3.38%"))
    out = tmp_path / "card.png"
    renderer.render(scene, out)

    cfg = load_config("quant_sci").style["colors"]
    text_rgb = np.array([int(cfg["text"][i:i + 2], 16) for i in (1, 3, 5)])
    card = np.asarray(Image.open(out).convert("RGB")).astype(int)
    # 正文色像素大量出现，说明混排文本（含 CJK）确实被绘制
    hits = int((np.abs(card - text_rgb).sum(axis=-1) <= 12).sum())
    assert hits > 200


def test_code_card_cjk_comment_render(tmp_path):
    """回归：代码卡中文注释同样走 CJK 回退，宽度计量不溢出面板。"""
    renderer = _renderer()
    long_comment = "# " + "这是一段很长的中文注释" * 4
    scene = Scene(id=1, type=SceneType.CODE,
                  visual=SceneVisual(code=f"value = 42  {long_comment}",
                                     language="python"))
    out = tmp_path / "card.png"
    renderer.render(scene, out)
    assert out.exists() and out.stat().st_size > 0


def _rgb(h: str) -> tuple[int, int, int]:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def test_chart_theme_from_style():
    """图表主题化：从风格配置正确提取深色主题参数。"""
    from quant_cast.stages.s1_parse import chart_theme

    cfg = load_config("quant_sci")
    theme = chart_theme(cfg.style)
    assert theme["figure_facecolor"] == cfg.style["colors"]["background"]
    assert theme["series"][0] == cfg.style["colors"]["primary"]
    assert chart_theme({}) == {}  # 无配色配置时返回空，runner 跳过注入


def test_runner_chart_theme_dark(tmp_path):
    """回归：沙箱成图底色应为风格背景色，不再默认白底刺眼。"""
    from PIL import Image

    from quant_cast.stages.s1_parse import chart_theme, run_python_code

    cfg = load_config("quant_sci")
    code = ("import matplotlib.pyplot as plt\n"
            "plt.plot([1, 2, 3], [2, 4, 9], label='m')\n")
    res = run_python_code(code, tmp_path, theme=chart_theme(cfg.style))
    assert res.exit_code == 0, res.stderr
    assert res.figures, "应捕获到图表"
    px = Image.open(res.figures[0]).convert("RGB").getpixel((2, 2))
    assert px == _rgb(cfg.style["colors"]["background"])


def test_chart_white_image_gets_backdrop(tmp_path):
    """回归：白底图表贴上暗色卡片时，应有深色圆角衬底避免风格断裂。"""
    from PIL import Image

    renderer = _renderer()
    src = tmp_path / "white_chart.png"
    Image.new("RGB", (500, 360), (255, 255, 255)).save(src)
    scene = Scene(id=1, type=SceneType.CHART,
                  visual=SceneVisual(caption="策略收益", image_path=str(src)))
    out = tmp_path / "card.png"
    renderer.render(scene, out)

    colors = load_config("quant_sci").style["colors"]
    row = np.asarray(Image.open(out).convert("RGB"))[700]  # 穿过图片中带的水平线
    assert tuple(row[92]) == _rgb(colors["panel"])       # 图片左缘外 18px 内是衬底
    assert tuple(row[300]) == (255, 255, 255)            # 图片本体是白色
    # 衬底之外仍是卡片背景（渐变底：暗色即可，不再精确等于纯色 background）
    assert max(row[50]) < 80


def test_new_card_gradient_and_progress_dots(tmp_path):
    """P0-C：渐变底 + 顶部品牌条 + 底部进度点（当前镜头 accent 高亮）。"""
    from PIL import Image

    renderer = _renderer()
    colors = load_config("quant_sci").style["colors"]
    scene = Scene(id=2, type=SceneType.TEXT_CARD,
                  visual=SceneVisual(heading="布局升级", body="渐变底与进度点验证"))
    out = tmp_path / "card.png"
    renderer.render(scene, out, progress=(2, 5))

    card = np.asarray(Image.open(out).convert("RGB")).astype(int)
    assert tuple(card[2, 10]) == _rgb(colors["primary"])          # 顶部品牌条
    top, bottom = card[40, 10], card[1150, 10]
    assert sum(top) < sum(bottom)                                  # 渐变：下方更接近 panel
    dot_x, dot_y = (720 - 4 * 22) // 2 + 22, 1280 - 52             # 第 2 个进度点
    assert tuple(card[dot_y, dot_x]) == _rgb(colors["accent"])     # 当前镜头高亮


def test_text_card_body_in_panel(tmp_path):
    """P0-C：正文收入 panel 圆角面板，文字确实绘制在面板内。"""
    from PIL import Image

    renderer = _renderer()
    colors = load_config("quant_sci").style["colors"]
    scene = Scene(id=1, type=SceneType.TEXT_CARD,
                  visual=SceneVisual(heading="什么是动量因子",
                                     body="过去一段时间涨得好的股票，在未来短期内往往继续表现强势。"))
    out = tmp_path / "card.png"
    renderer.render(scene, out)
    card = np.asarray(Image.open(out).convert("RGB")).astype(int)

    panel_px = np.array(_rgb(colors["panel"]))
    panel_hits = int((np.abs(card - panel_px).sum(axis=-1) <= 6).sum())
    assert panel_hits > 5000                                       # 面板确实存在

    text_px = np.array(_rgb(colors["text"]))
    text_hits = int((np.abs(card - text_px).sum(axis=-1) <= 12).sum())
    assert text_hits > 200                                         # 正文绘制在面板上


def test_kenburns_filter_modes():
    """P0-D：Ken Burns 按 id 交替运动、1.15x 超采样落回原尺寸、短镜头不启用。"""
    from quant_cast.stages.s6_compose import _kenburns_filter as kb

    zoom_in = kb(0, 90, 720, 1280, 30)
    assert zoom_in and "scale=828:1472" in zoom_in and "s=720x1280" in zoom_in
    assert "zoompan=" in zoom_in and "1+0.060*" in zoom_in         # zoom-in 从 1.0 起
    assert kb(1, 90, 720, 1280, 30) != zoom_in                     # 运动方向交替
    assert "(iw-ow)*" in kb(2, 90, 720, 1280, 30)                  # 平移模式
    assert kb(0, 6, 720, 1280, 30) is None                         # 短镜头不启用


def test_xfade_graph_offsets():
    """P0-D：xfade 接点偏移与总时长数学正确，音轨 acrossfade 同步。"""
    from quant_cast.stages.s6_compose import _xfade_graph

    graph, total = _xfade_graph([3.0, 4.0, 5.0], 0.4)
    assert "offset=2.600" in graph and "offset=6.200" in graph
    assert graph.count("xfade=") == 2 and graph.count("acrossfade") == 2
    assert graph.count("transition=fade") == 2      # 未指定转场池 → 全 fade
    assert graph.endswith("[aout]")
    assert abs(total - 11.2) < 1e-6


def test_xfade_graph_per_joint_transitions():
    """转场池落地：每个接缝用「进入下一镜」的转场；非法值回退 fade，数学不变。"""
    from quant_cast.stages.s6_compose import _xfade_graph

    graph, total = _xfade_graph([3.0, 4.0, 5.0], 0.4, ["zoomin", "wipeleft"])
    assert "transition=zoomin" in graph and "transition=wipeleft" in graph
    assert "offset=2.600" in graph and abs(total - 11.2) < 1e-6
    # 非白名单值（含旧 storyboard 的 auto）不应进入 filter_complex
    graph2, _ = _xfade_graph([3.0, 4.0, 5.0], 0.4, ["魔幻", "auto"])
    assert "transition=fade" in graph2 and graph2.count("transition=") == 2


def test_joint_transitions_and_fade_flags():
    """接缝转场取值与段内 fade 抑制：非叠化族接缝两侧不叠加 fade，首末镜恒有软起。"""
    from quant_cast.stages.s6_compose import _fade_flags, _joint_transitions

    scenes = [
        Scene(id=1, type=SceneType.HOOK_TEXT, transition="fade"),
        Scene(id=2, type=SceneType.TEXT_CARD, transition="slideup"),
        Scene(id=3, type=SceneType.SUMMARY, transition="auto"),
    ]
    assert _joint_transitions(scenes) == ["slideup", "fade"]   # auto 视为 fade
    fin, fout = _fade_flags(scenes)
    assert fin == [True, False, True]    # 镜2 经 slideup 进场 → 无淡入
    assert fout == [False, True, True]   # 镜1→slideup 接缝 → 镜1 无淡出；末镜淡出恒开
    fin1, fout1 = _fade_flags([Scene(id=1, type=SceneType.TEXT_CARD)])
    assert fin1 == [True] and fout1 == [True]


def test_default_sfx_assets_available():
    """P1-C：接缝音效默认启用，三个免版权资产随仓库存在，音量是点缀级。"""
    from quant_cast.core.config import load_config
    from quant_cast.stages.s6_compose import PROJECT_ROOT

    cfg = load_config("quant_sci")
    assert cfg["sfx"].get("enabled", True), "sfx 默认应启用"
    assert float(cfg["sfx"].get("volume", 0.25)) <= 0.35, "音效应是点缀，不压人声"
    for kind in ("whoosh", "pop", "ding"):
        assert (PROJECT_ROOT / "assets" / "sfx" / f"{kind}.m4a").exists()


def test_sfx_marks_mapping():
    """P1-C：接缝音效按「进入镜头」类型映射；免责镜头跳过；收缩轴/拼接轴位置正确。"""
    from quant_cast.stages.s6_compose import _sfx_marks

    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT),
        Scene(id=2, type=SceneType.PRICE_TAG),    # pop
        Scene(id=3, type=SceneType.TEXT_CARD),    # whoosh（默认）
        Scene(id=4, type=SceneType.DISCLAIMER),   # None → 跳过
        Scene(id=5, type=SceneType.SUMMARY),      # ding
    ])
    durations = [3.0, 4.0, 5.0, 4.0, 3.0]
    assert _sfx_marks(sb, durations, shrunk=True, cross=0.4) == [
        ("pop", 2.6), ("whoosh", 6.2), ("ding", 14.4)]      # 收缩轴（同 xfade 接点）
    assert _sfx_marks(sb, durations, shrunk=False, cross=0.0) == [
        ("pop", 3.0), ("whoosh", 7.0), ("ding", 16.0)]      # 拼接轴（累加起点）


def test_sfx_mix_plan():
    """P1-C：音效事件编译为输入+filter 链；资产缺失 fail-soft 跳过，不阻断。"""
    from quant_cast.stages.s6_compose import _sfx_mix_plan

    extra, chains, labels = _sfx_mix_plan(
        [("whoosh", 1.0), ("pop", 2.5), ("whoosh", 3.0)], 2, 0.25)
    assert len(extra) == 3 and all(p.exists() for p in extra)
    assert chains == ["[2:a]volume=0.25,adelay=1000:all=1[e0]",
                      "[3:a]volume=0.25,adelay=2500:all=1[e1]",
                      "[4:a]volume=0.25,adelay=3000:all=1[e2]"]
    assert labels == ["[e0]", "[e1]", "[e2]"]
    # 未知音效名（资产缺失）→ 静默降级为空计划
    assert _sfx_mix_plan([("boom", 1.0)], 2, 0.25) == ([], [], [])


def test_default_bgm_disabled_but_asset_kept():
    """默认**不启用**背景音（口播量化内容靠人声+音效即可）。

    2026-11-25 起 base.yaml 的 bgm.path 默认留空：_prepare_bgm 见到空值即跳过，
    成片不再垫乐。内置免版权资产仍随仓库保留，需要时用 BGM_PATH 环境变量开启。
    """
    from quant_cast.core.config import load_config
    from quant_cast.stages.s6_compose import PROJECT_ROOT

    cfg = load_config("quant_sci")
    assert cfg["bgm"]["path"] == "", "默认不应启用 BGM"
    assert float(cfg["bgm"]["volume"]) <= 0.3, "垫乐音量宜轻，不应抢人声"
    # 资产保留，便于随时开启（不因默认关闭而删档）
    asset = PROJECT_ROOT / "assets" / "bgm" / "ambient_pad.m4a"
    assert asset.exists(), "内置 BGM 资产应随仓库保留，供 BGM_PATH 按需启用"


def test_bgm_env_var_can_enable():
    """设 BGM_PATH 时应能重新启用背景音（默认关闭不堵死功能）。

    直接测 _expand_env 而不是 load_config：后者带 load_dotenv(override=True)，
    会拿 .env 覆盖进程环境变量，导致本用例受本机 .env 影响而失真。
    """
    import os
    from quant_cast.core.config import _expand_env

    old = os.environ.get("BGM_PATH")
    os.environ["BGM_PATH"] = "assets/bgm/ambient_pad.m4a"
    try:
        assert _expand_env("${BGM_PATH:}") == "assets/bgm/ambient_pad.m4a"
    finally:
        if old is None:
            os.environ.pop("BGM_PATH", None)
        else:
            os.environ["BGM_PATH"] = old
    # 未设置时回退到默认值（此处默认即空 = 不启用）
    os.environ.pop("BGM_PATH", None)
    assert _expand_env("${BGM_PATH:}") == ""
