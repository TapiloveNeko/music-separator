"""All-In-One（~/.cache/music-verify/allin1/rwcPxxx.json）の区切りを、rwc_eval.py と同じ測り方で RWC の正解と比べる（今の判定と比べるため）。
境目: All-In-One の区切りの始まり（start/end 以外）。サビ: chorus が始まる所（前が chorus でない所）。verse の中の A・B は出さないので測らない。
使い方: backend/venv/bin/python verify/rwc_eval_allin1.py
"""
import json
import os
import re

import numpy as np

ANN = os.path.expanduser("~/.cache/music-verify/rwc_ann/rwc-annotations-archive-main/AIST_RWC-MDB-P-2001_CHORUS")
A1 = os.path.expanduser("~/.cache/music-verify/allin1")
SUNG = ("verse", "pre-chorus", "chorus", "post-chorus")


def truth(num):
    out = []
    for ln in open(os.path.join(ANN, f"RM-P{num:03d}.CHORUS.TXT"), encoding="latin-1"):
        m = re.match(r"\s*(\d+)\s+(\d+)\s+\"([^\"]+)\"", ln)
        if m:
            out.append((int(m.group(1)) / 100.0, int(m.group(2)) / 100.0, m.group(3)))
    return out


def nearest(x, ys):
    return min((y - x for y in ys), key=abs) if ys else None


def rate(es_):
    a = np.abs(np.array(es_)) if es_ else np.array([99.0])
    return f"{len(es_)} か所: ±0.5 秒 {np.mean(a <= 0.5):.0%} / ±1 秒 {np.mean(a <= 1):.0%} / ±3 秒 {np.mean(a <= 3):.0%} / 平均 {np.mean(np.minimum(a, 10)):.2f} 秒"


all_b, all_s = [], []
for n in [int(x) for x in os.environ.get("NUMS", " ".join(map(str, range(1, 81)))).split()]:
    p = os.path.join(A1, f"rwcP{n:03d}.json")
    if not os.path.exists(p):
        continue
    d = json.load(open(p))
    seg = [s for s in d["segments"] if s[2] not in ("start", "end")]
    gt = truth(n)
    gb = [a for k, (a, b, nm) in enumerate(gt) if nm.startswith(SUNG) and (k == 0 or gt[k - 1][2] != nm)]
    gs = [a for k, (a, b, nm) in enumerate(gt) if nm.startswith("chorus") and (k == 0 or not gt[k - 1][2].startswith("chorus"))]
    pb = [s[0] for s in seg]
    ps = [s[0] for k, s in enumerate(seg) if s[2] == "chorus" and (k == 0 or seg[k - 1][2] != "chorus")]
    eb = [nearest(x, pb) for x in gb]
    es = [nearest(x, ps) for x in gs]
    all_b += [e for e in eb if e is not None]
    all_s += [e if e is not None else 99.0 for e in es]
print("曲数", len([1 for n in range(1, 81) if os.path.exists(os.path.join(A1, f"rwcP{n:03d}.json"))]))
print("境目", rate(all_b))
print("サビの始まり", rate(all_s))
