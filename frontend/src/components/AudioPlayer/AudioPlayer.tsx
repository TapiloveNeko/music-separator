import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useAudio, GUIDE_LEAD } from '../../contexts/AudioContext';
import { toFlatKey } from '../../utils/musicKey';
import { joinPlaces } from '../../utils/accidentals';
import { KeyDetail } from '../../types';
import RangeBars, { guideNotes } from './RangeBars';

// 転調・一時的な外れ音の印。押すと、転調した所（例: 「3:10からG MINORへ転調」）と、外れ音ごとに流す範囲（例: 「0:53〜0:57の範囲内」）を出す。
// 範囲を押すとその範囲だけ流れ、その下にカラオケのバーのような図（歌った音のバー・外れ音は赤・今の位置の縦線）を出す。
// （歌詞を聞き取る・入れる機能は 2026-12-15 ユーザーの指示で取り除いた）
// サーバーの範囲と図のデータの作り方の版（key_analysis.PHRASE_VERSION と同じ）
const PHRASE_VERSION = 61;
const mmssOf = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

const AccidentalMark: React.FC<{ detail?: KeyDetail }> = ({ detail }) => {
  const { loadPhrases, playRange, stopPlayback, seekTo, state: audioState } = useAudio();
  // 範囲を流した外れ音（"i-j"）。その下にカラオケのバーのような図を出す
  const [shown, setShown] = useState<string | null>(null);
  // 前に保存した曲で、範囲と図のデータを作っている最中か・作れなかった理由
  const [phraseLoading, setPhraseLoading] = useState(false);
  const [phraseLoadError, setPhraseLoadError] = useState<string | null>(null);
  const [phraseWaiting, setPhraseWaiting] = useState(false);   // サーバーにつながるのを待っている
  const [pinned, setPinned] = useState(false);
  const open = pinned;
  // 出す向き（メニューと同じく、下に入りきらなければ上に、右にはみ出すなら右端そろえに）。測るまでは見せない
  const [place, setPlace] = useState<{ up: boolean; x: number } | null>(null);
  const wrapRef = useRef<HTMLSpanElement>(null);
  const tipRef = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    if (!open) { setPlace(null); return; }
    const measure = () => {
      const w = wrapRef.current, t = tipRef.current;
      if (!w || !t) return;
      const r = w.getBoundingClientRect(), gap = 8;
      const below = window.innerHeight - r.bottom, above = r.top;
      const up = below < t.offsetHeight + gap && above > below;
      const right = r.left + t.offsetWidth > window.innerWidth - gap;
      // 右端そろえにすると左にはみ出す幅（スマホ）では、画面の左端から gap だけ空けた所に置く（2026-12-28）
      const x = Math.max(right ? r.width - t.offsetWidth : 0, gap - r.left);
      setPlace(p => (p && p.up === up && p.x === x ? p : { up, x }));
    };
    measure();
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, true);
    return () => { window.removeEventListener('resize', measure); window.removeEventListener('scroll', measure, true); };
  }, [open, pinned, detail, phraseLoading, phraseLoadError, phraseWaiting, shown]);
  // 開いているときは、もう一度押すか、外を押すか、Esc で閉じる
  useEffect(() => {
    if (!pinned) return;
    const onDown = (e: MouseEvent) => { if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setPinned(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setPinned(false); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [pinned]);
  useEffect(() => { if (!pinned) setShown(null); }, [pinned]);
  // 曲を表示したとき、範囲・図のデータのない（または作り方の版が古い）外れ音があれば（前に分離して保存した曲）、保存した歌声とベースから作る。
  // 「!」を押すのを待たずに裏で始める（2026-12-22: 押してから作り始めていて、開くたびに待たされた）
  const needPhrases = !!detail?.accidentals?.some(a => a.places.some(p => !p.phrase || !p.view || p.phrase_v !== PHRASE_VERSION));
  useEffect(() => {
    if (!needPhrases || phraseLoading || phraseLoadError) return;
    setPhraseLoading(true);
    loadPhrases(setPhraseWaiting).then(err => { setPhraseLoading(false); setPhraseWaiting(false); if (err) setPhraseLoadError(err); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needPhrases]);
  const accs = joinPlaces(detail?.accidentals || []);
  const mods = detail?.modulations || [];
  const unk = detail?.undetermined || [];
  if (!detail || (accs.length === 0 && mods.length === 0 && unk.length === 0)) return null;
  // 転調は「3:10からG MINORへ転調」だけを、出てきた順に 1 行ずつ出す（2026-12-25 ユーザー指定。セクション名は当てにならないので出さない）
  // 転調が終わって元のキーで歌っている所も書く（2026-12-31 ユーザー「途中でA♭ MAJORに変わったなら、それも書け」）。
  // 書くのは、転調の終わりから次の転調（最後なら曲の終わり）までの間に、歌のある区切りが 3 秒以上あるとき（曲生成アプリの index.html の modLines と同じ決まり）
  const home = detail.key?.name;
  const sung = (detail.sections || []).filter(s => !/イントロ|間奏|アウトロ/.test(s[2]));
  const sortedMods = [...mods].sort((a, b) => a.start - b.start);
  const modLines = sortedMods.flatMap((m, i) => {
    const line = `${mmssOf(m.start)}から${m.name}へ転調`;
    const to = i + 1 < sortedMods.length ? sortedMods[i + 1].start : Infinity;
    const parts = sung.map(s => [Math.max(s[0], m.end), Math.min(s[1], to)]).filter(([a, b]) => b > a);
    if (!home || home === m.name || parts.reduce((n, [a, b]) => n + b - a, 0) < 3) return [line];
    // 戻った時刻は、戻ったあと最初に歌った所（keyjudge._mark_back。もう歌わなければ null）。back のない前の結果は、区切りの時刻のまま
    const back = m.back !== undefined ? m.back : parts[0][0];
    return back !== null && back < to ? [line, `${mmssOf(back)}から${home}へ転調`] : [line];
  });
  const mmss = mmssOf;
  return (
    <span ref={wrapRef} className="relative inline-flex shrink-0 ml-2">
      <span
        role="button"
        tabIndex={0}
        aria-label="転調・一時的な外れ音"
        aria-expanded={pinned}
        onClick={() => setPinned(o => !o)}
        onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setPinned(o => !o); } }}
        className={`inline-flex items-center justify-center w-[20px] h-[20px] rounded-full border text-white text-[1.2rem] font-bold leading-none cursor-pointer transition-colors duration-200 ${
          pinned ? 'bg-white/15 border-white/30' : 'bg-white/5 border-white/15 md:hover:bg-white/15'
        }`}
      >
        !
      </span>
      {open && (
        <span
          ref={tipRef}
          style={{ visibility: place ? 'visible' : 'hidden', left: place?.x ?? 0 }}
          className={`absolute ${place?.up ? 'bottom-[26px]' : 'top-[26px]'} z-40 flex flex-col text-left text-[1.3rem] leading-relaxed font-normal text-white bg-[#0f1528] border border-white/20 rounded-[8px] px-4 py-3 shadow-[0_8px_24px_rgba(0,0,0,0.4)]`}
        >
          <span className="flex flex-col gap-3">
            {modLines.length > 0 && <span className="whitespace-pre">{modLines.join('\n')}</span>}
            {!needPhrases && accs.map((a, i) => (
              <span key={a.note} className="flex flex-col">
                <span>{a.note}</span>
                {a.places.map((p, j) => {
                  const id = `${i}-${j}`;
                  return (
                    <span key={id} className="flex flex-col">
                      {/* 「0:53〜0:57の範囲内」（外れ音の 3 秒前〜終わって 1 秒後）。押すとその範囲だけ流れ、下に図を出す */}
                        <span className="whitespace-nowrap">
                          <button type="button" onClick={() => { setShown(id); playRange(p.phrase![0], p.phrase![1], guideNotes(p.view!, p.start, p.dur)); }}
                            className="underline decoration-dotted underline-offset-4 cursor-pointer md:hover:text-sky-300">
                            ▶ {mmss(p.phrase![0])}〜{mmss(p.phrase![1])}の範囲内
                          </button>
                        </span>
                      {shown === id && (
                        <span className="mt-1 mb-2 flex w-[min(460px,calc(100vw-64px))]">
                          <RangeBars view={p.view!} range={p.phrase!} start={p.start} dur={p.dur} note={a.note} now={audioState.currentTime + (audioState.isPlaying ? GUIDE_LEAD : 0)}
                            playing={audioState.isPlaying} onPlayFrom={t => playRange(t, p.phrase![1], guideNotes(p.view!, p.start, p.dur))} onStop={stopPlayback} onSeek={seekTo} />
                        </span>
                      )}
                    </span>
                  );
                })}
              </span>
            ))}
            {/* 作っている間は、外れ音の名前を入れた 1 文だけ出す（文はユーザー指定 2026-12-22）（前は同じ文が外れ音の数だけ並んだ） */}
            {needPhrases && (
              <span className="w-max max-w-[calc(100vw-64px)] whitespace-normal">
                外れ音：{accs.map(a => a.note).join('・')}
                {phraseLoadError
                  ? <span className="block text-red-400">{phraseLoadError}</span>
                  : phraseWaiting
                    ? <span className="block text-white/70">サーバーにつながるのを待っています…</span>
                    : 'の範囲を再生できるようにする準備をしています…'}
              </span>
            )}
            {/* 歌声の音が 1 つの音階にまとまらず、キーを決められない所 */}
            {unk.length > 0 && (
              <span className="whitespace-pre">
                {`判定できない所\n${unk.map(d => d.text || `${mmss(d.start)}〜${mmss(d.end)}：歌声の音が1つの音階にまとまらず、キーを決められません`).join('\n')}`}
              </span>
            )}
          </span>
        </span>
      )}
    </span>
  );
};

const AudioPlayer: React.FC = () => {
  const { state, togglePlayback, exportTracks, resetApp, seekTo } = useAudio();
  const { isPlaying, currentTime, audioInfo, currentSongId, processingStatus } = state;
  // 分離は1曲ずつなので、別の曲を分離している間は新しい曲を選べない
  const isJobRunning = processingStatus.status === 'uploading' || processingStatus.status === 'processing';
  const [timeInput, setTimeInput] = useState('00:00.0');
  const [isEditing, setIsEditing] = useState(false);

  useEffect(() => {
    let interval: NodeJS.Timeout;
    
    if (isPlaying) {
      interval = setInterval(() => {
      }, 100);
    }

    return () => {
      if (interval) clearInterval(interval);
    };
  }, [isPlaying]);

  useEffect(() => {
    if (!isEditing) {
      setTimeInput(formatTime(currentTime));
    }
  }, [currentTime, isEditing]);

  const formatTime = (seconds: number): string => {
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    const decisecs = Math.floor((seconds % 1) * 10);
    return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}.${decisecs}`;
  };

  const parseTime = (timeStr: string): number | null => {
    const match = timeStr.match(/^(\d{1,4}):(\d{2})\.(\d)$/);
    if (!match) return null;

    const mins = parseInt(match[1]);
    const secs = parseInt(match[2]);
    const decisecs = parseInt(match[3]);

    if (secs >= 60) return null;

    return mins * 60 + secs + decisecs / 10;
  };

  const handleResetToStart = () => {
    seekTo(0);
  };

  const handleTimeInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const value = e.target.value;
    
    const colonCount = (value.match(/:/g) || []).length;
    const dotCount = (value.match(/\./g) || []).length;
    
    if (colonCount !== 1 || dotCount !== 1) {
      return;
    }
    
    if (/^\d{0,4}:\d{0,2}\.\d?$/.test(value)) {
      setTimeInput(value);
    }
  };

  const handleTimeInputFocus = (e: React.FocusEvent<HTMLInputElement>) => {
    setIsEditing(true);
    e.target.select();
  };

  const handleTimeInputBlur = () => {
    setIsEditing(false);
    const parsedTime = parseTime(timeInput);
    
    if (parsedTime !== null) {
      seekTo(parsedTime);
      setTimeInput(formatTime(parsedTime));
    } else {
      setTimeInput(formatTime(currentTime));
    }
  };

  const handleTimeInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      const parsedTime = parseTime(timeInput);
      
      if (parsedTime !== null) {
        seekTo(parsedTime);
        setTimeInput(formatTime(parsedTime));
      } else {
        setTimeInput(formatTime(currentTime));
      }
      (e.target as HTMLInputElement).blur();
      return;
    } else if (e.key === 'Escape') {
      setTimeInput(formatTime(currentTime));
      (e.target as HTMLInputElement).blur();
      return;
    }
  
    if (e.key === 'Backspace' || e.key === 'Delete') {
      const input = e.target as HTMLInputElement;
      const start = input.selectionStart || 0;
      const end = input.selectionEnd || 0;
      
      if (e.key === 'Backspace' && start > 0) {
        const charBefore = timeInput[start - 1];
        if (charBefore === ':' || charBefore === '.') {
          e.preventDefault();
          return;
        }
      }
      
      if (e.key === 'Delete' && start < timeInput.length) {
        const charAfter = timeInput[start];
        if (charAfter === ':' || charAfter === '.') {
          e.preventDefault();
          return;
        }
      }
      
      if (start !== end) {
        const selectedText = timeInput.substring(start, end);
        if (selectedText.includes(':') || selectedText.includes('.')) {
          e.preventDefault();
          return;
        }
      }
    }
  
    if (!/[0-9]/.test(e.key) && !['ArrowLeft', 'ArrowRight', 'Delete', 'Backspace', 'Tab'].includes(e.key)) {
      e.preventDefault();
    }
  };

  const canExport = currentSongId !== null;

  return (
    <div className="flex flex-col md:flex-row justify-between items-center gap-6 md:gap-12 mt-6 md:mt-12 border-t border-white/10 pt-6 md:pt-12">
      <div className="flex flex-col md:flex-row items-center gap-4 md:gap-6 w-full md:w-auto">
        <div className="flex justify-between items-center w-full md:w-auto md:gap-6">
          <input
            type="text"
            value={timeInput}
            onChange={handleTimeInputChange}
            onFocus={handleTimeInputFocus}
            onBlur={handleTimeInputBlur}
            onKeyDown={handleTimeInputKeyDown}
            placeholder="MM:SS.D"
            maxLength={8}
            className="text-[1.6rem] md:text-[2rem] font-medium font-mono bg-black/30 py-2 md:py-3 px-4 md:px-6 rounded-[10px] border border-transparent text-white w-[100px] md:w-[120px] text-center outline-none cursor-text focus:border-white/30 focus:bg-black/40 md:hidden"
          />
          <div className="flex gap-4 items-center">
            <button 
              onClick={handleResetToStart}
              className="w-[45px] md:w-[50px] h-[45px] md:h-[50px] rounded-full border-none bg-secondary text-white text-[1.8rem] md:text-[2rem] cursor-pointer transition-all duration-300 grid place-content-center shadow-[0_4px_15px_rgba(142,68,173,0.3)] md:hover:scale-95 md:hover:shadow-none"
            >
              ⏮
            </button>
            <button 
              onClick={togglePlayback}
              className="w-[55px] md:w-[60px] h-[55px] md:h-[60px] rounded-full border-none bg-secondary text-white text-[2rem] md:text-[2.4rem] cursor-pointer transition-all duration-300 grid place-content-center shadow-[0_4px_15px_rgba(142,68,173,0.3)] md:hover:scale-95 md:hover:shadow-none"
            >
              {isPlaying ? '⏸' : '▶'}
            </button>
          </div>
        </div>
        
        <input
          type="text"
          value={timeInput}
          onChange={handleTimeInputChange}
          onFocus={handleTimeInputFocus}
          onBlur={handleTimeInputBlur}
          onKeyDown={handleTimeInputKeyDown}
          placeholder="MM:SS.D"
          maxLength={8}
          className="hidden md:block text-[2rem] font-medium font-mono bg-black/30 py-3 px-6 rounded-[10px] border border-transparent text-white w-[120px] text-center outline-none cursor-text focus:border-white/30 focus:bg-black/40"
        />
      </div>

      <div className="flex flex-col md:flex-row items-center gap-3 md:gap-6 text-center md:text-left w-full md:w-auto">
        <div className="flex justify-between items-center gap-4 w-full md:w-auto md:block">
          <div className="flex flex-col gap-1 min-w-0 text-left md:text-left">
            {/* 「!」は文字の高さの真ん中にそろえる（文字の並びと「!」を横並びの箱にして、上下中央でそろえる） */}
            {/* スマホの幅では、転調などでキーの表記が長いと画面からはみ出して「!」が押せなくなるので折り返す（2026-12-28） */}
            <div className="md:whitespace-nowrap flex items-center">
              <span className="min-w-0">
                {/* キーは歌声だけの判定（2026-12-11: 楽器だけの判定は正解を確かめる手段がないので出さない）。歌声のない曲は「歌声が検出できませんでした」 */}
                <span className="text-[1.5rem] md:text-[1.6rem] text-white">歌声だけのキー判定: </span>
                <span className="text-[1.5rem] md:text-[1.6rem] font-medium">{audioInfo?.key_detail?.no_vocals ? '歌声が検出できませんでした' : audioInfo?.key ? toFlatKey(audioInfo.key).replace(/ (?=MAJOR|MINOR)/g, '\u00a0') : '取得できませんでした'}</span>
              </span>
              <AccidentalMark key={currentSongId ?? ''} detail={audioInfo?.key_detail} />
            </div>
            <div className="whitespace-nowrap">
              <span className="text-[1.5rem] md:text-[1.6rem] text-white">拍/分: </span>
              <span className="text-[1.5rem] md:text-[1.6rem] font-medium">{audioInfo?.tempo || '取得できませんでした'}</span>
            </div>
          </div>
          <div className="whitespace-nowrap shrink-0 md:hidden text-right">
            <span className="text-[1.5rem] text-white">ファイル形式: </span>
            <span className="text-[1.5rem] font-medium">mp3</span>
          </div>
        </div>
      </div>

      <div className="flex flex-col items-center md:items-end gap-3 md:gap-6 w-full md:w-auto">
        <div className="hidden md:block">
          <span className="text-[1.6rem] text-white">ファイル形式: </span>
          <span className="text-[1.6rem] font-medium">mp3</span>
        </div>
        <div className="flex flex-row md:flex-col items-center gap-3 md:gap-4 w-full md:w-auto">
          <button 
            onClick={resetApp}
            disabled={isJobRunning}
            className="flex-1 md:w-full bg-danger border-none rounded-[10px] py-4 md:py-5 px-6 md:px-12 text-[1.5rem] md:text-[1.6rem] font-medium text-white cursor-pointer transition-all duration-300 shadow-[0_4px_15px_rgba(231,76,60,0.3)] md:hover:translate-y-[2px] md:hover:shadow-none disabled:opacity-40 disabled:cursor-not-allowed disabled:shadow-none disabled:transform-none order-1 md:order-2"
          >
            新しい曲を選択
          </button>
          <button 
            onClick={exportTracks}
            disabled={!canExport}
            className="flex-1 md:w-full bg-success border-none rounded-[10px] py-4 md:py-5 px-6 md:px-12 text-[1.5rem] md:text-[1.6rem] font-medium text-white cursor-pointer transition-all duration-300 shadow-[0_4px_15px_rgba(46,204,113,0.3)] md:hover:translate-y-[2px] md:hover:shadow-none disabled:opacity-60 disabled:cursor-not-allowed disabled:transform-none order-2 md:order-1"
          >
            保存
          </button>
        </div>
        {isJobRunning && (
          <p className="w-full md:max-w-[280px] text-[1.3rem] text-white/70 leading-relaxed text-center md:text-right">
            「{processingStatus.fileName}」を分離中のため、完了するまで新しい曲は選択できません
          </p>
        )}
      </div>
    </div>
  );
};

export default AudioPlayer;
