#!/usr/bin/env python3
"""Compare a built pack of an official map with the repository's existing data.

    py -3 tests\\compare_with_repo.py Exports\\chernarusplus\\pack chernarusplus

Prints building, tree and road differences. Use it to check the exporter on a
map the repo already has (chernarusplus, enoch, sakhal, nasdara).
"""
import collections
import json
import math
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
TREE_IDS = {"chernarusplus": "chernarus", "enoch": "livonia", "sakhal": "sakhal", "nasdara": "nasdara"}


def load(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return json.load(f)


def km(paths):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for p in paths for a, b in zip(p, p[1:])) / 1000


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    pack, world = sys.argv[1], sys.argv[2].lower()
    pid = load(pack, "pack.json")["mapId"]
    tid = TREE_IDS.get(world, world)

    print("== Trees")
    new = load(pack, "data", "trees", f"{pid}_trees.json")
    old = load(REPO, "data", "trees", f"{tid}_trees.json")
    nc = collections.Counter(new["models"][str(r[2])] for r in new["trees"])
    oc = collections.Counter(old["models"][str(r[2])].lower() for r in old["trees"])
    print(f"pack {new['count']}  repo {old['count']}")
    print("Biggest differences by model (pack - repo):")
    diffs = sorted(set(nc) | set(oc), key=lambda m: -abs(nc[m] - oc[m]))
    for m in diffs[:30]:
        print(f"  {nc[m] - oc[m]:+9d}   pack {nc[m]:8d}  repo {oc[m]:8d}  {m}")

    print("\n== Buildings")
    nb = load(pack, "data", "buildings", f"{pid}_buildings.json")["buildings"]
    ob = load(REPO, "data", "buildings", f"{world}_buildings.json")["buildings"]
    # same model within 1.5 m counts as the same building (rounding can differ by a few cm)
    grid = collections.defaultdict(list)
    for b in ob:
        grid[(b["model"].lower(), int(b["x"] // 10), int(b["z"] // 10))].append(b)
    used = set()
    only_pack = collections.Counter()
    for b in nb:
        m, gx, gz = b["model"].lower(), int(b["x"] // 10), int(b["z"] // 10)
        hit = None
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for c in grid.get((m, gx + dx, gz + dz), ()):
                    if id(c) not in used and abs(c["x"] - b["x"]) < 1.5 and abs(c["z"] - b["z"]) < 1.5:
                        hit = c
                        break
                if hit:
                    break
            if hit:
                break
        if hit:
            used.add(id(hit))
        else:
            only_pack[m] += 1
    only_repo = collections.Counter(b["model"].lower() for b in ob if id(b) not in used)
    print(f"pack {len(nb)}  repo {len(ob)}  same model within 1.5 m {len(used)}")
    for label, c in (("only in pack", only_pack), ("only in repo", only_repo)):
        if c:
            print(f"  {label}: " + ", ".join(f"{m} x{n}" for m, n in c.most_common(8)))

    print("\n== Roads")
    rid = {"chernarusplus": "chernarus", "enoch": "livonia"}.get(world, world)
    r = load(pack, "data", "roads", f"{pid}_smooth.json")["paths"]
    f = load(pack, "data", "roads", f"{pid}_footpaths_smooth.json")["paths"]
    o = load(REPO, "data", "roads", f"{rid}_smooth.json")["paths"]
    print(f"pack roads {km(r):.1f} km + footpaths {km(f):.1f} km   repo {km(o):.1f} km")


if __name__ == "__main__":
    main()
