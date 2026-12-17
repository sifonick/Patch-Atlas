r"""Patch Atlas satellite review: look over a whole capture as one stitched map and pick the bad shots.

    python sat_review.py CAPTURES [--export EXPORT] [--window] [--port 8790]

CAPTURES is a top-down captures folder (Exports\captures\<world>, it holds capture.json and shots\).
The page shows the stitched map with the shot grid over it. The shot check's findings
(qa\qa.json, from map_capture.py check) are coloured in and selected to start with. Click a cell
to add or remove it, drag with Shift to select a box, and look at the raw screenshot of any cell.
Zoomed in, the view is stitched at full detail for what is on screen.

"Save selection" writes qa\retake.txt (and qa\selected.json). "Set aside for retake" also moves
those shots to shots-rejected\<time>\ and takes them off shots.jsonl, so the next export or
`map_capture.py capture` run takes just those again. Nothing is deleted.

It runs a small web server on this PC only (127.0.0.1) and stops when the page is closed.
"""
import argparse
import io
import json
import os
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import map_capture  # noqa: E402
import shot_qa  # noqa: E402

PAGE = os.path.join(HERE, "sat_review.html")
NAME_RE = re.compile(r"^r\d{3}_c\d{3}\.jpg$")
OVERVIEW_MAX = 4096       # pixels across the whole-map picture
VIEW_MAX = 1600           # most pixels across one detailed view


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


