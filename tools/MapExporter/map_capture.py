#!/usr/bin/env python3
"""Patch Atlas Map Capture: satellite imagery from top-down in-game screenshots.

The map's satellite layer is photographed in the game, not read from its files. DayZ runs
offline on a small mission (map-capture/init.c) that hides the HUD, fixes the time (midday)
and weather (clear, no fog) and holds a camera pointing straight down. This script steps the
camera across a grid that covers the map, takes a screenshot of the game window at each
point, and later stitches the shots into XYZ tiles in the same layout as the official maps'
`sat` layer:

    maps/atlas/tiles/<id>/sat/{z}/{x}/{y}.jpg

Each shot is a perspective picture, so it is ortho-rectified with the terrain heights from
the Map Exporter (height_cm.asc) before stitching: every output pixel is projected into the
shot that covers it, using the ground height under it. Neighbouring shots are blended over a
narrow band at their shared edge.

Commands
  capture   take the screenshots (resumable: shots already saved are skipped)
  preview   stitch an area of the captures into one image, to check it
  tiles     write the sat tiles (build_atlas_pack.py --sat-from-captures does this for a pack)
  check     check the shots (qa/report.html, qa/retake.txt)
  review    the whole map in the browser: click the squares that look wrong to mark them for retaking
  retake    set the marked shots aside; the next capture run takes just those again

Examples
  py -3 map_capture.py capture --export Exports\\chernarusplus --launch
  py -3 map_capture.py capture --export Exports\\chernarusplus --area 6000 1800 7000 2800 --out captures\\test --launch
  py -3 map_capture.py preview --captures Exports\\chernarusplus\\captures --area 6000 1800 7000 2800 --out preview.jpg
  py -3 build_atlas_pack.py Exports\\chernarusplus --tiles --sat-from-captures Exports\\chernarusplus\\captures

While a capture runs, keep the DayZ window uncovered (anything over it ends up in the shots).
Create STOP.txt in the captures folder, or press Ctrl+C, to stop; run the same command again
to carry on. Windowed or borderless mode only: exclusive fullscreen can give black shots.
"""
import argparse
import ctypes
import datetime
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from ctypes import wintypes

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

TOOL_VERSION = "map_capture 1"
STITCH_VERSION = "map_capture stitch 3 (overlap alignment, brightness matching, sea glint)"
REGISTER_VERSION = 1
MISSION_TEMPLATE = os.path.join(HERE, "map-capture", "init.c")
FILL = (46, 58, 52)          # same as sat_tiles.py: where there is no imagery

if os.name == "nt":
    user32 = ctypes.windll.user32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # real pixel sizes on scaled displays
    except Exception:
        user32.SetProcessDPIAware()
else:
    user32 = None

ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002


LOG_FILE = None


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    if LOG_FILE:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")


# --------------------------------------------------------------------------- the game

def profile_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "DayZ")


def find_game_dir(given=None):
    cands = [given] if given else []
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    cands.append(os.path.join(pf86, "Steam", "steamapps", "common", "DayZ"))
    vdf = os.path.join(pf86, "Steam", "steamapps", "libraryfolders.vdf")
    if os.path.exists(vdf):
        import re
        with open(vdf, encoding="utf-8", errors="replace") as f:
            for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                cands.append(os.path.join(m.group(1).replace("\\\\", "\\"), "steamapps", "common", "DayZ"))
    for c in cands:
        if c and os.path.exists(os.path.join(c, "DayZ_x64.exe")):
            return c
    return None


def file_version(path):
    """Windows file version of an exe, e.g. '1.29.162510', or None."""
    try:
        ver = ctypes.windll.version
        n = ver.GetFileVersionInfoSizeW(path, None)
        if not n:
            return None
        buf = ctypes.create_string_buffer(n)
        ver.GetFileVersionInfoW(path, 0, n, buf)
        p = ctypes.c_void_p()
        ln = wintypes.UINT()
        ver.VerQueryValueW(buf, "\\", ctypes.byref(p), ctypes.byref(ln))

        class VSFixed(ctypes.Structure):
            _fields_ = [(k, wintypes.DWORD) for k in ("sig", "struc", "fvMS", "fvLS", "pvMS", "pvLS",
                                                      "mask", "flags", "os", "type", "sub", "dMS", "dLS")]
        v = ctypes.cast(p, ctypes.POINTER(VSFixed)).contents
        return f"{v.fvMS >> 16}.{v.fvMS & 0xffff}.{v.fvLS >> 16}.{v.fvLS & 0xffff}"
    except Exception:
        return None


def git_commit():
    try:
        r = subprocess.run(["git", "-C", HERE, "rev-parse", "--short=10", "HEAD"], capture_output=True, text=True, timeout=10)
        dirty = subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--", "."], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() + ("+local changes" if dirty.stdout.strip() else "") if r.returncode == 0 else None
    except Exception:
        return None


def find_dayz_window():
    found = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            t = buf.value.strip().lower()
            if t == "dayz" or t.startswith("dayz ("):
                found.append(hwnd)
        return True

    user32.EnumWindows(proto(cb), 0)
    return found[0] if found else None


def client_box(hwnd):
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return (pt.x, pt.y, pt.x + rect.right, pt.y + rect.bottom)


def bring_to_front(hwnd):
    if user32.GetForegroundWindow() == hwnd:
        return True
    for _ in range(3):
        user32.ShowWindow(hwnd, 5)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.7)
        if user32.GetForegroundWindow() == hwnd:
            time.sleep(0.5)
            return True
    return False


def dayz_running():
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq DayZ_x64.exe"], capture_output=True, text=True)
    return "DayZ_x64.exe" in r.stdout


class Grabber:
    def __init__(self):
        import mss
        self.sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()

    def grab(self, box):
        l, t, r, b = box
        shot = self.sct.grab({"left": l, "top": t, "width": r - l, "height": b - t})
        return np.frombuffer(shot.rgb, np.uint8).reshape(shot.height, shot.width, 3)


def small_gray(a):
    return np.asarray(Image.fromarray(a).convert("L").resize((160, 90), Image.BILINEAR), np.float32)


# --------------------------------------------------------------------------- terrain heights

class Ground:
    """Ground (or water surface) height anywhere on the map, from the exporter's height grid."""

    def __init__(self, export_folder, cache_dir=None):
        cache = os.path.join(cache_dir, "heights.npz") if cache_dir else None
        if cache and os.path.exists(cache):
            d = np.load(cache)
            self.h, self.cell, self.size = d["h"], float(d["cell"]), float(d["size"])
        else:
            from build_atlas_pack import Export
            exp = Export(os.path.abspath(export_folder))
            h, cell = exp.heights()
            self.h, self.cell, self.size = h.astype(np.float32), float(cell), float(exp.size)
            if cache:
                os.makedirs(cache_dir, exist_ok=True)
                np.savez_compressed(cache, h=self.h, cell=self.cell, size=self.size)
        self.raw = self.h                    # below 0 = sea bed
        self.h = np.maximum(self.h, 0.0)     # the sea: its surface is what the camera sees
        self.n = self.h.shape[0]

    def at(self, x, z):
        """Bilinear height at world x, z (arrays). Row r, column c is at x=(c+.5)*cell, z=size-(r+.5)*cell."""
        return self._interp(self.h, x, z)

    def at_raw(self, x, z):
        """Like at(), but the sea bed instead of the sea surface (negative under the sea)."""
        return self._interp(self.raw, x, z)

    def _interp(self, h, x, z):
        c = np.clip(np.asarray(x, np.float64) / self.cell - 0.5, 0, self.h.shape[1] - 1.001)
        r = np.clip((self.size - np.asarray(z, np.float64)) / self.cell - 0.5, 0, self.n - 1.001)
        c0, r0 = np.floor(c).astype(np.int64), np.floor(r).astype(np.int64)
        fc, fr = (c - c0).astype(np.float32), (r - r0).astype(np.float32)
        top = h[r0, c0] * (1 - fc) + h[r0, c0 + 1] * fc
        bot = h[r0 + 1, c0] * (1 - fc) + h[r0 + 1, c0 + 1] * fc
        return top * (1 - fr) + bot * fr

    def max_in(self, x0, z0, x1, z1):
        c0 = int(max(0, x0 / self.cell - 1)); c1 = int(min(self.h.shape[1], x1 / self.cell + 2))
        r0 = int(max(0, (self.size - z1) / self.cell - 1)); r1 = int(min(self.n, (self.size - z0) / self.cell + 2))
        if c1 <= c0 or r1 <= r0:
            return float(self.at(np.array([(x0 + x1) / 2]), np.array([(z0 + z1) / 2]))[0])
        return float(self.h[r0:r1, c0:c1].max())

    def min_in(self, x0, z0, x1, z1):
        xs, zs = np.meshgrid(np.linspace(x0, x1, 24), np.linspace(z0, z1, 24))
        return float(self.at(xs, zs).min())

    def mean_in(self, x0, z0, x1, z1):
        xs, zs = np.meshgrid(np.linspace(x0, x1, 24), np.linspace(z0, z1, 24))
        return float(self.at(xs, zs).mean())


