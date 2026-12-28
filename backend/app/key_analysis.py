"""耳に近いキーの判定と、外れ音を流す範囲（曲生成アプリ music-generator の worker/keyjudge.py と同じ判定）

- judge_key(): 分離したトラックから、曲全体のキー（歌声の転調・外れ音を含む）を判定する。表記は「G♭ MINOR + G MINOR + F, B♭」。
- range_views(): 外れ音ごとに、流す範囲（外れ音の 3 秒前〜終わって 1 秒後）と、範囲を流すときのカラオケのバーのような図のデータを作る
  （歌詞の聞き取り・歌詞を入れる機能は 2026-12-15 ユーザーの指示で取り除いた）
kj/ の中身は music-generator/worker からの写し（直すときは両方そろえる）。Essentia の KeyExtractor は使わない
（ゴールデンタイムラバーの歌声だけを C マイナーと誤判定した。新しい判定は 8 曲でユーザーの耳と一致）。
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "kj"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # sections.py
import keyjudge  # noqa: E402


def _mono(t):
    a = t.cpu().numpy() if hasattr(t, "cpu") else np.asarray(t)
    return a.mean(0).astype(np.float32) if a.ndim == 2 else a.astype(np.float32)


def start_vocal_pitch(vocals, sr):
    """歌声だけの判定に使う歌声の高さ（RMVPE）の読み取りを、別の処理で始める（分離が終わったらすぐ呼ぶ。表示までの時間を延ばさないため）"""
    import librosa
    try:
        import vocal_pitch
        v16 = librosa.resample(_mono(vocals), orig_sr=sr, target_sr=16000)
        return vocal_pitch.start(v16, int(len(v16) / 16000 / keyjudge.HOP) + 1)
    except Exception as e:
        print("歌声の高さの読み取りを始められませんでした:", e, flush=True)
        return None


A1_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "a1venv", "bin", "python")


def start_allin1(sources, sr):
    """All-In-One（a1_run.py。別の環境 backend/a1venv で動かす）を別の処理で始める（分離が終わったらすぐ呼ぶ。ほかの判定と同時に進めて表示までの時間を延ばさない）。
    アプリが分離した音を渡すので、分離をやり直さない（1 モデル harmonix-fold0 で 3〜4 分の曲 10〜30 秒）。sources: {"vocals","bass","drums","other","guitar","piano": (チャンネル, 長さ)}"""
    import shutil
    import subprocess
    import tempfile
    import soundfile as sf
    if not os.path.exists(A1_PY):
        return None
    try:
        work = tempfile.mkdtemp(prefix="a1_")
        d = os.path.join(work, "demix", "htdemucs", "song")
        os.makedirs(d)
        arr = {k: (v.cpu().numpy() if hasattr(v, "cpu") else np.asarray(v)) for k, v in sources.items()}
        st = {"vocals": arr["vocals"], "bass": arr["bass"], "drums": arr["drums"],
              "other": sum(arr[k] for k in ("other", "guitar", "piano") if k in arr)}   # All-In-One は 4 つの音（other に残りを足す）
        for k, v in st.items():
            sf.write(os.path.join(d, k + ".wav"), np.asarray(v, dtype=np.float32).T, sr, subtype="PCM_16")
        sf.write(os.path.join(work, "song.wav"), np.asarray(sum(st.values()), dtype=np.float32).T, sr, subtype="PCM_16")
        pr = subprocess.Popen([A1_PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "a1_run.py"), work, "song"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return pr, work
    except Exception as e:
        print("All-In-One を始められませんでした:", e, flush=True)
        return None


def allin1_result(job, timeout=300):
    """start_allin1 の結果（[[始まり, 終わり, 名前], ...]）。取れなければ None（そのときは区切りの判定は All-In-One なしで、前と同じ動き）"""
    import shutil
    if not job:
        return None
    pr, work = job
    try:
        pr.wait(timeout=timeout)
        p = os.path.join(work, "a1.json")
        if pr.returncode == 0 and os.path.exists(p):
            return [tuple(x) for x in json.load(open(p))["segments"]]
        print("All-In-One が失敗:", (pr.stderr.read() or b"")[-500:].decode("utf-8", "replace"), flush=True)
    except Exception as e:
        print("All-In-One の結果を受け取れませんでした:", e, flush=True)
        pr.kill()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return None


def preload_syllables():
    """サーバーの起動時に、文字の始まりを読むモデル（syllables）を裏で読み込んでおく（曲ごとに読み込むと約 5 秒待った）"""
    import threading

    def _load():
        try:
            import syllables
            syllables._models()
        except Exception as e:
            print("文字の始まりを読むモデルを読み込めませんでした:", e, flush=True)
    threading.Thread(target=_load, daemon=True).start()


def start_lyrics(v16):
    """歌詞の聞き取り（syllables.transcribe）を裏で始める。範囲が決まる前に始められる（文字の当て込みは範囲が決まってから）"""
    import threading
    box = {}

    def _run():
        try:
            import syllables
            box["ss"] = syllables.transcribe(v16)
        except Exception as e:
            print("歌詞を聞き取れませんでした:", e, flush=True)
    th = threading.Thread(target=_run, daemon=True)
    th.start()
    return th, box


def onsets_of(M, places=None):
    """図のバーを出す範囲（外れ音の範囲、前後に余裕）の中だけの文字の始まり（syllables.onsets）"""
    if "ons" not in M:
        wins = None
        if places:
            wins = [(float(st) - BEFORE - 1.0, float(st) + float(d) + AFTER + 2.5) for st, d, pc, root in places]
        try:
            import syllables
            ss = None
            job = M.get("_lyrics")
            if job is not None:
                job[0].join(); ss = job[1].get("ss")
            M["ons"] = syllables.onsets(M["vocals16"], wins, ss=ss)
        except Exception as e:
            print("文字の始まりを読めませんでした:", e, flush=True); M["ons"] = []
    return M["ons"]


def judge_key(sources, sr, pitch_job=None, a1_job=None):
    """sources: {"vocals","bass","drums","other","guitar","piano": (チャンネル, 長さ) の配列}。(測定, 判定結果) を返す。
    pitch_job: start_vocal_pitch の戻り値（なければここで始める）"""
    import librosa
    rs = lambda a, r: librosa.resample(a, orig_sr=sr, target_sr=r)
    # 読み取りを始めた時に 16kHz にした歌声があれば使い回す（同じ変換を 2 回しない）
    v16 = pitch_job[3] if pitch_job is not None and len(pitch_job) > 3 else rs(_mono(sources["vocals"]), 16000)
    acc = sum(_mono(sources[k]) for k in ("other", "guitar", "piano") if k in sources)
    # 歌声だけの判定に使う歌声の高さ（RMVPE）は、今の判定の測定と同時に裏で読む（表示までの時間を延ばさないため）
    vp = {}
    th = pitch_job
    if th is None:
        try:
            import vocal_pitch
            th = vocal_pitch.start(v16, int(len(v16) / 16000 / keyjudge.HOP) + 1)
        except Exception as e:
            vp["err"] = e
    # 区切りに使う拍と小節の頭（beat_this）も、測定と同時に裏で読む（2026-12-18: 測定の後に読むと落花流水で約 30 秒待った）
    import threading
    s22 = {k: rs(_mono(v), 22050) for k, v in sources.items()}
    bd = {}

    def _beats():
        try:
            import sections
            bd["r"] = sections.downbeats(s22)
        except Exception as e:
            print("拍と小節の頭を裏で読めませんでした:", e, flush=True)
    bth = threading.Thread(target=_beats, daemon=True)
    bth.start()
    # 歌詞の聞き取り（図のバーの頭に使う文字の始まりのため）も、判定と同時に裏で始める
    lyr = start_lyrics(v16)
    M = keyjudge.measure(v16, rs(_mono(sources["bass"]), 16000), rs(acc, 22050))
    M["vocals16"] = v16
    M["_lyrics"] = lyr
    res = keyjudge.judge(M)
    # 曲の構成（Aメロ・Bメロ・サビ…）を推定して、区切りごとの長調・短調（例: Aメロだけ F マイナー）と、外れ音の場所の名前に使う（数秒）
    try:
        import sections
        a1 = allin1_result(a1_job)
        if a1:
            M["a1_segments"] = a1   # All-In-One の区切り（メロディの繰り返しと突き合わせて使う。sections.estimate）
        bth.join()
        if bd.get("r") is not None:
            M["bt_beats"], M["bt_downbeats"] = bd["r"]
        secs = sections.estimate(s22, M, res)
        res["sections"] = secs
        keyjudge.apply_sections(M, res, secs)
        use_vocal_judgement(M, res, secs, th, vp)
        # 転調・外れ音の所に曲の構成の名前（Aメロ・サビ・該当セクションなし など）は付けない。時刻だけ出す
        # （2026-12-14 ユーザー: セクションの判定は当てにならないので取り消す。区切りはキーの判定の中でだけ使う）
    except Exception as e:
        secs = None
        print("曲の構成を推定できませんでした:", e, flush=True)
        if not res.get("vocal_judged"):
            try:
                use_vocal_judgement(M, res, None, th, vp)
            except Exception as e2:
                print("歌声だけの判定に失敗:", e2, flush=True)
    return M, res


MELODY_DEBUG = None   # 同じメロディの所で決めた記録（確かめ用）
PHRASE_VERSION = 61   # 外れ音の範囲と図のデータの作り方の版（画面は、版の違うデータを持つ保存済みの曲で作り直す）
# 外れ音を流す範囲: 外れ音の 3 秒前〜外れ音が終わって 1 秒後（2026-12-15 ユーザー指定）。
# 息つぎ・フレーズでは切らない（息つぎは確実には見分けられなかった。落花流水の 1 番でユーザーに教わった息つぎ 18 か所で確かめた）
BEFORE, AFTER = 3.0, 1.0


def root_at(detail, t):
    """外れ音を比べたキー（歌声と楽器を合わせた判定）の、t 秒の音階の根音（長調の主音）。画面も同じ決め方（AudioPlayer の combinedRoot）"""
    c = detail.get("combined") or {}
    r = c.get("scale_root", detail.get("scale_root"))
    for m in c.get("modulations", []):
        if m["start"] <= t < m["end"] and m.get("scale_root") is not None:
            r = m["scale_root"]
    return r


def _clip_measure(seg16, TU):
    """歌声の一部（16kHz）から、外れ音の判定で音を読むのに使うもの（keyjudge.measure の歌声の部分と同じ測り方）"""
    import librosa
    f, vf, _ = librosa.pyin(seg16, fmin=80, fmax=800, sr=16000, frame_length=2048, hop_length=320)
    vm = np.where(vf, librosa.hz_to_midi(np.nan_to_num(f, nan=1.0)), np.nan) - TU
    LD = 20 * np.log10(librosa.feature.rms(y=seg16, hop_length=320, frame_length=640)[0] + 1e-9)
    ONS = [i * keyjudge.HOP for i in range(5, len(LD) - 5)
           if LD[i] == LD[i - 2:i + 3].min() and min(LD[i - 5:i].max(), LD[i + 1:i + 6].max()) - LD[i] >= 3.0]
    CQ = np.abs(librosa.cqt(seg16, sr=16000, hop_length=320, fmin=librosa.midi_to_hz(36), n_bins=36 * 6, bins_per_octave=36))
    FC = np.abs(librosa.cqt(seg16, sr=16000, hop_length=320, fmin=librosa.midi_to_hz(36), n_bins=120 * 6, bins_per_octave=120))
    return dict(vm=vm, LD=LD, ONS=ONS, CQ=CQ, FC=FC, TU=TU)


def _cut_outliers(notes, judged, raw):
    """外れ音と判定した所に、図の読みでは同じ音名の音がなく、隣の音の中に入っている時は、その時間を隣の音から切り出して 1 つの音にする。
    （2026-12-24 ユーザー: 荒野の炎 1:15 の E が、続く F のバーに入っていた。判定した外れ音は、必ず自分のバーを持つ）
    切った残りが 0.06 秒に足りない時は、外れ音に含める。残りの高さは、頭を文字の始まりへ動かす前の読み raw でそこにあった音
    （1:15 は D# → E → F と歌う。F の頭を文字の始まりへ早めた分が、E の前に F として残った）"""
    def was(a, b, q):
        c = [(min(b, s + d) - max(a, s), int(p)) for s, d, p in raw if min(b, s + d) - max(a, s) > 0]
        return max(c)[1] if c else q
    out = [(float(s), float(d), int(q)) for s, d, q in notes]
    for st, d, pc in judged:
        en = st + d
        ov = [n for n in out if n[0] < en and n[0] + n[1] > st]
        if d < 0.08 or not ov or any(n[2] % 12 == pc for n in ov):
            continue
        ref = max(ov, key=lambda n: min(n[0] + n[1], en) - max(n[0], st))[2]
        a, b, keep = st, en, []
        for s, dd, q in ov:
            if s < st:
                if st - s >= 0.06: keep.append((s, st - s, was(s, st, q)))
                else: a = min(a, s)
            if s + dd > en:
                if s + dd - en >= 0.06: keep.append((en, s + dd - en, was(en, s + dd, q)))
                else: b = max(b, s + dd)
        out = sorted([n for n in out if n not in ov] + keep + [(a, b - a, pc + 12 * int(round((ref - pc) / 12)))])
    return out


