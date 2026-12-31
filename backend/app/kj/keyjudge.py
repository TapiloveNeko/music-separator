"""耳に近いキーの判定（曲全体。歌声の判定結果を含む）

使い方:
    m = measure(vocals16, bass16, acc22)          # 分離した音（歌声・ベースは 16kHz、伴奏は 22.05kHz のモノラル）
    res = judge(m)                                 # キー・転調・長調短調・一時的な外れ音
    res["label"]                                   # 例: "G♭ MINOR + G MINOR + F, B♭"
    （歌詞が分かっていれば locate_lyrics(res, mora_lines) で外れ音の場所を歌詞で付ける）

2026-12-05 に、歌詞・キーの分かっている 8 曲（Into the Sky・Into the Frontier・ケイドイド・アイムアビリーバー・イマジネーション・
落花流水・ゴールデンタイムラバー・らしさ）で、教えてもらったキー・転調・長調短調・外れ音と合うまで確かめた決まり。
Essentia は使わない（ゴールデンタイムラバーの歌声だけを C マイナーと誤判定した）。

2026-12-06 作り直し（ユーザー: どの音がたくさん出てくるか・どの音で落ち着くか、全全半全全全半／全半全全半全全の並びで軸は決まる）:
  1. どの音階か（scale_path）: 24 キーすべてに 8 秒ごとに点数を付け、キーを変える回数を抑えて一番点の高い道筋をたどる。
     曲全体の音階は歌っている長さが一番長い音階、それ以外の音階になった所が転調。
     （前は曲全体の音の数で音階を 1 つ選んでから外れた所を探していて、Opera of the wasteland（A・B メロ G♭ メジャー、サビ G♭ マイナー）で
      どちらでもない音階を選び、D♭ MINOR + E♭ MINOR／B♭ MINOR と分離のたびに変わった）
  2. 同じ音階の長調・短調: 前と同じ _mode_margin（主音・属音・区切りの最後の音・伴奏の和音）に、道筋の長調と短調の点の差を足す。
  確かめ: 上の 8 曲に ホログラム（C MAJOR + D MAJOR）・可能性ADVENTURE（E♭ MAJOR）・Opera of the wasteland（G♭ MINOR + G♭ MAJOR）を足した
  11 曲を何回か分離した 35 通り（Opera of the wasteland は 6 回）で、キーと転調がすべて正解。曲の構成の正解（イマジネーション・落花流水）は 384/420（前 383）。
  音楽生成アプリの流れ（yue2_job.key_judge）でも 11 曲すべて正解。検証の記録は music-separator/README.md。
"""
import numpy as np
import os

HOP = 0.02
MAJ = [0, 2, 4, 5, 7, 9, 11]
FLAT = ["C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B"]
ASCII = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
# 調ごとの音の重み（Krumhansl。人の聞き取り実験から作られた形）
KM = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
Km = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def scale(r):
    return {(r + i) % 12 for i in MAJ}