def shot_height(ground, x0, z0, cell, alt, fov, W, H, max_range=1550.0, min_alt=300.0):
    """Camera height for the shot of the cell at x0, z0.

    Normally the camera sits `alt` metres above the highest ground in the cell. On a hill the
    low corners of the picture then end up more than ~1.6 km away, and DayZ stops drawing trees
    beyond that, so the corners come out bare. In that case the camera is lowered until the
    farthest corner of the picture is within `max_range` metres, but never below `min_alt`
    above the highest ground. Returns (camera y, farthest slant range in metres)."""
    cx, cz = x0 + cell / 2, z0 + cell / 2
    hi = ground.max_in(x0, z0, x0 + cell, z0 + cell)
    gc = ground.mean_in(cx - cell / 2, cz - cell / 2, cx + cell / 2, cz + cell / 2)
    lo = ground.min_in(cx - cell, cz - cell, cx + cell, cz + cell)
    # horizontal reach of the picture's corner per metre of height (vertical fov, picture aspect)
    k = math.tan(fov / 2) * math.sqrt(1 + (W / H) ** 2)

    def far(y):
        d = max(0.0, (y - gc)) * k          # horizontal distance to the far corner
        return math.hypot(d, y - lo)        # slant distance, from the camera to the lowest ground

    y = hi + alt
    if far(y) <= max_range:
        return y, far(y)
    floor = hi + min_alt
    lo_y, hi_y = min(floor, y), y
    for _ in range(40):                     # bisect: far() rises with y
        mid = (lo_y + hi_y) / 2
        if far(mid) <= max_range:
            lo_y = mid
        else:
            hi_y = mid
    y = max(floor, lo_y)
    return y, far(y)


# --------------------------------------------------------------------------- talking to the mission

class Mission:
    def __init__(self, prof):
        self.cmd = os.path.join(prof, "pa_mapcap_cmd.txt")
        self.ready = os.path.join(prof, "pa_mapcap_ready.txt")
        self.alive = os.path.join(prof, "pa_mapcap_alive.txt")
        self.logf = os.path.join(prof, "pa_mapcap_log.txt")
        self.seq = int(time.time()) % 100000 * 10

    def is_alive(self, within=15):
        return os.path.exists(self.alive) and time.time() - os.path.getmtime(self.alive) < within

    def clear(self):
        for p in (self.cmd, self.ready):
            if os.path.exists(p):
                os.remove(p)

    def shot(self, x, y, z, fov, settle, eye, view=2000.0, timeout=90):
        """Move the camera; returns the mission's ready line as a dict, or None on timeout."""
        self.seq += 1
        seq = str(self.seq)
        if os.path.exists(self.ready):
            os.remove(self.ready)
        tmp = self.cmd + ".tmp"
        with open(tmp, "w") as f:
            f.write(f"shot|{seq}|{x:.3f}|{y:.3f}|{z:.3f}|{fov:.6f}|{settle:.2f}|{eye:.6f}|{view:.0f}\n")
        os.replace(tmp, self.cmd)
        t0 = time.time()
        while time.time() - t0 < timeout:
            time.sleep(0.05)
            if os.path.exists(self.ready):
                try:
                    with open(self.ready) as f:
                        parts = f.read().strip().split("|")
                except OSError:
                    continue
                if len(parts) >= 7 and parts[0] == seq:
                    return {"x": float(parts[1]), "y": float(parts[2]), "z": float(parts[3]), "fov": float(parts[4]),
                            "groundY": float(parts[5]), "eyeAccom": float(parts[6])}
        return None

    def done_with_shot(self):
        if os.path.exists(self.ready):
            os.remove(self.ready)

    def quit(self):
        with open(self.cmd, "w") as f:
            f.write("quit\n")


def launch_game(game_dir, mission_dir, mods):
    args = [os.path.join(game_dir, "DayZ_x64.exe"), f"-mission={mission_dir}", "-window", "-nosplash", "-nopause", "-skipIntro"]
    if mods:
        args.append(f"-mod={mods}")
    log("Starting DayZ offline: " + " ".join(args[1:]))
    subprocess.Popen(args, cwd=game_dir)


def wait_for_mission(m, minutes=6):
    t0 = time.time()
    while time.time() - t0 < minutes * 60:
        if m.is_alive(6) and find_dayz_window():
            return True
        time.sleep(2)
    return False


# --------------------------------------------------------------------------- image helpers

def phase_shift(a, b):
    """Content shift (du, dv) in pixels from image a to image b (2-D float arrays)."""
    h, w = a.shape
    win = np.outer(np.hanning(h), np.hanning(w)).astype(np.float32)
    A = np.fft.rfft2((a - a.mean()) * win)
    B = np.fft.rfft2((b - b.mean()) * win)
    R = B * np.conj(A)
    R /= np.abs(R) + 1e-6
    r = np.fft.irfft2(R, s=(h, w))
    py, px = np.unravel_index(np.argmax(r), r.shape)

    def sub(c, m, n):
        return 0.5 * (m - n) / (m - 2 * c + n) if (m - 2 * c + n) != 0 else 0.0
    dy = py + sub(r[py, px], r[(py - 1) % h, px], r[(py + 1) % h, px])
    dx = px + sub(r[py, px], r[py, (px - 1) % w], r[py, (px + 1) % w])
    if dy > h / 2:
        dy -= h
    if dx > w / 2:
        dx -= w
    peak = float(r[py, px])
    return float(dx), float(dy), peak


def gray(a):
    return a.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)


def bilinear(img, u, v):
    """Sample img (H, W, 3 uint8) at float pixel positions; returns (N, 3) float32 and a valid mask."""
    H, W = img.shape[:2]
    valid = (u >= 0) & (v >= 0) & (u <= W - 1) & (v <= H - 1)
    u = np.clip(u, 0, W - 1.001)
    v = np.clip(v, 0, H - 1.001)
    u0 = u.astype(np.int64); v0 = v.astype(np.int64)
    fu = (u - u0)[:, None].astype(np.float32); fv = (v - v0)[:, None].astype(np.float32)
    a = img[v0, u0].astype(np.float32); b = img[v0, u0 + 1].astype(np.float32)
    c = img[v0 + 1, u0].astype(np.float32); d = img[v0 + 1, u0 + 1].astype(np.float32)
    out = (a * (1 - fu) + b * fu) * (1 - fv) + (c * (1 - fu) + d * fu) * fv
    return out, valid


