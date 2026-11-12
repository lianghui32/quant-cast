import React, {useEffect, useState} from 'react';
import katex from 'katex';
import 'katex/dist/katex.min.css';
import {AbsoluteFill, continueRender, delayRender, Easing, Img, OffthreadVideo, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import {Lottie} from '@remotion/lottie';
import type {LottieAnimationData} from '@remotion/lottie';
import {PrismLight as SyntaxHighlighter} from 'react-syntax-highlighter';
import javascript from 'react-syntax-highlighter/dist/esm/languages/prism/javascript';
import python from 'react-syntax-highlighter/dist/esm/languages/prism/python';
import typescript from 'react-syntax-highlighter/dist/esm/languages/prism/typescript';
import {MONO_STACK, type Theme} from './theme';
import type {Scene} from './types';

SyntaxHighlighter.registerLanguage('python', python);
SyntaxHighlighter.registerLanguage('javascript', javascript);
SyntaxHighlighter.registerLanguage('typescript', typescript);

const MARGIN = 80;

const Fade: React.FC<{children: React.ReactNode}> = ({children}) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(frame, [0, 10], [0, 1], {
    extrapolateRight: 'clamp',
  });
  return <div style={{opacity}}>{children}</div>;
};

// 与 FFmpeg xfade 语义对齐的入场动效：叠化族沿用卡片自带 Fade（不重复包装），
// 其余转场按接缝语义做位移/缩放/揭示，未知类型回退 fade。
const FADE_FAMILY = new Set(['fade', 'dissolve', 'fadeblack', 'fadewhite']);

// 逐场景滤镜（与 schemas.FILTER_PRESETS 的 css 键一一对应；LUT 仅 ffmpeg_card 支持）
const FILTER_CSS: Record<string, string> = {
  grayscale: 'saturate(0)',
  sepia: 'sepia(1)',
  invert: 'invert(1)',
  warm: 'sepia(0.25) saturate(1.15)',
  cool: 'saturate(1.05) hue-rotate(15deg)',
  fade: 'saturate(0.65) contrast(0.9)',
};

const POS_CSS: Record<string, React.CSSProperties> = {
  'top-left': {top: 40, left: 40},
  'top-center': {top: 40, left: '50%', transform: 'translateX(-50%)'},
  'top-right': {top: 40, right: 40},
  'center-left': {top: '50%', left: 40, transform: 'translateY(-50%)'},
  center: {top: '50%', left: '50%', transform: 'translate(-50%, -50%)'},
  'center-right': {top: '50%', right: 40, transform: 'translateY(-50%)'},
  'bottom-left': {bottom: 40, left: 40},
  'bottom-center': {bottom: 40, left: '50%', transform: 'translateX(-50%)'},
  'bottom-right': {bottom: 40, right: 40},
};

// 场景贴纸/动效叠加：image 双渲染器支持，lottie 仅 Remotion（素材缺失静默跳过）
const Overlay: React.FC<{scene: Scene}> = ({scene}) => {
  const o = scene.visual?.overlay;
  if (!o?.path) {
    return null;
  }
  const style: React.CSSProperties = {
    position: 'absolute',
    ...(POS_CSS[o.position ?? 'bottom-right'] ?? POS_CSS['bottom-right']),
    transform: `${(POS_CSS[o.position ?? 'bottom-right'] ?? {}).transform ?? ''} scale(${o.scale ?? 1})`,
    opacity: o.opacity ?? 1,
  };
  if (o.type === 'lottie') {
    return <LottieFromPath path={o.path} style={style} />;
  }
  return <Img src={staticFile(o.path)} style={style} />;
};

const LottieFromPath: React.FC<{path: string; style: React.CSSProperties}> = ({
  path,
  style,
}) => {
  const [data, setData] = useState<LottieAnimationData | null>(null);
  const [handle] = useState(() => delayRender(`lottie-${path}`));
  useEffect(() => {
    fetch(staticFile(path))
      .then((r) => r.json())
      .then((d) => {
        setData(d as LottieAnimationData);
        continueRender(handle);
      })
      .catch(() => continueRender(handle));
  }, [path, handle]);
  if (!data) {
    return null;
  }
  return <Lottie animationData={data} style={style} loop />;
};

