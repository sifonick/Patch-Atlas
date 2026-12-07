#!/usr/bin/env python3
"""Join road and footpath ends that stop just short of each other.

The exporter traces roads from a 1 m surface raster. Where roads meet, the
traced pieces end on different pixels of the junction, so their ends sit
0.5 to a few metres apart and the map shows small gaps. This moves:

  * ends that are close to other ends to one shared point (their middle), and
  * an end that is close to the side of another line onto that line, and
  * two loose ends that face each other across a short break (where the surface
    raster has a gap, e.g. at a bridge, culvert or building) into one line, and
  * a loose end that points straight at a line a little further on, on to it.

Ends further apart than the tolerance are left alone, so real dead ends stay.

    python road_joins.py <roads.json> [<footpaths.json>] [--tolerance 6] [--reach 15] [--gap 40] [--in-place]

Without --in-place it writes <name>.joined.json beside each file.
Pure Python (no numpy needed), so the installer can use it too.
"""
import argparse
import json
import math
import os


def _seg_closest(p, a, b):
    ax, az = a
    dx, dz = b[0] - ax, b[1] - az
    L2 = dx * dx + dz * dz
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - az) * dz) / L2))
    q = (ax + t * dx, az + t * dz)
    return q, math.hypot(p[0] - q[0], p[1] - q[1])


def _set_end(p, side, q):
    """Move a line's end to q. A short move replaces the end; a longer one adds
    q as a new end, so the line keeps its own shape and just reaches q."""
    e = p[side]
    if math.hypot(q[0] - e[0], q[1] - e[1]) <= 1.0:
        p[side] = q
    elif side == 0:
        p.insert(0, q)
    else:
        p.append(q)


