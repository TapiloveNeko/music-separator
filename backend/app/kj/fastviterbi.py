# librosa の Viterbi（pyin の最後のつなぎ合わせ）を、結果を変えずに速くする（2026-12-11）。
# pyin の時間の 9 割（4 分半の曲で 24 秒中 21 秒）は、各時点で約 800 通りの高さどうしを総当たりで比べる所。
# 移り変わりの確率が 0 の組（高さが大きく飛ぶ組）は、librosa では「ごく小さい値 eps」として比べられている。
# ここでは 0 でない組だけを比べ、0 の組が勝つ見込みが少しでもある時点・状態だけ、元と同じ総当たりで比べ直す。
# 比べる値の計算（足し算）と、同じ値のときに小さい番号を選ぶ決まりは元と同じなので、答えは元と完全に一致する。
import numpy as np
from numba import jit


@jit(nopython=True, cache=True)
def _viterbi_sparse(log_prob, log_trans, log_p_init, indptr, indices, log_eps):
    n_steps, n_states = log_prob.shape
    state = np.zeros(n_steps, dtype=np.uint16)
    value = np.zeros((n_steps, n_states), dtype=np.float64)
    ptr = np.zeros((n_steps, n_states), dtype=np.uint16)
    value[0] = log_prob[0] + log_p_init
    for t in range(1, n_steps):
        prev = value[t - 1]
        g = prev[0]
        for k in range(1, n_states):
            if prev[k] > g:
                g = prev[k]
        g_out = g + log_eps   # 0 の組が取りうる一番大きい値
        for j in range(n_states):
            best = -np.inf
            bk = -1
            for q in range(indptr[j], indptr[j + 1]):
                k = indices[q]
                v = prev[k] + log_trans[k, j]
                if v > best:
                    best = v
                    bk = k
            if bk < 0 or not (best > g_out):
                # 0 の組が勝つ・並ぶかもしれない: 元と同じ総当たり（最初に見つかった最大）
                best = prev[0] + log_trans[0, j]
                bk = 0
                for k in range(1, n_states):
                    v = prev[k] + log_trans[k, j]
                    if v > best:
                        best = v
                        bk = k
            ptr[t, j] = bk
            value[t, j] = log_prob[t, j] + best
    state[-1] = np.argmax(value[-1])
    for t in range(n_steps - 2, -1, -1):
        state[t] = ptr[t + 1, state[t + 1]]
    logp = value[-1:, state[-1]]
    return state, logp


def viterbi(prob, transition, *, p_init=None, return_logp=False):
    """librosa.sequence.viterbi と同じ入出力（pyin が使う 2 次元・3 次元の prob）"""
    from librosa.util import tiny
    n_states = transition.shape[0]
    epsilon = tiny(prob)
    if p_init is None:
        p_init = np.empty(n_states)
        p_init.fill(1.0 / n_states)
    log_trans = np.log(transition + epsilon)
    log_prob = np.log(prob + epsilon)
    log_p_init = np.log(p_init + epsilon)
    # 状態 j に移れる元の状態 k（確率が 0 でない組）を、小さい番号から順に
    nz = transition.T > 0
    indptr = np.r_[0, np.cumsum(nz.sum(axis=1))].astype(np.int64)
    indices = np.nonzero(nz)[1].astype(np.int64)
    log_eps = float(np.log(0.0 + epsilon))
    # 0 の組の値がすべて同じ log(eps) であることを確かめる（違えば元の librosa に任せる）
    if not np.all(log_trans[~(transition > 0)] == log_eps):
        import librosa.sequence as S
        return S._orig_viterbi(prob, transition, p_init=p_init, return_logp=return_logp)

    def one(lp):
        s, l = _viterbi_sparse(np.ascontiguousarray(lp.T), log_trans, log_p_init, indptr, indices, log_eps)
        return s.T, l
    if log_prob.ndim == 2:
        states, logp = one(log_prob)
    else:
        f = np.vectorize(one, otypes=[np.uint16, np.float64], signature="(s,t)->(t),(1)")
        states, logp = f(log_prob)
        logp = logp[..., 0]
    return (states, logp) if return_logp else states


def install():
    """librosa の pyin が使う Viterbi を、この速い版に差し替える"""
    import librosa.sequence as S
    if not hasattr(S, "_orig_viterbi"):
        S._orig_viterbi = S.viterbi
        S.viterbi = viterbi
