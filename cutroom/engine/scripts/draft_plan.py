"""Build a first-draft edit plan (plan.json) from analysis.json and the chosen source ranges.

  python draft_plan.py <workdir>/analysis.json --ranges 61.2-70.5,74.0-83.3 --out <workdir>/plan.json
        [--title "..."] [--tag "*TIPS $40*"] [--grade pop|night|warm|none|<file.cube>] [--no-wide-open]
        [--layout full|fit_blur|split] [--speed 1.0]

The draft is a starting point for reviewing caption colors, tags and punch-ins in Cutroom.
Caption/flash/sfx times in plan.json are OUTPUT-timeline seconds (after cuts and speed).
"""
import argparse
import os
import re
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_json, save_json  # noqa: E402
from dialogue import complete_ranges, cut_lines  # noqa: E402

CENSOR = {
    "fuck": "F*CK", "fucking": "F*CKING", "fucked": "F*CKED", "shit": "SH*T", "bitch": "B*TCH",
    "nigga": "N*GGA", "niggas": "N*GGAS", "ass": "@SS", "damn": "DAMN", "motherfucker": "M*THERF*CKER",
    "dick": "D*CK", "pussy": "P*SSY", "hoe": "H*E", "bullshit": "BULLSH*T", "goddamn": "GODDAMN",
}
FILLER = {"uh", "um", "the", "a", "an", "and", "to", "of", "is", "it", "in", "on", "i", "you", "that"}
MONEY = re.compile(r"(\$\d|\d+\s*(k|dollars?|bucks)\b|money|cash|tip|paid|rich)", re.I)
ACCENTS = ["yellow", "teal", "yellow", "pink"]


def clean(word):
    w = word.strip()
    core = re.sub(r"[^\w'$]", "", w).lower()
    if core in CENSOR:
        txt = CENSOR[core]
    elif re.fullmatch(r"f\*+", w.strip(".,!?").lower()):  # Whisper's own "f***"
        txt = "F*CK"
    else:
        txt = re.sub(r"[\"â€œâ€,.;:]", "", w).upper()
    end = "!" if w.endswith("!") else "?" if w.endswith("?") else ""
    txt = txt.rstrip("!?") + end
    return txt, core


def build_captions(words, rms, med):
    # accent threshold: roughly the loudest 25% of words in this clip (relative, not absolute dB)
    if len(rms) and words:
        lv = [float(np.max(rms[int(w["s"] / 0.25):max(int(w["s"] / 0.25) + 1, int(w["e"] / 0.25))]))
              for w in words if int(w["s"] / 0.25) < len(rms)]
        thr = float(np.percentile(lv, 75)) - med if lv else 9
    else:
        thr = 9
    caps = []
    i = 0
    accent_i = 0
    while i < len(words):
        w = words[i]
        txt, core = clean(w["w"])
        s, e = w["s"], w["e"]
        # merge a very short word with the next one ("WHAT YOU", "I DID")
        if i + 1 < len(words):
            n = words[i + 1]
            ntxt, _ = clean(n["w"])
            if (e - s) < 0.2 and len(txt) + len(ntxt) <= 9 and n["s"] - e < 0.12:
                txt, e = f"{txt} {ntxt}", n["e"]
                i += 1
        i += 1
        if not txt:
            continue
        loud = 0.0
        if len(rms):
            a, b = int(s / 0.25), max(int(s / 0.25) + 1, int(e / 0.25))
            loud = float(np.max(rms[a:b])) - med if b <= len(rms) else 0.0
        color = "white"
        if MONEY.search(txt):
            color = "green"
        elif core not in FILLER and len(txt) > 1 and (txt.endswith("!") or loud >= max(thr, 3) or core in CENSOR):
            color = ACCENTS[accent_i % len(ACCENTS)]
            accent_i += 1
        caps.append({"src_s": s, "src_e": e, "text": txt, "color": color})
    # each caption holds until the next one starts (no flicker gaps < 0.35s)
    for k, c in enumerate(caps):
        nxt = caps[k + 1]["src_s"] if k + 1 < len(caps) else c["src_e"] + 0.4
        c["src_e"] = nxt if nxt - c["src_e"] < 0.35 else c["src_e"] + 0.15
        c["src_e"] = max(c["src_e"], c["src_s"] + 0.12)
    return caps