def join_ends(path_sets, tol=6.0, reach=15.0, cone=25.0, gap=40.0, pair_cone=40.0):
    """path_sets: list of lists of paths ([[x, z], ...]); changed in place.
    Then two loose ends up to `gap` metres apart that face each other (each
    within `pair_cone` degrees) are joined, and ends still loose that point at
    another line within `reach` metres (inside a `cone` degree cone) are
    carried on to it.
    Returns (ends joined, ends moved onto lines, ends bridged in pairs, ends carried on)."""
    paths = [p for ps in path_sets for p in ps if len(p) >= 2]
    cell = max(tol, 1.0)

    def key(x, z):
        return int(math.floor(x / cell)), int(math.floor(z / cell))

    # 1. ends near ends -> shared point
    ends = []  # (path index, 0 or -1)
    grid = {}
    for i, p in enumerate(paths):
        for side in (0, -1):
            k = len(ends)
            ends.append((i, side))
            grid.setdefault(key(*p[side]), []).append(k)
    parent = list(range(len(ends)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for k, (i, side) in enumerate(ends):
        x, z = paths[i][side]
        gx, gz = key(x, z)
        for ox in (-1, 0, 1):
            for oz in (-1, 0, 1):
                for m in grid.get((gx + ox, gz + oz), ()):
                    if m <= k:
                        continue
                    j, s2 = ends[m]
                    if j == i and len(paths[i]) < 4:
                        continue  # both ends of a tiny piece
                    q = paths[j][s2]
                    if math.hypot(q[0] - x, q[1] - z) <= tol:
                        parent[find(m)] = find(k)
    groups = {}
    for k in range(len(ends)):
        groups.setdefault(find(k), []).append(k)
    snapped = set()
    joined = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        pts = [paths[ends[k][0]][ends[k][1]] for k in members]
        cx = sum(p[0] for p in pts) / len(pts)
        cz = sum(p[1] for p in pts) / len(pts)
        for k in members:
            i, side = ends[k]
            _set_end(paths[i], side, [round(cx, 2), round(cz, 2)])
            snapped.add(k)
        joined += len(members)

    # 2. remaining ends near the side of another line -> onto that line
    seg_grid = {}
    for i, p in enumerate(paths):
        for s in range(len(p) - 1):
            a, b = p[s], p[s + 1]
            x0, x1 = sorted((a[0], b[0]))
            z0, z1 = sorted((a[1], b[1]))
            for gx in range(key(x0 - tol, 0)[0], key(x1 + tol, 0)[0] + 1):
                for gz in range(key(0, z0 - tol)[1], key(0, z1 + tol)[1] + 1):
                    seg_grid.setdefault((gx, gz), []).append((i, s))
    moved = 0
    for k, (i, side) in enumerate(ends):
        if k in snapped:
            continue
        e = paths[i][side]
        best = None
        n = len(paths[i])
        for j, s in seg_grid.get(key(*e), ()):
            if j == i and _arc_from_end(paths[i], s, side) < 4 * tol:
                continue  # own line: only a far part counts (a loop closing on itself)
            q, d = _seg_closest(e, paths[j][s], paths[j][s + 1])
            if d <= tol and (best is None or d < best[1]):
                best = (q, d)
        if best and best[1] > 0.01:
            _set_end(paths[i], side, [round(best[0][0], 2), round(best[0][1], 2)])
            moved += 1
    # 3. two loose ends facing each other across a break -> join them
    loose = [k for k in range(len(ends)) if k not in snapped and path_len(paths[ends[k][0]]) >= 2 * tol]
    lgrid = {}
    for k in loose:
        i, side = ends[k]
        g = (int(math.floor(paths[i][side][0] / gap)), int(math.floor(paths[i][side][1] / gap)))
        lgrid.setdefault(g, []).append(k)
    cos_pair = math.cos(math.radians(pair_cone))
    dirs = {k: _end_dir(paths[ends[k][0]], ends[k][1]) for k in loose}
    cands = []
    for k in loose:
        i, side = ends[k]
        e, dk = paths[i][side], dirs[k]
        if dk is None:
            continue
        gx, gz = int(math.floor(e[0] / gap)), int(math.floor(e[1] / gap))
        for ox in (-1, 0, 1):
            for oz in (-1, 0, 1):
                for m in lgrid.get((gx + ox, gz + oz), ()):
                    if m <= k or dirs[m] is None or ends[m][0] == i:
                        continue
                    f = paths[ends[m][0]][ends[m][1]]
                    vx, vz = f[0] - e[0], f[1] - e[1]
                    d = math.hypot(vx, vz)
                    if d < 0.01 or d > gap:
                        continue
                    a1 = (vx * dk[0] + vz * dk[1]) / d
                    a2 = -(vx * dirs[m][0] + vz * dirs[m][1]) / d
                    if a1 >= cos_pair and a2 >= cos_pair:
                        cands.append((d, k, m))
    bridged = 0
    for d, k, m in sorted(cands):
        if k in snapped or m in snapped:
            continue
        (i, si), (j, sj) = ends[k], ends[m]
        f = paths[j][sj]
        _set_end(paths[i], si, [f[0], f[1]])
        snapped.update((k, m))
        bridged += 2

    # a loose end facing a junction or another line's end across a break -> to it
    agrid = {}
    for k, (i, side) in enumerate(ends):
        e = paths[i][side]
        agrid.setdefault((int(math.floor(e[0] / gap)), int(math.floor(e[1] / gap))), []).append(k)
    cos_one = math.cos(math.radians(cone))
    for k in loose:
        if k in snapped or dirs[k] is None:
            continue
        i, side = ends[k]
        e, dk = paths[i][side], dirs[k]
        gx, gz = int(math.floor(e[0] / gap)), int(math.floor(e[1] / gap))
        best = None
        for ox in (-1, 0, 1):
            for oz in (-1, 0, 1):
                for m in agrid.get((gx + ox, gz + oz), ()):
                    j, sj = ends[m]
                    if j == i:
                        continue
                    f = paths[j][sj]
                    vx, vz = f[0] - e[0], f[1] - e[1]
                    d = math.hypot(vx, vz)
                    if 0.01 < d <= gap and (vx * dk[0] + vz * dk[1]) / d >= cos_one and (best is None or d < best[1]):
                        best = (f, d)
        if best:
            _set_end(paths[i], side, [best[0][0], best[0][1]])
            snapped.add(k)
            bridged += 1

    # 4. ends that stop short pointing at another line -> carry on to it
    reach = max(tol, reach)
    rgrid = {}
    rc = reach
    def rkey(x, z):
        return int(math.floor(x / rc)), int(math.floor(z / rc))
    for i, p in enumerate(paths):
        for s in range(len(p) - 1):
            a, b = p[s], p[s + 1]
            for gx in range(rkey(min(a[0], b[0]), 0)[0], rkey(max(a[0], b[0]), 0)[0] + 1):
                for gz in range(rkey(0, min(a[1], b[1]))[1], rkey(0, max(a[1], b[1]))[1] + 1):
                    rgrid.setdefault((gx, gz), []).append((i, s))
    extended = 0
    cos_max = math.cos(math.radians(cone))
    for k, (i, side) in enumerate(ends):
        if k in snapped:
            continue
        p = paths[i]
        if path_len(p) < 2 * tol:
            continue
        e = p[side]
        dv = _end_dir(p, side)
        if dv is None:
            continue
        dx, dz = dv
        gx, gz = rkey(*e)
        best = None
        seen = set()
        for ox in (-1, 0, 1):
            for oz in (-1, 0, 1):
                for j, s in rgrid.get((gx + ox, gz + oz), ()):
                    if (j, s) in seen:
                        continue
                    seen.add((j, s))
                    if j == i and _arc_from_end(p, s, side) < 3 * reach:
                        continue
                    q, d = _seg_closest(e, paths[j][s], paths[j][s + 1])
                    if d > reach or d < 0.01:
                        continue
                    if ((q[0] - e[0]) * dx + (q[1] - e[1]) * dz) / d < cos_max:
                        continue
                    if best is None or d < best[1]:
                        best = (q, d)
        if best:
            _set_end(p, side, [round(best[0][0], 2), round(best[0][1], 2)])
            extended += 1
    return joined, moved, bridged, extended


def _end_dir(p, side, back_m=5.0):
    """Unit direction a line is heading as it reaches this end, or None."""
    seq = p if side == -1 else p[::-1]
    e, back, acc = seq[-1], seq[-1], 0.0
    for a, b in zip(seq[::-1], seq[-2::-1]):
        acc += math.hypot(b[0] - a[0], b[1] - a[1])
        back = b
        if acc >= back_m:
            break
    dx, dz = e[0] - back[0], e[1] - back[1]
    dl = math.hypot(dx, dz)
    return None if dl < 1 else (dx / dl, dz / dl)


def _arc_from_end(p, s, side):
    """Distance along p from the given end to segment s."""
    rng = range(0, s) if side == 0 else range(s + 1, len(p) - 1)
    return sum(math.hypot(p[t + 1][0] - p[t][0], p[t + 1][1] - p[t][1]) for t in rng)


def path_len(p):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(p, p[1:]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--tolerance", type=float, default=6.0, help="metres (default 6)")
    ap.add_argument("--reach", type=float, default=15.0, help="metres a loose end may be carried on to a line (default 15)")
    ap.add_argument("--gap", type=float, default=40.0, help="widest break bridged between two facing ends (default 40)")
    ap.add_argument("--in-place", action="store_true")
    a = ap.parse_args()
    docs = []
    for f in a.files:
        with open(f, encoding="utf-8") as fh:
            docs.append(json.load(fh))
    joined, moved, bridged, extended = join_ends([d["paths"] for d in docs], a.tolerance, a.reach, gap=a.gap)
    print(f"Joined {joined} ends at shared points, moved {moved} onto other lines, bridged {bridged} "
          f"across breaks, carried {extended} on to the line they point at.")
    for f, d in zip(a.files, docs):
        out = f if a.in_place else os.path.splitext(f)[0] + ".joined.json"
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(d, fh, separators=(",", ":"), ensure_ascii=False)
        print("Wrote", out)


if __name__ == "__main__":
    main()
