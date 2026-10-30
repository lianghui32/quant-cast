import React from 'react';
import katex from 'katex';
import 'katex/dist/katex.min.css';
import {AbsoluteFill, Img, OffthreadVideo, interpolate, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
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

function PriceTagCard({scene, theme}: {scene: Scene; theme: Theme}) {
  const v = scene.visual ?? {};
  const frame = useCurrentFrame();
  const scale = interpolate(frame, [0, 10], [0.6, 1], {extrapolateRight: 'clamp'});
  return (
    <Center>
      <div style={{textAlign: 'center', transform: `scale(${scale})`}}>
        <div style={{fontSize: 40, color: theme.primary}}>{v.text ?? '限时优惠'}</div>
        <div style={{fontSize: 150, fontWeight: 800, color: theme.accent, lineHeight: 1.2}}>
          {v.price}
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
        {v.image_path ? (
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
      return <PriceTagCard scene={scene} theme={theme} />;
    case 'cta_end':
      return <CtaCard text={v.text} theme={theme} />;
    case 'illustration':
      return <IllustrationCard scene={scene} theme={theme} />;
    case 'avatar_talking':
      return v.avatar_video_path ? (
        <AvatarCard scene={scene} />
      ) : (
        <DisclaimerCard text={scene.narration} theme={theme} />
      );
    default:
      return <DisclaimerCard text={v.text ?? scene.narration} theme={theme} />;
  }
};