def map_time(t, segs):
    """source time -> output time, or None if cut out."""
    out = 0.0
    for sg in segs:
        if sg["src_start"] <= t < sg["src_end"]:
            return out + (t - sg["src_start"]) / sg.get("speed", 1.0)
        out += (sg["src_end"] - sg["src_start"]) / sg.get("speed", 1.0)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("analysis")
    ap.add_argument("--ranges", required=True, help="src ranges a-b,c-d in seconds")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="")
    ap.add_argument("--tag", default="", help="opening action tag, e.g. '*TIPS $40*'")
    ap.add_argument("--hook", default="", help="top headline for the first 3 s, e.g. 'THEY ASKED THE GHOST ITS NAME'")
    ap.add_argument("--grade", default="pop")
    ap.add_argument("--layout", default="full")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--no-wide-open", action="store_true")
    ap.add_argument("--allow-cut-lines", action="store_true", help="keep the ranges exactly as given, even mid-sentence")
    a = ap.parse_args()

    an = load_json(a.analysis)
    rms = np.array(an.get("rms_db_0.25s", []))
    med = float(np.median(rms)) if len(rms) else -20.0
    landscape = an["probe"]["width"] > an["probe"]["height"]

    ranges = []
    for part in a.ranges.split(","):
        s, e = part.split("-")
        ranges.append((float(s), float(e)))
    # user rule: a line is never cut. Every range is moved out to whole sentences before anything else happens.
    if not a.allow_cut_lines:
        ranges, moved = complete_ranges(an["words"], ranges, an["probe"].get("duration"), rms, med)
        for m in moved:
            print(f"  dialogue: {m} (line finished)")
        for ln in cut_lines(an["words"], ranges):
            print(f"  ! still cut: {ln[:90]}")

    # loudest instant per range -> punch-in split
    segs = []
    for (s, e) in ranges:
        base = {"layout": a.layout, "zoom": 1.0, "cx": None, "cy": None, "speed": a.speed, "shake": False}
        pk = None
        if len(rms):
            a_i, b_i = int(s / 0.25), min(len(rms), int(e / 0.25))
            if b_i > a_i:
                pk_i = a_i + int(np.argmax(rms[a_i:b_i]))
                if rms[pk_i] - med > 4:
                    pk = pk_i * 0.25
        if pk and pk - s > 1.0 and e - pk > 1.2:
            segs.append(dict(base, src_start=s, src_end=round(pk - 0.1, 2)))
            segs.append(dict(base, src_start=round(pk - 0.1, 2), src_end=round(min(e, pk + 1.6), 2), zoom=1.3,
                             shake=True, note="punch-in on loudest moment"))
            if e - (pk + 1.6) > 0.3:
                segs.append(dict(base, src_start=round(pk + 1.6, 2), src_end=e))
        else:
            segs.append(dict(base, src_start=s, src_end=e))
    # wide opener (refs 01/05/12/13): hold the whole 16:9 frame ~2 s so the viewer reads who is where, then 9:16
    if landscape and not a.no_wide_open and a.layout == "full" and segs[0]["src_end"] - segs[0]["src_start"] > 3.5:
        first = segs[0]
        cut = round(first["src_start"] + 2.0, 2)
        segs.insert(0, dict(first, src_end=cut, layout="fit_blur", note="wide open, then punch in"))
        segs[1] = dict(first, src_start=cut)

    words = [w for w in an["words"] if any(s <= w["s"] < e for s, e in ranges)]
    caps = []
    for c in build_captions(words, rms, med):
        t = map_time(c["src_s"], segs)
        t2 = map_time(min(c["src_e"], c["src_s"] + 1.1), segs)
        if t is None:
            continue
        if t2 is None or t2 <= t:
            t2 = t + 0.4
        caps.append({"t": round(t, 2), "end": round(t2, 2), "text": c["text"], "color": c["color"]})
    # one caption on screen at a time: trim overlaps, drop slivers
    caps.sort(key=lambda c: c["t"])
    tidy = []
    for c in caps:
        if tidy and c["t"] < tidy[-1]["end"]:
            tidy[-1]["end"] = c["t"]
            if tidy[-1]["end"] - tidy[-1]["t"] < 0.08:
                tidy.pop()
        tidy.append(c)
    caps = tidy
    total = sum((s["src_end"] - s["src_start"]) / s.get("speed", 1.0) for s in segs)
    if a.tag:
        first_word = caps[0]["t"] if caps else 1.0
        caps = [c for c in caps if c["t"] >= 0.9]
        caps.insert(0, {"t": 0.0, "end": max(0.9, min(first_word, 1.6)), "text": a.tag, "color": "white"})

    flashes, sfx = [], []
    punch = [s for s in segs if s.get("zoom", 1) > 1.1]
    for p in punch:  # red = shock / climax (no SFX: the user adds sound effects manually)
        t = map_time(p["src_start"] + 0.001, segs)
        flashes.append({"t": round(t, 2), "color": "red", "dur": 0.35})
    # green = money / yes / win: first money word
    for c in caps:
        if c["color"] == "green":
            if all(abs(c["t"] - f["t"]) > 1.5 for f in flashes):
                flashes.append({"t": c["t"], "color": "green", "dur": 0.3})
            break
    # whip transition where the source jumps (different moment / place), hard jump cuts elsewhere
    for k in range(1, len(segs)):
        gap = segs[k]["src_start"] - segs[k - 1]["src_end"]
        if segs[k].get("layout") != segs[k - 1].get("layout"):
            segs[k]["transition"] = "cut"
        elif gap > 6:
            segs[k]["transition"] = "whip"
        else:
            segs[k]["transition"] = "cut"

    plan = {
        "source": an["video"],
        "title": a.title,
        "grade": a.grade,
        "segments": segs,
        "captions": caps,
        "flashes": sorted(flashes, key=lambda f: f["t"]),
        "sfx": [],
        "music": None,
        "hook": None,
        "transition": "cut",
        "transition_sfx": None,
        "overlays": [],
        "caption_style": {"font": "Anton", "size": 96, "y": 0.5},
        "duration_estimate": round(total, 2),
    }
    save_json(plan, a.out)
    print(f"plan -> {a.out}  ({total:.1f}s, {len(segs)} segments, {len(caps)} captions, "
          f"{len(flashes)} flashes, {len(sfx)} sfx)")
    for c in caps:
        print(f"  {c['t']:6.2f}-{c['end']:6.2f} [{c['color']:6}] {c['text']}")


if __name__ == "__main__":
    main()

