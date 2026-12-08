"""Tidy road lines: take out hooks, spikes and short stubs.

Joining line ends (road_joins.py) can leave a line that runs a little past a
junction and turns back to it, or a sharp kink where an end was pulled sideways.
This takes those out without moving junctions:

* a vertex where the line turns back sharply, next to a short segment, is dropped
  (the line then runs straight to its neighbour, so the junction point stays);
* tiny loose stubs left over at junctions are dropped.

Use from build_atlas_pack.py, or on existing files:
    python road_tidy.py <roads.json> [<more.json> ...] [--in-place] [--gentle]
"""
import json
import math


def _turn(a, b, c):
    v1 = (b[0] - a[0], b[1] - a[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 < 1e-6 or n2 < 1e-6:
        return 0.0, n1, n2
    cs = (v1[0] * v2[0] + v1[1] * v2[1]) / n1 / n2
    return math.degrees(math.acos(max(-1.0, min(1.0, cs)))), n1, n2


def _length(p):
    return sum(math.hypot(q[0] - r[0], q[1] - r[1]) for r, q in zip(p, p[1:]))


def tidy_line(p, spike=100.0, spike_len=8.0, kink=45.0, kink_len=3.0):
    """Drop vertices that make spikes or kinks. Returns (line, dropped)."""
    p = [list(v) for v in p]
    # duplicate points
    q = [p[0]]
    for v in p[1:]:
        if math.hypot(v[0] - q[-1][0], v[1] - q[-1][1]) > 0.05:
            q.append(v)
    dropped = len(p) - len(q)
    p = q
    changed = True
    while changed and len(p) > 2:
        changed = False
        worst, at = 0.0, -1
        for j in range(1, len(p) - 1):
            t, n1, n2 = _turn(p[j - 1], p[j], p[j + 1])
            short = min(n1, n2)
            if (t > spike and short < spike_len) or (t > kink and short < kink_len):
                if t > worst:
                    worst, at = t, j
        if at > 0:
            del p[at]
            dropped += 1
            changed = True
    return p, dropped


def cut_end_loops(p, back=4.5, within=18.0):
    """A line that leaves a junction, loops round a few metres and comes back past
    where it started (a little triangle at the junction) is cut straight across.
    Returns (line, loops cut)."""
    cut = 0
    for side in (0, 1):
        q = p if side == 0 else p[::-1]
        acc, k_best = 0.0, None
        for k in range(1, len(q)):
            acc += math.hypot(q[k][0] - q[k - 1][0], q[k][1] - q[k - 1][1])
            if acc > within:
                break
            if k >= 2 and math.hypot(q[k][0] - q[0][0], q[k][1] - q[0][1]) < min(back, acc / 2.5):
                k_best = k
        if k_best is not None:
            q = [q[0]] + q[k_best:]
            cut += 1
        p = q if side == 0 else q[::-1]
    return p, cut


def trim_overhangs(paths, overhang=12.0, touch=1.0):
    """A line that runs a few metres past the junction where another line meets
    it, and then stops, is cut back to that junction. Returns lines trimmed."""
    from collections import defaultdict
    cell = 5.0
    grid = defaultdict(list)
    for i, p in enumerate(paths):
        for v in (p[0], p[-1]):
            grid[(int(v[0] // cell), int(v[1] // cell))].append((i, v))

    def ends_near(x, z, r):
        out = []
        for gx in range(int((x - r) // cell), int((x + r) // cell) + 1):
            for gz in range(int((z - r) // cell), int((z + r) // cell) + 1):
                out.extend(grid.get((gx, gz), ()))
        return out

    def is_loose(i, v):
        return not any(j != i and math.hypot(w[0] - v[0], w[1] - v[1]) < touch
                       for j, w in ends_near(v[0], v[1], touch))

    trimmed = 0
    for i, p in enumerate(paths):
        for side in (1, 0):
            q = p if side == 1 else p[::-1]
            if len(q) < 3 or not is_loose(i, q[-1]):
                continue
            # walk back from the end; remember the first point where another line ends on it
            acc, cut = 0.0, None
            for k in range(len(q) - 1, 0, -1):
                a, b = q[k], q[k - 1]
                seg = math.hypot(a[0] - b[0], a[1] - b[1])
                for j, w in ends_near((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, seg / 2 + touch):
                    if j == i:
                        continue
                    dx, dz = b[0] - a[0], b[1] - a[1]
                    L2 = dx * dx + dz * dz or 1e-9
                    t = max(0.0, min(1.0, ((w[0] - a[0]) * dx + (w[1] - a[1]) * dz) / L2))
                    if math.hypot(a[0] + t * dx - w[0], a[1] + t * dz - w[1]) < touch:
                        d = acc + t * seg
                        if 0.5 < d <= overhang and (cut is None or d < cut[0]):
                            cut = (d, k, [w[0], w[1]])
                acc += seg
                if acc > overhang:
                    break
            if cut:
                _, k, w = cut
                q[:] = q[:k] + [w]
                trimmed += 1
                # the cut end now meets that line's end, so that line is not cut back too
                grid[(int(w[0] // cell), int(w[1] // cell))].append((i, w))
            if side == 0:
                p[:] = q[::-1]
    return trimmed


def tidy(paths, classes=None, stub=6.0, gentle=False):
    """Tidy a list of lines in place. Returns (vertices dropped, stubs dropped, overhangs trimmed).
    gentle=True only takes out spikes where a line turns right back on itself, for
    road data made some other way (hand-drawn or imported lines in many short parts)."""
    if gentle:
        dropped = 0
        for i, p in enumerate(paths):
            p, c = cut_end_loops(p)
            p2, d = tidy_line(p, spike=150.0, spike_len=8.0, kink=180.0)
            dropped += d + c
            paths[i] = [[round(v[0], 2), round(v[1], 2)] for v in p2]
        return dropped, 0, 0
    trimmed = trim_overhangs(paths)
    from collections import defaultdict
    cell = 4.0
    grid = defaultdict(list)
    for i, p in enumerate(paths):
        for v in (p[0], p[-1]):
            grid[(int(v[0] // cell), int(v[1] // cell))].append((i, v))

    def others(i, v, r):
        n = 0
        for gx in range(int((v[0] - r) // cell), int((v[0] + r) // cell) + 1):
            for gz in range(int((v[1] - r) // cell), int((v[1] + r) // cell) + 1):
                n += sum(1 for j, w in grid.get((gx, gz), ()) if j != i and math.hypot(w[0] - v[0], w[1] - v[1]) <= r)
        return n

    dropped = 0
    keep = []
    for i, p in enumerate(paths):
        p, c = cut_end_loops(p)
        p2, d = tidy_line(p)
        dropped += d + c
        paths[i] = [[round(v[0], 2), round(v[1], 2)] for v in p2]
        L = _length(paths[i])
        # a short spur: one end free (no other line end within 3 m), the other
        # at a junction where at least two other lines meet
        a, b = paths[i][0], paths[i][-1]
        spur = L < stub and ((others(i, a, 3.0) == 0 and others(i, b, 1.5) >= 2) or
                             (others(i, b, 3.0) == 0 and others(i, a, 1.5) >= 2))
        keep.append(not spur and L > 0.5)
    stubs = keep.count(False)
    paths[:] = [p for p, k in zip(paths, keep) if k]
    if classes is not None:
        classes[:] = [c for c, k in zip(classes, keep) if k]
    return dropped, stubs, trimmed


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--in-place", action="store_true")
    ap.add_argument("--gentle", action="store_true",
                    help="only take out spikes (for road data not made by the exporter)")
    a = ap.parse_args()
    for f in a.files:
        d = json.load(open(f, encoding="utf-8"))
        cls = d.get("pathClasses")
        n0 = len(d["paths"])
        dropped, stubs, trimmed = tidy(d["paths"], cls, gentle=a.gentle)
        print(f"{f}: {n0} lines, {dropped} odd vertices and {stubs} stubs taken out, {trimmed} overhangs trimmed")
        if a.in_place:
            with open(f, "w", encoding="utf-8") as fh:
                json.dump(d, fh, separators=(",", ":"))
