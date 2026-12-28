"""歌声の文字（モーラ）の始まりの時刻。
Whisper small（faster-whisper・int8・CPU 2 つ）で歌声のある所の歌詞を聞き取り、かなに直して、MMS（torchaudio の MMS_FA）で 1 文字ずつ歌声に当てる。
（2026-12-19: 前の音の高さのまま次の文字が始まる所（しゃくりの前）をバーの頭にするため。歌詞の入力は使わない）"""
import re
import numpy as np

_W = {}


def _models():
    if not _W:
        import torch, torchaudio, pykakasi
        from faster_whisper import WhisperModel
        # 聞き取り（Whisper）と合わせ（MMS）は順に動かす（同時に動かすと CPU を取り合って速くならなかった）
        import os
        # torch の数は分離（demucs）とも共通なので、ここでは変えず、合わせ（_emissions）の間だけ変えて戻す
        n = max(1, int(os.environ.get("SYL_THREADS", 0)) or min(4, os.cpu_count() or 2))
        b = torchaudio.pipelines.MMS_FA
        _W.update(w=WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=n),
                  mms=b.get_model(with_star=True).eval(), tok=b.get_tokenizer(), al=b.get_aligner(), kks=pykakasi.kakasi(), n=n)
    return _W


def _segments(y):
    """歌声のある所（歌声の大きさが曲の最大から 35dB 以内、0.5 秒より短いすき間はつなぎ、前後 0.2 秒足す）"""
    h = 320; r = np.sqrt(np.convolve(y ** 2, np.ones(h) / h, "same")[::h] + 1e-12); db = 20 * np.log10(r); on = db > db.max() - 35
    segs = []; i = 0
    while i < len(on):
        if on[i]:
            j = i
            while j < len(on) and on[j]: j += 1
            a, b = max(0, i * h / 16000 - 0.2), min(len(y) / 16000, j * h / 16000 + 0.2)
            if segs and a - segs[-1][1] < 0.5: segs[-1][1] = b
            else: segs.append([a, b])
            i = j
        else:
            i += 1
    return segs


SM = "ゃゅょぁぃぅぇぉゎ"


def _emissions(y, wins, box):
    """MMS の文字ごとの確率（Whisper の聞き取りの後に、範囲ごとに計算する）"""
    import torch
    W = _models(); out = []
    old = torch.get_num_threads(); torch.set_num_threads(W["n"])
    try:
        with torch.inference_mode():
            for a, b in wins:
                x = y[int(a * 16000):int(b * 16000)]
                e, _ = W["mms"](torch.from_numpy(x)[None]); out.append(e[0])
    finally:
        torch.set_num_threads(old)
    box["em"] = out


def transcribe(v16):
    """歌声のある所すべての歌詞の聞き取り（Whisper）。[(始まり, 終わり, 文), ...]。範囲が決まる前に裏で始められる"""
    W = _models(); y = np.asarray(v16, np.float32)
    # 歌詞の聞き取りは歌声のある所すべてで行い、文の区切りは聞き取りの区切りを使う
    # （2026-12-19: 範囲の外側の声の切れ目から聞き取る形は、切れ目が息つぎでなく「し」などの息の音の所になることがあり、
    #  落花流水 0:22 で歌の途中から聞き取って歌詞を取り違え、後ろの文字がずれた）。
    # 同じ言葉を作り続けた時に温度を上げてやり直す設定は切る（fb で 105 秒 → 30 秒。文字の始まりの一致は同じ）。
    # 代わりに同じ 3 つの並びを繰り返させない（2026-12-20: 切っただけだと fb で「ラララ…」を 30 秒ずつ作り、
    #  保存済みの曲で作り直す時に 1:27「We are 何度も歌い」が飲まれて、そこの文字の始まりが 0.04〜0.06 秒おきに詰まった）
    segs = _segments(y)
    if not segs:
        return []
    opt = dict(language="ja", beam_size=1, condition_on_previous_text=False, vad_filter=False, temperature=0.0)
    ss = [(s.start, s.end, s.text) for s in W["w"].transcribe(
        y, clip_timestamps=[round(x, 2) for a, b in segs for x in (a, b)], **opt)[0] if s.text.strip()]
    # 同じ言葉を作り続けた文（圧縮すると 1/2.4 より小さくなる文）だけ、同じ 3 つの並びを繰り返させない設定で聞き取り直す
    # （全部をこの設定で聞き取ると、繰り返しのない所の文まで変わり、落花流水 2:03 の「泣いたくなる」が「はいたくがある」になって
    #  「る」の前に余分な文字が入った）
    import zlib
    out = []
    for a, b, tx in ss:
        bt = tx.encode()
        if len(bt) > 30 and len(zlib.compress(bt)) * 2.4 < len(bt):
            out += [(s.start, s.end, s.text) for s in W["w"].transcribe(
                y, clip_timestamps=[round(a, 2), round(b, 2)], no_repeat_ngram_size=3, **opt)[0] if s.text.strip()]
        else:
            out.append((a, b, tx))
    return out


class Onset(float):
    """文字の始まりの時刻。vowel: 子音がなく、前の文字の母音から続く文字（始まりの当て込みが不確か）"""
    vowel = False


