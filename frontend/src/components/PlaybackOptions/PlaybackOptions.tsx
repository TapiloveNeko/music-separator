import React, { useEffect, useRef } from 'react';
import {
  useAudio,
  PLAYBACK_RATES,
  MIN_PLAYBACK_RATE,
  MAX_PLAYBACK_RATE,
  MIN_ZOOM,
  MAX_ZOOM,
} from '../../contexts/AudioContext';

const sliderClassName = `h-[4px] rounded-[2px] bg-white/20 outline-none appearance-none cursor-pointer
  [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:w-[14px] [&::-webkit-slider-thumb]:h-[14px] [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:bg-white [&::-webkit-slider-thumb]:cursor-pointer
  [&::-moz-range-thumb]:w-[14px] [&::-moz-range-thumb]:h-[14px] [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:bg-white [&::-moz-range-thumb]:border-none [&::-moz-range-thumb]:cursor-pointer`;

const roundButtonClassName =
  'w-[32px] h-[32px] shrink-0 rounded-full border border-white/20 bg-white/5 text-[1.8rem] leading-none text-white cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed md:hover:bg-white/15';

// ズームのスライダーは倍率の対数（log2）で動かす。1→2倍と8→16倍が同じ幅になり、どの倍率でも同じ感覚で滑らかに変えられる
const ZOOM_SLIDER_STEPS = 400;
const zoomToSlider = (zoom: number) =>
  Math.round((Math.log2(zoom / MIN_ZOOM) / Math.log2(MAX_ZOOM / MIN_ZOOM)) * ZOOM_SLIDER_STEPS);
const sliderToZoom = (value: number) => MIN_ZOOM * Math.pow(MAX_ZOOM / MIN_ZOOM, value / ZOOM_SLIDER_STEPS);

// −／＋ ボタンで倍率を何倍にするか、とそのアニメーションの長さ
const ZOOM_BUTTON_FACTOR = 2;
const ZOOM_ANIMATION_MS = 250;

// 再生速度とズームの操作。波形と再生ボタンの間に置く
const PlaybackOptions: React.FC = () => {
  const { state, setPlaybackRate, setZoom } = useAudio();
  const { playbackRate, zoom } = state;
  const zoomAnimationRef = useRef<number | null>(null);

  const cancelZoomAnimation = () => {
    if (zoomAnimationRef.current !== null) {
      cancelAnimationFrame(zoomAnimationRef.current);
      zoomAnimationRef.current = null;
    }
  };

  useEffect(() => cancelZoomAnimation, []);

  // −／＋ ボタン：一気に切り替えず、短いアニメーションで滑らかに目標の倍率まで変える
  const animateZoomTo = (target: number) => {
    cancelZoomAnimation();
    const from = zoom;
    const to = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, target));
    const startTime = performance.now();
    const step = (now: number) => {
      const t = Math.min(1, (now - startTime) / ZOOM_ANIMATION_MS);
      const eased = 1 - Math.pow(1 - t, 3);
      setZoom(from * Math.pow(to / from, eased));
      zoomAnimationRef.current = t < 1 ? requestAnimationFrame(step) : null;
    };
    zoomAnimationRef.current = requestAnimationFrame(step);
  };

  return (
    <div className="mt-6 md:mt-10 flex flex-col lg:flex-row lg:items-start lg:justify-between gap-6 lg:gap-12">
      {/* 再生速度: バーの横幅を、下の速度のボタンの列の横幅にそろえる（2 列目の幅はボタンの列で決まり、バーはその幅いっぱいに広がる） */}
      <div
        className="grid items-center gap-x-3 md:gap-x-4 gap-y-3 justify-start min-w-0"
        style={{ gridTemplateColumns: 'auto minmax(0, max-content)' }}
      >
        <span className="w-[64px] md:w-[72px] text-[1.4rem] md:text-[1.5rem] text-white/80 whitespace-nowrap">再生速度</span>
        <input
          type="range"
          min={MIN_PLAYBACK_RATE}
          max={MAX_PLAYBACK_RATE}
          step={0.05}
          value={playbackRate}
          onChange={event => setPlaybackRate(Number(event.target.value))}
          className={`w-full min-w-0 ${sliderClassName}`}
          aria-label="再生速度"
        />
        <span className="text-[1.4rem] md:text-[1.5rem] font-mono text-white">{playbackRate.toFixed(2)}x</span>
        <div className="flex flex-wrap gap-2">
          {PLAYBACK_RATES.map(rate => {
            const isSelected = Math.abs(rate - playbackRate) < 0.001;
            return (
              <button
                key={rate}
                onClick={() => setPlaybackRate(rate)}
                aria-pressed={isSelected}
                className={`min-w-[52px] rounded-[8px] border px-3 py-2 text-[1.3rem] md:text-[1.4rem] font-mono text-white cursor-pointer transition-colors duration-200 ${
                  isSelected ? 'bg-secondary border-secondary' : 'bg-white/5 border-white/15 md:hover:bg-white/15'
                }`}
              >
                {rate}x
              </button>
            );
          })}
        </div>
      </div>

      <div className="flex flex-col gap-2 lg:w-[360px] shrink-0">
        <div className="flex items-center gap-3 md:gap-4">
          <span className="w-[64px] md:w-[72px] shrink-0 text-[1.4rem] md:text-[1.5rem] text-white/80 whitespace-nowrap">ズーム</span>
          <button
            onClick={() => animateZoomTo(zoom / ZOOM_BUTTON_FACTOR)}
            disabled={zoom <= MIN_ZOOM}
            className={roundButtonClassName}
            aria-label="ズームアウト"
          >
            −
          </button>
          <input
            type="range"
            min={0}
            max={ZOOM_SLIDER_STEPS}
            step={1}
            value={zoomToSlider(zoom)}
            onChange={event => {
              cancelZoomAnimation();
              setZoom(sliderToZoom(Number(event.target.value)));
            }}
            className={`flex-1 min-w-0 ${sliderClassName}`}
            aria-label="ズーム倍率"
          />
          <button
            onClick={() => animateZoomTo(zoom * ZOOM_BUTTON_FACTOR)}
            disabled={zoom >= MAX_ZOOM}
            className={roundButtonClassName}
            aria-label="ズームイン"
          >
            ＋
          </button>
          <span className="w-[56px] shrink-0 text-right text-[1.4rem] md:text-[1.5rem] font-mono text-white">
            ×{zoom.toFixed(1)}
          </span>
        </div>
      </div>
    </div>
  );
};

export default PlaybackOptions;
