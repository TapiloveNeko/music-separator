"""区切り（曲の構成）とキーの判定を確かめるための準備。曲をアプリと同じ手順で分離し、判定に使う測定を保存する。

アプリ（backend/app/main.py）と同じ: pydub で読み込み → ステレオ → Demucs の周波数（44.1kHz）→ 大きさ 1.0 にそろえる →
htdemucs_6s（乱数 0）。保存先は ~/.cache/music-verify/sep/<名前>/（Mac の一時フォルダは日付が変わると消されることがあるため）。
  stems.npz : 6 つの音（22.05kHz・モノラル。sections.estimate に渡す形）
  M.pkl     : keyjudge.measure の結果
  rmvpe.npy : 歌声の高さ（RMVPE。0.02 秒ごと）
使い方: backend/venv/bin/python verify/prepare.py ~/.cache/music-verify/fb.mp3 ...
"""
import io
import os
import pickle
import random
import sys

import numpy as np

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend", "app")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "kj"))
import librosa  # noqa: E402
import torch  # noqa: E402
import torchaudio  # noqa: E402
from demucs.apply import apply_model  # noqa: E402
from demucs.pretrained import get_model  # noqa: E402
from pydub import AudioSegment  # noqa: E402

import keyjudge  # noqa: E402
import vocal_pitch  # noqa: E402

OUT = os.path.expanduser("~/.cache/music-verify/sep")
model = get_model("htdemucs_6s")
model.eval()
for path in sys.argv[1:]:
    name = os.path.splitext(os.path.basename(path))[0]
    od = os.path.join(OUT, name)
    os.makedirs(od, exist_ok=True)
    buf = io.BytesIO()
    AudioSegment.from_file(path).export(buf, format="wav")
    buf.seek(0)
    w, sr = torchaudio.load(buf, backend="soundfile")
    if w.shape[0] == 1:
        w = torch.cat([w, w], dim=0)
    if sr != model.samplerate:
        w = torchaudio.transforms.Resample(sr, model.samplerate)(w)
        sr = model.samplerate
    mx = w.abs().max()
    w = w * (1.0 / mx) if mx > 1.0 else w
    random.seed(0)
    torch.manual_seed(0)
    with torch.no_grad():
        src = apply_model(model, w[None], device="cpu")[0].numpy()
    st = {n: src[i].mean(0) for i, n in enumerate(model.sources)}
    rs = lambda a, r: librosa.resample(a, orig_sr=sr, target_sr=r)
    v16 = rs(st["vocals"], 16000)
    job = vocal_pitch.start(v16, int(len(v16) / 16000 / keyjudge.HOP) + 1)
    acc = st["other"] + st["guitar"] + st["piano"]
    M = keyjudge.measure(v16, rs(st["bass"], 16000), rs(acc, 22050))
    np.save(os.path.join(od, "rmvpe.npy"), vocal_pitch.result(job))
    pickle.dump(M, open(os.path.join(od, "M.pkl"), "wb"))
    np.savez(os.path.join(od, "stems.npz"), **{n: rs(v, 22050).astype(np.float32) for n, v in st.items()})
    print(name, "保存", od, flush=True)