def _place_view(notes_by_root, L, st, d, pc, root, judged=(), grid=None, join_grid=None, fine=None, ons=None, ear=None, raw=None):
    """外れ音（st 秒から d 秒、音名の番号 pc、キーの根音 root）の流す範囲と、範囲の中の歌の音のバー・外れ音の高さ。
    notes_by_root(root): 外れ音の判定と同じ読み方（keyjudge.ear_notes）で読んだ曲全体の歌の音 [(始まり, 長さ, MIDI の番号)]"""
    ra, rb = max(0.0, st - BEFORE), min(L, st + d + AFTER)
    # 範囲の終わりにかかっている歌の音は、最後まで入れる（2026-12-18: 「つぎに」の「に」が範囲の終わりで切れて出なかった）。
    # 長く伸ばす音で範囲が伸びすぎないよう、伸ばすのは 1.5 秒まで
    allnotes = _cut_outliers(notes_by_root(int(root)), judged, (raw or notes_by_root)(int(root)))
    for s_, dd, q in allnotes:
        if s_ < rb < s_ + dd:
            rb = min(L, s_ + dd, rb + 1.5)
    bars, midi = [], None
    over = []
    for s_, dd, q in allnotes:
        if s_ + dd <= ra or s_ >= rb:
            continue
        if s_ < st + d and s_ + dd > st:
            over.append((min(s_ + dd, st + d) - max(s_, st), int(q)))
        bars.append([round(float(s_), 2), round(float(dd), 2), int(q)])
    # 外れ音の高さ（オクターブ）: 外れ音の時刻に歌った同じ音名のバー。なければ重なる一番長いバーに近いオクターブ（画面は外れ音の時刻と長さで赤く描く）
    same = [q for w, q in over if q % 12 == pc]
    if same:
        midi = max(same, key=lambda q: sum(w for w, x in over if x == q))
    elif over:
        ref = max(over)[1]
        midi = pc + 12 * int(round((ref - pc) / 12))
    # 外れ音と重なる同じ高さのバーは、バーごと赤くする（2026-12-18: 判定の音の長さだけを赤くしていたため、
    # 同じ B♭ のバーの後ろだけが青く残った）。重なるバーがなければ、判定の音の時刻と長さで赤く描く
    red = [[b[0], b[1]] for b in bars if b[0] < st + d and b[0] + b[1] > st and b[2] == midi]
    bars = [b for b in bars if not (b[0] < st + d and b[0] + b[1] > st and b[2] == midi)]
    if not red and midi is not None:
        red = [[round(float(st), 2), round(float(d), 2)]]
    # キーにない音のバーは、外れ音と判定した所（この曲の外れ音の場所 judged と同じ音名で重なる）だけ赤で出す。
    # 判定していないキー外のバーは出さず、つながる前（なければ後）のバーに含める
    # （2026-12-18: 「つうぎに」の「ぎ」の頭の G が青いバーで出て、外れ音ではないのに外れ音に見えた。外れ音にしないなら出さない）
    scale = {(int(root) + i) % 12 for i in (0, 2, 4, 5, 7, 9, 11)}
    red = [[r[0], r[1], midi] for r in red]
    # 判定の結果（キーと外れ音）をもとに出す: 外れ音と判定していないキー外の音から、同じ文字のまま半音 1〜2 つ上のキーの中の音へ上がる所はしゃくり。
    # 届いた先の音のバーに含める（2026-12-22 ユーザー: 落花流水 3:13「みらいに」の「み」は A。G# はキーにない音なのに出ていた。
    # 一番近いキーの中の音に直すと G になり、これも違う）
    is_out = lambda b: any(q == b[2] % 12 and s2 < b[0] + b[1] and s2 + d2 > b[0] for s2, d2, q in judged)
    if ear is not None:
        for b in bars:
            hq = None if is_out(b) else ear.off_voice(b[0], b[1], b[2], scale, int(root))
            if hq is None and not is_out(b):
                hq = ear.other_voice(b[0], b[1], b[2], scale, int(root))
            if hq is not None: b[2] = hq
        for b in list(bars):
            f = None if is_out(b) else ear.head(b[0], b[1], b[2], scale, int(root))
            if f is not None:
                bars.append([b[0], round(f[0] - b[0], 2), f[1]]); b[1] = round(b[0] + b[1] - f[0], 2); b[0] = round(f[0], 2)
        for b in list(bars):
            f = None if is_out(b) or b[2] % 12 not in scale else ear.fall(b[0], b[1], b[2], scale, int(root))
            if f is None and not is_out(b) and b[2] % 12 in scale:
                f = ear.tail(b[0], b[1], b[2], scale, int(root))
            if f is not None:
                bars.append([f[0], round(b[0] + b[1] - f[0], 2), f[1]]); b[1] = round(f[0] - b[0], 2)
        bars = sorted(bars)
        for k, b in enumerate(bars):
            f = None if is_out(b) else ear.scoop_in(b, scale, int(root))
            if f is None: continue
            n_ = bars[k + 1] if k + 1 < len(bars) else None
            if n_ is not None and n_[0] < f[1]:
                if is_out(n_) or n_[0] + n_[1] - f[1] < 0.06: continue
                n_[1] = round(n_[0] + n_[1] - f[1], 2); n_[0] = round(f[1], 2)
            b[1] = round(f[1] - b[0], 2); b[2] = f[0]
        for k in range(len(bars) - 1, 0, -1):
            a_, b = bars[k - 1], bars[k]
            if is_out(a_) or is_out(b) or b[0] - (a_[0] + a_[1]) > 0.04 or (k + 1 < len(bars) and bars[k + 1][0] - (b[0] + b[1]) < 0.06): continue
            if ear.fade(a_, b, int(root)):
                a_[1] = round(b[0] + b[1] - a_[0], 2); del bars[k]
    bars = sorted(bars); k = 0
    is_out = lambda b: any(q == b[2] % 12 and s2 < b[0] + b[1] and s2 + d2 > b[0] for s2, d2, q in judged)
    while k + 1 < len(bars):
        b, c = bars[k], bars[k + 1]
        if (b[2] % 12 not in scale and not is_out(b) and c[2] % 12 in scale and 0 < c[2] - b[2] <= 2 and c[0] - (b[0] + b[1]) < 0.06
                and ons is not None and not any(abs(t - c[0]) <= 0.06 and not (getattr(t, "vowel", False) and b[1] < 0.15) for t in ons)):
            # 前の音の消えぎわは入れない: この音の頭のすぐ後（0.1 秒以内）に文字の始まりがあれば、そこから
            t0 = next((float(t) for t in ons if b[0] < t <= b[0] + 0.1), b[0])
            bars[k:k + 2] = [[t0, round(c[0] + c[1] - t0, 2), c[2]]]
            if k > 0 and t0 > b[0] and b[0] - (bars[k - 1][0] + bars[k - 1][1]) < 0.06:
                bars[k - 1][1] = round(t0 - bars[k - 1][0], 2)
            continue
        k += 1
    res, pending = [], None
    sb = sorted(bars)
    for i, b in enumerate(sb):
        # 同じ高さのバーに挟まれた短い揺れ（0.2 秒まで・2 半音以内）は、分けずに前のバーに含める
        wob = (ear is not None and 0 < i < len(sb) - 1 and res and res[-1][2] == sb[i + 1][2] and abs(b[2] - res[-1][2]) <= 2 and b[1] <= 0.2
               and b[0] - (res[-1][0] + res[-1][1]) < 0.06 and sb[i + 1][0] - (b[0] + b[1]) < 0.06)
        if not wob and fine is not None and b[2] % 12 not in scale and not any(q == b[2] % 12 and s2 < b[0] + b[1] and s2 + d2 > b[0] for s2, d2, q in judged):
            # 判定していないキー外の音でも、1 つの高さで歌っている文字は隣の音に含めず、歌声の高さに一番近いキーの中の音のバーにする
            # （2026-12-22: Fire Bird 4:09「だけど」の「け」は声が F と G♭ の間なのに、隣の G に含まれて全部 G に見えた）
            hq = ear.whole(b[0], b[1], b[2], scale, int(root)) if ear is not None else None
            if hq is None and ear is not None:
                hq = ear(b[0], b[1], scale, int(root))
            if hq is None:
                hq = fine(b[0], b[1], scale)
            if hq is not None and ear is not None and i + 1 < len(sb):
                # 声が 2 つのキーの音のほぼ真ん中（差が 0.5 半音まで）で、すぐ続く音がその片方なら、そちら（下から入って届くしゃくり。落花流水 3:25「いろど」の「い」）
                n_, md = sb[i + 1], ear.nearest(b[0], b[1], scale)[1]
                if md is not None and n_[2] % 12 in scale and n_[0] - (b[0] + b[1]) < 0.06 and hq < n_[2] <= hq + 2 and abs(md - n_[2]) <= min(1.0, abs(md - hq) + 0.5):
                    hq = n_[2]
            if hq is None and ear is not None and res and b[0] - (res[-1][0] + res[-1][1]) < 0.06:
                # 前のバーに含めると声から 1.6 半音より離れる所は含めず、声に一番近いキーの中の音
                nq, md = ear.nearest(b[0], b[1], scale)
                if nq is not None and abs(res[-1][2] - md) > 1.6: hq = nq
            if hq is not None:
                b = [b[0], b[1], hq]
        if b[2] % 12 in scale:
            if pending is not None and b[0] - pending < 0.4:
                b = [pending, round(b[0] + b[1] - pending, 2), b[2]]
            pending = None
            res.append(list(b))
        elif any(q == b[2] % 12 and s2 < b[0] + b[1] and s2 + d2 > b[0] for s2, d2, q in judged):
            red.append([b[0], b[1], b[2]])
            pending = None
        elif res and b[0] - (res[-1][0] + res[-1][1]) < 0.06:
            res[-1][1] = round(b[0] + b[1] - res[-1][0], 2)
        elif pending is None:
            pending = b[0]
    if ear is not None:
        # 0.3 秒までのバーと、すぐ続く半音 1〜2 つ上のバーを、判定が上の方の 1 つの音として聞いている所は、子音や声の揺れで下がっただけなので上の音にする
        # （2026-12-22 ユーザー: Fire Bird 4:39「いきたいんだぜ」の「だ」「ぜ」は F。「だ」の途中で 0.1 秒だけ E♭ に下がる所をバーにしていた）
        for b, c in zip(res, res[1:]):
            if b[1] <= 0.3 and 1 <= c[2] - b[2] <= 2 and c[0] - (b[0] + b[1]) < 0.06 and ear.same_held(b[0], b[0] + b[1], c[0] + min(c[1], 0.3), b[2], c[2], int(root)):
                b[2] = c[2]
    bars = res
    red = sorted(red)
    bars, red = _tidy(bars, red, grid, join_grid=join_grid)
    return dict(range=[round(ra, 2), round(rb, 2)], bars=bars, midi=midi, red=red)


