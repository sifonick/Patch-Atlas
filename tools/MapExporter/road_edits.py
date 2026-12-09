"""Hand edits to a map's roads, kept apart from the generated roads so they survive a re-export.

The Road Editor (road_editor.py) writes them; the pack builder (build_atlas_pack.py) and the
website's pack installer (tools/MapPackInstaller) apply them again every time the roads are
generated or installed. Standard library only: the installer runs on a plain GitHub runner.

An edits file (schema PatchAtlasRoadEdits/1) holds, for each layer ("roads" and "footpaths"):

    remove   lines to take out: any road that lies entirely within `tolerance` metres of one
             of these lines is removed (so it still works when a re-export splits a road
             into pieces or moves it by a few centimetres)
    add      roads to put in, each {"points": [[x, z], ...], "class": "paved"}; a road that is
             already there (same line both ways, within the tolerance) is not added twice

A moved or reshaped road is a remove of the old line plus an add of the new one, and a
joined gap is the joined road(s) removed and the longer road added. Applying a file twice
gives the same result as applying it once.

Where edits files live:
    <export folder>/road-edits.json            edits made on an export before it is uploaded
    data/roads/edits/<key>.json  (repo, pack)   edits kept with the map on the website
"""
import json
import math
import os
import time

SCHEMA = "PatchAtlasRoadEdits/1"
LAYERS = ("roads", "footpaths")
DEFAULT_TOLERANCE = 3.0


# --------------------------------------------------------------------------- file

def empty(map_id=""):
    return {"schema": SCHEMA, "mapId": map_id, "tolerance": DEFAULT_TOLERANCE,
            "roads": {"remove": [], "add": []}, "footpaths": {"remove": [], "add": []}}


def normalise(doc, map_id=""):
    """A well-formed edits dict from whatever was read (missing parts filled in)."""
    out = empty(map_id or (doc or {}).get("mapId", ""))
    if not isinstance(doc, dict):
        return out
    out["tolerance"] = float(doc.get("tolerance") or DEFAULT_TOLERANCE)
    for k in ("updated", "note"):
        if doc.get(k):
            out[k] = doc[k]
    for layer in LAYERS:
        part = doc.get(layer) or {}
        out[layer]["remove"] = [clean_points(p) for p in part.get("remove", []) if len(clean_points(p)) >= 2]
        adds = []
        for a in part.get("add", []):
            pts = clean_points(a.get("points") if isinstance(a, dict) else a)
            if len(pts) >= 2:
                item = {"points": pts}
                if isinstance(a, dict) and a.get("class"):
                    item["class"] = str(a["class"])
                adds.append(item)
        out[layer]["add"] = adds
    return out


def load(path, map_id=""):
    if not path or not os.path.exists(path):
        return empty(map_id)
    with open(path, encoding="utf-8") as f:
        return normalise(json.load(f), map_id)


def save(path, doc):
    doc = dict(doc)
    doc["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def count(doc):
    return sum(len(doc[l]["remove"]) + len(doc[l]["add"]) for l in LAYERS)


def clean_points(pts):
    out = []
    for p in pts or []:
        try:
            q = [round(float(p[0]), 2), round(float(p[1]), 2)]
        except (TypeError, ValueError, IndexError):
            continue
        if not out or out[-1] != q:
            out.append(q)
    return out


# --------------------------------------------------------------------------- geometry

def simplify(pts, tol=0.4):
    """Douglas-Peucker: keeps a remove line small without moving it more than `tol` metres."""
    if len(pts) < 3:
        return [list(p) for p in pts]
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            d = seg_dist(pts[i], pts[a], pts[b])
            if d > best:
                best, bi = d, i
        if best > tol:
            keep[bi] = True
            stack += [(a, bi), (bi, b)]
    return [list(p) for p, k in zip(pts, keep) if k]


def seg_dist(p, a, b):
    ax, az = a[0], a[1]
    dx, dz = b[0] - ax, b[1] - az
    L = dx * dx + dz * dz
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - az) * dz) / L))
    return math.hypot(p[0] - ax - t * dx, p[1] - az - t * dz)


def bbox(pts):
    xs = [p[0] for p in pts]
    zs = [p[1] for p in pts]
    return min(xs), min(zs), max(xs), max(zs)


def length(pts):
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))


