r"""Patch Atlas Road Editor: fix a map's roads by hand, in your browser.

    python road_editor.py [FOLDER] [--map ID] [--port 8765] [--no-browser]

FOLDER is any of:
    an export folder (holds meta.txt and pack/)   edits go to <export>/road-edits.json and into
                                                  the pack and its zip, ready to upload
    a map pack folder (holds pack.json)           edits go to data/roads/edits/<id>.json
    a Patch Atlas repo checkout (holds data/roads) edits go to data/roads/edits/<key>.json
Default: the repo this file is in.

It starts a small web server on this PC only (127.0.0.1) and opens the editor page, in its
own app window with --window (Edge or Chrome app mode, as the Map Exporter app does). Each
save writes the edits file and updates the roads files straight away; the edits file is
what makes them last: the pack builder and the website's pack installer apply it again
whenever the roads are generated or installed (see road_edits.py). The server stops when
the editor window closes (or a minute after its browser tab is closed).

Backgrounds: the website's satellite, paper and relief tiles for its maps; the folder's own
tiles; and a full-detail satellite view cut straight from the map's own satellite textures
(the export's mods.txt, or --sat-from), at the texture's native resolution, rendered as you
look and cached under %APPDATA%\PatchAtlas\RoadEditor. The full-detail view needs numpy and
Pillow; everything else is standard library.
"""
import argparse
import io
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.request
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import road_edits  # noqa: E402

PAGE = os.path.join(HERE, "road_editor.html")
VERSION = 2  # the page checks this, so an older editor still running can't serve a newer page
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,63}$")
# Pack ids are world names; the website's tile folders use short keys.
WORLD_KEYS = {"chernarusplus": "chernarus", "enoch": "livonia"}
SITE_RAW = "https://raw.githubusercontent.com/sifonick/Patch-Atlas/main/"
DATA = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "PatchAtlas", "RoadEditor")
ICON = os.path.join(HERE, "gui", "brand", "icon-64.png")


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


class Target:
    """Where the roads, edits and tiles of a folder are."""

    def __init__(self, folder, sat_from=None):
        f = os.path.abspath(folder)
        self.sat_from = [p for p in (sat_from or []) if p and os.path.exists(p)]
        self.hd = {}
        self.folder = f
        self.export = None
        if os.path.exists(os.path.join(f, "meta.txt")) and os.path.isdir(os.path.join(f, "pack", "data", "roads")):
            self.mode, self.export, self.root = "export", f, os.path.join(f, "pack")
        elif os.path.exists(os.path.join(f, "pack.json")):
            self.mode, self.root = "pack", f
        elif os.path.isdir(os.path.join(f, "data", "roads")):
            self.mode, self.root = "repo", f
        else:
            raise SystemExit(f"No roads found in {f}.\nChoose an export folder, a map pack folder or the Patch Atlas repo.")
        self.roads_dir = os.path.join(self.root, "data", "roads")
        self.tiles_dir = os.path.join(self.root, "maps", "atlas", "tiles")

    def map_ids(self):
        ids = []
        for fn in sorted(os.listdir(self.roads_dir)):
            if fn.endswith("_smooth.json") and not fn.endswith("_footpaths_smooth.json"):
                ids.append(fn[: -len("_smooth.json")])
        return ids

    def roads(self, mid):
        return os.path.join(self.roads_dir, f"{mid}_smooth.json")

    def foot(self, mid):
        p = os.path.join(self.roads_dir, f"{mid}_footpaths_smooth.json")
        return p if os.path.exists(p) else None

    def edits_path(self, mid):
        if self.mode == "export":
            return os.path.join(self.export, "road-edits.json")
        return os.path.join(self.roads_dir, "edits", f"{mid}.json")

    def zip_path(self, mid):
        if self.mode != "export":
            return None
        z = os.path.join(self.export, f"PatchAtlas-{mid}-pack.zip")
        return z if os.path.exists(z) else None

    def local_layer(self, mid, layer):
        d = os.path.join(self.tiles_dir, mid, layer)
        if not os.path.isdir(d):
            return None
        zs = sorted(int(z) for z in os.listdir(d) if z.isdigit())
        if not zs:
            return None
        ext = "jpg"
        for _, _, files in os.walk(os.path.join(d, str(zs[-1]))):
            if files:
                ext = files[0].rsplit(".", 1)[-1]
                break
        return {"url": f"/tiles/{mid}/{layer}/{{z}}/{{x}}/{{y}}.{ext}", "maxZoom": zs[-1]}

    def sat_sources(self, mid):
        """Folders holding the map's PBOs, for the full-detail satellite view."""
        if self.sat_from:
            return self.sat_from
        if self.export and os.path.exists(os.path.join(self.export, "mods.txt")):
            with open(os.path.join(self.export, "mods.txt"), encoding="utf-8-sig", errors="replace") as f:
                return [ln.strip() for ln in f if ln.strip() and os.path.exists(ln.strip())]
        return []

    def layers(self, mid):
        """Background maps for the editor, best first: [{id, label, url, maxZoom}]."""
        key = WORLD_KEYS.get(mid, mid)
        web = website_manifest().get(key, {}) if (self.mode != "repo" or not os.path.isdir(os.path.join(self.tiles_dir, mid))) else {}
        out = []

        def add(lid, label, info):
            if info:
                out.append(dict(info, id=lid, label=label))

        local_sat = self.local_layer(mid, "sat")
        if self.mode == "repo":
            add("sat", "Satellite", local_sat)
        if web.get("sat"):
            add("sat-web", "Satellite (website)", web["sat"])
        if self.sat_sources(mid):
            add("sat-hd", "Satellite, full detail (map files)", {"url": f"/hd/{mid}/{{z}}/{{x}}/{{y}}.jpg", "maxZoom": 0, "hd": True})
        if self.mode != "repo":
            add("sat-pack", "Satellite (this pack)", local_sat)
        add("paper", "Paper map", self.local_layer(mid, "paper") or web.get("paper"))
        add("topo", "Relief", self.local_layer(mid, "topo") or web.get("topo"))
        return out