// 动效模板（Remotion 专属）：card_flip 翻转入场 / pop_in 气泡弹出 / number_roll 数字滚动
const EffectWrap: React.FC<{effect?: string; children: React.ReactNode}> = ({
  effect,
  children,
}) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  if (effect === 'card_flip') {
    const p = interpolate(frame, [0, 14], [0, 1], {
      extrapolateRight: 'clamp',
      easing: Easing.out(Easing.cubic),
    });
    return (
      <AbsoluteFill style={{perspective: 1200}}>
        <AbsoluteFill
          style={{transform: `rotateY(${(1 - p) * 90}deg)`, opacity: p}}
        >
          {children}
        </AbsoluteFill>
      </AbsoluteFill>
    );
  }
  if (effect === 'pop_in') {
    const p = spring({frame, fps, config: {damping: 9, stiffness: 160}});
    return (
      <AbsoluteFill
        style={{transform: `scale(${0.6 + p * 0.4})`, opacity: Math.min(1, p * 1.6)}}
      >
        {children}
      </AbsoluteFill>
    );
  }
  return <>{children}</>;
};

// 数字滚动：解析文本中的数字段，按进度插值（保留前后缀与小数位）；
// 动画窗口自适应镜头时长（短镜头内也能滚完，不再停在中间值）
const RollingNumber: React.FC<{text: string; frames?: number}> = ({
  text,
  frames = 90,
}) => {
  const frame = useCurrentFrame();
  const raw = String(text ?? '');
  const m = raw.match(/^(\D*)(-?[0-9][0-9,]*(?:\.[0-9]+)?)(.*)$/);
  if (!m) {
    return <span>{raw}</span>;
  }
  const [, pre, numStr, post] = m;
  const target = parseFloat(numStr.replace(/,/g, ''));
  const decimals = (numStr.split('.')[1] || '').length;
  const windowEnd = Math.max(6, Math.min(26, frames - 2));
  const p = interpolate(frame, [4, windowEnd], [0, 1], {
    extrapolateRight: 'clamp',
    easing: Easing.out(Easing.cubic),
  });
  const cur = (target * p).toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  return (
    <span>
      {pre}
      {cur}
      {post}
    </span>
  );
};

function StatCard({scene, theme}: {scene: Scene; theme: Theme}) {
  const v = scene.visual ?? {};
  const {fps} = useVideoConfig();
  const frames = Math.max(2, Math.round((scene.audio_duration ?? scene.duration_hint ?? 4) * fps));
  return (
    <Center>
      <Fade>
        <div style={{textAlign: 'center'}}>
          {(v.stats ?? []).map((st, i) => (
            <div key={i} style={{margin: '18px 0'}}>
              <div
                style={{
                  fontSize: 120,
                  fontWeight: 800,
                  color: theme.accent,
                  lineHeight: 1.1,
                }}
              >
                {scene.effect === 'number_roll' ? (
                  <RollingNumber text={st.value ?? ''} frames={frames} />
                ) : (
                  String(st.value ?? '')
                )}
              </div>
              <div style={{fontSize: 44, color: theme.text}}>{String(st.label ?? '')}</div>
            </div>
          ))}
        </div>
      </Fade>
    </Center>
  );
}

const FilterWrap: React.FC<{filter?: string; children: React.ReactNode}> = ({
  filter,
  children,
}) => {
  const css = filter ? FILTER_CSS[filter] : undefined;
  if (!css) {
    return <>{children}</>;
  }
  return <AbsoluteFill style={{filter: css}}>{children}</AbsoluteFill>;
};

