import { useRef } from 'react';
import { useAudio } from '../contexts/AudioContext';

// ズーム中に再生位置（縦棒）をドラッグしていて、波形の左右の端（または外）まで来たら、その方向へ表示範囲を動かし続ける。
// 縦棒そのもののドラッグ（App）と、波形を押してのドラッグ（WaveformDisplay）の両方で使う。
// 端に深く入るほど速く動かす。表示範囲を動かしている間も、指の下の位置を再生位置として知らせ続ける。

const EDGE_RATIO = 0.05; // 波形の幅のうち、左右それぞれこの割合の所に入ったら動かし始める
const MAX_PAN_PER_FRAME = 0.015; // 1 フレームで動かす量の上限（表示している幅に対する割合。1 秒でおよそ表示幅 0.9 個分）

type Rect = { left: number; width: number };

interface Drag {
  getRect: () => Rect | null;
  clientX: number;
  onMove: (progress: number) => void;
}

export const useDragAutoPan = () => {
  const { state, panView } = useAudio();
  // 表示範囲が動くと再描画のたびに最新の値に入れ替わる。フレームごとの処理はここから読む
  const viewRef = useRef({ viewStart: state.viewStart, zoom: state.zoom });
  viewRef.current = { viewStart: state.viewStart, zoom: state.zoom };
  const dragRef = useRef<Drag | null>(null);
  const frameRef = useRef<number | null>(null);

  // 端の中で、まだその方向へ表示範囲を動かせるときの速さ（−1〜1。0 なら動かさない）
  const panSpeed = (ratio: number) => {
    const { viewStart, zoom } = viewRef.current;
    if (zoom <= 1) return 0;
    if (ratio < EDGE_RATIO && viewStart > 0) return -Math.min(1, (EDGE_RATIO - ratio) / EDGE_RATIO);
    if (ratio > 1 - EDGE_RATIO && viewStart < 1 - 1 / zoom) return Math.min(1, (ratio - (1 - EDGE_RATIO)) / EDGE_RATIO);
    return 0;
  };

  // 画面上の横位置を、曲全体の中の位置（0〜1）に直す。
  // 表示範囲を動かしている間は、縦棒を表示範囲の一番端に置く（指が端から少し内側にあっても、端まで行ったように見せる）
  const progressAt = (drag: Drag): number | null => {
    const rect = drag.getRect();
    if (!rect || rect.width <= 0) return null;
    const raw = (drag.clientX - rect.left) / rect.width;
    const speed = panSpeed(raw);
    const ratio = speed < 0 ? 0 : speed > 0 ? 1 : Math.max(0, Math.min(1, raw));
    const { viewStart, zoom } = viewRef.current;
    return Math.max(0, Math.min(1, viewStart + ratio / zoom));
  };

  const tick = () => {
    const drag = dragRef.current;
    if (!drag) return;
    const rect = drag.getRect();
    if (rect && rect.width > 0) {
      const speed = panSpeed((drag.clientX - rect.left) / rect.width);
      if (speed !== 0) {
        const delta = speed * MAX_PAN_PER_FRAME;
        panView(delta);
        // 表示範囲が画面に反映されるのを待たずに、動かしたあとの範囲で縦棒の位置を出す（待つと縦棒が 1〜2 フレーム分内側に取り残される）
        const { viewStart, zoom } = viewRef.current;
        viewRef.current = { zoom, viewStart: Math.max(0, Math.min(1 - 1 / zoom, viewStart + delta / zoom)) };
      }
    }
    const progress = progressAt(drag);
    if (progress !== null) drag.onMove(progress);
    frameRef.current = requestAnimationFrame(tick);
  };

  const start = (getRect: () => Rect | null, clientX: number, onMove: (progress: number) => void) => {
    if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
    dragRef.current = { getRect, clientX, onMove };
    const progress = progressAt(dragRef.current);
    if (progress !== null) onMove(progress);
    frameRef.current = requestAnimationFrame(tick);
  };

  const move = (clientX: number) => {
    const drag = dragRef.current;
    if (!drag) return;
    drag.clientX = clientX;
    const progress = progressAt(drag);
    if (progress !== null) drag.onMove(progress);
  };

  // ドラッグを終える。最後の位置（曲全体の中の 0〜1）を返す
  const stop = (clientX?: number): number | null => {
    const drag = dragRef.current;
    if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
    frameRef.current = null;
    dragRef.current = null;
    if (!drag) return null;
    if (clientX !== undefined) drag.clientX = clientX;
    return progressAt(drag);
  };

  return { start, move, stop };
};
