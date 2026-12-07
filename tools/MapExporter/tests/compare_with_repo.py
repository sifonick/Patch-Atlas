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
    okeys = {(round(b["x"]), round(b["z"]), b["model"].lower()) for b in ob}
    nkeys = {(round(b["x"]), round(b["z"]), b["model"].lower()) for b in nb}
    print(f"pack {len(nb)}  repo {len(ob)}  same model and position {len(okeys & nkeys)}")
    for label, keys in (("only in pack", nkeys - okeys), ("only in repo", okeys - nkeys)):
        c = collections.Counter(k[2] for k in keys)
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
