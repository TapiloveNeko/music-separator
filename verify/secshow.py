"""1 曲の区切りを、アプリの sections.py と、試す sections.py（フォルダを並べて渡す）で出して比べる。
使い方: backend/venv/bin/python verify/secshow.py <名前（~/.cache/music-verify/sep/ の中）> <試すフォルダ> ...
"""
import importlib.util
import os
import pickle
import sys

import numpy as np

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend", "app")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "kj"))
import keyjudge as KJ  # noqa: E402


def load(p, nm):
    spec = importlib.util.spec_from_file_location(nm, p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


mods = [("前", load(os.path.join(APP, "sections.py"), "sec_app"))]
mods += [(d.rstrip("/").split("/")[-1], load(os.path.join(d, "sections.py"), f"sec_{i}")) for i, d in enumerate(sys.argv[2:])]
d = os.path.expanduser("~/.cache/music-verify/sep/" + sys.argv[1])
M = pickle.load(open(os.path.join(d, "M.pkl"), "rb"))
_a1p = os.path.expanduser("~/.cache/music-verify/" + os.environ.get("A1DIR", "allin1") + "/" + os.path.basename(d) + ".json")
if os.path.exists(_a1p):   # All-In-One の区切り（あれば渡す）
    M = dict(M, a1_segments=[tuple(x) for x in __import__("json").load(open(_a1p))["segments"]])
z = np.load(os.path.join(d, "stems.npz"))
st = {n: z[n] for n in z.files}
res = KJ.judge(M)
for nm, m in mods:
    secs = m.estimate(st, M, res)
    print(nm, " / ".join(f"{o[0]:.0f}-{o[1]:.0f}{m.name_of(o)}" for o in secs), flush=True)
