"""歌声の高さの読み取り（RMVPE。歌声を分けた音に強い、声の高さを読むモデル）。曲生成アプリと曲分離アプリで同じファイルを使う。

歌声だけのキーの判定（keyjudge.judge(M, vocal_only=True)）に使う。pyin では、半音の間を声がすべる途中・低い音を、隣の半音に読み違えることがあった
（2026-12-09: ユーザーが起こした Opera of the wasteland の Aメロの譜面と比べ、pyin の読みには譜面にないドやレ・ミが混ざり、RMVPE ではほぼ消えた）。
モデル（rmvpe.pt, lj1995/VoiceConversionWebUI）は、環境変数 RMVPE_PATH → このファイルの近くの models/rmvpe.pt → /models/rmvpe.pt → Hugging Face の順に探す。
"""
import os
import numpy as np

_model = None


def _path():
    here = os.path.dirname(os.path.abspath(__file__))
    for p in [os.environ.get("RMVPE_PATH", ""), os.path.join(here, "rmvpe.pt"), os.path.join(here, "..", "..", "models", "rmvpe.pt"),
              os.path.join(here, "models", "rmvpe.pt"), "/models/rmvpe.pt"]:
        if p and os.path.exists(p):
            return p
    from huggingface_hub import hf_hub_download
    return hf_hub_download("lj1995/VoiceConversionWebUI", "rmvpe.pt")


def _load():
    global _model
    if _model is None:
        import torch
        from rmvpe import RMVPE
        dev = "cuda:0" if torch.cuda.is_available() else "cpu"
        _model = RMVPE(_path(), is_half=False, device=dev)
    return _model


def track(v16, n_frames, hop=0.02):
    """16kHz の歌声 → hop 秒ごとの高さ（MIDI の番号。歌っていない所は nan）。長さは n_frames（keyjudge の M['vm'] と同じ）にそろえる"""
    m = _load()
    f0 = np.concatenate([m.infer_from_audio(v16[i:i + 16000 * 30], thred=0.03)[:3000] for i in range(0, len(v16), 16000 * 30)])
    mid = np.where(f0 > 0, 69 + 12 * np.log2(np.maximum(f0, 1e-6) / 440), np.nan)   # 0.01 秒ごと
    step = int(round(hop / 0.01))
    out = mid[::step][:n_frames]
    if len(out) < n_frames:
        out = np.r_[out, np.full(n_frames - len(out), np.nan)]
    return out


def _worker(v16_path, out_path, n_frames, hop):
    # 1 つの CPU だけで読む（他の計算と取り合わないようにする。2026-12-11 の Mac で 1 つだと 19.8 秒・4 つでも 15.7 秒で、ほとんど変わらない）
    import torch
    torch.set_num_threads(1)
    # 優先度は下げない（2026-12-11: pyin を速くして、こちらの読み取りが一番遅い処理になった。優先度を下げると、分離の後の時間が
    # Opera of the wasteland で 40.2 秒、下げないと 33.3 秒（Into the Sky 18.6 → 11.7 秒）。判定の結果は同じ）
    np.save(out_path, track(np.load(v16_path), n_frames, hop))


def start(v16, n_frames, hop=0.02):
    """別の処理（このファイルを直接起動するプロセス）で track を始める。今の判定の計算と本当に同時に動かすため（同じ処理の中のスレッドでは、
    交互にしか動けず表示までの時間が 1 曲 5〜25 秒延びた。2026-12-11）。呼び出し元のプログラムを読み込み直さないよう、multiprocessing は使わない。
    戻り値を result() に渡すと結果を受け取れる（4 つ目は 16kHz の歌声。使い回し用）"""
    import subprocess
    import sys
    import tempfile
    d = tempfile.mkdtemp()
    vp, op = os.path.join(d, "v16.npy"), os.path.join(d, "vm.npy")
    v16 = np.asarray(v16, dtype=np.float32)
    np.save(vp, v16)
    pr = subprocess.Popen([sys.executable, os.path.abspath(__file__), vp, op, str(n_frames), str(hop)], stdin=subprocess.DEVNULL)
    return pr, op, d, v16


def result(job):
    """start() の結果を待って受け取る（読めなければ None）"""
    import shutil
    pr, op, d = job[:3]
    pr.wait()
    try:
        return np.load(op) if os.path.exists(op) else None
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    import sys
    _worker(sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4]))