# ---------------------------------------------------------------- 測る
def unrounded_pitch(v16, raw, sr=16000, fmin=80, fmax=800, N=2048, hop=320):
    """pyin が 0.1 半音刻みに丸める前の歌声の高さ。raw: pyin の結果（MIDI。声のない所は NaN）
    pyin は、波形の周期から測った高さを 0.1 半音刻みに丸めてから答える。丸めた値を「0.3 半音以内か」の線と比べると、ちょうど 0.3 に
    乗る音が多く、計算の端数（0.30000000000001）で、同じ曲なのに Mac とサーバーで外れ音が変わった
    （2026-12-28。本当のずれは 0.279 と 0.208。ユーザー: 端数を切り捨ててそろえるのではなく、厳密に測る）。
    pyin と同じ計算で周期の候補を出し、pyin が選んだ高さに丸められる候補の、丸める前の値を返す（見つからない所は raw のまま）"""
    import librosa
    from librosa.core import pitch as P
    y = np.pad(v16, (N // 2, N // 2))
    fr = librosa.util.frame(y, frame_length=N, hop_length=hop)
    a, b = int(np.floor(sr / fmax)), min(int(np.ceil(sr / fmin)), N - 1)
    out = raw.copy()
    for s in range(0, min(fr.shape[1], len(raw)), 4000):   # 一度に全部だとメモリを使うので、80 秒ずつ
        Y = P._cumulative_mean_normalized_difference(fr[:, s:s + 4000], a, b)
        T = librosa.util.localmin(Y, axis=0)
        T[0] = Y[0] < Y[1]
        m = librosa.hz_to_midi(sr / (a + np.arange(Y.shape[0])[:, None] + P._parabolic_interpolation(Y)))
        r = raw[s:s + 4000]
        n = min(len(r), m.shape[1])
        d = np.where(T[:, :n], np.abs(m[:, :n] - np.nan_to_num(r[:n], nan=-99.0)), np.inf)
        k, j = d.argmin(0), np.arange(n)
        ok = d[k, j] <= 0.0501   # 0.1 刻みに丸めたときのずれは 0.05 まで
        out[s:s + n][ok] = m[k, j][ok]
    return out


def measure(vocals16, bass16, acc22):
    """分離した音から、判定に使うものを測る。vocals16・bass16 は 16kHz、acc22 は 22.05kHz（ベース・ドラム以外の楽器の和）"""
    import librosa
    try:
        # pyin の最後のつなぎ合わせを、結果を変えずに速くした版に差し替える（fastviterbi.py。4 分半の曲で 24 秒 → 数秒）
        import fastviterbi
        fastviterbi.install()
    except Exception as e:
        print("pyin を速くする版を使えませんでした（元の librosa で読みます）:", e, flush=True)
    f, vf, _ = librosa.pyin(vocals16, fmin=80, fmax=800, sr=16000, frame_length=2048, hop_length=320)
    raw = np.where(vf, librosa.hz_to_midi(np.nan_to_num(f, nan=1.0)), np.nan)
    # 曲の高さのずれ（A=440 から）。ベースの成分から求める（歌は揺れが大きく、ずれを測り違える）
    TU = float(librosa.estimate_tuning(y=bass16, sr=16000, n_fft=4096, resolution=0.01, bins_per_octave=12))
    vm = raw - TU
    VF = unrounded_pitch(vocals16, raw) - TU
    rms = librosa.feature.rms(y=vocals16, hop_length=320, frame_length=640)[0]
    LD = 20 * np.log10(rms + 1e-9)
    ONS = []   # 音量の谷（文字の切れ目）
    for i in range(5, len(LD) - 5):
        if LD[i] == LD[i - 2:i + 3].min() and min(LD[i - 5:i].max(), LD[i + 1:i + 6].max()) - LD[i] >= 3.0:
            ONS.append(i * HOP)
    CQ = np.abs(librosa.cqt(vocals16, sr=16000, hop_length=320, fmin=librosa.midi_to_hz(36), n_bins=36 * 6, bins_per_octave=36))
    FC = np.abs(librosa.cqt(vocals16, sr=16000, hop_length=320, fmin=librosa.midi_to_hz(36), n_bins=120 * 6, bins_per_octave=120))
    AQ = accomp_cqt(acc22)
    ch, hop_acc = _chord_frames(acc22, TU)
    bs = _bass_frames(bass16, TU, hop_acc)
    # 伴奏の大きさ（歌声に対する dB）。伴奏のない歌声だけの音源では、分けた伴奏はほぼ無音の雑音になる
    acc_rel = 20 * np.log10((np.sqrt(np.mean(acc22 ** 2)) + np.sqrt(np.mean(bass16 ** 2)) + 1e-12) / (np.sqrt(np.mean(vocals16 ** 2)) + 1e-12))
    return dict(vm=vm, VF=VF, TU=TU, LD=LD, ONS=ONS, CQ=CQ, FC=FC, ch=ch, bs=bs, hop_acc=hop_acc, dur=len(vocals16) / 16000, acc_rel_db=float(acc_rel), AQ=AQ)


def accomp_cqt(acc22):
    """伴奏（ベース・ドラム以外の楽器の和）の音の高さごとの強さ。歌声の CQ と同じ刻み（16kHz・1 半音 3 つ・C2 から 6 オクターブ）
    （歌声のトラックに漏れた楽器の音を、歌の外れ音と読み違えないため）"""
    import librosa
    a16 = librosa.resample(acc22, orig_sr=22050, target_sr=16000)
    return np.abs(librosa.cqt(a16, sr=16000, hop_length=320, fmin=librosa.midi_to_hz(36), n_bins=36 * 6, bins_per_octave=36)).astype(np.float32)


def _chord_frames(y, TU, sr=22050):
    """伴奏の和音の音: 約 0.1 秒ごとに、成分の山を低い順に拾い、その倍音ぶんを差し引いて数える"""
    import librosa
    bpo = 36
    hop = int(round(sr * 0.1 / 64)) * 64
    C = np.abs(librosa.cqt(y, sr=sr, hop_length=hop, fmin=librosa.note_to_hz("C2"), n_bins=bpo * 6, bins_per_octave=bpo, tuning=TU))
    out = np.zeros((C.shape[1], 12))
    offs = [(int(round(bpo * np.log2(k))), k) for k in range(2, 9)]
    for t in range(C.shape[1]):
        s = C[:, t].copy()
        top = s.max()
        if top <= 0:
            continue
        pk = np.where((s[1:-1] > top * 0.25) & (s[1:-1] >= s[:-2]) & (s[1:-1] >= s[2:]))[0] + 1
        for k in pk:
            if k % 3 != 0 or s[k] < top * 0.25:
                continue
            a = s[k]
            out[t, (k // 3) % 12] += a
            for o, n in offs:
                lo, hi = max(0, k + o - 1), min(len(s), k + o + 2)
                s[lo:hi] = np.maximum(0, s[lo:hi] - a * 0.8 / n)
    return out, hop / sr


def _bass_frames(y16, TU, hop_s):
    import librosa
    hop = int(round(16000 * hop_s / 8)) * 8
    C = np.abs(librosa.cqt(y16, sr=16000, hop_length=hop, fmin=librosa.note_to_hz("C1"), n_bins=48, bins_per_octave=12, tuning=TU))
    out = np.zeros((C.shape[1], 12))
    k = C.argmax(0)
    v = C.max(0)
    for t in range(C.shape[1]):
        out[t, k[t] % 12] += v[t]
    return out


# ---------------------------------------------------------------- 歌声の落ち着いた音（音階・転調用）
def stable_notes(vm, min_len=0.12, tol=0.35):
    """0.12 秒以上同じ半音で、中心から 0.35 半音以内の所: (始まり, 長さ, 音名番号)"""
    r = np.round(vm)
    ok = ~np.isnan(vm) & (np.abs(vm - r) < tol)
    out, i = [], 0
    while i < len(vm):
        if not ok[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(vm) and ok[j + 1] and r[j + 1] == r[i]:
            j += 1
        if (j - i + 1) * HOP >= min_len:
            out.append((i * HOP, (j - i + 1) * HOP, int(r[i]) % 12))
        i = j + 1
    return out


def decide(h, near=0.03, heard=0.01):
    """7 音の組の候補。よく収まる音階を候補にし、候補どうしを分ける音が実際に鳴っていれば決める"""
    share = {r: h[list(scale(r))].sum() for r in range(12)}
    best = max(share, key=share.get)
    cands = [r for r in share if share[r] >= share[best] - near]

    def beaten(r, q):
        a = h[list(scale(q) - scale(r))].sum()
        b = h[list(scale(r) - scale(q))].sum()
        return a >= heard and a >= 1.5 * b
    return [r for r in cands if not any(q != r and beaten(r, q) for q in cands)] or [best]


def _dur(vn, a, b):
    d = np.zeros(12)
    for s, l, p in vn:
        if a <= s < b:
            d[p] += l
    return d


def vocal_modulations(vn, g, L, W=6.0, STEP=2.0, MINSUNG=3.0, acc=None):
    """歌声の転調: 6 秒の枠を 2 秒ずつずらし、元のキーにない音が 2 種類以上はっきり出て、元のキーにしかない音がほぼ消えたら転調。
    acc(a, b): その区間の伴奏（和音とベース）の音の割合。歌声だけでは候補を分けられないときに使う。
    6 秒の中で 3 秒以上歌っている所だけ見る（2026-12-05: 2 秒だと、ゴールデンタイムラバーの間奏の短い掛け声（ミ・シ・レ）だけで
    C メジャーへの転調とみなされることがあった）"""
    hits, t = [], 0.0
    strong = set()   # 歌声だけで新しい音が 2 種類以上出た枠（伴奏の助けを借りていない）
    while t < L:
        d = _dur(vn, t, t + W)
        tot = d.sum()
        if tot >= MINSUNG:
            h = d / tot
            sh = {r: h[list(scale(r))].sum() for r in range(12)}
            ok = set()
            for b in sorted(sh, key=lambda r: -sh[r]):
                if b == g or sh[b] < 0.9:
                    break
                new = [p for p in scale(b) - scale(g) if d[p] >= 0.15]
                old = sum(h[p] for p in scale(g) - scale(b))
                if not (old < 0.05 and sh[b] - sh[g] >= 0.08):
                    continue
                if len(new) >= 2:
                    ok.add(b)
                    strong.add((t, b))
                elif len(new) == 1 and acc is not None:
                    # 歌声に新しい音が 1 種類しか出ないときは、同じ所の伴奏も合わせて見る（耳も歌と伴奏を一緒に聞く）。
                    # 伴奏がその音階によく収まり、歌声と伴奏を合わせて新しい音が 2 種類以上なら転調
                    # （2026-12-06: ホログラムの最後のサビは D メジャーに上がるが、歌声に C♯ が無く F♯ だけで、外れ音 G♭ として出ていた。伴奏は C♯ を鳴らしている）
                    ha = acc(t, t + W)
                    if ha is not None and ha.sum() > 0:
                        ha = ha / ha.sum()
                        if ha[list(scale(b))].sum() - ha[list(scale(g))].sum() >= 0.1:
                            new_a = [p for p in scale(b) - scale(g) if ha[p] >= 0.05]
                            if len(set(new) | set(new_a)) >= 2:
                                ok.add(b)
            if ok:
                hits.append((t, ok))
        t += STEP
    grp = []
    for t, ok in hits:
        if grp and t <= grp[-1][-1][0] + W:
            grp[-1].append((t, ok))
        else:
            grp.append([(t, ok)])
    segs = []
    for gg in grp:
        cnt = {}
        for t, ok in gg:
            for b in ok:
                cnt[b] = cnt.get(b, 0) + 1
        a0, b0 = gg[0][0], gg[-1][0] + W
        dreg = _dur(vn, a0, b0)
        dreg = dreg / max(dreg.sum(), 1e-9)
        # 同じ数なら、区間全体でその音階に収まる割合が高いほう。
        # 歌声が候補を分ける音を歌っていない（割合が同じ）なら、その区間の伴奏で収まる割合が高いほう（耳も伴奏で聞き分ける）。
        # それでも同じなら元のキーと共通の音が多いほう
        # （2026-12-05: 落花流水のラスサビは歌声に E♭ も E も無く、版の違う pyin の読みで B♭ 側と F 側が引き分けになり、
        #  共通の音が多い F 側＝D マイナーを選んでいた。伴奏は E♭ がはっきり鳴っていて G マイナー）
        hacc = acc(a0, b0) if acc else None
        b = max(cnt, key=lambda k: (cnt[k], round(dreg[list(scale(k))].sum(), 3),
                                    round(float(hacc[list(scale(k))].sum()), 3) if hacc is not None and hacc.sum() > 0 else 0.0,
                                    len(scale(k) & scale(g))))
        # 伴奏の助けを借りて見つけた枠だけの転調は、3 枠（10 秒）以上続くときだけ（2026-12-06: 伴奏を合わせて見るようにしたら、
        # Into the Sky の D♭ を歌う 8 秒だけが G♭ マイナーへの転調になった。ホログラムの最後のサビの D メジャーは 30 秒以上続く）
        if not any((tt, b) in strong for tt, _ in gg) and cnt[b] < 3:
            continue
        segs.append([a0, b, b0])
    mg = []
    for a, b, e in segs:   # 同じキーで 6 秒以内の途切れはつなぐ
        if mg and mg[-1][1] == b and a - mg[-1][2] <= W:
            mg[-1][2] = e
        else:
            mg.append([a, b, e])
    segs = mg
    for k_, sg in enumerate(segs):
        a, b, e = sg
        nxt = segs[k_ + 1][0] if k_ + 1 < len(segs) else L
        t2 = e   # 終わり: 元のキーにしかない音が戻ってくるまで広げる
        while t2 < nxt:
            d = _dur(vn, t2, t2 + W)
            tot = d.sum()
            if tot > 0 and d[list(scale(g) - scale(b))].sum() / tot >= 0.05:
                break
            t2 += STEP
        sg[2] = min(max(e, t2), nxt)
        prv = segs[k_ - 1][2] if k_ > 0 else 0.0
        old_only = scale(g) - scale(b)
        t3 = a   # 始まり: 元のキーにしかない音を 0.25 秒以上続けて歌った所か、2 秒歌わない所までさかのぼる
        # （2026-12-06: ホログラムのラスサビは 3:26 から D メジャーだが、音から音へ移る途中の短い F（0.12〜0.16 秒）で止まり、
        #  始まりが 3:34 になった。そのせいで曲の構成の推定でラスサビの頭が転調前の高さのまま比べられ、サビと分からなかった）
        while t3 - STEP >= prv:
            seg_notes = [(l, q % 12) for s0, l, q in vn if t3 - STEP <= s0 < t3]
            if any(q in old_only and l >= 0.25 for l, q in seg_notes):
                break
            if not seg_notes:   # 2 秒歌わない所（区切りの切れ目）より前へはさかのぼらない
                break
            t3 -= STEP
        # 始まりは、さかのぼった範囲で新しいキーにしかない音を最初に歌った所（範囲の頭の、どちらのキーにもある音は前の区切りの終わりのことがある）
        new_only = scale(b) - scale(g)
        first = [s for s, l, q in vn if t3 <= s < a and q % 12 in new_only]
        sg[0] = min(first) if first else a
        last = [s + l for s, l, p in vn if sg[0] <= s < sg[2]]
        sg.append(max(last) if last else sg[2])   # 表示用の終わり（最後に歌った所）
    # 始まり・終わりを広げたあと、同じキーで間が 6 秒以内の転調は 1 つにまとめる
    # （2026-12-06: 落花流水のラスサビの G マイナーが 3:08 と 3:14 の 2 つに分かれ、「!」に転調が 2 回出た）
    out = []
    for sg in segs:
        if out and out[-1][1] == sg[1] and sg[0] - out[-1][2] <= W:
            out[-1][2] = max(out[-1][2], sg[2])
            out[-1][3] = max(out[-1][3], sg[3])
        else:
            out.append(list(sg))
    return [tuple(s) for s in out]


# ---------------------------------------------------------------- 音階の道筋（どの音階で歌っているかを時間ごとに）
# 2026-12-06 作り直し（ユーザー: どの音がたくさん出てくるか・どの音で落ち着くか、全全半全全全半／全半全全半全全の並びで軸は決まる）。
# 前は「曲全体の音の数で音階を 1 つ選び、そこから外れた所を転調として探す」作りで、最初に選ぶ音階を間違えると全部崩れた
# （Opera of the wasteland: A・B メロは G♭ メジャー、サビは G♭ マイナー（A メジャーの音階）なのに、どちらでもない E メジャーの音階を選び
#  D♭ MINOR + E♭ MINOR と出た。分離のたびに B♭ MINOR も混じった）。
# 今は 24 キーすべてに、8 秒の枠ごとに点数を付け、キーを変える回数を抑えて一番点の高い道筋をたどる（同じ音階の長調・短調はまとめて 12 の音階で）。
# 点数: 歌声の音がその音階に収まる割合（8 乗して、外れた音が少しでもあると大きく下がるように）・主音を歌っている割合・
#       フレーズの最後の音が主音か・伴奏の音が音階に収まる割合と主和音（主音・3 度・5 度）の割合。
# 重みは、キーの分かっている 11 曲を何回か分離した 29 通りで、音階が 28 通りで正解・時刻で 98% 合うもの（重みを 1 段ずらしても崩れない所）を選んだ
PATH_W, PATH_STEP = 8.0, 2.0
PATH_P = dict(pw=8, fit=2.0, res=0.5, fifth=0.5, ton=1.0, achord=0.5, aw=0.5, sw=4.0, full=4.0)
PATH_SW_CAND = 2.0   # 転調の候補を拾うときのキーを変える重さ（小さいほど変えやすい）
OLD_RATIO = 0.25    # 本物の転調で、元のキーにしかない音の割合が、新しいキーにしかない音の割合の何倍未満か
ACC_MOVE = 0.0      # 本物の転調で、伴奏が新しいキーにどれだけ多く収まるか（新しいキーの割合 − 元のキーの割合）


def _end_notes(vn):
    """同じ高さですき間なく続く音をまとめ、区切りの最後の音（後ろに 0.3 秒以上の間か、0.8 秒以上伸ばした音）に印を付ける"""
    al = []
    for s, d, p in vn:
        if al and al[-1][2] == p and s - (al[-1][0] + al[-1][1]) < 0.06:
            al[-1] = (al[-1][0], s + d - al[-1][0], p)
        else:
            al.append((s, d, p))
    return [(s, d, p, d >= 0.8 or i + 1 == len(al) or al[i + 1][0] - (s + d) >= 0.3) for i, (s, d, p) in enumerate(al)]


def scale_path(M, vn, wv, wa, P=PATH_P):
    """[(始まり, 終わり, 音階（長調の主音で呼ぶ番号）)]"""
    L = M["dur"]
    nt = _end_notes(vn)
    ts = np.arange(0, L, PATH_STEP)
    SC = np.zeros((24, 12))
    TON = np.zeros((24, 12))
    FIF = np.zeros((24, 12))
    TRI = np.zeros((24, 12))
    for i in range(24):
        t, minor = i % 12, i >= 12
        r = (t + 3) % 12 if minor else t
        SC[i, list(scale(r))] = 1
        TON[i, t] = 1
        FIF[i, (t + 7) % 12] = 1
        TRI[i, [t, (t + (3 if minor else 4)) % 12, (t + 7) % 12]] = 1
    E = np.zeros((len(ts), 24))
    for k, c in enumerate(ts):
        a, b = c - PATH_W / 2, c + PATH_W / 2
        h = np.zeros(12)
        e = np.zeros(12)
        for s, d, p, end in nt:
            if a <= s < b:
                h[p] += d
                if end:
                    e[p] += d
        ha = _acc_hist(M, max(0.0, a), min(b, L))
        sv = np.zeros(24)
        if h.sum() > 0:
            hv = h / h.sum()
            sv = P["fit"] * (SC @ hv) ** P["pw"] + P["ton"] * (TON @ hv)
            if e.sum() > 0:
                ev = e / e.sum()
                sv = sv + P["res"] * (TON @ ev + P["fifth"] * (FIF @ ev))
        sa = np.zeros(24)
        if ha.sum() > 0:
            sa = P["fit"] * (SC @ ha) ** P["pw"] + P["achord"] * (TRI @ ha)
        vw = wv * min(1.0, h.sum() / P["full"])   # 歌っている長さが短い枠は歌声を軽く
        aw = wa * P["aw"]
        E[k] = (vw * sv + aw * sa) / max(vw + aw, 1e-9)
    scale_path.last = (ts, E)   # 24 キーの点数（judge で曲全体の長調・短調にも使う）
    # 同じ音階の長調・短調は、点の高いほうをその音階の点にする（長調・短調は後で決める）
    E12 = np.maximum(E[:, :12], E[:, 12:][:, [(r + 9) % 12 for r in range(12)]])
    n = len(ts)
    D = E12[0].copy()
    Bk = np.zeros((n, 12), int)
    for i in range(1, n):
        b = int(D.argmax())
        sw = D[b] - P["sw"]
        stay = D >= sw
        Bk[i] = np.where(stay, np.arange(12), b)
        D = np.where(stay, D, sw) + E12[i]
    k = int(D.argmax())
    seq = [k]
    for i in range(n - 1, 0, -1):
        k = int(Bk[i, k])
        seq.append(k)
    seq = seq[::-1]
    segs = []
    for t, r in zip(ts, seq):
        if segs and segs[-1][2] == r:
            segs[-1][1] = t + PATH_STEP
        else:
            segs.append([float(t), float(t + PATH_STEP), r])
    return [(a, min(b, L), r) for a, b, r in segs]


# ---------------------------------------------------------------- 耳に近い音の読み（長調・短調と外れ音用）
P = dict(PASS=0.5, PT=True, MOVE=5, CHROMD=0.6, CARRY_MIN=0.12, AMBIG=0.25, RW=0.3, SUB=0.05)


QUIET_DB = 25.0
DIP_MAX = 0.3
DIP_HOLD = 0.3
DIP_HOLD_C = 0.25
QUIET_BACK = 12.0   # 小さくなった後、歌が戻ったとみなす大きさ（周りの一番大きい所から 13dB 以内）
SCOOP_STAY = 0.2   # 跳んだ先の取りそこねとみなす、ずれた高さにとどまる長さの上限（秒）
SCOOP_OVER = 0.12  # 行き過ぎて戻る所とみなす長さの上限（秒。文字の歌い出しがないときだけ）
GLIDE_MAX = 0.3    # しゃくりの途中とみなす長さの上限（秒）
GLIDE_LEAN = 0.3   # その音の真ん中から次の音の側へ寄っている量（半音）
NAN_NEIGH = True   # 高さが取れないまま声が続く所で、隣の音へ移ったのを成分で見る
TAIL_HOLD = 0.3   # 区切りの最後で前の音より 1〜2 半音下がる所を「声の抜き」として前の音に含めるのは、その高さに止まっている長さがこれ未満のときだけ（止まって伸ばした音は歌った音）
FLICK_DUR = 0.16  # 行き過ぎた所の長さ（ここまで）
GLIDE_DIR = True  # しゃくりの途中とみなすのは、次の音の向き（または手前から次への途中）にずれているときだけ
NAN_SPAN = 5.0    # 高さが取れない所を、手前と次の間の音階の音で埋めてよい、手前と次の高さの差の上限（半音）
TR_BREAK = True   # 途切れる前の動いている途中は前の音に含める
TR_NEAR = True    # 動いている途中は、手前と行き先の近い方の音に含める（手前に近い間は手前の音）
SILENT_DB = 50.0  # 曲の歌の大きさよりこれ以上小さい音はバーにしない（雑音）
SUB_MAX = 63      # 下の音の読み違いとして 1 オクターブ以上上げてよい、読んだ高さの上限（MIDI。63 = E♭4）
ECHO_DB = 10.0     # 響き（ディレイ）とみなす、前後の歌より小さい量（dB）
FLICK_MAX = 0.13   # 前の音の終わりの跳ねとみなす、跳ねた高さにとどまる長さの上限（秒）
SCOOP_LEAP = 4    # 取りそこねを見る跳び（半音）
RISE_DB = 6.0   # 高さが取れない間に音量が大きく上がる所は、新しい文字の歌い出し（手前の高さを伸ばさない）


def read_notes(m, root, onsets, loud_db, cqt, short=0.10, gap=0.3, carry=0.3, hold_drop=6.0, fc=None, tu=0.0):
    """歌声の高さの並びを、耳・譜面に近い 1 音ずつの (始まり, 長さ, 高さ) にする。
    - 音階の 7 音のうち近い音に寄せる。高さが動いている途中の音階の外の高さは、行き着いた先の音に含める
    - 止まっていて音階から 0.6 半音より離れた音は、音階の外の半音のまま数える
    - 新しい文字を手前の高さのまま歌い出してすぐ移る所は、移った先の音に含める
    - しゃくり（0.1 秒未満）は次の音、区切りの最後の声の抜き・短い跳ねは前の音に含める
    - 音量が下がらないまま高さだけ取れない所は、手前と次の音のどちらの成分が強いかで決める"""
    sc = sorted({(root + i) % 12 for i in MAJ})
    cand = np.array([o * 12 + p for o in range(2, 9) for p in sc])
    m = m.copy()
    onf = set(int(round(t / HOP)) for t in onsets)
    L_ = loud_db[:len(m)]
    _ok = m[~np.isnan(m)]
    tu0 = float(np.median(_ok - np.round(_ok))) if len(_ok) else 0.0   # 歌の高さの、ちょうどの音からのずれ（チューニング）
    lm = None
    # 前後の歌っている所より 25dB 以上小さい所（伸ばした音の残り・響きのかすかな高さ）は、歌っていない所として扱う
    # （聞くと、小さな残りの間は声が止まっていて、次の文字の歌い出しは大きくなった所から聞こえる）
    if QUIET_DB is not None and len(L_) == len(m):
        W = int(round(1.5 / HOP))
        from scipy.ndimage import maximum_filter1d
        lm = maximum_filter1d(np.where(np.isnan(m), -120.0, L_), size=2 * W + 1, mode="nearest")
        # 一度小さくなったら、はっきり大きくなる（周りの一番大きい所から 13dB 以内に戻る）までは小さいままとみなす（境目のちらつきで音を細切れにしない）
        # 消すのは、直前に歌っていた音と違う高さのかすかな音だけ（伸ばした音の残りは、その音の続きとして残す）
        quiet, last = False, np.nan
        for t in range(len(m)):
            if L_[t] < lm[t] - QUIET_DB:
                quiet = True
            elif L_[t] > lm[t] - QUIET_DB + QUIET_BACK:
                quiet = False
            if not quiet:
                if not np.isnan(m[t]):
                    last = m[t]
            elif not np.isnan(m[t]) and not abs(m[t] - last) < 0.75:
                m[t] = np.nan
    i = 1
    while i < len(m):
        if np.isnan(m[i]) and not np.isnan(m[i - 1]):
            j = i
            base = L_[max(0, i - 5):i].max()
            while j < len(m) and j < len(L_) and np.isnan(m[j]) and j - i < 20 and L_[j] >= base - hold_drop and (RISE_DB is None or L_[j] <= base + RISE_DB) and j not in onf:
                j += 1
            if j < len(m) and j > i:
                nxtv = m[j] if not np.isnan(m[j]) else None
                def sal(p, t):
                    v = 0
                    for h, w in ((1, 1), (2, .8), (3, .6), (4, .5)):
                        for o in (-12, 0, 12):
                            k = int(round((p + o + 12 * np.log2(h) - 36) * 3))
                            if 0 <= k < cqt.shape[0] and t < cqt.shape[1]:
                                v += w * cqt[k, t] / 3
                    return v
                if nxtv is not None and abs(nxtv - m[i - 1]) >= 0.5:
                    # 候補は手前と次の高さ、その間にある音階の音（間を順に歌った音のことがある。落花流水（TV）0:59 の A→A♭→G♭）
                    lo_, hi_ = sorted((m[i - 1], nxtv))
                    # （間を順に歌うのは近い音どうしの間だけ。オクターブ近く離れた所は高さの読み違い（倍音・下の音）を挟んでいる）
                    cands = [m[i - 1], nxtv] + ([float(c) for c in cand if lo_ + 0.5 < c + tu0 < hi_ - 0.5] if hi_ - lo_ <= NAN_SPAN else [])
                    for t in range(i, j):
                        m[t] = max(cands, key=lambda c: (sal(c, t), c == m[i - 1]))
                elif nxtv is None and NAN_NEIGH:
                    # 次の高さが分からないまま声が続く所: 手前の高さを伸ばすが、すぐ隣（2 半音以内）の音階の音の成分の方が
                    # はっきり強い（1.5 倍以上）所は、その音へ移って歌っている（落花流水（TV）0:59 の A→A♭）
                    pv = m[i - 1]
                    nb = [float(c) for c in cand if 0.5 < abs(c + tu0 - pv) <= 2.5]
                    for t in range(i, j):
                        s0 = sal(pv, t)
                        best = max(nb, key=lambda c: sal(c + tu0, t)) if nb else None
                        m[t] = best + tu0 if best is not None and sal(best + tu0, t) > 1.5 * s0 else pv
                else:
                    m[i:j] = m[i - 1]
            i = j if j > i else i + 1
        else:
            i += 1
    q = np.full(len(m), -1)
    ok = ~np.isnan(m)
    q[ok] = cand[np.abs(m[ok][:, None] - cand[None, :]).argmin(1)]
    dist = np.full(len(m), 9.0)
    dist[ok] = np.abs(m[ok] - q[ok])
    mm = np.where(ok, m, np.nan)
    sl = np.zeros(len(m))
    for t in range(2, len(m) - 2):
        w = mm[t - 2:t + 3]
        w = w[~np.isnan(w)]
        sl[t] = (w.max() - w.min()) / (4 * HOP) if len(w) >= 2 else 99
    stay = ok & (dist > P["PASS"]) & (sl <= P["MOVE"])
    far = stay & (dist > P["CHROMD"])
    q[far] = np.round(m[far]).astype(int)
    tr = ok & (dist > P["PASS"]) & (sl > P["MOVE"])

    def leap_hold(i, j):
        # 前後の音のどちらからも 5 半音以上、同じ側へ跳んだ高さに 0.1 秒以上（0.7 半音の幅の中で）止まる所は、短くても歌った音
        # （移っていく途中の高さは前後の音の間にあり、しゃくりは着く音のすぐそばにあるので、どちらでもない）。
        # 前後と 1 オクターブ違いの同じ音は、高さの読み違いなので入れない
        # （2026-12-24: FIRE BIRD 4:31 は F# に 0.14 秒止まるのに前の C に含め、同じメロディの 1:30 だけ F# を外れ音にしていた）
        if fc is None:
            return None
        a, b = i, j + 1
        while a > 0 and ok[a - 1] and np.ptp(m[a - 1:b]) <= 0.7:
            a -= 1
        while b < len(m) and ok[b] and np.ptp(m[a:b + 1]) <= 0.7:
            b += 1
        if b - a < 5:
            return None
        lv = float(np.median(m[a:b]))
        w0, w1 = m[max(0, a - 15):max(0, a - 1)], m[b + 1:b + 15]
        w0, w1 = w0[~np.isnan(w0)][-5:], w1[~np.isnan(w1)][2:7]
        if len(w0) < 3 or len(w1) < 3:
            return None
        d0, d1 = float(np.median(w0)) - lv, float(np.median(w1)) - lv
        if d0 * d1 <= 0 or min(abs(d0), abs(d1)) < 5:
            return None
        if any(abs((d + 6) % 12 - 6) < 0.7 for d in (d0, d1)):
            return None
        # その高さの声が実際に一番強く鳴っている（8 割以上の時刻で、基音と倍音 5 つの強さが一番の音名）時だけ。
        # 高さの読み違いは、その高さの音が鳴っていない（FIRE BIRD 0:07・4:11 の D♭ は 0 割、4:31・2:44 の F# は 10 割）
        p = int(np.round(lv))
        def top(t):
            best = (-1.0, None)
            for c in range(50, 86):
                v = 0.0
                for h in range(1, 6):
                    x = int(round((c + tu + 12 * np.log2(h) - 36) * 10))
                    if x - 3 < 0 or x + 4 > fc.shape[0]:
                        break
                    v += fc[x - 3:x + 4, max(0, t - 1):t + 2].max() / h ** 0.5
                best = max(best, (v, c % 12))
            return best[1]
        if np.mean([top(t) == p % 12 for t in range(a, min(b, fc.shape[1]))]) < 0.8:
            return None
        return a, b, p
    i = 0
    while i < len(m):
        if not ok[i] or tr[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(m) and ok[j + 1] and not tr[j + 1] and q[j + 1] == q[i]:
            j += 1
        if P["PT"] and j - i + 1 < 4 and ((i > 0 and tr[i - 1]) or (j + 1 < len(m) and tr[j + 1])):
            pl = leap_hold(i, j)
            if pl is not None:
                tr[pl[0]:pl[1]] = False
                q[pl[0]:pl[1]] = pl[2]
                i = pl[1]
                continue
            tr[i:j + 1] = True
        i = j + 1
    i = 0
    while i < len(m):
        if not tr[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(m) and tr[j + 1]:
            j += 1
        k = j + 1
        while k < len(m) and k <= j + 6 and not ok[k]:
            k += 1
        tgt = q[k] if k < len(m) and ok[k] and not tr[k] else (q[i - 1] if i > 0 and ok[i - 1] else -1)
        # 動いている途中のあとで声が途切れる所は、前の音の終わりの抜け（落とし）。次の音の頭ではない（落花流水 0:09 の D♭ の終わりの下がり）
        if TR_BREAK and k > j + 1 and i > 0 and ok[i - 1] and not tr[i - 1]:
            tgt = q[i - 1]
        q[i:j + 1] = tgt
        # 行き先と逆の向きへ動いている（前の音から抜けていく）ときだけ（10 半音以上離れた行き先は、読み取りが 1 オクターブずれていることがあるので、オクターブを除いた向き）
        away = i > 0 and ok[i - 1] and ok[i] and (m[min(j, i + 2)] - m[i - 1]) * np.sign((((tgt - q[i - 1] + 6) % 12) - 6) if abs(tgt - q[i - 1]) >= 10 else (tgt - q[i - 1])) <= -0.3
        if TR_NEAR and away and not tr[i - 1] and tgt >= 0 and tgt != q[i - 1]:
            # 動いている途中の 1 こまずつ、手前の音と行き先の音の近い方に含める（前の音から下がり始めた所は前の音の終わり）
            for t in range(i, j + 1):
                if ok[t] and abs(m[t] - q[i - 1]) < abs(m[t] - tgt):
                    q[t] = q[i - 1]
                else:
                    break
        i = j + 1
    _dbg = os.environ.get('RNDBG')
    if _dbg:
        _a, _b = [int(round(float(x) / HOP)) for x in _dbg.split(',')]
        print('m ', [None if np.isnan(x) else round(float(x), 1) for x in m[_a:_b]])
        print('q ', list(q[_a:_b]))
    runs, i = [], 0
    while i < len(q):
        if q[i] < 0:
            i += 1
            continue
        j = i
        while j + 1 < len(q) and q[j + 1] == q[i]:
            j += 1
        runs.append([i * HOP, (j + 1) * HOP, int(q[i])])
        i = j + 1
    on = np.asarray(onsets)
    if len(on):
        sp = []
        for r in runs:
            st = r[0]
            for t in [t for t in on if r[0] + 0.04 < t < r[1] - 0.04]:
                sp.append([st, t, r[2]])
                st = t
            sp.append([st, r[1], r[2]])
        runs = sp
        k = 1
        while k + 1 < len(runs):
            a, b, c = runs[k - 1], runs[k], runs[k + 1]
            near = np.any(np.abs(on - b[0]) <= 0.03) or (b[0] - a[1] >= 0.03)
            if (near and b[2] == a[2] and a[1] - a[0] >= P["CARRY_MIN"] and b[1] - b[0] <= carry and c[0] - b[1] <= 0.08
                    and c[2] != b[2] and (c[1] - c[0]) >= (b[1] - b[0]) * 0.8):
                c[0] = b[0]
                runs.pop(k)
                continue
            k += 1

    def merge(runs):
        out = []
        for k, r in enumerate(runs):
            dur = r[1] - r[0]
            nxt = runs[k + 1] if k + 1 < len(runs) else None
            cont_next = nxt is not None and nxt[0] - r[1] < 0.06
            cont_prev = out and r[0] - out[-1][1] < 0.06
            if dur < short and cont_next:
                nxt[0] = r[0]
                continue
            if dur < short and cont_prev:
                out[-1][1] = r[1]
                continue
            if cont_prev and (nxt is None or nxt[0] - r[1] >= gap) and (TAIL_HOLD is None or held(r) < TAIL_HOLD) and ((0 < out[-1][2] - r[2] <= 2 and dur <= (out[-1][1] - out[-1][0]) * 1.5)
                                                                       or (0 < abs(out[-1][2] - r[2]) <= 2 and dur < 0.15)):
                out[-1][1] = r[1]
                continue
            if out and out[-1][2] == r[2] and r[0] - out[-1][1] < 0.06 and not (len(r) > 3 and r[3]):
                out[-1][1] = r[1]
                continue
            out.append(list(r))
        return out
    # 同じ高さの 2 つの音（手前は 0.15 秒以上伸ばした音）の間で、0.3 秒以内だけ半音下がって、新しい文字の歌い出し・音量のへこみなしに元の高さへ戻る所は、
    # 戻った先の音の歌い出しとして聞こえる（下がった所は戻る音の頭に含め、手前の音とは別の音にする）
    def reart(b, c):
        # 戻る所で音量が 4dB 以上へこむのは、文字を言い直した（別の音として歌った）所
        i0, i1 = int(round(b[0] / HOP)), int(round(c[1] / HOP))
        j = int(round(c[0] / HOP))
        lv = np.median(L_[i0:i1]) if i1 > i0 else -120
        return L_[max(0, j - 2):j + 3].min() < lv - 4

    def held(r):
        # その高さ（0.5 半音以内）にとどまっている長さ
        v = m[int(round(r[0] / HOP)):int(round(r[1] / HOP))]
        v = v[~np.isnan(v)]
        return np.sum(np.abs(v - r[2]) < 0.5) * HOP

    def flicks(runs):
        # 前の音から次の文字の高さを通り越して一瞬（0.16 秒未満）1〜2 半音行き過ぎ、すぐ新しい文字を歌い出す所は、
        # 前の音の終わりの跳ね（耳には前の音のまま）。前の音に含める（落花流水 2:45 の F♯→（A に 0.1 秒）→G♯ の文字→A）
        on_ = np.asarray(onsets)
        k = 1
        while k + 1 < len(runs):
            a, b, c = runs[k - 1], runs[k], runs[k + 1]
            # 次の文字の高さ（c）を通り越して 1〜2 半音行き過ぎた所だけ（a と b の間に c がある）
            peak = (a[2] < c[2] < b[2] or a[2] > c[2] > b[2]) and abs(b[2] - c[2]) <= 2
            if (peak and held(b) < FLICK_MAX and b[1] - b[0] <= FLICK_DUR + HOP / 2 and b[0] - a[1] < 0.06 and c[0] - b[1] < 0.06
                    and len(on_) and np.any(np.abs(on_ - c[0]) <= 0.04)):
                a[1] = b[1]
                runs.pop(k)
                continue
            k += 1
        return runs

    def dips(runs):
        on_ = np.asarray(onsets)
        k = 1
        while k + 1 < len(runs):
            a, b, c = runs[k - 1], runs[k], runs[k + 1]
            if (a[2] == c[2] and c[2] - b[2] == 1 and b[1] - b[0] <= DIP_MAX + HOP / 2 and held(a) >= DIP_HOLD and held(c) >= DIP_HOLD_C
                    and b[0] - a[1] < 0.06 and c[0] - b[1] < 0.08
                    and not (len(on_) and np.any(np.abs(on_ - c[0]) <= 0.06)) and not reart(b, c)):
                runs[k + 1] = [b[0], c[1], c[2], True]
                runs.pop(k)
                continue
            k += 1
        return runs

    prev = None
    while prev != len(runs):
        prev = len(runs)
        runs = merge(runs)
    def scoops(runs):
        # 大きく跳んだ（4 半音以上）先で、次の音から 1〜2 半音ずれた高さに少しだけとどまって次の音へ移る所は、
        # 跳んだ先の音を取りそこねて直した所（耳には次の音に聞こえる）。ずれた所は次の音の頭に含める
        # - 届かなかった（跳んだ向きのまま次の音へ）: 0.2 秒未満（落花流水 2:06 の C♯→F♯→G）
        # - 行き過ぎた（逆へ戻る）: 0.12 秒未満で、戻る所に新しい文字の歌い出しがないとき（落花流水 2:06 の F♯→B→C♯）
        #   （0.12 秒以上なら 8 分音符で歌った音のことがある。落花流水 0:59 の C♯→A→G♯）
        # 上へ跳ぶ・下へ跳ぶのどちらも同じ。声が途切れずに跳んだときだけ（途切れた後は新しい歌い出しで、取りそこねではない）
        on_ = np.asarray(onsets)
        k = 1
        while k + 1 < len(runs):
            a, b, c = runs[k - 1], runs[k], runs[k + 1]
            i0, i1 = int(round(b[0] / HOP)), int(round(b[1] / HOP))
            v = m[i0:i1]
            stay = np.sum(np.abs(v[~np.isnan(v)] - b[2]) < 0.5) * HOP
            same = (b[2] - a[2]) * (c[2] - b[2]) > 0   # 跳んだ向きのまま次の音へ（届かなかった）か、逆へ戻る（行き過ぎた）か
            new_syl = len(on_) and np.any(np.abs(on_ - c[0]) <= 0.04)
            if (abs(a[2] - b[2]) >= SCOOP_LEAP and b[0] - a[1] < 0.06 and 1 <= abs(c[2] - b[2]) <= 2 and c[0] - b[1] < 0.06
                    and ((same and stay < SCOOP_STAY) or (not same and stay < SCOOP_OVER and not new_syl))):
                runs[k + 1] = [b[0], c[1], c[2]] + list(c[3:])
                runs.pop(k)
                continue
            k += 1
        return runs

    def glides(runs):
        # 次の音と半音違いの短い所で、高さがその音の真ん中から 0.3 半音以上ずれていて（どの音にも止まっていない）、
        # 新しい文字の歌い出しなしに、それより長く伸ばす次の音へ着く所は、次の音へしゃくり上げる（落とし込む）途中（耳には次の音に聞こえる）。
        # 落花流水 1:21「B」の頭の 69.6（A と B♭ の間）→B。上から下りてくる場合も同じ。
        # 次の音の方が短いときは入れない（0:59 の A(8分)→G♯(8分) のように、どちらも歌った音のことがある）
        on_ = np.asarray(onsets)
        k = 0
        while k + 1 < len(runs):
            b, c = runs[k], runs[k + 1]
            i0, i1 = int(round(b[0] / HOP)), int(round(b[1] / HOP))
            v = m[i0:i1]
            v = v[~np.isnan(v)]
            lean = abs(np.median(v) - b[2]) if len(v) else 0
            # ずれている向きが、次の音の方か、手前の音から次の音へ移る途中（手前と次の間）のときだけ
            # （次の音と逆の向きにずれて止まっているのは、その高さで歌った音）
            med = float(np.median(v)) if len(v) else b[2]
            pv = runs[k - 1] if k > 0 and b[0] - runs[k - 1][1] < 0.06 else None
            toward = (med - b[2]) * (c[2] - b[2]) > 0 or (pv is not None and min(pv[2], c[2]) < med < max(pv[2], c[2]))
            if GLIDE_DIR and not toward:
                lean = 0
            if (abs(c[2] - b[2]) == 1 and b[1] - b[0] <= GLIDE_MAX + HOP / 2 and c[0] - b[1] < 0.1 and lean >= GLIDE_LEAN and c[1] - c[0] >= b[1] - b[0]
                    and not (len(on_) and np.any(np.abs(on_ - c[0]) <= 0.04))):
                runs[k + 1] = [b[0], c[1], c[2]] + list(c[3:])
                runs.pop(k)
                continue
            k += 1
        return runs

    def echoes(runs):
        # 前後の歌より ECHO_DB 以上小さい短い所で、0.6 秒以内の手前に同じ高さを歌っている所は、
        # 手前の歌の響き（ディレイ）が聞こえているだけで、歌った音ではない（落花流水 2:41 の -31dB の A。前後は -17dB）
        out = []
        lv = [np.median(L_[int(round(r[0] / HOP)):max(int(round(r[0] / HOP)) + 1, int(round(r[1] / HOP)))]) for r in runs]
        for k, r in enumerate(runs):
            if r[1] - r[0] <= 0.3 and 0 < k < len(runs) - 1:
                pv, nx = runs[k - 1], runs[k + 1]
                near = r[0] - pv[1] < 0.3 and nx[0] - r[1] < 0.3
                quiet = lv[k] < lv[k - 1] - ECHO_DB and lv[k] < lv[k + 1] - ECHO_DB
                same = any(q[2] == r[2] and 0 < r[0] - q[1] <= 0.6 for q in runs[max(0, k - 4):k])
                if near and quiet and same:
                    continue
            out.append(r)
        return out

    def _p(tag):
        if _dbg:
            print(tag, [(round(r[0], 2), round(r[1], 2), r[2]) for r in runs if r[1] > _a * HOP and r[0] < _b * HOP])
    _p('merged')
    if ECHO_DB is not None:
        runs = echoes(runs)
    _p('echo')
    if FLICK_MAX is not None:
        runs = flicks(runs)
    _p('flicks')
    if DIP_MAX is not None:
        runs = dips(runs)
    _p('dips')
    if SCOOP_STAY is not None:
        runs = scoops(runs)
    _p('scoops')
    if GLIDE_MAX is not None:
        runs = glides(runs)
    _p('glides')
    prev = None
    while prev != len(runs):
        prev = len(runs)
        runs = merge(runs)
    notes, prev_end = [], -1e9
    for r in runs:
        if r[1] - r[0] < short:
            continue
        start = prev_end if 0 < r[0] - prev_end < gap else r[0]
        if lm is not None and start == r[0]:
            # 静かな所のあとの歌い出しは、高さが取れる前でも音量がはっきり上がった所（子音）から始まって聞こえる
            a = int(round(r[0] / HOP))
            k = a
            while k - 1 >= 0 and a - (k - 1) <= int(round(0.12 / HOP)) and np.isnan(m[k - 1]) and L_[k - 1] > lm[k - 1] - QUIET_DB + QUIET_BACK:
                k -= 1
            start = max(k * HOP, prev_end)
        notes.append((start, r[1] - start, r[2]))
        prev_end = r[1]
    return notes


def fix_subharmonic(notes, C, tune, base=36):
    """読んだ高さに成分がほとんどなく、1 オクターブ上・1 オクターブ＋5 度上・2 オクターブ上に強い成分があれば、そちらに直す
    （高い声（ラ♭5 など）を、測り方が 3 分の 1 の高さで拾うことがある）"""
    out = []
    for s, d, p in notes:
        a = int(round(s / HOP))
        b = max(a + 1, int(round((s + d) / HOP)))
        X = C[:, a:b].mean(1)

        def E(q):
            k = int(round((q + tune - base) * 10))
            return X[max(0, k - 3):k + 4].max() if 0 <= k < len(X) else 0.0
        cands = {q: E(q) for q in (p + 12, p + 19, p + 24)}
        best = max(cands, key=cands.get)
        # 読んだ高さが E4 以上なら直さない（その高さの声はふつうに歌える高さ。15 曲で RMVPE と比べると、E4 以上を上げた 15 音のうち
        # 14 音は元の高さが正しかった（ホロスコープ 1:56・3:16 の G4 を G5 にしていた）。上げて正しかったのは D♯4 以下がほとんど）
        low = SUB_MAX is None or p <= SUB_MAX
        out.append((s, d, best) if low and cands[best] > 0 and E(p) < P["SUB"] * cands[best] else (s, d, p))
    return out


def refine_notes(notes, m, root, C, tune, base=36):
    """高さが音階の 2 音の間であいまいな音だけ、基音と 2 倍音の成分が同じ音を指すときにその音に決め直す"""
    sc = [(root + i) % 12 for i in MAJ]
    out = []
    for s, d, p in notes:
        if p % 12 not in sc:
            out.append((s, d, p))
            continue
        a = int(round(s / HOP))
        b = max(a + 1, int(round((s + d) / HOP)))
        v = m[a:b]
        v = v[~np.isnan(v)]
        # 真ん中の高さは、その音の高さの近く（1 半音以内）だけで測る（新しい文字を手前の高さで歌い出してすぐ移った所や、
        # しゃくりの途中を含めると、前の音に引っ張られる。落花流水（TV）0:23 の F♯→G♯ の G♯ が G♭ になっていた）
        w = v[np.abs(v - p) <= 1.0]
        if len(w) >= 3:
            v = w
        center = np.median(v) if len(v) else p
        below = [c for c in range(int(np.floor(center)) - 3, int(np.floor(center)) + 1) if c % 12 in sc and c <= center]
        above = [c for c in range(int(np.ceil(center)), int(np.ceil(center)) + 4) if c % 12 in sc and c > center]
        cands = ([max(below)] if below else []) + ([min(above)] if above else [])
        if not cands or min(abs(c - center) for c in cands) <= P["AMBIG"]:
            out.append((s, d, p))
            continue
        X = C[:, a:b].mean(1)

        def sal(c, h):
            k = (c + tune + 12 * np.log2(h) - base) * 10
            lo, hi = int(round(k - P["RW"] * 10)), int(round(k + P["RW"] * 10))
            return X[lo:hi + 1].max() if 0 <= lo and hi < len(X) else 0
        b1 = max(cands, key=lambda c: sal(c, 1))
        b2 = max(cands, key=lambda c: sal(c, 2))
        out.append((s, d, b1 if b1 == b2 else p))
    return out


def ear_notes(M, root):
    nt = read_notes(M["vm"], root, M["ONS"], M["LD"], M["CQ"], fc=M.get("FC"), tu=float(M.get("TU", 0.0)))
    nt = fix_subharmonic(nt, M["FC"], M["TU"])
    nt = refine_notes(nt, M["vm"], root, M["FC"], M["TU"])
    if SILENT_DB is not None:
        # 曲の歌の大きさ（大きい方から 5%）より SILENT_DB 以上小さい音は、歌っていない所の雑音（前奏の静かな所の漏れ）。バーにしない
        L = M["LD"]; vm = M["vm"][:len(L)]
        v = L[:len(vm)][~np.isnan(vm)]
        if len(v):
            ref = np.percentile(v, 95)
            nt = [(s, d, p) for s, d, p in nt
                  if np.median(L[int(round(s / HOP)):max(int(round(s / HOP)) + 1, int(round((s + d) / HOP)))]) >= ref - SILENT_DB]
    return nt



_BARLOG = None


def bar_notes(M, root):
    """画面のバー: 判定と同じ音（ear_notes）を、歌声の高さに合わせ直したもの。
    歌声の高さが 0.1 秒以上はっきり止まっている（前後 0.04 秒で 0.4 半音以内）のに、バーと 0.6 半音以上違う所は、
    その部分のバーを歌声の高さにする。ただし、耳で聞くと前後の音に聞こえる所（ユーザーが譜面で教えた聞こえ方）は直さない:
    - 新しい文字の頭で、声がまだ前の音の高さ（または前の音とこの音の間）に残っている所（0.3 秒以内。落花流水 2:41 の「シ」）
    - 音の終わりで一瞬（0.16 秒未満）だけ別の高さに触れて、すぐ次の文字を歌い出す所（落花流水 2:45 の F♯→A→G♯）
    - 同じ高さの音の途中で 0.3 秒以内だけ半音上下して戻る所（ビブラート。落花流水 0:54・2:16 の A–A♭–A。譜面は A）
    - 周りの歌より 10dB 以上小さい所（手前の歌の響き）"""
    nt = ear_notes(M, root)
    vm = M["vm"]
    ok_ = vm[~np.isnan(vm)]
    tu = float(np.median(ok_ - np.round(ok_))) if len(ok_) else 0.0
    on = np.asarray(M["ONS"])
    n = len(vm)
    st = np.zeros(n, bool)
    for t in range(2, n - 2):
        w = vm[t - 2:t + 3]
        st[t] = not np.isnan(w).any() and w.max() - w.min() <= 0.4
    out = []
    for k, (s, d, p) in enumerate(nt):
        a, b = int(round(s / HOP)), min(n, int(round((s + d) / HOP)))
        pv = nt[k - 1] if k > 0 else None
        nx = nt[k + 1] if k + 1 < len(nt) else None
        lab = np.full(b - a, p, dtype=float)
        t = a
        while t < b:
            if not (st[t] and abs(vm[t] - tu - p) >= 0.6):
                t += 1
                continue
            q = int(round(vm[t] - tu))
            j = t
            while j < b and st[j] and abs(vm[j] - tu - q) < 0.6:
                j += 1
            # 止まっている所の前後で同じ高さにいるこまも含める
            i0 = t
            while i0 - 1 >= a and not np.isnan(vm[i0 - 1]) and abs(vm[i0 - 1] - tu - q) < 0.5:
                i0 -= 1
            j1 = j
            while j1 < b and not np.isnan(vm[j1]) and abs(vm[j1] - tu - q) < 0.5:
                j1 += 1
            dur = (j1 - i0) * HOP
            t0, t1 = i0 * HOP, j1 * HOP
            keep = dur < 0.1
            why = '0.1秒未満' if keep else ''
            # 文字の頭で前の音の高さに残っている所
            if pv is not None and min(pv[2], p) <= q <= max(pv[2], p) and t1 - s <= 0.35 and pv[0] + pv[1] >= s - 0.06:
                keep, why = True, '文字の頭'
            # 音の終わりで一瞬触れる所（次の文字がすぐ始まる）
            if nx is not None and dur < 0.16 and s + d - t1 <= 0.04 and len(on) and np.any(np.abs(on - nx[0]) <= 0.06):
                keep, why = True, '終わりの一瞬'
            # 音の途中で半音上下に揺れて元の高さへ戻る所（ビブラート・A–A♭–A のような下がり。耳には元の音）
            # 手前の音が同じ高さで続いている所の頭も同じ（下がった所は戻る音の頭に含めてある）
            back = np.any(np.abs(vm[j1:b] - tu - p) < 0.5)
            mid = t0 - s >= 0.1 or (pv is not None and pv[2] == p and pv[0] + pv[1] >= s - 0.06)
            if abs(q - p) == 1 and dur <= 0.3 and mid and back:
                keep, why = True, '揺れて戻る'
            # 前後の歌より 10dB 以上小さい所（手前の歌の響き。落花流水 2:41 の -31dB の A）
            L_ = M["LD"]
            if np.median(L_[i0:j1]) < L_[a:b].max() - 10:
                keep, why = True, '響き'
            if _BARLOG is not None:
                _BARLOG.append((round(t0, 2), round(t1, 2), p, q, why if keep else ''))
            if not keep:
                lab[i0 - a:j1 - a] = q
            t = max(j1, t + 1)
        # 同じ高さが続く所ごとに 1 本のバーにする
        i = 0
        while i < len(lab):
            j = i
            while j < len(lab) and lab[j] == lab[i]:
                j += 1
            ps, pe = s if i == 0 else (a + i) * HOP, s + d if j == len(lab) else (a + j) * HOP
            if pe > ps:
                out.append((ps, pe - ps, int(lab[i])))
            i = j
        if b - a <= 0:
            out.append((s, d, p))
    return out


def voice_notes(M, root=None):
    """画面のバー: 歌声の高さ（M["rm"] の RMVPE。読めない所は pyin）をそのまま 1 音ずつに切ったもの（音を整える決まりは使わない）。
    - 高さは、曲のチューニングのずれを除いて一番近い半音
    - 今の音から 0.6 半音以上離れた所が 0.06 秒以上続いたら、そこで次の音に移る（ビブラートの細かいゆれでは切らない）
    - 0.08 秒未満の切れ端は、高さの近い隣の音に含める
    - 同じ高さでも新しい文字の歌い出し（オンセット）で分ける
    - 曲の歌の大きさより SILENT_DB 以上小さい所（雑音）は除く"""
    vm = M["vm"].copy()
    # 歌声の高さは RMVPE を使う（pyin は大きな声でも読めない所がある。落花流水で約 9 秒）。RMVPE が読めない所だけ pyin
    rm = M.get("rm")
    if rm is not None:
        rm = np.r_[np.asarray(rm, dtype=float)[:len(vm)], np.full(max(0, len(vm) - len(rm)), np.nan)]
        vm = np.where(np.isnan(rm), vm, rm)
    L = M["LD"][:len(vm)]
    n = len(vm)
    ok_ = vm[~np.isnan(vm)]
    if not len(ok_):
        return []
    tu = float(np.median(ok_ - np.round(ok_)))
    ref = np.percentile(L[:len(vm)][~np.isnan(vm[:len(L)])], 95)
    if SILENT_DB is not None:
        vm[:len(L)][L < ref - SILENT_DB] = np.nan
    x = vm - tu
    lab = np.full(n, -1)
    cur = None
    t = 0
    while t < n:
        if np.isnan(x[t]):
            cur = None
            t += 1
            continue
        if cur is None:
            cur = int(round(x[t]))
        elif abs(x[t] - cur) >= 0.6:
            j = t
            while j < n and not np.isnan(x[j]) and abs(x[j] - cur) >= 0.6:
                j += 1
            if (j - t) * HOP >= 0.06:
                cur = int(round(np.median(x[t:min(j, t + 3)])))
        lab[t] = cur
        t += 1
    # 切れ端（0.08 秒未満）を隣の音に含める
    changed = True
    while changed:
        changed = False
        runs, i = [], 0
        while i < n:
            j = i
            while j < n and lab[j] == lab[i]:
                j += 1
            runs.append([i, j, lab[i]])
            i = j
        for k, (i, j, q) in enumerate(runs):
            if q < 0 or (j - i) * HOP >= 0.08:
                continue
            pv = runs[k - 1] if k > 0 and runs[k - 1][2] >= 0 else None
            nx = runs[k + 1] if k + 1 < len(runs) and runs[k + 1][2] >= 0 else None
            cands = [r for r in (pv, nx) if r is not None]
            if not cands:
                lab[i:j] = -1
            else:
                lab[i:j] = min(cands, key=lambda r: abs(r[2] - q))[2]
            changed = True
            break
    onf = sorted(int(round(o / HOP)) for o in M["ONS"])
    out, i = [], 0
    while i < n:
        if lab[i] < 0:
            i += 1
            continue
        j = i
        while j < n and lab[j] == lab[i]:
            j += 1
        cuts = [i] + [o for o in onf if i + 4 <= o <= j - 4] + [j]
        for a, b in zip(cuts, cuts[1:]):
            out.append((a * HOP, (b - a) * HOP, int(lab[i])))
        i = j
    return out


# ---------------------------------------------------------------- 画面のバー（人の聞こえ方）
# 2026-12-18: 歌声の高さをそのまま切ったバー（voice_notes）は、しゃくり・子音のへこみ・消えぎわまで短いバーになり、
# 教わった譜面と合わなかった（落花流水 10 か所の違いの合計 60）。人が聞いて 1 つの音に聞こえるものを、決まりでまとめる。
H = HOP
HEARD = dict(FILL_LONG=0.5, FILL_NEAR=1.0, DIS=1.0, DIS_T=0.3, WIN=0.3, QDB=28, SAME_DB=6, QWIN=1.5,
         SCOOP_MAX=0.35, SCOOP_IN=0.12, DIP_MAX=0.25, BUMP_MAX=0.25, TOUCH_MAX=0.16, BND=0.1, GLIDE_MAX=0.09, PRE_MAX=0.12, STAB_W=0.3, STAB_T=0.08, QUIET_T=0.16, QUIET_REL=9, UP_HELD=0.1, BRIEF=0.1, WB_HELD=0.1, CARRY_MAX=0.2, ANTI_MAX=0.2, PEAK2_D=0.12, PEAK2_H=0.06, PEAK1_D=0.14, PEAK1_H=0.12, PEAK_MIN=0.06, REART_DB=6, REART_TIM=6.8, REART_W=0.4, SCOOP_HEAD=0.22, ALIGN=0.15, ALIGN_ANT=0.3, ALIGN_DB=3, GLIDE_TOP=0.12, GLIDE_HOLD=0.04, PEAK3_D=0.08, PEAK3_H=0.04, SUNG_DB=12, RISE_W=5, RISE_MAX=0.08, REACH_TOL=3, REACH_HOLD=2, REACH_MAX=0.4, REACH_MIN=0.04, REACH_DB=20, BREAK_DB=10, PASS_DB=1, PASS_WIN=0.2, PASS_LEFT=0.15, SWELL_DB=4.5, SWELL_WIN=0.3, SWELL_MAX=0.2, SWELL_V=0.04)

def heard_source(M):
    vm = M["vm"].astype(float).copy(); n = len(vm)
    rm = M.get("rm")
    if rm is None: return vm
    rm = np.r_[np.asarray(rm, float)[:n], np.full(max(0, n - len(rm)), np.nan)]
    x = rm.copy()
    # RMVPE と pyin が（オクターブ違いでなく）食い違う所: 歌声の音の並び（基音と倍音 5 つ）がより強く出ている方の高さ
    # （2026-12-18: 落花流水 0:24・2:41 は RMVPE が F♯ と読み違え（譜面は A）、Fire Bird 3:09 は pyin が G と読み違えた（D）。
    #  どちらの読み違いも、倍音の強さで比べると正しい方が強かった）。FC がなければ、前後の RMVPE とつながる方
    both = ~np.isnan(rm) & ~np.isnan(vm)
    d = np.abs(rm - vm); dis = both & (d >= HEARD['DIS']) & (np.abs(d - 12) >= HEARD['DIS'])
    FC = M.get("FC"); TU = float(M.get("TU", 0.0))
    def sal(m, a, b):
        if FC is None: return None
        tot = 0.0
        for h in range(1, 6):
            i = int(round((m + TU + 12 * np.log2(h) - 36) * 10))
            if i - 3 < 0 or i + 4 > FC.shape[0]: break
            tot += FC[i - 3:i + 4, a:b].max(0).mean() / h ** 0.5
        return tot
    t = 0
    while t < n:
        if not dis[t]: t += 1; continue
        j = t
        while j < n and (dis[j] or np.isnan(rm[j]) or dis[min(n - 1, j + 1)] or dis[min(n - 1, j + 2)]) and j - t < 500: j += 1
        mv, mr = np.nanmedian(vm[t:j]), np.nanmedian(rm[t:j])
        sv, sr_ = sal(mv, t, j), sal(mr, t, j)
        if abs(mr - mv - 19) < 0.7 and (j - t) * H >= 0.2 and np.nanpercentile(vm[t:j], 90) - np.nanpercentile(vm[t:j], 10) < 0.5:
            # 差がちょうど 1 オクターブ + 5 度で、低い方が揺れずに続く: 高い方は低い声の 3 倍の倍音（2026-12-22: 落花流水 3:09 は D なのに A と読んでいた）
            use_v = True
        elif sv is not None:
            use_v = sv > sr_
        else:
            out = [v for v in (rm[max(0, t - 5):t].tolist() + rm[j:j + 5].tolist()) if v == v]
            use_v = (j - t) * H <= HEARD['DIS_T'] and bool(out) and \
                np.median([abs(o - mv) for o in out]) < np.median([abs(o - mr) for o in out])
        if use_v:
            x[t:j] = np.where(np.isnan(vm[t:j]), x[t:j], vm[t:j])
            if abs(mr - mv - 19) < 0.7:   # pyin が読めない前後のコマも、RMVPE が同じ高さで続いていれば同じ声
                for st_, rg in ((-1, range(t - 1, max(-1, t - 25), -1)), (1, range(j, min(n, j + 25)))):
                    for u in rg:
                        if not np.isnan(vm[u]) or np.isnan(rm[u]) or abs(rm[u] - mr) > 0.7: break
                        x[u] = rm[u] - 19
        t = j
    # 周りから 1 オクターブずれた所（読み取りのオクターブ違い）は、周りに合わせる
    w2 = int(HEARD['WIN'] / H)
    for t in np.where(~np.isnan(x))[0]:
        seg = x[max(0, t - w2):t + w2 + 1]; m = seg[~np.isnan(seg)]
        md = np.median(m)
        if 10.5 <= x[t] - md <= 13.5: x[t] -= 12
        elif 10.5 <= md - x[t] <= 13.5: x[t] += 12
    # RMVPE が読めない（声なしと判断した）所: 長く続くなら pyin。短いすき間は、前後の声に近い pyin だけ
    t = 0
    while t < n:
        if not np.isnan(rm[t]): t += 1; continue
        j = t
        while j < n and np.isnan(rm[j]): j += 1
        a = x[t - 1] if t > 0 else np.nan; b = x[j] if j < n else np.nan
        for u in range(t, j):
            v = vm[u]
            if np.isnan(v): continue
            if (j - t) * H >= HEARD['FILL_LONG'] or any(not np.isnan(o) and abs(v - o) <= HEARD['FILL_NEAR'] for o in (a, b)):
                x[u] = v
        t = j
    return x

def heard_notes(M, root=None):
    M2 = dict(M); s = heard_source(M); M2['rm'] = s; M2['vm'] = s
    src = s - float(np.nanmedian(s - np.round(s)))
    nt = [list(q) for q in voice_notes(M2, root)]
    # 上がって届いた高さ: 短い音（GLIDE_TOP 秒まで）で、声が下から上がって、最後に前の高さより上の音に GLIDE_HOLD 秒以上止まり、
    # すぐ次の文字の頭（オンセット）で次の音へ移る時は、届いた高さに聞こえる（2026-12-18: 落花流水 2:21「その」の「の」は
    # D♭ の後に下から上がって A に届き、次の「ゆ」の A♭ へ移る。音の中央の高さで読んで A♭ にし、「ゆ」とまとめていた）
    if HEARD.get('GLIDE_TOP', 0) > 0:
        _O = np.array(sorted(M["ONS"]))
        for k in range(1, len(nt) - 1):
            a, d, p = nt[k]
            if d > HEARD['GLIDE_TOP'] + 1e-6: continue
            e = a + d
            if not len(_O) or np.min(np.abs(_O - e)) > 0.05: continue      # 次の音の頭が文字の頭
            i, j = int(round(a / H)), int(round(e / H))
            seg = src[i:j]
            if len(seg) < 3 or np.isnan(seg).any(): continue
            top = int(round(np.max(seg)))
            if top <= p or top <= nt[k+1][2]: continue                    # 届いた高さが、読んだ音と次の音より上
            if seg[:len(seg) // 2].mean() >= seg[len(seg) // 2:].mean(): continue   # 上がっている
            if np.sum(np.abs(seg - top) <= 0.5) * H < HEARD['GLIDE_HOLD'] - 1e-6: continue   # 届いた高さに止まる
            nt[k] = [a, d, top]
    # 聞こえないほど小さい音（周り 1.5 秒の一番大きな歌より QDB 以上小さい音しかない）はバーにしない
    L = M["LD"]; Lv = np.where(np.isnan(s[:len(L)]), -120.0, L[:len(s)])
    from scipy.ndimage import maximum_filter1d
    lm = maximum_filter1d(Lv, size=int(2 * HEARD['QWIN'] / H) + 1, mode='nearest')
    def loud(q):
        a, b = int(round(q[0] / H)), int(round((q[0] + q[1]) / H))
        return Lv[a:b].max() >= lm[a:b].max() - HEARD['QDB'] if b > a else False
    nt = [q for q in nt if loud(q)]
    # 同じ高さで続く音を文字の頭で分けるのは、言い直しが聞こえる所だけ（新しい頭が周りの一番大きな歌から SAME_DB 以内）。
    # 伸ばした音が小さくなっていく所のゆらぎは、同じ音のまま
    ons = list(sorted(M["ONS"]))
    # 言い直しが聞こえる所: 境目で声が REART_DB 以上落ちる（子音・息つぎ）か、前後で音色（母音）が REART_TIM 以上変わる。
    # （2026-12-18: 落花流水 1:22〜1:25 の伸ばした B♭ が、声の大きさの 2〜3dB の揺れで 7 本に切れていた。
    #  伸ばした音の途中（全 15 曲、文字の区切りのない所 474 か所）では、落ち込みは 99.5% が 2.2dB 以下、倍音の並びの差は 99.5% が 6.8 以下。
    #  2026-12-18: 音色を CQ 全体の形で比べた版は、ビブラートで形が動くため 8.5 まで上げる必要があり、同じ高さで続く文字をまとめすぎた）
    CQ = M["CQ"]; w = int(0.1 / H)
    LDr = M["LD"]
    def rawdip(i):  # 境目の前後 0.1〜0.4 秒の声の大きさ（中央値）から、境目 ±0.1 秒の一番小さい所までの落ち込み（dB）
        if i - 2 * w < 0 or i + 2 * w > len(LDr): return 0.0
        return float(min(np.median(LDr[i - 2 * w:i - w // 2]), np.median(LDr[i + w // 2:i + 2 * w])) - LDr[i - w // 2:i + w // 2 + 1].min())
    def reart(i):
        if i - 2 * w < 0 or i + 2 * w > len(Lv): return True
        # 伸ばした音の途中（境目の前後 REART_W 秒、声が途切れず高さが ±0.5 半音に収まる）でなければ、文字の区切りとして分ける
        y = s[i - int(HEARD['REART_W'] / H):i + int(HEARD['REART_W'] / H)]
        if np.isnan(y).any() or np.ptp(y) > 1.0: return True
        dip = min(np.median(Lv[i - 2 * w:i - w // 2]), np.median(Lv[i + w // 2:i + 2 * w])) - Lv[i - w // 2:i + w // 2 + 1].min()
        if dip >= HEARD['REART_DB']: return True
        # 母音の違い: 前後 0.1〜0.4 秒の、歌声の高さに沿った倍音 1〜10 の強さの並び（CQ は MIDI 36 から 1 半音 3 本）の差
        def fp(a, b):
            V = []
            for t in range(a, b):
                if s[t] != s[t]: continue
                row = []
                for hh in range(1, 11):
                    j = int(round((s[t] + 12 * np.log2(hh) - 36) * 3))
                    row.append(CQ[max(0, j - 1):j + 2, t].max() if j + 1 < CQ.shape[0] else np.nan)
                V.append(row)
            if len(V) < 3: return None
            V = np.array(V, float)
            if np.isnan(V).all(): return None
            V = 20 * np.log10(np.maximum(np.nanmean(V, 0), 1e-9)); return V - np.nanmax(V)
        e0 = fp(i - 2 * w, i - w // 2); e1 = fp(i + w // 2, i + 2 * w)
        if e0 is None or e1 is None: return True
        m = ~np.isnan(e0) & ~np.isnan(e1) & ((e0 > -30) | (e1 > -30))
        return float(np.mean(np.abs(np.maximum(e0, -30)[m] - np.maximum(e1, -30)[m]))) >= HEARD['REART_TIM']
    k = 1
    while k < len(nt):
        a0, d0, p0 = nt[k-1]; s1, d1, p1 = nt[k]
        if p0 == p1 and s1 - (a0 + d0) < 0.06:
            i = int(round(s1 / H)); pk = Lv[i:i + 8].max()
            # 小さめの頭でも、境目で声が REART_DB 以上落ちていれば言い直し（2026-12-18: michibiki 1:59 の D は 20dB 落ちて言い直しているのに 1 本だった）
            if (pk < lm[i] - HEARD['SAME_DB'] and rawdip(i) < HEARD['REART_DB']) or not reart(i):
                nt[k-1] = [a0, s1 + d1 - a0, p0]; del nt[k]
                ons = [o for o in ons if abs(o - s1) > 0.04]
                continue
        k += 1
    def bnd(k):  # k の頭が文字の頭: 前とすき間がある、または、オンセットに一番近い音の頭（オンセット 1 つに音の頭 1 つ）
        if k == 0: return True
        s0 = nt[k][0]
        if s0 - (nt[k-1][0] + nt[k-1][1]) >= 0.06: return True
        import bisect
        i0 = bisect.bisect_left(ons, s0 - HEARD['BND'])
        for o in ons[i0:]:
            if o > s0 + HEARD['BND']: break
            # 音の頭は前後に並んでいるので、一番近い音は前後の 2 つと比べれば分かる（2 つ以上離れた音はもっと遠い）
            near = min(range(max(0, k - 2), min(len(nt), k + 3)), key=lambda i: abs(nt[i][0] - o))
            if near == k: return True
        return False
    def stable(q):  # 0.3 半音の幅に収まる所が 0.08 秒以上ある（止まっている所がある音）
        a, b = int(round(q[0] / H)), int(round((q[0] + q[1]) / H)); y = src[a:b]
        best = 0
        for i in range(len(y)):
            lo = hi = y[i]
            if lo != lo: continue
            j = i
            while j < len(y) and y[j] == y[j] and max(hi, y[j]) - min(lo, y[j]) <= HEARD['STAB_W']:
                lo, hi = min(lo, y[j]), max(hi, y[j]); j += 1
            best = max(best, j - i)
        return best * H >= HEARD['STAB_T']
    def peak(q):
        a, b = int(round(q[0] / H)), int(round((q[0] + q[1]) / H))
        return Lv[a:b].max() if b > a else -120.0
    def held(q, w=0.5):  # 音の高さ（±w 半音）に止まっていて、その音の一番大きい所から 10dB 以内の長さ
        a, b = int(round(q[0] / H)), int(round((q[0] + q[1]) / H))
        pk = peak(q)
        return sum(1 for t in range(a, b) if src[t] == src[t] and abs(src[t] - q[2]) <= w and Lv[t] >= pk - 10) * H
    def brk(q1, q2):  # q1 と q2 の境目で声が大きく落ちている（言い直し・息つぎ）。12dB 以上
        t = int(round(q2[0] / H))
        return Lv[max(0, t - 3):t + 3].min() < min(peak(q1), peak(q2)) - 12
    def join(a, b, p):  # a..b を 1 つの音 p に
        s0 = nt[a][0]; e = nt[b][0] + nt[b][1]
        nt[a:b+1] = [[s0, e - s0, p]]
    sc = set((root + i) % 12 for i in (0, 2, 4, 5, 7, 9, 11)) if root is not None else set(range(12))
    ONS_ALL = np.array(sorted(M["ONS"]))
    def shead(k, nx, d):  # 文字の頭から 2 半音以内下から入るしゃくり（SCOOP_HEAD）: 短く、上がった先のほうがはっきり長く、上がった先に文字の頭がない
        if not (nx[2] > nt[k][2] and nx[2] - nt[k][2] <= 2 and d <= HEARD['SCOOP_HEAD'] + 0.05 and not bnd(k+1)): return False
        if held(nx) < 1.5 * held(nt[k]): return False
        return not ((ONS_ALL >= nx[0] - 0.05) & (ONS_ALL <= nx[0] + 0.15)).any()
    def step(rule):
        for k in range(len(nt)):
            s0, d, p = nt[k]
            pv = nt[k-1] if k > 0 and not bnd(k) else None          # 同じ文字の前の音
            nx = nt[k+1] if k + 1 < len(nt) and not bnd(k+1) else None  # 同じ文字の次の音
            if rule == 'quiet':
                # 前後の音より QUIET_REL 以上小さい短い音（息・出だしの子音・消えぎわ）は、文字の頭なら次の音、そうでなければ前の音
                cpv = k > 0 and s0 - (nt[k-1][0] + nt[k-1][1]) < 0.06
                cnx = k + 1 < len(nt) and nt[k+1][0] - (s0 + d) < 0.06
                nb = ([peak(nt[k-1])] if cpv else []) + ([peak(nt[k+1])] if cnx else [])
                if d < HEARD['QUIET_T'] and nb and peak(nt[k]) <= max(nb) - HEARD['QUIET_REL']:
                    if pv is None and cnx:
                        join(k, k+1, nt[k+1][2]); return True
                    if cpv:
                        join(k-1, k, nt[k-1][2]); return True
            elif rule == 'brief':
                # その高さにほとんど止まらない音（大きさのある所で BRIEF 秒未満）は、聞こえる音にならない。つながる隣の音に含める
                if k + 1 < len(nt) and held(nt[k]) < HEARD['BRIEF'] and nt[k+1][0] - (s0 + d) < 0.06 and (pv is None or k == 0) and held(nt[k+1]) >= HEARD['BRIEF'] and not brk(nt[k], nt[k+1]) \
                        and abs(p - nt[k+1][2]) <= (2 if nx is not None else 1):  # 別の文字へは半音となりまで
                    join(k, k+1, nt[k+1][2]); return True
                if k > 0 and held(nt[k]) < HEARD['BRIEF'] and s0 - (nt[k-1][0] + nt[k-1][1]) < 0.06 and pv is not None and held(nt[k-1]) >= HEARD['BRIEF'] and not brk(nt[k-1], nt[k]) \
                        and abs(p - nt[k-1][2]) <= 2:
                    join(k-1, k, nt[k-1][2]); return True
            elif rule == 'move':
                # 止まらずに動いているだけの音（止まる所がない）: 動いている向きの、止まっている隣の音に含める
                if d <= 0.3 and not stable(nt[k]):
                    a, b = int(round(s0 / H)), int(round((s0 + d) / H)); y = src[a:b]; y = y[y == y]
                    # （ゆれているだけで、全体として上がる・下がるがない音は動いている音ではない）
                    if len(y) >= 4 and abs(np.median(y[-3:]) - np.median(y[:3])) >= 0.5:
                        up = y[-1] > y[len(y) // 2]
                        cn = nx is not None and nt[k+1][0] - (s0 + d) < 0.06 and stable(nt[k+1]) and ((nt[k+1][2] > p) == up or nt[k+1][2] == p) and abs(y[-1] - nt[k+1][2]) <= 1.5
                        cp = pv is not None and s0 - (nt[k-1][0] + nt[k-1][1]) < 0.06 and stable(nt[k-1]) and ((nt[k-1][2] < p) == up or nt[k-1][2] == p) and abs(y[0] - nt[k-1][2]) <= 1.5
                        if cn:
                            join(k, k+1, nt[k+1][2]); return True
                        if cp:
                            join(k-1, k, nt[k-1][2]); return True
            elif rule == 'touch':
                # 終わりの一瞬: 文字の最後の短い音は、その文字の音に含める
                # （次の文字へ下りる・上がる途中の音は、聞こえる音なので残す。前の音と次の文字の音の外へはみ出す一瞬だけ）
                nxt = nt[k+1][2] if k + 1 < len(nt) and nt[k+1][0] - (s0 + d) < 0.3 else None
                over = nxt is None or not (min(pv[2], nxt) <= p <= max(pv[2], nxt)) if pv else False
                # （声が 3dB 以上小さくなっていく、消えぎわの音だけ。同じ大きさのまま上がる音は「う」などの次の音として聞こえる。同じ大きさで下がる音も文字の音として残す）
                if pv and nx is None and d < HEARD['TOUCH_MAX'] and d < pv[1] and p != pv[2] and over \
                        and peak(nt[k]) < peak(pv) - 3:
                    join(k-1, k, pv[2]); return True
            elif rule == 'pre':
                # 文字の頭の前の一瞬（オンセットでない所に、すき間の後で出る 0.12 秒未満の音）は、次の音の出だし
                if k + 1 < len(nt) and d < HEARD['PRE_MAX'] and (k == 0 or s0 - (nt[k-1][0]+nt[k-1][1]) >= 0.06) \
                        and not any(abs(o - s0) <= 0.08 for o in ons) and nt[k+1][0] - (s0 + d) < 0.06 and p != nt[k+1][2]:
                    join(k, k+1, nt[k+1][2]); return True
            elif rule == 'glide':
                # 移る途中: 前後の音の間の高さを一瞬通るだけの音（GLIDE_MAX 未満）は、行き先の音
                if k > 0 and k + 1 < len(nt) and d < HEARD['GLIDE_MAX'] and min(nt[k-1][2], nt[k+1][2]) < p < max(nt[k-1][2], nt[k+1][2]) \
                        and s0 - (nt[k-1][0]+nt[k-1][1]) < 0.06 and nt[k+1][0] - (s0 + d) < 0.06:
                    join(k, k+1, nt[k+1][2]); return True
            elif rule == 'bump':
                # 揺れ: 同じ高さの間に挟まった短い音
                # （下へのへこみは子音などで声が下がる所なので BUMP_MAX まで。上へのはみ出しは、その高さにほぼ止まらない時だけ）
                if pv and nx and d < HEARD['BUMP_MAX'] and pv[2] == nx[2] and abs(p - pv[2]) <= 2 and held(pv, 0.3) + held(nx, 0.3) >= 2 * d \
                        and (p < pv[2] or held(nt[k], 0.3) < HEARD['UP_HELD']):
                    join(k-1, k+1, pv[2]); return True
            elif rule == 'wbump':
                # 揺れ（前後を広く見る）: 前の 0.2 秒と後の 0.2 秒で一番長く止まっている高さが同じで、この音がそこから 2 半音以内の
                # 短い寄り道なら、その高さ（読み取りが細かく切れて、前後の音が短い切れ端になっている所）
                if d < HEARD['BUMP_MAX'] and (pv is not None or nx is not None) and held(nt[k], 0.2) < HEARD['WB_HELD']:
                    a, b = int(round(s0 / H)), int(round((s0 + d) / H)); w = int(0.2 / H)
                    def mode(lo, hi):
                        y = src[max(0, lo):hi]; y = y[y == y]
                        if not len(y): return None, 0
                        r = np.round(y).astype(int); v, c = np.unique(r, return_counts=True)
                        return int(v[c.argmax()]), int(c.max())
                    qb, cb = mode(a - w, a); qa, ca = mode(b, b + w)
                    if qb is not None and qb == qa and qb != p and abs(p - qb) <= 2 and cb * H >= 0.06 and ca * H >= 0.06 \
                            and (p < qb or held(nt[k], 0.3) < HEARD['UP_HELD']):
                        nt[k][2] = qb
                        # 同じ文字の中で、つながっている同じ高さの音とまとめる
                        if nx is not None and nx[2] == qb and nt[k+1][0] - (s0 + d) < 0.06: join(k, k+1, qb)
                        if pv is not None and pv[2] == qb and s0 - (pv[0] + pv[1]) < 0.06: join(k-1, k, qb)
                        return True
            elif rule == 'carry':
                # 前の文字の高さのまま入る文字の頭（同じ高さが続いて、すぐ別の高さへ移る）: 聞こえるのは移った先の高さ。次の音に含める
                if k > 0 and k + 1 < len(nt) and bnd(k) and nt[k-1][2] == p and s0 - (nt[k-1][0] + nt[k-1][1]) < 0.06 \
                        and nt[k+1][2] != p and nt[k+1][0] - (s0 + d) < 0.06 and d <= HEARD['CARRY_MAX'] and d < nt[k+1][1] \
                        and abs(nt[k+1][2] - p) <= 2 and not brk(nt[k], nt[k+1]) \
                        and bnd(k+1) and held(nt[k+1]) >= max(HEARD['BRIEF'], held(nt[k])) and peak(nt[k+1]) >= peak(nt[k]) - 3:
                    # （移った先に声の立ち上がりがあり、そこで止まっていて、消えぎわのように小さくない時だけ）
                    join(k, k+1, nt[k+1][2]); return True
            elif rule == 'anti':
                # 次の文字の高さへ先に移った文字の終わり（同じ高さの次の文字の頭につながる短い音）: 次の文字の音に含める
                if pv is not None and k + 1 < len(nt) and nx is None and nt[k+1][2] == p and nt[k+1][0] - (s0 + d) < 0.06 \
                        and d <= HEARD['ANTI_MAX'] and d < pv[1]:
                    join(k, k+1, p); return True
            elif rule == 'scoop':
                # しゃくり: 次の音（同じ文字の中）より短い音で、
                #  - 前の音とつながっていて、前の音と次の音の間の高さ（キーにない音は SCOOP_MAX まで、キーの音は SCOOP_IN まで）
                #  - 文字の頭で、前の音と次の音が同じ高さ、2 半音以内の寄り道（DIP_MAX まで）
                #  - 文字の頭で、前に音がつながっていない、次の音の 2 半音以内からの入り（上と同じ長さまで）
                if nx and p != nx[2]:
                    head = pv is None
                    prv = nt[k-1][2] if k > 0 and s0 - (nt[k-1][0]+nt[k-1][1]) < 0.06 else None
                    lim = HEARD['SCOOP_MAX'] if p % 12 not in sc else HEARD['SCOOP_IN']
                    dd = d if p % 12 not in sc else held(nt[k])
                    if dd > nx[1] * 1.5: continue
                    if prv is None:
                        # 文字の頭から入って、同じ文字の中で（次の音に文字の頭がない）上がった先の音のほうが長いなら、SCOOP_HEAD 秒まで入り
                        lh = max(lim, HEARD['SCOOP_HEAD']) if shead(k, nx, d) else lim
                        ok = head and abs(p - nx[2]) <= 2 and dd <= lh
                    elif prv == nx[2]:
                        ok = head and abs(p - prv) <= 2 and d <= HEARD['DIP_MAX']
                    else:
                        # 文字の頭（前の文字と同じ高さ）から、同じ文字の中で上がった先の音のほうが長いなら、SCOOP_HEAD 秒まで入り
                        # （2026-12-18: 落花流水 0:25 の B の文字が A から 0.2 秒しゃくって入り、B のバーが 1 つ遅れていた）
                        lh = max(lim, HEARD['SCOOP_HEAD']) if head and shead(k, nx, d) else lim
                        ok = min(prv, nx[2]) <= p <= max(prv, nx[2]) and dd <= lh
                    if ok:
                        join(k, k+1, nx[2]); return True
        return False
    # 聞こえる山: 前後の音のどちらよりも上へ出て戻る音で、教わった所で 1 音として聞こえた山（「つうぎに」の「う」の A など）
    # と同じかそれ以上にはっきりした音（2026-12-18: 教わった所でまとめてよかった折り返しは、すべて下へのへこみだった。
    # 上へ出る山は 1 音として聞こえていた）。下のまとめる決まりの後で、その音の時間だけ山の高さに戻す
    #   前後から 2 半音以上で PEAK2_D 秒以上・その高さに PEAK2_H 秒以上・前後より 3dB 以上小さくない（「う」）
    #   前後から 1 半音以上で PEAK1_D 秒以上・その高さに PEAK1_H 秒以上・前後より 2.8dB 以上小さくない（2:07「夢」の D）
    PROT = []
    for k in range(1, len(nt) - 1):
        q0, q, q1 = nt[k-1], nt[k], nt[k+1]
        if q[0] - (q0[0] + q0[1]) >= 0.06 or q1[0] - (q[0] + q[1]) >= 0.06 or q[2] <= max(q0[2], q1[2]): continue
        m = min(q[2] - q0[2], q[2] - q1[2]); r = peak(q) - max(peak(q0), peak(q1)); h = held(q)
        # 次の文字の頭で終わる山（上がって届いて、すぐ次の文字へ移る。2026-12-18 教わった落花流水 2:21「の」の A と同じ形）
        endon = bool(len(ONS_ALL)) and float(np.min(np.abs(ONS_ALL - (q[0] + q[1])))) <= 0.05
        if (m >= 2 and q[1] >= HEARD['PEAK2_D'] - 1e-6 and h >= HEARD['PEAK2_H'] - 1e-6 and r >= -3.05) or \
                (q[1] >= HEARD['PEAK1_D'] - 1e-6 and h >= HEARD['PEAK1_H'] - 1e-6 and r >= -2.85) or \
                (endon and q[1] >= HEARD['PEAK3_D'] - 1e-6 and h >= HEARD['PEAK3_H'] - 1e-6 and r >= -0.85):
            PROT.append(tuple(q))
    ch = True
    while ch:
        ch = False
        # carry（前の文字の高さのまま入る短い文字を次の音に含める）は使わない（2026-12-18: 落花流水 2:41 の A の文字が
        # 次の B に含まれて、B のバーが 1 つ早く出ていた。同じメロディの 1:19 は A・B が別。教わった譜面は carry なしでも同じ）
        for rule in ('pre', 'quiet', 'bump', 'wbump', 'move', 'brief', 'touch', 'glide', 'scoop', 'anti'):
            while step(rule): ch = True
    # 聞こえる山を戻す: 山の時間を山の高さのバーにして、かかっていたバーは山の前と後に分ける（PEAK_MIN 秒未満の切れ端は山に含める）
    for a, d, p in PROT:
        e = a + d
        for i, q in enumerate(nt):
            if q[0] <= a + d / 2 < q[0] + q[1]: break
        else: continue
        if q[2] == p: continue
        s0, e0, p0 = q[0], q[0] + q[1], q[2]
        a2, e2 = max(a, s0), min(e, e0)
        new = []
        if a2 - s0 >= HEARD['PEAK_MIN']: new.append([s0, a2 - s0, p0])
        else: a2 = s0
        tail = e0 - e2 >= HEARD['PEAK_MIN']
        if not tail: e2 = e0
        new.append([a2, e2 - a2, p])
        if tail: new.append([e2, e0 - e2, p0])
        nt[i:i+1] = new
    # 決まりでまとめた後に、同じ高さのバーがつながって並んだ所も、言い直しが聞こえなければ 1 本にする
    # （2026-12-18: 伸ばした音の途中で同じ高さのバーが切れて残っていた。Into the Frontier 0:03・0:58 など）
    k = 1
    while k < len(nt):
        if nt[k][2] == nt[k-1][2] and nt[k][0] - (nt[k-1][0] + nt[k-1][1]) < 0.06 and not reart(int(round(nt[k][0] / H))):
            nt[k-1] = [nt[k-1][0], nt[k][0] + nt[k][1] - nt[k-1][0], nt[k-1][2]]; del nt[k]; continue
        k += 1
    # 高さが変わる所が文字の頭（オンセット）のすぐ前後（ALIGN 秒以内）なら、境目を文字の頭に合わせる
    # （2026-12-18: 次の文字の高さへ少し先に移る歌い方で、バーが歌詞より前にずれていた。落花流水 2:42 の A）
    O = np.array(sorted(M["ONS"]))
    k = 1
    while k < len(nt):
        a0, d0, p0 = nt[k-1]; s1, d1, p1 = nt[k]
        if p0 == p1 or s1 - (a0 + d0) >= 0.06 or not len(O):
            k += 1; continue
        # 移った先の高さが続く所（同じ高さのバーがつながって続く所まで）
        j = k
        while j + 1 < len(nt) and nt[j+1][2] == p1 and nt[j+1][0] - (nt[j][0] + nt[j][1]) < 0.06: j += 1
        er = nt[j][0] + nt[j][1]
        o = float(O[np.argmin(np.abs(O - s1))])
        # 先に移った所（文字の頭が、移った先の高さの続く中にある）は ALIGN_ANT 秒まで
        lim = HEARD['ALIGN_ANT'] if s1 < o < er else HEARD['ALIGN']
        # ほかのバーの頭（同じ高さで続くバーは除く）のほうがその文字の頭に近ければ動かさない
        near = any(abs(nt[i][0] - o) < abs(s1 - o) for i in range(max(0, k - 2), min(len(nt), k + 3)) if i != k and not (k < i <= j))
        # 聞こえる山（PROT）にかかる所は動かさない（山の音を消さない）
        cross = any(min(s1, o) < pa + pd - 0.02 and max(s1, o) > pa + 0.02 for pa, pd, pp in PROT)
        # 0.05 秒より大きく動かすのは、文字の頭で声がはっきり落ちる（子音・言い直し。ALIGN_DB 以上）時だけ
        # （2026-12-18: 落花流水 2:21「ゆ」は声の落ちない y で入り、母音の途中の読み違いの文字の頭へ動かして 1 つ遅れた）
        weak = abs(o - s1) > 0.05 and rawdip(int(round(o / H))) < HEARD['ALIGN_DB']
        if abs(o - s1) > lim or abs(o - s1) < 1e-6 or near or cross or weak or o - a0 < 0.06 or er - o < 0.06:
            k += 1; continue
        # 境目を文字の頭へ。文字の頭より前の、移った先の高さのバーは前の音に含める
        while k <= j and nt[k][0] + nt[k][1] <= o + 1e-6:
            del nt[k]; j -= 1
        nt[k-1] = [a0, o - a0, p0]
        nt[k] = [o, nt[k][0] + nt[k][1] - o, nt[k][2]]
        k += 1
    # 声の切れ目の後のバーの頭が、文字の頭より前（息・雑音で高さを読んだ所）なら、文字の頭まで縮める
    # （2026-12-18: 落花流水 2:17 の G♭ が、声の出る前の 0.1 秒から始まっていた）
    for k in range(len(nt)):
        s1, d1, p1 = nt[k]
        if k > 0 and s1 - (nt[k-1][0] + nt[k-1][1]) < 0.06: continue
        if not len(O): break
        # （声の出る少し前の子音の頭（0.06 秒まで）にも合わせる。前のバーには重ねない）
        c = O[(O >= s1 - 0.06) & (O <= s1 + HEARD['ALIGN'])]
        if k > 0: c = c[c >= nt[k-1][0] + nt[k-1][1]]
        if len(c):
            o = float(c[np.argmin(np.abs(c - s1))]) if (c <= s1).any() and not (c > s1 + 0.02).any() else float(c[0])
            # 縮めるのは、文字の頭より前がバーの高さと違う（息・雑音の読み）か、聞こえる山でない時だけ
            raw_ = np.asarray(M['rm'], float) - (s - src)[np.isfinite(s - src)][0] if np.isfinite(s - src).any() else np.asarray(M['rm'], float)
            src_ = raw_[int(round(s1 / H)):int(round(o / H))] if o > s1 else np.array([])
            junk = o <= s1 or not len(src_) or np.mean(np.isnan(src_) | (np.abs(src_ - p1) > 1.0)) >= 0.5
            # 文字の頭より前に、声の高さが出ていて（バーの高さから 7 半音以内）バーと同じくらい大きい（SUNG_DB 以内）所が 0.06 秒以上あれば、
            # それは息・雑音ではなく歌い出し（下からしゃくって入る所など）なので縮めない（2026-12-18: 落花流水 0:59 の D♭ は 0:59.24 から
            # 声が下からしゃくって入るのに、高さが揺れているのを雑音と見て 0:59.36 まで縮め、歌より遅れて聞こえた）
            if junk and len(src_) and HEARD.get('SUNG_DB', 0) > 0:
                LDa = np.asarray(M['LD'], float); i0, i1 = int(round(s1 / H)), int(round(o / H))
                pk = float(np.max(LDa[i1:i1 + int(0.3 / H)])) if i1 < len(LDa) else -99
                sung = (~np.isnan(src_)) & (np.abs(src_ - p1) <= 7) & (LDa[i0:i1][:len(src_)] >= pk - HEARD['SUNG_DB'])
                if sung.sum() * H >= 0.06 - 1e-6: junk = False
            cross = any(min(s1, o) < pa + pd - 0.02 and max(s1, o) > pa + 0.02 for pa, pd, pp in PROT)
            if s1 + d1 - o >= 0.06 and junk and not cross:
                nt[k] = [o, s1 + d1 - o, p1]
    return [(a, b, int(c)) for a, b, c in nt]


# ---------------------------------------------------------------- 判定
def _acc_hist(M, a, b):
    hop = M["hop_acc"]
    hs = []
    for key in ("ch", "bs"):
        X = M[key][int(a / hop):int(b / hop)].sum(0)
        hs.append(X / X.sum() if X.sum() > 0 else X)
    return (hs[0] + hs[1]) / 2


def vocal_acc_weights(M, cc=None):
    """歌声と伴奏の手がかりの重み（0〜1）。歌声: 音程が半音の位置にまとまっているほど重い。伴奏: 歌声に比べて大きいほど重い"""
    if cc is None:
        x = M["vm"][~np.isnan(M["vm"])]
        cc = float(abs(np.mean(np.exp(2j * np.pi * (x - np.round(x)))))) if len(x) else 0.0
    wv = float(np.clip(cc / 0.2, 0.0, 1.0))
    wa = float(np.clip((M.get("acc_rel_db", 0.0) + 40) / 20, 0.0, 1.0))
    return wv, wa


def _mode_margin(M, notes_by_root, r, regions, reliable, use_acc=True, weights=None):
    """長調なら正、短調なら負。歌声（使えるときだけ）の「主音＋属音の長さ＋区切りの最後の音の長さ」と、伴奏の和音とベースの型。
    use_acc=False なら歌声だけ。weights=(歌声の重み, 伴奏の重み) を渡すと、その重みで足す"""
    Mj, mi = r, (r + 9) % 12
    v = 0.0
    if reliable:
        # 同じ高さですき間なく続く音は 1 つの音にまとめる（2026-12-05: 分離のわずかな違いで、ゴールデンタイムラバーの A メロの
        # 1 秒伸ばしたファが 0.5 秒 2 つに切れ、伸ばした音として数えられず、A メロが F マイナーにならなかった）
        al = []
        for s, d, p in notes_by_root(r):
            if al and al[-1][2] == p and s - (al[-1][0] + al[-1][1]) < 0.06:
                al[-1] = (al[-1][0], s + d - al[-1][0], p)
            else:
                al.append((s, d, p))
        # 区切りの最後の音: 後ろに 0.3 秒以上の間がある音か、0.8 秒以上伸ばした音。曲全体の音の並びで決める
        # （範囲の最後にたまたま入った音は数えない。2026-12-05: 推定した A メロの範囲の終わりに次の行の頭の音が入り、区切りの最後とみなされた）
        # （2026-12-05: 間だけで決めると、分離のたびの小さな違い（伸ばした音のすぐ後に短い音が付く・付かない）で入れ替わり、
        #  Into the Sky が分離するたびに G メジャーと E マイナーに分かれた）
        end = [al[i][1] >= 0.8 or i + 1 == len(al) or al[i + 1][0] - (al[i][0] + al[i][1]) >= 0.3 for i in range(len(al))]
        inr = [any(a <= q[0] < b for a, b in regions) for q in al]
        nt = [q for q, k in zip(al, inr) if k]
        if nt:
            h = np.zeros(12)
            for s, d, p in nt:
                h[p % 12] += d
            h /= h.sum()
            e = [q for q, k, x in zip(al, inr, end) if k and x]
            dd = sum(d for s, d, p in e) or 1
            v = (h[Mj] + h[(Mj + 7) % 12] + sum(d for s, d, p in e if p % 12 == Mj) / dd) - \
                (h[mi] + h[(mi + 7) % 12] + sum(d for s, d, p in e if p % 12 == mi) / dd)
    if not use_acc:
        return v
    hh = np.zeros(12)
    for a, b in regions:
        hh += _acc_hist(M, a, min(b, M["dur"]))
    if hh.sum() == 0:
        return v
    hh /= hh.sum()
    kk = np.corrcoef(hh, np.roll(KM, Mj))[0, 1] - np.corrcoef(hh, np.roll(Km, mi))[0, 1]
    if weights is not None:   # 重みで合わせる（今までの「歌声＋伴奏」は、両方の重みが 1 のときと同じ）
        return weights[0] * v + weights[1] * kk
    return v + kk


USE_SABI_MODE = False
SEC_BASS_W = 1.0    # 区切りごとの長調・短調に足す、ベースの主音の差の重み
MODE_PATH_W = 2.0   # 曲全体の長調・短調に足す、道筋の点数の差の重み
MODE_WEAK = 0.3   # 長調・短調の差がこれより小さければ「どちらとも言えない」


def judge(M, vocal_only=False, acc_only=False):
    """vocal_only=True: 歌声だけで判定する（伴奏の手がかりを使わない）。M['vm'] は歌声の高さ（RMVPE で読んだものを渡す）
    acc_only=True: 楽器（伴奏）だけで判定する（歌声の音を一切使わない。歌声の判定との違いを出すため）"""
    vm = M["vm"]
    L = M["dur"]
    x = vm[~np.isnan(vm)]
    cc = float(abs(np.mean(np.exp(2j * np.pi * (x - np.round(x)))))) if len(x) else 0.0
    reliable = cc >= 0.1   # 歌声の高さが半音の位置にまとまっている（転調・外れ音のような細かい判定に歌声を使える）
    # キーと長調・短調は、歌声と伴奏の手がかりをいつも両方使い、それぞれのはっきりしている度合いで重みを付けて合わせる（切り替えない）。
    # 歌声の重み: 音程が半音の位置にまとまっているほど重い（0.2 で 1）。伴奏の重み: 伴奏が歌声に比べて大きいほど重い（歌声より 40dB 小さいと 0、20dB 小さいと 1）
    # （2026-12-06: 前は「音程がまとまらない歌声は使わない」と切り替えていて、伴奏のない可能性ADVENTURE で、無音の伴奏の雑音だけで C や F と判定した）
    wv, wa = vocal_acc_weights(M, cc)
    # 歌声だけの判定の決まり（2026-12-11。今の判定（歌声＋伴奏）には使わない）
    TONIC_SHIFT, WOB_GAP, SCALE_FIRST, MIN_NEW = (VO_TONIC_SHIFT, VO_WOB_GAP, VO_SCALE_W, VO_MIN_NEW) if vocal_only else (0, 0.15, 0.0, 2)
    if vocal_only:
        wa = 0.0
    if acc_only:
        wv = 0.0
        if wa == 0:
            # 音程のある楽器が鳴っていない（伴奏が歌声より 40dB 以上小さい）。ハットなどの音程のない音や、分離で漏れたわずかな音を和音として数えない
            # （2026-12-11: ハットだけの可能性ADVENTURE で、楽器だけの判定が A MINOR と出た）
            return dict(key=None, scale_root=None, modulations=[], accidentals=[], label="", no_pitched_accompaniment=True)
    use_voc = wv > 0
    acc_ok = wa > 0
    # 主旋律より 8dB 以上小さい声（間奏の掛け声・コーラスなど）は数えない（2026-12-05: 6 つに分けた歌声で、
    # ゴールデンタイムラバーの間奏の掛け声から D マイナーへの転調を誤って見つけた）
    LDn = M["LD"]
    _sg = ~np.isnan(vm[:len(LDn)])
    _lref = np.median(LDn[:len(_sg)][_sg]) if _sg.any() else -99
    vn = [(s, l, p) for s, l, p in stable_notes(vm)
          if np.median(LDn[int(s / HOP):max(int(s / HOP) + 1, int((s + l) / HOP))]) >= _lref - 8]
    if acc_only:
        vn = []   # 楽器だけの判定では、歌声の音は道筋にも転調の見分けにも使わない
    acc_all = _acc_hist(M, 0, L)
    acc_key = decide(acc_all)
    # 主旋律が歌っている所
    n = min(len(vm), len(M["LD"]))
    sg = ~np.isnan(vm[:n])
    lref = np.median(M["LD"][:n][sg]) if sg.any() else -99
    lead = sg & (M["LD"][:n] >= lref - 8)

    def sung(a, b):
        return lead[int(a / HOP):int(b / HOP)].sum() * HOP
    # 音階の道筋（scale_path の説明）。曲全体の音階は、歌っている長さが一番長い音階（歌がなければ一番長い音階）
    # 道筋はキーを変えやすくして候補を多めに拾い（PATH_SW_CAND）、本物の転調だけを残す（is_real_modulation）
    # スケールを決める音: 歌声だけのときは、前後が同じ高さの音に挟まれた短い揺れ（ド#→ド→ド# のド）を除く
    # （ユーザー: 転調はその区間の音が別のスケールの音階に当てはまること。揺れは歌った音ではないので、当てはまるかの判断に入れない）
    vn_mod = vn
    if TONIC_SHIFT and wa == 0:
        vn_mod = [x for i, x in enumerate(vn) if not (0 < i < len(vn) - 1 and x[1] < 0.3 and vn[i - 1][2] == vn[i + 1][2]
                                                      and 0 < abs(x[2] - vn[i - 1][2]) <= 2 and x[0] - (vn[i - 1][0] + vn[i - 1][1]) < WOB_GAP
                                                      and vn[i + 1][0] - (x[0] + x[1]) < WOB_GAP)]

    # 歌声だけのとき: スケール（7 つの音）は、歌った音がその音階に当てはまるかだけで先に決める。主音（多い音・終わりの音）は、長調・短調を決めるときだけ使う
    # （ユーザー: 外れた音を除いてスケールを決め、メジャーかマイナーかを、どちらが多く鳴っているか・どちらで終わった感があるかで決める）
    PP = dict(PATH_P, sw=PATH_SW_CAND)
    if TONIC_SHIFT and wa == 0 and SCALE_FIRST:
        PP.update(ton=PATH_P["ton"] * SCALE_FIRST, res=PATH_P["res"] * SCALE_FIRST)
    if acc_only:
        # 楽器だけの判定: スケールは伴奏の音が音階に当てはまるかを先に見て、主和音の点数は当てはまりがほぼ同じときの決め手にする
        # （2026-12-11: Opera の 1 番サビで、D の音階と A の音階を分ける音（ソ 4.8%・ソ# 5.2%）がほぼ同じで、和音の点数の差で D 側になった）
        PP.update(achord=PATH_P["achord"] * ACC_CHORD_W)
    path = scale_path(M, vn_mod, wv, wa, P=PP)
    path_ts, path_E = scale_path.last
    tot = {}
    for a, b, r in path:
        tot[r] = tot.get(r, 0.0) + sung(a, b) + 1e-3 * (b - a)
    g = max(tot, key=tot.get)

    def is_real_modulation(a, b, r, base):
        """本物の転調か（一時的な外れ音ではないか）。
        本物: 元のキーにしかない音が歌声からほぼ消え（新しいキーにしかない音の OLD_RATIO 倍未満）、新しいキーにしかない音が歌声と伴奏で合わせて 2 種類以上はっきり出て、
        伴奏も新しいキーのほうによく収まる（伴奏がある曲だけ）。外れ音は数秒で、伴奏は元のキーのまま
        （2026-12-06: キーを変えにくくすると、イマジネーションの 14 秒のサビの E♭ メジャーを分離によって見落とし、
         変えやすくすると落花流水の外れ音につられた偽の転調が出た。変えやすくして拾い、この見分けで残す）"""
        old_only, new_only = scale(base) - scale(r), scale(r) - scale(base)
        if b - a > 8.0:   # 境目の前後 2 秒は道筋の枠（8 秒）で隣のキーの音が混じるので除く
            a, b = a + 2.0, b - 2.0
        d = _dur(vn, a, b)
        ha = _acc_hist(M, a, min(b, L))
        has_acc = wa > 0 and ha.sum() > 0
        if d.sum() >= 3.0:
            h = d / d.sum()
            # 元のキーにしかない音が、新しいキーにしかない音に比べてほぼ消えている（OLD_RATIO 未満）
            if h[list(old_only)].sum() >= OLD_RATIO * h[list(new_only)].sum():
                return False
            new_v = {p for p in new_only if d[p] >= 0.15}
        else:
            new_v = set()
            if not has_acc:
                return False
        new_a = set()
        if has_acc:
            ha = ha / ha.sum()
            if ha[list(scale(r))].sum() - ha[list(scale(base))].sum() < ACC_MOVE:
                return False
            # 歌のない所（伴奏だけ）は前の作りと同じ決まり: 伴奏の元のキーにしかない音が 5% 未満で、新しいキーに 0.08 以上多く収まる
            # （2026-12-06: ゴールデンタイムラバーの間奏が G♭ マイナーへの転調になった分離があった）
            if acc_only:
                # 楽器だけの判定: 伴奏には通り過ぎる音が多いので、元のキーにしかない音が、新しいキーにしかない音より十分少なければよい（歌声と同じ考え）
                if ha[list(old_only)].sum() >= ACC_OLD_RATIO * ha[list(new_only)].sum():
                    return False
            elif d.sum() < 3.0 and (ha[list(old_only)].sum() >= 0.05 or ha[list(scale(r))].sum() - ha[list(scale(base))].sum() < 0.08):
                return False
            new_a = {p for p in new_only if ha[p] >= 0.05}
        return len(new_v | new_a) >= (MIN_NEW if not has_acc else 2)
    # 本物でない候補は、前後が同じキーならそのキー、そうでなければ曲全体のキーに戻す
    path = [list(x) for x in path]
    for k_ in range(len(path)):
        a, b, r = path[k_]
        if r == g:
            continue
        if MOD_DEBUG is not None:
            MOD_DEBUG.append(("候補", round(a), round(b), FLAT[r], is_real_modulation(a, b, r, g)))
        if not is_real_modulation(a, b, r, g):
            prv_r = path[k_ - 1][2] if k_ > 0 else g
            nxt_r = path[k_ + 1][2] if k_ + 1 < len(path) else g
            path[k_][2] = prv_r if prv_r == nxt_r else g
    mg = []
    for a, b, r in path:
        if mg and mg[-1][2] == r:
            mg[-1][1] = b
        else:
            mg.append([a, b, r])
    path = [tuple(x) for x in mg]
    alltime = {}
    for a, b, r in path:
        alltime[r] = alltime.get(r, 0.0) + (b - a)
    # 転調: 道筋で曲全体と違う音階になった所（その音階が曲の中で合わせて 15 秒以上あるときだけ。
    # 1 回ずつは短くてよい: イマジネーションのサビの E♭ メジャーは 1 回 14 秒）。始まり・終わりの表示は、その中で最初・最後に歌った所
    segs = []
    for a, b, r in path:
        if r == g or alltime[r] < 15.0:
            continue
        on = [(s, s + d) for s, d, p in vn if a <= s < b]
        src = "歌声" if sung(a, b) >= 3.0 and not acc_only else "伴奏"   # 楽器だけの判定では、転調の範囲を伴奏の音の流れの境目のままにする
        if src == "歌声" and not reliable:
            # 音程が半音の位置にまとまらない歌声では、転調のような細かい判定はしない（前の作りと同じ。曲全体の音階には使う）
            # （2026-12-06: 可能性ADVENTURE（まとまり 0.07）で、出だしの 40 秒が B♭ メジャーへの転調になった）
            continue
        if src == "伴奏" and b - a < 10.0:
            # 伴奏だけの転調は 10 秒以上のときだけ（前の作りと同じ。2026-12-06: イマジネーションの最後の伴奏だけの 7 秒が「3:00のアウトロで転調」と出た）
            continue
        # 始まりは、新しいキーにしかない音を最初に歌った所（2026-12-06: Opera of the wasteland で、イントロの 1 音（どちらのキーにもある A♭）が
        # 始まりになり「0:13の1番のBメロで転調」と出た）
        new_on = [s for s, d, p in vn if a <= s < b and p in scale(r) - scale(g)]
        st = (min(new_on) if new_on else min(x for x, _ in on)) if on and src == "歌声" else a
        shown = max(y for _, y in on) if on and src == "歌声" else b
        segs.append([st, r, b, shown, src, a])
    # 始まり・終わりを、前の作り（vocal_modulations）と同じように広げる: 終わりは元の音階にしかない音が戻ってくるまで、
    # 始まりは元の音階にしかない音を 0.25 秒以上歌った所か 2 秒歌わない所までさかのぼり、新しい音階にしかない音を最初に歌った所
    # （2026-12-06: 道筋の境目（2 秒刻み）のままだと区間が短く、曲の構成の推定でサビの端が転調前の高さのまま比べられ、正解率が下がった）
    for k_, sg_ in enumerate(segs):
        if sg_[4] != "歌声":
            continue
        a, r, e = sg_[0], sg_[1], sg_[2]
        nxt = segs[k_ + 1][0] if k_ + 1 < len(segs) else L
        prv = segs[k_ - 1][2] if k_ > 0 else 0.0
        old_only, new_only = scale(g) - scale(r), scale(r) - scale(g)
        t2 = e
        while t2 < nxt:
            d = _dur(vn, t2, t2 + 6.0)
            if d.sum() > 0 and d[list(old_only)].sum() / d.sum() >= 0.05:
                break
            t2 += 2.0
        e2 = min(max(e, t2), nxt)
        t3 = a
        while t3 - 2.0 >= prv:
            sn = [(l, q) for s0, l, q in vn if t3 - 2.0 <= s0 < t3]
            if not sn or any(q in old_only and l >= 0.25 for l, q in sn):
                break
            t3 -= 2.0
        first = [s for s, l, q in vn if t3 <= s < a and q in new_only]
        sg_[0] = min(first) if first else a
        if TONIC_SHIFT and wa == 0:
            # 歌声だけのとき: 転調の始まりは、元のキーにしかない音が出てこない所まで（歌っていない間もまたいで）さかのぼり、そこで最初に歌った音
            # （ユーザー: 転調はその区間の音が新しいスケールの音階に当てはまること。新しいキーにしかない音を最初に歌った所ではない）
            back = [s + l for s, l, q in vn if prv <= s < sg_[0] and q in old_only and l >= 0.25]
            lo = max([sg_[5], prv] + back)
            sung = [s for s, l, q in vn if lo <= s < sg_[0]]
            if sung:
                sg_[0] = min(sung)
        # 終わりも始まりと同じ考え: 新しい音階にしかない音を 0.25 秒以上歌った最後の音のあと、元の音階にしかない音を 0.25 秒以上歌えば、
        # 新しいキーはその最後の音の終わりまで（短い通り道の音は数えない）
        # （道筋は 2 秒刻み・8 秒の枠なので、境目が次の部分に数秒食い込む。2026-12-08 ユーザー: Opera of the wasteland の
        #  サビの出だし「幾億幾千紡いだ奇跡に」の伸ばす A は正しい音（サビは元のキー）なのに、転調の範囲が食い込んで外れ音になっていた）
        last_new = max([s + l for s, l, q in vn if sg_[0] <= s < e2 and q in new_only and l >= 0.25], default=None)
        if last_new is not None and any(last_new <= s < e2 and q in old_only and l >= 0.25 for s, l, q in vn):
            e2 = last_new
        sg_[2] = e2
        last = [s + l for s, l, q in vn if sg_[0] <= s < e2]
        sg_[3] = max(last) if last else e2
    segs = [tuple(x) for x in segs]
    # 長調・短調
    cache = {}

    def notes_by_root(r):
        if r not in cache:
            cache[r] = ear_notes(M, r)
        return cache[r]
    rest = [[0, L]]
    for a, b, e, *_ in segs:
        nr = []
        for x0, y0 in rest:
            if e <= x0 or a >= y0:
                nr.append([x0, y0])
            else:
                if x0 < a:
                    nr.append([x0, a])
                if e < y0:
                    nr.append([e, y0])
        rest = nr
    vg = _mode_margin(M, notes_by_root, g, rest, True, weights=(wv, wa))
    # 道筋の点数（24 キー）でも、曲全体の音階の所で長調と短調の点を比べて足す
    # （2026-12-06: アイムアビリーバーは、上の点数だけだと C マイナー（−0.1）。道筋の点数は E♭ メジャー側（+0.2）。
    #  前は推定したサビだけで決め直して直していたが、サビの推定がぶれると長調・短調まで崩れた）
    sel = np.zeros(len(path_ts), bool)
    for x0, y0 in rest:
        sel |= (path_ts >= x0) & (path_ts < y0)
    if sel.any():
        vg += MODE_PATH_W * float((path_E[sel, g] - path_E[sel, 12 + (g + 9) % 12]).mean())
    # 曲全体の長調・短調は点数の符号で決める（ユーザー: 言い切らずに両方出すのではなく正解を出す）。
    # 2026-12-06: 点数の小さい Into the Sky（+0.10〜+0.23）・Into the Frontier（+0.12〜+0.18）も、試したすべての分離で符号は正しかった。
    # 和音の読み取り（主和音・平行調の和音の長さ、ドミナントからの落ち方、最後の和音）でも見分けようとしたが、短調の落花流水まで長調側に出て使えなかった
    if TONIC_SHIFT and wa == 0:
        # 歌声だけのとき、曲全体の長調・短調も落ち着く音で決める: フレーズの終わりの音が、長調の主和音と平行調の短調の主和音のどちらに落ち着くか
        # （2つの主和音は 2 音が同じで、違うのは長調の 5 度と短調の主音）
        nt_all = _end_notes(vn)
        ends = [q for q in nt_all if q[3] and any(x0 <= q[0] < y0 for x0, y0 in rest)]
        # 終わりの音が、長調の主音と 5 度（ド・ソ）か、短調の主音と 5 度（ラ・ミ）か（「その音で終わった感」）
        fM = sum(q[1] for q in ends if q[2] % 12 in (g, (g + 7) % 12))
        fm = sum(q[1] for q in ends if q[2] % 12 in ((g + 9) % 12, (g + 4) % 12))
        if fM != fm:
            vg = 1.0 if fM > fm else -1.0
    maj_g = vg > 0
    keys = [dict(tonic=g if maj_g else (g + 9) % 12, mode="major" if maj_g else "minor", margin=round(float(vg), 3))]
    mods = []
    for a, b, e, shown_end, src, a0 in segs:
        v = _mode_margin(M, notes_by_root, b, [[a, e]], reliable)
        # 伴奏だけの所で長調・短調の差が小さい（どちらとも言えない）ときは、曲全体と同じ側にする
        # （2026-12-05: イマジネーションの間奏の伴奏だけの所が差 −0.1 で C マイナーになった。正しくは E♭ メジャー）。
        # 歌っている所は点数の符号で決める（2026-12-06: Opera of the wasteland の A・B メロは G♭ メジャー（差 +0.18）で、
        # サビの G♭ マイナー（曲全体）に合わせて E♭ マイナーになった）
        maj = maj_g if (abs(v) < MODE_WEAK and src != "歌声") else (v > 0)
        # span: 転調している範囲（歌のない所を含む）。曲の構成の推定で、伴奏の和音を転調の分だけずらして比べるのに使う
        mods.append(dict(start=round(a, 2), end=round(shown_end, 2), span=[round(min(a0, a), 2), round(e, 2)], tonic=b if maj else (b + 9) % 12,
                         mode="major" if maj else "minor", margin=round(float(v), 3), source=src, scale_root=b))
    if TONIC_SHIFT and wa == 0:
        # 歌声だけのときの転調の見分け: 新しい音が出ただけでなく、落ち着く音（フレーズの終わり）が新しいキーの主和音へ移ったときだけ転調とする
        # （外れ音は、その場だけで元の主和音へ戻る。2026-12-11: 歌声だけだと、Into the Sky のド#・FIRE BIRD のファ# を転調と取り違えた）
        nt_all = _end_notes(vn)
        gt, gm = keys[0]["tonic"], keys[0]["mode"]
        oldT = {gt, (gt + (4 if gm == "major" else 3)) % 12, (gt + 7) % 12}
        keep = []
        for m_ in mods:
            t_, md = m_["tonic"], m_["mode"]
            newT = {t_, (t_ + (4 if md == "major" else 3)) % 12, (t_ + 7) % 12}
            ends = [q for q in nt_all if m_["start"] <= q[0] < m_["end"] and q[3]]
            sn = sum(q[1] for q in ends if q[2] % 12 in newT - oldT)
            so = sum(q[1] for q in ends if q[2] % 12 in oldT - newT)
            if MOD_DEBUG is not None:
                MOD_DEBUG.append(("落ち着く音", m_["start"], m_["end"], sn, so))
            if sn > 0 and sn >= TONIC_SHIFT * so:
                keep.append(m_)
        mods = keep
    acc = find_accidentals(M, g, [(m_["start"], m_["scale_root"], m_["end"]) for m_ in mods], reliable, notes_by_root, lref)
    _align_accompaniment_modes(mods, keys[0], g)
    res = dict(key=keys[0], scale_root=g, modulations=mods, accidentals=acc, vocal_reliable=reliable, vocal_concentration=round(cc, 3),
               accompaniment_scale=[FLAT[r] + " MAJOR側" for r in acc_key])
    res["label"] = label(res)
    return res


def _align_accompaniment_modes(mods, key, g):
    """伴奏だけで見つけた転調（歌っていない所）の長調・短調は、同じ音階で歌っている所があればそれにそろえる
    （2026-12-05: イマジネーションの終わりの伴奏だけの所が C マイナーになった。同じ音階の歌は E♭ メジャー）。曲全体と同じ音階なら曲全体にそろえる"""
    for m in mods:
        if m.get("source") != "伴奏":
            continue
        b = m["scale_root"]
        same = [x for x in mods if x.get("source") == "歌声" and x["scale_root"] == b]
        if same:
            src = max(same, key=lambda x: abs(x["margin"]))
            m["tonic"], m["mode"] = src["tonic"], src["mode"]
        elif b == g:
            m["tonic"], m["mode"] = key["tonic"], key["mode"]


SAME_TONIC = 0.15   # 曲の中の別のキーと主音が同じ（G♭ MAJOR と G♭ MINOR）側へ足す点


def _sabi_mode(M, res, g, sabi, sabi_all):
    """歌声だけの判定の、曲全体の長調・短調をサビで決める。正なら長調、負なら短調、決めないなら 0。
    「どちらで終わった感があるか」（フレーズの終わりの音）と「どちらの主音が多く鳴っているか」（ユーザーの決まり）を足す。
    曲の別の所がはっきり別の長調・短調で、主音が同じなら、その主音の側へ SAME_TONIC を足す（Opera of the wasteland: A・B メロが G♭ MAJOR なら、サビも G♭ が主音に聞こえる）
    （2026-12-24: 曲全体のフレーズの終わりだけで決めると、ゴールデンタイムラバーは A メロの F MINOR と混ざって差が小さく、バーから判定すると F MINOR だけになった。
     12 曲の歌声とバーで、どれも 0.07 以上の差で正しい）"""
    if sum(b - a for a, b in sabi) < max(10, 0.5 * sabi_all):
        return 0.0
    vm = M["vm"]
    LD = M["LD"]
    n = min(len(vm), len(LD))
    sg = ~np.isnan(vm[:n])
    if not sg.any():
        return 0.0
    lref = np.median(LD[:n][sg])
    vn = [x for x in stable_notes(vm) if np.median(LD[int(x[0] / HOP):max(int(x[0] / HOP) + 1, int((x[0] + x[1]) / HOP))]) >= lref - 8]
    ok = lambda t: any(a <= t < b for a, b in sabi)
    H, e = np.zeros(12), np.zeros(12)
    for s, l, p in vn:
        if ok(s):
            H[p % 12] += l
    for s, l, p, end in _end_notes(vn):
        if end and ok(s):
            e[p % 12] += l
    if H.sum() <= 0 or e.sum() <= 0:
        return 0.0
    H, e = H / H.sum(), e / e.sum()
    mi = (g + 9) % 12
    v = (e[g] + e[(g + 7) % 12] - e[mi] - e[(g + 4) % 12]) + (H[g] - H[mi]) + (e[g] - e[mi])
    for t, md in {(m["tonic"], m["mode"]) for m in res["modulations"] if m["scale_root"] != g}:
        if md == "major" and t == mi:
            v -= SAME_TONIC
        elif md == "minor" and t == g:
            v += SAME_TONIC
    return float(v)


def apply_sections(M, res, secs, min_sec=20.0, vocal_only=False, acc_only=False):
    """曲の構成（music-separator の sections.py。[[始, 終, 名前, ...]]）が分かるときの長調・短調。
    1. 曲全体の長調・短調は、サビで決める（サビがその曲のキー。2026-12-05: アイムアビリーバーは曲全体だと A メロの C メジャーの伴奏に
       引っぱられて C マイナーになった。サビで決めると E♭ メジャー）。
    2. A メロ・B メロ・C メロのうち、同じ音階のまま長調・短調だけが曲全体と逆のものは、その区切りを転調として出す
       （例: ゴールデンタイムラバーは A♭ メジャーで、A メロだけ F マイナー）。歌声だけで決め、差が MODE_WEAK 以上・合わせて min_sec 秒以上のときだけ。
    3. 差の小さい転調の長調・短調は、決め直した曲全体と同じ側にする"""
    if not secs:
        return res
    g = res["scale_root"]
    reliable = res.get("vocal_reliable", True)
    cache = {}

    def nb(r):
        if r not in cache:
            cache[r] = ear_notes(M, r)
        return cache[r]
    other = [(m["start"], m["end"]) for m in res["modulations"] if m["scale_root"] != g]

    def cut(regs):   # 別の音階に転調している所を除く
        out = []
        for a, b in regs:
            parts = [[a, b]]
            for x, y in other:
                nxt = []
                for p0, p1 in parts:
                    if p1 <= x or p0 >= y:
                        nxt.append([p0, p1])
                        continue
                    if p0 < x:
                        nxt.append([p0, x])
                    if p1 > y:
                        nxt.append([y, p1])
                parts = nxt
            out += [p for p in parts if p[1] - p[0] > 1.0]
        return out
    groups = {}
    for o in secs:
        name = "サビ" if "サビ" in o[2] else o[2]
        if name in ("イントロ", "間奏", "アウトロ", ""):   # 名前の分からない歌（空の名前）も種類として使わない
            continue
        groups.setdefault(name, []).append([o[0], o[1]])
    sabi = cut(groups.get("サビ", []))
    # サビの大半が別の音階に転調しているなら、残りの切れ端では曲全体の長調・短調を決めない
    # （2026-12-06: イマジネーションはサビが E♭ メジャーへの転調で、サビの前後の切れ端（E♭ が多い）から G♭ の音階を E♭ マイナーとした）
    sabi_all = sum(o[1] - o[0] for o in secs if "サビ" in o[2])
    if USE_SABI_MODE and sum(b - a for a, b in sabi) >= max(10, 0.5 * sabi_all):
        v = _mode_margin(M, nb, g, sabi, True, weights=vocal_acc_weights(M))
        if abs(v) >= MODE_WEAK:   # サビでもどちらとも言えなければ、曲全体の判定のまま
            res["key"] = dict(tonic=g if v > 0 else (g + 9) % 12, mode="major" if v > 0 else "minor", margin=round(float(v), 3), ambiguous=False)
    if vocal_only and reliable:
        v = _sabi_mode(M, res, g, sabi, sabi_all)
        if v:
            res["key"] = dict(tonic=g if v > 0 else (g + 9) % 12, mode="major" if v > 0 else "minor", margin=round(float(v), 3), ambiguous=False)
    key_major = res["key"]["mode"] == "major"
    mods = [m for m in res["modulations"] if m.get("source") != "区切り"]
    for m in mods:
        if abs(m["margin"]) < MODE_WEAK and m.get("source") != "歌声":   # 歌っている所は点数の符号のまま（judge と同じ）
            b = m["scale_root"]
            m["tonic"], m["mode"] = (b, "major") if key_major else ((b + 9) % 12, "minor")
    if reliable or acc_only:
        for name, regs in groups.items():
            # C メロは 1 回しか出てこない区切りなので決め直さない（2026-12-06: ゴールデンタイムラバーの C メロが推定で 2 つの切れ端に分かれ、
            # 「2 回以上出てくる区切り」の決まりをすり抜けて F マイナーになった分離があった）
            if name in ("サビ", "Cメロ"):
                continue
            rg = cut(regs)
            # 区切りの大半が別の音階に転調しているなら、残りの切れ端では決めない（サビと同じ。2026-12-06: Opera of the wasteland で、
            # 推定した B メロの終わりに入ったサビの頭（A メロ・B メロは G♭ メジャーの音階、サビの頭は A メジャーの音階）の切れ端 9 秒ずつから A メジャーと出た）
            if sum(b - a for a, b in rg) < max(min_sec, 0.5 * sum(b - a for a, b in regs)):
                continue
            def sec_margin_vocal(regs_):
                # 歌声だけの判定: フレーズの終わりの音が、長調の主音と 5 度か、短調の主音と 5 度か（曲全体の長調・短調と同じ決め方）
                # 区切りでは「どちらの主音が多く鳴っているか」（歌った長さ）で決める（2026-12-11: ゴールデンタイムラバーの A メロは F 0.20〜0.24・A♭ 0.15）
                hM = sum(d_ for s_, d_, p_ in nb(g) if p_ % 12 == g and any(a_ <= s_ < b_ for a_, b_ in regs_))
                hm = sum(d_ for s_, d_, p_ in nb(g) if p_ % 12 == (g + 9) % 12 and any(a_ <= s_ < b_ for a_, b_ in regs_))
                return SEC_VO_SCALE * (hM - hm) / (hM + hm) if hM + hm > 0 else 0.0

            def sec_margin_acc(regs_):
                # 楽器だけの判定: ベースと和音の音で、長調の主音と短調の主音のどちらが多く鳴っているか
                X = np.zeros(12)
                for a_, b_ in regs_:
                    X += M["bs"][int(a_ / M["hop_acc"]):int(b_ / M["hop_acc"])].sum(0)
                    X += M["ch"][int(a_ / M["hop_acc"]):int(b_ / M["hop_acc"])].sum(0)
                if X.sum() <= 0:
                    return 0.0
                return SEC_VO_SCALE * float(X[g] - X[(g + 9) % 12]) / float(X[g] + X[(g + 9) % 12] + 1e-9)

            def sec_margin(regs_):
                if vocal_only:
                    return sec_margin_vocal(regs_)
                if acc_only:
                    return sec_margin_acc(regs_)
                # 歌声（主音・属音・フレーズの最後の音）に、ベースが長調の主音と短調の主音をどれだけ鳴らしているかの差を足す
                # （耳もメロディの落ち着く音とベースの根音を一緒に聞く。2026-12-06: ゴールデンタイムラバーの 2 番の A メロは歌声だけだと
                #  分離によって +0.05〜−0.37 と揺れ、A メロの F マイナーが出ない分離があった。ベースはどの分離でも F 側（−0.16〜−0.32））
                v_ = _mode_margin(M, nb, g, regs_, reliable, use_acc=False)
                X = np.zeros(12)
                for a_, b_ in regs_:
                    X += M["bs"][int(a_ / M["hop_acc"]):int(b_ / M["hop_acc"])].sum(0)
                if X.sum() > 0 and not vocal_only:   # 歌声だけの判定ではベースを足さない
                    X = X / X.sum()
                    v_ += SEC_BASS_W * float(X[g] - X[(g + 9) % 12])
                return v_
            v = sec_margin(rg)
            # 2 回以上出てくる区切りで、はっきり逆向きの回がないときだけ
            # （2026-12-06: 落花流水の 1 回しかない C メロ（推定で 20 秒以上になった分離）だけで A メジャーと出た。前の作りでも同じ区切りなら同じ誤り）
            per = [sec_margin(cut([r_])) for r_ in regs if cut([r_])]
            if len(per) < 2 or any((x > 0) != (v > 0) and abs(x) >= MODE_WEAK for x in per):
                continue
            if abs(v) >= MODE_WEAK and (v > 0) != key_major:
                for a, b in rg:
                    # 表示の始まりは、その区切りで最初に歌った所（2026-12-06: 推定した A メロがイントロの 0:10 から始まり「0:10の1番のAメロで転調」と出た）
                    first = [s_ for s_, d_, p_ in nb(g) if a <= s_ < b]
                    a = min(first) if first else a
                    mods.append(dict(start=round(a, 2), end=round(b, 2), tonic=g if v > 0 else (g + 9) % 12, mode="major" if v > 0 else "minor",
                                     margin=round(float(v), 3), source="区切り", scale_root=g, section=name))
    if vocal_only and reliable:
        mods = _same_chorus_scale(M, mods, secs, g, nb, reliable)
    _align_accompaniment_modes(mods, res["key"], g)
    res["modulations"] = sorted(mods, key=lambda m: m["start"])
    res["label"] = label(res)
    return res


CHORUS_FIT_TOL = 0.02   # 同じサビの音階にそろえるとき: その回の歌が、まとめて決めた音階にこの差以内で当てはまれば（外れる音の割合）そろえる


def _same_chorus_scale(M, mods, secs, g, nb, reliable):
    """歌声だけの判定: サビはどの回も同じメロディなので、全部の回の歌をまとめて音階を決める（候補は各回で選ばれた音階）。
    ある回の歌が、まとめて決めた音階に、その回の音階と同じくらい（CHORUS_FIT_TOL 以内）かそれ以上に当てはまれば、その回もその音階にする。
    はっきり別の音を歌う転調（ホログラムのラスサビの D MAJOR: F#・C# を歌う）は、まとめた音階に当てはまらないのでそのまま
    （2026-12-12: GATE Ⅱ のサビは D♭ も D もほとんど歌わず、2 番のサビだけ A♭、1 番のサビとラスサビは直前の F に近い E♭ の音階になり、
     ラスサビが C MINOR、1 番のサビが F MAJOR と出た。どのサビも音名の割合はほぼ同じ（A♭ 23〜28%）。ユーザー: サビは A♭ MAJOR）"""
    vn = stable_notes(M["vm"])
    ch = [o for o in secs if "サビ" in o[2]]
    if len(ch) < 2:
        return mods

    def scale_of(o):
        a, b = o[0], o[1]
        best, cov = g, 0.0
        for m in mods:
            c = min(b, m["end"]) - max(a, m["start"])
            if c > cov and c >= 0.5 * (b - a):
                best, cov = m["scale_root"], c
        return best

    def outside(d, r):
        return float(d[[p for p in range(12) if p not in scale(r)]].sum() / d.sum()) if d.sum() > 0 else 1.0
    cur = [scale_of(o) for o in ch]
    # 転調の始まりがサビの直前（4 秒以内）にあり、そこからサビまでに新しい音階にしかない音を歌っていないか、歌った後に元の音階にしかない音が
    # 戻ってくれば、転調はサビの最初の音から
    # （人はサビに入った所でキーが変わったと聞く。2026-12-12: GATE Ⅱ の 2 番のサビへの A♭ MAJOR の転調が、F と A♭ のどちらにもある音だけの
    #  B メロの最後「大切なのも変わらないだろう」の途中 1:55 から始まり「2番のBメロで転調」と出た。ユーザー: 2 番のサビで転調）
    for o in ch:
        for m in mods:
            if m["scale_root"] == g or not (o[0] - 4.0 < m["start"] < o[0]) or m["end"] <= o[0]:
                continue
            new_only, old_only = scale(m["scale_root"]) - scale(g), scale(g) - scale(m["scale_root"])
            # 新しい音階にしかない音を歌っていても、その後サビまでに元の音階にしかない音が戻ってくれば、まだ元のキー（通り過ぎる音）
            # （GATE Ⅱ の 1:55「大切なのも」の D♭ の後に A）
            nw = [s for s, l, p in vn if m["start"] <= s < o[0] and p in new_only]
            od = [s for s, l, p in vn if m["start"] <= s < o[0] and p in old_only and l >= 0.12]
            if nw and not (od and max(od) > min(nw)):
                continue
            first = [s for s, l, p in vn if o[0] <= s < o[1]]
            if first:
                m["start"] = round(min(first), 2)
    cands = sorted(set(cur))
    if len(cands) < 2:
        return mods
    D = [_dur(vn, o[0], o[1]) for o in ch]
    tot = sum(D)
    pooled = min(cands, key=lambda r: outside(tot, r))
    new = list(mods)
    for o, r0, d in zip(ch, cur, D):
        if r0 == pooled or d.sum() <= 0 or outside(d, pooled) > outside(d, r0) + CHORUS_FIT_TOL:
            continue
        # この回の転調を外し、まとめた音階にする
        new = [m for m in new if not (min(o[1], m["end"]) - max(o[0], m["start"]) >= 0.5 * (o[1] - o[0]))]
        if pooled != g:
            same = [m for m in new if m["scale_root"] == pooled]
            if same:
                tonic, mode = same[0]["tonic"], same[0]["mode"]
            else:
                v = _mode_margin(M, nb, pooled, [[o[0], o[1]]], reliable)
                tonic, mode = (pooled, "major") if v > 0 else ((pooled + 9) % 12, "minor")
            first = [s for s, l, p in vn if o[0] <= s < o[1]]
            new.append(dict(start=round(min(first) if first else o[0], 2), end=round(o[1], 2), span=[round(o[0], 2), round(o[1], 2)],
                            tonic=tonic, mode=mode, margin=0.0, source="歌声", scale_root=pooled))
    return new


ACC_DEBUG = None
SAME_HELD = 0.2   # 同じメロディの外れ音にそろえるとき、その音をぴたりと伸ばしている長さ（秒）
# 歌声だけの判定（judge(M, vocal_only=True)）の決まり。すべて「転調はその区間の音が新しいスケールの音階に当てはまること・
# 外れた音を除いてスケールを決め、どちらが多く鳴っているか・どちらで終わった感があるかで長調・短調を決める」（ユーザーの決まり）に合わせたもの
VO_MIN_NEW = 1        # 歌声だけの転調: 新しいスケールにしかない音が 1 種類でもはっきり出ていればよい（伴奏で 2 種類目を確かめられないため）
VO_TONIC_SHIFT = 2.0  # 歌声だけの転調: フレーズの終わりが、新しい主和音の音で、元の主和音の音の 2 倍以上（外れ音はその場で元へ戻る）
VO_WOB_GAP = 0.4      # 歌声だけ: 前後が同じ高さの音に挟まれた短い揺れ（すき間 0.4 秒未満）は、スケールを決める音に入れない
SEC_VO_SCALE = 2.0   # 歌声だけの区切りの長調・短調: 主音の長さの差の割合を何倍して MODE_WEAK と比べるか
# 歌声のない曲の見分け（has_vocals）: 伴奏（ギター・ピアノ・その他＋ベース）が分けた歌声よりこれ以上大きければ、歌声なし。
# 2026-12-11: 歌声を抜いた音を分離すると 29〜41dB（ホログラム・Opera・FIRE BIRD）。歌声のある 12 曲は -67〜6dB。間を取って 18dB
NOVOCAL_MAX_ACC_DB = 18.0
VO_UNFIT = 0.72     # 歌声だけの判定: 16 秒の中で、どの音階にもこの割合未満しか当てはまらない所は「判定できない所」
VO_SCALE_W = 0.5      # 歌声だけ: スケールは音階への当てはまりを先に見て、主音の点数は半分の重さ（当てはまりが同じときの決め手）
MOD_DEBUG = None
ACC_CHORD_W = 0.2    # 楽器だけの判定: 主和音の点数の重さ（音階への当てはまりを優先する）
ACC_OLD_RATIO = 0.5   # 楽器だけの判定の転調: 元のキーにしかない音が、新しいキーにしかない音の何倍未満か
SM_DEBUG = None    # 確かめ用: リストを入れると、外れ音の候補と除いた理由を記録する
HC_DEBUG = None     # 確かめ用: リストを入れると、倍音の中心を測った音と値を記録する
ARTIC_DB = 6.0      # 文字の切れ目とみなす声の途切れ（dB）
WEAK_DB = 1.5       # 前後より弱い音とみなす差（dB）
CENTER_TOL = 0.15   # 半音の真ん中からのずれ（その歌手のふだんのずれとの差。半音）
HARM_CENTER_TOL = 0.1  # 倍音から測った高さの中心が、このずれ以内なら半音の真ん中（読み取った高さのずれより厳しく見る）
NEIGHBOR_RATIO = 0.6  # 半音隣の音階の音が、読んだ音のこの割合以上の強さで鳴っていれば読み違い
BLEED_RATIO = 1.0     # 伴奏が同じ音名を歌声より強く鳴らしていれば、歌声のトラックに漏れた楽器の音


def _align_notes(A, B):
    """2 つの音の並び [(始まり, 長さ, 高さ)] の対応。高さ（音名）が同じ音どうしを対応させ、合わない音は長さの分だけ損とする（短い音は飛ばしやすい）。
    戻り値は {A の番号: B の番号}（音名が同じで対応した音だけ）"""
    n, m = len(A), len(B)
    D = np.full((n + 1, m + 1), np.inf)
    D[0, 0] = 0
    P = {}
    for i in range(n + 1):
        for j in range(m + 1):
            if D[i, j] == np.inf:
                continue
            if i < n and j < m:
                same = A[i][2] % 12 == B[j][2] % 12
                c = D[i, j] + (0 if same else A[i][1] + B[j][1])
                if c < D[i + 1, j + 1]:
                    D[i + 1, j + 1] = c
                    P[(i + 1, j + 1)] = (i, j, same)
            if i < n and D[i, j] + A[i][1] < D[i + 1, j]:
                D[i + 1, j] = D[i, j] + A[i][1]
                P[(i + 1, j)] = (i, j, False)
            if j < m and D[i, j] + B[j][1] < D[i, j + 1]:
                D[i, j + 1] = D[i, j] + B[j][1]
                P[(i, j + 1)] = (i, j, False)
    pairs, i, j = {}, n, m
    while (i, j) in P:
        pi, pj, same = P[(i, j)]
        if same and pi == i - 1 and pj == j - 1:
            pairs[pi] = pj
        i, j = pi, pj
    return pairs


def find_accidentals(M, g, segs, reliable, notes_by_root, lref):
    """一時的な外れ音: 転調していない所（転調した区間はその区間のキー）で、その時のキーにない音を、長さに関係なく記録する。
    読み違いは秒数ではなく形で除く: 主旋律より小さい声（掛け声・混ざった別の声）・音程が半音の間で揺れる声・
    同じ文字の中のずり上げ・ずり下げ・揺れ・転調の境目
    （2026-12-06 ユーザー: 0.3 秒以上のような秒数の決まりはやめ、読み違いそのものを見分ける。前は 6 秒の中で 0.5 秒以上・15% 以上・1 回 0.3 秒以上）"""
    if not reliable:
        return []
    vm, LD = M["vm"], M["LD"]
    # 半音からのずれを線と比べる所（on_pitch の最後と centered）は、丸める前の高さで測る（unrounded_pitch）。
    # 音の切れ端を分ける所などまで丸める前の高さにすると、ケイドイドに正解にない E（0:39）が出たので、そこは丸めた高さのまま（2026-12-28）
    vf = M.get("VF", vm)
    L = M["dur"]
    sg = ~np.isnan(vm[:len(LD)])

    def key_at(t):
        for a, b, e in segs:
            if a <= t < e:
                return b
        return g

    def loud_ok(a, b):
        # 音の大きい所（上位 25%）で測る。伸ばして弱まっていく音も主旋律のまま
        # （2026-12-05: 6 つに分けた歌声で、落花流水の 0:50「うの」の F を 2.5 秒伸ばす音が、中央値では足切りを 0.4dB 下回って抜けた）
        s_ = slice(int(a / HOP), int(b / HOP))
        # 主旋律と同じくらいの大きさ（3dB 以内）の声だけを外れ音にする
        # （2026-12-05: ゴールデンタイムラバーの間奏の掛け声（主旋律より 7dB ほど小さい）の音が、分離のたびに声あり・なしが入れ替わり、
        #  外れ音が E だけ・D と E と B と毎回変わった。歌詞の所の外れ音は 8 曲・3 通りの分離とも +0.6dB 以上、掛け声は −6.7dB 以下）
        m_ = sg[s_]
        return m_.any() and np.percentile(LD[s_][m_], 75) >= lref - 3

    def conc(a, b):
        s = vm[int(a / HOP):int(b / HOP)]
        x = s[~np.isnan(s)]
        return abs(np.mean(np.exp(2j * np.pi * (x - np.round(x))))) if len(x) > 20 else 0
    nt = []
    for k in {g} | {b for a, b, e in segs}:
        nt += [q for q in notes_by_root(k) if key_at(q[0]) == k]
    nt_all = sorted(nt)   # 小さい声も含めた全部の音
    # 高さの読みの乱れを数えるための音: 読み取ったままの高さ（倍音で 1 オクターブを整える前）。
    # 整える段階は、歌声のトラックに残った別の声の強さの比で、分離によって 1 オクターブ変えたり変えなかったりする
    # （2026-12-07: 0.1 秒の音を、ある分離でだけ整える段階で 1 オクターブ上に変え、すぐ前の本物の外れ音が「読みの乱れ」で落ちた。
    #  読み取ったままの高さは、どの分離でも同じだった）
    nt_raw = []
    for k in {g} | {b for a, b, e in segs}:
        nt_raw += [q for q in read_notes(M["vm"], k, M["ONS"], M["LD"], M["CQ"], fc=M.get("FC"), tu=float(M.get("TU", 0.0))) if key_at(q[0]) == k]
    nt_raw = sorted(nt_raw)
    nt = sorted(q for q in nt if loud_ok(q[0], q[0] + q[1]))
    bounds = [x for a, b, e in segs for x in (a, e)]
    raw = [(x, d, q) for x, d, q in stable_notes(vm) if loud_ok(x, x + d)]   # キーに寄せない歌声の音（どのキーかを調べるため）

    def near_other_key(s, p):
        """転調の区間のすぐ外（15 秒以内）の音で、転調したキーに含まれ、区間の端からその音までの間に元のキーにしかない音を
        0.25 秒以上続けて歌った所がなければ、まだ転調したキーの中とみなす（転調の端の位置は分離のわずかな違いで数秒揺れる。
        2026-12-05: 落花流水を分離するたびに、転調の終わりが早めに判定された回だけ、ラスサビの G（G マイナーの主音）が外れ音になった）"""
        for a0, b0, e0 in segs:
            old_only = scale(g) - scale(b0)
            if p not in scale(b0):
                continue
            if e0 <= s <= e0 + 15:
                between = [(d, q % 12) for x, d, q in raw if e0 <= x < s]
            elif a0 - 15 <= s < a0:
                between = [(d, q % 12) for x, d, q in raw if s < x <= a0]
            else:
                continue
            # 元のキーに戻った証拠: 元のキーにしかない音を 0.25 秒以上続けて歌った所がある（0.15 秒ほどの、音から音へ移る途中の音は数えない）
            if not any(q in old_only and d >= 0.25 for d, q in between):
                return True
        return False
    TU = M.get("TU", 0.0)

    def on_pitch(s, d, p):
        """その音を歌っている間の 75% 以上で、高さ（合わせ直す前の高さ）が外れ音の半音から 0.3 半音以内にあるか。
        2026-12-06: らしさの「変わりゆく生活が正しい」の「しい」は、ドとレ♭の間を揺れていて（レ♭の 0.3 半音以内は 44〜58%）、
        分離によってレ♭の外れ音になったりならなかったりした（ユーザー: どう考えてもドの音）。Into the Sky の D♭ は 5 通りの分離とも 91%、
        ユーザーが確かめた落花流水の F・B♭ もこの範囲。中心の高さだけで決めると分離のたびに 0.1 半音ほど動き、境目（0.15）に近かった"""
        # 別の音をまたいで 1 つの音に読まれた所は、その別の音（文字の切れ目、または音階の中の別の音に 0.08 秒以上止まる所）で分け、
        # その音の高さでいる分の 6 割以上が入る切れ端だけで測る（2 つの音を行き来する声は切れ端に散らばるので分けない）
        # （2026-12-07: 「今は」の「い」（G）と「ま」（G♭）が分離によって 1 つの G♭ に読まれ、「い」の G の分で揺れる高さとして落ちた）
        a0, b0 = int(s / HOP), int((s + d) / HOP)
        w0 = vm[max(0, int((s - 3) / HOP)):int((s + 3) / HOP)]
        w0 = w0[~np.isnan(w0)] + TU
        loc0 = float(np.median(w0 - np.round(w0))) if len(w0) else 0.0
        x0 = vm[a0:b0] + TU - loc0
        rel = (x0 - p) - 12 * np.round((x0 - p) / 12)
        isp = np.abs(rel) <= 0.5
        cut = np.zeros(len(x0), bool)
        for o in ons:
            if s + 0.04 < o < s + d - 0.04:
                cut[int(o / HOP) - a0] = True
        sc0 = scale(key_at(s))
        # その音から 0.7 半音より離れた所が 4 つ（0.08 秒）以上続き、その間の高さの中央が音階の中の音なら、別の音に止まっている所
        other = ~np.isnan(x0) & (np.abs(rel) > 0.7)
        k = 0
        while k < len(x0):
            if other[k]:
                j = k
                while j < len(x0) and other[j]:
                    j += 1
                if j - k >= 4 and int(np.round(np.median(x0[k:j]))) % 12 in sc0:
                    cut[k:j] = True
                k = j
            else:
                k += 1
        if cut.any() and isp.sum() >= 3:
            pieces, st = [], None
            for k in range(len(x0) + 1):
                if k < len(x0) and not cut[k]:
                    st = k if st is None else st
                elif st is not None:
                    pieces.append((st, k))
                    st = None
            if pieces:
                a, b = max(pieces, key=lambda ab: isp[ab[0]:ab[1]].sum())
                if isp[a:b].sum() >= 0.6 * isp.sum():
                    s, d = (a0 + a) * HOP, (b - a) * HOP
        # 頭のしゃくり上げ・落とし込み（跳んだ先に届くまでの、SCOOP_STAY + 0.04 秒以内）は数えない。音の読み取り（scoops）が、
        # しゃくりを着いた音に含めるようになったので、含めたまま測ると、着いた高さに止まっている音まで揺れる高さになる
        # （2026-12-22: YuE2 の曲で、B♭→（C のあたりに 0.16 秒）→D と入り、D に 0.24 秒止まる音が、この確かめで落ちていた）
        i0, i1 = int(s / HOP), int((s + d) / HOP)
        r0 = vm[i0:i1] + TU - loc0 - p
        r0 = np.abs(r0 - 12 * np.round(r0 / 12))
        k0 = 0
        while k0 < len(r0) and not r0[k0] <= 0.5:
            k0 += 1
        # 着いた後も 0.12 秒以上その高さに続けて止まる時だけ
        if 0 < k0 <= int(round((SCOOP_STAY + 0.04) / HOP)) and len(r0) >= k0 + 6 and np.all(r0[k0:k0 + 6] <= 0.5):
            s = (i0 + k0 + 0.5) * HOP
            d = (i1 - i0 - k0) * HOP
        v = vf[int(s / HOP):int((s + d) / HOP)]
        v = v[~np.isnan(v)] + TU
        if not len(v):
            return False
        # その歌手の前後 3 秒のふだんの高さ（全体に高め・低めに歌う所）を引いてから測る
        # （2026-12-06: ゴールデンタイムラバー 4:34 は全体に 0.2 半音高く、引かずに測ると分離ごとに 71%・75% と境目を行き来した）
        w = vf[max(0, int((s - 3) / HOP)):int((s + 3) / HOP)]
        w = w[~np.isnan(w)] + TU
        loc = float(np.median(w - np.round(w))) if len(w) else 0.0
        dist = np.minimum(np.abs((v - p) - 12 * np.round((v - p) / 12) - loc), 12)
        return float((dist <= 0.3).mean()) >= 0.75
    out = {}
    ons = np.asarray(M.get("ONS", []), float)

    def syllable(s):
        """その音を含む 1 文字の範囲（文字の歌い出し ONS から次の歌い出しまで）"""
        st = ons[ons <= s + 0.06]
        en = ons[ons > s + 0.06]
        return (st.max() if len(st) else 0.0), (en.min() if len(en) else L)

    def ornament(i, s, d, q):
        """読み違い（その文字で落ち着いた音ではない）か。秒数の境目は使わず、同じ文字の中の音の並びで決める:
        - ずり上げ・ずり下げ: 文字の頭か終わりにあり、同じ文字の中で隣り合う、もっと長く歌う音へ 2 半音以内でつながる
        - 揺れ: 文字の途中で、前後が同じ文字の中の同じ音（2 半音以内）に挟まれ、その音のほうが長い
        （2026-12-06: FIRE BIRD の「高くても」の「て」の E は、前後で声が切れて文字全体が E。ユーザー: E で合っている。
         落花流水の「のでしょう」の「しょ」の C は、声が切れずに D♭ へ上がるずり上げで、文字の大半は D♭。ユーザーの正解は F・B♭）"""
        a0, b0 = syllable(s)
        # 同じ文字の中の音: 音の真ん中がその文字の範囲にある（前の文字の音の終わりが少しかかっているだけの音は入れない）
        inside = [(j, x) for j, x in enumerate(nt) if a0 <= x[0] + x[1] / 2 < b0 and j != i]
        prev = [(j, x) for j, x in inside if j == i - 1 and s - (x[0] + x[1]) < 0.1]
        nxt = [(j, x) for j, x in inside if j == i + 1 and x[0] - (s + d) < 0.1]

        def leads(x):
            return abs(x[2] - q) <= 2 and x[1] > d
        first = not any(x[0] < s for j, x in inside)
        last = not any(x[0] > s for j, x in inside)
        if first and nxt and leads(nxt[0][1]):
            return True
        # 文字の歌い出しを音階の外の音で入り、同じ文字のまま（次の文字の頭が来る前に）すぐ隣（2 半音以内）の音階の音へ移る: ずり上げ・ずり下げ。
        # 移った先の長さは比べない（2026-12-07: 移った先の音が 0.20 秒か 0.18 秒かという長さの違いだけで、分離によって外れ音になった）
        # 移った先が 1 オクターブ違いで読まれていても、同じずり上げ・ずり下げ
        # （2026-12-22 ユーザー: Opera of the wasteland 3:46「一際」の「わ」は B。頭の A# の先の B が 1 オクターブ上に読まれていて、A# を外れ音にしていた）
        if first and nxt and abs((nxt[0][1][2] - q + 6) % 12 - 6) <= 2 and nxt[0][1][2] % 12 in scale(key_at(s)) \
                and not (len(ons) and np.any((ons > s + 0.06) & (ons <= nxt[0][1][0] + 0.06))):
            return True
        if last and prev and leads(prev[0][1]):
            return True
        # 文字の切れ目をまたがずに隣の長い音へ続く（次の文字の頭が来る前に移る）: ずり上げ・ずり下げ
        # （Into the Sky 0:33 の B→D♭→D は、D♭ から声が切れずに D へ続く。FIRE BIRD の E→F は F の頭で次の文字「も」になる）
        def joined(t0, t1):
            return not (len(ons) and np.any((ons > t0 + 0.06) & (ons <= t1 + 0.06)))
        if i + 1 < len(nt) and nt[i + 1][0] - (s + d) < 0.1 and leads(nt[i + 1]) and joined(s, nt[i + 1][0]):
            return True
        if i > 0 and s - (nt[i - 1][0] + nt[i - 1][1]) < 0.1 and leads(nt[i - 1]) and joined(nt[i - 1][0], s):
            return True
        # 同じ文字の中で、その音と別の 1 つの音を行き来する（2 回以上入れ替わる）: 重なった 2 つの声を交互に拾っている
        # （アイムアビリーバー 3:39 の「D♭ B♭ D♭ B♭」。1 文字の中で 3 半音を 0.1 秒ごとに行き来はしない）
        a0, b0 = syllable(s)
        fr = vm[int(a0 / HOP):int(b0 / HOP)]
        fr = np.round(fr[~np.isnan(fr)] + TU).astype(int) % 12
        seq = [x for k_, x in enumerate(fr) if k_ == 0 or x != fr[k_ - 1]]
        # 相手が 2 半音以上離れているときだけ（半音の行き来はビブラート。Into the Sky 0:54 の D♭ を伸ばす所は C と行き来する）
        # その音→2 半音以上離れた音→その音、と戻る所があるときだけ（伸ばす音の終わりに次の音の高さが少し入るのは行き来ではない。Opera 1:16 の A）
        qq = q % 12
        if any(x == qq and z == qq and min((y - qq) % 12, (qq - y) % 12) >= 2 for x, y, z in zip(seq, seq[1:], seq[2:])) and len(set(seq)) <= 3:
            return True
        # 前後の落ち着いた音（その音より長く歌う、すぐ前・すぐ後の音）
        before = [x for x in nt[max(0, i - 3):i] if x[1] > d and s - (x[0] + x[1]) < 0.3]
        after = [x for x in nt[i + 1:i + 4] if x[1] > d and x[0] - (s + d) < 0.3]
        if before and after:
            b_, a_ = before[-1][2], after[0][2]
            # 行き過ぎ: 次に落ち着く音が、前の音とその音の間にある（落花流水の「未来」の「未」: A→G→A♭。耳には A→A♭）
            if min(b_, q) < a_ < max(b_, q) and abs(a_ - q) <= 2:
                return True
            # 通り過ぎ: 前後の落ち着いた音の間にその音があり、前後が全音以内（落花流水 0:13 の A→B♭→B。耳には A→B）か、
            # 文字の頭でない（同じ文字の中で大きく跳ぶ途中を通った高さ。アイムアビリーバー 3:39 の B♭2→D♭4→F4）
            if min(b_, a_) < q < max(b_, a_) and (abs(a_ - b_) <= 2 or not (len(ons) and np.abs(ons - s).min() <= 0.06)):
                return True
            # 前後の音の間にあって、前後より弱い（上がる・下がる途中で軽く通る音。らしさ 2:41 の G→A♭→C の A♭ は前後より 2dB 小さく、
            # 分離によって G とも A♭ とも読まれた）
            def lv(x):
                return float(np.percentile(LD[int(x[0] / HOP):max(int(x[0] / HOP) + 1, int((x[0] + x[1]) / HOP))], 75))
            if min(b_, a_) < q < max(b_, a_) and lv((s, d)) <= min(lv(before[-1]), lv(after[0])) - WEAK_DB:
                return True
        if prev and nxt and prev[0][1][2] == nxt[0][1][2] and abs(prev[0][1][2] - q) <= 2:
            # 前後が同じ音の間で、文字の切れ目（声の途切れ）がない: 揺れ（ゴールデンタイムラバー 5:02 の A♭→A→A♭）
            # 文字の切れ目があれば、その文字の音（FIRE BIRD の F→「て」の E→F。E の前で声が 23dB 途切れる）
            i0 = int(s / HOP)
            lv = LD[i0:max(i0 + 1, int((s + d) / HOP))]
            if LD[max(0, i0 - 3):i0 + 1].min() - np.percentile(lv, 75) > -ARTIC_DB:
                return True
        return False

    def centered(s, d, p):
        """音の高さの中心が、その歌手の前後 3 秒のふだんのずれと比べて、半音の真ん中にあるか（2 つの音の間で歌っている声は読み違い）。
        （2026-12-06: 落花流水の「未来」の「未」の G は +0.2 半音（A から下がる途中）、ゴールデンタイムラバーの「キメて」の「キ」の A は +0.3 半音で、
         ユーザーの正解にない音。本物の FIRE BIRD の E・B、落花流水の F・B♭、Into the Sky の D♭ はどれも 0.1 半音以内）"""
        v = vf[int(s / HOP):max(int(s / HOP) + 1, int((s + d) / HOP))]
        v = v[~np.isnan(v)] + TU
        w = vf[max(0, int((s - 3) / HOP)):int((s + 3) / HOP)]
        w = w[~np.isnan(w)] + TU
        if not len(v) or not len(w):
            return False
        dv = (v - p) - 12 * np.round((v - p) / 12) - np.median(w - np.round(w))
        # 測るのはその半音の近く（0.5 半音以内）にいる間だけ。下から入ってくる途中の高さは混ぜない
        # （2026-12-06: アイムアビリーバーの「何か」の「か」は D から E へ入る。分離によって D の所までその音に含まれ、平均が下がって落ちた）
        dv = dv[np.abs(dv) <= 0.5]
        if len(dv) < 3:
            return False
        # その間に一方向へ 0.5 半音以上ずれていく音は、止まらずに移っていく途中（Opera 2:41・ケイドイド 1:01 の E）。
        # ビブラートは上下に揺れるだけなので、伸ばす音はずれが小さい
        tt = np.arange(len(dv)) * HOP
        if abs(np.polyfit(tt, dv, 1)[0]) * tt[-1] >= 0.5:
            return False
        # 高さの平均（ビブラートは真ん中を中心に上下するので平均で真ん中が出る）が、その歌手のふだんの高さで見た半音の真ん中付近にある
        # （ゴールデンタイムラバー 5:02 の A は A♭ 寄りに居続けていて平均が低い。Into the Sky 0:54 の D♭ のような伸ばす音は上下に揺れても平均は真ん中）
        if abs(float(np.mean(dv))) <= CENTER_TOL:
            return True
        # 読み取った高さが外れていても、倍音から測った高さの中心が真ん中なら、読み取りのずれ（声の音は半音の真ん中）
        # （2026-12-07: 本物の外れ音で、読み取った高さは +0.2〜0.24 半音・倍音の中心は +0.01〜0.09 の音が、分離によって落ちた。
        #  読み違いの音は倍音の中心も 0.11〜0.31 ずれていた。倍音で通すのは、はっきり真ん中にある時だけ）
        hc = harmonic_center(s, d, p)
        return hc is not None and abs(hc) <= HARM_CENTER_TOL

    def harmonic_center(s, d, p):
        """その音と読めた間（0.5 半音以内）の倍音の強さから測った高さの、半音の真ん中からのずれ（その歌手のふだんのずれを引く）"""
        FCm = M.get("FC")
        if FCm is None:
            return None
        a, b = int(s / HOP), max(int(s / HOP) + 1, int((s + d) / HOP))
        v = vm[a:b] + TU
        w = vm[max(0, int((s - 3) / HOP)):int((s + 3) / HOP)]
        w = w[~np.isnan(w)] + TU
        if not len(w):
            return None
        loc = float(np.median(w - np.round(w)))
        dv = (v - p) - 12 * np.round((v - p) / 12) - loc
        sel = np.abs(np.nan_to_num(dv, nan=9.0)) <= 0.5
        sel = sel[:max(0, FCm.shape[1] - a)]
        if sel.sum() < 3:
            return None
        q = float(np.round(np.median(v[:len(sel)][sel])))
        X = FCm[:, a:a + len(sel)][:, sel].mean(1)
        g = np.arange(len(X))
        cs = np.arange(q - 0.5, q + 0.51, 0.02)
        sv = [sum(np.interp((c + 12 * np.log2(k) - 36) * 10, g, X) / k ** 0.5 for k in range(1, 6)) for c in cs]
        out = float(cs[int(np.argmax(sv))] - q - loc)
        if globals().get("HC_DEBUG") is not None:
            HC_DEBUG.append((round(s, 2), round(out, 2)))
        return out

    # 同じメロディの所（1 番と 2 番のように長く続けて一致する所）。曲ごとに 1 回だけ求める
    _same = {}

    def key_shift(t):
        """その時刻のキーが、曲全体のキーから何半音ずれているか（転調の分）"""
        return ((key_at(t) - g + 6) % 12) - 6

    def same_melody_parts():
        if "parts" in _same:
            return _same["parts"]
        gh = 0.25
        n = int(L / gh)
        pg = np.full(n, np.nan)
        for k in range(n):
            x = vm[int(k * gh / HOP):int((k + 1) * gh / HOP)]
            x = x[~np.isnan(x)]
            if len(x) >= 3:
                pg[k] = np.median(x) - key_shift(k * gh)   # 転調した所は転調の分を戻して比べる（区切りの推定と同じ）
        w = 24   # 6 秒分の並びどうしで似ている度合いを見る（区切りの推定と同じ比べ方）
        P = np.array([pg[i:i + w] if i + w <= n else np.r_[pg[i:], np.full(i + w - n, np.nan)] for i in range(n)])
        parts = []
        for lag in range(int(5 / gh), n):
            dd = np.abs((P[lag:] - P[:n - lag] + 6) % 12 - 6)
            ok = ~np.isnan(dd)
            cnt = ok.sum(1)
            sim = np.where(cnt >= w // 2, np.exp(-np.where(ok, np.minimum(dd, 3), 0).sum(1) / np.maximum(cnt, 1)), 0)
            good = sim >= 0.4
            i = 0
            while i < len(good):
                if good[i]:
                    j, miss = i, 0
                    while j < len(good) and (good[j] or miss < 8):
                        miss = 0 if good[j] else miss + 1
                        j += 1
                    j -= miss
                    a, b = i * gh, (j - 1) * gh + w * gh
                    if b - a >= 14.0:   # 1 番と 2 番のように、行をまたいで長く同じメロディが続く所だけ
                        parts.append((a, b, lag * gh))
                    i = j
                else:
                    i += 1
        _same["parts"] = parts
        if SM_DEBUG is not None:
            SM_DEBUG.append(("parts", parts))
        return parts

    def same_melody_in_scale(s, q):
        """同じメロディの所（長く続けて一致する所）と照らし合わせ、そこでは同じ位置の音をどこでも音階どおりに歌っていれば、
        歌い手が意図せず外した音（2026-12-07 ユーザー: 同じメロディで外れていない所と照らし合わせれば分かる。両方外れていたら外れ音）。
        音どうしの対応は、高さが同じ音どうしを目印に付け、短い音は飛ばしてよい。相手では目印の間に何も歌っていなければ、前の目印の音を相手とする。
        同じメロディの所がなければ、外れ音のまま"""
        found = same_places(s, q)
        verdict = []
        for o, near in found:
            # 相手が転調した所なら、転調の分を戻して同じ音かを見る。音階どおりかは、相手の所のキーで見る。
            # 同じ位置のまわり（前後の目印の間）で同じ外れ音を歌っていれば、そこでも外れている
            same_note = any((x[2] - key_shift(x[0])) % 12 == (q - key_shift(s)) % 12 for x in near + [o])
            verdict.append(not same_note and o[2] % 12 in scale(key_at(o[0])))
            if SM_DEBUG is not None:
                SM_DEBUG.append((round(s, 1), q, round(o[0], 2), o[2], verdict[-1]))
        return bool(verdict) and all(verdict)

    def same_places(s, q):
        """この音と同じメロディの所で、同じ位置に歌っている音 [(音, そのまわりの音)]"""
        stab = [(s_, d_, int(round(q_))) for s_, d_, q_ in stable_notes(vm)]
        # 候補の音そのもの（同じ高さで、時刻がいちばん近い音）を選ぶ。高さの違う隣の音を取り違えない
        cand = [k for k in range(len(stab)) if stab[k][2] % 12 == q % 12]
        me = min(cand, key=lambda k: abs(stab[k][0] - s)) if cand else None
        if me is None or abs(stab[me][0] - s) > 0.5:
            return []
        def counterparts(n0):
            """その音と同じメロディの所で、同じ位置に歌っている音（同じメロディの所ごとに 1 つ）"""
            out = []
            for a, b, lag in same_melody_parts():
                for sign in (1, -1):
                    a0, b0 = (a, b) if sign > 0 else (a + lag, b + lag)
                    if not (a0 <= n0[0] < b0):
                        continue
                    a1, b1 = a0 + sign * lag, b0 + sign * lag
                    A = [x for x in stab if a0 <= x[0] < b0]
                    B = [x for x in stab if a1 <= x[0] < b1]
                    if n0 not in A or not B:
                        continue
                    ka = A.index(n0)
                    pairs = _align_notes(A, B)
                    lo = max([k for k in pairs if k < ka], default=None)
                    hi = min([k for k in pairs if k > ka], default=None)
                    # 前後の目印の間に相手が歌った音（同じ位置の音のまわり。外れ音をそこでも歌っているかを見る）
                    near = B[pairs[lo] + 1:pairs[hi]] if lo is not None and hi is not None else []
                    if ka in pairs:
                        o = B[pairs[ka]]
                    else:
                        if lo is None or hi is None:
                            continue
                        mid = B[pairs[lo] + 1:pairs[hi]]
                        if mid:
                            o = max(mid, key=lambda x: x[1])
                        elif A[hi][2] % 12 == A[ka][2] % 12 and hi == ka + 1:
                            o = B[pairs[hi]]   # すぐ後ろが同じ高さの音（1 つの音が 2 つに切れて読めた所）なら、その音の相手
                        else:
                            o = B[pairs[lo]]
                    out.append((o, near or [o]))
            return out
        # 同じメロディの所をすべて集める。A と B が同じで B と C が同じなら、A と C も同じメロディ
        # （1 番のサビ・2 番のサビ・別の所のように 3 か所以上あるとき、分離によって 1 組のつながりを見落としても同じ答えになるように）
        found, todo = [], [stab[me]]
        while todo:
            n0 = todo.pop(0)
            for o, near in counterparts(n0):
                if abs(o[0] - stab[me][0]) < 2 or any(abs(o[0] - x[0][0]) < 2 for x in found):
                    continue
                found.append((o, near))
                todo.append(o)
        return found

    def tangled(i, s, d):
        """高さの読みが乱れている所か: すぐ近く（前後 0.5 秒）で、隣り合う音が 7 半音以上跳ぶ所が 2 つ以上ある
        （人はそんな速さで大きく行き来できない。重ねた別の声や 1 オクターブの取り違え。アイムアビリーバーの「どうだっていいさ」の所は
         B♭2→D♭3→B♭4→C3→B♭4 と読めていて、ユーザーが聞いた音は A♭→G）"""
        # 高さを整える前と後の両方で乱れているときだけ、読みの乱れとする（整える段階で 1 オクターブ変わるだけの所は乱れではない）
        def count(src):
            near = [x for x in src if x[0] + x[1] > s - 0.5 and x[0] < s + d + 0.5]
            return sum(1 for x, y in zip(near, near[1:]) if abs(y[2] - x[2]) >= 7 and y[0] - (x[0] + x[1]) < 0.1)
        return count(nt_all) >= 2 and count(nt_raw) >= 2

    FC = M.get("FC")

    def neighbor_sounds(s, d, q):
        """隣の音階の音も鳴っているか: その音と読めた間の倍音の強さで、2 半音以内に読んだ音より強い音があるか、
        半音隣の音階の音が NEIGHBOR_RATIO 以上の強さで鳴っていれば、
        声には音階の音が入っていて、高さの読みが隣の半音に取り違えたものとみなす
        （2026-12-07: ユーザーが音階の音と聞いた 3 か所は隣の音が 0.62〜1.0、確かめた本物の外れ音は 0.55 以下）"""
        if FC is None:
            return False
        a = int(s / HOP)
        b = max(a + 1, int((s + d) / HOP))
        sel = np.abs(vm[a:b] - q) <= 0.5
        if not sel.any():
            sel = np.ones(b - a, bool)
        X = FC[:, a:b][:, sel[:FC.shape[1] - a]].mean(1)
        grid = np.arange(len(X))

        def sal(c):
            t = 0.0
            for k in range(1, 6):
                x = (c + TU + 12 * np.log2(k) - 36) * 10
                if 0 <= x < len(X) - 1:
                    t += np.interp(x, grid, X) / k ** 0.5
            return t
        v = {dq: max(sal(q + dq + 12 * o) for o in (-1, 0, 1)) for dq in (-2, -1, 0, 1, 2)}
        if v[0] <= 0 or max(v[-2], v[-1], v[1], v[2]) > v[0]:
            return True   # 2 半音以内に読んだ音より強い音がある（読んだ音は主な音ではない。高さの移り目や別の音を拾った所）
        sc_ = scale(key_at(s))
        nb = [v[dq] for dq in (-1, 1) if (q + dq) % 12 in sc_]
        return bool(nb) and max(nb) / v[0] >= NEIGHBOR_RATIO

    AQ, CQ = M.get("AQ"), M.get("CQ")

    def accomp_bleed(s, d, q):
        """伴奏の漏れか: その音の間、伴奏が同じ音名を歌声の BLEED_RATIO 以上の強さで鳴らしている
        （分離で歌声のトラックに楽器の音が残り、歌っていない所や歌の音の横で、楽器の音を歌の音と読む。
         2026-12-07: ユーザーが「その間は何もない」と聞いた所は伴奏が同じ音を歌声の 1.65 倍で鳴らし、確かめた本物の外れ音は 0.70 以下）"""
        if AQ is None or CQ is None:
            return False
        a = int(s / HOP)
        b = min(max(a + 1, int((s + d) / HOP)), CQ.shape[1], AQ.shape[1])
        if b <= a:
            return False

        def strength(C):
            X = C[:, a:b].mean(1)
            best = 0.0
            for m in range(48, 90):
                if m % 12 != q % 12:
                    continue
                c = int(round((m + TU - 36) * 3))
                if 1 <= c < len(X) - 1:
                    best = max(best, float(X[c - 1:c + 2].max()))
            return best
        v = strength(CQ)
        return v > 0 and strength(AQ) / v >= BLEED_RATIO

    def held_part(i, s, d, q):
        """前後の音のどちらからも 5 半音以上、同じ側へ跳んだ短い音は、入る・出る動きを除いた、その高さに止まっている所（0.1 秒以上）で測る。
        （2026-12-24: FIRE BIRD 4:31「We are」の後の F# は 0.12 秒止まるが、入りの 2 こまを数えて「揺れる高さ」で落ちていた。
         半音を行き来する揺れは、前後の音から 5 半音も離れないので当てはまらない）"""
        if d > 0.3 or i == 0 or i + 1 >= len(nt):
            return s, d
        a_, b_ = nt[i - 1], nt[i + 1]
        if s - (a_[0] + a_[1]) > 0.1 or b_[0] - (s + d) > 0.1 or (a_[2] - q) * (b_[2] - q) <= 0 or min(abs(a_[2] - q), abs(b_[2] - q)) < 5:
            return s, d
        i0, i1 = int(round(s / HOP)), int(round((s + d) / HOP))
        near = np.abs(vm[i0:i1] + TU - q) <= 0.5
        best, st = (0, 0), None
        for k in range(len(near) + 1):
            if k < len(near) and near[k]:
                st = k if st is None else st
            elif st is not None:
                best = max(best, (k - st, st))
                st = None
        if best[0] < 5:
            return s, d
        return (i0 + best[1] + 0.5) * HOP, best[0] * HOP

    passing = []
    for i, (s, d, q) in enumerate(nt):
        p = q % 12
        if p in scale(key_at(s)):
            continue
        hs, hd = held_part(i, s, d, q)
        why = ("乱れ" if tangled(i, s, d) else "境目" if any(s - 1 < x < s + 1 for x in bounds) else "まとまり" if conc(s - 3, s + 3) < 0.2
               else "転調の外" if near_other_key(s, p) else "揺れる高さ" if not on_pitch(hs, hd, p) else "真ん中" if not centered(hs, hd, p)
               else "飾り" if ornament(i, s, d, q) else "隣の音" if neighbor_sounds(s, d, q) else "伴奏の漏れ" if accomp_bleed(s, d, q) else "同じメロディは音階どおり" if same_melody_in_scale(s, q) else "")
        if ACC_DEBUG is not None:
            ACC_DEBUG.append((round(s, 2), round(d, 2), FLAT[p], why or "外れ音"))
        if why:
            if why == "飾り":
                passing.append((s, d, q))
            continue
        out.setdefault(p, []).append(dict(start=round(s, 2), dur=round(d, 2)))
    # 同じメロディの同じ位置で外れ音と決まった音は、ここでも同じ音をはっきり伸ばしていれば（SAME_HELD 秒以上）、通り道の飾りではなく同じ外れ音
    # （2026-12-24 ユーザー: 荒野の炎のサビの頭「Rise up」は 3 回とも E♭ → E → F と歌うのに、2 番だけ E が外れ音になっていた）
    sure = [(x["start"], x["dur"], p) for p, v in out.items() for x in v]
    for s, d, q in passing:
        held = max((l for s_, l, q_ in stable_notes(vm) if q_ % 12 == q % 12 and s_ < s + d and s_ + l > s), default=0.0)
        if held < SAME_HELD:
            continue
        for o, near in same_places(s, q):
            hit = [x for x in near + [o] if any(x[0] < a + l and x[0] + x[1] > a and x[2] % 12 == p for a, l, p in sure)
                   and (x[2] - key_shift(x[0])) % 12 == (q - key_shift(s)) % 12]
            if hit:
                out.setdefault(q % 12, []).append(dict(start=round(s, 2), dur=round(d, 2)))
                if ACC_DEBUG is not None:
                    ACC_DEBUG.append((round(s, 2), round(d, 2), FLAT[q % 12], "外れ音"))
                break
    return [dict(note=FLAT[p], pc=p, places=sorted(v, key=lambda o: o["start"])) for p, v in sorted(out.items())]


def has_vocals(Mv):
    """歌声が入っているか（歌声だけの判定をしてよいか）。Mv['vm'] は RMVPE で読んだ歌声の高さ。
    決まりは NOVOCAL_* （歌のない曲を分離したときの、分けた歌声に残る音で決めた）"""
    return Mv.get("acc_rel_db", 0.0) <= NOVOCAL_MAX_ACC_DB


ORDER_MIN = 3.0   # 表記の順番を決めるとき、転調でない所は、合わせてこの秒数以上歌っていれば「出てきた」とみなす（歌の前の短い掛け声を数えない）


def _order_by_appearance(M, res, secs=None):
    """キーを、曲の中で出てきた順に並べる（2026-12-24 ユーザー: 「メインとかじゃなくて出てきた順番で表記」。A メロ・B メロが B MAJOR、サビが A MAJOR なら
    「B MAJOR + A MAJOR」）。res["key"] を最初に出てきたキーにし、ほかのキーで歌っている所を転調にする。
    入れ替える前のキー（一番長く歌っている音階）は res["longest"] に残す（曲生成アプリで、指定のキーで歌えているかを見るのに使う）"""
    res["longest"] = dict(key=res["key"], scale_root=res["scale_root"])
    mods, old, g = res["modulations"], res["key"], res["scale_root"]
    if not old or not mods:
        return
    runs, run = [], []

    def close():
        if run and sum(e - s for s, e in run) >= ORDER_MIN:
            runs.append(dict(start=round(run[0][0], 2), end=round(run[-1][1], 2), tonic=old["tonic"], mode=old["mode"],
                             margin=old.get("margin", 0.0), source="歌声", scale_root=g))
        run.clear()
    # イントロの声（掛け声・歌詞のない短い声）は数えない（ゴールデンタイムラバー 0:12〜0:22・アイム・ア・ビリーバー 0:09〜0:29・Opera of the wasteland 0:08〜0:15）
    head = secs[0][1] if secs and secs[0][2] == "イントロ" else 0.0
    for s, l, p in stable_notes(M["vm"]):
        if s < head:
            continue
        if any(m["start"] <= s < m["end"] for m in mods):
            close()
        else:
            run.append((s, s + l))
    close()
    al = sorted(mods + runs, key=lambda m: m["start"])
    for m in runs:
        m["after"] = max((x["end"] for x in mods if x.get("source") == "区切り" and x["end"] <= m["start"]), default=None)
    f = al[0]
    k = (f["tonic"], f["mode"])
    if k == (old["tonic"], old["mode"]):
        return
    res["key"] = dict(tonic=f["tonic"], mode=f["mode"], margin=f.get("margin", 0.0), ambiguous=False)
    res["scale_root"], res["modulations"] = f["scale_root"], [m for m in al if (m["tonic"], m["mode"]) != k]


PHRASE_GAP = 0.4   # 息つぎとみなす、声の途切れの長さ（秒）


def _phrase_starts(M, res):
    """転調の始まりの時刻を、人が「ここで変わった」と聞く所（新しいキーのフレーズの頭）にそろえる。
    1. 同じ音階で長調・短調だけが変わる所は、前の区切り（A メロなど）が終わった所から。声が安定した最初の音からだと遅れる
       （2026-12-24: ゴールデンタイムラバーの B メロは 0:54.8・2:03.9（ユーザーが聞いて確かめた）なのに 0:55・2:04 と出ていた）
    2. 音階が変わる所は、今の始まりから、新しいキーにしかない音を最初に歌うまでの間に息つぎがあれば、一番長い息つぎの後から。
       その前は両方のキーにある音だけで、前のフレーズの終わり（アイム・ア・ビリーバーは 1 番と 2 番の同じメロディで始まりがずれていた）"""
    mods = sorted(res["modulations"], key=lambda m: m["start"])
    vm, vn = M["vm"], stable_notes(M["vm"])
    voiced = np.flatnonzero(~np.isnan(vm))
    for i, m in enumerate(mods):
        prev = max((x for x in mods[:i]), key=lambda x: x["end"], default=None)
        old = prev["scale_root"] if prev and m["start"] - prev["end"] < 1.0 else res["scale_root"]
        r = m["scale_root"]
        if old == r:
            b = m.pop("after", None)
            if b is not None and 0 < m["start"] - b < 2.0:
                m["start"] = round(b, 2)
            continue
        new = [s for s, l, p in vn if m["start"] <= s < m["end"] and p % 12 in scale(r) - scale(old)]
        if not new:
            continue
        k = voiced[(voiced * HOP >= m["start"]) & (voiced * HOP <= new[0] + HOP)]
        if len(k) < 2:
            continue
        d = np.diff(k)
        j = int(np.argmax(d))
        if (d[j] - 1) * HOP >= PHRASE_GAP:
            t = [s for s, l, p in vn if s >= k[j + 1] * HOP - 1e-6]
            if t and t[0] <= new[0]:
                m["start"] = round(t[0], 2)
    for m in mods:
        m.pop("after", None)


def _mark_back(M, res):
    """転調が終わったあと、次に歌い始める時刻を m["back"] に入れる（もう歌わなければ None）。「1:43から元のキーへ転調」の表記に使う。
    転調の終わり（m["end"]）は前のキーの最後の音が終わる時刻なので、間奏をはさむと、元のキーで歌い始めるより早い
    （2027-01-01: 荒野の炎の 2 番の Aメロは 1:43 からなのに、1 番のサビが終わる 1:37 と出ていた）"""
    vn = stable_notes(M["vm"])
    for m in res["modulations"]:
        m["back"] = next((round(float(n[0]), 2) for n in vn if n[0] >= m["end"] - HOP), None)


def _bars_key_as_shown(res):
    """バー・外れ音の図に使うキーの切り替わり（res["combined"]）を、画面に出すキー判定の切り替わりにそろえる。
    出てくる音階の組が同じで、切り替わる時刻だけが違う曲だけ（2026-12-24: GATE Ⅱ は 0:00〜0:19 を A♭ MAJOR としてバーを作っていて、
    A を歌う所が A♭ のバーになっていた）。外れ音がキーの中の音になってしまう時は、そろえない"""
    c = res["combined"]
    if not c.get("modulations") and not res["modulations"]:
        return
    if {c["scale_root"], *(m["scale_root"] for m in c["modulations"])} != {res["scale_root"], *(m["scale_root"] for m in res["modulations"])}:
        return

    def root(t):
        return next((m["scale_root"] for m in res["modulations"] if m["start"] <= t < m["end"]), res["scale_root"])
    if any(a["pc"] in scale(root(pl["start"])) for a in res["accidentals"] for pl in a["places"]):
        return
    c["scale_root"], c["modulations"] = res["scale_root"], [dict(m) for m in res["modulations"]]


def use_vocal_only(M, res, secs, vm, err=None):
    """表示するキーと転調を、歌声だけの判定にする（2 つのアプリで同じ。ユーザー: キーは歌声だけの判定を出す。
    2026-12-11: 楽器だけの判定は正解を確かめる手段がないので出さない）。
    歌声と楽器を合わせた判定は res["combined"] に残す（外れ音と区切りの決め直しに使う）。
    vm: RMVPE で読んだ歌声の高さ（読めなかったら None。そのときはキーを出さない）"""
    res["vocal_judged"] = True
    res["combined"] = dict(key=res["key"], scale_root=res["scale_root"], modulations=res["modulations"], label=res["label"])
    if vm is None:
        print("歌声の高さを読めず、歌声だけの判定をしませんでした:", err, flush=True)
        res.update(vocal_failed=True, modulations=[], label="")
        return
    Mv = dict(M)
    vm = vm[:len(M["vm"])]
    Mv["vm"] = np.r_[vm, np.full(len(M["vm"]) - len(vm), np.nan)]
    Mv.pop("VF", None)   # RMVPE の高さは丸められていないので、そのまま使う
    if not has_vocals(Mv):
        # 歌声のない曲（インスト）: キーを出さず「歌声が検出できませんでした」
        res.update(no_vocals=True, modulations=[], accidentals=[], label="")
        return
    rv = judge(Mv, vocal_only=True)
    if secs:
        apply_sections(Mv, rv, secs, vocal_only=True)
    _order_by_appearance(Mv, rv, secs)
    res["longest"] = rv["longest"]
    res["key"], res["scale_root"], res["modulations"] = rv["key"], rv["scale_root"], rv["modulations"]
    _phrase_starts(Mv, res)
    _bars_key_as_shown(res)
    _mark_back(Mv, res)
    res["label"] = label(res)
    res["undetermined"] = undetermined_regions(Mv)   # 歌声の音が 1 つの音階にまとまらない所


def undetermined_regions(Mv, win=16.0, step=4.0):
    """歌声の音が 1 つの音階にまとまらず、キーを決められない所（歌声だけの判定用。Mv['vm'] は RMVPE で読んだ歌声の高さ）。
    16 秒の枠を 4 秒ずつずらし、はっきり伸ばした音（6 個以上・合わせて 2 秒以上）を、どの音階に当てはめても VO_UNFIT 未満しか当てはまらない枠をつなぐ。
    （2026-12-11: 可能性ADVENTURE の最後は 0.67〜0.68。歌い手が F MAJOR の音から外して歌っていて、ユーザーの判断で判定の対象外にし、
     代わりに「判定できない所」を出す。確かめ済みの外れ音を何度も歌う所（FIRE BIRD の出だし・落花流水のサビ）でも 0.75 以上）
    戻り値: [dict(start, end)]"""
    vn = [(s, l, int(round(p)) % 12) for s, l, p in stable_notes(Mv["vm"])]
    L = Mv["dur"]
    bad = []
    for st in np.arange(0, max(0.0, L - win) + 1e-9, step):
        x = [q for q in vn if st <= q[0] < st + win]
        tot = sum(l for s, l, p in x)
        if len(x) < 6 or tot < 2.0:
            continue
        h = np.zeros(12)
        for s, l, p in x:
            h[p] += l
        if max(h[list(scale(r))].sum() for r in range(12)) / tot < VO_UNFIT:
            first, last = x[0][0], max(s + l for s, l, p in x)
            if bad and first <= bad[-1][1]:
                bad[-1][1] = max(bad[-1][1], last)
            else:
                bad.append([first, last])
    return [dict(start=round(float(a), 1), end=round(float(b), 1)) for a, b in bad]


def key_name(tonic, mode):
    return f"{FLAT[tonic]} {'MAJOR' if mode == 'major' else 'MINOR'}"


def label(res):
    """例: "G♭ MINOR + G MINOR + F, B♭"（曲全体のキー＋転調先のキー＋一時的な外れ音）"""
    k0 = res["key"]
    if k0.get("ambiguous"):   # 長調・短調を決められない: 両方を出す（例: G MAJOR / E MINOR）
        r0 = res.get("scale_root", k0["tonic"] if k0["mode"] == "major" else (k0["tonic"] + 3) % 12)
        parts = [f"{key_name(r0, 'major')} / {key_name((r0 + 9) % 12, 'minor')}"]
    else:
        parts = [key_name(k0["tonic"], k0["mode"])]
    for m in res["modulations"]:
        n = key_name(m["tonic"], m["mode"])
        if n not in parts:
            parts.append(n)
    s = " + ".join(parts)
    # 外れ音も、曲の中で出てきた順（2026-12-24 ユーザー）。画面の「!」の並びも同じになるよう、中身ごと並べ替える
    res["accidentals"] = sorted(res["accidentals"], key=lambda a: min((x["start"] for x in a.get("places", [])), default=0.0))
    if res["accidentals"]:
        s += " + " + ", ".join(a["note"] for a in res["accidentals"])
    return s


# ---------------------------------------------------------------- 外れ音の場所を歌詞で
def locate_lyrics(res, mora_lines):
    """mora_lines: [{"text": 行, "t": 行の始まり, "morae": [{"kana", "t", "unit", "word"}...]}]（歌詞の 1 音ずつの時刻）。
    外れ音の各場所に、行の始まりの時刻・行・その音で歌っている読み（かな）を付ける。
    音の時間と、各 1 音の時間（その音から次の音まで）が 0.25 秒以上か半分以上重なっていれば、その 1 音を外れ音の歌詞とする"""
    flat = []
    for li, L_ in enumerate(mora_lines):
        ms = L_["morae"]
        for k, m in enumerate(ms):
            # 行の最後の音は、次の行の歌い出しまで（ただし長くても 3 秒。2026-12-05: 6 つに分けたゴールデンタイムラバーで、
            # 行の最後の「上がれ」の「れ」が間奏まで伸び、間奏の高い声の E がその歌詞の外れ音になった）
            nxt = ms[k + 1]["t"] if k + 1 < len(ms) else min(mora_lines[li + 1]["t"] if li + 1 < len(mora_lines) else m["t"] + 3.0, m["t"] + 3.0)
            flat.append((li, k, m, m["t"], max(m["t"] + 0.05, nxt)))
    for a in res["accidentals"]:
        for pl in a["places"]:
            s, e = pl["start"], pl["start"] + pl["dur"]
            hit = []
            for li, k, m, ms, me in flat:
                ov = min(e, me) - max(s, ms)
                # 短い外れ音は、外れ音の長さの半分以上が重なる 1 音にも付ける
                # （2026-12-08: 0.14 秒の外れ音が、2 つの音の境目や長く伸ばす音の中にあって、どの音とも重なりが足りず「歌詞のない所」と出ていた）
                if ov > 0 and (ov >= 0.25 or ov >= 0.5 * (me - ms) or ov >= 0.5 * (e - s)):
                    hit.append((li, k, m, ov))
            if not hit:
                pl["unlyric"] = True   # どの歌詞の音にも当たらない（間奏の掛け声・楽器の混ざりなど）
                continue
            # 2 つの行に当たったら、外れ音といちばん長く重なる行にする（前の行の最後の音にわずかに当たっただけの行は選ばない）
            tot = {}
            for h in hit:
                tot[h[0]] = tot.get(h[0], 0.0) + h[3]
            li = max(tot, key=lambda x: (tot[x], -x))
            hit = [h for h in hit if h[0] == li]
            line = mora_lines[li]
            pl["line"] = line["text"]
            pl["line_time"] = line.get("t_head", line["t"])
            pl["kana"] = "".join(h[2]["kana"] for h in hit)
            words = []
            for h in hit:   # 外れ音の文字が漢字の読みの一部のときだけ、その言葉を付ける（「道標」の「るべ」）
                w = h[2].get("word")
                if w and w not in words and any("一" <= c <= "鿿" for c in h[2].get("unit", "")):
                    words.append(w)
            pl["word"] = words[0] if words else None
    # 歌詞のない所（間奏の掛け声など）の外れ音も消さずに残し、「歌詞のない所」と出す。
    # 2026-12-05: 前は消していたが、歌詞を調べると表記（キー）が変わってしまい、ユーザーが混乱した（ゴールデンタイムラバー）。
    # 同じ行の同じ音に当たった場所は 1 つにまとめる
    for a in res["accidentals"]:
        seen, keep = set(), []
        for pl in a["places"]:
            key = (pl.get("line_time"), pl.get("line"), pl.get("kana"))
            if not pl.get("unlyric") and key in seen:
                continue
            seen.add(key)
            keep.append(pl)
        a["places"] = keep
    return res


def describe_place(pl):
    """例: 0:56の「何かと引き換だったというの」の「うの」 ／ 2:44の「心に刻まれた道標」の「道標」の「るべ」
    時刻は、行の歌い出しではなく外れた音そのものの時刻（歌詞が分かる前と後で同じ時刻にする。2026-12-05 ユーザー指定）"""
    def mmss(x):
        return f"{int(x) // 60}:{int(x) % 60:02d}"
    if pl.get("unlyric"):
        # 歌詞を調べたが、どの歌詞の音にも当たらなかった（間奏の掛け声など）。例: 3:02の歌詞のない所
        return f"{mmss(pl['start'])}の歌詞のない所"
    if "line" not in pl:
        # 歌詞がまだ分からないとき: 外れた音そのものの時刻と、曲の構成の区切り（music-separator の sections.py。分かれば）
        # 例: 0:56の1番のBメロ
        return f"{mmss(pl['start'])}の{pl['section']}" if pl.get("section") else mmss(pl['start'])
    w = f"の「{pl['word']}」" if pl.get("word") else ""
    return f"{mmss(pl['start'])}の「{pl['line']}」{w}の「{pl['kana']}」"


def to_json(res):
    """画面・保存用（数値を普通の数に直し、外れ音の場所に表示用の文を付ける）"""
    import json
    out = json.loads(json.dumps(res, default=float))
    for a in out.get("accidentals", []):
        for pl in a["places"]:
            pl["text"] = describe_place(pl)
    # 歌声だけのキー判定（画面の見出し）。歌声のない曲・歌声を読めなかった曲はキーを出さない
    out["heading"] = "歌声だけのキー判定"
    if out.get("no_vocals"):
        out["display"] = "歌声が検出できませんでした"
        return out
    if out.get("vocal_failed"):
        out["display"] = "取得できませんでした"
        return out
    out["key"]["name"] = key_name(out["key"]["tonic"], out["key"]["mode"])
    out["display"] = out.get("label") or out["key"]["name"]
    if out["key"].get("ambiguous"):
        r0 = out.get("scale_root", out["key"]["tonic"])
        out["key"]["name"] = f"{key_name(r0, 'major')} / {key_name((r0 + 9) % 12, 'minor')}"
    for m in out.get("modulations", []):
        m["name"] = key_name(m["tonic"], m["mode"])
        st = f"{int(m['start']) // 60}:{int(m['start']) % 60:02d}"
        # 画面の「!」に出す、転調した所（例: 3:24のラスサビで転調）
        m["text"] = f"{st}の{m['section']}で転調" if m.get("section") else f"{st}から転調"
    mm = lambda x: f"{int(x) // 60}:{int(x) % 60:02d}"
    # 歌声の音が 1 つの音階にまとまらず、キーを決められない所（区切りの名前は、区切りの判定がまだ不確かなので使わない）
    for d in out.get("undetermined", []):
        d["text"] = f"{mm(d['start'])}〜{mm(d['end'])}：歌声の音が1つの音階にまとまらず、キーを決められません"
    return out


def rise_starts(M, notes, swell=False, brk=True):
    """図のバー・重ねて鳴らす音のための音の頭（heard_notes の高さの決め方は変えない）。
    音の頭の前後 RISE_W コマ（0.1 秒）で声が一番小さい所（谷）から、その後 0.25 秒の山との中間の大きさまで上がった所を、声が聞こえ出す所とする。
    谷の深さが 6dB 以上で、聞こえ出す所が今の頭より後（RISE_MAX 秒まで）なら、頭をそこへ遅らせる。前の音には手を付けない。
    （2026-12-18: 重ねた音を歌と合わせて鳴らしたら「早い」と言われた。5 曲で、バーの頭は声が聞こえ出す所より中央値 0.03 秒早く、
    早い側に偏っていた。高さは小さな声の出だしから読めるため。heard_notes の中で動かすと、頭のしゃくりの扱い（折り返しの確かめ）が変わるので、ここで動かす）"""
    LDa = np.asarray(M["LD"], float); H_ = HOP; W = int(HEARD["RISE_W"]); out = []
    for k, (s1, d1, p1) in enumerate(notes):
        s1, d1 = float(s1), float(d1)
        i = int(round(s1 / H_)); a = max(0, i - W); b = min(len(LDa), i + W + 1)
        t = s1
        # 前の音と同じ高さで続く所（図では 1 本にまとめる）は動かさない（動かすと 1 本にまとめる所が変わる）
        same = k > 0 and int(notes[k-1][2]) == int(p1) and s1 - (float(notes[k-1][0]) + float(notes[k-1][1])) < 0.3
        if b - a >= 3 and not same:
            v = a + int(np.argmin(LDa[a:b])); pk = LDa[v:v + 13].max()
            if pk - LDa[v] >= 6:
                half = (LDa[v] + pk) / 2; f = v
                while f < len(LDa) - 1 and LDa[f] < half: f += 1
                tt = f * H_
                if 0.02 <= tt - s1 <= HEARD["RISE_MAX"] + 1e-6 and tt <= s1 + d1 - 0.06:
                    t = tt
        out.append((t, s1 + d1 - t, int(p1)))
    return reach_starts(M, out, swell, brk)


def reach_starts(M, notes, swell=False, brk=True):
    """図のバー・重ねて鳴らす音の頭を、声がそのバーの高さに届いた所にする（heard_notes の高さの決め方は変えない）。
    同じ高さで続く音（図で 1 本にまとめる所）ごとに、頭から REACH_MAX 秒までで、声（RMVPE が声と読んだ所）が
    バーの高さ ±REACH_TOL 半音に、周り 3 秒の山から REACH_DB 以内の大きさで REACH_HOLD コマ続けて止まった所を探し、
    今の頭より REACH_MIN 秒以上後ならそこを頭にする。届く前の所は、前の音とつながっていて声が出ていれば前の音を延ばし（しゃくりは前後の音）、
    そうでなければ音を鳴らさない。
    （2026-12-19: 重ねた音が「しょ」「ゆ」「い」で歌より早いと言われた。音の頭を子音・息の音の所や、下からしゃくり上げる所に置いて、
    声がまだ低い所にいる間から上がり切った高さの音を鳴らしていた。15 曲で、声が届く 0.06 秒以上前に鳴らしていたバーが 1552 本あった）"""
    from scipy.ndimage import maximum_filter1d
    s_ = heard_source(M); x = s_ - float(np.nanmedian(s_ - np.round(s_)))
    vr = ~np.isnan(np.asarray(M["rm"], float)) if M.get("rm") is not None else ~np.isnan(x)
    L = np.asarray(M["LD"], float); n = min(len(x), len(L), len(vr)); H_ = HOP
    pk = maximum_filter1d(L, size=int(3 / H_) + 1)
    xr = np.where(vr[:len(x)], np.asarray(M["rm"], float)[:len(x)] - float(np.nanmedian(s_ - np.round(s_))), np.nan) if M.get("rm") is not None else x
    TOL, HOLD, MX, MN, DB = HEARD["REACH_TOL"], int(HEARD["REACH_HOLD"]), HEARD["REACH_MAX"], HEARD["REACH_MIN"], HEARD["REACH_DB"]
    groups = []
    for a in notes:
        a = [float(a[0]), float(a[1]), int(a[2])]
        if groups and groups[-1][-1][2] == a[2] and a[0] - (groups[-1][-1][0] + groups[-1][-1][1]) < 0.3:
            groups[-1].append(a)
        else:
            groups.append([a])
    moved = {}
    for gi, gr in enumerate(groups):
        s, p, e = gr[0][0], gr[0][2], gr[-1][0] + gr[-1][1]
        i0 = int(round(s / H_)); lim = int(round((s + min(MX, e - s - 0.06)) / H_)); r = None
        # 声の切れ目：頭から声がバーの高さに入る所（RMVPE で ±1 半音に 2 コマ）までの間に、声が途切れる所（前後より BREAK_DB 以上小さい谷）があれば、
        # そこより前は前の音の消えぎわ（下がっていく途中でたまたまこの高さを通った所）や、RMVPE が声なしと読んだ所。頭は切れ目の後で探す
        # （2026-12-19: 「ぐ」の G♭ から下がる途中の D♭ を、次の「ゆ」の D♭ と 1 本にして、「ゆ」の 0.2 秒前から鳴らしていた）
        # 落ち着く所は RMVPE の高さで見る（pYIN は速く下がる所をならして、通り過ぎた高さに止まっているように読むことがある）
        st = None
        for i in range(i0, min(int(round(e / H_)), n - 2)):
            if np.all(np.abs(xr[i:i + 2] - p) < 1):
                st = i; break
        b = None
        if st is not None and brk:
            for i in range(i0 + 1, st):
                # 谷は、前の声からも、その後 0.1 秒の声からも BREAK_DB 以上小さい所（声が沈んでから大きくなっていくだけの所は切れ目にしない）
                aft = L[i:min(n, i + 6)].max()
                # 声なしと読んだだけで大きさが落ちていない所は切れ目にしない（RMVPE が歌っている途中で一瞬読み落とす所がある）
                if L[i] <= L[i0:i].max() - HEARD["BREAK_DB"] and L[i] <= aft - HEARD["BREAK_DB"]:
                    b = i
        if b is not None:
            # 切れ目の後で、頭の決め方（下の、声が出ていてバーの高さ ±REACH_TOL 半音に入った所）を当てる
            f = None
            for k in range(b, min(int(round((e - 0.06) / H_)), n - HOLD) + 1):
                if np.all(np.abs(x[k:k + HOLD] - p) < TOL) and np.all(L[k:k + HOLD] >= pk[k:k + HOLD] - DB) and np.all(vr[k:k + HOLD]):
                    f = k; break
            r = f * H_ if f is not None else -1.0
            if f is not None and r - s >= MN - 1e-9 and r <= e - 0.06:
                keep = [a for a in gr if a[0] + a[1] > r + 1e-9]
                keep[0] = [r, keep[0][0] + keep[0][1] - r, p]
                groups[gi] = keep; moved[gi] = s
                if gi > 0:
                    pv = groups[gi - 1][-1]; t = b
                    while t > i0 and not vr[t - 1]:
                        t -= 1
                    if pv[0] + pv[1] >= s - 0.02 and t * H_ > pv[0] + pv[1]:
                        pv[1] = t * H_ - pv[0]
                continue
            r = None
        for i in range(i0, min(lim, n - HOLD) + 1):
            if np.all(np.abs(x[i:i + HOLD] - p) < TOL) and np.all(L[i:i + HOLD] >= pk[i:i + HOLD] - DB) and np.all(vr[i:i + HOLD]):
                r = i * H_; break
        if r is None or r - s < MN - 1e-9:
            continue
        keep = [a for a in gr if a[0] + a[1] > r + 1e-9]
        # 届く前に終わる音は、声のない所（子音・息で高さを読んだ所）のときだけ落とす。声が出ている音なら動かさない（バーの並びを変えない）
        if any(np.mean(vr[int(round(a[0] / H_)):max(int(round(a[0] / H_)) + 1, int(round((a[0] + a[1]) / H_)))]) >= 0.5 for a in gr if a[0] + a[1] <= r + 1e-9):
            continue
        keep[0] = [r, keep[0][0] + keep[0][1] - r, p]
        groups[gi] = keep
        moved[gi] = s
        if gi > 0:
            pv = groups[gi - 1][-1]; seg = x[i0:int(round(r / H_))]
            if pv[0] + pv[1] >= s - 0.02 and len(seg) and np.mean(~np.isnan(seg)) >= 0.5:
                pv[1] = r - pv[0]
    # 通り過ぎ：前の高い音から声が下がってきて、頭でバーの高さを通り過ぎ、PASS_DB 半音以上下へ行ってから戻って落ち着く時は、
    # 通り過ぎた所は前の音の続き。頭は折り返した所（そこから下・上からしゃくって入る）にする
    # （2026-12-19: 「今すぐ」の「ま」は、「い」の E から下がる途中で D♭ を通った 2:05.84 を頭にしていた。声は 2:05.88 まで下がって戻り、
    #  2:05.90〜2:05.92 に D♭ に落ち着く。「ま」はそこから聞こえる）
    for gi, gr in enumerate(groups if brk else []):
        if gi == 0:
            continue
        s, p, e = gr[0][0], gr[0][2], gr[-1][0] + gr[-1][1]
        i = int(round(s / H_))
        if i < 1 or i >= n or np.isnan(xr[i - 1]) or np.isnan(xr[i]):
            continue
        d = 1.0
        # 前の音が高く、声がその高さの側（バーの高さより上、前の音以下）から下がってきた時だけ
        # （下からしゃくり上げて少し行き過ぎるのは、しゃくりごと音に含める＝「す」。RMVPE が 1 オクターブ読み違えたコマでは動かさない）
        pp = groups[gi - 1][-1][2]
        # 頭ではまだバーの高さかその上にいる（通り過ぎる途中）。下がった先で少し低く着いてから直すだけの所は動かさない
        if pp <= p or not (p < xr[i - 1] <= pp + 0.5) or xr[i - 1] <= xr[i] or xr[i] < p - 0.3:
            continue
        # 頭で声がはっきり大きくなる（子音の後の歌い出し）時は、そこが文字の頭なので動かさない（「たくなる」の「た」）
        if L[i:min(n, i + 3)].max() - L[max(0, i - 3):i].min() >= HEARD["REART_DB"]:
            continue
        j = min(n - 2, int(round(min(s + HEARD["PASS_WIN"], e - 0.06) / H_))); st = None
        for k in range(i, j + 1):
            if np.all(np.abs(xr[k:k + 2] - p) < 0.5):
                st = k; break
        if st is None or st <= i:
            continue
        seg = (xr[i:st + 1] - p) * d
        if np.any(np.isnan(seg)) or seg.min() > -HEARD["PASS_DB"]:
            continue
        f = i + int(np.argmin(seg)); tt = f * H_
        # 速い動き（1 音が 16 分くらいしかない所）では、頭を遅らせると刻みに合わせる時に次のバーを押し出すので動かさない
        if tt - s < 0.02 - 1e-9 or e - tt < HEARD["PASS_LEFT"] - 1e-9:
            continue
        keep = [a for a in gr if a[0] + a[1] > tt + 1e-9]
        keep[0] = [tt, keep[0][0] + keep[0][1] - tt, p]
        groups[gi] = keep
        pv = groups[gi - 1][-1]
        if pv[0] + pv[1] >= s - 0.02:
            pv[1] = tt - pv[0]
    # 届いた所が声の大きさの谷にあり、その後で声が大きくなる時は、大きくなっていく途中（谷と山の真ん中）を頭にする
    # （2026-12-19: 「ゆ」は 2:06.40 に G に届くが -23dB の谷で、G がはっきり聞こえるのは 2:06.50 から。届いた所に頭を置いて「早い」と言われた）
    for gi, gr in enumerate(groups if swell else []):
        s, p, e = gr[0][0], gr[0][2], gr[-1][0] + gr[-1][1]
        i = int(round(s / H_)); j = min(n - 1, int(round(min(s + HEARD["SWELL_WIN"], e) / H_)))
        if j - i < 3:
            continue
        pk_ = i + int(np.argmax(L[i:j + 1])); v = i + int(np.argmin(L[i:pk_ + 1]))
        # 谷が頭のすぐ後（SWELL_V 秒以内）にある時だけ（声が大きく出てから下がって上がり直すのは、同じ高さの次の文字）
        # 高さに届く前（しゃくり上げ・前の音）より、谷が SWELL_DB 以上小さい時だけ（声が沈んでから上がり直す所。
        # しゃくりのない音や、沈まずにだんだん大きくなる所は動かさない）
        if gi not in moved:
            continue
        a0 = int(round(moved[gi] / H_))
        pre = L[a0:i + 1].max() if i + 1 > a0 else -np.inf
        if L[pk_] - L[v] < HEARD["SWELL_DB"] or pre - L[v] < HEARD["SWELL_DB"] or (v - i) * H_ > HEARD["SWELL_V"] + 1e-9:
            continue
        half = (L[v] + L[pk_]) / 2; f = v
        while f < pk_ and L[f] < half:
            f += 1
        tt = f * H_
        if not (0.02 <= tt - s <= HEARD["SWELL_MAX"] + 1e-9 and tt <= e - 0.06):
            continue
        keep = [a for a in gr if a[0] + a[1] > tt + 1e-9]
        keep[0] = [tt, keep[0][0] + keep[0][1] - tt, p]
        groups[gi] = keep
    return [tuple(a) for gr in groups for a in gr]


def _longest_run(seg, q, tol):
    """seg の中で、声が q の ±tol 半音に続いた一番長いコマ数"""
    best = run = 0
    for v in seg:
        run = run + 1 if not np.isnan(v) and abs(v - q) <= tol else 0
        best = max(best, run)
    return best


def _own_note(S, t, s1, d1):
    """音（s1 から d1 秒）の大半が、文字 t の中にあるか（次の文字の始まりより前の部分が、後の部分以上）"""
    nx = S[S > t + 0.04]
    e1 = s1 + d1
    if not len(nx) or float(nx[0]) >= e1:
        return True
    n = float(nx[0])
    return n - s1 >= e1 - n


def _held_in(x, S, t, s1, p):
    """文字 t の中（次の文字の始まりまで）で、声が p に 0.1 秒以上止まるか"""
    nx = S[S > max(t + 0.04, s1)]
    return len(nx) > 0 and _longest_run(x[int(round(s1 / HOP)):int(round(float(nx[0]) / HOP))], p, 0.5) >= 5


def _reach_seg(x, i, i1, p, more=12):
    """x[i:] を、声が p の ±0.5 半音に届く所まで（i1 から最大 more コマ先まで）"""
    e = i1
    while e < min(len(x), i1 + more) and not (not np.isnan(x[e]) and abs(x[e] - p) <= 0.5):
        e += 1
    return x[i:e]


def _wobble(x, out, S, root):
    """1 つの文字の中で、短い音（0.12 秒未満）が 2 半音以内を行き来している所は、1 つの音が揺れている所。続く音も含めた真ん中の高さの 1 音にする。
    （2026-12-22 ユーザー: 落花流水 3:15「みらいに」の「に」は D。D♭→E♭→D♭→D と読んでいた）
    キーにない高さの音で、その高さに止まっておらず、声の真ん中がキーの中の隣の半音に近い時は、その音にする（同 0:08.4「は」は D♭。C と読んでいた）"""
    H_ = HOP; res = []; k = 0
    while k < len(out):
        j = k
        while (j + 1 < len(out) and out[j][1] < 0.12 and out[j + 1][0] - (out[j][0] + out[j][1]) < 0.03
               and not np.any((S > out[k][0] + 0.08) & (S <= out[j + 1][0] + 0.04)) and max(a[2] for a in out[k:j + 2]) - min(a[2] for a in out[k:j + 2]) <= 2):
            j += 1
        q = [a[2] for a in out[k:j + 1]]; df = np.diff(q)
        if j - k >= 2 and np.any(df > 0) and np.any(df < 0):
            s0, e = out[k][0], out[j][0] + out[j][1]; y = x[int(round(s0 / H_)):int(round(e / H_))]
            res.append([s0, e - s0, int(round(float(np.nanmedian(y))))]); k = j + 1; continue
        res.append(list(out[k])); k += 1
    if root is not None:
        sc = {(root + i) % 12 for i in (0, 2, 4, 5, 7, 9, 11)}
        for a in res:
            y = x[int(round(a[0] / H_)):int(round((a[0] + a[1]) / H_))]; y = y[~np.isnan(y)]
            if a[2] % 12 in sc or len(y) < 4: continue
            q = int(round(float(np.median(y))))
            if abs(q - a[2]) == 1 and q % 12 in sc and _longest_run(y, a[2], 0.3) < 5: a[2] = q
    return res


def _noise(y, c):
    """時刻 c（16kHz のサンプル番号）のまわり 0.064 秒の音の、2kHz 以上の割合"""
    w = y[max(0, c - 256):c + 768]
    if len(w) < 1024: return 0.0
    z = np.abs(np.fft.rfft(w * np.hanning(1024))) ** 2
    return float(z[128:].sum() / (z.sum() + 1e-12))


def _no_breath(M, x, out):
    """息つぎ: 周り 1.5 秒の歌より 11dB 以上小さい所が 0.16 秒以上続く所は、音にしない（2026-12-22 ユーザー: 落花流水 0:40.2・1:05.0・2:27.2 は息つぎ）"""
    from scipy.ndimage import uniform_filter1d
    y = np.asarray(M["vocals16"], float); h = int(round(HOP * 16000)); n = len(y) // h
    e = (y[:n * h].reshape(n, h) ** 2).mean(1); L = 10 * np.log10(uniform_filter1d(e, 3) + 1e-12); res = []
    for s0, d, p in out:
        a, b = int(round(s0 / HOP)), min(n, int(round((s0 + d) / HOP)))
        if b - a < 2: res.append([s0, d, p]); continue
        ref = np.percentile(L[max(0, a - 75):b + 75], 75); q = L[a:b] < ref - BREATH_DB; i = 0; cur = s0
        while i < b - a:
            if not q[i]: i += 1; continue
            j = i
            while j < b - a and q[j]: j += 1
            nx = L[a + j:a + j + 5]
            # 息の音（2kHz 以上の割合が 25% 以上）が 0.1 秒以上あり、すぐ次の歌い出しが来る所だけ。伸ばした音の余韻は数 % しかない
            br = [u for u in range(a + i, a + j) if _noise(y, u * h) >= 0.25] if j - i >= BREATH_T and len(nx) and nx.max() >= ref - 6 else []
            if len(br) >= 5:
                t0, t1 = (br[0] if br[0] - (a + i) > 12 else a + i) * HOP, (a + j) * HOP
                # 息の後、次の歌い出しまでの短い残り（0.14 秒未満）も音にしない
                if s0 + d - t1 < 0.14: t1 = s0 + d
                if t0 - cur >= 0.06: res.append([cur, t0 - cur, p])
                cur = t1
            i = j
        if s0 + d - cur >= 0.06: res.append([cur, s0 + d - cur, p])
    return [tuple(a) for a in res]


BREATH_DB, BREATH_T = 11, 8


def _steady_before(x, s1):
    # s1 の前 0.3 秒の中に、声が 1 つの高さ（±0.4 半音）に 0.16 秒以上止まる所があるか
    i = int(round(s1 / HOP))
    for j in range(max(0, i - 15), i - 7):
        y = x[j:j + 8]
        if len(y) == 8 and not np.any(np.isnan(y)) and np.max(np.abs(y - np.median(y))) <= 0.4: return True
    return False


def _starts_at(ons, s1, x):
    # 高さが変わる s1 の ±0.06 秒に文字の始まりがあるか。母音だけの文字は当てた始まりが不確かなので、
    # その前で声が 1 つの高さに止まっている（別の音として歌っている）時だけ数える。止まらずに上がってくる所は前の文字のしゃくり
    # （2026-12-22 ユーザー: 落花流水 0:29.8「かえる」の「か」は G♭。「え」が 30.04 に当てられ、しゃくりの E が別の音になっていた）
    steady = _steady_before(x, s1)
    return any(abs(q - s1) <= 0.06 and (steady or not getattr(q, "vowel", False)) for q in ons)


def _vowel_next(ons, s1, x):
    # 高さが上がった s1 の直後（0.06〜0.3 秒後）に、母音だけの文字の始まりが当てられているか。母音だけの文字は前の文字と声がつながり、
    # 当てた始まりが遅れやすい。上がった所がその文字の始まりなので、前の文字のしゃくりではない
    # （2026-12-22 ユーザー: 落花流水 2:59「行かないで もう行かな」の「も」は G♭、A♭ は次の「う」。聞き取りは「う」を「い」と誤ったが、母音の文字があることは合っていた）
    # 上がる前の 0.16 秒、声が 1 つの高さ（±0.4 半音）に止まっている時だけ（止まらずに上がり続ける所は音ではなく、しゃくりの途中）
    if not _steady_before(x, s1):
        return False
    return any(getattr(q, "vowel", False) and s1 + 0.06 <= q <= s1 + 0.3 for q in ons)


def pre_onset_starts(M, notes, ons, root=None):
    """前の音の高さのまま次の文字が始まる所（しゃくりの前）は、文字の始まりをバーの頭にする（図のバー・重ねて鳴らす音だけ）。
    ons: 文字の始まりの時刻（syllables.onsets）。次の音の頭（高さの違う音、差は 3 半音まで、前の音とつながる）の ±0.06 秒に文字の始まりがなく、
    0.06〜0.4 秒前（前の音の頭から 0.1 秒より後）に文字の始まりがあり、そこで声が前の音の高さ ±1 半音にいて途切れず続く時、
    一番後の文字の始まりを頭にし、前の音はそこまでにする。
    （2026-12-19: 「たくなる」の「な」は「く」と同じ D♭ のまま 2:03.96 に歌い出し、2:04.28 に D へ上がるのに、上がった所を頭にしていた。
     教わった歌詞のある 4 曲で、正しい歌詞を当てた文字の始まりと比べて、動かす所 105 のうち合う 99・誤り 2）"""
    if not ons or not notes:
        return notes
    S = np.asarray(ons, float); s_ = heard_source(M); x = s_ - float(np.nanmedian(s_ - np.round(s_))); H_ = HOP
    out = [list(a) for a in notes]
    # 1 つの音の中で次の文字が始まり、その文字の声の高さがこの音と違う時は、その文字の所で分ける
    # （文字の最初の 0.04 秒は見ない。文字の終わりは次の文字の始まりかこの音の終わり。0.08 秒以上、声が 1 つの半音にぶれずに一番長く続いた高さがこの音と違う時。
    #  しゃくりの決まりより前に通す: 後に通すと、しゃくりの文字「な」を D♭ と読んで分けた）。heard_notes が短い音を前後の長い音に入れた所（2026-12-20: FIRE BIRD 1:27「何度も」の「も」は D に
    #  下がるのに E♭ のまま、4:09「今は」の「い」は G に上がってから「ま」で G♭ なのに、「い」から G♭ だった）
    res = []
    for s1, d1, p in out:
        e1 = s1 + d1; cur = [s1, d1, p]
        # 頭の近く（0.06 秒前〜）で始まる文字も調べる（その文字の所は頭から）
        for t in [q for q in ons if s1 - 0.06 < q < e1 - 0.08]:
            nx = S[S > t + 0.04]
            te = min(float(nx[0]) if len(nx) else e1, e1)
            # 文字の最初の 0.04 秒（2 コマ）を除く。コマの境目で丸め方が変わらないよう切り捨てで数える
            # （2026-12-20: 文字の始まりが 0.0006 秒ずれただけで最初のコマが抜け、「も」の D が 0.08 秒に届かず分けられなかった）
            i_ = int(np.floor(t / H_)) + (0 if getattr(t, "vowel", False) else 2)
            if getattr(t, "vowel", False):
                q0 = p if t > s1 + 0.04 else res[-1][2] if res and res[-1][0] + res[-1][1] >= t - 0.06 else None
                i0_ = i_   # 前の音が残るのは 0.1 秒まで
                pr_ = _longest_run(x[i_:int(round(te / H_))], p, 0.4)
                while q0 is not None and i_ < min(i0_ + 5, int(round(te / H_)) - 4) and abs(x[i_] - q0) <= 0.5:
                    i_ += 1
            seg = x[i_:int(round(te / H_))]
            if te - t < 0.08:
                continue
            # その文字の高さ: 声が 1 つの半音の ±0.5 にぶれずに続いた一番長い所（0.08 秒以上）。しゃくり・下がりながら次へ移る所は高さにしない
            best, q, run, cq = 0, None, 0, None
            prun = max(_longest_run(seg, p, 0.6), pr_ if getattr(t, 'vowel', False) else 0)
            for v in seg:
                vq = None if np.isnan(v) else int(round(v))
                if vq is not None and abs(v - vq) <= 0.5 and vq == cq:
                    run += 1
                else:
                    run, cq = (1, vq) if vq is not None and abs(v - vq) <= 0.5 else (0, None)
                if cq is not None and run > best:
                    best, q = run, cq
            if q is None or best < 4 or q == p or best <= prun:
                continue
            # 下から（2 半音まで）入って、文字の終わりまでにこの音の高さに届いている: しゃくり。届いた先の音のまま
            # （2026-12-22 ユーザー: 落花流水 0:54.12「た」は A、0:55.60「い」は G♭）
            if 0 < p - q <= 2 and len(seg) >= 3 and np.all(np.abs(seg[-3:] - p) <= 0.5):
                continue
            t = max(float(t), cur[0])
            # 文字の前に残る部分は、0.1 秒以上ならこの音のまま、短ければ前の音につなぐ（前の音と離れていれば文字の音に含める）
            if t - cur[0] >= 0.1:
                cur[1] = t - cur[0]; res.append(cur)
            elif res and t > cur[0] and res[-1][0] + res[-1][1] >= cur[0] - 0.02:
                res[-1][1] = t - res[-1][0]
            else:
                t = cur[0]
            res.append([t, te - t, q])
            cur = [te, e1 - te, p]
        if cur[1] >= 0.06:
            res.append(cur)
        elif res:
            res[-1][1] = e1 - res[-1][0]
    out = res
    # 高さが変わる所の 0.06 秒前までに文字の始まりがあり、そこで声がもう次の高さ（±0.6 半音）にいる時は、その文字の始まりを頭にする
    # （2026-12-19: 2:41「道しるべ」の「る」は 2:44.06 に始まり、声は 2:44.04〜2:44.06 に B♭ へ下がっているのに、
    #  声から決めた頭 2:44.10 のままで刻みに合わせると 2:44.145 になり、遅れて鳴っていた。
    #  声がまだ次の高さに届いていない所は動かさない: 2:03「す」は文字の始まり 2:06.22 で声は 65.5、G に届くのは 2:06.28＝教わった頭）
    for k in range(1, len(out)):
        s0, d0, pp = out[k - 1]; s1, d1, p = out[k]
        if pp == p:
            continue
        near = S[(S < s1) & (S >= s1 - 0.06) & (S > s0 + 0.05)]
        if not len(near):
            continue
        t = float(near.max()); i = int(round(t / H_))
        v = x[i:i + 3]
        if len(v) and not np.any(np.isnan(v)) and abs(float(np.median(v)) - p) <= 0.6:
            out[k] = [t, s1 + d1 - t, p]; out[k - 1] = [s0, min(s0 + d0, t) - s0, pp]
    k = 1
    while k < len(out):
        s0, d0, pp = out[k - 1]; s1, d1, p = out[k]
        # 上がる時だけ（2 半音まで）。下がる・大きく上がるのは、1 つの文字の中で音を変えて歌う所（2026-12-22 ユーザー: 落花流水「誰の」の「だ」は「だ」が D♭、「あ」が A）
        if not 0 < p - pp <= 2 or _vowel_next(ons, s1, x) or s0 + d0 < s1 - 0.02 or np.any(np.abs(S - s1) <= 0.06):
            k += 1; continue
        c = S[(S >= s1 - 0.4) & (S <= s1 - 0.06) & (S >= s0 - 0.06)]
        if not len(c):
            k += 1; continue
        t0 = max(q for q in ons if s1 - 0.4 <= q <= s1 - 0.06)
        # 前の高さで長く（0.34 秒以上）止まってから変わり、文字が母音だけで前の文字から続く（当てた始まりが不確か）時は、変わった所のままにする（2026-12-22 ユーザー: 落花流水 0:12.4「いう」の A♭ は 0:12.78 まで）
        if s1 - t0 >= 0.34 and getattr(t0, "vowel", False):
            k += 1; continue
        t = float(c.max()); i, j = int(round(t / H_)), int(round(s1 / H_)); seg = x[i:j]
        if not len(seg) or np.any(np.isnan(seg)) or abs(np.nanmedian(x[i:i + 3]) - pp) > 1:
            k += 1; continue
        if t <= s0 + 0.1:
            # 文字の始まりが前の音の頭そのもの：前の音は、この文字が前の高さで歌い出した所（heard_notes が同じ高さの言い直しで分けた音）。
            # 前の音をこの音に含める。ただし、その前に同じ高さでつながる音がある時だけ（前の音が 1 つの文字そのものなら消さない）
            # （2026-12-19: 1:19「がく」の「く」、2:41「まれ」の「れ」は A のまま歌い出してから B へ上がるのに、A の部分を前の A とまとめていた）
            if k >= 2 and out[k - 2][2] == pp and out[k - 2][0] + out[k - 2][1] >= s0 - 0.06:
                # 前の音の文字の始まりより前は、その前の同じ高さの音へ、後はこの音へ（文字の始まりを頭にする）
                t = max(t, s0)
                out[k - 2][1] = t - out[k - 2][0]; out[k] = [t, s1 + d1 - t, p]; del out[k - 1]
                continue
            k += 1; continue
        out[k] = [t, s1 + d1 - t, p]; out[k - 1] = [s0, t - s0, pp]
        k += 1
    # 下からしゃくり上げる文字：文字の始まり t が音の頭 s1 の 0.06〜0.35 秒前にあり、t から s1 まで声が途切れず、
    # この音の高さ p より低く（p-3.5 半音〜p+0.5 半音、中央が p-0.3 より下）、前の音の高さ（±0.5）にとどまっていない時は、
    # しゃくりも含めてこの音とし、頭を t にする（間にある短い音はこの音に入れ、前の音は t までにする）
    # この音の大半が次の文字の中にある時は、この音は次の文字の音で、t の文字のしゃくりではない（落花流水 0:29.77 の文字は E で、
    #  G♭ の音 0:30.00〜0:30.32 の大半は次の文字 0:30.09 の中。2026-12-20 ユーザー指摘で E と G♭ の 2 本に戻した）。
    # しゃくりの所（声がこの音の高さに届くまで）に、キーの中の音（root から長調の音）が 0.08 秒以上ぶれずに続く時は、しゃくりではなく別の文字の音なので入れない
    # （落花流水 2:45「つうぎに」の「つ」の G♭。「う」の文字の始まりを聞き取りで落としていて、「つ」から A の頭までをしゃくりと取り違えた。
    #  2:03「す」は D♭ から G♭ に入って 2:06.42 に G へ届く。教わった頭は 2:06.28 で、文字の始まり 2:06.20 にすると早い）
    # （2026-12-20: FIRE BIRD 1:27「We are」の「are」は B から C へ、「何度も」の「ど」は C から E♭ へ、0:26「fire」は A♭ から A へ
    #  しゃくり上げて歌うのに、しゃくりの所を前のバーに入れ、上がり切った所から鳴らして遅れていた）
    k = 1
    while k < len(out):
        s1, d1, p = out[k]
        c = S[(S >= s1 - 0.35) & (S <= s1 - 0.06)]
        j = k - 1
        # 頭の ±0.06 秒に文字の始まりがある時は、頭はもう文字の始まり（2026-12-20: 4:09「だけど」の「け」の G♭ を「ど」の G に入れかけた）
        if len(c) and not _starts_at(ons, s1, x) and not _vowel_next(ons, s1, x):
            t = float(c.max())
            while j >= 0 and out[j][0] >= t - 0.08:
                j -= 1
            # 文字の最初の 0.04 秒（子音）は前の音の高さが残るので見ない（「are」は 1:29.97 に始まり 1:30.00 まで D が残る）
            i, i1 = int(np.floor(t / H_)) + 2, int(round(s1 / H_))   # 切り捨て: コマの境目で見る長さが変わらないように
            # 前の音が上にある時は、文字の頭に残る前の音の高さ（±1 半音、0.1 秒まで）も見ない（2026-12-22: 「are」は「あ」の頭で D のまま、その後 B→C としゃくり上げる）
            if j >= 0 and out[j][2] > p:
                i2 = min(i + 5, i1)
                while i < i2 and x[i] > p + 0.5 and abs(x[i] - out[j][2]) <= 1:
                    i += 1
            # 文字の頭で一度この音の高さに触れてから下がり、上がり直す所も、下がった所から見る（2026-12-22 ユーザー: 落花流水 2:33「その」の「そ」は全部 D♭）
            i2 = i
            while i < i1 - 2 and (np.isnan(x[i]) or p - 0.5 < x[i] <= p + 1):
                i += 1
            touch = i > i2
            seg = x[i:i1]
            free = j < 0 or out[j][0] + out[j][1] < t - 0.1   # 前の音とつながっていない（曲の頭・息つぎの後）
            if (len(seg) >= 2 and not np.any(np.isnan(seg)) and np.all(seg > p - (4.5 if free or touch else 3.5)) and np.all(seg <= p + 0.5)
                    and float(np.median(seg)) < p - 0.3 and (free or p - out[j][2] in (1, 2) or abs(float(np.median(seg)) - out[j][2]) > 0.5)
                    and all(out[q][1] <= 0.3 for q in range(j + 1, k))
                    and (_own_note(S, t, s1, d1) or _held_in(x, S, t, s1, p) or _held_in(x, np.array([float(q) for q in ons if not getattr(q, 'vowel', False)]), t, s1, p))
                    and not (root is not None and not free and any(_longest_run(_reach_seg(x, i, i1, p), q, 0.5) >= 4 for q in range(p - 4, p - 2 if k - j > 1 else p)
                                                      if (q - root) % 12 in (0, 2, 4, 5, 7, 9, 11)))):
                out[k] = [t, s1 + d1 - t, p]
                if j >= 0:
                    s0, d0, pp = out[j]; out[j] = [s0, min(s0 + d0, t) - s0, pp]
                del out[j + 1:k]
                k = j + 2
                continue
        k += 1
    out = _wobble(x, out, S, root)
    return _no_breath(M, x, out)


