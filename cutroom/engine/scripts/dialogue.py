"""Let every line finish. Snaps rough cut ranges to whole sentences so a short never starts or ends mid-line.

  from dialogue import complete_ranges, sentences

Rules
  * a cut that lands inside a sentence is moved OUT to the end of that sentence (and the start back to its first word);
  * Whisper marks word ends early, so the last word gets a short tail, longer if the voice is still ringing;
  * the tail never reaches into the next spoken word;
  * ranges that touch after this are joined, so no word is ever played twice.
"""
import re

END = re.compile(r"[.?!][\"')\]]*$")
TRAIL = re.compile(r"(\.\.\.|…|-)[\"')\]]*$")  # "I was..." / "wai-" is not a finished line
PAUSE = 1.0        # no punctuation, but this much silence = the line is over (s)
MAX_EXTEND = 8.0   # never move an edge further than this (s)
LEAD, TAIL, FINAL_TAIL = 0.08, 0.14, 0.40


def ends_line(words, k):
    """True when words[k] is the last word of a spoken line."""
    if k + 1 >= len(words):
        return True
    gap = words[k + 1]["s"] - words[k]["e"]
    w = words[k]["w"].strip()
    if gap >= PAUSE:
        return True
    return bool(END.search(w)) and not TRAIL.search(w)


def sentences(words):
    """[{"i0", "i1", "s", "e", "text"}] - whole spoken lines, in order."""
    out, i0 = [], 0
    for k in range(len(words)):
        if ends_line(words, k):
            out.append({"i0": i0, "i1": k, "s": words[i0]["s"], "e": words[k]["e"],
                        "text": " ".join(w["w"].strip() for w in words[i0:k + 1])})
            i0 = k + 1
    return out


def _best_pause(words, ks):
    """Of the word indexes ks, the one followed by the longest pause (used when a line never ends)."""
    return max(ks, key=lambda k: words[k + 1]["s"] - words[k]["e"] if k + 1 < len(words) else 9)


def _voice_tail(end, limit, rms, med, hop=0.25):
    """Keep going while the voice / laugh is still clearly above the clip's normal level."""
    if rms is None or not len(rms):
        return end
    t = end
    while t < limit and int(t / hop) < len(rms) and rms[int(t / hop)] > med + 3:
        t += 0.05
    return min(t, limit)


def complete_ranges(words, ranges, duration=None, rms=None, med=-20.0, max_extend=MAX_EXTEND):
    """words: [{"s","e","w"}] sorted by time. ranges: [(start, end)] in the same seconds, in playing order.
    Returns (new_ranges, log). Ranges without any words are kept as they are (silent, visual beats)."""
    words = sorted(words, key=lambda w: w["s"])
    log, fixed = [], []
    for n, (s, e) in enumerate(ranges):
        inside = [k for k, w in enumerate(words) if w["e"] > s + 0.02 and w["s"] < e - 0.02]
        if not inside:
            fixed.append([s, e])
            continue
        a = b = None
        # a word only clipped by its last/first few ms belongs to the neighbouring line, not to this cut
        if len(inside) > 1 and words[inside[0]]["e"] - s < 0.12 and ends_line(words, inside[0]):
            inside = inside[1:]
        if len(inside) > 1 and e - words[inside[-1]]["s"] < 0.12 and ends_line(words, inside[-2]):
            inside = inside[:-1]
        a, b = inside[0], inside[-1]
        ks = [b]
        while not ends_line(words, b) and words[b + 1]["e"] - e <= max_extend:
            b += 1
            ks.append(b)
        if not ends_line(words, b):
            b = _best_pause(words, ks)
        ks = [a]
        while a > 0 and not ends_line(words, a - 1) and s - words[a - 1]["s"] <= max_extend:
            a -= 1
            ks.append(a)
        if a > 0 and not ends_line(words, a - 1):
            a = max(ks, key=lambda k: words[k]["s"] - words[k - 1]["e"] if k else 9)
        prev_e = words[a - 1]["e"] if a else 0.0
        next_s = words[b + 1]["s"] if b + 1 < len(words) else (duration or words[b]["e"] + 5)
        last = n == len(ranges) - 1
        ns = max(prev_e, words[a]["s"] - LEAD, 0.0)
        # a deliberate lead-in (action before the first word) is kept when nobody else is talking in it
        if s < ns and s >= prev_e:
            ns = s
        room = max(words[b]["e"], next_s - 0.03)
        ne = min(room, words[b]["e"] + (FINAL_TAIL if last else TAIL))
        ne = _voice_tail(ne, min(room, words[b]["e"] + (1.2 if last else 0.35)), rms, med)
        if e > ne and e <= room:  # a reaction held after the line is kept too
            ne = e
        if duration:
            ne = min(ne, duration)
        if abs(ns - s) > 0.04 or abs(ne - e) > 0.04:
            log.append(f"{s:.2f}-{e:.2f} -> {ns:.2f}-{ne:.2f}")
        fixed.append([round(ns, 3), round(ne, 3)])
    joined = []
    for r in fixed:
        if joined and joined[-1][0] <= r[0] <= joined[-1][1] + 0.02:
            joined[-1][1] = max(joined[-1][1], r[1])
        else:
            joined.append(r)
    return [tuple(r) for r in joined], log


def cut_lines(words, ranges):
    """Lines a set of ranges would still cut in half: [] means every line is complete."""
    bad = []
    for ln in sentences(sorted(words, key=lambda w: w["s"])):
        for s, e in ranges:
            touched = ln["e"] > s + 0.12 and ln["s"] < e - 0.12
            if touched and (ln["s"] < s - 0.02 or ln["e"] > e + 0.02):
                bad.append(ln["text"])
    return bad
