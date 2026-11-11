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
}

export interface Storyboard {
  title?: string;
  hashtags?: string[];
  scenes: Scene[];
  meta?: Record<string, unknown>;
}
