import React, { useRef } from 'react';
import { useAudio } from '../../contexts/AudioContext';

// ズーム中に、曲全体のうちどこを表示しているかを示し、ドラッグで表示範囲を動かすバー。
// つまみの幅が表示している範囲、白い線が再生位置を表す。
// つまみを押してドラッグすると、押した所をつかんだまま動く。バーの空いているところを押すと、そこが真ん中に来て、そのままドラッグできる。
// （2026-12-06: 前はつまみ以外を押してドラッグしてもついてこず、再生中は再生位置に合わせて表示範囲を戻す処理とぶつかってガタついた）
const ZoomScrollbar: React.FC = () => {
  const { state, setViewStart, setScrollDragging } = useAudio();
  const { zoom, viewStart, currentTime, duration } = state;
  const barRef = useRef<HTMLDivElement>(null);
  // ドラッグ中: 押した所が、つまみの左端からどれだけ右か（曲全体に対する割合）
  const grabRef = useRef<number | null>(null);

  if (zoom === 1) return null;

  const viewWidth = 1 / zoom;
  const playhead = duration > 0 ? currentTime / duration : 0;

  const getRatio = (clientX: number) => {
    const rect = barRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0) return 0;
    return (clientX - rect.left) / rect.width;
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const ratio = getRatio(event.clientX);
    const onThumb = ratio >= viewStart && ratio <= viewStart + viewWidth;
    // つまみの上ならつかんだ所を保ち、空いている所なら押した所を真ん中にする
    grabRef.current = onThumb ? ratio - viewStart : viewWidth / 2;
    if (!onThumb) setViewStart(ratio - viewWidth / 2);
    event.currentTarget.setPointerCapture(event.pointerId);
    setScrollDragging(true);
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (grabRef.current === null) return;
    setViewStart(getRatio(event.clientX) - grabRef.current);
  };

  const handlePointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    if (grabRef.current === null) return;
    grabRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    setScrollDragging(false);
  };

  return (
    <div className="mt-3 ml-[120px] md:ml-[200px]">
      <div
        ref={barRef}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onLostPointerCapture={handlePointerUp}
        className="relative h-[14px] rounded-full bg-white/10 cursor-pointer touch-none select-none"
        aria-label="表示範囲"
      >
        <div
          className="absolute top-0 h-full rounded-full bg-white/35 cursor-grab active:cursor-grabbing md:hover:bg-white/45"
          style={{ left: `${viewStart * 100}%`, width: `${viewWidth * 100}%` }}
        />
        <div
          className="absolute top-[-3px] h-[20px] w-[2px] bg-white pointer-events-none"
          style={{ left: `${playhead * 100}%` }}
        />
      </div>
    </div>
  );
};

export default ZoomScrollbar;
