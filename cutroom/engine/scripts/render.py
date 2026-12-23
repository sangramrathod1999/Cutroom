"""Render a plan.json into a finished 1080x1920 short.

  python render.py <workdir>/plan.json --out <final.mp4> [--keep]

Pipeline: per-segment 9:16 renders (crop/fit/split, zoom, shake, speed) -> concat ->
grade (LUT) -> colour flashes -> word captions (ASS, Anton) -> SFX/music mix -> loudnorm -14 LUFS.
"""
import argparse
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import re  # noqa: E402
from common import (FLASHES_ENABLED, FONT_DIR, FPS, H, LUT_DIR, MUSIC_ALLOWED, OUT_H, OUT_W, SFX_ALLOWED, SFX_DIR, SFX_ENABLED, W,  # noqa: E402,E501
                    gpu_caps, load_json, probe, run)

ASS_COLORS = {  # caption palette seen in the references (RGB hex)
    "white": "FFFFFF", "yellow": "FFE81F", "green": "39FF5A", "teal": "4DF5C2", "pink": "F08CFF",
    "purple": "C39BFF", "red": "FF2B2B", "orange": "FF9A1F", "blue": "5AB8FF",
    "black": "000000", "magenta": "FF4FD8", "lightblue": "7FD8FF", "lime": "B6FF3B",
}
FLASH_COLORS = {"green": ("0x16FF3C", 0.55), "red": ("0xFF1A1A", 0.55), "white": ("0xFFFFFF", 0.85),
                "black": ("0x000000", 0.9), "purple": ("0xA040FF", 0.5), "yellow": ("0xFFE600", 0.5)}
# No sharpening in any grade: sharpening amplified grain and the user found the result visually noisy.
GRADES = {
    "pop": "eq=contrast=1.07:brightness=0.01:saturation=1.22:gamma=0.98",
    "night": "eq=contrast=1.05:brightness=0.02:saturation=1.12:gamma=1.06",  # gentle lift: big lifts expose noise
    "warm": "eq=contrast=1.07:saturation=1.2:gamma=0.98,colorbalance=rs=0.05:gs=0.01:bs=-0.05",
    "cool": "eq=contrast=1.07:saturation=1.15,colorbalance=rs=-0.04:bs=0.06",
    # muted cinematic look for tense / "dangerous" beats (ref 09)
    "desat": "eq=contrast=1.1:saturation=0.55:gamma=0.97,vignette=PI/4.5",
    "none": "null",
}
# sound under each transition kind when plan["transition_sfx"] == "auto"
TRANSITION_SFX = {"whip": ("whoosh", -11), "flash": ("whoosh_cine", -10), "zoom": (None, 0), "cut": (None, 0)}
# flash colour -> (what the beat is, what the user may add by hand); written to <output>.cues.txt
CUE_MEANING = {
    "red": ("shock / payoff", "red flash + vine boom or bass drop"),
    "green": ("money / win / realisation", "green flash + ding"),
    "white": ("scene jump / big hit", "white flash + cinematic whoosh"),
    "black": ("blink before punchline", "1-2 frame black blink"),
    "purple": ("weird / awkward", "purple flash + huh"),
    "yellow": ("highlight", "yellow flash"),
}
# Denoise strength: "light" for clean daylight footage, "strong" for dark / night / low-light streams.
DENOISE = {
    "off": "",
    "light": "hqdn3d=1.5:1.5:4:4",
    "medium": "hqdn3d=2.5:2:6:5,nlmeans=s=1.5:p=7:r=9",
    "strong": "hqdn3d=3:2.5:7:6,nlmeans=s=2.5:p=7:r=11",
}


def allowed_sfx(name):
    """Any .wav in assets/sfx (by name) or an existing absolute path."""
    base = os.path.splitext(os.path.basename(name))[0].lower()
    ok = base in SFX_ALLOWED or (os.path.isabs(name) and os.path.exists(name))
    if not ok:
        print(f"  ! sfx '{name}' not found in assets/sfx, skipped. Available: {', '.join(sorted(SFX_ALLOWED))}")
    return ok