# --------------------------------------------------------------------------- capture

def plan_cells(area, cell, size):
    x0, z0, x1, z1 = area
    i0, i1 = int(math.floor(x0 / cell)), int(math.ceil(x1 / cell))
    j0, j1 = int(math.floor(z0 / cell)), int(math.ceil(z1 / cell))
    cells = []
    for n, j in enumerate(range(j1 - 1, j0 - 1, -1)):          # north to south, snaking
        row = list(range(i0, i1))
        if n % 2:
            row.reverse()
        cells += [(i, j) for i in row]
    return cells


def shot_name(i, j):
    return f"r{j:03d}_c{i:03d}.jpg"


def read_shots(folder):
    shots = {}
    p = os.path.join(folder, "shots.jsonl")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    s = json.loads(line)
                    if os.path.exists(os.path.join(folder, "shots", s["file"])):
                        shots[(s["i"], s["j"])] = s
    return shots


def take_frame(grabber, hwnd, min_wait, max_wait, still=1.2):
    """Grab frames until they stop changing (streaming finished), then return the last one."""
    time.sleep(min_wait)
    box = client_box(hwnd)
    prev = grabber.grab(box)
    pg = small_gray(prev)
    t0 = time.time()
    calm = 0
    while time.time() - t0 < max_wait:
        time.sleep(0.35)
        cur = grabber.grab(box)
        cg = small_gray(cur)
        calm = calm + 1 if float(np.abs(cg - pg).mean()) < still else 0
        prev, pg = cur, cg
        if calm >= 3:
            break
    return prev


def calibrate(m, grabber, hwnd, ground, x, z, alt, fov, settle, d=60.0):
    """Measure how ground offsets map to pixels: returns M (2x2, pixels per metre at 1 m depth),
    from shots moved east and north by d metres, plus the automatic exposure the game used."""
    gy = ground.max_in(x - 300, z - 300, x + 300, z + 300)
    y = gy + alt
    frames, eyes = [], []
    for dx, dz in ((0, 0), (d, 0), (0, d)):
        r = m.shot(x + dx, y, z + dz, fov, settle, -1)
        if not r:
            raise RuntimeError("The game did not answer during calibration.")
        frames.append(take_frame(grabber, hwnd, 1.5, 12))
        eyes.append(r["eyeAccom"])
        m.done_with_shot()
    H, W = frames[0].shape[:2]
    depth = y - ground.mean_in(x - 200, z - 200, x + 200, z + 200)
    g = [gray(f) for f in frames]
    ue, ve, pe = phase_shift(g[0], g[1])
    un, vn, pn = phase_shift(g[0], g[2])
    # a fixed ground point moves by -d in the camera's frame, so shift = M @ (-d, 0) / depth
    M = np.array([[-ue, -un], [-ve, -vn]], np.float64) * depth / d
    return M, {"east": [ue, ve, pe], "north": [un, vn, pn], "depth": depth, "size": [W, H], "eyeAccomAuto": eyes,
               "at": [x, z], "cameraY": y, "fov": fov}


def calibration_spot(ground, area):
    """A point in the area with land all around (moving sea waves spoil the image matching)."""
    x0, z0, x1, z1 = area
    best, best_score = ((x0 + x1) / 2, (z0 + z1) / 2), -1.0
    for fx in np.linspace(0.1, 0.9, 9):
        for fz in np.linspace(0.1, 0.9, 9):
            x, z = x0 + fx * (x1 - x0), z0 + fz * (z1 - z0)
            xs, zs = np.meshgrid(np.linspace(x - 450, x + 450, 31), np.linspace(z - 250, z + 250, 17))
            h = ground.at(xs, zs)
            land = float((h > 1.0).mean())
            score = land - 0.05 * math.hypot(fx - 0.5, fz - 0.5)
            if score > best_score:
                best, best_score = (x, z), score
    return best