def eighth_grid(beats, fill=True):
    """拍の時刻（beat_this）から、1 拍を 2 つに分けた刻み（4 拍子で 1 小節を 8 等分）。拍が足りなければ None"""
    if beats is None or len(beats) < 4:
        return None
    b = np.asarray(beats, float)
    sp = float(np.median(np.diff(b)))
    # 拍を 1 つおきにしか読めていない所（間隔が曲のほかの所のちょうど 2 倍で続く所）は、間の拍を補う。補わないと刻みがそこだけ倍の粗さになる
    # （2026-12-22: Fire Bird 3:58 より後は 0.8 秒おき、ほかは 0.4 秒おきで、4:09「だけど」の「け」4:11.49 が 4:11.60 に置かれて遅れた）
    dv = np.diff(b)
    lm = np.array([np.median(dv[max(0, i - 4):i + 5]) for i in range(len(dv))])
    k = (np.abs(lm / (2 * sp) - 1) < 0.03) & (np.abs(dv / (2 * sp) - 1) < 0.1)
    if fill:
        b = np.sort(np.r_[b, (b[:-1] + b[1:])[k] / 2])
    # 曲の頭・終わりの拍のない所も、同じ間隔で延ばす
    b = np.r_[b[0] - sp * np.arange(40, 0, -1), b, b[-1] + sp * np.arange(1, 41)]
    return np.sort(np.r_[b, (b[:-1] + b[1:]) / 2])


