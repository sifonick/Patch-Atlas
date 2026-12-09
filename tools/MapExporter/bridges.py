"""Bridges for the map, taken from the map's placed bridge objects.

Every bridge in a DayZ map is a placed object (dz/structures/roads/bridges/...,
dz/structures/rail/bridges/..., or a mod's own bridge models). Each object has a
position, a heading and its model's size, so its deck can be laid down exactly:
this finds the bridge objects, works out which way each one runs (along the road
that crosses it, else along its long side), and joins pieces laid end to end
into one bridge.

The result is data/roads/<map>_bridges.json, beside the roads file:
    {"format": "PatchAtlasBridges/1", "mapId": ..., "bridges": [
        {"kind": "road"|"rail"|"foot", "points": [[x, z], ...], "width": metres,
         "deck": metres above sea level, "models": ["bridge_wood_25", ...]}, ...]}
"points" is the bridge's centreline from one end to the other.

Use from build_atlas_pack.py (build_bridges), or on its own:
    python bridges.py OBJECTS.json.gz OUT.json [--roads ROADS.json] [--map-id ID]
"""
import argparse
import gzip
import json
import math
import re

BRIDGE_MODELS = r"/bridges?/|bridge"
# parts of bridges that are not the deck, and things that are only called bridges
BRIDGE_EXCLUDE = (r"pillar|silobig|obstacle|stairbridge|railing|lightpost|_lamp|_sign|_step|"
                  r"decal|proxy|ruin|wreck")
RAIL = r"/rail/|rail_bridge|railway"
# pillars carrying a road whose deck is made of ordinary road pieces (Nasdara's motorway viaducts)
PILLARS = r"/bridges?/.*pillar"
FOOT = r"footbridge|foot_bridge|pier_floating|bridge_wooden(?!_?big)|ice_snowy_bridge|crenbridge"


def _to_world(o, lx, lz):
    a = math.radians(o["yaw"])
    ca, sa = math.cos(a), math.sin(a)
    return (o["x"] + lx * ca + lz * sa, o["z"] - lx * sa + lz * ca)


def find(objs, include=BRIDGE_MODELS, exclude=BRIDGE_EXCLUDE):
    inc, exc = re.compile(include, re.I), re.compile(exclude, re.I)
    return [o for o in objs if inc.search(o["model"]) and not exc.search(o["model"])]