def cmd_capture(a):
    out = os.path.abspath(a.out or os.path.join(a.export, "captures"))
    os.makedirs(os.path.join(out, "shots"), exist_ok=True)
    global LOG_FILE
    LOG_FILE = os.path.join(out, "capture-log.txt")
    stop_file = os.path.join(out, "STOP.txt")
    if os.path.exists(stop_file):
        os.remove(stop_file)
    ground = Ground(a.export, out)
    size = ground.size
    from build_atlas_pack import Export
    exp = Export(os.path.abspath(a.export))
    world = exp.world
    area = a.area or [0, 0, size, size]
    cells = plan_cells(area, a.cell, size)
    shots = read_shots(out)
    todo = [c for c in cells if c not in shots]
    log(f"{world}: {len(cells)} shots of {a.cell:g} m cover the area; {len(cells) - len(todo)} already saved, {len(todo)} to take.")

    game_dir = find_game_dir(a.game)
    if not game_dir:
        sys.exit("DayZ_x64.exe not found. Give the game folder with --game.")
    mission_dir = os.path.join(out, "mission", f"PAMapCapture.{world}")
    os.makedirs(mission_dir, exist_ok=True)
    shutil.copyfile(MISSION_TEMPLATE, os.path.join(mission_dir, "init.c"))

    meta_path = os.path.join(out, "capture.json")
    meta = {}
    if os.path.exists(meta_path):
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
    game_exe = os.path.join(game_dir, "DayZ_x64.exe")
    meta.update({
        "schema": "PatchAtlasMapCapture/1",
        "method": "Top-down in-game screenshots",
        "detail": "DayZ client, offline mission (map-capture/init.c), static camera looking straight down; "
                  "HUD hidden, midday 15 June, clear sky, no fog or rain; screenshots of the game window",
        "world": world, "worldSizeMetres": size, "area": area,
        "cellMetres": a.cell, "altitudeMetres": a.alt, "targetMetresPerPixel": a.gsd,
        "gameVersion": file_version(game_exe), "tool": TOOL_VERSION, "toolCommit": git_commit(),
        "mods": a.mods or "",
    })
    meta.setdefault("started", datetime.datetime.now().astimezone().isoformat(timespec="seconds"))
    meta.setdefault("sessions", [])
    meta["sessions"].append({"start": datetime.datetime.now().astimezone().isoformat(timespec="seconds")})

    m = Mission(profile_dir())
    if not todo and not a.recalibrate:
        log("Nothing left to capture.")
        return
    if not (m.is_alive() and find_dayz_window()):
        if not a.launch:
            sys.exit("The capture mission isn't running. Add --launch, or start DayZ with "
                     f"-mission=\"{mission_dir}\" -window first.")
        if dayz_running():
            sys.exit("DayZ is running but not on the capture mission. Close it, then run this again.")
        m.clear()
        launch_game(game_dir, mission_dir, a.mods)
        if not wait_for_mission(m):
            sys.exit(f"The capture mission did not start within 6 minutes. See {m.logf} and the DayZ log.")
    time.sleep(3)
    hwnd = find_dayz_window()
    if not bring_to_front(hwnd):
        log("Could not bring DayZ to the front; carrying on, but keep its window uncovered.")
    box = client_box(hwnd)
    W, H = box[2] - box[0], box[3] - box[1]
    log(f"DayZ window: {W} x {H} pixels.")
    grabber = Grabber()
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)

    cal = meta.get("calibration")
    keep_fov = bool(cal and a.recalibrate and cal.get("size") == [W, H] and shots)
    if not cal or cal.get("size") != [W, H] or a.recalibrate:
        # First guess: DayZ's FOV is the vertical one. Measure, correct the FOV, measure again.
        fov = 2 * math.atan((H / 2) * a.gsd / a.alt)
        if cal and a.recalibrate and cal.get("size") == [W, H]:
            fov = cal["fov"]          # keep the FOV the saved shots were taken with
        cx, cz = calibration_spot(ground, area)
        log(f"Calibrating over land at {cx:.0f}, {cz:.0f}.")
        for attempt in range(3):
            M, info = calibrate(m, grabber, hwnd, ground, cx, cz, a.alt, fov, a.settle)
            px_per_m = math.sqrt(abs(np.linalg.det(M))) / a.alt      # at the nominal altitude
            log(f"Calibration {attempt + 1}: fov {math.degrees(fov):.3f} deg -> {1 / px_per_m:.3f} m per pixel "
                f"(peaks {info['east'][2]:.2f}, {info['north'][2]:.2f})")
            if min(info["east"][2], info["north"][2]) < 0.05:
                log("  weak match between the calibration shots; check the window shows the map.")
            k = (1 / px_per_m) / a.gsd          # metres per pixel measured / wanted
            if abs(k - 1) < 0.02 or keep_fov:
                break
            fov = 2 * math.atan(math.tan(fov / 2) / k)   # ground size per pixel goes with tan(fov / 2)
        cal = {"fov": fov, "M": M.tolist(), "size": [W, H], "metresPerPixel": 1 / px_per_m, "info": info,
               "eyeAccom": -1 if a.eye_accom is None else a.eye_accom}
        meta["calibration"] = cal
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
        log(f"Calibrated: {cal['metresPerPixel']:.3f} m per pixel at {a.alt:g} m; exposure locked at {cal['eyeAccom']:.4f} "
            f"(auto readings {info['eyeAccomAuto']}).")
    fov, eye = cal["fov"], cal["eyeAccom"] if a.eye_accom is None else a.eye_accom

    t_start = time.time()
    done = 0
    restarts = 0
    jsonl = open(os.path.join(out, "shots.jsonl"), "a", encoding="utf-8")
    try:
        k = 0
        while k < len(todo):
            if os.path.exists(stop_file):
                log("STOP.txt found: stopping. Run the same command again to carry on.")
                break
            i, j = todo[k]
            x0, z0 = i * a.cell, j * a.cell
            cx, cz = x0 + a.cell / 2, z0 + a.cell / 2
            y, slant = shot_height(ground, x0, z0, a.cell, a.alt, fov, W, H)
            if y < ground.max_in(x0, z0, x0 + a.cell, z0 + a.cell) + a.alt - 0.5:
                log(f"Shot {i},{j}: on a hill, camera lowered to {y:.0f} m (far corner {slant:.0f} m away).")
            # draw only as far as the shot needs: the farthest corner of the picture plus a margin
            # (a long view distance loads every tree for kilometres and runs the game out of memory)
            depth = y - ground.min_in(cx - a.cell, cz - a.cell, cx + a.cell, cz + a.cell)
            view = 1.3 * depth * math.sqrt(1 + (math.hypot(W, H) / 2 / abs(cal["M"][0][0])) ** 2)
            r = m.shot(cx, y, cz, fov, a.settle, eye, view)
            if r is None or not find_dayz_window():
                if restarts >= a.max_restarts or not a.launch:
                    log("The game stopped answering. Stopping; run the same command again to carry on.")
                    break
                restarts += 1
                log(f"The game stopped answering: restarting it ({restarts}/{a.max_restarts}).")
                subprocess.run(["taskkill", "/IM", "DayZ_x64.exe", "/F"], capture_output=True)
                time.sleep(10)
                m.clear()
                launch_game(game_dir, mission_dir, a.mods)
                if not wait_for_mission(m):
                    log("The game did not come back. Stopping.")
                    break
                time.sleep(3)
                hwnd = find_dayz_window()
                bring_to_front(hwnd)
                continue
            if not bring_to_front(hwnd):
                log("DayZ is not the front window; waiting 30 s (keep it uncovered).")
                time.sleep(30)
                continue
            frame = take_frame(grabber, hwnd, a.wait, a.max_wait)
            if frame.shape[1] != W or frame.shape[0] != H:
                log(f"The DayZ window changed size ({frame.shape[1]} x {frame.shape[0]}); stopping. Restore it to {W} x {H}.")
                break
            if float(frame.mean()) < 20:     # black, or the game slipped back to night
                log(f"Frame too dark (mean {frame.mean():.0f}); trying that shot again.")
                dark = locals().get("dark", 0) + 1
                if dark >= 6:
                    log("Six dark frames in a row: stopping. Check the game shows daylight.")
                    break
                time.sleep(2)
                continue
            dark = 0
            name = shot_name(i, j)
            path = os.path.join(out, "shots", name)
            Image.fromarray(frame).save(path, quality=a.quality, subsampling=0)
            with open(path, "rb") as f:
                sha = hashlib.sha256(f.read()).hexdigest()
            rec = {"i": i, "j": j, "file": name, "cell": [x0, z0, x0 + a.cell, z0 + a.cell],
                   "camera": [r["x"], r["y"], r["z"]], "fov": r["fov"], "groundY": r["groundY"],
                   "eyeAccom": r["eyeAccom"], "size": [W, H], "sha256": sha,
                   "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}
            jsonl.write(json.dumps(rec) + "\n")
            jsonl.flush()
            m.done_with_shot()
            done += 1
            k += 1
            if done % 10 == 0 or k == len(todo):
                el = time.time() - t_start
                left = (len(todo) - k) * el / done
                log(f"{k}/{len(todo)} shots ({el / done:.1f} s each), about {left / 3600:.1f} h left "
                    f"(finish around {time.strftime('%H:%M', time.localtime(time.time() + left))}).")
    except KeyboardInterrupt:
        log("Stopped (Ctrl+C). Run the same command again to carry on.")
    finally:
        jsonl.close()
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        meta["sessions"][-1]["end"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        meta["sessions"][-1]["shots"] = done
        meta["shotCount"] = len(read_shots(out))
        meta["cellsPlanned"] = len(cells)
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
    if meta["shotCount"] >= len(cells):
        meta["finished"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
        log(f"All {len(cells)} shots taken.")
        if not a.keep_game:
            m.quit()
    else:
        log(f"Capture not finished: {meta['shotCount']} of {len(cells)} shots saved. Run it again to carry on.")
        sys.exit(3)


# --------------------------------------------------------------------------- stitching

class Captures:
    def __init__(self, folder, ground=None, export=None):
        self.folder = os.path.abspath(folder)
        with open(os.path.join(self.folder, "capture.json"), encoding="utf-8") as f:
            self.meta = json.load(f)
        self.shots = read_shots(self.folder)
        if not self.shots:
            raise ValueError(f"no shots in {self.folder}")
        cal = self.meta["calibration"]
        self.M = np.array(cal["M"], np.float64)
        self.cell = float(self.meta["cellMetres"])
        self.ground = ground or Ground(export, self.folder)
        self.cache = {}
        self.order = []
        self.gains = {}          # file -> per-channel brightness factor (prepare())
        self.wfield = None       # sea glare correction (prepare())
        self.reg = None          # alignment correction (register()): global 2x2 G and per-shot offsets
        self.reg_t = {}

    # ---- alignment: neighbouring shots must show the same ground at the same place -------------

    def pair_offset(self, s, t, di, mpp=1.0, block=112.0, along=None):
        """How far the picture of shot t sits from shot s where they overlap (t is the east neighbour
        when di, else the north one). Matches blocks of land along the shared edge. Returns a list of
        (dx_m, dz_m, peak, colour_step, where) per usable block: (dx, dz) is the content shift from s to t
        in metres (east, north), colour_step the largest per-channel difference of the block means."""
        cx0, cz0, cx1, cz1 = s["cell"]
        out = []
        side = cx1 - cx0
        block = min(block, 0.9 * side)
        along = along or (-side / 3, 0.0, side / 3)      # three blocks along the shared edge
        n = int(round(block / mpp))
        for off in along:
            xc, zc = (cx1, (cz0 + cz1) / 2 + off) if di else ((cx0 + cx1) / 2 + off, cz1)
            X = xc - block / 2 + (np.arange(n) + 0.5) * mpp
            Z = zc + block / 2 - (np.arange(n) + 0.5) * mpp
            XX, ZZ = np.meshgrid(X, Z)
            land = self.ground.at_raw(XX, ZZ) > 1.0
            if land.mean() < 0.8:
                continue              # the sea moves between shots: no use for matching
            a, oka = self.sample(s, XX, ZZ)
            b, okb = self.sample(t, XX, ZZ)
            ok = (oka & okb).reshape(n, n)
            if ok.mean() < 0.85:
                continue
            a = a.reshape(n, n, 3); b = b.reshape(n, n, 3)
            ga, gb = gray(a), gray(b)
            if ga.std() < 3 or gb.std() < 3:
                continue              # flat ground: nothing to match on
            du, dv, peak = phase_shift(ga, gb)
            m = ok & land
            step = float(np.abs(a[m].mean(0) - b[m].mean(0)).max())
            out.append((du * mpp, -dv * mpp, peak, step, (float(xc), float(zc))))
        return out

    def neighbour_pairs(self):
        for (i, j), s in sorted(self.shots.items()):
            for di, dj in ((1, 0), (0, 1)):
                t = self.shots.get((i + di, j + dj))
                if t:
                    yield (i, j), (i + di, j + dj), s, t, di

    def register(self, min_peak=0.08):
        """Correct where each shot's pixels land on the map, from the shots themselves.

        The capture measures the camera's scale once, from three calibration shots; a small error there
        (a few percent) puts neighbouring shots metres apart at their shared edge, which the blend turns
        into doubled, smeared ground. Here every overlap is matched, and one correction for the whole
        set (G, a 2x2 matrix: scale, stretch and turn) plus a small offset for each shot are solved so
        the overlaps agree: a shot is read at (X, Z) - G (X - cam, Z - cam) - offset."""
        path = os.path.join(self.folder, "registration.json")
        self.reg = None
        key = self._cache_key() + f"-r{REGISTER_VERSION}"
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("key") == key:
                self.reg = np.array(d["G"], np.float64)
                self.reg_t = {k: tuple(v) for k, v in d["offsets"].items()}
                return d
        keys = sorted(self.shots)
        idx = {k: n for n, k in enumerate(keys)}
        meas = []
        log(f"Alignment: matching the overlaps of {len(keys)} shots")
        for ka, kb, s, t, di in self.neighbour_pairs():
            for dx, dz, peak, _, _ in self.pair_offset(s, t, di):
                if peak >= min_peak:
                    ca, cb = s["camera"], t["camera"]
                    meas.append((idx[ka], idx[kb], dx, dz, cb[0] - ca[0], cb[2] - ca[2], min(1.0, peak / 0.2)))
        if len(meas) < 20:
            log(f"Alignment: only {len(meas)} usable overlaps; left as captured")
            return None
        n = len(keys)
        # content shift s -> t = e_s - e_t, e_k(P) = G (P - cam_k) + o_k  =>  shift = G (cam_t - cam_s) + o_s - o_t
        use = np.ones(len(meas), bool)
        for rnd in range(3):
            rows = [m for m, u in zip(meas, use) if u]
            nr = len(rows)
            A = np.zeros((2 * nr + 2 * n, 4 + 2 * n))
            b = np.zeros(2 * nr + 2 * n)
            for r, (p, q, dx, dz, ex, ez, w) in enumerate(rows):
                for c, val in ((0, dx), (1, dz)):
                    e = 2 * r + c
                    A[e, 2 * c] = ex * w; A[e, 2 * c + 1] = ez * w
                    A[e, 4 + 2 * p + c] += w; A[e, 4 + 2 * q + c] -= w
                    b[e] = val * w
            A[2 * nr:, 4:] = np.eye(2 * n) * 0.3           # offsets stay small unless the overlaps need them
            x = np.linalg.lstsq(A, b, rcond=None)[0]
            G = x[:4].reshape(2, 2)
            off = x[4:].reshape(n, 2)
            res = np.array([np.hypot(G[0] @ (ex, ez) + off[p, 0] - off[q, 0] - dx,
                                     G[1] @ (ex, ez) + off[p, 1] - off[q, 1] - dz)
                            for (p, q, dx, dz, ex, ez, w) in meas])
            new = res < max(3.0, 4 * np.median(res[use]))
            if (new == use).all():
                break
            use = new
        before = np.array([np.hypot(dx, dz) for (_, _, dx, dz, _, _, _) in meas])
        self.reg = G
        self.reg_t = {self.shots[k]["file"]: (float(off[idx[k], 0]), float(off[idx[k], 1])) for k in keys}
        info = {"key": key, "G": G.tolist(), "offsets": {k: list(v) for k, v in self.reg_t.items()},
                "overlaps": len(meas), "used": int(use.sum()),
                "mismatchBeforeMedian": round(float(np.median(before)), 2),
                "mismatchAfterMedian": round(float(np.median(res[use])), 2),
                "scaleEast": round(1 - G[0, 0], 5), "scaleNorth": round(1 - G[1, 1], 5)}
        log(f"Alignment: {len(meas)} overlap matches; edge mismatch {info['mismatchBeforeMedian']:.1f} m -> "
            f"{info['mismatchAfterMedian']:.1f} m (scale east x{info['scaleEast']:.4f}, north x{info['scaleNorth']:.4f})")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(info, f)
        return info

    # ---- brightness: each shot's own exposure and the sea's sun glint ------------------------

    def prepare(self, gains=True, water=True, align=True):
        """Work out the alignment and brightness corrections. Results are kept in the captures folder."""
        if align:
            self.register()
        if gains:
            self.solve_gains()
        if water:
            self.water_field()

    def _cache_key(self):
        with open(os.path.join(self.folder, "shots.jsonl"), "rb") as f:
            h = hashlib.sha256(f.read())
        h.update(json.dumps(sorted(self.shots)).encode())     # retaken shots change the set
        if self.reg is not None:
            h.update(json.dumps(self.reg.tolist()).encode())
        return h.hexdigest()[:16]

    def sample(self, s, X, Z):
        """Colour of shot s at world points X, Z (same-shape arrays): (N, 3) float32 and a valid mask."""
        G = self.ground.at(X, Z)
        camx, camy, camz = s["camera"]
        D = camy - G
        img = self.image(s)
        Hh, Ww = img.shape[:2]
        dx, dz = X - camx, Z - camz
        if self.reg is not None:      # where the shot really shows (X, Z): see register()
            t = self.reg_t.get(s["file"], (0.0, 0.0))
            g = self.reg
            dx, dz = dx - (g[0, 0] * dx + g[0, 1] * dz) - t[0], dz - (g[1, 0] * dx + g[1, 1] * dz) - t[1]
        u = (self.M[0, 0] * dx + self.M[0, 1] * dz) / D + (Ww - 1) / 2
        v = (self.M[1, 0] * dx + self.M[1, 1] * dz) / D + (Hh - 1) / 2
        smp, ok = bilinear(img, u.ravel(), v.ravel())
        g = self.gains.get(s["file"])
        if g is not None:
            smp *= g
        return smp, ok

    def solve_gains(self, band=60.0, step=2.0, prior=0.05):
        """One brightness factor per shot and colour channel, so that neighbouring shots agree where
        they overlap: compare each pair over land along their shared edge (the sea is left out, its glint
        changes with the view), then solve log-factors for the whole grid at once (least squares, with a
        light pull towards 1 so the map keeps its overall look)."""
        path = os.path.join(self.folder, "gains.json")
        key = self._cache_key()
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("key") == key:
                self.gains = {k: np.array(v, np.float32) for k, v in d["gains"].items()}
                return
        self.gains = {}
        keys = sorted(self.shots)
        idx = {k: n for n, k in enumerate(keys)}
        pairs = []
        for (i, j) in keys:
            s = self.shots[(i, j)]
            for di, dj in ((1, 0), (0, 1)):
                t = self.shots.get((i + di, j + dj))
                if not t:
                    continue
                cx0, cz0, cx1, cz1 = s["cell"]
                if di:
                    X, Z = np.arange(cx1 - band, cx1 + band, step), np.arange(cz0, cz1, step)
                else:
                    X, Z = np.arange(cx0, cx1, step), np.arange(cz1 - band, cz1 + band, step)
                XX, ZZ = np.meshgrid(X, Z)
                land = (self.ground.at_raw(XX, ZZ) > 1.0).ravel()
                if land.mean() < 0.15:
                    continue
                a, oka = self.sample(s, XX, ZZ)
                b, okb = self.sample(t, XX, ZZ)
                m = oka & okb & land
                if m.sum() < 400:
                    continue
                pairs.append((idx[(i, j)], idx[(i + di, j + dj)],
                              np.log(b[m].mean(0) + 1.0) - np.log(a[m].mean(0) + 1.0), min(1.0, m.sum() / 5000)))
        n = len(keys)
        log(f"Brightness: {len(pairs)} overlapping pairs over land")
        A = np.zeros((len(pairs) + n, n))
        for r, (p, q, _, w) in enumerate(pairs):
            A[r, p], A[r, q] = w, -w          # log g_p - log g_q = log mean_q - log mean_p
        A[len(pairs):, :] = np.eye(n) * prior
        sol = np.zeros((n, 3))
        for c in range(3):
            b = np.zeros(len(pairs) + n)
            b[:len(pairs)] = [d[c] * w for (_, _, d, w) in pairs]
            sol[:, c] = np.linalg.lstsq(A, b, rcond=None)[0]
        sol -= np.median(sol, axis=0)
        sol = np.clip(sol, -0.4, 0.4)
        self.gains = {self.shots[k]["file"]: np.exp(sol[idx[k]]).astype(np.float32) for k in keys}
        g = np.exp(sol)
        log(f"Brightness: factors {g.min():.2f} - {g.max():.2f} (median 1.00)")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"key": key, "gains": {k: v.tolist() for k, v in self.gains.items()}}, f)

    @staticmethod
    def _blur(a, r):
        """Three box blurs of radius r pixels along both axes (close to a Gaussian), edge-clamped."""
        for axis in (0, 1):
            for _ in range(3):
                pad = [(0, 0)] * a.ndim
                pad[axis] = (r + 1, r)
                c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis, dtype=np.float64)
                n = a.shape[axis]
                hi = np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
                lo = np.take(c, np.arange(0, n), axis=axis)
                a = ((hi - lo) / (2 * r + 1)).astype(np.float32)
        return a

    def water_mask(self, X, Z):
        """1 on open sea (more than 2.5 m deep), fading to 0 at the shore."""
        return np.clip((-self.ground.at_raw(X, Z) - 0.5) / 2.0, 0, 1).astype(np.float32)

    def water_field(self, mpp=8.0, radius_m=24.0):
        """Sun glint on the sea changes across every shot, which leaves stripes at shot edges. Render
        the sea coarsely, measure its brightness smoothed over ~50 m (sea pixels only), and keep the
        factor that brings it to the sea's overall colour."""
        path = os.path.join(self.folder, "water_field.npz")
        key = self._cache_key() + f"-{mpp}-{radius_m}"
        if os.path.exists(path):
            d = np.load(path)
            if str(d["key"]) == key:
                self.wfield, self.wmpp = d["field"], float(d["mpp"])
                return
        size = self.ground.size
        n = int(math.ceil(size / mpp))
        log(f"Sea: measuring glint on a {n} x {n} overview")
        self.wfield = None
        img = self.render(0.0, size, mpp, n, n).astype(np.float32)
        X = (np.arange(n) + 0.5) * mpp
        Z = size - (np.arange(n) + 0.5) * mpp
        XX, ZZ = np.meshgrid(X, Z)
        w = self.water_mask(XX, ZZ)
        w = (w >= 1.0).astype(np.float32)               # measure only well away from the shore
        r = max(1, int(round(radius_m / mpp)))
        wb = self._blur(w, r)
        field = np.ones((n, n, 3), np.float32)
        sea = w > 0
        if sea.sum() > 100:
            target = np.median(img[sea], axis=0)
            for c in range(3):
                sm = self._blur(img[:, :, c] * w, r) / np.maximum(wb, 1e-4)
                f = np.where(wb > 0.05, target[c] / np.maximum(sm, 1.0), 1.0)
                field[:, :, c] = np.clip(f, 0.5, 2.0)
            log(f"Sea: target colour {target.round(0).tolist()}, factors {field[sea].min():.2f} - {field[sea].max():.2f}")
        # spread the factors a little past the measured sea so the shore fade has values to use
        for c in range(3):
            num = self._blur((field[:, :, c] - 1) * (wb > 0.05), r)
            den = self._blur((wb > 0.05).astype(np.float32), r)
            field[:, :, c] = np.where(wb > 0.05, field[:, :, c], 1 + num / np.maximum(den, 1e-3))
        self.wfield, self.wmpp = field, mpp
        np.savez_compressed(path, field=field, mpp=mpp, key=key)

    def _apply_water(self, out, x0, z_top, mpp):
        h, w = out.shape[:2]
        X = x0 + (np.arange(w) + 0.5) * mpp
        Z = z_top - (np.arange(h) + 0.5) * mpp
        XX, ZZ = np.meshgrid(X, Z)
        wm = self.water_mask(XX, ZZ)
        if not wm.any():
            return out
        n = self.wfield.shape[0]
        c = np.clip(XX / self.wmpp - 0.5, 0, n - 1.001)
        r = np.clip((self.ground.size - ZZ) / self.wmpp - 0.5, 0, n - 1.001)
        f, _ = bilinear(self.wfield, c.ravel(), r.ravel())   # the field as an image: (n, n, 3)
        f = f.reshape(h, w, 3)
        k = 1 + wm[:, :, None] * (f - 1)
        return np.clip(out.astype(np.float32) * k + 0.5, 0, 255).astype(np.uint8)

    def image(self, s):
        k = s["file"]
        if k not in self.cache:
            with Image.open(os.path.join(self.folder, "shots", k)) as im:
                self.cache[k] = np.asarray(im.convert("RGB"))
            self.order.append(k)
            if len(self.order) > 160:
                self.cache.pop(self.order.pop(0), None)
        return self.cache[k]

    def coverage(self, size):
        xs = [s["cell"] for s in self.shots.values()]
        area = sum((min(c[2], size) - max(c[0], 0)) * (min(c[3], size) - max(c[1], 0)) for c in xs)
        return area / (size * size)

    def render(self, x0, z_top, mpp, w, h, feather=40.0):
        """Image of the world box from (x0, z_top) going east w pixels and south h pixels."""
        acc = np.zeros((h, w, 3), np.float32)
        wsum = np.zeros((h, w), np.float32)
        x1, z_bot = x0 + w * mpp, z_top - h * mpp
        f = max(feather, mpp)
        for s in self.shots.values():
            cx0, cz0, cx1, cz1 = s["cell"]
            if cx1 + f <= x0 or cx0 - f >= x1 or cz1 + f <= z_bot or cz0 - f >= z_top:
                continue
            # pixel range of the cell grown by the blend band
            p0 = max(0, int(math.floor((cx0 - f - x0) / mpp))); p1 = min(w, int(math.ceil((cx1 + f - x0) / mpp)))
            q0 = max(0, int(math.floor((z_top - (cz1 + f)) / mpp))); q1 = min(h, int(math.ceil((z_top - (cz0 - f)) / mpp)))
            if p1 <= p0 or q1 <= q0:
                continue
            X = x0 + (np.arange(p0, p1) + 0.5) * mpp
            Z = z_top - (np.arange(q0, q1) + 0.5) * mpp
            wx = np.clip((np.minimum(X - cx0, cx1 - X) + f) / (2 * f), 0, 1)
            wz = np.clip((np.minimum(Z - cz0, cz1 - Z) + f) / (2 * f), 0, 1)
            wgt = (wz[:, None] * wx[None, :]).astype(np.float32)
            XX, ZZ = np.meshgrid(X, Z)
            smp, ok = self.sample(s, XX, ZZ)
            wv = wgt.ravel() * ok
            acc[q0:q1, p0:p1] += (smp * wv[:, None]).reshape(q1 - q0, p1 - p0, 3)
            wsum[q0:q1, p0:p1] += wv.reshape(q1 - q0, p1 - p0)
        out = np.empty((h, w, 3), np.uint8)
        out[:] = FILL
        has = wsum > 1e-4
        out[has] = np.clip(acc[has] / wsum[has][:, None] + 0.5, 0, 255).astype(np.uint8)
        if self.wfield is not None:
            out = self._apply_water(out, x0, z_top, mpp)
        return out


