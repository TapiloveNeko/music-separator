"""区切りの始まりの時刻が、正解（verify/section_truth/*.json。歌詞の歌い始めの時刻）から何秒ずれているかを出す。
正解の各区切りについて、同じ名前の区切りの始まりとの差（秒。＋は遅い）。同じ名前がなければ「なし」。
使い方: SECDIR=<試す sections.py のあるフォルダ（省略でアプリのもの）> backend/venv/bin/python verify/bounds_eval.py fb holo ...
"""
import json, os, pickle, sys
import numpy as np
V = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(V, "..", "backend", "app")
if os.environ.get("SECDIR"):
    sys.path.insert(0, os.environ["SECDIR"])
sys.path.insert(1, APP); sys.path.insert(1, os.path.join(APP, "kj"))
import keyjudge as KJ  # noqa: E402
import sections  # noqa: E402
SEP = os.path.expanduser("~/.cache/music-verify/sep")
GTN = {"0S": "出だしのサビ", "1A": "1番のAメロ", "1B": "1番のBメロ", "1S": "1番のサビ", "2A": "2番のAメロ", "2B": "2番のBメロ",
       "2S": "2番のサビ", "C": "Cメロ", "LS": "ラスサビ"}
allv = []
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
    z = np.load(os.path.join(d, "stems.npz"))
    secs = sections.estimate({n: z[n] for n in z.files}, M, KJ.judge(M))
    out = []
    for n, a, b in gt:
        c = [o for o in secs if sections.name_of(o) == GTN[n]]
        if c:
            e = c[0][0] - a
            allv.append(abs(e))
            out.append(f"{n} {e:+.1f}")
        else:
            out.append(f"{n} なし")
    print(g, " / ".join(out), flush=True)
print(f"ずれの平均 {np.mean(allv):.2f} 秒 / 1 秒以内 {np.mean(np.array(allv) <= 1.0):.0%} / 2 秒以内 {np.mean(np.array(allv) <= 2.0):.0%} / 最大 {max(allv):.1f} 秒")
