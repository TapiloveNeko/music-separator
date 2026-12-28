"""RWC 研究用音楽データベース（ポピュラー音楽、日本語の 80 曲 RM-P001〜P080）の正解（AIST アノテーションの区切り）で、区切りの判定を確かめる。

正解: ~/.cache/music-verify/rwc_ann/rwc-annotations-archive-main/AIST_RWC-MDB-P-2001_CHORUS/RM-Pxxx.CHORUS.TXT
  （1 行 = 始まり 終わり（0.01 秒単位） "名前"。verse A/B/C・pre-chorus・chorus A/B・post-chorus・bridge・intro・ending）
分離: ~/.cache/music-verify/sep/rwcP001 など（prepare_rwc.py で作る。アプリと同じ分離）
利用条件: AIST アノテーションは研究目的のみ・配布しない。RWC の音源は CC BY-NC 4.0（Zenodo 10.5281/zenodo.17177919）。
  "This research utilized the AIST Annotation for the RWC Music Database (Popular Music)."

測るもの（歌の入っている区切りどうしの境目だけ。正解の名前の付け方が違っても比べられるように、境目の時刻で比べる）:
  - 境目の当たり: 正解の境目（歌の区切りの始まり）ごとに、判定の区切りの始まりのうち一番近いものとの差。±0.5 秒・±1 秒・±3 秒以内の割合
  - サビの始まり: 正解の chorus の始まりごとに、判定のサビ（出だしのサビ・サビ・ラスサビ）の始まりで一番近いものとの差
  - A・B の境目: 正解の verse A → verse B の境目ごとに、判定の Aメロ→Bメロ の境目で一番近いものとの差
使い方: SECDIR=<試す sections.py のフォルダ（省略でアプリのもの）> backend/venv/bin/python verify/rwc_eval.py [曲の番号 ...（省略で全部）]
"""
import glob
import os
import pickle
import re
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
ANN = os.path.expanduser("~/.cache/music-verify/rwc_ann/rwc-annotations-archive-main/AIST_RWC-MDB-P-2001_CHORUS")
SUNG = ("verse", "pre-chorus", "chorus", "post-chorus")   # 歌の入る区切り（bridge・intro・ending は歌がないことが多いので境目の正解に入れない）


def truth(num):
    out = []
    for ln in open(os.path.join(ANN, f"RM-P{num:03d}.CHORUS.TXT"), encoding="latin-1"):
        m = re.match(r"\s*(\d+)\s+(\d+)\s+\"([^\"]+)\"", ln)
        if m:
            out.append((int(m.group(1)) / 100.0, int(m.group(2)) / 100.0, m.group(3)))
    return out


def nearest(x, ys):
    return min((y - x for y in ys), key=abs) if ys else None


nums = [int(a) for a in sys.argv[1:]] or [n for n in range(1, 81) if os.path.exists(os.path.join(SEP, f"rwcP{n:03d}", "stems.npz"))]
all_b, all_s, all_ab = [], [], []
for n in nums:
    d = os.path.join(SEP, f"rwcP{n:03d}")
    M = pickle.load(open(os.path.join(d, "M.pkl"), "rb"))
    if os.path.exists(os.path.join(d, "beats.npz")):
        bz = np.load(os.path.join(d, "beats.npz"))
        M = dict(M, bt_beats=bz["beats"], bt_downbeats=bz["downbeats"])
    a1p = os.path.expanduser(f"~/.cache/music-verify/{os.environ.get('A1DIR', 'allin1')}/rwcP{n:03d}.json")
    if os.path.exists(a1p):   # All-In-One の区切り（あれば渡す）
        M = dict(M, a1_segments=[tuple(x) for x in __import__("json").load(open(a1p))["segments"]])
    z = np.load(os.path.join(d, "stems.npz"))
    secs = sections.estimate({k: z[k] for k in z.files}, M, KJ.judge(M))
    gt = truth(n)
    # 正解の境目: 歌の区切りの始まりで、前の区切りと名前が変わる所
    gb = [a for k, (a, b, nm) in enumerate(gt) if nm.startswith(SUNG) and (k == 0 or gt[k - 1][2] != nm)]
    gs = [a for k, (a, b, nm) in enumerate(gt) if nm.startswith("chorus") and (k == 0 or not gt[k - 1][2].startswith("chorus"))]
    gab = [a for k, (a, b, nm) in enumerate(gt) if nm == "verse B" and k > 0 and gt[k - 1][2] == "verse A"]
    pb = [o[0] for o in secs if o[2] not in ("イントロ", "間奏", "アウトロ")]
    ps = [o[0] for o in secs if "サビ" in o[2]]
    pab = [o[0] for k, o in enumerate(secs) if o[2] == "Bメロ" and k > 0 and secs[k - 1][2] == "Aメロ"]
    eb = [nearest(x, pb) for x in gb]
    es = [nearest(x, ps) for x in gs]
    eab = [nearest(x, pab) for x in gab]
    all_b += [e for e in eb if e is not None]
    all_s += [e if e is not None else 99.0 for e in es]
    all_ab += [e if e is not None else 99.0 for e in eab]
    fmt = lambda es_: " ".join(f"{e:+.1f}" if e is not None else "なし" for e in es_)
    print(f"P{n:03d} 境目 {fmt(eb)} | サビ {fmt(es)} | A→B {fmt(eab)}", flush=True)


def rate(es_):
    a = np.abs(np.array(es_)) if es_ else np.array([99.0])
    return f"{len(es_)} か所: ±0.5 秒 {np.mean(a <= 0.5):.0%} / ±1 秒 {np.mean(a <= 1):.0%} / ±3 秒 {np.mean(a <= 3):.0%} / 平均 {np.mean(np.minimum(a, 10)):.2f} 秒"


print("境目", rate(all_b))
print("サビの始まり", rate(all_s))
print("A→B の境目", rate(all_ab))
