"""Patch Atlas Road Editor: fix a map's roads by hand, in your browser.

    python road_editor.py [FOLDER] [--map ID] [--port 8765] [--no-browser]

FOLDER is any of:
    an export folder (holds meta.txt and pack/)   edits go to <export>/road-edits.json and into
                                                  the pack and its zip, ready to upload
    a map pack folder (holds pack.json)           edits go to data/roads/edits/<id>.json
    a Patch Atlas repo checkout (holds data/roads) edits go to data/roads/edits/<key>.json
Default: the repo this file is in.

It starts a small web server on this PC only (127.0.0.1) and opens the editor page. Each
save writes the edits file and updates the roads files straight away; the edits file is
what makes them last: the pack builder and the website's pack installer apply it again
whenever the roads are generated or installed (see road_edits.py). The server stops by
itself a minute after the editor's browser tab is closed. Standard library only.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import road_edits  # noqa: E402

PAGE = os.path.join(HERE, "road_editor.html")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,63}$")
# Pack ids are world names; the website's tile folders use short keys.
WORLD_KEYS = {"chernarusplus": "chernarus", "enoch": "livonia"}
ONLINE_TILES = "https://raw.githubusercontent.com/sifonick/Patch-Atlas/main/maps/atlas/tiles/{key}/{layer}/{{z}}/{{x}}/{{y}}.jpg"
ONLINE_KEYS = {"chernarus", "livonia", "sakhal", "nasdara", "custommap2"}


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


class Target:
    """Where the roads, edits and tiles of a folder are."""

    def __init__(self, folder):
        f = os.path.abspath(folder)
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

    def tiles(self, mid):
        out = {}
        for layer in ("sat", "topo"):
            d = os.path.join(self.tiles_dir, mid, layer)
            if os.path.isdir(d):
                zs = [int(z) for z in os.listdir(d) if z.isdigit()]
                ext = "jpg"
                for z in sorted(zs):
                    for root, _, files in os.walk(os.path.join(d, str(z))):
                        if files:
                            ext = files[0].rsplit(".", 1)[-1]
                            break
                    break
                if zs:
                    out[layer] = {"url": f"/tiles/{mid}/{layer}/{{z}}/{{x}}/{{y}}.{ext}", "maxZoom": max(zs), "local": True}
            if layer not in out:
                key = WORLD_KEYS.get(mid, mid)
                if key in ONLINE_KEYS:
                    out[layer] = {"url": ONLINE_TILES.format(key=key, layer=layer), "maxZoom": 6, "local": False}
        return out


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def map_info(t, mid):
    d = read_json(t.roads(mid))
    edits = road_edits.load(t.edits_path(mid), mid)
    return {"id": mid, "name": d.get("map") or mid, "size": d.get("worldSizeMetres") or 0,
            "edits": road_edits.count(edits), "tiles": t.tiles(mid)}


def map_data(t, mid):
    d = read_json(t.roads(mid))
    paths = d.get("paths") or []
    cls = d.get("pathClasses") or ["paved"] * len(paths)
    out = {"id": mid, "name": d.get("map") or mid, "size": d.get("worldSizeMetres") or 0,
           "roads": {"paths": paths, "classes": cls}, "footpaths": {"paths": []},
           "classNames": d.get("pathClassValues") or {}, "tiles": t.tiles(mid),
           "editsFile": t.edits_path(mid), "mode": t.mode,
           "edits": road_edits.count(road_edits.load(t.edits_path(mid), mid))}
    fp = t.foot(mid)
    if fp:
        out["footpaths"]["paths"] = read_json(fp).get("paths") or []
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
                return self.send(200, {"ok": True})
            if u.path == "/api/maps":
                return self.send(200, {"mode": t.mode, "folder": t.folder,
                                       "maps": [map_info(t, m) for m in t.map_ids()]})
            if u.path == "/api/map":
                return self.send(200, map_data(t, self.map_id(q)))
            if u.path.startswith("/tiles/"):
                parts = u.path.split("/")[2:]
                if len(parts) != 5 or not ID_RE.match(parts[0]) or parts[1] not in ("sat", "topo") \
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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", default=os.path.normpath(os.path.join(HERE, "..", "..")))
    ap.add_argument("--map", help="open this map first")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--keep-running", action="store_true", help="don't stop when the editor tab is closed")
    a = ap.parse_args()

    t = Target(a.folder.strip('"'))
    if not t.map_ids():
        raise SystemExit(f"No roads files (*_smooth.json) in {t.roads_dir}")
    Handler.target = t
    srv = None
    for port in range(a.port, a.port + 50):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if not srv:
        raise SystemExit("No free port for the editor.")
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    if a.map:
        url += "#" + a.map
    log(f"Road Editor for {t.folder} ({t.mode}): {url}")
    log("Leave this window open while you edit. It closes itself a minute after the editor tab is closed.")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if not a.no_browser:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(5)
            if not a.keep_running and time.time() - Handler.last_ping[0] > 75:
                log("The editor tab was closed: stopping.")
                break
    except KeyboardInterrupt:
        pass
    srv.shutdown()


if __name__ == "__main__":
    main()
