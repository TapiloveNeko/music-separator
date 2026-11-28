import React, { useRef } from 'react';
import { useAudio } from '../../contexts/AudioContext';

// ズーム中に、曲全体のうちどこを表示しているかを示し、ドラッグで表示範囲を動かすバー。
// つまみの幅が表示している範囲、白い線が再生位置を表す。バーの空いているところを押すと、そこが真ん中に来る
const ZoomScrollbar: React.FC = () => {
  const { state, setViewStart } = useAudio();
  const { zoom, viewStart, currentTime, duration } = state;
  const barRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{ startX: number; startViewStart: number } | null>(null);

  if (zoom === 1) return null;

  const viewWidth = 1 / zoom;
  const playhead = duration > 0 ? currentTime / duration : 0;

  const getRatio = (clientX: number) => {
    const rect = barRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0) return 0;
    return (clientX - rect.left) / rect.width;
  };

  const handleBarPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    setViewStart(getRatio(event.clientX) - viewWidth / 2);
  };

  const handleThumbPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    dragRef.current = { startX: event.clientX, startViewStart: viewStart };
  };

  const handleThumbPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    const rect = barRef.current?.getBoundingClientRect();
    if (!drag || !rect || rect.width === 0) return;
    setViewStart(drag.startViewStart + (event.clientX - drag.startX) / rect.width);
  };

  const handleThumbPointerUp = () => {
    dragRef.current = null;
  };

  return (
    <div className="mt-3 ml-[120px] md:ml-[200px]">
      <div
        ref={barRef}
        onPointerDown={handleBarPointerDown}
        className="relative h-[14px] rounded-full bg-white/10 cursor-pointer touch-none"
        aria-label="表示範囲"
      >
        <div
          onPointerDown={handleThumbPointerDown}
          onPointerMove={handleThumbPointerMove}
          onPointerUp={handleThumbPointerUp}
          onPointerCancel={handleThumbPointerUp}
          className="absolute top-0 h-full rounded-full bg-white/35 cursor-grab active:cursor-grabbing touch-none md:hover:bg-white/45"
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