const TransitionEnter: React.FC<{transition?: string; children: React.ReactNode}> = ({
  transition,
  children,
}) => {
  const frame = useCurrentFrame();
  const name =
    !transition || transition === 'auto' || FADE_FAMILY.has(transition)
      ? 'fade'
      : transition;
  if (name === 'fade') {
    return <>{children}</>;
  }
  const p = interpolate(frame, [0, 12], [0, 1], {
    extrapolateRight: 'clamp',
    easing: Easing.out(Easing.cubic),
  });
  const style: React.CSSProperties = {};
  switch (name) {
    case 'zoomin':
    case 'circlecrop':
      style.transform = `scale(${0.86 + 0.14 * p})`;
      break;
    case 'slideup':
      style.transform = `translateY(${(1 - p) * 18}%)`;
      break;
    case 'slidedown':
      style.transform = `translateY(${-(1 - p) * 18}%)`;
      break;
    case 'slideleft': // 新镜自右向左滑入
      style.transform = `translateX(${(1 - p) * 30}%)`;
      break;
    case 'slideright':
      style.transform = `translateX(${-(1 - p) * 30}%)`;
      break;
    case 'wipeleft':
      style.clipPath = `inset(0 0 0 ${(1 - p) * 100}%)`; // 从右缘向左揭示
      break;
    case 'wiperight':
      style.clipPath = `inset(0 ${(1 - p) * 100}% 0 0)`;
      break;
    case 'wipeup':
      style.clipPath = `inset(${(1 - p) * 100}% 0 0 0)`;
      break;
    case 'wipedown':
      style.clipPath = `inset(0 0 ${(1 - p) * 100}% 0)`;
      break;
    case 'circleopen':
      style.clipPath = `circle(${p * 150}% at 50% 50%)`;
      break;
    case 'horzopen':
      style.clipPath = `inset(0 ${(1 - p) * 50}% 0 ${(1 - p) * 50}%)`;
      break;
    case 'vertopen':
      style.clipPath = `inset(${(1 - p) * 50}% 0 ${(1 - p) * 50}% 0)`;
      break;
    default:
      style.opacity = p;
  }
  return <AbsoluteFill style={style}>{children}</AbsoluteFill>;
};

const Center: React.FC<{children: React.ReactNode; top?: string}> = ({children, top}) => (
  <AbsoluteFill style={{justifyContent: 'center', alignItems: 'center', padding: MARGIN, top}}>
    {children}
  </AbsoluteFill>
);

function HookCard({text, theme}: {text: string; theme: Theme}) {
  const frame = useCurrentFrame();
  const scale = interpolate(frame, [0, 12], [0.85, 1], {extrapolateRight: 'clamp'});
  return (
    <Center>
      <div style={{transform: `scale(${scale})`, textAlign: 'center'}}>
        <div style={{fontSize: 72, fontWeight: 800, color: theme.accent, lineHeight: 1.3}}>
          {text}
        </div>
        <div style={{width: 120, height: 8, background: theme.primary, margin: '40px auto 0'}} />
      </div>
    </Center>
  );
}

function TextCard({heading, body, theme}: {heading?: string; body?: string; theme: Theme}) {
  return (
    <Center>
      <Fade>
        <div style={{maxWidth: 900}}>
          {heading ? (
            <>
              <div style={{fontSize: 60, fontWeight: 700, color: theme.primary}}>{heading}</div>
              <div style={{width: 100, height: 8, background: theme.accent, margin: '20px 0 40px'}} />
            </>
          ) : null}
          <div style={{fontSize: 44, color: theme.text, lineHeight: 1.6}}>{body}</div>
        </div>
      </Fade>
    </Center>
  );
}

function FormulaCard({latex, theme}: {latex: string; theme: Theme}) {
  const html = katex.renderToString(latex ?? '', {throwOnError: false, displayMode: true});
  return (
    <Center>
      <Fade>
        <div
          style={{
            background: theme.panel,
            borderRadius: 30,
            padding: '70px 60px',
            color: theme.accent,
            fontSize: 56,
            maxWidth: 920,
            overflow: 'hidden',
          }}
          dangerouslySetInnerHTML={{__html: html}}
        />
      </Fade>
    </Center>
  );
}