_MANIFEST = {}


def website_manifest():
    """The website's tile layers by map key ({key: {layer: {url, maxZoom}}}), read once."""
    if "maps" not in _MANIFEST:
        _MANIFEST["maps"] = {}
        try:
            with urllib.request.urlopen(SITE_RAW + "maps/atlas/tile-manifest.json", timeout=8) as r:
                man = json.loads(r.read().decode("utf-8"))
            for key, m in (man.get("maps") or {}).items():
                lay = {}
                for name in ("sat", "paper", "topo"):
                    l = (m.get("layers") or {}).get(name)
                    if l and not l.get("standIn"):
                        lay[name] = {"url": SITE_RAW + "maps/atlas/" + l["tileTemplate"],
                                     "maxZoom": int(l.get("maxNativeZoom") or l.get("maxZoom") or 6)}
                _MANIFEST["maps"][key] = lay
        except Exception as e:  # offline: the editor still works on local tiles
            log(f"Website tiles unavailable ({type(e).__name__}); using local tiles only")
    return _MANIFEST["maps"]


class HdSat:
    """Satellite tiles cut straight from the map's own satellite textures, at full detail.
    Built on first use (finding the layer in the PBOs takes a moment) and cached on disk."""
    CACHE_SQUARES = 12

    def __init__(self, target, mid, size):
        self.t, self.mid, self.size = target, mid, size
        self.state, self.message, self.max_zoom = "idle", "", 0
        self.lock = threading.Lock()
        self.src = None
        self.cache_dir = os.path.join(DATA, "hd-cache", re.sub(r"[^a-z0-9_-]", "", mid) + "-" + str(abs(hash(target.folder)) % 10 ** 8))

    def status(self):
        if self.state == "idle":
            self.state, self.message = "scanning", "Looking for the satellite image in the map's files…"
            threading.Thread(target=self._scan, daemon=True).start()
        return {"state": self.state, "message": self.message, "maxZoom": self.max_zoom}

    def _scan(self):
        try:
            import sat_tiles
            g, _ = sat_tiles.find_layers(self.t.sat_sources(self.mid), self.mid)
            if not g:
                self.state, self.message = "none", "No satellite image found in this map's files."
                return
            src = sat_tiles.SatSource(g, self.size, workers=1)
            tm = src.texel_m()
            self.src = src
            self.max_zoom = max(0, min(9, math.ceil(math.log2(self.size / (256 * tm)) - 0.1)))
            self.state = "ready"
            self.message = f"{tm:.2f} m per pixel from {len(g['tiles'])} map squares (zoom {self.max_zoom})."
            log("Full-detail satellite: " + self.message)
        except Exception as e:
            self.state, self.message = "none", f"Couldn't read the map's satellite image ({type(e).__name__}: {e})."
            log(self.message)

    def tile(self, z, x, y):
        if self.state != "ready" or z > self.max_zoom or z < 0:
            return None
        n = 2 ** z
        if not (0 <= x < n and 0 <= y < n):
            return None
        p = os.path.join(self.cache_dir, str(z), str(x), f"{y}.jpg")
        if os.path.exists(p):
            with open(p, "rb") as f:
                return f.read()
        T = self.size / n
        with self.lock:
            src = self.src
            # decode a smaller mipmap when zoomed out
            target = T / 256
            side = None
            first = src.decode(next(iter(sorted(src.g["tiles"])))) if not hasattr(self, "_full") else None
            if first is not None:
                self._full = first.shape[1]
            side = self._full
            while side > 64 and (src.lay["wx"] / (side / 2)) <= target * 1.01:
                side //= 2
            if side != src.max_side:
                src.max_side = side
                src.cache.clear()
            ztop = self.size - y * T
            arr = src.render_band(ztop, ztop - T, x * T, (x + 1) * T, 256, 256)
            if len(src.cache) > self.CACHE_SQUARES:
                for k in list(src.cache)[: len(src.cache) - self.CACHE_SQUARES]:
                    del src.cache[k]
        from PIL import Image
        os.makedirs(os.path.dirname(p), exist_ok=True)
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, "JPEG", quality=90, subsampling=0)
        with open(p, "wb") as f:
            f.write(buf.getvalue())
        return buf.getvalue()


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def map_info(t, mid):
    d = read_json(t.roads(mid))
    edits = road_edits.load(t.edits_path(mid), mid)
    return {"id": mid, "name": d.get("map") or mid, "size": d.get("worldSizeMetres") or 0,
            "edits": road_edits.count(edits)}


