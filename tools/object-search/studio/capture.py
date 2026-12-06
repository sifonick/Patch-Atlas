"""Take the studio pictures while Patch Atlas Studio shows each object.

1. python tools/object-search/studio/make_capture_list.py
2. Start the studio (Start_PA_Studio.bat in the mod folder). Use Windowed or Borderless
   display mode, not exclusive Fullscreen, so the screen can be captured.
3. python tools/object-search/studio/capture.py
   Leave the PC alone while it runs: anything covering the DayZ window ends up in the pictures.

Each time the game says an object is on screen, this waits until the picture stops changing
(models and shadows finished loading), saves a square crop to assets/model-images-studio/,
records it in tools/object-search/studio/studio_captures.jsonl, and tells the game to move on.
Needs only Pillow (already installed for the other scripts). Windows only.
"""
import argparse
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes

from PIL import Image, ImageChops, ImageGrab, ImageStat

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    from sky_dome import clean as clean_sky_dome   # needs numpy + scipy
except ImportError:
    clean_sky_dome = None
LOG = os.path.join(HERE, "studio_captures.jsonl")
if "--test-log" in sys.argv:                  # trial runs log separately (see make_capture_list --test)
    LOG = os.path.join(HERE, "studio_captures_test.jsonl")

user32 = ctypes.windll.user32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixel sizes on scaled displays
except Exception:
    user32.SetProcessDPIAware()

# Keep the screen and PC awake for as long as this is running: a batch can take hours with
# nobody touching the mouse or keyboard, and Windows' own idle timeout doesn't know a game
# window quietly waiting for the next object still counts as "in use". Changing the DayZ
# window's size or resolution wouldn't stop that - this tells Windows directly, the same way
# a video player does, and it's undone automatically the moment this process ends or calls
# allow_sleep(), so it never lingers or touches the PC's actual power settings.
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def stay_awake():
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)


def allow_sleep():
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)


def profile_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "DayZ")


def find_dayz_window():
    found = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.strip().lower() == "dayz" or buf.value.lower().startswith("dayz ("):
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


def grab(box):
    return ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")


def difference(a, b):
    small = (96, 54)
    d = ImageChops.difference(a.resize(small).convert("L"), b.resize(small).convert("L"))
    return ImageStat.Stat(d).mean[0]


def wait_stable(box, min_wait, max_wait):
    """Grab frames until two in a row match (loading finished), then return the last one."""
    time.sleep(min_wait)
    prev = grab(box)
    start = time.time()
    calm = 0
    while time.time() - start < max_wait:
        time.sleep(0.3)
        cur = grab(box)
        calm = calm + 1 if difference(prev, cur) < 0.8 else 0
        prev = cur
        if calm >= 2:
            break
    return prev