function CodeCard({scene, theme}: {scene: Scene; theme: Theme}) {
  const v = scene.visual ?? {};
  const lines = (v.code ?? '').split('\n');
  const {fps} = useVideoConfig();
  const frame = useCurrentFrame();
  const durFrames = Math.round((scene.audio_duration ?? scene.duration_hint ?? 4) * fps);
  const framesPerLine = Math.max(1, Math.floor(durFrames / Math.max(lines.length, 1)));
  const activeLine = Math.min(Math.floor(frame / framesPerLine), lines.length - 1);
  const highlight = v.highlight_lines ?? [];
  const style: Record<string, string> = {
    backgroundColor: 'transparent',
    fontFamily: MONO_STACK,
    fontSize: '34px',
    lineHeight: '1.55',
    textAlign: 'left',
    margin: '0',
  };
  return (
    <Center>
      <Fade>
        <div style={{background: theme.codeBg, borderRadius: 24, padding: '30px 40px', width: 920}}>
          <div style={{display: 'flex', gap: 12, marginBottom: 20}}>
            {['#FF5F56', '#FFBD2E', '#27C93F'].map((c) => (
              <div key={c} style={{width: 20, height: 20, borderRadius: 10, background: c}} />
            ))}
            <span style={{marginLeft: 'auto', color: theme.subtext, fontSize: 24}}>
              {v.language ?? 'python'}
            </span>
          </div>
          <SyntaxHighlighter
            language={v.language ?? 'python'}
            style={{}}
            customStyle={style}
            wrapLongLines
            showLineNumbers
            lineNumberStyle={{color: theme.subtext, minWidth: '2.2em', fontSize: '30px'}}
            lineProps={(n: number) => ({
              style: {
                display: 'block',
                backgroundColor:
                  n === activeLine + 1 && highlight.includes(n) ? theme.codeHighlight : undefined,
              },
            })}
          >
            {v.code ?? ''}
          </SyntaxHighlighter>
        </div>
      </Fade>
    </Center>
  );
}

function SummaryCard({points, theme}: {points: string[]; theme: Theme}) {
  return (
    <Center>
      <Fade>
        <div style={{fontSize: 60, fontWeight: 700, color: theme.primary, marginBottom: 40}}>
          要点回顾
        </div>
        {(points ?? []).map((p, i) => (
          <div key={i} style={{fontSize: 42, color: theme.text, margin: '16px 0'}}>
            <span style={{color: theme.accent}}>▍</span> {p}
          </div>
        ))}
      </Fade>
    </Center>
  );
}

function DisclaimerCard({text, theme}: {text?: string; theme: Theme}) {
  return (
    <Center>
      <Fade>
        <div style={{fontSize: 30, color: theme.warning ?? theme.subtext, textAlign: 'center', lineHeight: 1.6}}>
          {text}
        </div>
      </Fade>
    </Center>
  );
}

function ProductShowcaseCard({scene, theme}: {scene: Scene; theme: Theme}) {
  const v = scene.visual ?? {};
  return (
    <Center>
      <Fade>
        <div style={{fontSize: 60, fontWeight: 700, color: theme.primary, marginBottom: 30}}>
          {v.product_name}
        </div>
        <div style={{width: 100, height: 8, background: theme.accent, marginBottom: 40}} />
        {v.image_path ? (
          <Img
            src={staticFile(v.image_path)}
            style={{maxWidth: 760, maxHeight: 520, objectFit: 'contain', marginBottom: 30}}
          />
        ) : null}
        {(v.points ?? []).map((p, i) => (
          <div key={i} style={{fontSize: 42, color: theme.text, margin: '14px 0'}}>
            <span style={{color: theme.primary}}>√</span> {p}
          </div>
        ))}
      </Fade>
    </Center>
  );
}

function PriceTagCard({scene, theme, effect}: {scene: Scene; theme: Theme; effect?: string}) {
  const v = scene.visual ?? {};
  const {fps} = useVideoConfig();
  const frame = useCurrentFrame();
  const scale = interpolate(frame, [0, 10], [0.6, 1], {extrapolateRight: 'clamp'});
  return (
    <Center>
      <div style={{textAlign: 'center', transform: `scale(${scale})`}}>
        <div style={{fontSize: 40, color: theme.primary}}>{v.text ?? '限时优惠'}</div>
        <div
          style={{
            fontSize: 150,
            fontWeight: 800,
            color: theme.accent,
            lineHeight: 1.2,
          }}
        >
          {effect === 'number_roll' ? (
            <RollingNumber
              text={String(v.price ?? '')}
              frames={Math.round((scene.audio_duration ?? 4) * fps)}
            />
          ) : (
            String(v.price ?? '')
          )}
        </div>
        {v.original_price ? (
          <div
            style={{
              fontSize: 44,
              color: theme.subtext,
              textDecoration: 'line-through',
              marginTop: 8,
            }}
          >
            {v.original_price}
          </div>
        ) : null}
        <div style={{fontSize: 28, color: theme.subtext, marginTop: 20}}>今日到手价 · 数量有限</div>
      </div>
    </Center>
  );
}