class Review:
    def __init__(self, folder, export=None):
        self.folder = os.path.abspath(folder)
        self.export = export
        self.lock = threading.Lock()
        self.load()

    def load(self):
        self.cap = map_capture.Captures(self.folder, export=self.export)
        log(f"Preparing {len(self.cap.shots)} shots (alignment and brightness, cached after the first time)")
        self.cap.prepare()
        self.size = float(self.cap.meta["worldSizeMetres"])
        self.planned = map_capture.planned_cells(self.cap)
        self.key = self.cap._cache_key()

    def qa(self):
        p = os.path.join(self.folder, "qa", "qa.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        return None

    def state(self):
        qa = self.qa()
        sel_p = os.path.join(self.folder, "qa", "selected.json")
        selected = None
        if os.path.exists(sel_p):
            with open(sel_p, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("shotsManifestSha256") == self.key:
                selected = d.get("selected")
        if selected is None:
            selected = (qa or {}).get("retake", []) if (qa or {}).get("shotsManifestSha256") == self.key else []
        cells = [{"i": i, "j": j, "file": map_capture.shot_name(i, j), "have": (i, j) in self.cap.shots}
                 for (i, j) in self.planned]
        cell_m = float(self.cap.meta["cellMetres"])
        return {"world": self.cap.meta.get("world"), "size": self.size, "cell": cell_m, "cells": cells,
                "mpp": float(self.cap.meta["calibration"]["metresPerPixel"]),
                "qa": {"checked": qa.get("checked"), "status": qa.get("status"), "current": qa.get("shotsManifestSha256") == self.key,
                       "flagged": qa.get("flagged", {}), "retake": qa.get("retake", [])} if qa else None,
                "selected": selected, "folder": self.folder, "overview": self.overview_info()}

    def overview_info(self):
        n = OVERVIEW_MAX
        return {"px": n, "mpp": self.size / n}

    def overview(self):
        """The whole map as one JPEG (cached in qa\\review-overview.jpg while the shots are unchanged)."""
        qa_dir = os.path.join(self.folder, "qa")
        os.makedirs(qa_dir, exist_ok=True)
        path = os.path.join(qa_dir, "review-overview.jpg")
        tag = os.path.join(qa_dir, "review-overview.key")
        key = self.key + "|" + map_capture.STITCH_VERSION + f"|{OVERVIEW_MAX}"
        if os.path.exists(path) and os.path.exists(tag) and open(tag, encoding="utf-8").read() == key:
            with open(path, "rb") as f:
                return f.read()
        from PIL import Image
        n = OVERVIEW_MAX
        mpp = self.size / n
        log(f"Stitching the whole-map picture ({n} x {n} px, {mpp:.1f} m per pixel); a minute or two, once")
        import numpy as np
        out = np.zeros((n, n, 3), np.uint8)
        band = 256
        with self.lock:
            for y in range(0, n, band):
                h = min(band, n - y)
                out[y:y + h] = self.cap.render(0.0, self.size - y * mpp, mpp, n, h, feather=max(40.0, mpp))
        buf = io.BytesIO()
        Image.fromarray(out).save(buf, "JPEG", quality=85)
        data = buf.getvalue()
        with open(path, "wb") as f:
            f.write(data)
        with open(tag, "w", encoding="utf-8") as f:
            f.write(key)
        return data

    def view(self, x0, z1, mpp, w, h):
        from PIL import Image
        w, h = max(16, min(VIEW_MAX, int(w))), max(16, min(VIEW_MAX, int(h)))
        mpp = max(float(self.cap.meta["calibration"]["metresPerPixel"]) * 0.5, float(mpp))
        with self.lock:
            img = self.cap.render(float(x0), float(z1), mpp, w, h)
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, "JPEG", quality=88)
        return buf.getvalue()

    def save(self, names, set_aside=False):
        names = sorted({n for n in names if NAME_RE.match(n)})
        qa_dir = os.path.join(self.folder, "qa")
        os.makedirs(qa_dir, exist_ok=True)
        with open(os.path.join(qa_dir, "retake.txt"), "w", encoding="utf-8") as f:
            f.write("".join(n + "\n" for n in names))
        with open(os.path.join(qa_dir, "selected.json"), "w", encoding="utf-8") as f:
            json.dump({"selected": names, "shotsManifestSha256": self.key,
                       "saved": time.strftime("%Y-%m-%dT%H:%M:%S")}, f, indent=1)
        moved = 0
        if set_aside and names:
            with self.lock:
                moved = shot_qa.retake(self.folder, names)
                os.remove(os.path.join(qa_dir, "selected.json"))
                self.load()
            log(f"Set aside {moved} shot(s) in shots-rejected; the next capture run takes them again.")
        return {"saved": len(names), "moved": moved}


class Server(ThreadingHTTPServer):
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    review = None
    last_ping = time.time()

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self.local():
            return self.send(403, {"error": "local only"})
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        Handler.last_ping = time.time()
        r = self.review
        try:
            if u.path == "/":
                with open(PAGE, "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/state":
                return self.send(200, r.state())
            if u.path == "/api/ping":
                return self.send(200, {"ok": True})
            if u.path == "/overview.jpg":
                return self.send(200, r.overview(), "image/jpeg")
            if u.path == "/view.jpg":
                return self.send(200, r.view(q["x0"], q["z1"], q["mpp"], q["w"], q["h"]), "image/jpeg")
            m = re.match(r"^/shot/(r\d{3}_c\d{3}\.jpg)$", u.path)
            if m:
                p = os.path.join(r.folder, "shots", m.group(1))
                if not os.path.exists(p):
                    return self.send(404, {"error": "no such shot"})
                with open(p, "rb") as f:
                    return self.send(200, f.read(), "image/jpeg")
            return self.send(404, {"error": "not found"})
        except (KeyError, ValueError) as e:
            return self.send(400, {"error": str(e)})

    def do_POST(self):
        if not self.local() or self.headers.get("Origin") not in (None, f"http://{self.headers.get('Host')}"):
            return self.send(403, {"error": "local only"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            return self.send(413, {"error": "too big"})
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/api/save":
            return self.send(200, self.review.save(body.get("selected") or [], bool(body.get("setAside"))))
        return self.send(404, {"error": "not found"})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("captures")
    ap.add_argument("--export", help="Map Exporter folder (only needed if the captures have no heights.npz)")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--window", action="store_true", help="open as an app window (Edge or Chrome)")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    Handler.review = Review(a.captures.strip('"'), a.export)
    srv = None
    for port in range(a.port, a.port + 50):
        try:
            srv = Server(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if not srv:
        raise SystemExit("No free port for the review page.")
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    log(f"Satellite review for {Handler.review.folder}: {url}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    opened = False
    if a.window:
        import road_editor
        opened = bool(road_editor.open_window(url))
    if not opened and not a.no_browser:
        webbrowser.open(url)
    Handler.last_ping = time.time()
    # stop once the page has been gone for a while (it pings every 15 s; the first stitch can take minutes)
    while time.time() - Handler.last_ping < 300 or a.no_browser:
        time.sleep(5)
    log("The review page was closed; stopping.")


if __name__ == "__main__":
    main()
