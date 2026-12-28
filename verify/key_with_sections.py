"""区切りの作りを変えたときに、歌声だけのキー判定（区切りごとの長調・短調と、転調した場所の名前）が変わらないかを確かめる。
アプリの sections.py と、SECDIR の sections.py の両方で判定し、違いだけを出す。
使い方: SECDIR=<新しい sections.py のフォルダ> backend/venv/bin/python verify/key_with_sections.py fb holo op tvfb tvimag tvrakka
"""
import importlib.util
import os
import pickle
import sys

import numpy as np

V = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(V, "..", "backend", "app")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "kj"))
import keyjudge as KJ  # noqa: E402


def load(p, nm):
    spec = importlib.util.spec_from_file_location(nm, p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


OLD = load(os.path.join(APP, "sections.py"), "sec_old")
NEW = load(os.path.join(os.environ["SECDIR"], "sections.py"), "sec_new")
SEP = os.path.expanduser("~/.cache/music-verify/sep")


def judge(sec, M, st, vm):
    res = KJ.judge(M)
    secs = sec.estimate(st, M, res)
    KJ.apply_sections(M, res, secs)
    KJ.use_vocal_only(M, res, secs, vm)
    out = res.get("label", "")
    for m in res.get("modulations", []):
        x = m["start"] + 2.0
        here = next((o for o in secs if o[0] <= x < o[1] and o[2] not in ("イントロ", "間奏", "アウトロ", "")), None)
        out += f" | {KJ.key_name(m['tonic'], m['mode'])} {int(m['start']) // 60}:{int(m['start']) % 60:02d} {sec.name_of(here) if here else '時刻だけ'}"
    return out


for g in sys.argv[1:]:
    d = os.path.join(SEP, g)
    M = pickle.load(open(os.path.join(d, "M.pkl"), "rb"))
    _a1p = os.path.expanduser("~/.cache/music-verify/" + os.environ.get("A1DIR", "allin1") + "/" + os.path.basename(d) + ".json")
    if os.path.exists(_a1p):   # All-In-One の区切り（あれば渡す）
        M = dict(M, a1_segments=[tuple(x) for x in __import__("json").load(open(_a1p))["segments"]])
    z = np.load(os.path.join(d, "stems.npz"))
    st = {n: z[n] for n in z.files}
    vm = np.load(os.path.join(d, "rmvpe.npy"))
    a, b = judge(OLD, dict(M), st, vm), judge(NEW, dict(M), st, vm)
    print(g, "同じ" if a == b else "違う", "| 前:", a, "| 新:", b if a != b else "", flush=True)