def onsets(v16, wins=None, ss=None):
    import torch
    """文字の始まりの時刻。wins: 当てる範囲 [(始まり, 終わり), ...]（秒）。ss: transcribe の結果（なければここで聞き取る）。
    文字の当て込み（MMS、時間の大半）は、範囲に重なる文だけで行う"""
    W = _models(); y = np.asarray(v16, np.float32); L = len(y) / 16000
    if ss is None:
        ss = transcribe(y)
    # 範囲を指定された時は、範囲に重なる文だけを当てる（文の時刻は少しずれるので前後 0.5 秒足す）。
    # 単語ごとの時刻で絞る形も試したが、文字の始まりの一致が 126 か所中 92 → 88 に下がった
    units = [(a, b, tx) for a, b, tx in ss
             if wins is None or any(a < e + 0.5 and b > st - 0.5 for st, e in wins)]
    groups = []
    for a, b, tx in units:
        a, b = max(0.0, a - 0.5), min(L, b + 0.5)
        if groups and a <= groups[-1][1]: groups[-1][1] = max(groups[-1][1], b); groups[-1][2].append(tx)
        else: groups.append([a, b, [tx]])
    box = {}
    _emissions(y, [(a, b) for a, b, _ in groups], box)
    out = []
    for (a, b, sl), em in zip(groups, box.get("em", [])):
        words = ["*"]
        for text in sl:
            # 英語の単語（Whisper が英字で書いたもの）は 1 単語を 1 つの文字の始まりとして当てる（2026-12-19: 捨てていて、英語の歌詞の頭が取れなかった）
            for tk in re.findall(r"[A-Za-z']+|[^A-Za-z']+", text):
                if re.match(r"[A-Za-z]", tk):
                    r = re.sub("[^a-z]", "", tk.lower())
                    if r: words.append(r)
                    continue
                hira = "".join(x["hira"] for x in W["kks"].convert(tk))
                mor = []
                for c in hira:
                    if c in SM and mor: mor[-1] += c
                    elif re.match(r"[ぁ-ゖ]", c): mor.append(c)
                for m in mor:
                    if m == "っ": continue
                    r = re.sub("[^a-z]", "", "".join(x["hepburn"] for x in W["kks"].convert(m)))
                    if r: words.append(r)
            words.append("*")
        if len(words) < 3 or len(words) > em.shape[0]:
            continue
        r = (b - a) / em.shape[0]
        try:
            spans = W["al"](em, W["tok"](words))
        except Exception:
            continue
        # 文字の始まりは、その文字の最初の音（子音）を当てた所。母音の位置は使わない（当て込みは文字ごとの一番強い瞬間を拾うので、
        # 母音の位置は大きくぶれる。2026-12-19: 「な」の母音を 2:04.62 に当てた。声が D に上がるのは 2:04.30）
        for k, (w, sp) in enumerate(zip(words, spans)):
            if w == "*": continue
            f = sp[0].start
            # 子音のない文字（い・う など）が母音の後にすぐ続く時は、当て込みが前の母音との境目をつかめずずれる
            # （2026-12-19: 落花流水 0:22「と言う」の「い」を 0.08 秒遅く当て、B の音が遅れた）。
            # 前の文字から当てた所までの間で、この文字の母音が前の母音より一番はっきり確からしい所（対数の差が 1 以上）を始まりにする
            # （0:22 の「い」は 0:23.55 で「お」より 3.4 強く、当て込みは 0:23.63 を選んでいた）
            pw = words[k - 1] if k else "*"
            if w[0] in "aiueo" and pw != "*" and pw[-1] in "aiueo" and pw[-1] != w[0]:
                pid, vid = W["tok"]([pw[-1]])[0][0], W["tok"]([w[0]])[0][0]
                # 探すのは当てた所の 0.16 秒前まで（前の文字が長く伸びている所で 0.5〜0.9 秒も動いたため）
                f0 = max(spans[k - 1][-1].start, f - 8)
                if f > f0 + 1:
                    dd = em[f0 + 1:f + 1, vid] - em[f0 + 1:f + 1, pid]
                    g = f0 + 1 + int(torch.argmax(dd))
                    if float(dd.max()) >= 1.0 and g < f:
                        f = g
                    else:
                        # 当てた所より手前にはっきりした境目がなければ、当てた所は母音が入れ替わり切った所で、実際の始まりより遅い。0.05 秒手前を始まりにする
                        # （2026-12-22: Fire Bird 1:27「We are」の「are」と「何度も歌い」の「う」が遅れて聞こえた）
                        # 当てた所そのものが一番はっきりしている時も同じ（切り出す幅で差が 1 をまたぎ、保存済みの曲の道だけ「are」が遅いままだった）
                        # ただし、手前で声が途切れて（10 dB 以上小さい）この文字から鳴り直す時は、声が鳴り直す所が始まりなので早めない
                        # （2026-12-22: 落花流水 0:53「言うの」の「い」は 0:55.62 に鳴り直すのに、0:55.59 に早めて G♭ が 1 刻み早くなった）
                        lv = lambda u: float(np.sqrt(np.mean(np.square(y[max(0, int((u - 0.0125) * 16000)):int((u + 0.0125) * 16000)])) + 1e-12))
                        tf = a + float(f * r)
                        if min(lv(tf - 0.05), lv(tf - 0.03)) > 0.316 * max(lv(tf + 0.02), lv(tf + 0.04)):
                            f = max(f - 0.05 / r, f0)
            t = Onset(a + float(f * r))
            t.vowel = w in ("a", "i", "u", "e", "o") and pw != "*" and pw[-1] in "aiueo"
            out.append(t)
    return sorted(out)
