#!/usr/bin/env python3
"""Optional AI upscaling of a pack's satellite tiles: one extra zoom level.

Takes the finished satellite tiles at the finest level (maps/atlas/tiles/<id>/sat/<z>/...)
and makes the next level (<z+1>) with Real-ESRGAN (realesrgan-x4plus) through
realesrgan-ncnn-vulkan, a standalone program that runs on any Vulkan GPU: AMD, NVIDIA
and Intel alike. The tiles are upscaled in overlapping blocks so no seams show, at 4x,
then brought down to 2x for a clean, detailed result.

The extra detail is invented by the AI model: it looks sharper, but it is not
information from the map. Typical cost for a 16 km map (zoom 6 -> 7): 16,384 more tiles,
about 250-350 MB, and 10-40 minutes on a mid-range GPU.

    python sat_upscale.py <pack tiles folder (tiles/<id>)> [--from-zoom 6] [--upscaler <exe>]

If the upscaler isn't installed it is downloaded once (Windows, ~47 MB, from the
Real-ESRGAN releases on GitHub) into tools/MapExporter/upscaler/. If no Vulkan GPU can
run it, nothing is changed and the pack keeps its normal satellite tiles.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
UPSCALER_DIR = os.path.join(HERE, "upscaler")
WIN_URL = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip"
WIN_SHA256 = "abc02804e17982a3be33675e4d471e91ea374e65b70167abc09e31acb412802d"
MODEL = "realesrgan-x4plus"
BLOCK = 4      # source tiles per block side (4 x 256 = 1024 px)
PAD = 16       # source pixels of neighbouring tiles around each block, cut off afterwards
BATCH = 16     # blocks per upscaler run (keeps temporary files small)


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def exe_name():
    return "realesrgan-ncnn-vulkan.exe" if os.name == "nt" else "realesrgan-ncnn-vulkan"


def find_upscaler(given=None, download=True):
    """Path of realesrgan-ncnn-vulkan, downloading it on Windows when missing. Raises RuntimeError."""
    cands = [given] if given else []
    cands += [os.path.join(UPSCALER_DIR, exe_name()), shutil.which("realesrgan-ncnn-vulkan") or ""]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    if given:
        raise RuntimeError(f"upscaler not found at {given}")
    if not download or os.name != "nt":
        raise RuntimeError("realesrgan-ncnn-vulkan is not installed. Download it from "
                           "https://github.com/xinntao/Real-ESRGAN/releases and put it in " + UPSCALER_DIR)
    os.makedirs(UPSCALER_DIR, exist_ok=True)
    zpath = os.path.join(UPSCALER_DIR, "realesrgan-ncnn-vulkan.zip")
    log("Satellite upscale: downloading Real-ESRGAN (about 47 MB, once)")
    urllib.request.urlretrieve(WIN_URL, zpath)
    h = hashlib.sha256()
    with open(zpath, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != WIN_SHA256:
        os.remove(zpath)
        raise RuntimeError("the downloaded upscaler did not match its known checksum, so it was not used")
    with zipfile.ZipFile(zpath) as z:
        for n in z.namelist():
            if n.endswith((".exe", ".dll")) or n.startswith("models/" + MODEL):
                z.extract(n, UPSCALER_DIR)
    os.remove(zpath)
    return os.path.join(UPSCALER_DIR, exe_name())


def _tile(root, z, x, y, n):
    x, y = min(max(x, 0), n - 1), min(max(y, 0), n - 1)
    with Image.open(os.path.join(root, str(z), str(x), f"{y}.jpg")) as im:
        return im.convert("RGB")


def _block_image(root, z, bx, by, n):
    """BLOCK x BLOCK tiles plus PAD pixels of their neighbours (edge tiles repeat at the map edge)."""
    side = BLOCK * 256
    img = Image.new("RGB", (side + 2 * PAD, side + 2 * PAD))
    x0, y0 = bx * BLOCK, by * BLOCK
    for ty in range(y0 - 1, y0 + BLOCK + 1):
        for tx in range(x0 - 1, x0 + BLOCK + 1):
            px, py = (tx - x0) * 256 + PAD, (ty - y0) * 256 + PAD
            if px + 256 <= 0 or py + 256 <= 0 or px >= side + 2 * PAD or py >= side + 2 * PAD:
                continue
            img.paste(_tile(root, z, tx, ty, n), (px, py))
    return img


def _run(exe, src, dst, gpu=None):
    cmd = [exe, "-i", src, "-o", dst, "-n", MODEL, "-s", "4", "-f", "png"]
    if gpu is not None:
        cmd += ["-g", str(gpu)]
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000  # no console window
    p = subprocess.run(cmd, cwd=os.path.dirname(exe) or None, capture_output=True, text=True, errors="replace", **kw)
    return p.returncode, (p.stderr or "") + (p.stdout or "")


def upscale_sat(sat_root, from_zoom=6, upscaler=None, quality=90, report=None, gpu=None):
    """Write sat/<from_zoom+1>/ from sat/<from_zoom>/. Returns the new finest zoom, or from_zoom if skipped."""
    rep = report if report is not None else []
    note = ("Satellite zoom {z}: AI upscaled 2x with Real-ESRGAN ({m}). The extra detail is made up by the AI "
            "model; it is not information from the map.")
    n = 2 ** from_zoom
    if not os.path.isdir(os.path.join(sat_root, str(from_zoom))):
        rep.append("Satellite upscale skipped: no satellite tiles to upscale.")
        return from_zoom
    try:
        exe = find_upscaler(upscaler)
    except Exception as e:
        rep.append(f"Satellite upscale skipped: {e}")
        log(f"Satellite upscale skipped: {e}")
        return from_zoom
    z1 = from_zoom + 1
    out_dir = os.path.join(sat_root, str(z1))
    nb = (n + BLOCK - 1) // BLOCK
    blocks = [(bx, by) for by in range(nb) for bx in range(nb)]
    tmp = tempfile.mkdtemp(prefix="pa_upscale_")
    t0 = time.time()
    done = 0
    try:
        for i in range(0, len(blocks), BATCH):
            part = blocks[i:i + BATCH]
            src, dst = os.path.join(tmp, "in"), os.path.join(tmp, "out")
            for d in (src, dst):
                shutil.rmtree(d, ignore_errors=True)
                os.makedirs(d)
            for bx, by in part:
                _block_image(sat_root, from_zoom, bx, by, n).save(os.path.join(src, f"{bx}_{by}.png"))
            code, msg = _run(exe, src, dst, gpu)
            got = [b for b in part if os.path.exists(os.path.join(dst, f"{b[0]}_{b[1]}.png"))]
            if len(got) < len(part):
                tail = " ".join(msg.strip().splitlines()[-3:])[:300]
                why = ("no Vulkan GPU could run it" if any(k in msg.lower() for k in ("vkcreate", "gpu", "vulkan"))
                       else f"the upscaler stopped (exit code {code})")
                raise RuntimeError(f"{why}: {tail}" if tail else why)
            for bx, by in part:
                with Image.open(os.path.join(dst, f"{bx}_{by}.png")) as up:
                    up = up.convert("RGB")
                    side = BLOCK * 256 * 2
                    half = up.resize((up.width // 2, up.height // 2), Image.LANCZOS)
                    core = half.crop((PAD * 2, PAD * 2, PAD * 2 + side, PAD * 2 + side))
                for ty in range(BLOCK * 2):
                    for tx in range(BLOCK * 2):
                        X, Y = bx * BLOCK * 2 + tx, by * BLOCK * 2 + ty
                        if X >= 2 * n or Y >= 2 * n:
                            continue
                        p = os.path.join(out_dir, str(X), f"{Y}.jpg")
                        os.makedirs(os.path.dirname(p), exist_ok=True)
                        core.crop((tx * 256, ty * 256, tx * 256 + 256, ty * 256 + 256)).save(
                            p, quality=quality, subsampling=0, optimize=True)
            done += len(part)
            el = time.time() - t0
            log(f"Satellite upscale: {done}/{len(blocks)} blocks ({el / 60:.0f} min, about "
                f"{el / done * (len(blocks) - done) / 60:.0f} min left)")
    except Exception as e:
        shutil.rmtree(out_dir, ignore_errors=True)
        rep.append(f"Satellite upscale skipped: {e}. The pack keeps its normal satellite tiles (zoom 0-{from_zoom}).")
        log(f"Satellite upscale skipped: {e}")
        return from_zoom
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    rep.append(note.format(z=z1, m=MODEL) + f" {4 * n * n} tiles, {(time.time() - t0) / 60:.0f} min.")
    log(f"Satellite upscale: zoom {z1} done")
    return z1


def main():
    ap = argparse.ArgumentParser(description="Add an AI-upscaled zoom level to a pack's satellite tiles.")
    ap.add_argument("tiles", help="the pack's tiles/<id> folder (holding sat/)")
    ap.add_argument("--from-zoom", type=int, default=6)
    ap.add_argument("--upscaler", help="path to realesrgan-ncnn-vulkan(.exe)")
    ap.add_argument("--gpu", type=int, help="GPU number when there are several (default: the upscaler's choice)")
    ap.add_argument("--quality", type=int, default=90)
    a = ap.parse_args()
    rep = []
    upscale_sat(os.path.join(a.tiles, "sat"), a.from_zoom, a.upscaler, a.quality, rep, a.gpu)
    print("\n".join(rep))


if __name__ == "__main__":
    main()
