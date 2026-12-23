"""Transcribe (word timestamps), measure loudness, and rank candidate moments.

  python analyze.py <video> --out <workdir> [--model small|medium] [--lang en]
  python analyze.py <video> --out <workdir> --sheet 12.0 40.0 [--every 0.5]   # contact sheet of a range

Writes <workdir>/analysis.json and prints a readable transcript plus the top moments.
"""
import argparse
import os
import re
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import decode_pcm, probe, save_json, whisper_model  # noqa: E402

HYPE = re.compile(r"\b(what|bro|nah|yo|oh|no|stop|wait|huh|hell|damn|chat|w|l|crazy|bruh|why|run|go|help|"
                  r"f\w*k|sh\w*t|aura|ain'?t|lying|cap|sheesh|ohh+|ahh+)\b", re.I)


def loudness(pcm, sr, hop=0.25):
    n = int(sr * hop)
    frames = len(pcm) // n
    if frames == 0:
        return np.zeros(0)
    x = pcm[: frames * n].reshape(frames, n)
    return 20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) + 1e-9)


def candidates(words, rms, dur, hop=0.25, lens=(12, 18, 25, 35)):
    if len(rms) == 0:
        return []
    med = float(np.median(rms))
    peaks = np.clip(rms - med, 0, None)
    out = []
    step = 2.0
    for L in lens:
        t = 0.0
        while t + L <= dur + 0.01:
            a, b = int(t / hop), int((t + L) / hop)
            seg = peaks[a:b]
            ws = [w for w in words if t <= w["s"] < t + L]
            hype = sum(1 for w in ws if HYPE.search(w["w"]))
            density = len(ws) / L
            first = min((w["s"] for w in ws), default=t + L) - t  # dead air before first word
            score = (seg.max() if len(seg) else 0) * 1.0 + (np.percentile(seg, 90) if len(seg) else 0) * 0.6 + hype * 0.8 \
                + min(density, 3.5) * 1.5 - first * 1.5 - abs(L - 20) * 0.08
            out.append({"start": round(t, 2), "end": round(t + L, 2), "score": round(float(score), 2),
                        "peak_db_over_median": round(float(seg.max()) if len(seg) else 0, 1),
                        "hype_words": hype, "text": " ".join(w["w"] for w in ws)[:220]})
            t += step
    out.sort(key=lambda c: -c["score"])
    picked = []
    for c in out:  # non-overlapping top list
        if all(c["end"] <= p["start"] or c["start"] >= p["end"] for p in picked):
            picked.append(c)
        if len(picked) >= 8:
            break
    return picked


def transcribe(path, model_name, lang):
    model, dev = whisper_model(model_name)
    print(f"transcribing on {dev} ...")
    pcm = decode_pcm(path, 16000)
    segs, info = model.transcribe(pcm, word_timestamps=True, vad_filter=True, language=lang,
                                  condition_on_previous_text=False)
    segments, words = [], []
    for s in segs:
        segments.append({"s": round(s.start, 2), "e": round(s.end, 2), "text": s.text.strip()})
        for w in s.words or []:
            words.append({"s": round(w.start, 2), "e": round(w.end, 2), "w": w.word.strip(),
                          "p": round(w.probability, 2)})
    return segments, words, info.language


def sheet(path, out, a, b, every):
    import cv2
    cap = cv2.VideoCapture(path)
    tiles = []
    t = a
    while t <= b:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if not ok:
            break
        h, w = fr.shape[:2]
        th = 300
        tw = int(w * th / h)
        im = cv2.resize(fr, (tw, th))
        cv2.putText(im, f"{t:.1f}", (6, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
        tiles.append(im)
        t += every
    if not tiles:
        sys.exit("no frames")
    cols = max(1, min(len(tiles), 1800 // tiles[0].shape[1]))
    rows = (len(tiles) + cols - 1) // cols
    th, tw = tiles[0].shape[:2]
    grid = np.zeros((rows * th, cols * tw, 3), np.uint8)
    for i, im in enumerate(tiles):
        grid[(i // cols) * th:(i // cols + 1) * th, (i % cols) * tw:(i % cols) * tw + im.shape[1]] = im[:, :tw]
    p = os.path.join(out, f"sheet_{a:.0f}_{b:.0f}.jpg")
    cv2.imwrite(p, grid, [cv2.IMWRITE_JPEG_QUALITY, 75])
    print(p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="small")
    ap.add_argument("--lang", default=None)
    ap.add_argument("--sheet", nargs=2, type=float)
    ap.add_argument("--every", type=float, default=1.0)
    ap.add_argument("--window", nargs=2, type=float,
                    help="re-transcribe only this source range and print word times (fixes misplaced words)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    if a.window:
        s0, s1 = a.window
        m, _ = whisper_model(a.model)
        segs, _ = m.transcribe(decode_pcm(a.video, 16000, start=s0, dur=s1 - s0), word_timestamps=True,
                               language=a.lang, condition_on_previous_text=False)
        for sg in segs:
            for w in sg.words or []:
                print(f"{s0 + w.start:8.2f} {s0 + w.end:8.2f}  {w.word.strip()}")
        return
    if a.sheet:
        sheet(a.video, a.out, a.sheet[0], a.sheet[1], a.every)
        return
    info = probe(a.video)
    print(f"source: {info['width']}x{info['height']} {info['duration']:.1f}s {info['fps']:.2f}fps")
    if info["duration"] > 3 * 3600:
        print("WARNING: very long source; consider re-fetching only a --section.")
    segments, words, lang = transcribe(a.video, a.model, a.lang)
    rms = loudness(decode_pcm(a.video, 8000), 8000)
    cands = candidates(words, rms, info["duration"])
    save_json({"video": os.path.abspath(a.video), "probe": info, "language": lang, "segments": segments,
               "words": words, "rms_db_0.25s": [round(float(x), 1) for x in rms],
               "rms_median": round(float(np.median(rms)), 1) if len(rms) else None,
               "candidates": cands}, os.path.join(a.out, "analysis.json"))
    print(f"\nlanguage={lang}  words={len(words)}\n--- transcript ---")
    for s in segments:
        print(f"[{s['s']:7.2f}-{s['e']:7.2f}] {s['text']}")
    print("\n--- top candidate moments (heuristic; read the transcript, don't trust blindly) ---")
    for c in cands:
        print(f"{c['start']:7.2f}-{c['end']:7.2f} score={c['score']:6.2f} peak+{c['peak_db_over_median']}dB "
              f"hype={c['hype_words']} | {c['text'][:120]}")
    if len(rms):
        med = np.median(rms)
        loud = [i * 0.25 for i in np.argsort(-rms)[:12]]
        print("\nloudest instants (s):", sorted(round(float(x), 2) for x in loud), f"(median {med:.1f} dB)")


if __name__ == "__main__":
    main()
