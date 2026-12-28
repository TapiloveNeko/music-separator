import React from 'react';

// 外れ音の範囲を流している間に出す、カラオケのバーのような図。
// 横は時間、縦は音の高さ（半音ずつの段）。歌った音をバーで並べ、外れ音のバーを赤くする（キーにない音は外れ音と判定した所だけ出す）。今流れている所に縦線を動かし、縦線より左は明るく塗る（カラオケの歌詞の色が変わっていくのと同じ見え方）。
// 段は 2 色を 1 段ずつ交互にした縞（ほかの色は入れない。2026-12-18 ユーザー指定）。
// 範囲を流す間は、歌声もほかの楽器もそのまま流し、それに加えて図のバーどおりの音（guideNotes）を同時に鳴らす（2026-12-18 ユーザー指定。歌声は消さない）。

const FLAT = ['C', 'D♭', 'D', 'E♭', 'E', 'F', 'G♭', 'G', 'A♭', 'A', 'B♭', 'B'];
const mmss = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

// bars: 外れ音の判定と同じ読み方で読んだ歌の音 [始まり, 長さ, MIDI の番号]（外れ音そのものは含まない）、midi: 外れ音の高さ
export interface RangeView {
  bars: [number, number, number][];
  midi: number | null;
  red?: ([number, number] | [number, number, number])[]; // 赤く描くバー [始まり, 長さ, MIDI の番号（ないときは midi）]（外れ音と判定した所だけ）
}

// 図に描くバーを全部（赤いバーも含めて）[始まり, 長さ, MIDI の番号] で返す。範囲を流すときに、この音を歌声に加えて鳴らす
export const guideNotes = (view: RangeView, start: number, dur: number): [number, number, number][] => {
  const reds: [number, number, number][] = view.midi === null ? [] : (view.red && view.red.length ? view.red : [[start, dur, view.midi]]).map(r => [r[0], r[1], r[2] ?? (view.midi as number)] as [number, number, number]);
  // 同じ高さで 1 本にまとめたバーは、重ねて鳴らす音も 1 つにする（鳴らし直さない。2026-12-18 ユーザー指定）
  return [...view.bars, ...reds].sort((a, b) => a[0] - b[0]);
};

