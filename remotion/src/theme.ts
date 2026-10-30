export interface Theme {
  background: string;
  panel: string;
  primary: string;
  accent: string;
  warning: string;
  text: string;
  subtext: string;
  codeBg: string;
  codeHighlight: string;
}

// 配色依据《docs/短视频字幕配色调研.md》：深色底关键词高亮用亮黄（8.5:1 AAA，留存 +23%）
export const DARK: Theme = {
  background: '#0E1420',
  panel: '#1A2333',
  primary: '#4DA3FF',
  accent: '#FFEB3B',
  warning: '#FF6B6B',
  text: '#E8EEF7',
  subtext: '#9AA7BC',
  codeBg: '#101826',
  codeHighlight: '#23344F',
};

// 亮底禁用黄字（黄配白底 1.07:1 不可读），价格/促销大字用红字
export const BRIGHT: Theme = {
  background: '#FFF6EC',
  panel: '#FFFFFF',
  primary: '#E04E20',
  accent: '#C62828',
  warning: '#B71C1C',
  text: '#2B2B2B',
  subtext: '#6B6B6B',
  codeBg: '#FFFFFF',
  codeHighlight: '#FFF0D9',
};

export const FONT_STACK =
  '"Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif';
export const MONO_STACK = 'Consolas, "Courier New", monospace';
