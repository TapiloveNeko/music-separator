"""All-In-One（allin1 1.1.0。Kim & Nam, WASPAA 2023。Harmonix Set 912 曲で学習）で、曲の区切り（intro/verse/chorus/bridge/inst/solo/break/outro）を出す。
アプリの環境とは別の環境（backend/a1venv。torch 2.1.0・NATTEN 0.15.1・madmom）で動かす（アプリの部品の版を変えないため）。

使い方: backend/a1venv/bin/python app/a1_run.py <作業フォルダ> <名前>
  作業フォルダに <名前>.wav（曲全体）と demix/htdemucs/<名前>/{bass,drums,other,vocals}.wav（アプリが分離した音）を置いておく。
  分離をやり直さずに解析し（アプリの分離を渡すので約 1 分短い）、<作業フォルダ>/a1.json に {"segments": [[始まり, 終わり, 名前], ...]} を書く。
学習した 8 つのモデルのうち 1 つ（harmonix-fold0）だけで動かす（2026-12-18: 8 つでは落花流水で約 111 秒待ち、
1 つで約 19 秒。15 曲でキー・転調・外れ音の判定が 8 つのときとすべて同じことを確かめた）。
区切りの判定（sections.estimate）では、メロディの繰り返しと突き合わせて使う（M["a1_segments"]）。
"""
import json
import os
import sys

import allin1

work, name = sys.argv[1], sys.argv[2]
r = allin1.analyze(os.path.join(work, name + ".wav"), model="harmonix-fold0", device="cpu", multiprocess=False,
                   keep_byproducts=True, demix_dir=os.path.join(work, "demix"), spec_dir=os.path.join(work, "spec"))
json.dump({"segments": [[float(s.start), float(s.end), s.label] for s in r.segments], "bpm": r.bpm},
          open(os.path.join(work, "a1.json"), "w"))
