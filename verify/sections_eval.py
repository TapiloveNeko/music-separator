"""区切り（曲の構成）の判定を、正解（verify/section_truth/*.json）と比べて点数を出す。

正解の区切りごとに、中の 7 点（端から 1 秒内側を 7 等分）で名前が合っているかを数える（2026-12-07 からの数え方）。
正解は、教わった構成と歌詞の時刻から作ったもの（0S=出だしのサビ、1A=1番のAメロ、1B、1S、2A、2B、2S、C=Cメロ、LS=ラスサビ）。
使い方: SECDIR=<試す sections.py のあるフォルダ（省略でアプリのもの）> BAD=1 backend/venv/bin/python verify/sections_eval.py fb holo op tvfb tvimag tvrakka
  名前はそれぞれ ~/.cache/music-verify/sep/<名前>/（prepare.py で作る）と section_truth/<名前>.json
"""
import json
import os
import pickle
import sys

import numpy as np

V = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(V, "..", "backend", "app")
if os.environ.get("SECDIR"):
    sys.path.insert(0, os.environ["SECDIR"])
sys.path.insert(1, APP)
sys.path.insert(1, os.path.join(APP, "kj"))
import keyjudge as KJ  # noqa: E402
import sections  # noqa: E402

SEP = os.path.expanduser("~/.cache/music-verify/sep")
GTN = {"0S": "出だしのサビ", "1A": "1番のAメロ", "1B": "1番のBメロ", "1S": "1番のサビ", "2A": "2番のAメロ", "2B": "2番のBメロ",
       "2S": "2番のサビ", "C": "Cメロ", "LS": "ラスサビ"}


def name(o):
    return (f"{o[3]}番の" if len(o) > 3 else "") + o[2]


def at(secs, x):
    for o in secs:
        if o[0] <= x < o[1]:
            return name(o)


tot = ok = 0
for g in sys.argv[1:]:
    d = os.path.join(SEP, g)
    gt = json.load(open(os.path.join(V, "section_truth", g + ".json")))
    M = pickle.load(open(os.path.join(d, "M.pkl"), "rb"))
    _a1p = os.path.expanduser("~/.cache/music-verify/" + os.environ.get("A1DIR", "allin1") + "/" + os.path.basename(d) + ".json")
    if os.path.exists(_a1p):   # All-In-One の区切り（あれば渡す）
        M = dict(M, a1_segments=[tuple(x) for x in __import__("json").load(open(_a1p))["segments"]])
    if os.path.exists(os.path.join(d, "beats.npz")):   # 拍と小節の頭（beat_this）。あれば区切りの判定に渡す
        _bz = np.load(os.path.join(d, "beats.npz"))
        M = dict(M, bt_beats=_bz["beats"], bt_downbeats=_bz["downbeats"])
    if os.environ.get("USE_RMVPE"):   # 区切りに使う歌の高さを RMVPE にする（判定 res は pyin のまま）
        res = KJ.judge(M)
        rv = np.load(os.path.join(d, "rmvpe.npy"))[:len(M["vm"])]
        M = dict(M)
        M["vm"] = np.r_[rv, np.full(len(M["vm"]) - len(rv), np.nan)]
    else:
        res = KJ.judge(M)
    z = np.load(os.path.join(d, "stems.npz"))
    st = {n: z[n] for n in z.files}
    secs = sections.estimate(st, M, res)
    o2 = t2 = 0
    bad = []
    for n, a, b in gt:
        for x in np.linspace(a + 1, b - 1, 7):
            t2 += 1
            r = at(secs, x) == GTN[n]
            o2 += r
            if not r:
                bad.append(f"{x:.0f}s 正解{GTN[n]}→{at(secs, x)}")
    tot += t2
    ok += o2
    print(g, o2, "/", t2, " / ".join(f"{o[0]:.0f}-{o[1]:.0f}{name(o)}" for o in secs), flush=True)
    if os.environ.get("BAD"):
        print("   ", "; ".join(bad[:40]))
print("合計", ok, "/", tot)