def map_data(t, mid):
    d = read_json(t.roads(mid))
    paths = d.get("paths") or []
    cls = d.get("pathClasses") or ["paved"] * len(paths)
    out = {"id": mid, "name": d.get("map") or mid, "size": d.get("worldSizeMetres") or 0,
           "roads": {"paths": paths, "classes": cls}, "footpaths": {"paths": []},
           "classNames": d.get("pathClassValues") or {}, "layers": t.layers(mid),
           "editsFile": t.edits_path(mid), "mode": t.mode,
           "edits": road_edits.count(road_edits.load(t.edits_path(mid), mid))}
    fp = t.foot(mid)
    if fp:
        out["footpaths"]["paths"] = read_json(fp).get("paths") or []
    bp = os.path.join(t.roads_dir, f"{mid}_bridges.json")   # shown for reference, not edited
    out["bridges"] = (read_json(bp).get("bridges") or []) if os.path.exists(bp) else []
    return out


def refresh_zip(zpath, replace):
    """Rewrite the pack zip with some files replaced or added ({name in zip: file path})."""
    tmp = zpath + ".tmp"
    with zipfile.ZipFile(zpath) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if info.filename in replace:
                continue
            with zin.open(info) as src, zout.open(info, "w") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        for name, path in replace.items():
            zout.write(path, name)
    os.replace(tmp, zpath)


def save(t, mid, body):
    path = t.edits_path(mid)
    doc = road_edits.load(path, mid)
    doc["mapId"] = mid
    delta = road_edits.empty(mid)
    changed = 0
    for layer in road_edits.LAYERS:
        part = body.get(layer) or {}
        removed = [road_edits.clean_points(r) for r in part.get("removed", [])]
        added = [{"points": road_edits.clean_points(a.get("points")), "class": a.get("class")} for a in part.get("added", [])]
        removed = [r for r in removed if len(r) >= 2]
        added = [a for a in added if len(a["points"]) >= 2]
        changed += len(removed) + len(added)
        road_edits.add_change(doc, layer, removed, added)
        delta[layer]["remove"] = removed
        delta[layer]["add"] = [{k: v for k, v in a.items() if v} for a in added]
    if not changed:
        return {"ok": True, "message": "Nothing to save."}
    road_edits.save(path, doc)
    said = road_edits.apply_to_files(delta, t.roads(mid), t.foot(mid), log)
    msg = f"Saved {changed} change(s). The map now has {road_edits.count(doc)} hand edits."
    if t.mode == "export":
        mirror = os.path.join(t.roads_dir, "edits", f"{mid}.json")
        os.makedirs(os.path.dirname(mirror), exist_ok=True)
        shutil.copyfile(path, mirror)
        z = t.zip_path(mid)
        if z:
            files = {f"data/roads/{mid}_smooth.json": t.roads(mid), f"data/roads/edits/{mid}.json": mirror}
            if t.foot(mid):
                files[f"data/roads/{mid}_footpaths_smooth.json"] = t.foot(mid)
            log(f"Updating {os.path.basename(z)}")
            refresh_zip(z, files)
            msg += f" The pack zip is updated, ready to upload."
    log(msg)
    return {"ok": True, "message": msg, "details": said}


