"""曲の構成（イントロ・Aメロ・Bメロ・サビ・Cメロ・ラスサビ・間奏・アウトロ と 1番・2番）を、歌詞を使わずに推定する

外れ音の場所を、歌詞を聞き取る前（分離の完了と同時）に「0:56の1番のBメロ」と出すためと、区切りごとの長調・短調（keyjudge.apply_sections）に使う。
music-separator/backend/app/sections.py と music-generator/worker/sections.py は同じもの（直すときは両方そろえる）。
考え方（人の聞き方に合わせる。2026-12-07 ユーザー: 「人は聞いただけでサビだとわかる。人に基づいたやり方で」
「サビが 2 回・1 回しかない曲（アニメバージョン）もある」「確実にわかる箇所だけ名前を付けて」）:
  1. メロディ（と伴奏）が変わる所で曲を細かく区切り、メロディが同じ区切りどうしを種類分けする
  2. 区切りごとの「サビらしさ」（歌の高さ・音の明るさ・全体の大きさ。曲の中で比べる）が高い区切りが続く所のうち、
     長く続く所がサビ（B メロで高まった後の、続く盛り上がり。回数は数えないので、サビが 1 回だけの曲でも決まる）。
     ただし、中のメロディが全部最初のサビより前に聞いたものだけの所（ラスサビの後の掛け声など）と、
     サビが 2 つ以上ある曲で、どのサビともメロディが一致しない盛り上がり（C メロの山場）はサビにしない
  3. 記憶: 区切りごとに、一番似ているメロディをどこで聞いたかで決め直す（後でサビとして聞くメロディなら頭にあっても出だしのサビ、
     盛り上がりの終わり際で、一番似ているのがサビの外なら、次の番の A メロの頭が戻ってきた所）。
     サビの後にいつも来るフレーズはサビの締め
  4. キーが変わった所から新しい部分が始まったと聞く（サビの直前で始まりサビまで続く転調は、そこからサビ）
  5. 番の中は A メロ → B メロ → サビ。サビの直前にいつも来る種類からサビまでが B メロ。
     ほかの番と比べられない（1 番しかない）ときは、歌声の音名の並びが大きく変わる所で A と B を分ける。
     2 回目のサビの後の新しいメロディは C メロ、その後のサビはラスサビ、最後のサビの後はアウトロ
  6. 名前の分からない歌（番が 2 つ以上ある曲で、最初の A メロより前の、どこにも繰り返さないメロディの歌）は名前を空にする
確かめ（2026-12-07）: 正解の構成が分かっている 4 曲（各区切りの中の 7 点）と、1 番だけに切った 3 曲で、658 点中 585 点
確かめ（2026-12-12）: アプリと同じ分離（乱数 0）で、正解の構成が分かっている 6 曲と 1 番だけの 3 曲が 399 点中 386 点、区切りの始まりのずれの平均 0.64 秒（歌い出しに境目を置く直しの前は 362 点。GATE Ⅱ を足す前の 8 曲は 343 点中 314 点、メロディの比べ方を細かくずらす形に直す前は 308 点。前の作りは 6 曲で 238 点中 180 点）。
  外れはすべて境目の 1〜5 秒のずれ。music-separator/verify/（正解 section_truth/・sections_eval.py・key_with_sections.py）で確かめる
"""
import numpy as np

SR = 22050
HOP = 512
F_HOP = 0.02   # keyjudge の歌の高さ（vm）・音量（LD）の時間の刻み
# サビのすぐ後に続く種類を「サビの続き」とみなす間（秒）。2026-12-06: 1 秒だと、ゴールデンタイムラバー（4 つに分けた音）のサビの前半と後半の
# 間の 2.5 秒の息つぎで切れ、後半が「2番のAメロ」になって、A メロの長調・短調（F マイナー）が崩れた
TAIL_GAP = 3.0
# サビの頭とみなす盛り上がりの差（excite の単位）。Opera of the wasteland のサビの頭はサビより高い、B メロはどの曲もサビより 2.5 以上低い
HEAD_EXCITE = 1.0
# サビらしさ（歌の高さ＋明るさ×0.5＋全体の大きさ×0.5。曲の中で標準化）がこれ以上の区切りを、盛り上がっている所とみなす
CHORUS_TH = 0.4
ARR_RATIO = 2.0   # 伴奏の変わり方が飛び抜けて大きいとみなす、2 番手との比（B メロの頭を決めるとき）
REP_TH = 0.35   # 1 番の中で同じフレーズの繰り返しと見なす似ている度合い（A・B の境目を決めるとき）


# ---------------------------------------------------------------- 1. 細かく区切る（繰り返しの構造）
def _fine_bounds(stems, M, kres, ks=range(4, 11)):
    """stems: {名前: 22.05kHz のモノラル}。拍ごとの特徴（伴奏の和音・全体の音色・歌の高さ）から、繰り返しの構造で区切った境目（秒）と、拍の時刻・曲の長さ"""
    import librosa
    import scipy
    from sklearn.cluster import KMeans
    n = min(len(v) for v in stems.values())
    st = {k: v[:n] for k, v in stems.items()}
    mix = sum(st.values())
    acc = sum(v for k, v in st.items() if k not in ("vocals", "drums"))
    env = librosa.onset.onset_strength(y=st["drums"], sr=SR, hop_length=HOP)
    _, beats = librosa.beat.beat_track(onset_envelope=env, sr=SR, hop_length=HOP, tightness=400)
    bt = librosa.frames_to_time(beats, sr=SR, hop_length=HOP)
    dur = n / SR
    Cs = librosa.util.sync(librosa.feature.chroma_cqt(y=acc, sr=SR, hop_length=HOP), beats, aggregate=np.median)
    Ms = librosa.util.sync(librosa.feature.mfcc(y=mix, sr=SR, hop_length=HOP, n_mfcc=13), beats)
    vm = M["vm"]
    t = np.arange(len(vm)) * F_HOP
    edges = np.r_[0, bt, dur]
    V = np.zeros((13, len(edges) - 1))
    for k, (a, b) in enumerate(zip(edges[:-1], edges[1:])):
        x = vm[(t >= a) & (t < b)]
        x = x[~np.isnan(x)]
        if len(x) >= 3:
            p = np.median(x)
            V[int(round(p)) % 12, k] = 1
            V[12, k] = (p - 60) / 12
    if kres:   # 転調した区切りは、転調の分だけ音の高さをずらして比べる
        bc = np.r_[bt, dur][:Cs.shape[1]]
        for m in kres.get("modulations", []):
            sh = (m["scale_root"] - kres["scale_root"]) % 12
            a_, b_ = m.get("span") or (m["start"], m["end"])   # 歌のない所も含めた転調の範囲（あれば）
            sel = np.flatnonzero((bc >= a_) & (bc < b_))
            Cs[:, sel] = np.roll(Cs[:, sel], -sh, axis=0)
            V[:12, sel] = np.roll(V[:12, sel], -sh, axis=0)
    F = np.vstack([librosa.util.normalize(Cs, axis=0), (Ms - Ms.mean(1, keepdims=True)) / (Ms.std(1, keepdims=True) + 1e-9) * 0.3, V])
    Fs = librosa.feature.stack_memory(F, n_steps=8, mode="edge")
    R = librosa.segment.path_enhance(librosa.segment.recurrence_matrix(Fs, width=8, mode="affinity", sym=True), 15)
    d2 = np.sum(np.diff(F, axis=1) ** 2, axis=0)
    path = np.exp(-d2 / np.median(d2))
    Rp = np.diag(path, 1) + np.diag(path, -1)
    dp, dr = Rp.sum(1), R.sum(1)
    mu = dp.dot(dp + dr) / np.sum((dp + dr) ** 2)
    L = scipy.sparse.csgraph.laplacian(mu * R + (1 - mu) * Rp, normed=True)
    _, ev = scipy.linalg.eigh(L)
    ev = scipy.ndimage.median_filter(ev, size=(9, 1))
    Cn = np.cumsum(ev ** 2, axis=1) ** 0.5
    bs = {round(dur, 1)}
    for k in ks:
        lab = KMeans(n_clusters=k, n_init=10, random_state=0).fit_predict(ev[:, :k] / Cn[:, k - 1:k])
        for b in np.r_[0, 1 + np.flatnonzero(lab[:-1] != lab[1:])]:
            bs.add(round(float(edges[b]), 1))
    return sorted(bs), bt, dur


# ---------------------------------------------------------------- 2. 歌のメロディの似ている度合い
def _pitch_grid(M, grid, dur, kres):
    """0.25 秒ごとの歌の高さ（半音。転調はずらして戻す）。主旋律が歌っていない所は NaN"""
    vm = M["vm"]
    LD = M["LD"][:len(vm)]
    t = np.arange(len(vm)) * F_HOP
    ref = np.median(LD[~np.isnan(vm)])
    on = (~np.isnan(vm)) & (LD > ref - 10)
    ed = np.r_[grid, dur]
    out = np.full(len(grid), np.nan)
    for k, (a, b) in enumerate(zip(ed[:-1], ed[1:])):
        x = vm[(t >= a) & (t < b) & on]
        if len(x) >= 3:
            p = np.median(x)
            for m in (kres or {}).get("modulations", []):
                if m["start"] <= a < m["end"]:
                    p -= ((m["scale_root"] - kres["scale_root"] + 6) % 12) - 6
            out[k] = p
    return out