class _Segs:
    """Road segments in buckets, for 'which way does the road run here'."""

    def __init__(self, paths, cell=50.0):
        self.cell, self.b, self.paths = cell, {}, paths
        for pi, p in enumerate(paths):
            # skip stubs: a short piece (often the bridge itself, laid across by mistake) says little
            if sum(math.hypot(p[k][0] - p[k - 1][0], p[k][1] - p[k - 1][1]) for k in range(1, len(p))) < 20:
                continue
            for i in range(1, len(p)):
                a, b = p[i - 1], p[i]
                for gx in range(int(min(a[0], b[0]) // cell), int(max(a[0], b[0]) // cell) + 1):
                    for gz in range(int(min(a[1], b[1]) // cell), int(max(a[1], b[1]) // cell) + 1):
                        self.b.setdefault((gx, gz), []).append((pi, i))

    def _along(self, p, i, t, dist):
        """The point `dist` metres along path p from segment i (start i-1) at fraction t."""
        step = 1 if dist > 0 else -1
        x = p[i - 1][0] + t * (p[i][0] - p[i - 1][0])
        z = p[i - 1][1] + t * (p[i][1] - p[i - 1][1])
        left, k = abs(dist), (i if step > 0 else i - 1)
        while 0 <= k < len(p):
            d = math.hypot(p[k][0] - x, p[k][1] - z)
            if d >= left:
                f = left / d if d else 0
                return (x + f * (p[k][0] - x), z + f * (p[k][1] - z))
            left -= d
            x, z = p[k]
            k += step
        return (x, z)

    def direction(self, x, z, r, span=8.0):
        """Unit direction of the nearest road within r metres, measured over `span`
        metres either side (so a kink in the line doesn't mislead it), or None."""
        best, bd = None, r
        gx, gz = int(x // self.cell), int(z // self.cell)
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for pi, i in self.b.get((gx + dx, gz + dz), ()):
                    a, b = self.paths[pi][i - 1], self.paths[pi][i]
                    vx, vz = b[0] - a[0], b[1] - a[1]
                    L = vx * vx + vz * vz
                    if not L:
                        continue
                    t = max(0.0, min(1.0, ((x - a[0]) * vx + (z - a[1]) * vz) / L))
                    d = math.hypot(x - a[0] - t * vx, z - a[1] - t * vz)
                    if d < bd:
                        bd, best = d, (pi, i, t)
        if best is None:
            return None
        p = self.paths[best[0]]
        a, b = self._along(p, best[1], best[2], -span), self._along(p, best[1], best[2], span)
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        return ((b[0] - a[0]) / L, (b[1] - a[1]) / L) if L > 1 else None


def _piece(o, roads):
    """A bridge object as a straight deck: (a, b, width, kind, deck height, model name)."""
    minx, miny, minz, maxx, maxy, maxz = o["bounds"]
    sx, sz = maxx - minx, maxz - minz
    cx, cz = (minx + maxx) / 2, (minz + maxz) / 2
    m = o["model"].lower()
    kind = "rail" if re.search(RAIL, m) else "foot" if re.search(FOOT, m) else "road"
    along_z = sz >= sx
    if kind == "rail":
        along_z = True   # rail bridge pieces always carry their tracks along the model's Z
    elif roads is not None:
        c = _to_world(o, cx, cz)
        d = roads.direction(c[0], c[1], max(4.0, min(sx, sz) / 2))
        if d:
            ex = _to_world(o, 1, 0)
            ux, uz = ex[0] - o["x"], ex[1] - o["z"]      # the model's X axis in the world
            along_z = abs(d[0] * ux + d[1] * uz) < 0.7071
    if along_z:
        a, b, w = _to_world(o, cx, minz), _to_world(o, cx, maxz), sx
    else:
        a, b, w = _to_world(o, minx, cz), _to_world(o, maxx, cz), sz
    name = m.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return [list(a), list(b)], w, kind, o.get("y", 0) + maxy, name


def _join(pieces, tol=2.5, max_turn=35):
    """Join pieces whose ends meet, end to end, into longer bridges. Pieces often
    overlap a little (a 25 m bridge model is slightly longer than its spacing), so
    ends count as meeting within 25% of the shorter piece's length."""
    items = [{"pts": p[0], "w": [p[1]], "kind": p[2], "deck": [p[3]], "models": [p[4]],
              "seg": math.dist(p[0][0], p[0][1])} for p in pieces]
    changed = True
    while changed:
        changed = False
        for i, A in enumerate(items):
            if A is None:
                continue
            for j in range(len(items)):
                B = items[j]
                if j == i or B is None or B["kind"] != A["kind"]:
                    continue
                for ra in (False, True):
                    pa = A["pts"][::-1] if ra else A["pts"]           # pa ends at the joint
                    for rb in (False, True):
                        pb = B["pts"][::-1] if rb else B["pts"]       # pb starts at the joint
                        if math.dist(pa[-1], pb[0]) > max(tol, 0.25 * min(A["seg"], B["seg"])):
                            continue
                        da = (pa[-1][0] - pa[-2][0], pa[-1][1] - pa[-2][1])
                        db = (pb[1][0] - pb[0][0], pb[1][1] - pb[0][1])
                        la, lb = math.hypot(*da), math.hypot(*db)
                        if la and lb and math.degrees(math.acos(max(-1, min(1, (da[0] * db[0] + da[1] * db[1]) / (la * lb))))) > max_turn:
                            continue
                        mid = [(pa[-1][0] + pb[0][0]) / 2, (pa[-1][1] + pb[0][1]) / 2]
                        A["pts"] = pa[:-1] + [mid] + pb[1:]
                        A["w"] += B["w"]; A["deck"] += B["deck"]; A["models"] += B["models"]
                        A["seg"] = min(A["seg"], B["seg"])
                        items[j] = None
                        changed = True
                        break
                    if items[j] is None:
                        break
    out = []
    for it in items:
        if it is None:
            continue
        pts = [[round(x, 2), round(z, 2)] for x, z in it["pts"]]
        models = sorted(set(it["models"]))
        out.append({"kind": it["kind"], "points": pts, "width": round(max(it["w"]), 2),
                    "deck": round(sum(it["deck"]) / len(it["deck"]), 2), "models": models})
    out = _drop_covered(out)
    out.sort(key=lambda b: (b["points"][0][0], b["points"][0][1]))
    return out


def _seg_dist(p, a, b):
    vx, vz = b[0] - a[0], b[1] - a[1]
    L = vx * vx + vz * vz
    t = max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vz) / L)) if L else 0.0
    return math.hypot(p[0] - a[0] - t * vx, p[1] - a[1] - t * vz)


def _length(pts):
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def _drop_covered(bridges):
    """Drop a short piece lying wholly on a longer bridge's deck (e.g. the middle
    span between a motorway's two carriageways), so it isn't drawn across it."""
    order = sorted(range(len(bridges)), key=lambda i: -_length(bridges[i]["points"]))
    keep = []
    for i in order:
        b = bridges[i]
        covered = any(
            all(min(_seg_dist(p, o["points"][k], o["points"][k + 1]) for k in range(len(o["points"]) - 1)) <= o["width"] / 2
                for p in b["points"])
            for o in keep if o["kind"] == b["kind"])
        if not covered:
            keep.append(b)
    return keep


def cross_stubs(paths, bridges):
    """Indices of road paths that are only a short piece laid across a road bridge's deck
    (the road builder sometimes lays a bridge model crosswise): they draw a little bar
    across the bridge and should go. The road itself runs along the bridge already."""
    out = []
    for pi, p in enumerate(paths):
        if len(p) < 2:
            continue
        L = sum(math.dist(p[i], p[i - 1]) for i in range(1, len(p)))
        for b in bridges:
            q = b["points"]
            if b["kind"] == "rail" or L > b["width"] + 5:
                continue
            if not all(min(_seg_dist(pt, q[i], q[i + 1]) for i in range(len(q) - 1)) <= b["width"] / 2 + 1 for pt in p):
                continue
            i = min(range(len(q) - 1), key=lambda i: _seg_dist(p[0], q[i], q[i + 1]))
            v = (p[-1][0] - p[0][0], p[-1][1] - p[0][1])
            w = (q[i + 1][0] - q[i][0], q[i + 1][1] - q[i][1])
            lv, lw = math.hypot(*v), math.hypot(*w)
            if lv and lw and abs(v[0] * w[0] + v[1] * w[1]) / (lv * lw) < 0.5:
                out.append(pi)
                break
    return out


def _viaducts(objs, road_paths, decks, classes=None, reach=20.0, gap=60.0, over=8.0):
    """Bridges over pillars: a road passing over a row of bridge pillars is a bridge from the
    first pillar to the last (plus a little), following the road. Pillars under a bridge that
    has its own deck are left out."""
    pr = re.compile(PILLARS, re.I)
    pillars = [o for o in objs if pr.search(o["model"])]
    if not pillars or not road_paths:
        return []
    def on_deck(x, z):
        return any(min(_seg_dist((x, z), b[0][k], b[0][k + 1]) for k in range(len(b[0]) - 1)) <= b[1] / 2 + 6 for b in decks)
    # long hard-surfaced roads only: not the bars laid across, nor tracks running underneath
    paths = [p for i, p in enumerate(road_paths) if len(p) >= 2 and _length(p) >= 60
             and not (classes and i < len(classes) and classes[i] in ("dirt", "gravel", "foot"))]
    segs = _Segs(paths)
    arcs = []
    for p in paths:
        a = [0.0]
        for i in range(1, len(p)):
            a.append(a[-1] + math.dist(p[i], p[i - 1]))
        arcs.append(a)
    hits = {}   # path -> [arc positions of the pillars under it]
    for o in pillars:
        if on_deck(o["x"], o["z"]):
            continue
        gx, gz = int(o["x"] // segs.cell), int(o["z"] // segs.cell)
        found = {}
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for pi, i in segs.b.get((gx + dx, gz + dz), ()):
                    a, b = segs.paths[pi][i - 1], segs.paths[pi][i]
                    vx, vz = b[0] - a[0], b[1] - a[1]
                    L = vx * vx + vz * vz
                    t = max(0.0, min(1.0, ((o["x"] - a[0]) * vx + (o["z"] - a[1]) * vz) / L)) if L else 0.0
                    d = math.hypot(o["x"] - a[0] - t * vx, o["z"] - a[1] - t * vz)
                    if d <= reach and (pi not in found or d < found[pi][0]):
                        found[pi] = (d, arcs[pi][i - 1] + t * math.sqrt(L))
        for pi, (d, at) in found.items():   # every road over it (a motorway has two)
            hits.setdefault(pi, []).append((at, o["x"], o["z"]))
    out = []
    for pi, rows in hits.items():
        rows.sort()
        # the road must run along the row of pillars, not cross it (a road passing under)
        if len(rows) >= 2:
            rx, rz = rows[-1][1] - rows[0][1], rows[-1][2] - rows[0][2]
            d = segs.direction(rows[len(rows) // 2][1], rows[len(rows) // 2][2], reach + 1)
            if d and math.hypot(rx, rz) > 1 and abs(d[0] * rx + d[1] * rz) / math.hypot(rx, rz) < 0.9:
                continue
        ats = [r[0] for r in rows]
        runs, cur = [], [ats[0]]
        for a in ats[1:]:
            if a - cur[-1] > gap:
                runs.append(cur)
                cur = [a]
            else:
                cur.append(a)
        runs.append(cur)
        p, arc = segs.paths[pi], arcs[pi]
        for run in runs:
            if len(run) < 3:
                continue
            a0, a1 = max(0.0, run[0] - over), min(arc[-1], run[-1] + over)
            pts = []
            for i in range(1, len(p)):
                if arc[i] < a0 or arc[i - 1] > a1:
                    continue
                for at in (max(a0, arc[i - 1]), min(a1, arc[i])):
                    f = (at - arc[i - 1]) / (arc[i] - arc[i - 1]) if arc[i] > arc[i - 1] else 0
                    q = [round(p[i - 1][0] + f * (p[i][0] - p[i - 1][0]), 2), round(p[i - 1][1] + f * (p[i][1] - p[i - 1][1]), 2)]
                    if not pts or math.dist(pts[-1], q) > 0.5:
                        pts.append(q)
            if len(pts) >= 2 and _length(pts) >= 30:
                out.append({"kind": "road", "points": pts, "width": 12.0, "deck": 0, "models": ["viaduct (pillars)"]})
    return out


def build_bridges(objs, road_paths=None, map_id="", size=None, road_classes=None):
    found = find(objs)
    roads = _Segs(road_paths) if road_paths else None
    bridges = _join([_piece(o, roads) for o in found])
    bridges += _viaducts(objs, road_paths, [(b["points"], b["width"]) for b in bridges], road_classes)
    doc = {"format": "PatchAtlasBridges/1", "mapId": map_id, "bridges": bridges}
    if size:
        doc["worldSizeMetres"] = size
    return doc, len(found)


def objects_from_dump(path):
    """Objects from a data/objects/<map>_objects.json.gz dump (the website's copy)."""
    op = gzip.open if path.endswith(".gz") else open
    with op(path, "rt", encoding="utf-8") as f:
        d = json.load(f)
    ix = {k: i for i, k in enumerate(d["fields"])}
    return [{"model": r[ix["model"]], "x": r[ix["x"]], "y": r[ix["elevation"]], "z": r[ix["z"]],
             "yaw": r[ix["yaw"]], "bounds": r[ix["modelBounds"]]} for r in d["objects"]], d


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("objects", help="objects dump (data/objects/<map>_objects.json.gz)")
    ap.add_argument("out", help="bridges file to write (data/roads/<map>_bridges.json)")
    ap.add_argument("--roads", help="the map's roads file, to tell which way each bridge runs")
    ap.add_argument("--map-id")
    ap.add_argument("--stub-delta", metavar="FILE",
                    help="also write a Road Editor save (PatchAtlasRoadEditsDelta/1) that removes road pieces "
                         "laid across bridges; put it in data/roads/edits/pending/ to apply it")
    a = ap.parse_args()
    objs, d = objects_from_dump(a.objects)
    paths = classes = None
    if a.roads:
        with open(a.roads, encoding="utf-8") as f:
            rd = json.load(f)
        paths, classes = rd["paths"], rd.get("pathClasses")
    doc, n = build_bridges(objs, paths, a.map_id or d.get("mapId", ""), d.get("worldSizeMetres"), classes)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"))
    if a.stub_delta and paths:
        stubs = [paths[i] for i in cross_stubs(paths, doc["bridges"])]
        if stubs:
            with open(a.stub_delta, "w", encoding="utf-8") as f:
                json.dump({"schema": "PatchAtlasRoadEditsDelta/1", "mapId": doc["mapId"],
                           "note": "Road pieces laid across bridges, removed by bridges.py",
                           "roads": {"removed": stubs, "added": []}, "footpaths": {"removed": [], "added": []}},
                          f, separators=(",", ":"))
        print(f"{len(stubs)} road pieces laid across bridges" + (f" -> {a.stub_delta}" if stubs else ""))
    kinds = {}
    for b in doc["bridges"]:
        kinds[b["kind"]] = kinds.get(b["kind"], 0) + 1
    print(f"{n} bridge pieces -> {len(doc['bridges'])} bridges ({', '.join(f'{v} {k}' for k, v in sorted(kinds.items()))}) -> {a.out}")


if __name__ == "__main__":
    main()