class Line:
    """A polyline with a coarse grid of its segments, for fast 'how far is this point' checks."""
    CELL = 25.0

    def __init__(self, pts):
        self.pts = pts
        self.box = bbox(pts)
        self.grid = {}
        c = self.CELL
        for i in range(len(pts) - 1):
            (x0, z0), (x1, z1) = pts[i][:2], pts[i + 1][:2]
            for gx in range(int(min(x0, x1) // c), int(max(x0, x1) // c) + 1):
                for gz in range(int(min(z0, z1) // c), int(max(z0, z1) // c) + 1):
                    self.grid.setdefault((gx, gz), []).append(i)

    def near(self, p, tol):
        """True when p is within tol metres of the line (tol must be under CELL)."""
        c = self.CELL
        gx, gz = int(p[0] // c), int(p[1] // c)
        seen = set()
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for i in self.grid.get((gx + dx, gz + dz), ()):
                    if i in seen:
                        continue
                    seen.add(i)
                    if seg_dist(p, self.pts[i], self.pts[i + 1]) <= tol:
                        return True
        return False


def samples(pts, step=2.0):
    """The line's points plus extra points every `step` metres along long segments."""
    out = []
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) // step))
        for k in range(n):
            t = k / n
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    out.append((pts[-1][0], pts[-1][1]))
    return out


def boxes_touch(a, b, pad):
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])


def within(pts, line, tol):
    """Every part of pts lies within tol metres of line."""
    if not boxes_touch(bbox(pts), line.box, tol):
        return False
    return all(line.near(p, tol) for p in samples(pts))


# --------------------------------------------------------------------------- apply

def apply_layer(paths, classes, part, tol, default_class="paved"):
    """Apply one layer's edits to paths (and their classes, None for footpaths).
    Returns (paths, classes, stats)."""
    stats = {"removed": 0, "added": 0, "alreadyThere": 0, "removeUnmatched": 0}
    removes = [Line(r) for r in part.get("remove", []) if len(r) >= 2]
    if removes:
        keep_p, keep_c = [], []
        hit = [False] * len(removes)
        for i, p in enumerate(paths):
            gone = False
            if len(p) >= 2:
                for j, r in enumerate(removes):
                    if within(p, r, tol):
                        gone = hit[j] = True
                        break
            if gone:
                stats["removed"] += 1
            else:
                keep_p.append(p)
                if classes is not None:
                    keep_c.append(classes[i])
        paths = keep_p
        classes = keep_c if classes is not None else None
        stats["removeUnmatched"] = hit.count(False)
    for a in part.get("add", []):
        pts = a["points"]
        if len(pts) < 2:
            continue
        line = Line(pts)
        L = length(pts)
        dup = False
        for p in paths:
            if len(p) >= 2 and abs(length(p) - L) <= 2 * tol + 0.05 * L and within(p, line, tol) and within(pts, Line(p), tol):
                dup = True
                break
        if dup:
            stats["alreadyThere"] += 1
            continue
        paths = paths + [pts]
        if classes is not None:
            classes = classes + [a.get("class") or default_class]
        stats["added"] += 1
    return paths, classes, stats


def apply_to_files(doc, roads_path, foot_path=None, log=print):
    """Apply an edits doc to a pair of roads JSON files in place. Returns a short summary."""
    doc = normalise(doc)
    tol = doc["tolerance"]
    said = []
    for layer, path in (("roads", roads_path), ("footpaths", foot_path)):
        part = doc[layer]
        if not path or not os.path.exists(path) or not (part["remove"] or part["add"]):
            continue
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        paths = d.get("paths") or []
        classes = d.get("pathClasses")
        if classes is not None and len(classes) != len(paths):
            classes = (classes + ["paved"] * len(paths))[: len(paths)]
        paths, classes, st = apply_layer(paths, classes, part, tol)
        d["paths"] = paths
        if classes is not None:
            d["pathClasses"] = classes
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
        msg = f"Road edits ({layer}): {st['removed']} removed, {st['added']} added"
        if st["alreadyThere"]:
            msg += f", {st['alreadyThere']} already there"
        if st["removeUnmatched"]:
            msg += f"; {st['removeUnmatched']} removals found nothing (already removed, or the road changed since)"
        said.append(msg)
        log(msg)
    return said


# --------------------------------------------------------------------------- merge

def same_line(a, b, tol):
    if len(a) < 2 or len(b) < 2:
        return False
    if abs(length(a) - length(b)) > 2 * tol + 0.05 * max(length(a), length(b)):
        return False
    return within(a, Line(b), tol) and within(b, Line(a), tol)


def add_change(doc, layer, removed=(), added=()):
    """Fold one save's changes into doc. removed: lines that were taken out (generated or
    earlier hand-added roads); added: {"points", "class"} roads that were put in."""
    tol = doc["tolerance"]
    part = doc[layer]
    for r in removed:
        r = clean_points(r)
        if len(r) < 2:
            continue
        # an earlier hand-added road taken out again: drop it from the adds, and still keep
        # the removal, which takes it out of roads files that already have it
        part["add"] = [a for a in part["add"] if not same_line(a["points"], r, tol)]
        if not any(same_line(x, r, tol) for x in part["remove"]):
            part["remove"].append(simplify(r))
    for a in added:
        pts = clean_points(a.get("points"))
        if len(pts) < 2:
            continue
        item = {"points": pts}
        if a.get("class"):
            item["class"] = a["class"]
        part["add"].append(item)
    return doc


def merge(base, extra):
    """Both edit sets together (used when a pack brings edits for a map that has its own)."""
    out = normalise(base)
    extra = normalise(extra)
    tol = out["tolerance"]
    for layer in LAYERS:
        for r in extra[layer]["remove"]:
            if not any(same_line(x, r, tol) for x in out[layer]["remove"]):
                out[layer]["remove"].append(r)
        for a in extra[layer]["add"]:
            if not any(same_line(x["points"], a["points"], tol) for x in out[layer]["add"]):
                out[layer]["add"].append(a)
    return out


# --------------------------------------------------------------------------- saves from the web

def fold_pending(roads_dir, log=print):
    """Apply saves the online Road Editor left in <roads_dir>/edits/pending/ (one file per save,
    schema PatchAtlasRoadEditsDelta/1: {mapId, roads: {removed, added}, footpaths: {...}}):
    each is folded into edits/<mapId>.json and applied to the map's roads files, then removed.
    A file that can't be used is moved to edits/failed/. Returns the number applied."""
    import re
    pend = os.path.join(roads_dir, "edits", "pending")
    if not os.path.isdir(pend):
        return 0
    done = 0
    for fn in sorted(os.listdir(pend)):
        if not fn.endswith(".json"):
            continue
        path = os.path.join(pend, fn)
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            mid = str(d.get("mapId") or "")
            roads = os.path.join(roads_dir, f"{mid}_smooth.json")
            if not re.match(r"^[a-z0-9][a-z0-9_\-]{0,63}$", mid) or not os.path.exists(roads):
                raise ValueError(f"unknown map '{mid}'")
            foot = os.path.join(roads_dir, f"{mid}_footpaths_smooth.json")
            edits_path = os.path.join(roads_dir, "edits", f"{mid}.json")
            doc = load(edits_path, mid)
            delta = empty(mid)
            for layer in LAYERS:
                part = d.get(layer) or {}
                removed = [clean_points(r) for r in part.get("removed", [])]
                removed = [r for r in removed if len(r) >= 2]
                added = [{"points": clean_points(a.get("points")), "class": a.get("class")}
                         for a in part.get("added", []) if isinstance(a, dict)]
                added = [{k: v for k, v in a.items() if v} for a in added if len(a["points"]) >= 2]
                add_change(doc, layer, removed, added)
                delta[layer] = {"remove": removed, "add": added}
            save(edits_path, doc)
            apply_to_files(delta, roads, foot if os.path.exists(foot) else None, log)
            os.remove(path)
            log(f"{fn}: applied to {mid}")
            done += 1
        except Exception as e:
            bad = os.path.join(roads_dir, "edits", "failed")
            os.makedirs(bad, exist_ok=True)
            os.replace(path, os.path.join(bad, fn))
            log(f"{fn}: not applied ({type(e).__name__}: {e}); moved to edits/failed/")
    return done


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Apply a road edits file to a map's roads JSON files, "
                                             "or (--fold-pending) the online Road Editor's saves.")
    ap.add_argument("edits", nargs="?")
    ap.add_argument("roads", nargs="?", help="<id>_smooth.json")
    ap.add_argument("footpaths", nargs="?", help="<id>_footpaths_smooth.json")
    ap.add_argument("--fold-pending", metavar="ROADS_DIR", help="apply <ROADS_DIR>/edits/pending/*.json")
    a = ap.parse_args()
    if a.fold_pending:
        print(f"{fold_pending(a.fold_pending)} save(s) applied")
    elif a.edits and a.roads:
        apply_to_files(load(a.edits), a.roads, a.footpaths)
    else:
        ap.error("give EDITS ROADS [FOOTPATHS], or --fold-pending ROADS_DIR")