const RangeBars: React.FC<{
  view: RangeView;
  range: [number, number];
  start: number; // 外れ音の始まり（秒）
  dur: number;
  note: string; // 外れ音の音名（例: "G"）
  now: number; // 今の再生位置（秒）
  playing: boolean;
  onPlayFrom: (t: number) => void; // t 秒から範囲の終わりまで流す
  onStop: () => void;
  onSeek: (t: number) => void; // 流さずに t 秒へ動かす
}> = ({ view, range, start, dur, note, now, playing: isPlaying, onPlayFrom, onStop, onSeek }) => {
  const [t0, t1] = range;
  const ms = view.bars.map(b => b[2]).concat(view.midi !== null ? [view.midi] : []).concat((view.red || []).map(r => r[2] ?? view.midi ?? 0));
  const reds: [number, number, number][] = view.midi === null ? [] : (view.red && view.red.length ? view.red : [[start, dur, view.midi]]).map(r => [r[0], r[1], r[2] ?? (view.midi as number)] as [number, number, number]);
  const redEnd = reds.length ? Math.max(...reds.map(r => r[0] + r[1])) : start + dur;
  if (ms.length === 0) return <span className="text-white/60">この範囲では歌の高さを読めませんでした</span>;
  // 段は、この範囲で使っている一番低い音から一番高い音まで（使っていない上下の段は出さない。2026-12-18 ユーザー指定）
  const lo = Math.min(...ms);
  const hi = Math.max(...ms);
  const W = 460, LEFT = 36, RIGHT = 4;
  const ROW = Math.max(12, Math.min(18, 260 / (hi - lo + 1)));
  // 上の余白は、外れ音の文字（赤いバーの段の上に書く）が図の上で切れないだけ取る（2026-12-19 ユーザー指摘）
  const TOP = view.midi === null ? 6 : Math.max(6, 13 - (hi - view.midi + 0.05) * ROW);
  const H = TOP + ROW * (hi - lo + 1);
  const X = (t: number) => LEFT + ((t - t0) / (t1 - t0)) * (W - LEFT - RIGHT);
  const Y = (m: number) => TOP + (hi - m + 0.5) * ROW;
  const px = X(Math.max(t0, Math.min(t1, now)));
  const playing = now > t0 && now < t1;
  const lanes: React.ReactNode[] = [];
  for (let m = lo; m <= hi; m++) {
    const y = Y(m) - ROW / 2;
    // 段は 2 色を 1 段ずつ交互にした縞にする（となりの段どうしが同じ色にならず、ほかの色は入れない。2026-12-18 ユーザー指定）
    const odd = ((m % 2) + 2) % 2 === 1;
    const fill = odd ? 'rgba(255,255,255,0.10)' : 'rgba(255,255,255,0.03)';
    lanes.push(<rect key={`a${m}`} x={LEFT} y={y} width={W - LEFT - RIGHT} height={ROW} fill={fill} />);
    lanes.push(
      <text key={`t${m}`} x={16} y={Y(m) + 3} textAnchor="start" fontSize={11} fill="rgba(255,255,255,0.8)">
        {FLAT[((m % 12) + 12) % 12]}{m % 12 === 0 ? Math.floor(m / 12) - 1 : ''}
      </text>,
    );
  }
  return (
    <span className="flex flex-col gap-1 whitespace-normal">
      {/* 図を押すと、押した時刻へ動かす（流している間はそこから流す） */}
      <svg viewBox={`0 0 ${W} ${H + 18}`} className="w-full h-auto cursor-pointer" role="img"
        onClick={e => {
          const r = e.currentTarget.getBoundingClientRect();
          const x = ((e.clientX - r.left) / r.width) * W;
          const t = t0 + ((x - LEFT) / (W - LEFT - RIGHT)) * (t1 - t0);
          const at = Math.max(t0, Math.min(t1 - 0.05, t));
          // 止まっているときは押した所へ動かすだけ（流すのは ▶）。流している間は押した所から流し続ける
          if (isPlaying) onPlayFrom(at); else onSeek(at);
        }} aria-label={`${mmss(t0)}〜${mmss(t1)}の歌の音。赤が外れ音の ${note}`}>
        {lanes}
        {[...view.bars.map(b => ({ s: b[0], d: b[1], m: b[2], bad: false })),
          ...reds.map(r => ({ s: r[0], d: r[1], m: r[2], bad: true }))].map(({ s, d, m, bad }) => {
          if (m < lo || m > hi) return null;
          const x = X(Math.max(s, t0)), w = Math.max(2, X(Math.min(s + d, t1)) - x);
          const done = Math.max(0, Math.min(w, px - x)); // 今の位置より前（歌い終わった所）
          const base = bad ? 'rgba(248,113,113,0.45)' : 'rgba(96,165,250,0.35)';
          const lit = bad ? '#f87171' : '#7dd3fc';
          return (
            <g key={`${s}-${m}-${bad}`}>
              <rect x={x} y={Y(m) - ROW / 2} width={w} height={ROW} rx={2} fill={base} />
              {done > 0 && <rect x={x} y={Y(m) - ROW / 2} width={done} height={ROW} rx={2} fill={lit} />}
              {bad && <rect x={x} y={Y(m) - ROW / 2} width={w} height={ROW} rx={2} fill="none" stroke="#fff" strokeWidth={1} />}
            </g>
          );
        })}
        {view.midi !== null && (
          <text x={Math.min(X(redEnd) + 3, W - RIGHT - (note.length * 7 + 60))} y={Y(view.midi) - ROW * 0.45} fontSize={12} fontWeight="bold" fill="#f87171">
            {note}（外れ音）
          </text>
        )}
        <line x1={px} x2={px} y1={TOP} y2={H} stroke={playing ? '#fff' : 'rgba(255,255,255,0.35)'} strokeWidth={1.2} />
        <text x={LEFT} y={H + 14} fontSize={11} fill="rgba(255,255,255,0.55)">{mmss(t0)}</text>
        <text x={W - RIGHT} y={H + 14} textAnchor="end" fontSize={11} fill="rgba(255,255,255,0.55)">{mmss(t1)}</text>
      </svg>
      <span className="flex gap-2">
        <button type="button" onClick={() => (isPlaying ? onPlayFrom(t0) : onSeek(t0))} aria-label="範囲の最初へ戻す"
          className="px-3 py-1 rounded-[6px] border border-white/30 text-[1.2rem] md:hover:bg-white/10">⏮</button>
        <button type="button" aria-label={isPlaying ? '止める' : '流す'}
          onClick={() => (isPlaying ? onStop() : onPlayFrom(now > t0 && now < t1 - 0.05 ? now : t0))}
          className="px-3 py-1 rounded-[6px] border border-white/30 text-[1.2rem] md:hover:bg-white/10">{isPlaying ? '■' : '▶'}</button>
      </span>
      <span className="text-[1.2rem] text-white/60">
        図を押すと、押した所へ移ります（流している間はそこから流れます）。バーは歌った音の高さ、赤いバーが外れ音の {note}。流している間は、曲に加えてバーの音も鳴ります
      </span>
    </span>
  );
};

export default RangeBars;