class CaptureQAFailed(RuntimeError):
    pass


def capture_qa(cap, planned=None, recheck=False):
    """The shot check (shot_qa.py) for these captures: reuses qa/qa.json while the shots are unchanged."""
    import shot_qa
    p = os.path.join(cap.folder, "qa", "qa.json")
    if not recheck and os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            res = json.load(f)
        if res.get("shotsManifestSha256") == cap._cache_key() and res.get("tool") == shot_qa.QA_VERSION:
            log(f"Check: using the check from {res['checked']} ({res['status']})")
            return res
    return shot_qa.check(cap, planned=planned, log=log)


def planned_cells(cap):
    meta = cap.meta
    return plan_cells(meta.get("area") or [0, 0, meta["worldSizeMetres"], meta["worldSizeMetres"]],
                      float(meta["cellMetres"]), meta["worldSizeMetres"])


def build_capture_tiles(captures_folder, size, out_root, max_zoom=6, report=None, quality=90, sharpen=False,
                        export=None, ground=None, even=True, accept_qa=False):
    """Write maps/atlas/tiles/<id>/sat/{z}/{x}/{y}.jpg under out_root from top-down captures.
    The shots are checked first (shot_qa.py); bad shots stop the build (CaptureQAFailed) unless
    accept_qa. Returns (number of max-zoom tiles written, provenance dict)."""
    from sat_tiles import _save_jpg, _sharpen, build_pyramid
    import shot_qa
    rep = report if report is not None else []
    cap = Captures(captures_folder, ground=ground, export=export)
    if abs(float(cap.meta["worldSizeMetres"]) - size) > 1:
        raise ValueError(f"the captures are of a {cap.meta['worldSizeMetres']} m world, this map is {size} m")
    cap.prepare(gains=even, water=even)
    qa = capture_qa(cap, planned_cells(cap))
    qa_report = os.path.join(cap.folder, "qa", "report.html")
    if qa["status"] != "passed":
        msg = (f"the shot check found {len(qa['retake'])} shot(s) to retake and {len(qa['missing'])} missing "
               f"(see {qa_report})")
        if not accept_qa:
            raise CaptureQAFailed(msg + ". Retake them (map_capture.py retake, then capture again), "
                                  "or build with --accept-sat-qa to use them as they are.")
        rep.append(f"Satellite: WARNING {msg}; used anyway (--accept-sat-qa).")
    cov = cap.coverage(size)
    n = 2 ** max_zoom
    S = 256 * n
    mpp = size / S
    log(f"Satellite: stitching {len(cap.shots)} top-down screenshots ({cov:.0%} of the map), {mpp:.3f} m per pixel")
    for ty in range(n):
        band = cap.render(0.0, size - ty * 256 * mpp, mpp, S, 256)
        if sharpen:
            band = _sharpen(band)
        for tx in range(n):
            p = os.path.join(out_root, "sat", str(max_zoom), str(tx), f"{ty}.jpg")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            _save_jpg(Image.fromarray(band[:, tx * 256:(tx + 1) * 256]), p, quality)
        if (ty + 1) % max(1, n // 16) == 0 or ty == n - 1:
            log(f"Satellite: row {ty + 1}/{n}")
    build_pyramid(out_root, max_zoom, quality)
    meta = cap.meta
    manifest = os.path.join(cap.folder, "shots.jsonl")
    with open(manifest, "rb") as f:
        manifest_sha = hashlib.sha256(f.read()).hexdigest()
    prov = {
        "method": meta.get("method"), "detail": meta.get("detail"), "world": meta.get("world"),
        "gameVersion": meta.get("gameVersion"), "captured": meta.get("started"), "finished": meta.get("finished"),
        "shots": len(cap.shots), "coverage": round(cov, 4), "cellMetres": meta.get("cellMetres"),
        "altitudeMetres": meta.get("altitudeMetres"),
        "metresPerPixel": round(meta["calibration"]["metresPerPixel"], 4),
        "tool": meta.get("tool"), "toolCommit": meta.get("toolCommit"),
        "processing": "ortho-rectified with the exported terrain heights, blended at shot edges, "
                      + ("brightness matched between neighbouring shots (one factor per shot, solved over the grid), "
                         "sea sun glint evened out (smoothed sea brightness brought to the sea's median colour), " if even else "")
                      + 
                      f"XYZ tiles z0-{max_zoom}, JPEG quality {quality}{', sharpened' if sharpen else ''}",
        "shotsManifest": "shots.jsonl (camera position, exposure and SHA-256 of every screenshot)",
        "shotsManifestSha256": manifest_sha, "capturesFolder": cap.folder, "stitch": STITCH_VERSION,
        "notGameFiles": True, "qa": shot_qa.summary(qa, accept_qa),
    }
    rep.append(f"Satellite: {len(cap.shots)} top-down in-game screenshots ({cov:.0%} of the map) from {cap.folder}, "
               f"game version {meta.get('gameVersion')}, captured {meta.get('started')}; "
               f"{prov['metresPerPixel']:.2f} m/px, tiles z0-{max_zoom}, JPEG quality {quality}. No game texture files were read.")
    if cov < 0.99:
        rep.append(f"Satellite: WARNING the captures cover only {cov:.0%} of the map; the rest of the sat layer is blank.")
    return n * n, prov


def cmd_preview(a):
    cap = Captures(a.captures, export=a.export)
    cap.prepare(gains=not a.no_gains, water=not a.no_water)
    size = cap.ground.size
    x0, z0, x1, z1 = a.area or [min(s["cell"][0] for s in cap.shots.values()), min(s["cell"][1] for s in cap.shots.values()),
                                max(s["cell"][2] for s in cap.shots.values()), max(s["cell"][3] for s in cap.shots.values())]
    x0, z0, x1, z1 = max(0, x0), max(0, z0), min(size, x1), min(size, z1)
    mpp = a.mpp or cap.meta["calibration"]["metresPerPixel"]
    w, h = int(round((x1 - x0) / mpp)), int(round((z1 - z0) / mpp))
    log(f"Preview {x0:g},{z0:g} - {x1:g},{z1:g}: {w} x {h} px at {mpp:.3f} m/px")
    img = cap.render(x0, z1, mpp, w, h, feather=a.feather)
    if a.grid:   # draw the shot edges, to look for seams
        for s in cap.shots.values():
            for gx in (s["cell"][0], s["cell"][2]):
                p = int(round((gx - x0) / mpp))
                if 0 <= p < w:
                    img[:, p] = (255, 0, 255)
            for gz in (s["cell"][1], s["cell"][3]):
                q = int(round((z1 - gz) / mpp))
                if 0 <= q < h:
                    img[q, :] = (255, 0, 255)
    Image.fromarray(img).save(a.out, quality=92)
    log(f"Wrote {a.out}")


def cmd_tiles(a):
    cap_folder = os.path.abspath(a.captures)
    report = []
    ground = Ground(a.export, cap_folder)
    n, prov = build_capture_tiles(cap_folder, ground.size, a.out, a.max_zoom, report, a.quality, a.sharpen, ground=ground,
                                  accept_qa=a.accept_sat_qa)
    print("\n".join(report))
    print(json.dumps(prov, indent=1))


def cmd_check(a):
    cap = Captures(a.captures, export=a.export)
    global LOG_FILE
    LOG_FILE = os.path.join(cap.folder, "capture-log.txt")
    cap.prepare(gains=True, water=False)
    res = capture_qa(cap, planned_cells(cap), recheck=True)
    if a.open:
        os.startfile(os.path.join(cap.folder, "qa", "report.html"))
    sys.exit(0 if res["status"] == "passed" else 2)


def cmd_review(a):
    """The whole map, stitched as the pack will be, in the browser: click squares to mark them for retaking."""
    import shot_review
    cap = Captures(a.captures, export=a.export)
    global LOG_FILE
    LOG_FILE = os.path.join(cap.folder, "capture-log.txt")
    cap.prepare(gains=True, water=True)
    shot_review.serve(cap, tiles=a.tiles, port=a.port, open_browser=not a.no_browser, log=log, finish=a.wait)


def cmd_retake(a):
    import shot_qa
    folder = os.path.abspath(a.captures)
    names = []
    if a.shots:
        names = [n if n.endswith(".jpg") else n + ".jpg" for n in a.shots]
    else:
        p = os.path.join(folder, "qa", "retake.txt")
        if not os.path.exists(p):
            sys.exit("No qa/retake.txt: run the check first (map_capture.py check).")
        with open(p, encoding="utf-8") as f:
            names = [l.strip() for l in f if l.strip()]
    n = shot_qa.retake(folder, names)
    log(f"Retake: {n} shot(s) moved to shots-rejected; run the capture again to take them again.")


def main():
    ap = argparse.ArgumentParser(description="Satellite imagery from top-down in-game screenshots.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("capture", help="take the screenshots")
    c.add_argument("--export", required=True, help="the Map Exporter folder for this map (for the world name and heights)")
    c.add_argument("--out", help="captures folder (default: <export>/captures)")
    c.add_argument("--area", type=float, nargs=4, metavar=("X0", "Z0", "X1", "Z1"), help="only this part of the map (metres)")
    c.add_argument("--cell", type=float, default=400.0, help="metres of map used from each shot (default 400)")
    c.add_argument("--alt", type=float, default=1500.0, help="camera height above the highest ground in the shot (default 1500 m)")
    c.add_argument("--gsd", type=float, default=0.5, help="metres per pixel to aim for (default 0.5)")
    c.add_argument("--settle", type=float, default=0.6, help="seconds the mission waits after each move (default 0.6)")
    c.add_argument("--wait", type=float, default=2.0, help="seconds before the first frame check (default 2)")
    c.add_argument("--max-wait", type=float, default=10.0, help="most seconds to wait for the picture to settle (default 10)")
    c.add_argument("--eye-accom", type=float, help="fixed exposure (default: measured once, then locked)")
    c.add_argument("--quality", type=int, default=95, help="JPEG quality of the saved shots (default 95)")
    c.add_argument("--mods", help="mods for the game, separated by ';' (for modded maps)")
    c.add_argument("--game", help="DayZ folder (default: found from Steam)")
    c.add_argument("--launch", action="store_true", help="start DayZ on the capture mission (and restart it after a crash)")
    c.add_argument("--max-restarts", type=int, default=5)
    c.add_argument("--recalibrate", action="store_true")
    c.add_argument("--keep-game", action="store_true", help="leave DayZ running when finished")

    p = sub.add_parser("preview", help="stitch an area into one image")
    p.add_argument("--captures", required=True)
    p.add_argument("--export", help="Map Exporter folder (only needed if the captures have no heights.npz)")
    p.add_argument("--area", type=float, nargs=4, metavar=("X0", "Z0", "X1", "Z1"))
    p.add_argument("--mpp", type=float, help="metres per pixel (default: the capture's)")
    p.add_argument("--feather", type=float, default=40.0, help="metres blended at shot edges (default 40)")
    p.add_argument("--grid", action="store_true", help="draw the shot edges")
    p.add_argument("--no-gains", action="store_true", help="don't match brightness between shots")
    p.add_argument("--no-water", action="store_true", help="don't even out the sea's glint")
    p.add_argument("--out", required=True)

    t = sub.add_parser("tiles", help="write sat/{z}/{x}/{y}.jpg tiles")
    t.add_argument("--captures", required=True)
    t.add_argument("--export", help="Map Exporter folder (only needed if the captures have no heights.npz)")
    t.add_argument("--out", required=True, help="tiles folder (sat/ goes inside)")
    t.add_argument("--max-zoom", type=int, default=6)
    t.add_argument("--quality", type=int, default=90)
    t.add_argument("--sharpen", action="store_true")
    t.add_argument("--accept-sat-qa", action="store_true", help="build even if the shot check finds bad shots")

    k = sub.add_parser("check", help="check the shots for blur, pop-ups, frozen or dark frames and gaps (qa/report.html)")
    k.add_argument("--captures", required=True)
    k.add_argument("--export", help="Map Exporter folder (only needed if the captures have no heights.npz)")
    k.add_argument("--open", action="store_true", help="open the report when done")

    v = sub.add_parser("review", help="look over the whole map in the browser and click the squares to retake")
    v.add_argument("--captures", required=True)
    v.add_argument("--export", help="Map Exporter folder (only needed if the captures have no heights.npz)")
    v.add_argument("--tiles", help="a built sat tiles folder to show where it has the tile (default: stitch on the fly)")
    v.add_argument("--port", type=int, default=0, help="local port (default: any free one)")
    v.add_argument("--no-browser", action="store_true", help="don't open the browser")
    v.add_argument("--wait", action="store_true", help="end when the page's Save and continue is pressed (for scripts)")

    r = sub.add_parser("retake", help="set shots aside so the next capture run takes them again")
    r.add_argument("--captures", required=True)
    r.add_argument("shots", nargs="*", help="shot names (r012_c034); default: the check's qa/retake.txt")
    a = ap.parse_args()
    {"capture": cmd_capture, "preview": cmd_preview, "tiles": cmd_tiles, "check": cmd_check,
     "review": cmd_review, "retake": cmd_retake}[a.cmd](a)


if __name__ == "__main__":
    main()