function CtaCard({text, theme}: {text?: string; theme: Theme}) {
  return (
    <Center>
      <Fade>
        <div
          style={{
            background: theme.primary,
            color: '#fff',
            borderRadius: 36,
            padding: '50px 70px',
            fontSize: 60,
            fontWeight: 700,
          }}
        >
          {text ?? '点击左下角小黄车'}
        </div>
      </Fade>
    </Center>
  );
}

function IllustrationCard({scene, theme}: {scene: Scene; theme: Theme}) {
  const v = scene.visual ?? {};
  return (
    <Center>
      <Fade>
        {v.video_path ? (
          <OffthreadVideo
            src={staticFile(v.video_path)}
            muted
            style={{maxWidth: 900, maxHeight: 1200, objectFit: 'contain'}}
          />
        ) : v.image_path ? (
          <Img
            src={staticFile(v.image_path)}
            style={{maxWidth: 900, maxHeight: 1200, objectFit: 'contain'}}
          />
        ) : (
          <div
            style={{
              background: theme.panel,
              borderRadius: 30,
              padding: '60px 50px',
              maxWidth: 900,
              textAlign: 'center',
            }}
          >
            <div style={{fontSize: 34, color: theme.subtext, marginBottom: 20}}>AI 配图</div>
            <div style={{fontSize: 46, color: theme.text, lineHeight: 1.5}}>{v.prompt ?? v.text}</div>
          </div>
        )}
      </Fade>
    </Center>
  );
}

function AvatarCard({scene}: {scene: Scene}) {
  const v = scene.visual ?? {};
  if (!v.avatar_video_path) {
    return null;
  }
  return (
    <AbsoluteFill>
      <OffthreadVideo
        src={staticFile(v.avatar_video_path)}
        muted
        style={{width: '100%', height: '100%', objectFit: 'cover'}}
      />
    </AbsoluteFill>
  );
}

export const SceneItem: React.FC<{scene: Scene; theme: Theme}> = ({scene, theme}) => {
  const v = scene.visual ?? {};
  const body = (() => {
    switch (scene.type) {
      case 'hook_text':
        return <HookCard text={v.text ?? ''} theme={theme} />;
      case 'text_card':
        return <TextCard heading={v.heading} body={v.body} theme={theme} />;
      case 'formula':
        return <FormulaCard latex={v.latex ?? ''} theme={theme} />;
      case 'code':
        return <CodeCard scene={scene} theme={theme} />;
      case 'summary':
        return <SummaryCard points={v.points ?? []} theme={theme} />;
      case 'disclaimer':
        return <DisclaimerCard text={v.text} theme={theme} />;
      case 'product_showcase':
        return <ProductShowcaseCard scene={scene} theme={theme} />;
      case 'price_tag':
        return <PriceTagCard scene={scene} theme={theme} effect={scene.effect} />;
      case 'cta_end':
        return <CtaCard text={v.text} theme={theme} />;
      case 'illustration':
        return <IllustrationCard scene={scene} theme={theme} />;
      case 'stat_card':
        return <StatCard scene={scene} theme={theme} />;
      case 'avatar_talking':
        return v.avatar_video_path ? (
          <AvatarCard scene={scene} />
        ) : (
          <DisclaimerCard text={scene.narration} theme={theme} />
        );
      default:
        return <DisclaimerCard text={v.text ?? scene.narration} theme={theme} />;
    }
  })();
  return (
    <FilterWrap filter={scene.filter}>
      <EffectWrap effect={scene.effect}>
        <TransitionEnter transition={scene.transition}>{body}</TransitionEnter>
      </EffectWrap>
      <Overlay scene={scene} />
    </FilterWrap>
  );
};
