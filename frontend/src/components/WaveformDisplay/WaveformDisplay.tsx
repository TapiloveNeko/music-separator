import React, { useEffect, useRef } from 'react';
import { AudioTrack } from '../../types';
import { useAudio } from '../../contexts/AudioContext';

interface WaveformDisplayProps {
  track: AudioTrack;
}

const WaveformDisplay: React.FC<WaveformDisplayProps> = ({ track }) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const { state } = useAudio();
  const { duration, dragPosition, isDragging, zoom, viewStart } = state;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || track.waveform.length === 0) return;

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const width = canvas.offsetWidth;
    const height = canvas.offsetHeight;
    canvas.width = width;
    canvas.height = height;

    ctx.clearRect(0, 0, width, height);

    const centerY = height / 2;
    const amplitude = height * 2.5;
    const samples = track.waveform.length;
    // ズーム中は、曲全体のうち表示範囲（viewStart 〜 viewStart + 1/zoom）の部分だけを横に引き延ばして描く
    const toX = (index: number) => (index / samples - viewStart) * zoom * width;
    const firstIndex = Math.max(0, Math.floor(viewStart * samples) - 1);
    const lastIndex = Math.min(samples - 1, Math.ceil((viewStart + 1 / zoom) * samples) + 1);
    const getAmplitude = (index: number) => track.waveform[index] * amplitude * (track.volume / 100) / 2;

    ctx.fillStyle = track.color;

    ctx.beginPath();
    ctx.moveTo(toX(firstIndex), centerY - getAmplitude(firstIndex));

    for (let i = firstIndex + 1; i <= lastIndex; i++) {
      ctx.lineTo(toX(i), centerY - getAmplitude(i));
    }

    for (let i = lastIndex; i >= firstIndex; i--) {
      ctx.lineTo(toX(i), centerY + getAmplitude(i));
    }

    ctx.closePath();
    ctx.fill();

    if (isDragging && dragPosition !== null && duration > 0) {
      const dragX = (dragPosition / duration - viewStart) * zoom * width;
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.4)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(dragX, 0);
      ctx.lineTo(dragX, height);
      ctx.stroke();
    }
  }, [track.waveform, track.color, track.volume, duration, dragPosition, isDragging, zoom, viewStart]);

  // 押してのドラッグ（再生位置の移動・端での表示範囲の移動）は App が扱う（トラックの枠の onMouseDown）。ここは描くだけ
  return (
    <div ref={containerRef} className="w-full h-full relative">
      <canvas 
        ref={canvasRef} 
        className="w-full h-full block cursor-pointer"
      />
    </div>
  );
};

export default WaveformDisplay;