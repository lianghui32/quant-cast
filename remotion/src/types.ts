export interface SceneVisual {
  text?: string;
  heading?: string;
  body?: string;
  latex?: string;
  code?: string;
  language?: string;
  highlight_lines?: number[];
  points?: string[];
  product_name?: string;
  price?: string;
  original_price?: string;
  image_path?: string;
  prompt?: string;
  avatar_video_path?: string;
  video_path?: string; // 图生视频镜头（存在时 illustration 优先用视频）
  stats?: {value?: string; label?: string}[];
  overlay?: {
    type?: 'image' | 'lottie';
    path?: string;
    position?: string;
    scale?: number;
    opacity?: number;
    margin?: number;
  };
}

export interface Scene {
  id: number;
  type: string;
  narration?: string;
  visual?: SceneVisual;
  duration_hint?: number;
  audio_duration?: number;
  start?: number;
  end?: number;
  transition?: string; // 进入本镜的转场（与 FFmpeg xfade 语义对齐）；"auto"/缺省 = fade
  filter?: string;     // 逐场景滤镜预置名；LUT 仅 ffmpeg_card 支持，Remotion 回退无滤镜
  effect?: string; // 动效模板（Remotion 专属）：card_flip | pop_in | number_roll
}

export interface Storyboard {
  title?: string;
  hashtags?: string[];
  scenes: Scene[];
  meta?: Record<string, unknown>;
}
