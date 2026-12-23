"""Scan a long stream / VOD (link or local file) and list the clip-worthy moments.

  python find_moments.py <url-or-file> --out projects/<slug> [--top 15] [--model small] [--lang en]

Downloads AUDIO ONLY for links (fast even for 3-hour VODs), transcribes it on the GPU, and scores every
moment on the signals that made the reference shorts go viral:
  * loudness jump  - a scream / laugh burst / crash well above the previous ~10 s
  * exclamations   - "what", "no way", "bro", "how", "wait", "oh my god", "what the f*ck" in a burst
  * laughter       - "haha", "[laughs]", "lmao"
  * question -> reaction - a question followed within a few seconds by a loud reaction
  * money          - "$500", "15,000", "dollars", "tip"
  * most replayed  - YouTube heatmap peaks (viewers already voted)
Writes <out>/moments.json and <out>/transcript.json (cached; re-runs are instant) and prints each candidate
with its transcript so you can judge it. The scores only rank; YOU decide what is a real moment.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import decode_pcm, load_json, probe, save_json, whisper_model  # noqa: E402

EXCLAIM = re.compile(r"^(what|whats|wait|how|no|nah|bro|bruh|yo|oh|ohh+|ah+|stop|huh|why|wow|damn|hell|"
                     r"crazy|insane|god|lord|f\*+|f\w*k\w*|sh\w*t|wtf|omg|ayo|sheesh|run|help|dude|bra)$", re.I)
SHOCK_PHRASE = re.compile(r"(what the|no way|oh my god|oh my lord|are you serious|you('re| are) lying|"
                          r"how did|what is (this|that)|hell no|get out|bro what|wait what|you('re| are) crazy)", re.I)
LAUGH = re.compile(r"(ha(ha)+|he(he)+|lmao|lol|\[?laugh|\(laugh|ahah)", re.I)
MONEY = re.compile(r"(\$\s?\d|\d[\d,]*\s?(k|grand|dollars?|bucks|racks)\b|\bmoney\b|\btip(ped|s)?\b|\bcash\b)", re.I)
HOP = 0.25


def ytdlp():
    exe = shutil.which("yt-dlp")
    return [exe] if exe else [sys.executable, "-m", "yt_dlp"]


def get_audio(src, out):
    """Local file -> itself. URL -> audio-only download (cached)."""
    if os.path.exists(src):
        return os.path.abspath(src), {"title": os.path.splitext(os.path.basename(src))[0]}
    for f in os.listdir(out):
        if f.startswith("audio."):
            meta = load_json(os.path.join(out, "meta.json")) if os.path.exists(os.path.join(out, "meta.json")) else {}
            return os.path.join(out, f), meta
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from fetch import meta as fetch_meta
    meta = fetch_meta(src)
    save_json(meta, os.path.join(out, "meta.json"))
    print(f"{meta.get('title')} | {meta.get('channel')} | {meta.get('duration')} s")
    r = subprocess.run(ytdlp() + ["-f", "ba/b", "-x", "--audio-format", "m4a", "-o", os.path.join(out, "audio.%(ext)s"),
                                  "--no-playlist", "-q", "--no-warnings", src])
    if r.returncode != 0:
        sys.exit("audio download failed: if it is login/age gated ask the user for the file")
    f = next(f for f in os.listdir(out) if f.startswith("audio."))
    return os.path.join(out, f), meta


def transcribe(path, out, model_name, lang):
    cache = os.path.join(out, "transcript.json")
    if os.path.exists(cache):
        return load_json(cache)
    model, dev = whisper_model(model_name)
    dur = probe(path)["duration"]
    print(f"transcribing {dur / 60:.1f} min on {dev} (GPU: ~1-2 min per hour; CPU: ~15 min per hour) ...")
    pcm = decode_pcm(path, 16000)
    segs, info = model.transcribe(pcm, word_timestamps=True, vad_filter=True, language=lang,
                                  condition_on_previous_text=False)
    segments, words = [], []
    last = 0
    for s in segs:
        segments.append({"s": round(s.start, 2), "e": round(s.end, 2), "text": s.text.strip()})
        for w in s.words or []:
            words.append({"s": round(w.start, 2), "e": round(w.end, 2), "w": w.word.strip()})
        if s.end - last > 600:
            print(f"  ... {s.end / 60:.0f} min")
            last = s.end
    res = {"source": path, "duration": dur, "language": info.language, "segments": segments, "words": words}
    save_json(res, cache)
    return res


def loudness(path):
    x = decode_pcm(path, 8000)
    n = int(8000 * HOP)
    k = len(x) // n
    return 20 * np.log10(np.sqrt((x[: k * n].reshape(k, n) ** 2).mean(1)) + 1e-9)


def window_text(segments, a, b):
    return [s for s in segments if s["e"] > a and s["s"] < b]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--model", default="small")
    ap.add_argument("--lang", default=None)
    ap.add_argument("--pre", type=float, default=22.0, help="seconds of setup kept before the peak")
    ap.add_argument("--post", type=float, default=8.0, help="seconds kept after the peak")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    audio, meta = get_audio(a.src, a.out)
    tr = transcribe(audio, a.out, a.model, a.lang)
    rms = loudness(audio)
    n = len(rms)
    dur = n * HOP
    words, segments = tr["words"], tr["segments"]

    # ---- per-bin signals ----
    jump = np.zeros(n)
    for i in range(n):
        base = rms[max(0, i - 40):max(1, i - 4)]
        if len(base) > 4:
            jump[i] = max(0.0, rms[i] - float(np.median(base)))
    exc, laugh, money, shock = (np.zeros(n) for _ in range(4))
    for w in words:
        i = min(n - 1, int(w["s"] / HOP))
        t = re.sub(r"[^\w*$',]", "", w["w"]).lower()
        if EXCLAIM.match(t):
            exc[i] += 1
        if LAUGH.search(w["w"]):
            laugh[i] += 1
        if MONEY.search(w["w"]):
            money[i] += 1
    for s in segments:
        if SHOCK_PHRASE.search(s["text"]):
            shock[min(n - 1, int(s["s"] / HOP))] += 1
    questions = [s for s in segments if s["text"].rstrip().endswith("?")]
    heat = np.zeros(n)
    for h in meta.get("most_replayed", []) or []:
        heat[int(h["start"] / HOP):int(h["end"] / HOP) + 1] = h["value"]

    def wsum(x, a_s, b_s, i):
        return float(x[max(0, i + int(a_s / HOP)):max(0, i + int(b_s / HOP))].sum())

    wcount = np.zeros(n)
    for w in words:
        wcount[min(n - 1, int(w["s"] / HOP))] += 1
    score = np.zeros(n)
    for i in range(n):
        j = float(jump[max(0, i - 2):i + 3].max())
        # a loud jump only counts fully when people are talking around it: applause, music and game
        # noise with no words are not reactions
        talk = min(1.0, wsum(wcount, -3, 4, i) / 8.0)
        score[i] = (min(j, 18) * 0.4 * (0.35 + 0.65 * talk) + wsum(exc, -2, 4, i) * 1.2
                    + wsum(shock, -3, 4, i) * 3.0 + wsum(laugh, -1, 6, i) * 2.0
                    + min(wsum(money, -8, 4, i), 3) * 1.5 + heat[i] * 8)
    # question -> loud reaction within 6 s
    for q in questions:
        i0, i1 = int(q["e"] / HOP), min(n, int((q["e"] + 6) / HOP))
        if i1 > i0 and jump[i0:i1].max() > 8:
            k = i0 + int(np.argmax(jump[i0:i1]))
            score[k] += 3.0

    # ---- pick non-overlapping peaks ----
    order = np.argsort(-score)
    picked = []
    min_gap = (a.pre + a.post) * 0.8
    for i in order:
        t = i * HOP
        if score[i] <= 2:
            break
        if all(abs(t - p["peak"]) > min_gap for p in picked):
            picked.append({"peak": round(t, 2), "score": round(float(score[i]), 1)})
        if len(picked) >= a.top:
            break

    out = []
    for p in sorted(picked, key=lambda p: p["peak"]):
        t = p["peak"]
        start, end = max(0.0, t - a.pre), min(dur, t + a.post)
        segs = window_text(segments, start, end)
        if segs:  # snap to sentence boundaries
            start = max(0.0, min(start, segs[0]["s"]) if segs[0]["s"] > start - 4 else segs[0]["s"])
            end = max(end, min(segs[-1]["e"], t + a.post + 4))
        txt = " ".join(s["text"] for s in segs)
        i = int(t / HOP)
        tags = []
        if wsum(shock, -3, 4, i) or wsum(exc, -2, 4, i) >= 3:
            tags.append("shock")
        if wsum(laugh, -1, 6, i):
            tags.append("laugh")
        if wsum(money, -8, 4, i):
            tags.append("money")
        if float(jump[max(0, i - 2):i + 3].max()) >= 12:
            tags.append("loud")
        if any(start <= q["e"] <= t for q in questions):
            tags.append("question")
        if heat[i] > 0:
            tags.append("most-replayed")
        out.append({"id": f"m{len(out) + 1:02d}", "start": round(start, 1), "end": round(end, 1), "peak": t,
                    "score": p["score"], "tags": tags,
                    "peak_db_jump": round(float(jump[max(0, i - 2):i + 3].max()), 1),
                    "text": txt[:900],
                    "lines": [f"[{s['s']:.1f}] {s['text']}" for s in segs][:40]})
    save_json({"source": a.src, "audio": audio, "duration": dur, "meta": meta, "moments": out},
              os.path.join(a.out, "moments.json"))

    def hms(x):
        return f"{int(x // 3600)}:{int(x % 3600 // 60):02d}:{x % 60:04.1f}"
    print(f"\n{len(out)} candidate moments in {dur / 60:.1f} min (sorted by time; score = how strongly the signals fire)")
    for m in out:
        print(f"\n== {m['id']}  {hms(m['start'])} - {hms(m['end'])}  peak {hms(m['peak'])}  score {m['score']}  "
              f"{','.join(m['tags'])}  (+{m['peak_db_jump']} dB)")
        for line in m["lines"]:
            print("   ", line[:160])
    print(f"\nsaved {os.path.join(a.out, 'moments.json')}")


if __name__ == "__main__":
    main()