def hide_sky_bottom(img):
    """Looking down steeply, the camera sees the bottom of the sky, which the game draws as
    a solid black dome rising from the bottom edge. Paint every pure-black pixel connected
    to the bottom edge with the background colour, so it isn't taken for the object."""
    try:
        import numpy as np
        from scipy import ndimage
    except ImportError:
        return img
    a = np.asarray(img).copy()
    h, w, _ = a.shape
    black = a.max(axis=2) < 10
    if black[-1].sum() < w * 0.2:
        return img                       # no dome along the bottom
    labels, n = ndimage.label(black)
    touching = set(np.unique(labels[-1])) - {0}
    dome = np.isin(labels, list(touching))
    top = a[: max(1, h // 10)].reshape(-1, 3)
    fill = np.median(top, axis=0)
    # the dome's soft edge: darker-than-background pixels within a few pixels of it
    near = ndimage.binary_dilation(dome, iterations=max(10, h // 45))
    dark = a.astype(np.int16).max(axis=2) < fill.max() - 12
    dome |= near & dark
    a[dome] = fill.astype(np.uint8)
    return Image.fromarray(a)


def trim_to_object(img, size, pad=1.15, sensitive=False):
    """Square crop around the object: compare each row to the floor/sky at its left and right
    edges, find where the object is, and crop around it.

    Works on a 4x smaller, blurred copy so the floor's own texture (ice, snow) isn't taken
    for the object. Returns None when nothing is visible."""
    try:
        import numpy as np
    except ImportError:
        return square_crop(img, size)
    from PIL import ImageFilter
    w, h = img.size
    k = 4
    # sensitive: a second look for sparse objects (a thin layer of grass, wires) that the
    # normal blurred check misses; used only when the normal check finds nothing
    small = img.resize((w // k, h // k), Image.BOX).filter(ImageFilter.GaussianBlur(0.6 if sensitive else 1.5))
    a = np.asarray(small, dtype=np.float32)
    sh, sw, _ = a.shape
    edge = max(3, sw // 20)
    bg = np.median(np.concatenate([a[:, :edge], a[:, -edge:]], axis=1), axis=1)   # one colour per row
    diff = np.sqrt(((a - bg[:, None, :]) ** 2).sum(axis=2))
    mask = diff > (16 if sensitive else 28)
    mask[: int(sh * 0.03)] = False          # ignore the very top and bottom (any leftover HUD)
    mask[int(sh * 0.91):] = False
    need_r = max(2, int(sw * 0.004))
    need_c = max(2, int(sh * 0.004))
    rows = np.where(mask.sum(axis=1) >= need_r)[0]
    cols = np.where(mask.sum(axis=0) >= need_c)[0]
    if len(rows) < 2 or len(cols) < 2:
        return None  # nothing visible
    top, bottom, left, right = rows[0] * k, (rows[-1] + 1) * k, cols[0] * k, (cols[-1] + 1) * k
    if (bottom - top) * (right - left) < 0.001 * h * w:
        return None  # only a speck: the object didn't render
    side = int(max(bottom - top, right - left) * pad) + 1
    side = max(side, 64)
    cx, cy = (left + right) // 2, (top + bottom) // 2
    box = (cx - side // 2, cy - side // 2, cx - side // 2 + side, cy - side // 2 + side)
    # paste onto a background-coloured square so crops near the edge stay square
    fill = tuple(int(v) for v in np.median(bg, axis=0))
    out = Image.new("RGB", (side, side), fill)
    src = img.crop((max(box[0], 0), max(box[1], 0), min(box[2], w), min(box[3], h)))
    out.paste(src, (max(-box[0], 0), max(-box[1], 0)))
    return out.resize((size, size), Image.LANCZOS)


def object_reach(img):
    """How far the object reaches from the middle of the picture, as a share of half the
    picture's height (the camera frames a square that tall): 1 = it touches the top or bottom.
    Only the patch in the middle counts, so the dark edge of the sky or anything else in view
    doesn't make a small object look big. None if nothing stands out from the background."""
    try:
        import numpy as np
    except ImportError:
        return None
    from collections import deque
    from PIL import ImageFilter
    w, h = img.size
    k = 4
    a = np.asarray(img.resize((w // k, h // k), Image.BOX).filter(ImageFilter.GaussianBlur(1.5)), dtype=np.float32)
    sh, sw, _ = a.shape
    edge = max(3, sw // 20)
    bg = np.median(np.concatenate([a[:, :edge], a[:, -edge:]], axis=1), axis=1)
    mask = np.sqrt(((a - bg[:, None, :]) ** 2).sum(axis=2)) > 28
    mask[: int(sh * 0.03)] = False
    mask[int(sh * 0.91):] = False
    if mask.sum() < 4:
        return None
    # join nearby bits (feathers, legs, gaps) then keep the patch nearest the middle
    grown = mask.copy()
    for dy in (-2, -1, 0, 1, 2):
        for dx in (-2, -1, 0, 1, 2):
            grown |= np.roll(np.roll(mask, dy, axis=0), dx, axis=1)
    ys, xs = np.nonzero(grown)
    cy, cx = sh / 2, sw / 2
    start = int(np.argmin((ys - cy) ** 2 + (xs - cx) ** 2))
    seen = np.zeros_like(grown)
    queue = deque([(ys[start], xs[start])])
    seen[ys[start], xs[start]] = True
    while queue:
        y, x = queue.popleft()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < sh and 0 <= nx < sw and grown[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True
                queue.append((ny, nx))
    part = seen & mask
    rows = np.where(part.any(axis=1))[0]
    cols = np.where(part.any(axis=0))[0]
    if len(rows) < 2 or len(cols) < 2:
        return None
    half = sh / 2
    return max(abs(rows[0] - cy), abs(rows[-1] + 1 - cy), abs(cols[0] - cx), abs(cols[-1] + 1 - cx)) / half


# Small objects (a 9V battery, a bandage) fill only a little of the game window, so the saved
# picture was a blurry blow-up. When the object reaches less than ZOOM_BELOW of the way to the
# edge, the camera is asked to zoom in (once per view) so it fills about ZOOM_FILL of it.
ZOOM_BELOW = 0.7
ZOOM_FILL = 0.9


def square_crop(img, size):
    w, h = img.size
    s = min(w, h)
    left, top = (w - s) // 2, (h - s) // 2
    return img.crop((left, top, left + s, top + s)).resize((size, size), Image.LANCZOS)


def read_ready(path):
    """The game's latest message, with the file's time so each message is handled once."""
    try:
        stamp = os.stat(path).st_mtime_ns
        with open(path, encoding="utf-8", errors="replace") as fh:
            line = fh.readline().strip()
    except OSError:
        return None
    if line == "finished":
        return {"finished": True, "key": (0, stamp)}
    parts = line.split("|")
    if len(parts) < 4 or not parts[0].isdigit():
        return None
    view = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0
    kind = parts[6] if len(parts) > 6 else ""     # decal on a wall or the ground: side1 / side2 / wall or ground
    return {"seq": int(parts[0]), "id": parts[1], "spawn": parts[2], "status": parts[3], "view": view,
            "kind": kind, "key": (int(parts[0]), stamp)}


def decal_shows(frame, bare_wall):
    """Decal on a wall: True if this picture differs from the wall on its own, i.e. this side
    of the decal actually shows (a see-through side leaves just the wall)."""
    try:
        import numpy as np
    except ImportError:
        return difference(frame, bare_wall) > 1.0
    small = (frame.width // 4, frame.height // 4)
    a = np.asarray(frame.resize(small, Image.BOX).convert("L"), dtype=np.int16)
    b = np.asarray(bare_wall.resize(small, Image.BOX).convert("L"), dtype=np.int16)
    changed = np.abs(a - b) > 18
    return changed.mean() > 0.01


def is_mirror(side1, side2, bare_wall):
    """Decal on a wall: True if side 2 is just side 1 back to front (a decal drawn on both faces),
    so it isn't worth showing. Both are centred in the picture, so flipping side 2 left-right
    lines it up with side 1."""
    try:
        import numpy as np
    except ImportError:
        return True
    small = (side1.width // 4, side1.height // 4)
    a = np.asarray(side1.resize(small, Image.BOX).convert("L"), dtype=np.int16)
    b = np.asarray(side2.resize(small, Image.BOX).convert("L"), dtype=np.int16)[:, ::-1]
    w = np.asarray(bare_wall.resize(small, Image.BOX).convert("L"), dtype=np.int16)
    where = (np.abs(a - w) > 18) | (np.abs(b - w[:, ::-1]) > 18)
    if where.sum() < 20:
        return True
    return float(np.abs(a - b)[where].mean()) < 14


def centre_on_paint(frame):
    """A wall with graffiti painted off to one side: cut the wall down so the paint is in the
    middle (the cut-off part is painted over with the sky). Returns the frame unchanged if no
    paint stands out."""
    try:
        import numpy as np
    except ImportError:
        return frame
    a = np.asarray(frame, dtype=np.int16).copy()
    h, w, _ = a.shape
    edge = max(3, w // 40)
    bg = np.median(np.concatenate([a[:, :edge], a[:, -edge:]], axis=1), axis=1)       # sky, per row
    wall = np.sqrt(((a - bg[:, None, :]) ** 2).sum(axis=2)) > 28
    rows = np.where(wall.sum(axis=1) > w * 0.2)[0]
    cols = np.where(wall[rows].sum(axis=0) > len(rows) * 0.5)[0] if len(rows) else []
    if len(rows) < 10 or len(cols) < 10:
        return frame
    top, bottom, left, right = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
    part = a[top:bottom, left:right]
    plain = np.median(part, axis=1)                                                    # concrete, per row
    paint = np.sqrt(((part - plain[:, None, :]) ** 2).sum(axis=2)) > 45
    pc = np.where(paint.sum(axis=0) > (bottom - top) * 0.03)[0]
    if len(pc) < 5:
        return frame
    p0, p1 = np.percentile(pc, 2), np.percentile(pc, 98)
    cx = (p0 + p1) / 2 + left
    half = min(cx - left, right - cx)
    if half < (p1 - p0) / 2 or abs(cx - (left + right) / 2) < (right - left) * 0.05:
        return frame                      # already about central, or the paint fills the wall
    cut = np.zeros(w, dtype=bool)
    cut[: int(cx - half)] = True
    cut[int(cx + half) + 1:] = True
    region = np.zeros((h, w), dtype=bool)
    region[top:bottom] = cut[None, :]
    region &= wall
    a[region] = np.broadcast_to(bg[:, None, :], a.shape)[region]
    return Image.fromarray(a.clip(0, 255).astype(np.uint8))


def view_file(path, view):
    """First picture keeps the plain name; the others get _2, _3 ... (other sides of the object)."""
    if view == 0:
        return path
    root, ext = os.path.splitext(path)
    return f"{root}_{view + 1}{ext}"


def dayz_in_front(hwnd):
    """True if the game is the front window; tries to bring it back to the front first."""
    if user32.GetForegroundWindow() == hwnd:
        return True
    for _ in range(3):
        user32.ShowWindow(hwnd, 5)        # SW_SHOW (keeps it maximised if it is)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.7)
        if user32.GetForegroundWindow() == hwnd:
            time.sleep(0.5)               # let the game redraw before the picture
            return True
    return False


def drop_derived(studio_file):
    """A new picture replaces an old one: delete the old cut-out and Finder copy so cutout.py
    makes them again from the new picture."""
    rel = studio_file.replace("\\", "/").split("assets/model-images-studio/", 1)[-1]
    for folder in ("assets/model-images-cutout", "assets/model-images-photo"):
        old = os.path.join(folder, os.path.splitext(rel)[0] + ".webp")
        if os.path.exists(old):
            os.remove(old)


def say_done(profile, seq, zoom=0):
    """Tell the game the picture is taken; with zoom, to zoom in that much and show it again."""
    tmp = os.path.join(profile, "pa_studio_done.tmp")
    with open(tmp, "w") as fh:
        fh.write(f"{seq}|zoom|{zoom:.2f}" if zoom else str(seq))
    os.replace(tmp, os.path.join(profile, "pa_studio_done.txt"))


# How many *in a row* have to come out identical to the last picture actually saved before we
# give up and ask run_batch.py to restart the studio. One or two in a row can genuinely happen
# (a couple of real objects do look pixel-identical from this camera), so this only fires on a
# run long enough that it's clearly the game stuck showing the previous object instead of the
# new one - see the comment above STUCK_RUN_LIMIT's use below for why that happens.
STUCK_RUN_LIMIT = 5


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=profile_dir())
    ap.add_argument("--size", type=int, default=1024, help="saved picture size in pixels (square)")
    ap.add_argument("--views", type=int, default=2, help="pictures per object (must match PAS_VIEWS in the mission's init.c)")
    ap.add_argument("--min-wait", type=float, default=0.4)
    ap.add_argument("--max-wait", type=float, default=6.0)
    ap.add_argument("--no-trim", action="store_true", help="plain centre crop instead of cropping to the object")
    ap.add_argument("--test-log", action="store_true", help="log to studio_captures_test.jsonl (trial runs)")
    ap.add_argument("--wait-window", type=float, default=0, help="give up if the game window hasn't appeared after this many seconds (0 = wait forever)")
    args = ap.parse_args()

    stay_awake()
    try:
        _capture(args)
    finally:
        allow_sleep()


def _capture(args):
    plan = json.load(open(os.path.join(HERE, "capture_plan.json"), encoding="utf-8"))
    ready_path = os.path.join(args.profile, "pa_studio_ready.txt")
    print("Waiting for Patch Atlas Studio... (start it now if you haven't)")
    hwnd = None
    waited = 0
    while not hwnd:
        hwnd = find_dayz_window()
        time.sleep(1)
        waited += 1
        if args.wait_window and waited > args.wait_window:
            print("The studio didn't start.")
            sys.exit(3)
    user32.SetForegroundWindow(hwnd)

    # ignore a message left over from an earlier run
    try:
        stale_before = os.stat(ready_path).st_mtime_ns
    except OSError:
        stale_before = 0
    last_key, n_ok, n_fail, start = None, 0, 0, time.time()
    last_saved_img = None   # the last picture we actually wrote to disk, for the stuck-frame check below
    decal_front = set()     # decal mode: objects whose first side gave a picture
    wall_frames = {}        # decal on a wall: the pictures so far, by object
    zoomed = set()          # (object, view) already zoomed in on
    stuck_run = 0
    with open(LOG, "a", encoding="utf-8") as log:
        while True:
            msg = read_ready(ready_path)
            # one message per object view: the game can touch the file twice while writing it (the
            # time changes, the number doesn't), and by the second time it may already be showing
            # the next object - which then got saved under this one's name
            if not msg or (last_key and msg["key"][0] == last_key[0]) or msg["key"][1] <= stale_before:
                time.sleep(0.1)
                if not user32.IsWindow(hwnd):
                    print(f"\nThe game closed (or crashed) after {n_ok} pictures.")
                    sys.exit(3)
                continue
            if msg.get("finished"):
                break
            last_key = msg["key"]
            entry = plan.get(msg["id"])
            if not entry or entry.get("target", entry["spawn"]).lower() != msg["spawn"].lower():
                sys.exit("The game and capture plan disagree on the object. Restart the studio.")
            recovery = {"recovery": True} if entry.get("recovery") else {}
            if entry.get("studio_backfill"):
                recovery["studioBackfill"] = True
                if entry.get("studio_focus_group"):
                    recovery["studioFocus"] = True
                    recovery["studioFocusGroup"] = entry["studio_focus_group"]
                if entry.get("target"):
                    recovery["fullModelPath"] = entry["target"]
            recovery["sens"] = 2                  # blank results now come after the sensitive look too
            if entry.get("decal"):
                recovery["decal"] = True          # taken in decal mode (turned to face the camera)
            if msg["status"] != "ok":
                log.write(json.dumps({**recovery, "spawn": entry["spawn"], "spawn_failed": True, "classFallbackChecked": msg["status"] == "failed_after_class"}) + "\n")
                log.flush()
                n_fail += 1
                print(f"\n  couldn't spawn {msg['spawn']}")
                say_done(args.profile, msg["seq"])
                continue
            box = client_box(hwnd)
            if box[2] - box[0] < 100:
                sys.exit("The DayZ window is minimised or too small. Restore it and run this again.")
            if not dayz_in_front(hwnd):
                # something (often this console window) is on top of the game: a picture now
                # would be of that instead. Skip it; the object stays on the list for next time.
                n_fail += 1
                print(f"\n  another window is in front of DayZ - skipped {entry['spawn']} (it'll be retried)")
                say_done(args.profile, msg["seq"])
                continue
            frame = wait_stable(box, args.min_wait, args.max_wait)
            frame = hide_sky_bottom(frame)
            view_key = (msg["id"], msg["view"])
            if not msg["kind"] and view_key not in zoomed:
                reach = object_reach(frame)
                if reach and reach < ZOOM_BELOW:
                    zoomed.add(view_key)          # once: the zoomed picture comes back as a new message
                    say_done(args.profile, msg["seq"], min(8.0, ZOOM_FILL / reach))
                    continue
            if msg["kind"] in ("side1", "side2"):
                # decal on a wall: keep these frames and decide on the last one ("wall")
                wall_frames.setdefault(msg["id"], {})[msg["kind"]] = frame
                say_done(args.profile, msg["seq"])
                continue
            if msg["kind"] in ("wall", "ground"):
                shots = wall_frames.pop(msg["id"], {})
                bare = frame                      # the wall on its own, to compare with
                s1 = "side1" in shots and decal_shows(shots["side1"], bare)
                s2 = "side2" in shots and decal_shows(shots["side2"], bare)
                if args.test_log:
                    # trial: keep both sides to look at
                    for name in ("side1", "side2"):
                        if shots.get(name) is not None:
                            t = trim_to_object(shots[name], args.size)
                            if t is not None:
                                root, ext = os.path.splitext(entry["file"])
                                os.makedirs(os.path.dirname(root), exist_ok=True)
                                t.save(f"{root}_{name}{ext}", "JPEG", quality=92)
                print(f"\n  {entry['spawn']}: side 1 {'shows' if s1 else 'blank'}, side 2 {'shows' if s2 else 'blank'}")
                if s1:
                    frame = shots["side1"]        # side 1 whenever it shows
                elif s2:
                    frame = shots["side2"]
                else:
                    log.write(json.dumps({**recovery, "spawn": entry["spawn"], "empty": True, "view": 0, "imgs": entry["imgs"]}) + "\n")
                    log.flush()
                    say_done(args.profile, msg["seq"])
                    continue
                msg = {**msg, "view": 0}          # one picture per decal, under its plain name
            if entry.get("decal") and not msg["kind"] and "wall" in entry["spawn"].lower():
                frame = centre_on_paint(frame)    # graffiti wall: paint in the middle
            img = square_crop(frame, args.size) if args.no_trim else trim_to_object(frame, args.size)
            if img is None and not args.no_trim:
                img = trim_to_object(frame, args.size, sensitive=True)
            if img is not None and clean_sky_dome:
                # flat objects: paint out the dark arc of the sky's bottom and re-centre; if the
                # arc was all there was, the object didn't show up
                img, sky = clean_sky_dome(img)
                if sky == "empty":
                    img = None
            if img is None and entry.get("decal"):
                # decal mode: this is the decal's see-through side (any old picture is kept)
                print(f"\n  {entry['spawn']}: side {msg['view'] + 1} is see-through")
                log.write(json.dumps({**recovery, "spawn": entry["spawn"], "empty": True, "view": msg["view"], "imgs": entry["imgs"]}) + "\n")
                log.flush()
                say_done(args.profile, msg["seq"])
                continue
            if img is None:
                n_fail += 1
                print(f"\n  nothing visible for {entry['spawn']} (keeping its old picture)")
                log.write(json.dumps({**recovery, "spawn": entry["spawn"], "empty": True, "view": msg["view"], "imgs": entry["imgs"]}) + "\n")
                log.flush()
                say_done(args.profile, msg["seq"])
                continue
            # wait_stable only checks that the picture has stopped changing, which also happens
            # to be true if the game is stuck showing the PREVIOUS object (e.g. it didn't despawn
            # before the new one was due): nothing is loading, so the frame looks "settled"
            # straight away, and we'd otherwise save that stale picture under the new object's
            # name. Guard against that by comparing to the last picture we actually saved.
            # (not for decals on the wall: two pale decals on the same wall can look alike)
            if last_saved_img is not None and msg["kind"] not in ("wall", "ground") and difference(img, last_saved_img) < 1.0:
                stuck_run += 1
                n_fail += 1
                print(f"\n  {entry['spawn']} looks identical to the last picture - the game may be stuck (keeping its old picture)")
                log.write(json.dumps({**recovery, "spawn": entry["spawn"], "stuck": True, "view": msg["view"], "imgs": entry["imgs"]}) + "\n")
                log.flush()
                say_done(args.profile, msg["seq"])
                if stuck_run >= STUCK_RUN_LIMIT:
                    print(f"\n{stuck_run} pictures in a row look identical - the studio seems stuck. Restarting it.")
                    sys.exit(5)
                continue
            if entry.get("decal") and msg["view"] > 0 and msg["id"] in decal_front and not args.test_log:
                # decal mode: the first side already gave a picture, so this is the back of a
                # decal that shows from both sides - a mirror image (backwards writing). Not kept.
                print(f"\n  {entry['spawn']}: back side (mirror image), not kept")
                log.write(json.dumps({**recovery, "spawn": entry["spawn"], "backside": True, "view": msg["view"], "imgs": entry["imgs"]}) + "\n")
                log.flush()
                say_done(args.profile, msg["seq"])
                continue
            stuck_run = 0
            out_file = view_file(entry["file"], msg["view"])
            os.makedirs(os.path.dirname(out_file), exist_ok=True)
            img.save(out_file, "JPEG", quality=92)
            drop_derived(out_file)
            log.write(json.dumps({**recovery, "spawn": entry["spawn"], "file": out_file, "view": msg["view"], "imgs": entry["imgs"]}) + "\n")
            log.flush()
            say_done(args.profile, msg["seq"])
            last_saved_img = img
            if entry.get("decal") and msg["view"] == 0:
                decal_front.add(msg["id"])
            n_ok += 1
            done = n_ok + n_fail
            rate = (time.time() - start) / done
            total = len(plan) * args.views
            left = (total - done) * rate
            print(f"\r{done}/{total} pictures  {rate:.1f}s each, about {left / 3600:.1f} h left   ", end="", flush=True)
    print(f"\nFinished: {n_ok} pictures, {n_fail} pictures failed (object couldn't be spawned or didn't show up).")


if __name__ == "__main__":
    main()

# Patch Atlas class fallback v1