def ass_color(name):
    hexrgb = ASS_COLORS.get(name, name.lstrip("#") if len(name.lstrip("#")) == 6 else "FFFFFF")
    r, g, b = hexrgb[0:2], hexrgb[2:4], hexrgb[4:6]
    return f"&H00{b}{g}{r}&"


def face_center(src, t0, t1, info):
    """Median x/y centre (0..1) of the largest face across a few frames, or None."""
    try:
        import cv2
    except ImportError:
        return None
    casc = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml"))
    cap = cv2.VideoCapture(src)
    xs, ys = [], []
    for k in range(7):
        t = t0 + (t1 - t0) * (k + 0.5) / 7
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if not ok:
            continue
        g = cv2.cvtColor(cv2.resize(fr, (fr.shape[1] // 2, fr.shape[0] // 2)), cv2.COLOR_BGR2GRAY)
        faces = casc.detectMultiScale(g, 1.15, 6, minSize=(30, 30))
        if len(faces):
            x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
            xs.append((x + w / 2) / g.shape[1])
            ys.append((y + h / 2) / g.shape[0])
    cap.release()
    if not xs:
        return None
    xs.sort(); ys.sort()
    return xs[len(xs) // 2], ys[len(ys) // 2]


def seg_filter(sg, info, src):
    """Video filter chain turning one source segment into W x H."""
    sw, sh = info["width"], info["height"]
    layout = sg.get("layout", "full")
    zoom = float(sg.get("zoom", 1.0) or 1.0)
    speed = float(sg.get("speed", 1.0) or 1.0)
    pre = f"setpts=(PTS-STARTPTS)/{speed}," if speed != 1.0 else "setpts=PTS-STARTPTS,"
    if layout == "fit_blur":
        return (f"[0:v]{pre}split=2[a][b];"
                f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=28:2,"
                f"eq=brightness=-0.08[bg];"
                f"[b]scale={W}*{zoom}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={FPS},setsar=1[v]")
    if layout == "split" and sg.get("cams"):
        # facecam panel(s) on top, each shown WHOLE (scaled to fit, no crop/zoom) over a blurred fill of itself;
        # two cams sit side by side. Gameplay crop below.
        cams = sg["cams"]
        top_h = int(sg.get("top_h", 640)) // 2 * 2
        bot_h = H - top_h
        n = len(cams)
        pw = (W // n) // 2 * 2

        def px(r):
            x, y, w, h = r[0] * sw, r[1] * sh, r[2] * sw, r[3] * sh
            return int(w) // 2 * 2, int(h) // 2 * 2, int(x), int(y)

        game = sg.get("game") or [0.0, 0.0, 1.0, 1.0]
        gx, gy, gw, gh = game[0] * sw, game[1] * sh, game[2] * sw, game[3] * sh
        ar = W / bot_h
        if gw / gh > ar:
            nw, nh = gh * ar, gh
        else:
            nw, nh = gw, gw / ar
        gcx, gcy = gx + gw / 2, gy + gh / 2
        gxx = min(max(gcx - nw / 2, 0), sw - nw)
        gyy = min(max(gcy - nh / 2, 0), sh - nh)
        parts = [f"[0:v]{pre}split={n + 1}" + "".join(f"[s{i}]" for i in range(n + 1)) + ";"]
        for i, r in enumerate(cams):
            cw, ch, cx0, cy0 = px(r)
            parts.append(
                f"[s{i}]crop={cw}:{ch}:{cx0}:{cy0},split=2[c{i}a][c{i}b];"
                f"[c{i}a]scale={pw}:{top_h}:force_original_aspect_ratio=increase,crop={pw}:{top_h},"
                f"boxblur=22:2,eq=brightness=-0.12[c{i}bg];"
                f"[c{i}b]scale={pw}:{top_h}:force_original_aspect_ratio=decrease:flags=lanczos[c{i}fg];"
                f"[c{i}bg][c{i}fg]overlay=(W-w)/2:(H-h)/2,setsar=1[p{i}];")
        if n > 1:
            parts.append("".join(f"[p{i}]" for i in range(n)) + f"hstack=inputs={n},scale={W}:{top_h},setsar=1[top];")
        else:
            parts.append(f"[p0]scale={W}:{top_h},setsar=1[top];")
        parts.append(f"[s{n}]crop={int(nw)}:{int(nh)}:{int(gxx)}:{int(gyy)},scale={W}:{bot_h}:flags=lanczos,setsar=1[g];"
                     f"[top][g]vstack,fps={FPS},setsar=1[v]")
        return "".join(parts)
    if layout == "split":
        cam = sg.get("cam") or [0.0, 0.0, 0.3, 0.3]
        game = sg.get("game") or [0.0, 0.0, 1.0, 1.0]
        top_h = int(sg.get("top_h", 768))
        bot_h = H - top_h

        def rect(r, ow, oh):
            x, y, w, h = r[0] * sw, r[1] * sh, r[2] * sw, r[3] * sh
            # crop to the output aspect around the rect centre
            ar = ow / oh
            if w / h > ar:
                nw, nh = h * ar, h
            else:
                nw, nh = w, w / ar
            cx, cy = x + w / 2, y + h / 2
            return f"crop={int(nw)}:{int(nh)}:{int(cx - nw / 2)}:{int(cy - nh / 2)},scale={ow}:{oh}"
        return (f"[0:v]{pre}split=2[a][b];[a]{rect(cam, W, top_h)}[t];[b]{rect(game, W, bot_h)}[g];"
                f"[t][g]vstack,fps={FPS},setsar=1[v]")
    # full: crop to 9:16 around (cx, cy)
    cx, cy = sg.get("cx"), sg.get("cy")
    if cx is None:
        fc = face_center(src, sg["src_start"], sg["src_end"], info)
        cx = fc[0] if fc else 0.5
        if cy is None:
            cy = fc[1] if fc else 0.45
        sg["cx_auto"], sg["cy_auto"] = round(cx, 3), round(cy, 3)
    cy = 0.45 if cy is None else cy
    ar = W / H
    if sw / sh > ar:
        ch = sh / zoom
        cw = ch * ar
    else:
        cw = sw / zoom
        ch = cw / ar
    x = min(max(cx * sw - cw / 2, 0), sw - cw)
    y = min(max(cy * sh - ch / 2, 0), sh - ch)
    chain = f"crop={int(cw)}:{int(ch)}:{int(x)}:{int(y)},scale={W}:{H}:flags=lanczos"
    if sg.get("zoom_to"):  # slow push-in across the segment
        dz = float(sg["zoom_to"]) / zoom - 1.0
        nf = max(1, int((sg["src_end"] - sg["src_start"]) / speed * FPS))
        chain += (f",fps={FPS},zoompan=z='1+{dz:.4f}*min(on/{nf},1)':x='iw/2-(iw/zoom/2)':"
                  f"y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={FPS}")
    if sg.get("shake"):
        amp = int(sg.get("shake_px", 14))
        chain += (f",scale={W + 2 * amp + 4}:{H + 2 * amp + 4},crop={W}:{H}:"
                  f"'{amp}+{amp}*sin(t*53)*exp(-t*2.2)':'{amp}+{amp}*cos(t*47)*exp(-t*2.2)'")
    return f"[0:v]{pre}{chain},fps={FPS},setsar=1[v]"


def atempo(speed):
    parts, s = [], speed
    while s > 2.0:
        parts.append("atempo=2.0"); s /= 2
    while s < 0.5:
        parts.append("atempo=0.5"); s *= 2
    parts.append(f"atempo={s:.4f}")
    return ",".join(parts)


def render_segments(plan, info, work):
    src = plan["source"]
    paths = []
    for i, sg in enumerate(plan["segments"]):
        out = os.path.join(work, f"seg_{i:02d}.mp4")
        dur = sg["src_end"] - sg["src_start"]
        vf = seg_filter(sg, info, src)
        speed = float(sg.get("speed", 1.0) or 1.0)
        # smooth transition into this segment: quick ease-out zoom (default on every cut after the first)
        trans = sg.get("transition", plan.get("transition", "cut")) if i > 0 else "cut"
        if trans == "whip":
            # whip/swish pan: the new shot slides in sideways with horizontal motion blur for ~0.2 s
            d = 0.2
            amp = 160
            sgn = -1 if i % 2 else 1
            vf = vf[: vf.rfind("[v]")] + (
                f"[v0];[v0]scale={W + 2 * amp}:{H + int(2 * amp * H / W) // 2 * 2},"
                f"crop={W}:{H}:'{amp}+{sgn}*{amp}*pow(1-min(t/{d},1),2)':'(ih-{H})/2',"
                f"avgblur=sizeX=70:sizeY=1:enable='lt(t,{d * 0.45})',"
                f"avgblur=sizeX=28:sizeY=1:enable='between(t,{d * 0.45},{d})',setsar=1[v]")
        elif trans == "zoom":
            n = int(FPS * 0.22)
            vf = vf[: vf.rfind("[v]")] + (
                f"[v0];[v0]zoompan=z='if(lt(on,{n}),1+0.16*pow(1-on/{n},2),1)':x='iw/2-(iw/zoom/2)':"
                f"y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={FPS},setsar=1[v]")
        elif trans == "fadeblack":
            vf = vf[: vf.rfind("[v]")] + "[v0];[v0]fade=t=in:st=0:d=0.15[v]"
        out_d = dur / speed
        af = "asetpts=PTS-STARTPTS" + ("," + atempo(speed) if speed != 1.0 else "")
        # 12 ms fades kill clicks at every cut
        af += (f",aresample=48000,aformat=channel_layouts=stereo,afade=t=in:d=0.012,"
               f"afade=t=out:st={max(0, out_d - 0.012):.3f}:d=0.012")
        cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{sg['src_start']:.3f}", "-t", f"{dur:.3f}", "-i", src]
        if info["has_audio"]:
            fc = vf + f";[0:a]{af}[a]"
            cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]"]
        else:
            cmd += ["-f", "lavfi", "-t", f"{dur / speed:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
                    "-filter_complex", vf, "-map", "[v]", "-map", "1:a"]
        cmd += ["-c:v", "libx264", "-preset", "ultrafast" if FPS==30 else "veryfast", "-crf", "14", "-pix_fmt", "yuv420p",
                "-c:a", "pcm_s16le", "-shortest", out.replace(".mp4", ".mkv")]
        run(cmd)
        paths.append(out.replace(".mp4", ".mkv"))
        print(f"  segment {i}: {sg['src_start']:.2f}-{sg['src_end']:.2f} {sg.get('layout', 'full')} "
              f"zoom={sg.get('zoom', 1)} cx={sg.get('cx') or sg.get('cx_auto')}")
    return paths


def write_ass(plan, path):
    W,H = 1080,1920
    st = plan.get("caption_style", {})
    size = int(st.get("size", 96))
    # user: every caption sits at the EXACT centre of the frame. Per-caption / style "y" values are ignored.
    # Keep the original caption coordinate space at every delivery size.
    y = 960
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2",
        "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        f"Style: Cap,{st.get('font', 'Anton')},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,"
        f"100,100,1,0,1,{st.get('outline', 7)},{st.get('shadow', 4)},5,40,40,0,1",
        # hook headline: black text on a white box, top of frame (context for the first seconds)
        # boxed hook line: black text on an opaque colour box (box colour set per line with \3c)
        "Style: Box,Anton,96,&H00000000,&H00000000,&H001FE8FF,&H00000000,0,0,0,0,100,100,1,0,3,14,0,5,40,40,0,1",
        "Style: Hook,Anton,112,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,0,0,0,0,100,100,1,0,3,24,0,8,70,70,0,1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    def ts(t):
        t = max(0.0, t)
        h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
        return f"{h}:{m:02d}:{s:05.2f}"

    import re
    for c in plan["captions"]:
        if c.get("box"):
            # word on a solid box (BorderStyle 3 = opaque box). box="black" + color="yellow" gives the dark
            # caption box of refs 05/11; box="yellow"/"green"/"pink" gives the filled action-tag box of ref 13.
            btxt = re.sub(r"\{[^}]*\}", "", c["text"]).replace("\n", " ").strip()
            bfs = int(c.get("size") or size)
            bcol = ass_color(c["box"])
            tcol = ass_color(c.get("color") or ("white" if c["box"] == "black" else "#000000"))
            if c["box"] != "black" and c.get("color") in (None, "white"):
                tcol = ass_color("#000000")
            bpad = max(8, bfs // 7)
            bcy = y
            lines.append(f"Dialogue: 2,{ts(c['t'])},{ts(c['end'])},Box,,0,0,0,,"
                         f"{{\\an5\\pos({W // 2},{bcy})\\fs{bfs}\\bord{bpad}\\shad0\\c{tcol}\\3c{bcol}"
                         f"\\fscx72\\fscy72\\t(0,70,\\fscx104\\fscy104)\\t(70,130,\\fscx100\\fscy100)}}{btxt}")
            continue
        base = ass_color(c.get("color", "white"))
        txt = c["text"].replace("{", "(").replace("}", ")") if "{/" not in c["text"] else c["text"]
        # inline colour markup: {red}WORD{/}
        txt = re.sub(r"\{(\w+)\}", lambda m: "{\\c" + ass_color(m.group(1)) + "}", txt)
        txt = txt.replace("{/}", "{\\c" + base + "}").replace("\n", "\\N")
        # second line (after \N) is a smaller sub-label like (ATTACKS FANUM)
        if not c.get("size"):  # sized captions (hook lines) keep one size on every line
            txt = txt.replace("\\N", "\\N{\\fs" + str(int(size * 0.62)) + "}")
        pop = "\\fscx72\\fscy72\\t(0,70,\\fscx108\\fscy108)\\t(70,130,\\fscx100\\fscy100)"
        if c.get("anim") == "none":
            pop = ""
        cy = y
        fs = f"\\fs{int(c['size'])}" if c.get("size") else ""  # optional per-caption size (e.g. a teaser hook line)
        lines.append(f"Dialogue: 0,{ts(c['t'])},{ts(c['end'])},Cap,,0,0,0,,"
                     f"{{\\an5\\pos({W // 2},{cy}){fs}\\c{base}{pop}}}{txt}")
    hk = plan.get("hook")
    if hk and hk.get("text"):
        # Anton has no emoji glyphs: strip anything outside the Basic Multilingual Plane / symbols
        htxt = "".join(ch for ch in hk["text"].upper() if ord(ch) < 0x2000).strip().replace("\n", "\\N")
        hy = int(H * float(hk.get("y", 0.15)))
        lines.append(f"Dialogue: 1,{ts(float(hk.get('t', 0)))},{ts(float(hk.get('end', 3.0)))},Hook,,0,0,0,,"
                     f"{{\\an8\\pos({W // 2},{hy})\\fad(0,150)\\fscx85\\fscy85\\t(0,120,\\fscx100\\fscy100)}}{htxt}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    global W, H, FPS, OUT_W, OUT_H
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("--out", required=True)
    ap.add_argument("--quality", choices=["fast","balanced","original"], default="original")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--cpu", action="store_true", help="force CPU denoise + x264 (no GPU)")
    a = ap.parse_args()
    plan = load_json(a.plan)
    if a.quality != "original":
        FPS = 30
        plan["denoise"] = "off" if a.quality == "fast" else "light"
        if a.quality == "fast":
            W, H = 720, 1280
            OUT_W, OUT_H = W, H
            for shot in plan["segments"]:
                if shot.get("layout") == "split":
                    shot["top_h"] = 640
    work = os.path.join(os.path.dirname(os.path.abspath(a.plan)), "_render")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(os.path.join(work, "fonts"), exist_ok=True)
    for f in os.listdir(FONT_DIR):
        shutil.copy(os.path.join(FONT_DIR, f), os.path.join(work, "fonts", f))
    info = probe(plan["source"])
    print(f"source {info['width']}x{info['height']}, {len(plan['segments'])} segments")
    segs = render_segments(plan, info, work)
    durs = [probe(p)["duration"] for p in segs]
    total = sum(durs)
    write_ass(plan, os.path.join(work, "captions.ass"))

    # transitions: "flash" adds a white flash on the cut; transition_sfx "auto" adds a whoosh under whips/flashes
    # user: NO sound effects (they add them manually in their own editor). Original audio only.
    if (plan.get("sfx") or plan.get("transition_sfx")) and not SFX_ENABLED:
        print("  ! sound effects skipped: SFX_ENABLED is off (the user adds SFX manually)")
    elif plan.get("sfx"):
        print(f"  sfx: mixing {len(plan['sfx'])} web sound effect(s)")
    sfx_list = [s for s in plan.get("sfx", []) if allowed_sfx(s["name"])] if SFX_ENABLED else []
    tsfx = plan.get("transition_sfx") if SFX_ENABLED else None
    flashes = list(plan.get("flashes", []))
    t_acc = 0.0
    for i, d in enumerate(durs):
        if i > 0:
            trans = plan["segments"][i].get("transition", plan.get("transition", "cut"))
            if trans == "flash" and all(abs(float(f["t"]) - t_acc) > 0.2 for f in flashes):
                flashes.append({"t": round(t_acc, 3), "color": "white", "dur": 0.25})
            name, gain = (None, 0)
            if tsfx == "auto":
                name, gain = TRANSITION_SFX.get(trans, (None, 0))
            elif tsfx and trans != "cut":
                name, gain = tsfx, plan.get("transition_sfx_gain_db", -11)
            if name and allowed_sfx(name) and all(abs(float(s["t"]) - t_acc) > 0.4 for s in sfx_list):
                sfx_list.append({"t": max(0.0, t_acc - 0.1), "name": name, "gain_db": gain})
        t_acc += d
    plan["sfx"] = sfx_list
    flashes = sorted(flashes, key=lambda f: float(f["t"]))
    # Editor cue sheet: every planned flash / whip / cue becomes a timed note for the user's own edit.
    cues = [{"t": float(f["t"]), "beat": CUE_MEANING.get(f.get("color", "white"), ("beat", "flash"))[0],
             "add": CUE_MEANING.get(f.get("color", "white"), ("beat", "flash"))[1]} for f in flashes]
    t_acc = 0.0
    for i, d in enumerate(durs):
        if i > 0 and plan["segments"][i].get("transition", plan.get("transition", "cut")) == "whip":
            cues.append({"t": round(t_acc, 3), "beat": "whip transition", "add": "whoosh"})
        t_acc += d
    for c in plan.get("editor_cues", []) or []:
        cues.append({"t": float(c["t"]), "beat": c.get("beat", "cue"), "add": c.get("add", c.get("on", ""))})
    if not FLASHES_ENABLED:
        if flashes:
            print(f"  ! {len(flashes)} colour flash(es) not drawn: the user adds flashes themselves (see .cues.txt)")
        flashes = []
    plan["flashes"] = flashes

    # ---- final pass ----
    inputs = []
    for p in segs:
        inputs += ["-i", os.path.basename(p)]
    n = len(segs)
    fc = "".join(f"[{i}:v][{i}:a]" for i in range(n)) + f"concat=n={n}:v=1:a=1[cv][ca];"
    grade = plan.get("grade", "pop") or "none"
    if grade in GRADES:
        gf = GRADES[grade]
    else:
        lut = grade if os.path.isabs(grade) else os.path.join(LUT_DIR, grade)
        shutil.copy(lut, os.path.join(work, "grade.cube"))
        gf = "lut3d=grade.cube"
    # noise reduction BEFORE the grade (grading first would amplify the grain), no sharpening anywhere.
    # Default strength: strong for the night grade, medium otherwise.
    ow, oh = OUT_W, OUT_H
    dn = plan.get("denoise") or ("strong" if grade == "night" else "medium")
    dnf = DENOISE.get(dn, dn)
    # GPU path: the heavy non-local-means denoise runs on the GPU via OpenCL (~8x faster than CPU)
    caps = gpu_caps() if not a.cpu else {"opencl": None, "nvenc": False}
    hw_args = []
    if caps.get("opencl") and "nlmeans=" in dnf:
        dnf = re.sub(r"nlmeans=([^,]+)",
                     r"format=yuv420p,hwupload,nlmeans_opencl=\1,hwdownload,format=yuv420p", dnf)
        hw_args = ["-init_hw_device", f"opencl=gpu:{caps['opencl']}", "-filter_hw_device", "gpu"]
        print(f"  denoise on GPU: {caps.get('name')}")
    gf = (dnf + "," if dnf else "") + gf
    if (ow, oh) != (W, H):
        gf += f",scale={ow}:{oh}:flags=lanczos"
    fc += f"[cv]{gf},format=yuv420p[g0];"
    last = "g0"
    idx = n
    for k, fl in enumerate(plan.get("flashes", [])):
        col, alpha = FLASH_COLORS.get(fl.get("color", "white"), ("0xFFFFFF", 0.8))
        alpha = float(fl.get("alpha") or alpha)
        d = float(fl.get("dur", 0.3))
        t = float(fl["t"])
        fc += (f"color=c={col}:s={ow}x{oh}:r={FPS}:d={d:.3f},format=rgba,colorchannelmixer=aa={alpha:.2f},"
               f"fade=t=out:st={d * 0.25:.3f}:d={d * 0.75:.3f}:alpha=1,setpts=PTS+{t:.3f}/TB[f{k}];"
               f"[{last}][f{k}]overlay=eof_action=pass:format=auto[g{k + 1}];")
        last = f"g{k + 1}"
    # picture inserts (ref 08: a flag on "VIETNAMESE!"): {"t", "end", "image", "x", "y", "w"} (x/y centre, w = width, 0..1)
    ov_inputs = []
    for k, ov in enumerate(plan.get("overlays", [])):
        img = ov["image"]
        if not os.path.exists(img):
            print(f"  ! overlay image not found, skipped: {img}")
            continue
        ow_px = int(ow * float(ov.get("w", 0.4))) // 2 * 2
        cxp, cyp = float(ov.get("x", 0.5)), float(ov.get("y", 0.7))
        ov_inputs += ["-loop", "1", "-t", f"{total:.3f}", "-i", img]
        fc += (f"[{idx}:v]scale={ow_px}:-2,format=rgba[ov{k}];"
               f"[{last}][ov{k}]overlay=x={int(cxp * ow)}-w/2:y={int(cyp * oh)}-h/2:"
               f"enable='between(t,{float(ov['t']):.3f},{float(ov['end']):.3f})'[o{k}];")
        last = f"o{k}"
        idx += 1
    inputs += ov_inputs
    fc += f"[{last}]subtitles=captions.ass:fontsdir=fonts,format=yuv420p[vout];"

    # audio: original + sfx + optional music
    amix = ["[ca]"]
    for k, s in enumerate(sfx_list):
        name = s["name"]
        p = name if os.path.isabs(name) else os.path.join(SFX_DIR, name if name.endswith(".wav") else name + ".wav")
        if not os.path.exists(p):
            print(f"  ! sfx not found, skipped: {name}")
            continue
        inputs += ["-i", p]
        ms = int(float(s["t"]) * 1000)
        fc += (f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={float(s.get('gain_db', -6))}dB,"
               f"adelay={ms}|{ms}[s{k}];")
        amix.append(f"[s{k}]")
        idx += 1
    mus = plan.get("music")
    if mus and not MUSIC_ALLOWED:
        print("  ! background music skipped: the user turned music off")
        mus = None
    if mus and mus.get("file"):
        inputs += ["-stream_loop", "-1", "-i", mus["file"]]
        fc += (f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{total:.3f},"
               f"volume={float(mus.get('gain_db', -20))}dB[mus];")
        amix.append("[mus]")
        idx += 1
    fc += ("".join(amix) + f"amix=inputs={len(amix)}:normalize=0:duration=first,"
           f"loudnorm=I=-14:TP=-1.0:LRA=11,aresample=48000[aout]")
    out_abs = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    with open(os.path.join(work, "final_filter.txt"), "w", encoding="utf-8") as f:
        f.write(fc)
    if caps.get("nvenc"):
        venc = ["-c:v", "h264_nvenc", "-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", "19", "-b:v", "0",
                "-maxrate", "30M", "-bufsize", "60M", "-profile:v", "high", "-spatial-aq", "1"]
    else:
        venc = ["-c:v", "libx264", "-preset", "slow", "-crf", "17", "-profile:v", "high", "-tune", "film"]
    tail = ["-filter_complex", fc, "-map", "[vout]", "-map", "[aout]", "-t", f"{total:.3f}"] + venc + [
        "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out_abs]
    try:
        if a.quality != "original":
            tail[tail.index("-preset")+1] = "p3" if caps.get("nvenc") else "veryfast"
        run(["ffmpeg", "-y", "-v", "error", "-progress", "encode.txt"] + hw_args + inputs + tail, cwd=work)
    except RuntimeError as e:
        if not hw_args and not caps.get("nvenc"):
            raise
        print(f"  GPU path failed, retrying on CPU:\n{str(e)[-400:]}")
        fc_cpu = re.sub(r"format=yuv420p,hwupload,nlmeans_opencl=([^,]+),hwdownload,format=yuv420p",
                        r"nlmeans=\1", fc)
        venc_cpu = ["-c:v", "libx264", "-preset", "slow", "-crf", "17", "-profile:v", "high", "-tune", "film"]
        tail = ["-filter_complex", fc_cpu, "-map", "[vout]", "-map", "[aout]", "-t", f"{total:.3f}"] + venc_cpu + \
            tail[tail.index("-pix_fmt"):]
        if a.quality != "original":
            tail[tail.index("-preset")+1] = "veryfast"
        run(["ffmpeg", "-y", "-v", "error", "-progress", "encode.txt"] + inputs + tail, cwd=work)
    fin = probe(out_abs)
    print(f"done -> {out_abs}  {fin['width']}x{fin['height']} {fin['duration']:.2f}s")
    if cues:
        cue_path = os.path.splitext(out_abs)[0] + ".cues.txt"
        with open(cue_path, "w", encoding="utf-8") as f:
            f.write(f"Editor cues for {os.path.basename(out_abs)}: nothing below is in the video; add your own\n")
            for c in sorted(cues, key=lambda c: c["t"]):
                cap = next((x["text"] for x in plan.get("captions", [])
                            if float(x["t"]) <= c["t"] + 0.05 < float(x["end"]) + 0.05), "")
                f.write(f"{int(c['t'] // 60)}:{c['t'] % 60:05.2f}  {c['beat']:<26} add: {c['add']:<38} caption: {cap}\n")
        print(f"cues -> {cue_path}")
    if not a.keep:
        for p in segs:
            os.remove(p)


if __name__ == "__main__":
    main()

