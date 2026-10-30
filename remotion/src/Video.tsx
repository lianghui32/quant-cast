import React from 'react';
import {AbsoluteFill, Series, useVideoConfig} from 'remotion';
import {SceneItem} from './SceneItem';
import {BRIGHT, DARK, FONT_STACK, type Theme} from './theme';
import type {Scene, Storyboard} from './types';

const ECOM_TYPES = new Set(['product_showcase', 'price_tag', 'cta_end']);

function pickTheme(storyboard: Storyboard): Theme {
  return storyboard.scenes?.some((s) => ECOM_TYPES.has(s.type)) ? BRIGHT : DARK;
}

function framesFor(scene: Scene, fps: number): number {
  const d = scene.audio_duration ?? scene.duration_hint ?? 4;
  return Math.max(1, Math.round(d * fps));
}

export const Video: React.FC<Storyboard> = (props) => {
  const {fps} = useVideoConfig();
  const theme = pickTheme(props);
  const scenes = props.scenes ?? [];

  return (
    <AbsoluteFill style={{backgroundColor: theme.background, fontFamily: FONT_STACK}}>
      <Series>
        {scenes.map((scene) => (
          <Series.Sequence key={scene.id} durationInFrames={framesFor(scene, fps)}>
            <SceneItem scene={scene} theme={theme} />
          </Series.Sequence>
        ))}
      </Series>
    </AbsoluteFill>
  );
};
