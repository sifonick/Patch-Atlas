"""Build the road network straight from the game's road piece objects.

DayZ maps are built from road pieces (straights, curves, end caps and crossroads)
laid end to end. Each piece in the export has an exact position, heading and size,
so joining the pieces gives road centrelines that follow the road exactly, with
the road type from the piece's model (asf1 main road, asf2/asf3/city paved, grav
gravel, mud dirt track, path_* footpath).

Where each piece's ends are is not in the export, so it is measured from the map
itself: pieces of a model always meet their neighbours at the same spots, so the
spots where neighbours' ends cluster, in the piece's own frame, are its ends.
That works for any map and any road set, mods included, without a table.

Use from build_atlas_pack.py (build_piece_roads) or on its own:
    python road_pieces.py <export folder> [--preview out.png --at X,Z --span 800]
"""
import math
import re
from collections import defaultdict

PIECE_MODELS = r"/roads?/parts/|/roads?/bridges/|/roads?/crossroads?/"
LOOSE_MODELS = r"/path_"
PIECE_EXCLUDE = r"centerline|decal|sidewalk|kerb|marking|_sign|barrier"


class Grid:
    """Points in square buckets, for 'what is near here' without scipy."""

    def __init__(self, pts, cell):
        self.pts, self.cell = pts, cell
        self.b = defaultdict(list)
        for i, (x, z) in enumerate(pts):
            self.b[(int(x // cell), int(z // cell))].append(i)

    def near(self, x, z, r):
        c = self.cell
        out = []
        for gx in range(int((x - r) // c), int((x + r) // c) + 1):
            for gz in range(int((z - r) // c), int((z + r) // c) + 1):
                for i in self.b.get((gx, gz), ()):
                    px, pz = self.pts[i]
                    d = math.hypot(px - x, pz - z)
                    if d <= r:
                        out.append((d, i))
        out.sort()
        return out


def _to_world(o, lx, lz):
    a = math.radians(o["yaw"])
    ca, sa = math.cos(a), math.sin(a)
    return (o["x"] + lx * ca + lz * sa, o["z"] - lx * sa + lz * ca)


def _to_local(o, wx, wz):
    a = math.radians(o["yaw"])
    ca, sa = math.cos(a), math.sin(a)
    dx, dz = wx - o["x"], wz - o["z"]
    return (dx * ca - dz * sa, dx * sa + dz * ca)


def _median(v):
    v = sorted(v)
    return v[len(v) // 2]


def _first_guess(model, objs, loose=False):
    """Ends at both ends of the piece's long side; crossroads get all four sides.
    A straight laid in a row tells its true length by the spacing of the row."""
    o0 = objs[0]
    minx, _, minz, maxx, _, maxz = o0["bounds"]
    half_l, half_w = (maxz - minz) / 2, (maxx - minx) / 2
    cz = (minz + maxz) / 2
    cx = (minx + maxx) / 2
    centres = [(o["x"], o["z"]) for o in objs]
    g = Grid(centres, max(8.0, 2 * half_l + 2))
    steps = []
    for o in objs[:4000]:
        for d, j in g.near(o["x"], o["z"], 2 * half_l + 2):
            if d < 1:
                continue
            q = objs[j]
            dyaw = abs((q["yaw"] - o["yaw"] + 90) % 180 - 90)
            if dyaw > (40 if loose else 6):
                continue
            lx, lz = _to_local(o, q["x"], q["z"])
            if abs(lx) < (0.3 * abs(lz) + 0.6 if loose else 0.6):
                steps.append(round(abs(lz) * 4) / 4)
    if len(steps) >= max(6, len(objs) // 10):
        common = max(set(steps), key=steps.count)
        if steps.count(common) >= len(steps) * (0.15 if loose else 0.3) and common > 1:
            half_l = common / 2
    ends = [(cx, cz + half_l), (cx, cz - half_l)]
    if re.search(r"/kr_|crossroad", model):
        ends += [(cx + half_w, cz), (cx - half_w, cz)]
    return ends


def fit_piece_ends(pieces, report=None, loose=LOOSE_MODELS):
    """Find each piece model's ends (in the piece's own frame) from where the
    ends of neighbouring pieces sit. Returns {model: [(lx, lz), ...]}.
    Loosely laid pieces (footpaths overlap and wander) keep the first guess:
    their length from the spacing of pieces laid in a row."""
    loose = re.compile(loose, re.I)
    by_model = defaultdict(list)
    for p in pieces:
        by_model[p["model"]].append(p)
    ends = {m: _first_guess(m, objs, bool(loose.search(m))) for m, objs in by_model.items()}
    support = {}
    for radius in (4.0, 3.0, 2.0, 1.2, 0.8):
        world, owner = [], []
        for i, p in enumerate(pieces):
            for k, (lx, lz) in enumerate(ends[p["model"]]):
                world.append(_to_world(p, lx, lz))
                owner.append(i)
        g = Grid(world, 4.0)
        new = {}
        for m, objs in by_model.items():
            if loose.search(m):
                new[m] = ends[m]
                continue
            slots = []
            for k, (lx, lz) in enumerate(ends[m]):
                offs = []
                for p in objs[:3000]:
                    wx, wz = _to_world(p, lx, lz)
                    for d, j in g.near(wx, wz, radius):
                        if pieces[owner[j]] is p:
                            continue
                        offs.append(_to_local(p, *world[j]))
                        break
                n = min(len(objs), 3000)
                support[(m, k)] = len(offs) / n
                if len(offs) >= max(2, n * 0.08):
                    slots.append((_median([a for a, _ in offs]), _median([b for _, b in offs])))
                else:
                    slots.append((lx, lz))
            new[m] = slots
        ends = new
    # Crossroads get a guess on all four sides: drop the sides no road meets.
    for m in list(ends):
        if len(ends[m]) > 2:
            keep = [e for k, e in enumerate(ends[m]) if support.get((m, k), 0) >= 0.15]
            ends[m] = keep if len(keep) >= 2 else ends[m][:2]
    if report is not None:
        met = [support[(m, k)] for m in ends if not loose.search(m) for k in range(len(ends[m])) if (m, k) in support]
        report.append(f"Road pieces: {len(by_model)} piece models, ends measured from the map "
                      f"(median share of piece ends with a neighbour: {_median(met):.0%}).")
    return ends


def _chaikin(pts, n=2):
    for _ in range(n):
        if len(pts) < 3:
            return pts
        out = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            out.append((0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]))
            out.append((0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]))
        out.append(pts[-1])
        pts = out
    return pts


def build_piece_roads(objs, rules, report=None, trace_segments=None, tol_road=1.0, tol_path=2.5):
    """Road and footpath centrelines from road pieces.
    Returns (roads, road_classes, footpaths) as lists of [[x, z], ...].
    Footpath pieces are laid loosely (they overlap and wander), so when
    trace_segments is given they are drawn as lines and traced as one instead."""
    inc = re.compile(rules.get("roadPieceModels", PIECE_MODELS), re.I)
    exc = re.compile(rules.get("roadPieceExclude", PIECE_EXCLUDE), re.I)
    cls_rules = [(re.compile(p, re.I), c) for p, c in rules.get("roadObjectClasses", [])]
    pieces = []
    for o in objs:
        m = o["model"]
        if not inc.search(m) or exc.search(m):
            continue
        b = o["bounds"]
        if max(b[3] - b[0], b[5] - b[2]) < 1.5:
            continue
        c = next((v for r, v in cls_rules if r.search(m)), "paved")
        # crossroads and bridges take the class of the roads that meet them
        inherit = bool(re.search(r"/kr_|crossroad|bridge", m, re.I))
        pieces.append(dict(o, cls=c, inherit=inherit))
    traced_foot = None
    if trace_segments is not None:
        segs = []
        for p in pieces:
            if p["cls"] != "path":
                continue
            b = p["bounds"]
            h = (b[5] - b[2]) / 2
            segs.append((_to_world(p, 0, h), _to_world(p, 0, -h)))
        pieces = [p for p in pieces if p["cls"] != "path"]
        traced_foot = trace_segments(segs) if segs else []
    if not pieces:
        return [], [], traced_foot or []
    ends = fit_piece_ends(pieces, report)

    # Nodes: piece ends that meet (within tolerance) become one node.
    pts, kinds = [], []
    piece_nodes = []
    for p in pieces:
        ids = []
        for lx, lz in ends[p["model"]]:
            ids.append(len(pts))
            pts.append(_to_world(p, lx, lz))
            kinds.append(p["cls"] == "path")
        piece_nodes.append(ids)
    parent = list(range(len(pts)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    g = Grid(pts, 4.0)
    for i, (x, z) in enumerate(pts):
        r = tol_path if kinds[i] else tol_road
        for d, j in g.near(x, z, r):
            if j != i and (d <= tol_road or (kinds[i] and kinds[j])):
                parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i in range(len(pts)):
        groups[find(i)].append(i)
    node_xy = {}
    for r, ids in groups.items():
        node_xy[r] = (sum(pts[i][0] for i in ids) / len(ids), sum(pts[i][1] for i in ids) / len(ids))

    # Edges: one per two-ended piece; a crossroads is a hub with an edge per arm.
    edges = []  # (node_a, node_b, cls, inherit)
    hub = 0
    for p, ids in zip(pieces, piece_nodes):
        ns = [find(i) for i in ids]
        if len(ns) == 2:
            if ns[0] != ns[1]:
                edges.append([ns[0], ns[1], p["cls"], p["inherit"]])
        else:
            h = ("hub", hub)
            hub += 1
            node_xy[h] = (p["x"], p["z"])
            for n in ns:
                edges.append([h, n, p["cls"], p["inherit"]])
    adj = defaultdict(list)
    for k, (a, b, _, _) in enumerate(edges):
        adj[a].append(k)
        adj[b].append(k)
    # Inherited classes: take the class of a typed road met at either end.
    for _ in range(4):
        for e in edges:
            if not e[3]:
                continue
            seen = [edges[k][2] for n in (e[0], e[1]) for k in adj[n]
                    if not edges[k][3] and edges[k][2] != "path"]
            if seen:
                e[2], e[3] = max(set(seen), key=seen.count), False
    for e in edges:
        if e[3] and e[2] == "path":
            e[2] = "paved"

    # Chains: walk through nodes where exactly two edges of the same class meet.
    used = [False] * len(edges)

    def through(n, k):
        es = adj[n]
        if len(es) != 2:
            return None
        nk = es[0] if es[1] == k else es[1]
        if used[nk] or edges[nk][2] != edges[k][2]:
            return None
        return nk

    lines = []
    for k0 in range(len(edges)):
        if used[k0]:
            continue
        used[k0] = True
        a, b, c, _ = edges[k0]
        seq = [a, b]
        for side in (1, 0):
            k = k0
            while True:
                n = seq[-1] if side else seq[0]
                nk = through(n, k)
                if nk is None:
                    break
                used[nk] = True
                x, y = edges[nk][0], edges[nk][1]
                nxt = y if x == n else x
                if side:
                    seq.append(nxt)
                else:
                    seq.insert(0, nxt)
                k = nk
                if nxt == seq[0] if side else nxt == seq[-1]:
                    break
        lines.append((c, [node_xy[n] for n in seq]))

    roads, road_cls, foot = [], [], []
    for c, line in lines:
        pl = _chaikin(line, 2)
        pl = [[round(x, 2), round(z, 2)] for x, z in pl]
        if c == "path":
            foot.append(pl)
        else:
            roads.append(pl)
            road_cls.append(c)
    if traced_foot is not None:
        foot = traced_foot
    if report is not None:
        loose = sum(1 for n, es in adj.items() if len(es) == 1)
        report.append(f"Road pieces: {len(pieces)} pieces joined into {len(roads)} road lines and "
                      f"{len(foot)} footpaths; {loose} loose ends (dead ends, or pieces that do not meet).")
    return roads, road_cls, foot


def _closest_on_seg(p, a, b):
    ax, az = a
    dx, dz = b[0] - ax, b[1] - az
    L2 = dx * dx + dz * dz
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - az) * dz) / L2))
    return (ax + t * dx, az + t * dz)


def extend_ends(path_sets, reach=40.0, cone=35.0, near=2.5, own_skip=30.0):
    """Carry each loose line end straight on to the line or end it points at.
    Road pieces leave a side street stopping at the edge of the road it meets
    (no crossroads piece), so its centreline stops a few metres short. Nothing
    is moved: the line just gets one more point where it meets the other line.
    Returns the number of ends carried on."""
    lines = [p for s in path_sets for p in s]
    pts, owner = [], []
    for i, p in enumerate(lines):
        for j, v in enumerate(p):
            pts.append((v[0], v[1]))
            owner.append((i, j))
    g = Grid(pts, 10.0)
    end_at = defaultdict(int)
    for p in lines:
        for v in (p[0], p[-1]):
            end_at[(round(v[0] * 2), round(v[1] * 2))] += 1

    def loose(v):
        x, z = round(v[0] * 2), round(v[1] * 2)
        return sum(end_at.get((x + a, z + b), 0) for a in (-1, 0, 1) for b in (-1, 0, 1)) <= 1

    arc = []
    for p in lines:
        acc = [0.0]
        for a, b in zip(p, p[1:]):
            acc.append(acc[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        arc.append(acc)
    plans = []
    for i, p in enumerate(lines):
        if len(p) < 2:
            continue
        total = arc[i][-1]
        for side in (0, 1):
            e = p[0] if side == 0 else p[-1]
            if not loose(e):
                continue
            # direction: from a point ~6 m back along the line to the end
            back = None
            rng = range(1, len(p)) if side == 0 else range(len(p) - 2, -1, -1)
            for j in rng:
                d_arc = arc[i][j] if side == 0 else total - arc[i][j]
                back = p[j]
                if d_arc >= 6:
                    break
            dx, dz = e[0] - back[0], e[1] - back[1]
            dn = math.hypot(dx, dz)
            if dn < 0.5:
                continue
            dx, dz = dx / dn, dz / dn
            best = None
            for d, k in g.near(e[0], e[1], reach + 5):
                li, vj = owner[k]
                q = lines[li]
                for a, b in ((vj - 1, vj), (vj, vj + 1)):
                    if a < 0 or b >= len(q):
                        continue
                    if li == i:
                        ea = arc[i][a] if side == 0 else total - arc[i][b]
                        if ea < own_skip:
                            continue
                    c = _closest_on_seg(e, q[a], q[b])
                    vx, vz = c[0] - e[0], c[1] - e[1]
                    dist = math.hypot(vx, vz)
                    if dist < 0.3 or dist > reach:
                        continue
                    ang = math.degrees(math.acos(max(-1, min(1, (vx * dx + vz * dz) / dist))))
                    if ang > cone and not (dist < near and ang < 90):
                        continue
                    if dist > reach / 2 and ang > 12:
                        continue
                    score = dist * (1 + ang / 45)
                    if best is None or score < best[0]:
                        best = (score, c)
            if best:
                plans.append((i, side, best[1]))
    for i, side, c in plans:
        pt = [round(c[0], 2), round(c[1], 2)]
        if side == 0:
            lines[i].insert(0, pt)
        else:
            lines[i].append(pt)
    return len(plans)


if __name__ == "__main__":
    import argparse
    import os
    import sys
    import time
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from build_atlas_pack import Export, DEFAULT_RULES, trace_segments  # noqa: E402
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("export")
    ap.add_argument("--preview")
    ap.add_argument("--at", default=None, help="X,Z centre of the preview")
    ap.add_argument("--span", type=float, default=800)
    a = ap.parse_args()
    t = time.time()
    exp = Export(a.export)
    rep = []
    roads, rc, foot = build_piece_roads(exp.objects(), DEFAULT_RULES, rep,
                                        lambda segs: trace_segments(segs, exp.size))
    print("\n".join(rep), f"\n{time.time() - t:.0f}s")
    if a.preview:
        from PIL import Image, ImageDraw
        cx, cz = map(float, a.at.split(",")) if a.at else (exp.size / 2, exp.size / 2)
        S, sp = 1600, a.span
        img = Image.new("RGB", (S, S), (40, 44, 40))
        d = ImageDraw.Draw(img)
        col = {"main": (226, 98, 45), "paved": (240, 196, 63), "gravel": (195, 200, 201), "dirt": (181, 128, 79)}

        def px(p):
            return ((p[0] - cx + sp / 2) / sp * S, (cz + sp / 2 - p[1]) / sp * S)
        for pl in foot:
            d.line([px(p) for p in pl], fill=(239, 230, 210), width=2)
        for pl, c in zip(roads, rc):
            d.line([px(p) for p in pl], fill=col.get(c, (255, 0, 255)), width=4)
        for pl in roads + foot:
            for p in (pl[0], pl[-1]):
                x, y = px(p)
                d.ellipse([x - 4, y - 4, x + 4, y + 4], outline=(255, 0, 0))
        img.save(a.preview)
