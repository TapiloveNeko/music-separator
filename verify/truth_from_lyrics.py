"""区切りの名前つきの歌詞（verify/lyrics/<名前>.txt）を、保存した分離の歌声に合わせ、正解の区切り（verify/section_truth/<名前>.json）を作る。
各区切りは、最初の行の始まりから、最後の行の最後の 1 音の 0.5 秒後まで。[X] の段（名前の付け方で表せない所）は正解に入れない。
使い方: backend/venv/bin/python verify/truth_from_lyrics.py ahyeah michibiki
"""
import json
import os
import sys

import librosa
import numpy as np

V = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(V, "..", "backend", "app", "kj"))
import lyricmora  # noqa: E402

SEP = os.path.expanduser("~/.cache/music-verify/sep")
for g in sys.argv[1:]:
    sec, lines = None, []
    for ln in open(os.path.join(V, "lyrics", g + ".txt")):
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        if ln.startswith("[") and ln.endswith("]"):
            sec = ln[1:-1]
            continue
        lines.append((sec, ln))
    v = np.load(os.path.join(SEP, g, "stems.npz"))["vocals"]
    v16 = librosa.resample(v, orig_sr=22050, target_sr=16000)
    _, ml = lyricmora.align_with_morae("", "\n".join(t for _, t in lines), vocals16=v16)
    assert len(ml) == len(lines), (len(ml), len(lines))
    out = []
    for (s, t), L in zip(lines, ml):
        st = float(L["t"])
        en = float(L["morae"][-1]["t"]) + 0.5 if L.get("morae") else st + 2
        print(f"{s:3} {st:6.1f}-{en:6.1f} {t}")
        if out and out[-1][0] == s:
            out[-1][2] = round(en, 1)
        else:
            out.append([s, round(st, 1), round(en, 1)])
    out = [o for o in out if o[0] != "X"]
    json.dump(out, open(os.path.join(V, "section_truth", g + ".json"), "w"))
    print(g, out, flush=True)