def publish(t, mid):
    """repo mode: commit the map's roads and edits files and push them."""
    if t.mode != "repo":
        return {"ok": False, "message": "Publishing is only for the repo. Upload the pack on the website instead."}
    git = shutil.which("git")
    if not git:
        return {"ok": False, "message": "Git isn't installed, so commit the files with GitHub Desktop instead."}
    files = [os.path.relpath(p, t.root) for p in (t.roads(mid), t.foot(mid), t.edits_path(mid)) if p and os.path.exists(p)]
    out = []

    def run(*args):
        r = subprocess.run([git, "-C", t.root, *args], capture_output=True, text=True,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        out.append(f"$ git {' '.join(args)}\n{r.stdout}{r.stderr}".strip())
        return r.returncode

    run("add", "--", *files)
    if run("diff", "--cached", "--quiet", "--", *files) == 0:
        return {"ok": True, "message": "Nothing new to publish: these roads are already committed.", "log": "\n".join(out)}
    if run("commit", "-m", f"Hand-edited roads: {mid}", "--", *files) != 0:
        return {"ok": False, "message": "Git couldn't commit. See the details.", "log": "\n".join(out)}
    if run("push") != 0:
        return {"ok": False, "message": "Committed, but the push failed. See the details.", "log": "\n".join(out)}
    return {"ok": True, "message": "Committed and pushed. The website shows the new roads once GitHub has them.",
            "log": "\n".join(out)}


class Server(ThreadingHTTPServer):
    # Never share a port with another editor still running (Windows lets two servers bind the
    # same port with SO_REUSEADDR, and the older one may answer).
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    target = None
    last_ping = [time.time()]
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, separators=(",", ":")).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def map_id(self, q):
        mid = (q.get("id") or [""])[0]
        if not ID_RE.match(mid) or mid not in self.target.map_ids():
            raise ValueError("Unknown map")
        return mid

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        t = self.target
        Handler.last_ping[0] = time.time()
        try:
            if u.path in ("/", "/index.html"):
                with open(PAGE, "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/ping":
                return self.send(200, {"ok": True, "version": VERSION})
            if u.path == "/api/maps":
                return self.send(200, {"mode": t.mode, "folder": t.folder, "version": VERSION,
                                       "maps": [map_info(t, m) for m in t.map_ids()]})
            if u.path == "/api/map":
                return self.send(200, map_data(t, self.map_id(q)))
            if u.path == "/favicon.png" and os.path.exists(ICON):
                with open(ICON, "rb") as f:
                    return self.send(200, f.read(), "image/png")
            if u.path == "/api/hd":
                return self.send(200, self.hd_for(self.map_id(q)).status())
            if u.path.startswith("/hd/"):
                parts = u.path.split("/")[2:]
                if len(parts) != 4 or not ID_RE.match(parts[0]) or parts[0] not in t.hd \
                        or not all(p.isdigit() for p in parts[1:3]) or not re.match(r"^\d+\.jpg$", parts[3]):
                    return self.send(404, b"", "text/plain")
                data = t.hd[parts[0]].tile(int(parts[1]), int(parts[2]), int(parts[3][:-4]))
                return self.send(200, data, "image/jpeg") if data else self.send(404, b"", "text/plain")
            if u.path.startswith("/tiles/"):
                parts = u.path.split("/")[2:]
                if len(parts) != 5 or not ID_RE.match(parts[0]) or parts[1] not in ("sat", "topo", "paper") \
                        or not all(p.isdigit() for p in parts[2:4]) or not re.match(r"^\d+\.(jpg|jpeg|png|webp)$", parts[4]):
                    return self.send(404, b"", "text/plain")
                p = os.path.join(t.tiles_dir, *parts)
                if not os.path.exists(p):
                    return self.send(404, b"", "text/plain")
                ext = parts[4].rsplit(".", 1)[-1]
                with open(p, "rb") as f:
                    return self.send(200, f.read(), {"png": "image/png", "webp": "image/webp"}.get(ext, "image/jpeg"))
            return self.send(404, {"ok": False, "message": "Not found"})
        except Exception as e:
            return self.send(500, {"ok": False, "message": f"{type(e).__name__}: {e}"})

    def hd_for(self, mid):
        t = self.target
        with Handler.lock:
            if mid not in t.hd:
                t.hd[mid] = HdSat(t, mid, read_json(t.roads(mid)).get("worldSizeMetres") or 0)
        return t.hd[mid]

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        Handler.last_ping[0] = time.time()
        # only the editor page itself may save (stops other web pages posting to this port)
        if self.headers.get("X-Road-Editor") != "1":
            return self.send(403, {"ok": False, "message": "Forbidden"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            with Handler.lock:
                if u.path == "/api/save":
                    return self.send(200, save(self.target, self.map_id(q), body))
                if u.path == "/api/publish":
                    return self.send(200, publish(self.target, self.map_id(q)))
            return self.send(404, {"ok": False, "message": "Not found"})
        except Exception as e:
            log(f"Error: {type(e).__name__}: {e}")
            return self.send(500, {"ok": False, "message": f"{type(e).__name__}: {e}"})


def find_app_browser():
    """Edge (on every Windows 10/11 PC) or Chrome, which can show a page as a plain app window."""
    names = []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            names += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                      os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
    for p in names:
        if os.path.exists(p):
            return p
    for n in ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        if shutil.which(n):
            return shutil.which(n)
    return None


def open_window(url):
    """Show the editor in its own window (no tabs, no address bar). Its own browser profile
    keeps it a separate process, so closing the window can stop the editor."""
    exe = find_app_browser()
    if not exe:
        return None
    profile = os.path.join(DATA, "window-profile")
    os.makedirs(profile, exist_ok=True)
    args = [exe, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            "--window-size=1600,980", "--disable-features=Translate"]
    try:
        return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=0x08000000 if os.name == "nt" else 0)
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", default=os.path.normpath(os.path.join(HERE, "..", "..")))
    ap.add_argument("--map", help="open this map first")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--keep-running", action="store_true", help="don't stop when the editor tab is closed")
    ap.add_argument("--window", action="store_true",
                    help="open as an app window (Edge or Chrome app mode, no tabs or address bar); stops when it closes")
    ap.add_argument("--sat-from", metavar="FOLDERS",
                    help="map mod folders or .pbo files, separated by ';', for the full-detail satellite view "
                         "(default: the export's mods.txt)")
    a = ap.parse_args()

    t = Target(a.folder.strip('"'), [p.strip().strip('"') for p in (a.sat_from or "").split(";") if p.strip()])
    if not t.map_ids():
        raise SystemExit(f"No roads files (*_smooth.json) in {t.roads_dir}")
    Handler.target = t
    srv = None
    for port in range(a.port, a.port + 50):
        try:
            srv = Server(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if not srv:
        raise SystemExit("No free port for the editor.")
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    if a.map:
        url += "#" + a.map
    log(f"Road Editor for {t.folder} ({t.mode}): {url}")
    log("Leave this running while you edit. It stops by itself when the editor is closed.")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=website_manifest, daemon=True).start()
    win, started = None, time.time()
    if a.window:
        win = open_window(url)
        if not win:
            log("No Edge or Chrome found for an app window: opening your browser instead.")
    if not win and not a.no_browser:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(1 if win else 5)
            if win and win.poll() is not None:
                if time.time() - started < 8:
                    # handed over to a window that was already open: watch the page's pings instead
                    win = None
                    continue
                log("The editor window was closed: stopping.")
                break
            if not win and not a.keep_running and time.time() - Handler.last_ping[0] > 75:
                log("The editor tab was closed: stopping.")
                break
    except KeyboardInterrupt:
        pass
    srv.shutdown()


if __name__ == "__main__":
    main()
