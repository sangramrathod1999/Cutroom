"""Download a source video, or search a creator's recent videos.

  python fetch.py get <url> --out <dir> [--section 00:12:30-00:14:00] [--name src]
  python fetch.py search "<creator name>" [--n 15] [--query-extra "stream highlights"]
  python fetch.py local <path> --out <dir>        # copy a local file in as src.mp4
  python fetch.py meta <url>                      # title/duration/most-replayed/chapters, no download
  python fetch.py cut <long local file> --section 3725-3790 --out <dir>   # window of a local VOD
Sections accept seconds (3725-3790) or HH:MM:SS-HH:MM:SS.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import probe  # noqa: E402


def ytdlp():
    exe = shutil.which("yt-dlp")
    return [exe] if exe else [sys.executable, "-m", "yt_dlp"]


def get(url, out, section=None, name="src"):
    os.makedirs(out, exist_ok=True)
    tmpl = os.path.join(out, name + ".%(ext)s")
    # best 1080p, preferring 60 fps (output is 1080x1920 @ 60)
    cmd = ytdlp() + ["-f", "bv*[height<=1080]+ba/b[height<=1080]/b", "-S", "res:1080,fps",
                     "--merge-output-format", "mp4",
                     "-o", tmpl, "--no-playlist", "--force-overwrites", "-q", "--no-warnings",
                     "--postprocessor-args", "ffmpeg:-loglevel error", "--downloader-args", "ffmpeg:-loglevel error"]
    if section:
        cmd += ["--download-sections", f"*{section}", "--force-keyframes-at-cuts"]
    cmd.append(url)
    print("running:", " ".join(cmd))
    r = subprocess.run(cmd)
    if r.returncode != 0:
        sys.exit("yt-dlp failed. If it is a Twitch/Kick VOD, try --section to grab only the part you need; "
                 "if it is age/login gated, ask the user to download it and pass the file instead.")
    path = os.path.join(out, name + ".mp4")
    if not os.path.exists(path):
        cands = [f for f in os.listdir(out) if f.startswith(name + ".")]
        if not cands:
            sys.exit("download produced no file")
        path = os.path.join(out, cands[0])
    info = meta(url)
    info.update({"file": path, "probe": probe(path), "section": section})
    with open(os.path.join(out, name + ".meta.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2, ensure_ascii=False)
    print(json.dumps(info, indent=2, ensure_ascii=False))


def meta(url):
    """Metadata without downloading: title, duration, YouTube most-replayed peaks, chapters."""
    r = subprocess.run(ytdlp() + ["-J", "--no-playlist", url], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    info = {}
    if r.returncode == 0:
        j = json.loads(r.stdout)
        info = {k: j.get(k) for k in ("title", "uploader", "channel", "upload_date", "view_count", "duration",
                                      "webpage_url")}
        hm = j.get("heatmap") or []  # YouTube "most replayed" - strong signal for where the moment is
        if hm:
            top = sorted(hm, key=lambda h: -h.get("value", 0))[:6]
            info["most_replayed"] = [{"start": round(h["start_time"], 1), "end": round(h["end_time"], 1),
                                      "value": round(h["value"], 3)} for h in sorted(top, key=lambda h: h["start_time"])]
        if j.get("chapters"):
            info["chapters"] = [{"start": c.get("start_time"), "title": c.get("title")} for c in j["chapters"]][:40]
    else:
        info["meta_error"] = r.stderr[-500:]
    return info


def search(creator, n=15, extra="stream"):
    from urllib.parse import quote_plus
    # YouTube search sorted by upload date (sp=CAI%3D); fall back to plain relevance search
    for q in (f"https://www.youtube.com/results?search_query={quote_plus(f'{creator} {extra}'.strip())}&sp=CAI%253D",
              f"ytsearch{n}:{creator} {extra}".strip()):
        r = subprocess.run(ytdlp() + ["--flat-playlist", "-J", "--playlist-end", str(n), q], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        if r.returncode == 0:
            break
    if r.returncode != 0:
        sys.exit(r.stderr[-2000:])
    j = json.loads(r.stdout)
    rows = []
    for e in j.get("entries", []):
        if not e.get("duration"):  # channels / playlists / live
            continue
        rows.append({"title": e.get("title"), "url": e.get("url") or e.get("webpage_url"),
                     "channel": e.get("channel") or e.get("uploader"), "duration": e.get("duration"),
                     "views": e.get("view_count")})
    print(json.dumps(rows, indent=2, ensure_ascii=False))


def cut(path, section, out, name="src"):
    """Cut a window out of a long LOCAL file (e.g. a 3-hour VOD) into <out>/<name>.mp4 (frame-accurate)."""
    os.makedirs(out, exist_ok=True)
    a, b = section.split("-")

    def secs(x):
        p = [float(v) for v in x.split(":")]
        return sum(v * 60 ** k for k, v in enumerate(reversed(p)))
    s0, s1 = secs(a), secs(b)
    dst = os.path.join(out, name + ".mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{s0:.3f}", "-i", path, "-t", f"{s1 - s0:.3f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "15", "-c:a", "aac", "-b:a", "256k", dst],
                   check=True)
    info = {"file": dst, "title": os.path.splitext(os.path.basename(path))[0], "probe": probe(dst),
            "section": section, "section_start_s": s0}
    with open(os.path.join(out, name + ".meta.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2, ensure_ascii=False)
    print(json.dumps(info, indent=2, ensure_ascii=False))


def local(path, out):
    os.makedirs(out, exist_ok=True)
    dst = os.path.join(out, "src" + os.path.splitext(path)[1].lower())
    shutil.copyfile(path, dst)
    info = {"file": dst, "title": os.path.splitext(os.path.basename(path))[0], "probe": probe(dst)}
    with open(os.path.join(out, "src.meta.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2, ensure_ascii=False)
    print(json.dumps(info, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get"); g.add_argument("url"); g.add_argument("--out", required=True)
    g.add_argument("--section"); g.add_argument("--name", default="src")
    s = sub.add_parser("search"); s.add_argument("creator"); s.add_argument("--n", type=int, default=15)
    s.add_argument("--query-extra", default="stream")
    l = sub.add_parser("local"); l.add_argument("path"); l.add_argument("--out", required=True)
    m = sub.add_parser("meta"); m.add_argument("url")
    c = sub.add_parser("cut"); c.add_argument("path"); c.add_argument("--section", required=True)
    c.add_argument("--out", required=True); c.add_argument("--name", default="src")
    a = ap.parse_args()
    if a.cmd == "cut":
        cut(a.path, a.section, a.out, a.name)
    elif a.cmd == "meta":
        print(json.dumps(meta(a.url), indent=2, ensure_ascii=False))
    elif a.cmd == "get":
        get(a.url, a.out, a.section, a.name)
    elif a.cmd == "search":
        search(a.creator, a.n, a.query_extra)
    else:
        local(a.path, a.out)