def _tidy(bars, red, grid, hits=None, join_grid=None):
    """図のバーをそろえる（2026-12-18 ユーザー指定）。
    - 同じ高さで続くバーは 1 本にする（1 文字が何本にも切れる・続く文字が 1 本になる、の食い違いをなくす）。外れ音（赤）とつながる同じ高さのバーは赤に含める
    - バーの頭と終わりを、1 小節を 8 等分した刻み（1 拍を 2 つ）に合わせる。測った始まりが 8 等分の点の間（点より刻みの半分の点に近い）にあるときは、16 等分の点（刻みの半分）に置く。
      測った始まりから一番近い点に置き、それより遠い点に寄せない（2026-12-18 ユーザー指定。前は 8 等分の点に寄せていて、間にある音が 0.1 秒ほどずれて聞こえた）
    - hits にリストを渡すと、同じ高さで 1 本にまとめたバーの中で、声が言い直した所（読んだ音が分かれていた所）の時刻を入れる。
      図は 1 本のまま、重ねて鳴らす音はそこで鳴らし直す（2026-12-18: 同じ高さで言い直す所で、歌は鳴り直すのに重ねた音が伸びたままで、ずれて聞こえた）"""
    allb = sorted([[b[0], b[1], b[2], 0] for b in bars] + [[r[0], r[1], r[2], 1] for r in red if len(r) > 2 and r[2] is not None])
    plain = [list(r) for r in red if not (len(r) > 2 and r[2] is not None)]
    m = []
    hit0 = []   # まとめた中で言い直した所（測った時刻）
    for b in allb:
        if m and m[-1][2] == b[2] and b[0] - (m[-1][0] + m[-1][1]) < 0.12:
            m[-1][1] = b[0] + b[1] - m[-1][0]
            m[-1][3] = max(m[-1][3], b[3])
            hit0.append(b[0])
        else:
            m.append(list(b))
    if grid is not None and m:
        def near(x, g):
            return float(g[int(np.argmin(np.abs(g - x)))])
        def place(fine, G=grid):
            half = np.sort(np.r_[G, (G[:-1] + G[1:]) / 2])
            # fine: 測った始まり・終わりから一番近い 16 等分の点に置く。fine でないときは前の版の置き方（8 等分の点に寄せ、ぶつかるときだけ刻みの半分）
            st = []
            for k, b in enumerate(m):
                x = near(b[0], half if fine else G)
                if st and x <= st[-1] + 1e-6:
                    x = near(b[0], half)
                    if x <= st[-1] + 1e-6:
                        x = float(half[int(np.searchsorted(half, st[-1] + 1e-6))])
                st.append(x)
            out = []
            for k, b in enumerate(m):
                e0 = b[0] + b[1]
                nxt = st[k + 1] if k + 1 < len(m) else None
                if nxt is not None and m[k + 1][0] - e0 < 0.12:
                    e = nxt
                else:
                    e = near(e0, half if fine else G)
                    if e <= st[k] + 1e-6:
                        e = near(e0, half)
                    if e <= st[k] + 1e-6:
                        e = float(half[int(np.searchsorted(half, st[k] + 1e-6))])
                    if nxt is not None:
                        e = min(e, nxt)
                out.append([round(st[k], 3), round(e - st[k], 3), b[2], b[3]])
            return out
        out = place(True)
        half = np.sort(np.r_[grid, (grid[:-1] + grid[1:]) / 2])
        # 同じ高さで続くバーを 1 本にするかは、前の版（8 等分の点に寄せた置き方）でつながったかで決める（1 本にする所を前と変えない）。
        # join_grid: 前の版の刻み（2026-12-19 に刻みのずらし量を図に使う音から測るよう直したが、1 本にする所は前の刻みで決める）
        old = place(False, grid if join_grid is None else join_grid)
        joined = [k for k in range(len(m) - 1) if m[k][2] == m[k + 1][2] and abs(old[k + 1][0] - (old[k][0] + old[k][1])) < 1e-6]
        js = set(joined)
        mm = []
        for k, b in enumerate(out):
            if mm and (k - 1) in js:
                mm[-1][1] = round(b[0] + b[1] - mm[-1][0], 3)
                mm[-1][3] = max(mm[-1][3], b[3])
                hit0.append(m[k][0])
            else:
                mm.append(list(b))
        m = mm
        hit0 = [near(h, half) for h in hit0]
    bars = [[b[0], b[1], b[2]] for b in m if not b[3]]
    red = sorted([[b[0], b[1], b[2]] for b in m if b[3]] + plain)
    if hits is not None:
        # まとめたバーの中（頭と終わりから 0.05 秒より内側）の言い直しだけ
        hits.extend(sorted({round(h, 3) for h in hit0 if any(b[0] + 0.05 < h < b[0] + b[1] - 0.05 for b in m)}))
    return bars, red


