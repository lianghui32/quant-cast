"""阶段间数据契约：所有中间产物均为这些模型的 JSON 序列化。"""
from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class BlockType(str, Enum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    CODE = "code"
    MATH = "math"
    FIGURE = "figure"        # 独立成行的 ![caption](path)：预渲染数据图表卡


class Block(BaseModel):
    type: BlockType
    text: str
    level: int = 0           # heading 级别
    language: str = ""       # code block 语言
    path: str = ""           # figure 图片相对路径（相对 article 所在目录）


class ArticleDoc(BaseModel):
    """s1 产物：结构化文章。"""
    title: str
    blocks: list[Block]
    source_path: str = ""

    @property
    def plain_text(self) -> str:
        return "\n".join(b.text for b in self.blocks if b.type != BlockType.CODE)

    @property
    def figures(self) -> list[Block]:
        return [b for b in self.blocks if b.type == BlockType.FIGURE]

    @property
    def formulas(self) -> list[str]:
        return [b.text for b in self.blocks if b.type == BlockType.MATH]

    @property
    def codes(self) -> list[Block]:
        return [b for b in self.blocks if b.type == BlockType.CODE]


class SceneType(str, Enum):
    HOOK_TEXT = "hook_text"
    TEXT_CARD = "text_card"
    FORMULA = "formula"
    CODE = "code"
    SUMMARY = "summary"
    DISCLAIMER = "disclaimer"
    # —— 代码演示（code_demo）——
    CODE_OUTPUT = "code_output"   # 运行结果文本卡（stdout / stderr，终端风）
    CHART = "chart"               # 运行生成的 matplotlib 图表卡
    # —— 电商带货 ——
    PRODUCT_SHOWCASE = "product_showcase"
    PRICE_TAG = "price_tag"
    CTA_END = "cta_end"
    # —— AI 素材生成 ——
    ILLUSTRATION = "illustration"
    AVATAR_TALKING = "avatar_talking"
    # —— 人设故事（creator_story）——
    CHAT_DIALOGUE = "chat_dialogue"   # 聊天框情景再现（气泡左右分侧）
    SYSTEM_ALERT = "system_alert"     # 拟真系统弹窗（标题+正文+按钮）
    SPLIT_SCREEN = "split_screen"     # 左右分屏对照卡
    QUOTE_CARD = "quote_card"         # 金句卡（情绪顶点）
    STAT_CARD = "stat_card"           # 数字统计卡（大数字+标签组）


class OverlaySpec(BaseModel):
    """场景贴纸/动效叠加层（单层）。

    type=image 为 PNG 透明贴纸（双渲染器支持）；type=lottie 为 Lottie 动效
    （仅 Remotion 渲染，ffmpeg_card 下跳过）。path 相对项目根或绝对。
    """
    type: Literal["image", "lottie"] = "image"
    path: str = ""
    position: Literal["top-left", "top-center", "top-right", "center-left", "center",
                      "center-right", "bottom-left", "bottom-center",
                      "bottom-right"] = "bottom-right"
    scale: float = Field(default=1.0, ge=0.1, le=3.0)
    opacity: float = Field(default=1.0, ge=0.0, le=1.0)
    margin: int = Field(default=40, ge=0, le=400)


class SceneVisual(BaseModel):
    text: str = ""
    heading: str = ""
    body: str = ""
    latex: str = ""
    code: str = ""
    language: str = "python"
    highlight_lines: list[int] = Field(default_factory=list)
    points: list[str] = Field(default_factory=list)
    # —— 电商字段 ——
    product_name: str = ""
    price: str = ""
    original_price: str = ""       # 划线价（用于价格锚点对比）
    image_path: str = ""
    # —— AI 素材生成字段 ——
    prompt: str = ""              # illustration 的文生图提示词
    avatar_video_path: str = ""   # avatar_talking 生成的数字人视频
    video_path: str = ""          # 图生视频镜头（s3 可选生成；存在时优先于静态配图）
    # —— 量化实测（factor_backtest）：净值曲线 + 全市场买卖点动画 ——
    # 置 true 时 s6 会用「因子工厂库的净值序列 + 全量逐笔明细」渲染动态画面，
    # 取代静态卡片。这是实测版与介绍版拉开差异的关键镜头。
    kline_case: bool = False
    kline_factor_id: str = ""     # 要展示哪支因子（留空则从内容包 meta 推断）
    kline_title: str = ""         # 动画标题（留空用默认文案）
    kline_code_label: str = ""    # 副标题文案（如「全市场逐笔买卖点」）
    # —— 人设故事（creator_story）字段 ——
    messages: list[dict] = Field(default_factory=list)  # 聊天框: [{speaker, text, side: left|right}]
    alert_title: str = ""         # 弹窗标题，如「卖出信号」
    alert_body: str = ""          # 弹窗正文
    actions: list[str] = Field(default_factory=list)    # 弹窗按钮，如 ["执行", "忽略"]
    left: dict = Field(default_factory=dict)            # 分屏左栏 {"label": "机", "lines": [...]}
    right: dict = Field(default_factory=dict)           # 分屏右栏 {"label": "人", "lines": [...]}
    quote: str = ""               # 金句主行
    quote_sub: str = ""           # 金句强调子行（红色）
    stats: list[dict] = Field(default_factory=list)     # 数字卡: [{"value": "882", "label": "天"}]
    # —— 配图提示词精修产物（s3 回填）——
    prompt_en: str = ""           # 英文提示词（MJ / SD / ComfyUI 用）
    negative_prompt: str = ""     # 负面提示词（SD / ComfyUI 用）
    # —— 代码演示（code_demo）——
    output_text: str = ""         # code_output 镜头：运行 stdout / stderr 文本
    is_error: bool = False        # code_output 镜头：是否为报错输出（用警示色）
    caption: str = ""             # chart 镜头：图表标题 / 说明
    # —— 贴纸 / 动效叠加 ——
    overlay: Optional[OverlaySpec] = None

    @field_validator("stats")
    @classmethod
    def _coerce_stats(cls, v: list[dict]) -> list[dict]:
        """value/label 统一为字符串：数字/对象直传会让 Remotion 渲染崩溃。"""
        out = []
        for st in v or []:
            if isinstance(st, dict):
                out.append({"value": str(st.get("value", "")),
                            "label": str(st.get("label", "")),
                            **{k: val for k, val in st.items()
                               if k not in ("value", "label")}})
            else:
                out.append({"value": str(st), "label": ""})
        return out


class ProductInfo(BaseModel):
    """电商商品卡：s1（product_card 解析器）产物。"""
    name: str
    selling_points: list[str] = Field(default_factory=list)  # 核心卖点
    price: str = ""                                          # 展示价
    original_price: str = ""                                 # 划线价
    target_audience: str = ""                                # 目标人群
    image_path: str = ""                                     # 白底图/场景图
    source: str = ""


class CodeResult(BaseModel):
    """代码演示：s1（code_file 解析器）产物——代码 + 沙箱运行结果 + 图表。"""
    code: str = ""                                    # 用户提交的原始 Python 代码
    title: str = "Python 代码演示"                     # 展示标题（来自注释/文件名）
    stdout: str = ""                                  # 运行标准输出
    stderr: str = ""                                  # 运行标准错误
    exit_code: int = 0                                # 退出码（0 成功；-1 超时）
    figures: list[str] = Field(default_factory=list)  # matplotlib 图表 PNG 绝对路径
    source_path: str = ""


# FFmpeg xfade 转场白名单（≥4.3 全量支持，zoomin 需 ≥5.0；本机 2025 构建均覆盖）。
# 语义参考：wipeleft=画面从右缘向左揭示新镜，slideup=新镜自下而上滑入，其余同理。
ALLOWED_TRANSITIONS: frozenset[str] = frozenset({
    "fade", "dissolve", "fadeblack", "fadewhite",
    "wipeleft", "wiperight", "wipeup", "wipedown",
    "slideleft", "slideright", "slideup", "slidedown",
    "smoothleft", "smoothright", "smoothup", "smoothdown",
    "circleopen", "circleclose", "circlecrop", "rectcrop",
    "horzopen", "horzclose", "vertopen", "vertclose",
    "diagtl", "diagtr", "diagbl", "diagbr",
    "radial", "pixelize", "zoomin", "hblur",
    "hlslice", "hrslice", "vuslice", "vdslice",
    "squeezeh", "squeezev", "wipetl", "wipetr", "wipebl", "wipebr",
})


# 逐场景滤镜预置：name → ffmpeg / Remotion(CSS) 两种实现的表达式。
# ffmpeg 表达式只用全版本通用滤镜（eq/hue/colorchannelmixer/negate/colorbalance）；
# LUT 走 "lut:<路径>" 前缀（lut3d 仅 ffmpeg_card 支持，Remotion 侧回退无滤镜）。
FILTER_PRESETS: dict[str, dict[str, str]] = {
    "grayscale": {"ffmpeg": "eq=saturation=0", "css": "saturate(0)"},
    "sepia": {"ffmpeg": "colorchannelmixer=0.393:0.769:0.189:0.349:0.686:0.168:0.272:0.534:0.131",
              "css": "sepia(1)"},
    "invert": {"ffmpeg": "negate", "css": "invert(1)"},
    "warm": {"ffmpeg": "colorbalance=rs=0.15:bs=-0.15", "css": "sepia(0.25) saturate(1.15)"},
    "cool": {"ffmpeg": "colorbalance=rs=-0.15:bs=0.15",
             "css": "saturate(1.05) hue-rotate(15deg)"},
    "fade": {"ffmpeg": "eq=saturation=0.65:contrast=0.9:brightness=0.03",
             "css": "saturate(0.65) contrast(0.9)"},
}


# 动效模板：none | card_flip(翻转入场) | pop_in(气泡弹出) | number_roll(数字滚动)。
# 仅 Remotion 渲染器支持；ffmpeg_card 下忽略（Context Signal 有 info 级提示）。
ALLOWED_EFFECTS: frozenset[str] = frozenset({"none", "card_flip", "pop_in", "number_roll"})


class Scene(BaseModel):
    id: int
    type: SceneType
    narration: str = ""                 # 口播文本
    visual: SceneVisual = Field(default_factory=SceneVisual)
    duration_hint: float = 4.0
    transition: str = "auto"            # 进入本镜的转场（与上一镜接缝处）；"auto"=由 s2 按 Profile 转场池分配
    filter: str = ""                    # 逐场景滤镜：预置名 / "lut:<路径>"；空 = 无滤镜
    effect: str = "none"                # 动效模板（Remotion 专属）；none = 无动效
    # —— 以下由后续阶段回填 ——
    voice_id: str = "narrator"          # 预留：多角色配音（剧本 profile）
    audio_path: Optional[str] = None
    audio_duration: Optional[float] = None
    start: Optional[float] = None       # 全局时间轴（秒）
    end: Optional[float] = None
    card_path: Optional[str] = None     # 场景卡片图
    video_path: Optional[str] = None    # 场景视频片段

    @field_validator("transition")
    @classmethod
    def _check_transition(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v != "auto" and v not in ALLOWED_TRANSITIONS:
            raise ValueError(f"未知转场 {v!r}（可用：fade/wipeleft/slideup/zoomin 等）")
        return v

    @field_validator("filter")
    @classmethod
    def _check_filter(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if not v or v.startswith("lut:") or v in FILTER_PRESETS:
            return v
        raise ValueError(f"未知滤镜 {v!r}（可用预置：{'、'.join(FILTER_PRESETS)}；"
                         "或 lut:<路径>）")

    @field_validator("effect")
    @classmethod
    def _check_effect(cls, v: str) -> str:
        v = (v or "none").strip().lower()
        if v in ALLOWED_EFFECTS:
            return v
        raise ValueError(f"未知动效 {v!r}（可用：{'、'.join(sorted(ALLOWED_EFFECTS))}）")


class Storyboard(BaseModel):
    """s2 产物，唯一事实源；s5 回填音频时间轴后驱动 s6 合成。"""
    title: str
    hashtags: list[str] = Field(default_factory=list)
    scenes: list[Scene]
    meta: dict[str, Any] = Field(default_factory=dict)


class StageStatus(str, Enum):
    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class TaskState(BaseModel):
    """断点续跑状态：记录每阶段状态与产物路径。"""
    task_id: str
    profile: str
    stages: dict[str, StageStatus] = Field(default_factory=dict)
    artifacts: dict[str, str] = Field(default_factory=dict)
    error: Optional[str] = None

    def save(self, task_dir: Path) -> None:
        (task_dir / "task_state.json").write_text(
            self.model_dump_json(indent=2), encoding="utf-8"
        )

    @classmethod
    def load(cls, task_dir: Path) -> "TaskState":
        return cls.model_validate_json((task_dir / "task_state.json").read_text(encoding="utf-8"))
