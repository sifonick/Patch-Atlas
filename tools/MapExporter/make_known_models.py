#!/usr/bin/env python3
"""Rebuild known_models.json from the repository's own data.

known_models.json tells build_atlas_pack.py what each vanilla / known model is:
its building category (from the official-map building datasets), its photo
(imagePath) and its Object Finder category. Custom maps mostly reuse vanilla
models, so their buildings get the same categories and hover photos.

Run from anywhere:  python tools/MapExporter/make_known_models.py
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))


def norm(model):
    return (model or "").replace("\\", "/").lower().lstrip("/")


def main():
    known = {}
    catalogue = os.path.join(REPO, "tools", "object-search", "catalogue.json")
    if os.path.exists(catalogue):
        with open(catalogue, encoding="utf-8") as f:
            items = json.load(f)["items"]
        for it in items:
            m = norm(it.get("model"))
            if not m:
                continue
            known[m] = {"img": it.get("img"), "cat": it.get("category"), "sub": it.get("sub")}

    index = os.path.join(REPO, "data", "buildings", "index.json")
    with open(index, encoding="utf-8") as f:
        maps = json.load(f)["maps"]
    for entry in maps:
        with open(os.path.join(REPO, "data", "buildings", entry["file"]), encoding="utf-8") as f:
            data = json.load(f)
        for b in data["buildings"]:
            m = norm(b["model"])
            k = known.setdefault(m, {})
            k["building"] = b["category"]
            if b.get("imagePath"):
                k["img"] = b["imagePath"]

    # Tree layer: the official tree files list every plant model found, but only
    # standing trees were kept (bushes, stumps, fallen trees, reeds and some small
    # trees have no rows). 1 = in the tree layer on some official map, 0 = never.
    tree_layer = {}
    for name in ("chernarus", "livonia", "sakhal", "nasdara"):
        p = os.path.join(REPO, "data", "trees", f"{name}_trees.json")
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            t = json.load(f)
        used = {r[2] for r in t["trees"]}
        for k, m in t["models"].items():
            m = norm(m)
            tree_layer[m] = max(tree_layer.get(m, 0), 1 if int(k) in used else 0)

    # compact: [buildingCategory|null, imagePath|null, catalogueCategory|null, sub|null]
    out = {m: [v.get("building"), v.get("img"), v.get("cat"), v.get("sub")] for m, v in sorted(known.items())}
    path = os.path.join(HERE, "known_models.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"fields": ["building", "imagePath", "category", "sub"], "models": out,
                   "treeLayer": dict(sorted(tree_layer.items()))}, f, separators=(",", ":"))
    print(f"{len(out)} models, {len(tree_layer)} plant models -> {path}")


if __name__ == "__main__":
    main()