def _mel_sim(p, n=24, alts=()):
    """i から n 個（6 秒）のメロディと、j から n 個のメロディの似ている度合い（0〜1。高さの差 1 半音で 0.37）
    alts: 0.25 秒の格子を少しずつ（0.05 秒刻み）後ろへずらして取った高さ。j 側（と i 側）を窓ごとまるごとずらして比べ、一番合う幅を取る
    （2026-12-12: 導の 2 番のサビ「衝動に心奪われたり」は 1 番のサビ「どんな踏み外したことも」と同じメロディで、2 つのずれ幅は 72.92 秒。
     0.25 秒の格子に乗るずれ幅（72.75 / 73.00 秒）でしか比べず、音の切り替わりで片方が前の音、もう片方が次の音を拾って 0.37 になり、
     同じメロディとみなされなかった。メトロノームに合わせて歌うので、ずれは窓の中で同じ幅）"""
    N = len(p)

    def rows(q):
        return np.array([q[i:i + n] if i + n <= N else np.r_[q[i:], np.full(i + n - N, np.nan)] for i in range(N)])
    P = rows(p)
    A = [rows(q) for q in alts]
    S = np.zeros((N, N))
    for i in range(N):
        # オクターブ違いは同じ音として比べる（2026-12-06: ホログラムの出だしのサビは、2番のサビの後半と同じメロディだが
        # 「まだ見ぬ」を 1 オクターブ低く歌っていて、別のメロディとみなされ「1番のAメロ」になった）
        for X, y in [(P, P[i])] + [(Q, P[i]) for Q in A] + [(P, Q[i]) for Q in A]:
            d = np.abs((X - y + 6) % 12 - 6)
            ok = ~np.isnan(d)
            cnt = ok.sum(1)
            dd = np.where(ok, np.minimum(d, 3), 0).sum(1) / np.maximum(cnt, 1)
            S[i] = np.maximum(S[i], np.where(cnt >= n // 2, np.exp(-dd), 0))
    np.fill_diagonal(S, 0)
    return S


def _chroma_change(M, x, a, b, W=8.0, L=8):
    """x 秒の前後 W 秒（a〜b の中）で、歌声の音名の並びがどれだけ変わるか（前どうし・後どうしは似て、前と後は似ないほど大きい）"""
    CQ = M["CQ"]
    n = CQ.shape[1]
    X = CQ.reshape(6, 36, n).sum(0).reshape(12, 3, n).sum(1)
    X = np.roll(X, -int(round(M.get("TU", 0.0))), axis=0) * (~np.isnan(M["vm"][:n]))
    k = 12
    m = n // k
    Y = X[:, :m * k].reshape(12, m, k).sum(2)
    Y = Y / (np.linalg.norm(Y, axis=0, keepdims=True) + 1e-9)
    Z = np.vstack([np.roll(Y, -j, axis=1) for j in range(L)])
    Z = Z / (np.linalg.norm(Z, axis=0, keepdims=True) + 1e-9)
    h = 0.24
    k = int(x / h)
    lo, hi = max(int(a / h), k - int(W / h)), min(int(b / h), k + int(W / h))
    if k - lo < 4 or hi - k < 4:
        return -1.0
    Lx, Rx = Z[:, lo:k], Z[:, k:hi]
    return float(((Lx.T @ Lx).mean() + (Rx.T @ Rx).mean()) / 2 - (Lx.T @ Rx).mean())


def _arrange_change(stems, W=8.0, step=0.1):
    """伴奏の変わり方を返す関数: x 秒の前後 W 秒で、各楽器（歌以外）の大きさと全体の音色の平均がどれだけ違うか。人は、楽器の入り方・鳴らし方が変わった所で構成が変わったと聞く"""
    import librosa
    hop = int(SR * step)
    acc = {k: v for k, v in stems.items() if k != "vocals"}
    n = min(len(v) for v in acc.values()) // hop
    f = [2.0 * np.log10(np.sqrt((v[:n * hop].reshape(n, hop) ** 2).mean(1)) + 1e-3) for v in acc.values()]
    mf = librosa.feature.mfcc(y=sum(v[:n * hop] for v in acc.values()), sr=SR, hop_length=hop, n_mfcc=13)[1:, :n]
    F = np.vstack([np.array(f), 0.5 * mf / (mf.std(1, keepdims=True) + 1e-6)])

    def change(x):
        i, w = int(x / step), int(W / step)
        a, b = F[:, max(0, i - w):i], F[:, i:i + w]
        return float(np.linalg.norm(a.mean(1) - b.mean(1))) if a.shape[1] and b.shape[1] else 0.0
    return change


# ---------------------------------------------------------------- 3・4. 種類分けと名前
_BEAT_MODEL = None


def downbeats(stems):
    """拍と小節の頭（beat_this。CPJKU, 2024）。stems: {名前: 22.05kHz のモノラル}。取れなければ None
    （2026-12-12: A・B メロの境目を、休符と小節の頭の前の弱起で決めるために使う。1 曲 5 秒前後）"""
    global _BEAT_MODEL
    try:
        if _BEAT_MODEL is None:
            from beat_this.inference import Audio2Beats
            _BEAT_MODEL = Audio2Beats(checkpoint_path="final0", device="cpu", dbn=False)
        n = min(len(v) for v in stems.values())
        mix = sum(np.asarray(v[:n], dtype=np.float64) for v in stems.values())
        b, d = _BEAT_MODEL(mix, SR)
        return np.asarray(b), np.asarray(d)
    except Exception as e:
        print("拍と小節の頭を取れませんでした（拍だけで決めます）:", e, flush=True)
        return None


def estimate(stems, M, kres=None, th=0.4, gap=1.0):
    """[[始まり, 終わり, 名前, 番（あれば）]]。名前を決められなければ []"""
    if M.get("bt_downbeats") is None:
        bd_ = downbeats(stems)
        if bd_ is not None:
            M = dict(M, bt_beats=bd_[0], bt_downbeats=bd_[1])
    bs, bt, dur = _fine_bounds(stems, M, kres)
    cl = [bs[0]]
    for x in bs[1:]:
        if x - cl[-1] >= 3:
            cl.append(x)
    if dur - cl[-1] < 3 and len(cl) > 1:
        cl[-1] = dur
    else:
        cl.append(dur)
    vm = M["vm"]
    LD = M["LD"][:len(vm)]
    t = np.arange(len(vm)) * F_HOP
    ref = np.median(LD[~np.isnan(vm)])
    on = (~np.isnan(vm)) & (LD > ref - 10)   # 主旋律が歌っている（歌声の音量が中ほどから 10dB 以内）
    # 区切りの中で 1 秒以上歌が途切れたら、そこで分ける（歌のない所も区切りとして入れる）
    segs = []
    for a, b in zip(cl[:-1], cl[1:]):
        idx = np.flatnonzero(on[(t >= a) & (t < b)])
        cuts = [a]
        if len(idx) > 1:
            for j in np.flatnonzero(np.diff(idx) * F_HOP >= gap):
                cuts += [a + idx[j] * F_HOP + 0.3, a + idx[j + 1] * F_HOP - 0.3]
        cuts.append(b)
        for x, y in zip(cuts[::2], cuts[1::2]):
            if y - x > 0.3:
                segs.append([x, y])
        for x, y in zip(cuts[1:-1:2], cuts[2:-1:2]):
            if y - x > 0.3:
                segs.append([x, y])
    segs.sort()
    grid = np.arange(0, dur, 0.25)
    p = _pitch_grid(M, grid, dur, kres)
    _alts = [_pitch_grid(M, grid + k * 0.05, dur, kres) for k in (1, 2, 3, 4)]
    S = _mel_sim(p, alts=_alts)

    def frames(a, b):
        return np.flatnonzero((grid >= a) & (grid < b) & ~np.isnan(p))
    for s in segs:
        m = (t >= s[0]) & (t < s[1])
        s.append(bool(m.any() and on[m].mean() >= 0.3 and len(frames(s[0], s[1])) >= 6))
    sung = [i for i, s in enumerate(segs) if s[2]]

    def sim(i, j):
        a, b = frames(*segs[i][:2]), frames(*segs[j][:2])
        return 0.5 * (S[np.ix_(a, b)].max(1).mean() + S[np.ix_(b, a)].max(1).mean())
    par = {i: i for i in sung}

    def root(i):
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i
    # メロディが同じ区切りどうし（15 秒以上離れたもの）をまとめる。似ている組から順に、2 つのまとまりの中の
    # 離れた区切りどうしが全部似ているときだけまとめる（つながりをたどって A・B・サビが 1 つにならないように）
    pairs = sorted(((sim(x, y), x, y) for x in sung for y in sung if y > x and segs[y][0] - segs[x][1] > 15), reverse=True)
    mem = {i: [i] for i in sung}
    for s_, x, y in pairs:
        if s_ < th:
            break
        rx, ry = root(x), root(y)
        if rx == ry:
            continue
        if all(sim(min(a, b), max(a, b)) >= th for a in mem[rx] for b in mem[ry] if abs(segs[a][0] - segs[b][0]) > 15):
            par[rx] = ry
            mem[ry] += mem.pop(rx)
    typ = {i: root(i) for i in sung}

    def pitch(a, b):
        x = vm[(t >= a) & (t < b) & on]
        return float(np.median(x)) if len(x) > 10 else np.nan

    # 盛り上がり（耳がサビと感じる手がかり）。歌声だけでも決まるようにする（ア・カペラでも人はサビが分かる）:
    #   歌う高さ（半音）＋ 声の大きさ（dB）× 0.5 ＋ 伴奏の重み ×（ドラムの大きさ（dB）/ 3 ＋ 曲全体の明るさ（kHz）× 10）
    # （2026-12-06 に 7 曲で測ると、サビはどの曲も声が一番大きく高い。伴奏のある曲では、明るさはどの曲も A メロ < B メロ < サビ、ドラムも多くはサビが大きい。
    #  Opera of the wasteland のサビの頭はサビと同じ盛り上がり、アイムアビリーバーの B メロは歌声だけでもサビより約 2 低い）
    import librosa
    nn = min(len(v) for v in stems.values())
    _vl = 20 * np.log10(librosa.feature.rms(y=stems["vocals"][:nn], hop_length=2205)[0] + 1e-9)
    _dr = 20 * np.log10(librosa.feature.rms(y=stems["drums"][:nn], hop_length=2205)[0] + 1e-9)
    _cen = librosa.feature.spectral_centroid(y=sum(v[:nn] for v in stems.values()), sr=SR, hop_length=2205)[0] / 1000
    _te = np.arange(len(_dr)) * 0.1
    _wa = float(np.clip((M.get("acc_rel_db", 0.0) + 40) / 20, 0.0, 1.0))   # 伴奏の重み（keyjudge.vocal_acc_weights と同じ）

    def excite(a, b):
        sel = (_te >= a) & (_te < b)
        if not sel.any():
            return np.nan
        sv = sel & (_vl > _vl.max() - 35)   # 声のある所の大きさ
        vl = float(np.median(_vl[sv])) if sv.any() else float(np.median(_vl[sel]))
        return pitch(a, b) + 0.5 * vl + _wa * (float(np.median(_dr[sel])) / 3 + 10 * float(np.median(_cen[sel])))
    groups = {}
    for i in sung:
        groups.setdefault(typ[i], []).append(i)
    rep_g = [g for g, v in groups.items() if len(v) >= 2]
    mp = np.nanmean([pitch(*segs[i][:2]) for i in sung])

    def gpitch(g):
        return np.nanmedian([pitch(*segs[i][:2]) for i in groups[g]])
    # サビの種類: 繰り返す種類のうち、長さ ×（盛り上がりが曲の平均よりどれだけ上か）が一番のもの
    # （2026-12-06: 前は盛り上がりの代わりに歌う高さだけで、アイムアビリーバーの B メロが 15 秒の一続きになった分離で、B メロがサビに選ばれた）
    me = np.nanmean([excite(*segs[i][:2]) for i in sung])

    def gexcite(g):
        return np.nanmedian([excite(*segs[i][:2]) for i in groups[g]])
    ch = max(rep_g, key=lambda g: sum(segs[i][1] - segs[i][0] for i in groups[g]) * max(0.1, 1 + (gexcite(g) - me) / 4)) if rep_g else None
    chs = {ch} if rep_g else set()
    # サビの終わり: ほとんどいつもサビ（サビの続きと分かった種類を含む）のすぐ後（TAIL_GAP 秒以内）に続く種類。増えなくなるまで繰り返す
    # （2026-12-06: Opera of the wasteland のサビは 7 つのメロディの並びで、1 回だけ見ていたため、サビのすぐ後の 1 つしか
    #  サビの続きにならず、後半が「2番のAメロ」になった）
    grown = True
    while grown:
        grown = False
        for g, v in groups.items():
            if g in chs or len(v) < 2:
                continue
            ok = 0
            for i in v:
                # 同じ種類が続いているときは、その並びの頭の直前を見る（2026-12-05: 分離のわずかな違いで、落花流水のサビの後半が
                # 2 つの区切りに分かれ、2 つ目は直前が後半自身になって外れ、サビの後半が「2番のAメロ」になった）
                prv = [j for j in sung if segs[j][1] <= segs[i][0] + 0.01]
                k = len(prv) - 1
                while k >= 0 and typ[prv[k]] == g and segs[prv[k + 1] if k + 1 < len(prv) else i][0] - segs[prv[k]][1] < TAIL_GAP:
                    k -= 1
                head = prv[k + 1] if k + 1 < len(prv) else i
                if k >= 0 and typ[prv[k]] in chs and segs[head][0] - segs[prv[k]][1] < TAIL_GAP:
                    ok += 1
            # 転調したラスサビの中など、たまたまサビの直後でない所が 1 つ混じっても、大半（6 割以上・2 回以上）がサビの直後ならサビの続き
            if ok >= 2 and ok >= 0.6 * len(v):
                chs.add(g)
                grown = True
                continue
            # サビの頭: ほとんどいつもサビのすぐ前に来て、盛り上がりがサビと同じくらい（HEAD_EXCITE 以内）の種類
            # （2026-12-06: Opera of the wasteland で、サビの後半だけがサビの種類に選ばれ、サビの頭「幾億幾千紡いだ奇跡に」が B メロになった）
            ok = 0
            for i in v:
                nxt_ = [j for j in sung if segs[j][0] >= segs[i][1] - 0.01]
                k = 0
                while k < len(nxt_) and typ[nxt_[k]] == g and segs[nxt_[k]][0] - segs[nxt_[k - 1] if k else i][1] < TAIL_GAP:
                    k += 1
                tail = nxt_[k - 1] if k else i
                if k < len(nxt_) and typ[nxt_[k]] in chs and segs[nxt_[k]][0] - segs[tail][1] < TAIL_GAP:
                    ok += 1
            if ok >= 2 and ok >= 0.6 * len(v):
                eg = np.nanmedian([excite(*segs[i][:2]) for i in v])
                ec = np.nanmedian([excite(*segs[i][:2]) for c in chs for i in groups[c]])
                if eg >= ec - HEAD_EXCITE:
                    chs.add(g)
                    grown = True

    # 人がサビと感じる手がかり（歌の高さ・明るさ・全体の大きさ）で区切りごとの「サビらしさ」を出す
    _mx = 20 * np.log10(librosa.feature.rms(y=sum(v[:nn] for v in stems.values()), hop_length=2205)[0] + 1e-9)

    def feats(a, b):
        sel = (_te >= a) & (_te < b)
        return pitch(a, b), float(np.median(_cen[sel])) if sel.any() else np.nan, float(np.median(_mx[sel[:len(_mx)]])) if sel.any() else np.nan
    FT = {i: feats(*segs[i][:2]) for i in sung}
    W = np.array([segs[i][1] - segs[i][0] for i in sung])
    Z = {}
    for k in range(3):
        v = np.array([FT[i][k] for i in sung])
        ok_ = ~np.isnan(v)
        m_ = np.average(v[ok_], weights=W[ok_])
        s_ = np.sqrt(np.average((v[ok_] - m_) ** 2, weights=W[ok_])) + 1e-9
        for i, x in zip(sung, v):
            Z.setdefault(i, []).append(0.0 if np.isnan(x) else (x - m_) / s_)
    chorus_score = {i: Z[i][0] + 0.5 * Z[i][1] + 0.5 * Z[i][2] for i in sung}
    hum_S = None
    btail = set()   # サビの頭から外した B メロの最後の 1 行（B メロの始まりを決めるときは、その前のメロディを見る）
    if sung:
        # 人の聞き方: (1) サビらしさの高い区切りが続く所のうち、長く続く所がサビ（B メロで高まったあとの、続く盛り上がり）
        TH = CHORUS_TH
        runs, cur = [], []
        for i in sung:
            if chorus_score[i] >= TH and (not cur or segs[i][0] - segs[cur[-1]][1] < TAIL_GAP):
                cur.append(i)
            else:
                if cur:
                    runs.append(cur)
                cur = [i] if chorus_score[i] >= TH else []
        if cur:
            runs.append(cur)
        rlen = lambda r: segs[r[-1]][1] - segs[r[0]][0]
        if runs:
            longest = max(rlen(r) for r in runs)
            crun = [r for r in runs if rlen(r) >= 0.5 * longest]
            # サビはその曲で初めて出てくるメロディを含む。中のメロディが全部、最初のサビより前に聞いたものだけの所はサビではない
            # （ラスサビの後の掛け声は、1 番の前の掛け声と同じメロディ）
            f0 = segs[crun[0][0]][0]
            heard = {typ[i] for i in sung if segs[i][1] <= f0 + 0.01}
            crun = [crun[0]] + [r for r in crun[1:] if any(typ[i] not in heard for i in r)]
            # サビが 2 つ以上あって互いにメロディが一致する曲では、どのサビとも一致しない盛り上がりは C メロなどの山場
            def runs_match(r1, r2):
                return any(abs(segs[x][0] - segs[y][0]) > 15 and sim(x, y) >= th for x in r1 for y in r2)
            mat = [any(runs_match(r, r2) for r2 in crun if r2 is not r) for r in crun]
            if any(mat):
                crun = [r for r, m_ in zip(crun, mat) if m_]
            inS = {i for r in crun for i in r}
            first_ch = min(segs[r[0]][0] for r in crun)
            # (2) 記憶: 区切りごとに、同じメロディ（似ている度合い th 以上・15 秒以上離れた所）を前後でどこで聞いたかを見る。
            #     - 盛り上がりの外の区切りでも、同じメロディを聞いた所の多くがサビの中なら、サビ（頭にあれば出だしのサビ）
            #     - 盛り上がりの終わり際（後ろ 1/4）の区切りで、同じメロディを聞いた所の多くがサビの外なら、次の番の頭が戻ってきた所
            #       （半々なら、最初に聞いたのがサビより前で、すぐ後に A・B メロ（サビらしさの低い歌）が続いた時だけ）
            hum_S = set(inS)

            def at_end(i):
                r = next(r for r in crun if i in r)
                return segs[i][0] >= segs[r[-1]][1] - 0.25 * rlen(r)

            def verse_ctx(j):
                nx0 = [k for k in sung if segs[k][0] >= segs[j][1] - 0.01]
                return (segs[j][0] < first_ch and j not in inS and nx0
                        and segs[nx0[0]][0] - segs[j][1] < TAIL_GAP and chorus_score[nx0[0]] < TH)
            # 一番似ている所（似ている度合い th 以上・15 秒以上離れた所のうち最大）がどこかで、同じメロディとして思い出す
            best = {}
            for i in sung:
                c_ = [(sim(i, j), j) for j in sung if j != i and abs(segs[j][0] - segs[i][0]) > 15]
                c_ = [x for x in c_ if x[0] >= th]
                best[i] = max(c_)[1] if c_ else None
            for i in sung:   # 先に、盛り上がりの終わり際に戻ってきた次の番の頭を外す
                j = best[i]
                if j is not None and i in inS and at_end(i) and j not in inS and (segs[j][0] > first_ch or verse_ctx(j) or True):
                    hum_S.discard(i)
            for r in crun:   # 盛り上がりの頭の、どこにも同じメロディがない区切りは、後ろにサビのメロディが続くなら C メロなどの山場
                if any(best[i] is not None for i in r):
                    for i in r:
                        if best[i] is not None:
                            break
                        hum_S.discard(i)
            grown_ = True
            while grown_:   # その後で、一番似ている所がサビの区切りをサビにする（増えなくなるまで）
                grown_ = False
                for i in sung:
                    if i in hum_S or i in inS:
                        continue
                    j = best[i]
                    # 互いに一番似ていて、どちらもまだ決まらない 2 つ（例: 2 番のサビの頭とラスサビの頭）は、
                    # すぐ後がサビで、はっきりサビと分かる盛り上がり（最初に決めた所）とも似ている（th 以上）ならサビの頭
                    nx = [k for k in sung if segs[k][0] >= segs[i][1] - 0.01]
                    head = (j is not None and best.get(j) == i and j not in hum_S
                            and nx and nx[0] in hum_S and segs[nx[0]][0] - segs[i][1] < TAIL_GAP
                            and any(k in inS and k in hum_S and abs(segs[k][0] - segs[i][0]) > 15 and sim(i, k) >= th for k in sung))
                    if (j is not None and j in hum_S) or head:
                        hum_S.add(i)
                        grown_ = True
            # サビの頭（静かに歌い出す行）: サビのすぐ前の区切りで、別のサビのすぐ前の区切りと互いに一番似ていれば（同じメロディ）、両方サビの頭
            # （2026-12-12: 導の「どんな踏み外したことも」は静かに歌い出して盛り上がりの数字が低く、1 番のサビとラスサビの頭が抜けた）
            def before_S(i):
                nx = [k for k in sung if segs[k][0] >= segs[i][1] - 0.01]
                return bool(nx) and nx[0] in hum_S and segs[nx[0]][0] - segs[i][1] < TAIL_GAP
            for i in sung:
                j = best.get(i)
                if i in hum_S or j is None or j in hum_S or best.get(j) != i:
                    continue
                if before_S(i) and before_S(j) and segs[i][1] - segs[i][0] < 8 and segs[j][1] - segs[j][0] < 8:
                    hum_S |= {i, j}
            tails = set()
            # (3) サビの締め: 盛り上がりが続く所のすぐ後に、いつも（2 回以上・6 割以上）来るメロディはサビの続き（1 段だけ。その先へはつなげない）
            hum0 = set(hum_S)   # 足す前のサビ（足した締めの先へつなげない）
            for g, v in groups.items():
                if len(v) < 2:
                    continue
                aft, mids = [], set()
                for i in v:
                    if i in hum_S:
                        continue
                    pv = [j for j in sung if segs[j][1] <= segs[i][0] + 0.01]
                    if pv and pv[-1] in hum0 and segs[i][0] - segs[pv[-1]][1] < TAIL_GAP:
                        aft.append(i)
                    # サビと締めの間に 3 秒未満の短い歌（掛け声など）が挟まっていても、サビのすぐ後と見る（挟まった歌もサビに入れる）
                    # （2026-12-12: FIRE BIRD の 1 番のサビの最後は、掛け声 1:53.9〜1:56.2 の後に締めの 1 行 1:56.2〜1:59.4 で、締めが「2番のAメロ」になった）
                    elif (len(pv) >= 2 and pv[-2] in hum0 and pv[-1] not in hum0 and segs[pv[-1]][1] - segs[pv[-1]][0] < 3.0
                          and segs[i][0] - segs[pv[-1]][1] < TAIL_GAP and segs[pv[-1]][0] - segs[pv[-2]][1] < TAIL_GAP):
                        aft.append(i)
                        mids.add(pv[-1])
                if len(aft) + sum(i in hum0 for i in v) >= 2 and len(aft) + sum(i in hum0 for i in v) >= 0.6 * len(v) and aft:
                    hum_S |= set(aft) | mids
                    tails |= set(aft)
            # (4) サビのすぐ後の 1 回きりの区切りが、ほかのサビの締め（(3) で足した区切り）2 か所以上とよく似ていれば（0.3 以上）、同じ締めとして聞く
            ends = sorted(tails)
            for i in sung:
                if i in hum_S or len(groups[typ[i]]) >= 2:
                    continue
                pv = [j for j in sung if segs[j][1] <= segs[i][0] + 0.01]
                if pv and pv[-1] in hum_S and segs[i][0] - segs[pv[-1]][1] < TAIL_GAP \
                        and sum(sim(i, j) >= 0.3 for j in ends if abs(segs[j][0] - segs[i][0]) > 15) >= 2:
                    hum_S.add(i)
            # (5) サビはどの回も同じメロディで始まる。サビの並びの頭の短い区切り（8 秒未満）のメロディが、ほかのサビのどれか 1 つに出てこなければ、
            #     それは B メロの終わり（サビへ高まる 1 行）。ただし、そこで転調が始まるなら新しい部分の始まりなのでサビのまま
            #     （2026-12-12: Opera of the wasteland・FIRE BIRD・ホログラムで、B メロの最後の 1 行がサビの頭になり、サビが 2〜5 秒早く始まった）
            def chorus_runs():
                rs, cur = [], []
                for i in sung:
                    if i in hum_S and (not cur or segs[i][0] - segs[cur[-1]][1] < TAIL_GAP):
                        cur.append(i)
                    else:
                        if cur:
                            rs.append(cur)
                        cur = [i] if i in hum_S else []
                if cur:
                    rs.append(cur)
                return rs
            # 外したあと、並びの新しい頭をもう一度見る（B メロの最後の 2 行がどちらもサビの頭になっていたとき）。外れなくなるまで
            # （2026-12-12: メロディを細かくずらして比べるようにしたら、Opera of the wasteland の 1 番と 2 番の B メロの最後の 2 行が
            #  同じメロディと分かってどちらもサビの頭になり、1 行しか外れず、サビが 3 秒早く始まった）
            removed = True
            while removed:
                removed = False
                crs = chorus_runs()
                if len(crs) >= 2:
                    mods = [m["start"] for m in (kres or {}).get("modulations", [])]
                    for r in crs:
                        h = r[0]
                        if len(r) < 2 or segs[h][1] - segs[h][0] >= 8:
                            continue
                        if any(abs(x - segs[h][0]) < 3 for x in mods):
                            continue
                        # B メロからサビへ移る所だけ（すぐ前の歌がサビではない）。サビの途中の歌のない所で分かれた後ろ半分の頭は外さない
                        # （2026-12-12: アイムアビリーバーの 1 番のサビの途中 1:10〜1:14 の間の後ろが外され、「2番のAメロ」になった）
                        pv = [k for k in sung if segs[k][1] <= segs[h][0] + 0.01]
                        if not pv or pv[-1] in hum_S or segs[h][0] - segs[pv[-1]][1] >= TAIL_GAP:
                            continue
                        # ほかのどのサビにも出てこないか、2 回以上サビの頭に来ていて（毎回サビへ高まる所で歌う 1 行）、出てこないサビがある
                        # （2026-12-12: 「出てこないサビが 1 つでもあれば」だけにすると、Ah Yeah!! の 2 番のサビの途中の 1 回きりの区切りが外れ、
                        #  サビの途中に「3番のAメロ」が入った）
                        # 前のサビの並びが終わって 10 秒以内に始まる並びは、同じサビの続き（Ah Yeah!! のラスサビの途中 4:00〜4:07）
                        if any(segs[r2[-1]][1] <= segs[h][0] + 0.01 and segs[h][0] - segs[r2[-1]][1] < 10 for r2 in crs if r2 is not r):
                            continue
                        others = [r2 for r2 in crs if r2 is not r and len(r2) >= 2]   # 区切り 1 つだけのサビはほかのサビとして数えない（導の 2:10）
                        if not others:
                            continue
                        absent_all = all(all(typ[k] != typ[h] for k in r2) for r2 in others)
                        recurring_head = sum(typ[r2[0]] == typ[h] for r2 in crs if len(r2) >= 2) >= 2   # 区切り 1 つだけのサビの頭は数えない
                        if absent_all or (recurring_head and any(all(typ[k] != typ[h] for k in r2) for r2 in others)):
                            hum_S.discard(h)
                            btail.add(h)
                            removed = True
            chs = {g for g, v in groups.items() if sum(i in hum_S for i in v) > len(v) / 2}
    kind = ["I" if not s[2] else ("S" if ((hum_S is not None and i in hum_S) or (hum_S is None and typ.get(i) in chs)) else "V") for i, s in enumerate(segs)]
    blocks = []
    for i, (s, kd) in enumerate(zip(segs, kind)):
        if blocks and blocks[-1][2] == kd:
            blocks[-1][1] = s[1]
            blocks[-1][3].append(i)
        else:
            blocks.append([s[0], s[1], kd, [i]])
    nb = []
    for b in blocks:   # 4 秒未満の歌のない所で分かれた同じ種類はつなぐ
        if len(nb) >= 2 and nb[-1][2] == "I" and nb[-1][1] - nb[-1][0] < 4 and nb[-2][2] == b[2]:
            nb[-2][1] = b[1]
            nb[-2][3] += nb[-1][3] + b[3]
            nb.pop()
            continue
        nb.append(b)
    blocks = nb
    nb = []
    for b in blocks:   # サビが来る前の 10 秒未満の歌のない所では番は変わらない: A・B メロ、間、A・B メロ は 1 つにつなぐ
        # （2026-12-12: Ah Yeah!! の 1 番の A メロの後の 6 秒の間で番が切れ、続きの歌が「2番のAメロ」になった）
        if len(nb) >= 2 and nb[-1][2] == "I" and nb[-1][1] - nb[-1][0] < 10 and nb[-2][2] == "V" and b[2] == "V" \
                and not any(x[2] == "S" for x in nb):   # 最初のサビより前（1 番）だけ
            nb[-2][1] = b[1]
            nb[-2][3] += nb[-1][3] + b[3]
            nb.pop()
            continue
        nb.append(b)
    blocks = nb
    # 歌が途切れずに続いている途中に境目は来ない: サビの後の境目で歌が続いていれば、歌の切れ目（0.3 秒以上）まで境目を後ろへ
    # （落花流水で、サビの最後の「でしょうか」「道標」を伸ばしている途中で区切られ、伸ばす音の外れ音が次の区切りに入った）
    for k in range(len(blocks) - 1):
        if blocks[k][2] != "S" or blocks[k + 1][2] == "S":
            continue
        i0 = int(blocks[k][1] / F_HOP)
        if not on[max(0, i0 - 15):i0].any():
            continue
        j = i0
        while j < len(on) and on[j:j + 15].any():
            j += 1
        nx = min(j * F_HOP, blocks[k + 1][1] - 0.5)
        if nx > blocks[k][1]:
            blocks[k][1] = nx
            blocks[k + 1][0] = nx
    nb = []
    for k, b in enumerate(blocks):   # 動かしたあとに残った短い区切りはつなぐ
        # （2026-12-06: 4 秒 → 8 秒。Opera of the wasteland のサビの最後の 7 秒が「2番のAメロ」になり、2 番が「3番」とずれた）
        short_tail = (b[2] == "V" and b[1] - b[0] < 8 and nb and nb[-1][2] == "S" and (k + 1 == len(blocks) or blocks[k + 1][2] == "I"))
        if nb and (b[1] - b[0] < 2 or short_tail):
            nb[-1][1] = b[1]
            continue
        nb.append(b)
    blocks = nb
    nb = []
    for k, b in enumerate(blocks):
        # サビのすぐ前の 6 秒未満の歌はサビの頭（歌い出しの切れ端）としてサビに含める
        # （2026-12-06: イマジネーションのラスサビ（2:28〜）の頭 3 秒が「Cメロ」に切り出され、ラスサビの転調が「Cメロで転調」「4番のAメロで転調」と出た）
        if b[2] == "V" and b[1] - b[0] < 6 and k + 1 < len(blocks) and blocks[k + 1][2] == "S" and blocks[k + 1][0] - b[1] < 1.0:
            blocks[k + 1][0] = b[0]
            blocks[k + 1][3] = b[3] + blocks[k + 1][3]
            continue
        nb.append(b)
    blocks = nb
    # キーが変わった所から新しい部分が始まったと聞く: サビの直前の区切りの中で転調が始まり、その転調がサビまで続くなら、転調の始まりがサビの始まり
    # （2026-12-07: ホログラムのラスサビ（D MAJOR に転調）の頭 1 秒が、分離によって C メロの最後に入り「3:24のCメロで転調」と出た）
    for k in range(len(blocks) - 1):
        if blocks[k][2] != "V" or blocks[k + 1][2] != "S":
            continue
        for m in (kres or {}).get("modulations", []):
            if blocks[k][0] + 3 < m["start"] < blocks[k][1] and m["end"] > blocks[k + 1][0] + 3:
                blocks[k][1] = blocks[k + 1][0] = float(m["start"])
    for b in blocks:   # 区切りに半分以上入っていない切れ端は、その区切りの種類の判断に使わない
        b[3] = [j for j in b[3] if min(segs[j][1], b[1]) - max(segs[j][0], b[0]) >= max(1.0, 0.5 * (segs[j][1] - segs[j][0]))]

    def next_is_chorus(bi, gap=4):
        for x in blocks[bi + 1:]:
            if x[2] == "I" and x[1] - x[0] < gap:
                continue
            return x[2] == "S"
        return False
    # サビへ高まる最後の 1 行（btail）と同じメロディの行は、どの番でも B メロの最後の 1 行として見る
    # （2026-12-12: 荒野の曲の 1 番で、2・3 番で B メロの最後と分かった行と同じ「サビの直前の 1 行」が見分けられず、
    #  A メロが 9 秒・B メロが 40 秒に分かれた）
    btail_typ = {typ[j] for j in btail}

    def is_btail(j):
        return j in btail or (typ.get(j) in btail_typ and len(groups.get(typ[j], [])) >= 2)
    # サビの直前に来る種類（2 つ以上の番で、サビの直前の歌の種類になっているもの）。各番の中で、ここからサビまでを Bメロとする
    # 2 回目のサビの後で A メロの頭（それまでの番の最初のメロディ）から始まらない歌は C メロなので数えない
    # （2026-12-12: GATE Ⅱ の C メロの最後のメロディが 1 番の A メロの後半と同じで、それを B メロと数え、1 番の B メロが 0:30 から始まった）
    pre_cnt = {}
    heads0, n_s = set(), 0
    for bi, (a, b, kd, ii) in enumerate(blocks):
        if kd == "S":
            n_s += 1
            continue
        sj = [j for j in ii if segs[j][2]]
        sj0 = [j for j in sj if j not in btail]
        if kd == "V" and sj0:
            if n_s < 2:
                heads0.add(typ[sj0[0]])
            elif heads0 and typ[sj0[0]] not in heads0:
                continue
        sj = [j for j in sj if not is_btail(j)] or sj
        if kd == "V" and sj and next_is_chorus(bi):
            pre_cnt[typ[sj[-1]]] = pre_cnt.get(typ[sj[-1]], 0) + 1
    pre = {t_ for t_, c in pre_cnt.items() if c >= 2}
    chorus_excite = np.nanmedian([excite(x[0], x[1]) for x in blocks if x[2] == "S"] or [np.nan])
    seen, res, ban, nch, started = set(), [], 0, 0, False
    heads = set()   # 各番の最初のメロディ（A メロの頭）の種類
    intro_sung = False
    # A・B メロ側に繰り返すメロディがある（番が 2 つ以上ある）曲だけ、どこにも繰り返さない頭の歌をイントロと聞き分けられる
    verse_rep = any(len(v) >= 2 and g not in chs for g, v in groups.items())
    for bi, (a, b, kd, ii) in enumerate(blocks):
        gs0 = [typ[j] for j in ii if segs[j][2]]
        # 最初のサビ・最初の番より前で、どこにも繰り返さないメロディだけの歌と、その後の 8 秒未満の切れ端は、A メロより前の歌。
        # 何と呼ぶか決まりがないので名前を付けない（名前は空。場所は時刻だけ出す。2026-12-07 ユーザー:
        # 「確実にわかる箇所だけ Aメロ・Bメロ・サビ・Cメロとつけて。わからないなら無理に名前つけなくていい」）
        uniq = sum(segs[j][1] - segs[j][0] for j in ii if segs[j][2] and len(groups.get(typ[j], [])) < 2) if verse_rep else 0.0
        # 20 秒以上続いて、そのままサビへつながる歌は、名前のない前置きではなく 1 番（2026-12-12: GATE Ⅱ の 0:18〜0:52 の歌が名前なしになり、
        # 番が始まらず、サビが 3 回とも「出だしのサビ」になった。FIRE BIRD の出だしの掛け声 0:00〜0:35 は、後に間と別の歌が続くので名前なしのまま）
        if not started and nch == 0 and (
                (kd == "V" and uniq >= 0.6 * (b - a) and (b - a < 20 or not next_is_chorus(bi)))
                or (kd in ("S", "V") and b - a < 8 and intro_sung)):
            if res and res[-1][2] == "":
                res[-1][1] = b
            else:
                res.append([a, b, ""])
            intro_sung = True
            continue
        if kd == "I":
            if res and res[-1][2] == "" and not started:
                res[-1][1] = b
                continue
            res.append([a, b, "イントロ" if not res else ("アウトロ" if bi == len(blocks) - 1 else "間奏")])
            continue
        if kd == "S":
            if not started:
                res.append([a, b, "出だしのサビ"])
            else:
                res.append([a, b, "サビ", ban])
                nch += 1
            continue
        gs = [typ[j] for j in ii if segs[j][2]]
        # C メロかどうかは、サビへ高まる最後の 1 行（btail。B メロの最後と同じ 1 行）を除いたメロディで見る
        # （2026-12-12: 導の C メロの最後「それでも進んでいく」は 2 番の B メロの最後と同じメロディで、C メロが「3番のAメロ」になった）
        gsc = [typ[j] for j in ii if segs[j][2] and j not in btail] or gs
        if nch >= 2 and not any(x[2] == "S" for x in blocks[bi + 1:]):
            # 最後のサビの後の歌: 直前のサビにつながっていればそのサビの続き、そうでなければアウトロ
            if res and res[-1][2] in ("サビ", "ラスサビ") and a - res[-1][1] < 2:
                res[-1][1] = b
            else:
                res.append([a, b, "アウトロ"])
            continue
        # 2 回目のサビの後で、A メロの頭（これまでの番の最初のメロディ）から始まらない歌は、新しい番ではなく C メロ
        # （2026-12-12: GATE Ⅱ の C メロ「他人は特に…」は 1 番の A メロの後半、最後の「多分そういう時に 素直でいられたら」は
        #  1 番の B メロと同じメロディで、「3番のAメロ・Bメロ」になり、ラスサビが「3番のサビ」になった。ユーザー: 3 番はない）
        sj_c = [j for j in ii if segs[j][2] and j not in btail]
        not_head = bool(heads) and bool(sj_c) and typ[sj_c[0]] not in heads
        if nch >= 2 and (not (set(gsc) & seen) or not_head):
            if not any(x[2] == "S" for x in blocks[bi + 1:]):
                # 後ろにサビが来ない: 直前のサビにつながっていればそのサビの続き、そうでなければアウトロ
                if res and res[-1][2] in ("サビ", "出だしのサビ") and a - res[-1][1] < 2:
                    res[-1][1] = b
                else:
                    res.append([a, b, "アウトロ"])
                continue
            # C メロが 2 つ目になるときは、何と呼ぶか決め手がないので名前を付けない（時刻だけ）
            # （2026-12-12 ユーザー: 「判断がつきにくい曲は、間違えるぐらいならできれば無理せず区別せずに書いてほしい」）
            res.append([a, b, "" if any(o[2] == "Cメロ" for o in res) else "Cメロ"])
            started = True
            continue
        sj = [j for j in ii if segs[j][2]]
        # 最初の番の頭にある、曲のどこにも繰り返さない歌（出だしの掛け声など）は A メロではない。繰り返すメロディが始まる所までを
        # 名前のない歌として切り離す（2026-12-12: FIRE BIRD の出だしの掛け声 0:00〜0:38 が A メロと同じかたまりになり、
        # その真ん中で A・B を分けて、本当の A メロ（0:47〜）が「1番のBメロ」になった）
        if not started and nch == 0 and sj:
            def recurs(j_):   # 15 秒以上離れた所で同じメロディをもう一度歌う（すぐ隣で繰り返す掛け声は数えない）
                return not verse_rep or any(abs(segs[k][0] - segs[j_][0]) > 15 for k in groups.get(typ[j_], []))
            def shout(k_):   # 掛け声: 3 秒未満の短い歌で、次の歌まで 0.5 秒以上の間がある（A メロは続けて歌う）
                j_ = sj[k_]
                return segs[j_][1] - segs[j_][0] < 3 and k_ + 1 < len(sj) and segs[sj[k_ + 1]][0] - segs[j_][1] >= 0.5
            # 掛け声が出てきた後は、続けて歌う最初のメロディから A メロ（1 番しかない曲では A メロも繰り返さないため）
            # 掛け声は短い叫びが 2 回以上続くもの（1 回だけの短い歌は掛け声と聞かない。2026-12-12: 導の 0:41 の 2 秒の歌）
            k0, shouts = 0, 0
            while k0 < len(sj):
                if shout(k0):
                    shouts += 1
                elif shouts >= 2 or recurs(sj[k0]):
                    break
                k0 += 1
            shouted = shouts >= 2
            if not shouted and shouts:
                k0 = 0 if not any(recurs(j_) for j_ in sj) else next((k_ for k_ in range(len(sj)) if recurs(sj[k_])), 0)
            if not shouted and b - a >= 20 and next_is_chorus(bi):
                # 掛け声がなく、20 秒以上続いてそのままサビへつながる歌は、全部 1 番（2026-12-12: 導は 2 番の A・B メロも 1 番と
                # メロディが一致せず、1 番の 0:00〜0:45 がまるごと「繰り返さない歌」として名前なしになった）
                k0 = 0
            unnamed_before = bool(res) and res[-1][2] == "" and a - res[-1][1] < 4
            if 0 < k0 < len(sj) and (segs[sj[k0]][0] - a >= 8 or unnamed_before):
                x0 = segs[sj[k0]][0]
                if res and res[-1][2] in ("", "イントロ"):
                    res[-1][1] = x0
                else:
                    res.append([a, x0, ""])
                a, sj = x0, sj[k0:]
                gs = [typ[j] for j in sj]
        started = True
        ban += 1
        seen |= set(gs)
        if sj:
            heads.add(typ[sj[0]])
        # Bメロの始まり: 後ろから見て、サビの直前に来る種類が続く所の頭（2026-12-06: 前は「最初のメロディとその繰り返しだけが Aメロ」で、
        # アイムアビリーバー・ホログラムの Aメロが最初の 3 秒だけになり、Aメロの C メジャーへの転調が「Bメロで転調」と出た）
        # 候補は 2 つ: (1) 最初のメロディとその繰り返しの後ろ (2) 後ろから見てサビの直前に来る種類が続く所の頭。
        # Aメロと Bメロの長さが釣り合う（境目が番の真ん中に近い）ほうを選ぶ
        # （(2) だけにすると、落花流水の Bメロの最後の一部だけが Bメロになった）
        # 番の中でキーが変わる所（転調の始まり・終わり）があれば、そこで区切りが変わる。
        # 境目の後がサビの頭（サビと同じ種類のメロディか、サビと同じくらいの盛り上がり）で、すぐ後がサビならサビにつなぎ、そうでなければ B メロ
        # （2026-12-06: アイムアビリーバーの 2 番の A メロ（C メジャー）の途中に A・B の境目が置かれ、「2番のBメロで転調」と出る分離があった。
        #  Opera of the wasteland は A・B メロ（G♭ メジャー）からサビ（G♭ マイナー）へ変わる所の後がサビの頭（サビと同じ高さ）で、
        #  B メロとすると、その切れ端から長調・短調を決め直して A MAJOR と出た。B メロはどの曲もサビより 2〜7 半音低い）
        # 転調の始まりが番の途中にあれば、そこが A メロの始まり（その前は前の区切りの続き）
        mstart = [m["start"] for m in (kres or {}).get("modulations", []) if a + 3 < m["start"] < b - 3]
        if mstart and len(sj) > 1:
            js = min(range(1, len(sj)), key=lambda j_: min(abs(segs[sj[j_]][0] - x) for x in mstart))
            xs = segs[sj[js]][0]
            if min(abs(xs - x) for x in mstart) < 5:
                if res:
                    res[-1][1] = xs
                else:
                    res.append([a, xs, "イントロ"])
                a, sj = xs, sj[js:]
        mend = [m["end"] for m in (kres or {}).get("modulations", []) if a + 3 < m["end"] < b - 3]
        if mend and len(sj) > 1 and next_is_chorus(bi):
            jm = min(range(1, len(sj)), key=lambda j_: min(abs(segs[sj[j_]][0] - x) for x in mend))
            xm = segs[sj[jm]][0]
            if min(abs(xm - x) for x in mend) < 5:
                # 境目の後がサビの頭か: サビと同じ種類のメロディが入っているか、盛り上がりがサビと同じくらい（HEAD_EXCITE 以内）
                if any(typ.get(j_) in chs for j_ in sj[jm:]) or excite(xm, b) >= chorus_excite - HEAD_EXCITE:
                    # サビの頭: [a, xm] を A・B に分け、[xm, b] はすぐ後のサビとつなぐ
                    sj2 = sj[:jm]
                    k1 = 1
                    while k1 < len(sj2) and typ[sj2[k1]] == typ[sj2[0]]:
                        k1 += 1
                    k2 = len(sj2)
                    while k2 > 1 and typ[sj2[k2 - 1]] in pre:
                        k2 -= 1
                    c2 = [j_ for j_ in (k1, k2) if j_ < len(sj2)]
                    if c2:
                        x2 = segs[sj2[min(c2, key=lambda j_: abs(segs[sj2[j_]][0] - (a + xm) / 2))]][0]
                        res += [[a, x2, "Aメロ", ban], [x2, xm, "Bメロ", ban]]
                    else:
                        res.append([a, xm, "Aメロ", ban])
                    res.append([xm, b, "サビ", ban])
                else:
                    res += [[a, xm, "Aメロ", ban], [xm, b, "Bメロ", ban]]
                continue
        if not sj:
            continue
        j1 = 1
        while j1 < len(sj) and typ[sj[j1]] == typ[sj[0]]:
            j1 += 1
        j2 = len(sj)
        while j2 > 1 and is_btail(sj[j2 - 1]):
            j2 -= 1
        while j2 > 1 and typ[sj[j2 - 1]] in pre:
            j2 -= 1
        # A メロのほうが B メロより長いことが多い（正解の分かっている曲で A は番の 6 割前後）ので、番の 6 割の所に近い境目を選ぶ
        # （2026-12-12: 前は真ん中に近い所で、導の 2 番の B メロ「行き場すらない想いが」（1:45）の前、1:36 で分けていた）
        mid = a + 0.6 * (b - a)
        cands = [j_ for j_ in (j1, j2) if j_ < len(sj)]
        j = min(cands, key=lambda j_: abs(segs[sj[j_]][0] - mid)) if cands else len(sj)
        # どの番でもサビの直前に来る同じメロディ（pre）が、はっきりした息つぎ（PRE_GAP 秒以上歌わない所）の後から始まるなら、そこから B メロ
        # （人は、息つぎの後に、毎回サビの前で歌うメロディが始まった所で B メロと聞く。2026-12-12: ゴールデンタイムラバーの 1 番は 1:02.8〜1:05.4 の息つぎの後から
        #  サビの前のメロディなのに、番の 6 割に近い 0:42 を選び、A メロの途中の 0:48 から B メロになった。ユーザー: 0:48・2:11 は A メロ）
        if pre and 0 < j2 < len(sj) and segs[sj[j2]][0] - segs[sj[j2 - 1]][1] >= 1.0:
            j = j2
        if not pre and len(sj) >= 2:
            # ほかの番と比べられない（1 番しかない）とき。A メロは同じフレーズを繰り返し、B メロで新しいメロディに変わる:
            # 番の中で、前に歌ったフレーズの繰り返し（似ている度合い th 以上）が終わった次の区切りから B メロ
            # （2026-12-12: イマジネーションの 1 番で、0:00〜0:12 と 0:16〜0:19 が同じフレーズ（0.45）、0:22 からはどれとも似ていない）
            # 繰り返しは似ている度合い 0.35 以上（2026-12-12: メロディを細かくずらして比べるようにしてから、導の 1 番の 0:00〜0:12 と
            # 0:16〜0:24 の同じフレーズが 0.36 で、0.4 だと繰り返しと見なされず、A・B の境目が 0:29 にずれた）
            rep = [j_ for j_ in range(1, len(sj)) if any(sim(sj[k], sj[j_]) >= REP_TH for k in range(j_))]
            if rep and rep[-1] + 1 < len(sj):
                j = rep[-1] + 1
            else:
                # 繰り返しが見つからなければ、歌声の音名の並びが一番大きく変わる区切りの境目で A と B を分ける
                # 変わり方が一番強いものの半分以上ある候補のうち、番の中ほどに近い所（A も B もまとまった長さで聞く）
                chg = {j_: _chroma_change(M, segs[sj[j_]][0], a, b, W=6.0) for j_ in range(1, len(sj))}
                top = max(chg.values())
                j = min((j_ for j_, v in chg.items() if v >= 0.5 * top), key=lambda j_: abs(segs[sj[j_]][0] - mid))
        # A・B に分けるのは、後ろにサビが来る番（8 秒未満の間奏をはさんでもよい。2026-12-12: Ah Yeah!! の 1 番は 5 秒の間奏の後にサビ）
        if j < len(sj) and next_is_chorus(bi, gap=8):
            x = segs[sj[j]][0]
            res += [[a, x, "Aメロ", ban], [x, b, "Bメロ", ban]]
        else:
            res.append([a, b, "Aメロ", ban])
    after_c = False
    for k, o in enumerate(res):
        if o[2] == "Cメロ":
            after_c = True
        elif (o[2] == "サビ" and not after_c and k >= 2 and res[k - 1][2] == "間奏" and res[k - 2][2] == "サビ" and nch >= 2
              and not any(x[2] in ("Aメロ", "Bメロ") for x in res[k + 1:])):
            # 2 番以降のサビの後、間奏だけをはさんで（A・B メロなしで）またサビが来て、その後に A・B メロがなければ、そこからラスサビ
            # （2026-12-06: Opera of the wasteland の最後のサビが「2番のサビ」と出た。
            #  後ろの A・B メロを見ないと、アイムアビリーバーの 1 番のサビの途中の 3 秒の間奏の後が「ラスサビ」になった）
            after_c = True
        if after_c and o[2] == "サビ":
            o[2] = "ラスサビ"
            o.pop()
    # 境目の合わせ直し: 同じ部分（サビ・ラスサビ、B メロ、A メロ）は毎回同じメロディで始まる。各回の始まりを前後 6 秒の中で動かし、
    # ほかの回の始まりと 6 秒のメロディが一番よく一致する所にそろえる（歌の切れ目がない所でも分けられる。
    # 2026-12-12: かたまりは歌が 1 秒以上途切れる所でしか分けられず、B メロの最後とサビの頭を続けて歌うと境目が数秒ずれた）
    def gi(x):
        return int(min(max(round(x / 0.25), 0), len(grid) - 1))
    for kinds in (("サビ", "ラスサビ"), ("Bメロ",), ("Aメロ",)):
        idx = [k for k, o in enumerate(res) if o[2] in kinds]
        if len(idx) < 2:
            continue
        cur = {k: float(res[k][0]) for k in idx}
        for _ in range(3):
            for k in idx:
                # 動かすのは元の始まりから前後 6 秒まで（2026-12-12: 繰り返すたびに今の位置から 6 秒動けたため、ゴールデンタイムラバーの
                # 2 番の B メロの始まりが 8 秒動き、A メロの F MINOR が出なくなった）
                lo, hi = float(res[k][0]) - 6.0, float(res[k][0]) + 6.0
                if k > 0:
                    lo = max(lo, res[k - 1][0] + 2.0)
                hi = min(hi, res[k][1] - 2.0)
                cands = np.arange(lo, hi + 1e-9, 0.25)
                if not len(cands):
                    continue
                sc = [np.mean([S[gi(c), gi(cur[j])] for j in idx if j != k]) for c in cands]
                best = float(cands[int(np.argmax(sc))])
                if max(sc) > 0 and max(sc) > np.mean([S[gi(cur[k]), gi(cur[j])] for j in idx if j != k]) + 0.05:
                    cur[k] = best
        mods_ = [m["start"] for m in (kres or {}).get("modulations", [])]
        for k in idx:
            x = cur[k]
            if abs(x - res[k][0]) < 0.5:
                continue
            # 動かすのは、前の区切りも歌で、切れ目なく続いている境目だけ（間奏の後の歌い出しは本当の切れ目なので動かさない）。
            # 転調の始まりに合わせた境目も動かさない（2026-12-12: 落花流水のラスサビの頭（3:10 の G MINOR への転調）が動いて「Cメロで転調」になった）
            if k == 0 or res[k - 1][2] in ("イントロ", "間奏", "アウトロ", "") or abs(res[k - 1][1] - res[k][0]) >= 1.0:
                continue
            if any(abs(m_ - res[k][0]) < 2.0 for m_ in mods_):
                continue
            if x <= res[k - 1][0] + 2.0:
                continue
            res[k - 1][1] = x
            res[k][0] = x
    if True:
        # A メロのメロディが終わった所: 各所の「その前 6 秒のメロディ」が、ほかの A メロ（8 秒以上離れた所）のどこかと同じメロディか（0.25 秒ごと）。
        # 今の境目が歌の途中（息つぎで分かれていない）ときだけ、前後 6 秒の中で同じメロディと言える最後の所を A メロの終わりとし、その前の一番近い歌い出しから B メロ
        # （2026-12-12: GATE Ⅱ は A メロの最後の行と B メロの最初の行を続けて歌い、かたまりの切れ目にしか境目を置けず、
        #  2 番の B メロ「だけどさ」（1:48）が 1:45 から始まった。「変わるなら苦労はしないよね」は 1 番の A メロと同じメロディ。
        #  1 番の B メロ「多分そういう時に」（0:44）は、1 番の A メロの最後の行がほかの A メロと違うメロディで、この決まりでは見つからず 0:47 のまま）
        th_a = 0.6   # A メロと同じメロディと言える似ている度合い（区切りをまとめる 0.4 より厳しく。0.4・0.5 では Ah Yeah!! などの A・B が崩れた）
        N_ = len(p)
        Sb = _mel_sim(p[::-1], alts=[q[::-1] for q in _alts])[::-1, ::-1]   # Sb[i, j]: i までの 6 秒と j までの 6 秒
        idx_ = np.flatnonzero(on)
        ons_ = [float(b_ * F_HOP) for a_, b_ in zip(idx_[:-1], idx_[1:]) if (b_ - a_) * F_HOP >= 0.15]
        for k in range(1, len(res)):
            if res[k][2] != "Bメロ" or res[k - 1][2] != "Aメロ":
                continue
            refs = [j for j in range(N_) if any(o_[2] == "Aメロ" and o_[0] + 6.0 <= grid[j] <= o_[1] for o_ in res)]
            x0 = res[k][0]
            i0_ = int(x0 / F_HOP)
            w_ = int(0.1 / F_HOP)
            if not (on[max(0, i0_ - w_):i0_].any() and on[i0_:i0_ + w_].any()):
                continue   # 今の境目が歌の切れ目にあるなら動かさない（息つぎで分かれている A・B は今のまま）
            best_x = None
            for x in np.arange(max(res[k - 1][0] + 6.0, x0 - 6.0), min(res[k][1] - 2.0, x0 + 6.0), 0.25):
                i = int(round(x / 0.25))
                rj = [j for j in refs if abs(grid[j] - x) > 8.0]
                if rj and Sb[i, rj].max() >= th_a:
                    best_x = x
            if best_x is None:
                continue
            # 前 6 秒の窓は、B メロに 1〜2 秒入っても A メロと同じと出るので、同じと言える最後の所より前（2.5 秒まで）の、一番近い歌い出し
            c_ = [t_ for t_ in ons_ if best_x - 2.5 <= t_ <= best_x + 0.25]
            nx = c_[-1] if c_ else best_x
            if res[k - 1][0] + 2 < nx < res[k][1] - 2:
                res[k - 1][1] = res[k][0] = nx
    if True:
        novb_set = set()
        # B メロの頭を前へ広げる: どの番でも、今の B メロの直前に同じメロディ（同じだけ前の所どうしが 0.5 以上）が来て、
        # しかもそこがその番の A メロのフレーズの繰り返しではない（その番のそれより前に 0.4 以上似た所がない）なら、そこも B メロ
        # （2026-12-12: ゴールデンタイムラバーは 0:55〜1:02 と 2:04〜2:11 が、どちらも息つぎと B メロの最後の前に来る同じメロディで、
        #  A メロのフレーズ（0:24〜0:55 で繰り返す）とは違う。ユーザー: 1:05・2:13 は B メロの途中で、B メロはもっと前から）
        idx_ = np.flatnonzero(on)
        ons_ = [float(b_ * F_HOP) for a_, b_ in zip(idx_[:-1], idx_[1:]) if (b_ - a_) * F_HOP >= 0.15]
        pairs = [(k - 1, k) for k in range(1, len(res)) if res[k][2] == "Bメロ" and res[k - 1][2] == "Aメロ" and res[k - 1][3:] == res[k][3:]]
        # 構成が変わる所では伴奏も変わる: 番の中の、休符（0.5 秒以上）の後の歌い出しのうち、伴奏の変わり方が 2 番手の ARR_RATIO 倍以上に飛び抜けて大きい所があり、
        # それがどの番でも同じメロディの所なら、そこから B メロ（メロディの細かい区切り方に頼らないので、計算のわずかな違いで動かない）
        # （2027-01-01: 新・荒野の炎の B メロは「鼓動が告げる」（0:53・2:14）からなのに、2 行目の 1:00・2:21（計算する機械によっては 0:56・2:16）から始まっていた。
        #  伴奏の変わり方は 0:53 が 2.94（2 番手 1.20）、2:14 が 4.69（2 番手 1.06））
        if len(pairs) >= 2:
            change = _arrange_change(stems)
            jump = {}
            for ka, kb in pairs:
                c_ = sorted(((change(b_ * F_HOP), float(b_ * F_HOP)) for a_, b_ in zip(idx_[:-1], idx_[1:])
                             if (b_ - a_) * F_HOP >= 0.5 and res[ka][0] + 6 < b_ * F_HOP < res[kb][1] - 6), reverse=True)   # A メロも B メロも 6 秒以上
                rest_ = [v for v, x in c_[1:] if abs(x - c_[0][1]) > 1.5]
                if rest_ and c_[0][0] >= ARR_RATIO * rest_[0]:
                    jump[kb] = c_[0][1]
            if len(jump) == len(pairs) and all(max(S[gi(x), gi(y + d)] for d in np.arange(-1.0, 1.01, 0.25)) >= 0.5
                                               for x in jump.values() for y in jump.values() if x != y):
                for ka, kb in pairs:
                    res[ka][1] = res[kb][0] = jump[kb]
                    novb_set.add(kb)
        if len(pairs) >= 2 and not novb_set:
            def novel_at(x_, a_, back_):   # その番の前（6 秒以上前）に出てこないメロディ（A メロのフレーズの繰り返しではない）
                pf = [j for j in range(len(grid)) if a_ <= grid[j] <= x_ - 6.0]
                return (S[gi(x_), pf].max() if pf else 0.0) < 0.4
            starts = {kb: res[kb][0] for _, kb in pairs}
            # 広げるのは、どの番でも今の B メロの頭の直前に 1 秒以上の休符があるとき（B メロの途中の長い休符で、B メロが途中から始まったように見えている）。
            # 前から歌が続いているなら、今の頭のまま（2026-12-12: FIRE BIRD は B メロの頭の前も歌が続いていて、広げると A メロの後半まで B メロになった。
            #  ゴールデンタイムラバーは 1:02.8〜1:05.4・2:11.1〜2:13.5 の休符の後が今の頭で、B メロはその前の 0:54.8・2:03.9 から）
            def rest_before(x_):   # B メロの歌い出し（今の頭の後で最初に声が出た所）の直前 2.5 秒のうち 6 割以上が休符（間の短い声は数えない）
                i_ = int(x_ / F_HOP)
                j_ = i_ + int(np.argmax(on[i_:i_ + int(2.0 / F_HOP)])) if on[i_:i_ + int(2.0 / F_HOP)].any() else i_
                w_ = on[max(0, j_ - int(2.5 / F_HOP)):max(1, j_)]
                return len(w_) > 0 and w_.mean() <= 0.4
            if not all(rest_before(starts[kb]) for _, kb in pairs):
                pairs = []
            ext = None
            for back in np.arange(0.25, 15.0, 0.25):
                ok_all = True
                for ka, kb in pairs:
                    x = starts[kb] - back
                    if x < res[ka][0] + 6.0 or not novel_at(x, res[ka][0], back):
                        ok_all = False
                        break
                    others = [starts[kb2] - back for _, kb2 in pairs if kb2 != kb]
                    if not all(max(S[gi(x), gi(y + d)] for d in np.arange(-1.0, 1.01, 0.25)) >= 0.5 for y in others):
                        ok_all = False
                        break
                if not ok_all:
                    break
                ext = back
            if ext is not None and ext >= 2.0:
                # 広げた所の手前（2 秒以内）で一番近い歌い出しから（声の大きさで選ばない。2026-12-12 ユーザー: 声の弱まりは人の歌声にしか通用しない）
                gl_ = {float(b_ * F_HOP): (b_ - a_) * F_HOP for a_, b_ in zip(idx_[:-1], idx_[1:]) if (b_ - a_) * F_HOP >= 0.15}
                for ka, kb in pairs:
                    x = starts[kb] - ext
                    c_ = [t_ for t_ in gl_ if x - 2.0 <= t_ <= x + 0.5]
                    # メロディで決めた所の手前（2 秒以内）で一番近い歌い出し（声の途切れの後）
                    c2 = [t_ for t_ in c_ if t_ <= x + 0.25]
                    nx = max(c2) if c2 else x
                    novb_set.add(kb)
                    if res[ka][0] + 6 < nx < res[kb][1] - 3:
                        res[ka][1] = res[kb][0] = nx
    # A メロと B メロの境目が歌の続いている途中（音を出している最中）なら、1.2 秒以内の次の歌の切れ目（0.2 秒以上）まで後ろへ
    # （2026-12-12: ホログラムの 2 番の A メロの最後の音 2:07.1〜2:08.1 の途中、2:07.4 に B メロの始まりが置かれた）
    for k in []:   # 息つぎで決めるようにしたので使わない（2026-12-12: 下の決まりは、前の「次の切れ目まで後ろへ」。ホログラムの 2 番で入れた）
        if res[k][2] != "Bメロ" or res[k - 1][2] != "Aメロ":
            continue
        x = res[k][0]
        i0 = int(x / F_HOP)
        w = int(0.1 / F_HOP)
        if not (on[max(0, i0 - w):i0].any() and on[i0:i0 + w].any()):   # 境目の前にも後にも声がある（音の途中）
            continue
        g = int(0.2 / F_HOP)
        for j in range(i0, min(len(on) - g, i0 + int(1.2 / F_HOP))):
            if not on[j:j + g].any():
                nx = j * F_HOP
                if nx < res[k][1] - 2:
                    res[k - 1][1] = res[k][0] = nx
                break
    # B メロの最後の 1 行（btail）のすぐ後のサビは、息つぎ（0.3 秒以上声が途切れた所）の後の歌い出しから。
    # 候補は、その 1 行の始まりの 1 秒後から終わりの 4 秒後までの歌い出しで、ほかのサビの始まりとメロディが一番重なるもの（2 回くり返す）
    # （2026-12-12: GATE Ⅱ のサビが 3 回とも、B メロの最後「戦うってことさ」「変わらないだろう」、C メロの最後「簡単なことさ」の途中から始まっていた。
    #  どのサビの前にも同じ 1 行が来るので、メロディを重ねるだけではその 1 行ごと前へずれても同じくらい重なる。
    #  前に足した「サビの始まりが歌の途中なら 1.5 秒以内の前の切れ目から」は、GATE Ⅱ のラスサビを逆に早めたのでやめた。導のラスサビ「どんな」はこの決まりで合う）
    idx_ = np.flatnonzero(on)
    gaps_ = [float(b_ * F_HOP) for a_, b_ in zip(idx_[:-1], idx_[1:]) if (b_ - a_) * F_HOP >= 0.3]
    orig_ = {k: res[k][0] for k in range(len(res))}
    for k in [k_ for _ in range(2) for k_ in range(1, len(res))]:
        if res[k][2] not in ("サビ", "ラスサビ") or res[k - 1][2] in ("イントロ", "間奏", "アウトロ", ""):
            continue
        x = orig_[k]
        bt_ = [j for j in btail if abs(segs[j][1] - x) < 3.0 or segs[j][0] <= x < segs[j][1]]
        if not bt_:
            continue
        e_ = max(segs[j][1] for j in bt_) - 0.3
        s_ = min(segs[j][0] for j in bt_) + 1.0
        c_ = [t_ for t_ in gaps_ if s_ <= t_ <= e_ + 4.0 and res[k - 1][0] + 2 < t_ < res[k][1] - 2]
        others = [float(o_[0]) for kk, o_ in enumerate(res) if kk != k and o_[2] in ("サビ", "ラスサビ")]
        if c_ and others:
            res[k - 1][1] = res[k][0] = max(c_, key=lambda t_: np.mean([S[gi(t_), gi(y_)] for y_ in others]))
    if True:
        # 区切りのすぐ前（イントロ・間奏の終わり）で、もう声が続いていれば、その声の歌い出しから（4 秒まで）
        # （2026-12-12: GATE Ⅱ の 1 番の A メロ「いつだって正しさは」（0:15）・C メロ「他人は特に」（2:35）が、伴奏の多いかたまりの
        #  最後の 2 秒にあり、かたまりごと歌なしになってイントロ・間奏に入った。ユーザー: 歌い始めの時刻は事実）
        bridge = int(0.3 / F_HOP)   # 0.3 秒未満の声の途切れはつながった歌として見る
        for k in range(1, len(res)):
            if res[k][2] in ("イントロ", "間奏", "アウトロ", "") or res[k - 1][2] not in ("イントロ", "間奏", ""):
                continue
            i0 = int(res[k][0] / F_HOP)
            if not on[i0:i0 + int(0.5 / F_HOP)].any():
                continue
            j = i0
            lim = max(int(res[k - 1][0] / F_HOP) + 1, i0 - int(4.0 / F_HOP))
            while j > lim and on[max(0, j - bridge):j].any():
                j -= 1
            # 声の頭まで: 戻った所から最初に声が出る所
            while j < i0 and not on[j]:
                j += 1
            if j < i0 - int(0.3 / F_HOP):
                res[k - 1][1] = res[k][0] = j * F_HOP
    if True:
        # 音楽の決まりで A メロと B メロの境目を決める（2026-12-12 ユーザー:「音楽理論に基づいて判定して」「譜面とかボカロはどうすんねん」）:
        # B メロは、フレーズの切れ目（休符）の後の歌い出しから始まる。歌い出しは小節の頭か、その前（弱起、1 小節以内）。
        # 休符の長さは拍で数え、半拍未満の途切れ（子音・言葉のつなぎ目）は休符と数えない。休符は、主旋律の声がない（ふだんの大きさより 10dB 以上小さい）時間
        # （録音の歌声は残響で休符の間も音の高さが読めるため、音の高さの有無では休符を取りこぼした。ボーカロイド・譜面を鳴らした音では休符は無音）。
        # 今の境目の前後 2.5 秒の中で、小節の頭の弱起になっている歌い出しのうち、休符が一番長いものを始まりにする（同じなら今の境目に近いほう）。
        # 小節の頭は beat_this（M["bt_downbeats"]）。取れないときは、拍（librosa）だけで弱起の決まりなしに選ぶ。
        # 2026-12-12 の確かめ: 正解のある 9 曲で、声の弱まりで選んでいた前の作りと点数も境目の位置もすべて同じ（380 点）。
        #  試した形: 休符を音の高さの有無で測る（377 点）、伸ばす音もフレーズの終わりとして足す（377 点）、サビの始まりにも使う（375 点）
        have_db = M.get("bt_downbeats") is not None and len(M["bt_downbeats"]) > 4
        bt_ = np.asarray(M["bt_beats"]) if have_db else np.asarray(bt if len(bt) > 4 else [0.0, 0.5])
        db_ = np.asarray(M["bt_downbeats"]) if have_db else np.asarray([])
        ibi_ = float(np.median(np.diff(bt_))); bar_ = float(np.median(np.diff(db_))) if have_db else 4 * ibi_
        # 小節の頭の取りこぼしを補う: 拍子は一定なので、間が 2 小節分以上（1.6 小節を超える）空いていれば、等しく分けて小節の頭を足す
        # （2026-12-12: イマジネーションの 0:26.52 と 0:28.88 の間の小節の頭が抜け、B メロの歌い出し 0:27.42 が弱起と見なされなかった）
        fill_ = [db_[0]] if have_db else []
        for a_, b_ in zip(db_[:-1], db_[1:]):
            m_ = int(round((b_ - a_) / bar_))
            if (b_ - a_) > 1.6 * bar_ and m_ >= 2:
                fill_ += [a_ + (b_ - a_) * q_ / m_ for q_ in range(1, m_)]
            fill_.append(b_)
        db_ = np.asarray(fill_)
        W2, MINR, PICK = 2.5, 0.5, 1.0   # 探す幅（秒）・休符と数える最短（拍）・弱起の長さの上限（小節）
        # 音符: 主旋律の声がある所を、半音以上の高さの変わり目で区切る（声がない所は休符）
        vv = np.where(on, np.nan_to_num(vm, nan=60.0), np.nan)   # 主旋律の声がない所を休符にする
        nts_ = []
        cur_ = None
        for i_, p_ in enumerate(vv):
            if np.isnan(p_):
                if cur_:
                    nts_.append(cur_)
                    cur_ = None
                continue
            if cur_ and abs(p_ - cur_[2]) < 0.7:
                cur_[1] = i_
                continue
            if cur_:
                nts_.append(cur_)
            cur_ = [i_, i_, float(p_)]
        if cur_:
            nts_.append(cur_)
        nts_ = [[a_ * F_HOP, (b_ + 1) * F_HOP, p_] for a_, b_, p_ in nts_ if (b_ - a_ + 1) * F_HOP >= 0.04]
        # 短い途切れ（MINR 拍未満）はつなぐ（同じ高さなら 1 つの音、違えば音の切れ目だけ）
        mg_ = []
        for n_ in nts_:
            if mg_ and n_[0] - mg_[-1][1] < MINR * ibi_ and abs(n_[2] - mg_[-1][2]) < 0.7:
                mg_[-1][1] = n_[1]
            else:
                mg_.append(n_)
        nts_ = mg_
        cands = []   # (歌い出し, 切れ目の強さ)
        for q_ in range(1, len(nts_)):
            s_ = nts_[q_][0]
            pe = nts_[q_ - 1]
            rest_b = max(0.0, s_ - pe[1]) / ibi_
            rest_b = rest_b if rest_b >= MINR else 0.0
            long_b = (pe[1] - pe[0]) / ibi_
            strength = rest_b
            if strength <= 0:
                continue
            if have_db:
                nd = db_[db_ >= s_ - 0.25 * ibi_]
                if not len(nd) or nd[0] - s_ > PICK * bar_:
                    continue
            cands.append((s_, strength))
        # サビの始まり: 判定したサビの始まりは、B メロの最後の盛り上がりを含んで早くなりがち。始まりの 1.5 秒前〜8 秒後の中で、
        # はっきりした休符（1.5 拍以上）の後の歌い出し（弱起）のうち、今の始まりに一番近いものからサビ。
        # ほかのサビの始まりと同じメロディで始まっている（メロディで合わせた始まり。似ている度合い 0.6 以上、前後 1 秒の幅）なら動かさない
        # （2026-12-12: Opera の 2 番のサビ 2:36→2:41.6、イマジネーション（TV）の 1 番のサビ 0:33.9→0:37.7、ホログラムのラスサビ 3:24.1→3:25.8。
        #  一番長い休符を選ぶ形は、イマジネーション（TV）でサビの 1 行目の後の休符（0:40.0）を選んだ）
        CFW, CFB, CFA, CFS = 8.0, 1.5, 0.6, 1.5
        sure_ch = set()
        for k in range(1, len(res)):
            if res[k][2] in ("イントロ", "間奏", "アウトロ", "") or res[k - 1][2] in ("イントロ", "間奏", "アウトロ", "") or abs(res[k - 1][1] - res[k][0]) >= 1.0:
                continue
            if res[k][2] in ("サビ", "ラスサビ"):
                x = res[k][0]
                oth_ = [o_[0] for kk, o_ in enumerate(res) if kk != k and o_[2] in ("サビ", "ラスサビ", "出だしのサビ")]
                if oth_ and max(S[gi(x), gi(y_ + d_)] for y_ in oth_ for d_ in np.arange(-1.0, 1.01, 0.25)) >= CFA:
                    continue   # ほかのサビの始まりと同じメロディで始まっている（メロディで合わせた始まり）なら動かさない
                c_ = [(s_, st_) for s_, st_ in cands if x - CFB <= s_ <= x + CFW and res[k - 1][0] + 2 < s_ < res[k][1] - 4]
                c_ = [(s_, st_) for s_, st_ in c_ if st_ >= CFS]
                if c_:
                    res[k - 1][1] = res[k][0] = min((s_ for s_, _ in c_), key=lambda s_: abs(s_ - x))
                    sure_ch.add(round(float(res[k][0]), 3))   # 区切りの番号は後でずれる（イントロを足すなど）ので、始まりの時刻で覚える
                continue
            if not (res[k][2] == "Bメロ" and res[k - 1][2] == "Aメロ") or k in novb_set:   # メロディで決めた B メロの頭（上）はそのまま
                continue
            x = res[k][0]
            c_ = [(s_, st_) for s_, st_ in cands if x - W2 <= s_ <= x + W2 and res[k - 1][0] + 2 < s_ < res[k][1] - 2]
            if not c_:
                continue
            top = max(st_ for _, st_ in c_)
            nx = min((s_ for s_, st_ in c_ if st_ >= top), key=lambda s_: abs(s_ - x))
            res[k - 1][1] = res[k][0] = nx
    # 歌のない所（曲の頭・イントロ・間奏）の直後の区切りは、歌い出し（0.3 秒以上続く主旋律の声）から始まる。
    # 区切りの始まりから 1 秒以上たって歌い出すなら、その前はイントロ（曲の頭）か前の間奏の続き
    # （2026-12-12: ホログラムの出だしのサビ（歌い出し 0:09.4）・イマジネーション（TV）の 1 番の A メロ（0:07.0）・落花流水（TV）の出だしのサビ（0:03.0）が、
    #  曲の頭 0:00 から始まっていた。3 曲とも、最初に声が出る所が歌詞の歌い始めと同じ）
    def first_voice(a_, b_):
        i_, e_ = int(a_ / F_HOP), int(b_ / F_HOP)
        while i_ < e_:
            if on[i_]:
                j_ = i_
                while j_ < e_ and on[j_]:
                    j_ += 1
                if (j_ - i_) * F_HOP >= 0.3:
                    return i_ * F_HOP
                i_ = j_
            else:
                i_ += 1
        return None
    k = 0
    while k < len(res):
        o = res[k]
        if o[2] not in ("イントロ", "間奏", "アウトロ", "") and (k == 0 or res[k - 1][2] in ("イントロ", "間奏")):
            fv = first_voice(o[0], min(o[1], o[0] + 30.0))
            if fv is not None and fv - o[0] >= 1.0 and o[1] - fv > 4.0:
                if k == 0:
                    res.insert(0, [o[0], fv, "イントロ"])
                    k += 1
                else:
                    res[k - 1][1] = fv
                res[k][0] = fv
        k += 1
    if True:
        # 休符で確かめたサビの始まり（sure_ch）があれば、ほかのサビの始まりを、それと同じメロディで始まる歌い出しに合わせ直す（前 1 秒〜後 3 秒）
        # （2026-12-12: ホログラムのサビは 3 回とも同じだけ早く、互いに合わせても直らなかった。ラスサビは休符で 3:25.8 と分かる）
        if sure_ch:
            idx_ = np.flatnonzero(on)
            ons2 = [float(b_ * F_HOP) for a_, b_ in zip(idx_[:-1], idx_[1:]) if (b_ - a_) * F_HOP >= 0.1]
            refs = sorted(sure_ch)
            for k in range(1, len(res)):
                if round(float(res[k][0]), 3) in sure_ch or res[k][2] not in ("サビ", "ラスサビ") or res[k - 1][2] in ("イントロ", "間奏", "アウトロ", ""):
                    continue
                x = res[k][0]
                cur_v = max(S[gi(x), gi(y_)] for y_ in refs)
                c_ = [t_ for t_ in ons2 if x - 1.0 <= t_ <= x + 3.0 and res[k - 1][0] + 2 < t_ < res[k][1] - 4]
                if not c_:
                    continue
                bt_ = max(c_, key=lambda t_: max(S[gi(t_), gi(y_)] for y_ in refs))
                if max(S[gi(bt_), gi(y_)] for y_ in refs) > cur_v + 0.05:
                    res[k - 1][1] = res[k][0] = bt_
    mg = []
    for o in res:   # 続けて同じ名前になった区切りは 1 つにまとめる
        if mg and mg[-1][2:] == o[2:] and o[0] - mg[-1][1] < 1.0:
            mg[-1][1] = o[1]
        else:
            mg.append(o)
    res = mg
    return [[round(float(o[0]), 2), round(float(o[1]), 2)] + o[2:] for o in res]


def name_of(o):
    return (f"{o[3]}番の" if len(o) > 3 else "") + o[2]


def section_at(secs, x):
    for o in secs:
        if o[0] <= x < o[1]:
            return name_of(o)
    return None
