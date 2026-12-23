"""Shared helpers for the Cutroom clipping pipeline."""
import glob
import json
import os
import subprocess
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(SKILL_DIR, "assets")
FONT_DIR = os.path.join(ASSETS, "fonts")
SFX_DIR = os.path.join(ASSETS, "sfx")
LUT_DIR = os.path.join(ASSETS, "luts")
W, H, FPS = 1080, 1920, 60          # compositing canvas (captions are authored in this space)
OUT_W, OUT_H = 1080, 1920           # final delivery: 1080p 9:16 @ 60 fps
# Preserve the original soundtrack. Editorial cues are written separately.
SFX_ENABLED = False
SFX_ALLOWED = set()
MUSIC_ALLOWED = False
# Colour flashes (red/white/green/black, incl. the white flash of "flash" transitions): OFF. The user adds
# flashes themselves. render.py draws none and instead writes <output>.cues.txt listing each planned flash
# beat (colour + meaning + suggested SFX) so the user can drop their own flash/SFX there in seconds.
FLASHES_ENABLED = False

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _add_cuda_dlls():
    """pip-installed nvidia-cublas / cudnn wheels keep their DLLs in site-packages/nvidia/*/bin."""
    if os.name != "nt":
        return
    for base in sys.path:
        for d in glob.glob(os.path.join(base, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            except OSError:
                pass


def whisper_model(name="small", cpu=False):
    """faster-whisper on the GPU (float16) when CUDA works, else CPU int8. Returns (model, device)."""
    from faster_whisper import WhisperModel
    bundled = os.path.join(SKILL_DIR, "model")
    if name == "small" and os.path.isfile(os.path.join(bundled, "model.bin")):
        name = bundled
    if not cpu:
        _add_cuda_dlls()
        try:
            import ctranslate2
            if ctranslate2.get_cuda_device_count() > 0:
                m = WhisperModel(name, device="cuda", compute_type="float16")
                return m, "cuda"
        except Exception as e:  # missing cuDNN/cuBLAS etc.
            print(f"  (GPU whisper unavailable, using CPU: {str(e)[:120]})")
    return WhisperModel(name, device="cpu", compute_type="int8"), "cpu"


def run(cmd, cwd=None, quiet=True):
    """Run a command; raise with stderr tail on failure."""
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"Command failed ({r.returncode}): {' '.join(map(str, cmd))[:400]}\n{r.stderr[-3000:]}")
    if not quiet:
        print(r.stdout)
    return r.stdout


def probe(path):
    out = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path])
    info = json.loads(out)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    fr = v.get("avg_frame_rate", "30/1") if v else "30/1"
    num, den = (fr.split("/") + ["1"])[:2]
    fps = float(num) / float(den) if float(den) else 30.0
    return {
        "duration": float(info["format"].get("duration", 0)),
        "width": int(v["width"]) if v else 0,
        "height": int(v["height"]) if v else 0,
        "fps": fps,
        "has_audio": a is not None,
    }


_GPU_CACHE = os.path.join(ASSETS, ".gpu.json")


def gpu_caps(refresh=False):
    """Find the best OpenCL device (NVIDIA > AMD > other > Intel) and whether NVENC works.
    Cached in assets/.gpu.json. Returns {"opencl": "1.0" | None, "name": str, "nvenc": bool}."""
    if not refresh and os.path.exists(_GPU_CACHE):
        try:
            return load_json(_GPU_CACHE)
        except Exception:
            pass
    import re
    found = []
    for idx in ("0.0", "1.0", "2.0", "0.1", "1.1"):
        r = subprocess.run(["ffmpeg", "-hide_banner", "-v", "verbose", "-init_hw_device", f"opencl=gpu:{idx}",
                            "-f", "lavfi", "-i", "nullsrc=s=64x64:d=0.05", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        m = re.search(rf"{re.escape(idx)}: ([^\n]+)", r.stderr)
        if m and "Failed" not in r.stderr:
            found.append((idx, m.group(1).strip()))

    def rank(name):
        n = name.lower()
        return 0 if "nvidia" in n else 1 if ("amd" in n or "radeon" in n) else 3 if "intel" in n else 2
    found.sort(key=lambda f: rank(f[1]))
    nv = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=256x256:d=0.2", "-c:v", "h264_nvenc",
                         "-f", "null", "-"], capture_output=True).returncode == 0
    caps = {"opencl": found[0][0] if found else None, "name": found[0][1] if found else None, "nvenc": nv,
            "all": found}
    try:
        save_json(caps, _GPU_CACHE)
    except Exception:
        pass
    return caps


def decode_pcm(path, sr=16000, start=None, dur=None):
    """Decode mono float32 PCM via ffmpeg (avoids faster-whisper's PyAV decoder)."""
    import numpy as np
    cmd = ["ffmpeg", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return np.frombuffer(raw, np.float32).copy()


def load_json(p):
    with open(p, encoding="utf-8-sig") as f:  # tolerate BOM (PowerShell writes one)
        return json.load(f)


def save_json(obj, p):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
