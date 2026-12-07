#!/usr/bin/env python3
"""Make a fake exporter folder from the repository's Nasdara data, to test
build_atlas_pack.py without running DayZ.

It writes exactly the files mission-template.c writes (meta.txt,
height_cm.asc, objects.txt, surface_*.txt, *.done.txt), using:
  heights   maps/nasdara/elevation/terrain z4 tiles (4 m)
  objects   data/buildings + data/trees for nasdara
  surfaces  data/roads/nasdara_smooth.json drawn 7 m wide as "asphalt_ext",
            every 7th path drawn 2 m wide as "dirt_path" (footpaths)

    python make_synthetic_export.py <out folder> [--crop 4096]
--crop keeps only the north-west N x N metres for a fast run.
"""
import argparse
import json
import math
import os

import numpy as np
from PIL import Image, ImageDraw

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def rle(row):
    out, i, n = [], 0, len(row)
    while i < n:
        j = i + 1
        while j < n and row[j] == row[i]:
            j += 1
        out.append(f"{row[i]}*{j - i}")
        i = j
    return " ".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--crop", type=int, default=0)
    a = ap.parse_args()
    W = 16384
    size = a.crop or W
    zoff = W - size  # keep the north-west corner: world z in [W-size, W]
    os.makedirs(a.out, exist_ok=True)

    def P(n):
        return os.path.join(a.out, n)

    # ---- heights from terrarium tiles (z4 = 4096 px = 4 m)
    tiles = os.path.join(REPO, "maps", "nasdara", "elevation", "terrain", "4")
    full = np.zeros((4096, 4096), np.float64)
    for tx in range(16):
        for ty in range(16):
            p = os.path.join(tiles, str(tx), f"{ty}.png")
            if os.path.exists(p):
                im = np.asarray(Image.open(p).convert("RGB"), np.float64)
                full[ty * 256:(ty + 1) * 256, tx * 256:(tx + 1) * 256] = im[..., 0] * 256 + im[..., 1] + im[..., 2] / 256 - 32768
    hp = size // 4
    heights = full[:hp, :hp]
    with open(P("meta.txt"), "w") as f:
        f.write(f"format|PatchAtlasMapExport|2\nworld|nasdaratest\nworldSize|{size}\nheightSpacing|4\ncoarseSpacing|4\nfineSpacing|1\nblockSize|32\n")
        f.write("description|Nasdara (synthetic test)\n")
        f.write(f"place|town1|Test Town|NameCity|{int(size*0.3*100)}|{int((zoff+size*0.6)*100)}\n".replace(f"|{int((zoff+size*0.6)*100)}", f"|{int(size*0.6*100)}"))
        f.write(f"place|vil1|Test Village|NameVillage|{int(size*0.5*100)}|{int(size*0.4*100)}\n")
    with open(P("height_cm.asc"), "w") as f:
        f.write(f"ncols {hp}\nnrows {hp}\nxllcorner 0\nyllcorner 0\ncellsize 4\nNODATA_value -999999\n")
        for row in heights:
            f.write(" ".join(str(int(round(v * 100))) for v in row) + "\n")
    open(P("height_cm.done.txt"), "w").write(f"rows {hp}\n")

    def inside(x, z):
        return 0 <= x < size and zoff <= z < W

    # ---- objects
    b = json.load(open(os.path.join(REPO, "data", "buildings", "nasdara_buildings.json")))
    t = json.load(open(os.path.join(REPO, "data", "trees", "nasdara_trees.json")))
    n = 0
    with open(P("objects.txt"), "w") as f:
        f.write("#kind|class|model|x_cm|y_cm|z_cm|yaw_c|pitch_c|roll_c|minX_c|minY_c|minZ_c|maxX_c|maxY_c|maxZ_c|flags\n")
        for r in b["buildings"]:
            if not inside(r["x"], r["z"]):
                continue
            vals = [r["x"], r["elevation"], r["z"] - zoff, r["yaw"], r["pitch"], r["roll"]] + r["modelBounds"]
            f.write("O|" + r["class"] + "|" + r["model"] + "|" + "|".join(str(int(round(v * 100))) for v in vals) + "|H\n")
            n += 1
        for x, z, mid in t["trees"]:
            if not inside(x, z):
                continue
            m = t["models"][str(mid)]
            vals = [x, 100, z - zoff, 0, 0, 0, -2, 0, -2, 2, 8, 2]
            f.write("O||" + m + "|" + "|".join(str(int(round(v * 100))) for v in vals) + "|" + ("T" if "/tree/" in m else "B") + "\n")
            n += 1
        # a few small props that must NOT become buildings
        f.write("O|Land_Wall_Gate_Ind1_L|dz/structures/walls/wall_gate_ind1_l.p3d|100000|5000|1500000|0|0|0|-300|0|-20|300|300|20|H\n")
    open(P("objects.done.txt"), "w").write(f"objects {n}\n")

    # ---- surfaces: 1 m raster of road classes
    roads = json.load(open(os.path.join(REPO, "data", "roads", "nasdara_smooth.json")))["paths"]
    img = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(img)
    for i, path in enumerate(roads):
        pts = [(x, W - z) for x, z in path]
        if not any(inside(x, z) for x, z in path):
            continue
        if i % 7 == 3:
            d.line(pts, fill=2, width=2, joint="curve")
        else:
            d.line(pts, fill=1, width=7, joint="curve")
    surf = np.asarray(img)
    sea = np.repeat(np.repeat(heights <= 0.0, 4, 0), 4, 1)
    names = ["T:nas_grass", "R:asphalt_ext", "R:dirt_path", "W:sea", "T:nas_sand", "R:concrete_int"]
    ids = np.zeros_like(surf, np.uint16)
    ids[surf == 1] = 1
    ids[surf == 2] = 2
    ids[(surf == 0) & sea] = 3
    hh = np.repeat(np.repeat(heights, 4, 0), 4, 1)
    ids[(surf == 0) & ~sea & (hh < 3)] = 4
    # building floors show up as concrete_int in the real sampler
    fl = Image.fromarray(np.zeros((size, size), np.uint8))
    fd = ImageDraw.Draw(fl)
    for r in b["buildings"]:
        if inside(r["x"], r["z"]):
            fd.polygon([(x, W - z) for x, z in r["footprintXZ"]], fill=1)
    ids[np.asarray(fl) > 0] = 5

    coarse = ids[2::4, 2::4]
    blocks = size // 32
    hot = np.zeros((blocks, blocks), bool)
    laid = np.isin(coarse, [1, 2, 5])
    hot |= laid.reshape(blocks, 8, blocks, 8).any(axis=(1, 3))
    need = hot.copy()
    need[1:] |= hot[:-1]
    need[:-1] |= hot[1:]
    need2 = need.copy()
    need2[:, 1:] |= need[:, :-1]
    need2[:, :-1] |= need[:, 1:]
    with open(P("surface_coarse.txt"), "w") as f:
        f.write("#coarse\n")
        for row in coarse:
            f.write(rle(row.tolist()) + "\n")
    nb = 0
    with open(P("surface_fine.txt"), "w") as f:
        f.write("#blocks\n")
        for br in range(blocks):
            for bc in range(blocks):
                if need2[br, bc]:
                    f.write(f"B|{bc}|{br}\n")
                    for row in ids[br * 32:(br + 1) * 32, bc * 32:(bc + 1) * 32]:
                        f.write(rle(row.tolist()) + "\n")
                    nb += 1
    with open(P("surface_names.txt"), "w") as f:
        for i, nm in enumerate(names):
            f.write(f"{i}|{nm}\n")
    open(P("surfaces.done.txt"), "w").write(f"kinds {len(names)}\n")
    open(P("export.done.txt"), "w").write("done\n")
    print(f"synthetic export: {size} m, {n} objects, {nb} fine blocks -> {a.out}")


if __name__ == "__main__":
    main()
