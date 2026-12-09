#!/usr/bin/env python3
"""Checks road_edits.py on a real roads file: python tests/test_road_edits.py [roads.json]
(default: the repo's Chernarus roads). Prints OK or fails with an assertion."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import road_edits as R  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(REPO, "data", "roads", "chernarus_smooth.json")
d = json.load(open(path, encoding="utf-8"))
P, C = d["paths"], d["pathClasses"]

doc = R.empty("test")
moved = [[x + 20, z] for x, z in P[10]]
nudged = [[x + 1, z] for x, z in P[20]]
new = [[100, 100], [200, 200]]
R.add_change(doc, "roads", [P[5], P[10], P[20]],
             [{"points": moved, "class": "dirt"}, {"points": nudged, "class": C[20]}, {"points": new, "class": "gravel"}])

p1, c1, s1 = R.apply_layer(P, C, doc["roads"], doc["tolerance"])
assert s1["added"] == 3 and s1["removed"] >= 3, s1
assert moved in p1 and nudged in p1 and new in p1 and P[5] not in p1 and P[10] not in p1
assert len(p1) == len(c1)

# applying again changes nothing
p2, c2, _ = R.apply_layer(p1, c1, doc["roads"], doc["tolerance"])
assert sorted(map(str, p2)) == sorted(map(str, p1)), "not idempotent"

# a re-export that splits a deleted road in two still loses both halves
half = len(P[10]) // 2
split = P[:10] + [P[10][: half + 1], P[10][half:]] + P[11:]
p3, _, _ = R.apply_layer(split, None, doc["roads"], doc["tolerance"])
assert P[10][: half + 1] not in p3 and P[10][half:] not in p3

# taking a hand-added road out again drops it from the adds and from files that have it
R.add_change(doc, "roads", [new], [])
assert not any(a["points"] == new for a in doc["roads"]["add"])
p4, _, _ = R.apply_layer(p2, c2, doc["roads"], doc["tolerance"])
assert new not in p4

# merging the same edits twice adds nothing
m = R.merge(doc, doc)
assert R.count(m) == R.count(doc)
print("OK", R.count(doc), "edits;", len(P), "->", len(p4), "roads")