def _views(notes_of, L, places, M=None, beats=None):  # M: 歌声の読み（音の頭を声が聞こえ出す所へ遅らせる keyjudge.rise_starts に使う）。beats: 拍の時刻（図のバーを 8 分の刻みに合わせる）
    cache = {}
    cache2 = {}
    grid = eighth_grid(beats)
    grid0 = eighth_grid(beats, fill=False)   # 1 本につなぐかの判断だけに使う（拍を補う前の刻み。補った刻みで決めると、つながっていた G が 2 本に切れた）

    def notes_by_root(r):
        if r not in cache:
            cache[r] = notes_of(r)
        return cache[r]

    # 図のバー・重ねて鳴らす音に使う音（頭だけを声が聞こえ出す所へ。高さと刻みのずらし方は heard_notes のまま）
    def view_notes(r):
        if r not in cache2:
            cache2[r] = keyjudge.rise_starts(M, notes_by_root(r)) if M is not None and "LD" in M else notes_by_root(r)
            # 前の音の高さのまま次の文字が始まる所は、文字の始まりを頭にする（歌詞を聞き取って当てた文字の始まり。keyjudge.pre_onset_starts）
            if M is not None and M.get("vocals16") is not None:
                cache2[r] = keyjudge.pre_onset_starts(M, cache2[r], onsets_of(M, places), root=int(r))
        return cache2[r]
    # 歌の音の頭は、拍より少し早めに読める（15 曲で中央値 0〜0.02 秒早い）。曲全体の音の頭の、刻みからのずれの中央値だけ
    # 刻みをずらしてから合わせる（刻みの境目すれすれの音が、同じメロディの所で 1 つ前の刻みに入らないように）
    # 刻みのずらし量は、図に使う音（view_notes）の頭から測る（2026-12-19: 頭を声が聞こえ出す所へ遅らせる前の音から測っていて、
    # 刻みが 0.04 秒早くずれ、声が始まった直後の点にバーが置かれて「え」「だ」が遅れて聞こえた）
    join_grid = None
    if grid is not None and places:
        # 声が大きくなる所へ遅らせる前（keyjudge.rise_starts の swell=False）の頭から測る（遅らせた頭で測ると刻み全体がずれ、関係ないバーまで動いた）
        al = keyjudge.rise_starts(M, notes_by_root(int(places[0][3])), swell=False, brk=False) if M is not None and "LD" in M else view_notes(int(places[0][3]))
        off = [s_ - grid[int(np.argmin(np.abs(grid - s_)))] for s_, dd, q in al]
        # 前の版のずらし方（heard_notes の頭から測る）: 同じ高さのバーを 1 本にするかの判断だけに使う
        off0 = [s_ - grid[int(np.argmin(np.abs(grid - s_)))] for s_, dd, q in notes_by_root(int(places[0][3]))]
        if off0:
            join_grid = grid0 + float(np.median([s_ - grid0[int(np.argmin(np.abs(grid0 - s_)))] for s_, dd, q in notes_by_root(int(places[0][3]))]))
        if off:
            grid = grid + float(np.median(off))
    # この曲の外れ音の場所（判定した所）。外れ音の高さ（オクターブ）は問わず、音名で見る
    judged = [(float(st), float(d), int(pc)) for st, d, pc, root in places]
    fine = None
    if M is not None and "LD" in M:
        xs = keyjudge.heard_source(M); xs = xs - float(np.nanmedian(xs - np.round(xs)))
        def loud_pitch(s_, dd):
            # 短い文字・上がり下がりしながら歌う文字: この音がちょうど 1 つの文字（頭と終わりの両方に文字の始まりがある）なら、
            # その文字の中で声が大きく出ている所（一番大きい所から 6 dB 以内）の高さ
            # （2026-12-22: Fire Bird 4:09「だけど」の「だ」は 0.12 秒で、声が大きい 4:11.39〜4:11.43 は D のそば、その後「け」の F へ上がる）
            ons, v = M.get("ons"), M.get("vocals16")
            if not ons or v is None: return None
            o = np.asarray(ons, float); e_ = s_ + dd
            a = o[np.abs(o - s_) <= 0.04]; b = o[np.abs(o - e_) <= 0.04]
            if not len(a) or not len(b): return None
            t0, t1 = float(a[0]), float(b[-1])
            if t1 - t0 < 0.06 or np.any((o > t0 + 1e-6) & (o < t1 - 1e-6)): return None
            H = keyjudge.HOP; fr = np.arange(int(np.ceil(t0 / H)), int(t1 / H) + 1)
            lv = np.array([np.sqrt(np.mean(np.square(np.asarray(v[max(0, int((f * H - 0.0125) * 16000)):int((f * H + 0.0125) * 16000)], float))) + 1e-12) for f in fr])
            # 大きく出ている所の中で、±0.6 半音に収まって一番長く続く所（同じ長さなら声の大きい方）。立ち上がりの低い所は入れない
            xf, ok, best = xs[fr], lv >= lv.max() / 2, None
            for i in range(len(fr)):
                for j in range(i + 2, len(fr) + 1):
                    w = xf[i:j]
                    if not ok[i:j].all() or np.any(np.isnan(w)) or w.max() - w.min() > 1.2: break
                    if best is None or (j - i, lv[i:j].mean()) > best[0]: best = ((j - i, lv[i:j].mean()), float(np.median(w)))
            return None if best is None else best[1]
        def fine(s_, dd, scale):
            # 頭の 0.04 秒（子音・前の音の残り）は見ない。残りが 0.1 秒以上、±0.6 半音に収まる時だけ
            H = keyjudge.HOP
            seg = xs[int(s_ / H) + 2:int(round((s_ + dd) / H))]
            seg = seg[~np.isnan(seg)]
            m = None
            if len(seg) >= 5:
                lo, hi = np.percentile(seg, [10, 90])
                if hi - lo <= 1.2: m = float(np.median(seg))
            if m is None:
                m = loud_pitch(s_, dd)
            if m is None: return None
            c = [q for q in range(int(m) - 3, int(m) + 4) if q % 12 in scale]
            return min(c, key=lambda q: abs(q - m)) if c else None
    ear = None
    if M is not None and "LD" in M:
        cache3 = {}
        def ear(s_, dd, scale, r, strict=True):
            # 判定が読んだ音（外れ音の判定に使う音）がこの音の 6 割以上を占め、キーの中の音で、歌声の高さから 1.2 半音以内なら、その音
            # （2026-12-22 ユーザー: バーは判定の結果をもとに出す。Fire Bird 1:45「だきしめあい」の「い」は B に読めて前の D に含まれていたが、声は B♭ のそば）
            if r not in cache3:
                cache3[r] = keyjudge.ear_notes(M, r)
            w = {}
            for a, d_, q in cache3[r]:
                o = min(s_ + dd, a + d_) - max(s_, a)
                if o > 0: w[int(q)] = w.get(int(q), 0) + o
            if not w: return None
            q = max(w, key=w.get)
            seg = xs[int(s_ / keyjudge.HOP) + 2:int(round((s_ + dd) / keyjudge.HOP))]; seg = seg[~np.isnan(seg)]
            if w[q] < 0.6 * dd or q % 12 not in scale or len(seg) < 3: return None
            md = float(np.median(seg)); near = min(abs(k - md) for k in range(int(md) - 3, int(md) + 4) if k % 12 in scale)
            # 声にもっと近い（0.4 半音より差がある）キーの中の音が別にある時は使わない
            if abs(md - q) <= 1.2 and (not strict or abs(md - q) <= near + 0.4): return q
            # 2 人の声が重なる所: 画面用の読みがキーにない高さの声を拾い、判定が読んだ別の声が揺れずに続いている（7 割以上が ±0.6 半音）時は、判定の音
            vs = np.asarray(M["vm"], float)[int(s_ / keyjudge.HOP) + 2:int(round((s_ + dd) / keyjudge.HOP))]
            return q if len(vs) >= 8 and np.mean(np.abs(vs - q) <= 0.6) >= 0.7 else None
        def off_voice(s_, dd, p, scale, r):
            # 声がこのバーの高さ（±0.7 半音）にほとんどいない（3 割 5 分未満）のに、判定が読んだキーの中の音には4 割以上いる時は、判定の音
            seg = xs[int(s_ / keyjudge.HOP) + 2:int(round((s_ + dd) / keyjudge.HOP))]; seg = seg[~np.isnan(seg)]
            if dd < 0.2 or len(seg) < 4 or np.mean(np.abs(seg - p) <= 0.7) >= 0.35: return None
            q = ear(s_, dd, scale, r, strict=False)
            return q if q is not None and q != p and np.mean(np.abs(seg - q) <= 0.7) >= 0.4 else None
        FC, TU_ = M.get("FC"), float(M.get("TU", 0.0))
        def strongest(t):
            # その時刻に一番強く鳴っている声の音名（基音と倍音 5 つ）
            best = (-1.0, None)
            for m in range(57, 82):
                v = 0.0
                for h in range(1, 6):
                    i = int(round((m + TU_ + 12 * np.log2(h) - 36) * 10))
                    if i - 3 < 0 or i + 4 > FC.shape[0]: break
                    v += FC[i - 3:i + 4, max(0, t - 1):t + 2].max() / h ** 0.5
                best = max(best, (v, m % 12))
            return best[1]
        def other_voice(s_, dd, p, scale, r):
            # 2 人の声が重なる所: 画面用の読みと判定の読みが別の声を拾っている（2 半音以上違う）時は、強く鳴っている方。
            # 判定の音が 6 割以上重なり、その音名が 8 割以上の時刻で一番強ければ、判定の音（オクターブは画面用の読みに近い方）
            if FC is None or dd < 0.2: return None
            ear(s_, dd, scale, r); w = {}
            for a, d_, q in cache3[r]:
                o = min(s_ + dd, a + d_) - max(s_, a)
                if o > 0: w[int(q)] = w.get(int(q), 0) + o
            if not w: return None
            q = max(w, key=w.get)
            if w[q] < 0.6 * dd or q % 12 not in scale or abs((q - p + 6) % 12 - 6) < 2: return None
            fr = [strongest(t) for t in range(int(round(s_ / keyjudge.HOP)), min(FC.shape[1], int(round((s_ + dd) / keyjudge.HOP))))]
            if fr and np.mean([k == q % 12 for k in fr]) >= 0.8 or same_melody(s_, dd, p, q): return p + (q - p + 6) % 12 - 6
            return None
        def same_melody(s_, dd, p, q):
            # 2 つの読みが p と q に分かれ、強さでも決まらない時: 曲の中の同じメロディの所（この音を除いた前 1.5 秒〜後 3 秒の歌が、
            # 平均 0.9 半音以内で同じ）で歌っている音に合わせる。2 か所以上あり、その全部で、2 つの読みがどちらも p より q に近い時だけ q
            # （2026-12-24 ユーザーの正解: Opera of the wasteland 3:44「しきは」の「き」は C#。別の声の A を拾っていたが、同じメロディの 5 か所は全部 C#）
            H = keyjudge.HOP; vs = np.asarray(M["vm"], float); n = min(len(vs), len(xs)); vs = vs[:n]; x_ = xs[:n]
            a, k0, k1, b = (int(round(t / H)) for t in (s_ - 1.5, s_, s_ + dd, s_ + dd + 3.0))
            if a < 0 or b > n: return False
            tm = [np.where((np.arange(a, b) >= k0 - 2) & (np.arange(a, b) < k1 + 2), np.nan, v[a:b]) for v in (vs, x_)]
            cs = []
            for i in range(0, n - (b - a), 2):
                if abs(i - a) < b - a: continue
                best = 9.0
                for t_, v in zip(tm, (vs, x_)):
                    e = np.abs((t_ - v[i:i + b - a] + 6) % 12 - 6); ok = ~np.isnan(e)
                    if ok.sum() > 0.5 * (b - a): best = min(best, float(np.minimum(e[ok], 3).mean()))
                if best <= 0.9: cs.append((best, i))
            got = []
            for c, i in sorted(cs):
                if all(abs(i - g) > (b - a) // 2 for g in got): got.append(i)
            def closer(v):
                v = v[~np.isnan(v)]; f = lambda m: np.median(np.abs((v - m + 6) % 12 - 6))
                return len(v) >= 4 and f(q) < 1.0 and f(q) + 0.5 < f(p)
            ok = [all(closer(v[i + k0 - a + 2:i + k1 - a]) for v in (vs, x_)) for i in got]
            if MELODY_DEBUG is not None: MELODY_DEBUG.append((round(s_, 2), round(dd, 2), p, q, [(round((i + k0 - a) * H, 2), o) for i, o in zip(got, ok)]))
            return len(ok) >= 2 and all(ok)
        def nearest(s_, dd, scale):
            seg = xs[int(s_ / keyjudge.HOP) + 2:int(round((s_ + dd) / keyjudge.HOP))]; seg = seg[~np.isnan(seg)]
            if len(seg) < 4: return None, None
            m = float(np.median(seg)); return min((q for q in range(int(m) - 3, int(m) + 4) if q % 12 in scale), key=lambda q: abs(q - m)), m
        def whole(s_, dd, p, scale, r):
            # 文字の始まりで切る前の聞き取りで、この音の全部が後ろへ続くキーの中の 1 つの音（半音 1 つ違い）だった所は、その音。
            # 切った後の短い一部だけを読み直すと、途中で一度下がった所の高さになる（2026-12-22 Fire Bird 0:13「た」は D → C → D と歌い、答えは D）
            for a, d_, q in notes_by_root(r):
                if a <= s_ + 0.06 and a + d_ > s_ + dd + 0.1 and q % 12 in scale and abs(q - p) == 1: return int(q)
            return None
        def head(s_, dd, p, scale, r):
            # バーの頭で、判定が 3 半音以上離れた別のキーの音を 0.1 秒以上の 1 つの音として聞いていて、2 つの読みがどちらもその高さ（±0.6 半音）に
            # 0.06 秒以上続けている時は、そこは別の音。分ける時刻とその音を返す
            # （2026-12-24: FIRE BIRD 4:31 は E♭ → D → A と歌うのに、D が A のバーに含まれていた。同じメロディの 1:30 には D がある）
            ear(s_, dd, scale, r); H = keyjudge.HOP; vs = np.asarray(M["vm"], float)
            for a, d_, q in cache3[r]:
                e = a + d_
                if abs(a - s_) > 0.06 or d_ < 0.1 or e > s_ + dd - 0.08 or q % 12 not in scale or abs(q - p) < 3: continue
                i0, i1 = int(round(a / H)), int(round(e / H)); ok = True
                for v in (vs, xs):
                    run = best = 0
                    for x in v[i0:i1]:
                        run = run + 1 if abs(x - q) <= 0.6 else 0; best = max(best, run)
                    ok = ok and best >= 3
                if ok: return float(e), int(q)
            return None
        def fall(s_, dd, p, scale, r):
            # 1 本にまとめた音の後ろが、判定では半音 1〜2 つ下の別のキーの音で、声もそこに 0.12 秒以上いる時は、そこで分ける。分ける時刻と音を返す
            ear(s_, dd, scale, r)
            for a, d_, q in cache3[r]:
                e = s_ + dd
                if a < s_ + 0.1 or e - a < 0.12 or abs(a + d_ - e) > 0.06 or q % 12 not in scale or not 1 <= p - q <= 2: continue
                sg = xs[int(round(a / keyjudge.HOP)):int(round(e / keyjudge.HOP))]; sg = sg[~np.isnan(sg)]
                if len(sg) >= 5 and np.mean(np.abs(sg - q) <= 0.6) >= 0.8: return float(a), int(q)
            return None
        def same_held(s_, e0, e_, p, q, r):
            # s_ から e_ までを、判定が q の 1 つの音として聞いている
            # 声が先に q（±0.7 半音）に 0.06 秒以上いて、その後に下がり、下の高さに止まっていない（同じ高さに続くのは 0.12 秒まで）時だけ
            sg = xs[int(round(s_ / keyjudge.HOP)):int(round(e0 / keyjudge.HOP))]; lowf = [k for k, v in enumerate(sg) if v < q - 1.2]
            if np.mean(np.abs(sg - p) <= 0.5) >= 0.5: return False   # 声の半分以上がこのバーの高さにいるなら、そのまま
            if not lowf or sum(abs(v - q) <= 0.7 for v in sg[:lowf[0]]) < 3 or len(lowf) * keyjudge.HOP > 0.12: return False
            return any(int(k) == q and a <= s_ + 0.1 and a + d_ >= e_ - 0.06 for a, d_, k in cache3[r])
        def tail(s_, dd, p, scale, r):
            # 音の終わりで、文字の始まりのそばから、半音 1〜2 つ下のキーの音に 0.08 秒以上ぴたりと止まる所は、別の文字の音（通り過ぎる所は止まらない）
            i0, i1 = int(round(s_ / keyjudge.HOP)), int(round((s_ + dd) / keyjudge.HOP)); best = None
            for i in range(i0 + 6, i1 - 2):
                j = i
                while j < min(len(xs), i1 + 2) and not np.isnan(xs[j]) and max(xs[i:j + 1]) - min(xs[i:j + 1]) <= 0.45: j += 1
                if j - i < 4 or j < i1 - 3: continue
                q = int(round(float(np.median(xs[i:j]))))
                if 1 <= p - q <= 2 and q % 12 in scale and abs(float(np.median(xs[i:j])) - q) <= 0.3 and any(abs(float(t) - i * keyjudge.HOP) <= 0.06 for t in ons_): return float(i * keyjudge.HOP), q
            return None
        def scoop_in(b, scale, r):
            # 文字の頭から低く入り、同じ文字のうちに判定が聞いた半音 1〜2 つ上の音に 0.08 秒以上止まる: しゃくり。届いた音と、次の文字の始まりを返す
            ear(b[0], b[1], scale, r)
            if not any(abs(float(t) - b[0]) <= 0.04 for t in ons_): return None
            t1 = min((float(t) for t in ons_ if t > b[0] + 0.06), default=None)
            if t1 is None or not b[1] < t1 - b[0] <= 0.5: return None
            for a, d_, q in cache3[r]:
                if a <= b[0] + 0.06 and a + d_ >= t1 - 0.06 and a + d_ <= t1 + 0.1 and q % 12 in scale and 1 <= q - b[2] <= 2:
                    sg = xs[int(round(b[0] / keyjudge.HOP)):int(round(t1 / keyjudge.HOP))]; n = 0; best = 0
                    for v in sg[len(sg) // 2:]:
                        n = n + 1 if abs(v - q) <= 0.6 else 0; best = max(best, n)
                    if best >= 4 and not any(v > q + 0.7 for v in sg): return int(q), t1
            return None
        def fade(p_, b, r):
            # 言い終わりに声が小さくなりながら下がるだけの所（判定は前の音のまま聞いている）は、前の音に含める
            i, j = int(round(b[0] / keyjudge.HOP)), int(round((b[0] + b[1]) / keyjudge.HOP)); sg = xs[i:j]; ok = sg[~np.isnan(sg)]
            if len(ok) < 5 or b[1] > 0.25 or not 1 <= p_[2] - b[2] <= 2: return False
            h = len(ok) // 2
            if np.median(ok[:h]) - np.median(ok[-h:]) < 1.0: return False
            ld = np.asarray(M["LD"], float)
            if ld[i:i + 3].mean() - ld[max(i, j - 3):j].mean() < 8: return False
            ear(b[0], b[1], {b[2] % 12}, r)
            return any(int(q) == p_[2] and a <= p_[0] + p_[1] - 0.04 and a + d_ >= b[0] + b[1] - 0.04 for a, d_, q in cache3[r])
        ons_ = [] if M.get("vocals16") is None else onsets_of(M, places)
        ear.head, ear.scoop_in, ear.fade, ear.other_voice, ear.off_voice, ear.nearest, ear.whole, ear.fall, ear.same_held, ear.tail = head, scoop_in, fade, other_voice, off_voice, nearest, whole, fall, same_held, tail
    return [_place_view(view_notes, L, st, d, pc, root, judged, grid, join_grid, fine, ons=None if M is None or M.get("vocals16") is None else onsets_of(M, places), ear=ear, raw=notes_by_root) for st, d, pc, root in places]


def range_views_from_M(M, places):
    """分離の直後: 外れ音の判定で読んだ歌声（M）そのものから作る（図のバーが判定の音と必ず同じになる）"""
    return _views(lambda r: keyjudge.heard_notes(M, r), M["dur"], places, M, M.get("bt_beats"))


def range_views(vocal_wav, bass_wav, places, other_wavs=()):
    """前に分離して保存した曲で、後から作るとき: 画面が保存している歌声・ベースの WAV の曲全体を、判定と同じ測り方で読み直して作る。
    範囲の前後だけを読むと pyin のつなぎ方が変わって判定と違う音になる（2026-12-15: 8 曲 22 か所のうち 10 か所で違った）ので、曲全体を読む。
    保存した WAV は 16bit で大きさをそろえてあるため、判定（分ける前の歌声）とわずかに読みが変わる曲がある（GATE Ⅱ で曲全体の 419 音のうち 18 音）"""
    import io as _io
    import librosa
    import soundfile as sf
    try:
        import fastviterbi
        fastviterbi.install()
    except Exception:
        pass
    x, sr = sf.read(_io.BytesIO(vocal_wav), dtype='float32', always_2d=True)
    bx, bsr = sf.read(_io.BytesIO(bass_wav), dtype='float32', always_2d=True)
    TU = float(librosa.estimate_tuning(y=librosa.resample(bx.mean(axis=1), orig_sr=bsr, target_sr=16000), sr=16000,
                                       n_fft=4096, resolution=0.01, bins_per_octave=12))
    v16 = librosa.resample(x.mean(axis=1), orig_sr=sr, target_sr=16000)
    Mw = _clip_measure(v16, TU)
    Mw["vocals16"] = v16
    Mw["_lyrics"] = start_lyrics(v16)
    # バーは歌声の高さを RMVPE で読む（pyin は大きな声でも読めない所がある）。読めなければ pyin だけで作る
    try:
        import vocal_pitch
        Mw["rm"] = vocal_pitch.track(v16, len(Mw["vm"]))
    except Exception as e:
        print("バーの歌声の高さ（RMVPE）を読めませんでした:", e, flush=True)
    # 図のバーを合わせる拍は、保存しているトラック全部（歌声・ベース・ドラムなど）を足した音から読む（分離の直後と同じ beat_this）
    beats = None
    try:
        import sections
        st = {"vocals": x.mean(axis=1), "bass": bx.mean(axis=1)}
        rate = {"vocals": sr, "bass": bsr}
        for i, w in enumerate(other_wavs):
            y, r_ = sf.read(_io.BytesIO(w), dtype='float32', always_2d=True)
            st[f"o{i}"] = y.mean(axis=1)
            rate[f"o{i}"] = r_
        st = {k: librosa.resample(v, orig_sr=rate[k], target_sr=22050) for k, v in st.items()}
        got = sections.downbeats(st)
        if got is not None:
            beats = got[0]
    except Exception as e:
        print("図の拍を読めませんでした（バーは刻みに合わせずに出します）:", e, flush=True)
    return _views(lambda r: keyjudge.heard_notes(Mw, r), len(x) / sr, places, Mw, beats)


def add_ranges(detail, M):
    """分離の直後に、画面に渡す key_detail の外れ音の場所へ、流す範囲（phrase）・図のデータ（view）・版（phrase_v）を付ける"""
    FL = keyjudge.FLAT
    pls = [(pl, FL.index(a["note"])) for a in detail.get("accidentals", []) for pl in a["places"]]
    if not pls:
        return
    got = range_views_from_M(M, [[pl["start"], pl["dur"], pc, root_at(detail, pl["start"])] for pl, pc in pls])
    for (pl, _), g in zip(pls, got):
        pl["phrase"] = g["range"]
        pl["phrase_v"] = PHRASE_VERSION
        pl["view"] = {k: v for k, v in g.items() if k != "range"}  # bars・midi・red・curve をすべて渡す


def use_vocal_judgement(M, res, secs, th, vp):
    """表示するキーと転調を、歌声だけの判定にする（ユーザー: スケール判定は基本的に歌声を表示する）。
    歌声と楽器を合わせた今の判定は res["combined"] に残す。外れ音は今までどおり（歌声から出していて、確かめた決まりのまま）"""
    if th is not None:
        try:
            import time as _t
            import vocal_pitch
            t0 = _t.time()
            vm_ = vocal_pitch.result(th)
            print(f"歌声の高さの読み取りを待った時間: {_t.time() - t0:.1f}秒", flush=True)
            if vm_ is not None:
                vp["vm"] = vm_
                M["rm"] = vm_   # 図のバー（keyjudge.heard_notes）にも使う
        except Exception as e:
            vp["err"] = e
    keyjudge.use_vocal_only(M, res, secs, vp.get("vm"), vp.get("err"))


def detail(res):
    # 画面に出す文にセクション名（区切りごとの長調・短調で付いた「Aメロ」なども）を入れない。時刻だけ（2026-12-14 ユーザー）
    res = dict(res, modulations=[{k: v for k, v in m.items() if k not in ("section", "section_none")} for m in res.get("modulations", [])])
    return json.loads(json.dumps(keyjudge.to_json(res)))
