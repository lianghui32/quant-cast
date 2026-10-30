import React from 'react';
import {Composition} from 'remotion';
import {Video} from './Video';
import type {Storyboard} from './types';

const DEFAULT_FPS = 30;
const DEFAULT_WIDTH = 1080;
const DEFAULT_HEIGHT = 1920;

function durationInFramesFromProps(props: Storyboard, fps: number): number {
  const total = (props.scenes ?? []).reduce((acc, s) => {
    const d = s.audio_duration ?? s.duration_hint ?? 4;
    return acc + d;
  }, 0);
  return Math.max(1, Math.ceil(total * fps));
}

interface VideoMeta {
  width: number;
  height: number;
  fps: number;
}

/**
 * 从 props.meta 读取分辨率 / 帧率（Python 端 s6_compose 注入）；
 * 未提供时回退到 1080x1920 @ 30fps。
 */
function readVideoMeta(props: Storyboard): VideoMeta {
  const meta = (props.meta ?? {}) as Record<string, unknown>;
  const num = (v: unknown, fallback: number): number =>
    typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : fallback;
  return {
    width: num(meta.width, DEFAULT_WIDTH),
    height: num(meta.height, DEFAULT_HEIGHT),
    fps: num(meta.fps, DEFAULT_FPS),
  };
}

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="QuantCast"
      component={Video as unknown as React.FC}
      durationInFrames={durationInFramesFromProps({scenes: []}, DEFAULT_FPS)}
      fps={DEFAULT_FPS}
      width={DEFAULT_WIDTH}
      height={DEFAULT_HEIGHT}
      calculateMetadata={({props}) => {
        const storyboard = props as unknown as Storyboard;
        const {width, height, fps} = readVideoMeta(storyboard);
        return {
          durationInFrames: durationInFramesFromProps(storyboard, fps),
          fps,
          width,
          height,
        };
      }}
    />
  );
};
