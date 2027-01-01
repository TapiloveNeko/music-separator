import { Accidental, AccidentalPlace } from '../types';

// 同じ外れ音の間がこれ以下なら、続けて歌った 1 つの音（曲生成アプリの acc_text.py と同じ決まり）
const GAP = 0.1;

const uniq = <T extends number[]>(rows: T[]): T[] =>
  Array.from(new Map(rows.map(r => [r.join(), r] as [string, T])).values()).sort((a, b) => a[0] - b[0]);

const join = (p: AccidentalPlace, q: AccidentalPlace): AccidentalPlace => ({
  ...p,
  dur: q.start + q.dur - p.start,
  phrase: p.phrase && q.phrase && [p.phrase[0], q.phrase[1]],
  view: p.view && q.view && {
    ...p.view,
    bars: uniq([...p.view.bars, ...q.view.bars]),
    red: uniq([...(p.view.red || [[p.start, p.dur]]), ...(q.view.red || [[q.start, q.dur]])]),
  },
});

// 続けて歌った 1 つの外れ音が、判定の途中で切れて 2 つに数えられた所を、1 か所にまとめる（2027-01-02 ユーザー「2つ別れることがおかしい」）。
// 画面に出す直前に使う。判定の結果と保存した曲は書き換えない
export const joinPlaces = (accidentals: Accidental[]): Accidental[] => accidentals.map(a => {
  const out: AccidentalPlace[] = [];
  [...a.places].sort((p, q) => p.start - q.start).forEach(q => {
    const p = out[out.length - 1];
    if (p && q.start - (p.start + p.dur) <= GAP && p.view?.midi === q.view?.midi) out[out.length - 1] = join(p, q);
    else out.push(q);
  });
  return { ...a, places: out };
});
