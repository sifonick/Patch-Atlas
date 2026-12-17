#!/usr/bin/env python3
"""Patch Atlas map pack builder.

Turns a raw in-game export (made by Export-Map.ps1 / mission-template.c) into a
Patch Atlas map pack: the same files the website already loads for the
official maps, for any DayZ terrain.

    python build_atlas_pack.py <export folder> [--map-id deerisle] [--map-name "Deer Isle"]
                               [--tiles] [--max-zoom 6] [--install <repo folder>]

Output, inside <export folder>/pack/ and zipped as PatchAtlas-<id>-pack.zip:

    pack.json                                  what is in the pack, counts, settings
    report.txt                                 surfaces found, classification, warnings
    data/buildings/<id>_buildings.json         building footprints (same schema as official maps)
    data/roads/<id>_smooth.json                vehicle roads as world-metre polylines
    data/roads/<id>_footpaths_smooth.json      footpaths and trails, same schema
    data/roads/<id>_bridges.json               bridges (bridges.py) from the placed bridge objects
    data/trees/<id>_trees.json                 every tree and bush [X, Z, modelId]
    data/trees/<id>/index.json + {x}/{y}.json  the same, in 16 x 16 chunks
    data/labels/<id>_labels.json               place names from the map's config
    data/objects/<id>_objects.json.gz          every placed object (full dump)
    maps/<id>/elevation/terrain/{z}/{x}/{y}.png    Terrarium height tiles
    maps/<id>/elevation/hillshade/{z}/{x}/{y}.png  hillshade overlay tiles
    maps/<id>/elevation/tile-settings.json
    maps/<id>/elevation/<id>_height16.png      full-resolution 16-bit heightmap
    with --tiles also:
    maps/atlas/tiles/<id>/{topo,roads,buildings}/{z}/{x}/{y}.(jpg|webp)
    maps/atlas/tiles/<id>/sat/{z}/{x}/{y}.jpg  satellite image from top-down in-game screenshots
                                             (--sat-from-captures). PRIVATE: pack.json marks it
                                             distribution "private" (dataset <id>.imagery.2d), so an
                                             install keeps it out of the public repo.
    maps/atlas/tile-manifest-<id>.json         manifest entry for the tiles above

Requires Python 3.9+, numpy and Pillow:  py -3 -m pip install numpy pillow
"""
import argparse
import gzip
import json
import math
import os
import re
import shutil
import sys
import time
import zipfile

try:
    import numpy as np
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("This tool needs numpy and Pillow. Install them with:\n    py -3 -m pip install numpy pillow")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from road_joins import join_ends  # noqa: E402
from road_pieces import build_piece_roads, extend_ends  # noqa: E402
from road_tidy import tidy  # noqa: E402
import road_edits  # noqa: E402
import bridges  # noqa: E402
from sat_tiles import build_sat_tiles  # noqa: E402
Image.MAX_IMAGE_PIXELS = None

# --------------------------------------------------------------------------- rules
# Every rule list can be overridden with an atlas-rules.json next to the export
# (or passed with --rules). See atlas-rules.example.json.

DEFAULT_RULES = {
    # Laid surfaces ("R:" codes from the sampler) -> road class.
    # First match wins. "ignore" = building floors, decks, rocks etc.
    "surfaces": [
        ["_int$|interior|floor|carpet|tile|lino|roof|metal|plastic|glass|rubber|rock|stone|stairs|parquet|wood|rubble|trash|water", "ignore"],
        ["path|trail|footway|footpath", "path"],
        ["^(?!.*_ext$)", "ignore"],
        ["asphalt|tarmac|road|concrete|cement|cobble|paving|pavement|sidewalk|brick|runway|parking", "paved"],
        ["gravel|grit|crushed|chippings|ballast", "gravel"],
        ["dirt|mud|soil|ground|earth|clay|sand|track", "dirt"],
        [".*", "ignore"]
    ],
    # Surface names without _ext are terrain texture layers (cp_grass, cp_dirt ...):
    # they differ between the 2D and 3D lookups at layer blends, not where roads are.
    # Roads narrower than this (metres) become footpaths, whatever the surface.
    "footpathMaxWidth": 3.5,
    # Laid areas wider than this (car parks, squares, runways) are not traced as roads.
    "areaMinWidth": 24,
    # Objects whose model path matches become road surface too (bridges, placed asphalt).
    "roadObjects": "/roads?/|bridge|asf\\d|asphalt|sidewalk|/runway|_road_|road_|highway|crossroad",
    # Road piece models -> road class, first match wins. The game reports most road
    # surfaces as plain asphalt, so the road pieces themselves say what kind of road
    # it is (DayZ: asf1 main road, asf2/asf3/city paved, grav gravel, mud dirt track,
    # path_* footpath). Pieces matching none keep the surface's class (or paved).
    "roadObjectClasses": [
        ["/asf1_|highway", "main"],
        ["/asf\\d|/city|/kr_|asphalt|/runway|bridge", "paved"],
        ["/grav", "gravel"],
        ["/mud|dirt_road|/dirt", "dirt"],
        ["/path_|trail", "path"]
    ],
    # Where roads come from: "pieces" = joined from the game's road pieces (exact),
    # "surface" = traced from the ground surface, "auto" = pieces when the map has
    # at least roadPiecesMinKm of them, else surface.
    "roadSource": "auto",
    "roadPiecesMinKm": 20,
    "roadObjectsExclude": "sign|barrier|guard|rail_?(?!way)|lamp|pole|cone|block|marker|bollard|kerb_stone|tunnel_entrance|fence|wall|light|bench|bus_?stop|post",
    # Buildings: model paths kept / dropped (known vanilla models use their known category first).
    "buildingInclude": "/structures[^/]*/|/buildings?/|/houses?/|land_",
    "buildingExclude": "/walls?/|wall_|fence|gate|embankment|/wrecks?/|wreck|container|/roads?/|road_|stream|bridge|/rail/(?!houses)|tower_?(?:power|tc|wind)|powerline|power_?hv|hv_?line|power_?line|wire|pole|oil_?pump|pumpjack|/furniture/|/misc/(?!.*(?:shed|toilet|kiosk|hut|booth))|/signs?/|sign_|decal|/proxy/|pier|bench|lamp|garbage|pallet|tank_|ladder|pipe|ruin_?rubble|rubble|stairs?_|/props?/|/clutter/|/tree/|/bush/|/plants",
    "buildingCategories": [
        ["/military/|bunker|barracks|tisy|guardhouse|mil_|army|airfield|hangar|tent_?(?:big|mil|large)|rocketbase|aircraftshelter|checkpoint", "military"],
        ["/medical/|hospital|clinic|medic|ambulance", "medical"],
        ["church|chapel|mosque|cathedral|/offices?/|office|police|firedep|fire_?station|school|townhall|town_?hall|/cultural/|library|post_?office|museum|courthouse", "civic"],
        ["/industrial/|/rail/houses|factory|warehouse|workshop|garage|farm|barn|silo|cementworks|sawmill|power|mine|refinery|plant|depot|construction|shed_ind|hangar_civ", "industrial"],
        ["/residential/|house|shed|tenement|apartment|block|store|shop|slum|villa|cottage|kiosk|hotel|bungalow|cabin", "residential"],
        [".*", "other"]
    ],
    "categoryColors": {
        "military": "#E86B76", "medical": "#45C2B0", "industrial": "#E4A34D",
        "civic": "#6DA9E0", "residential": "#E6D3AC", "other": "#B6AFBF"
    },
    "trees": "/tree/|/trees/|/t_[a-z]",
    # left out of the tree layer (stumps and fallen trees stay in, as in the official data)
    "treesExclude": "xmas|christmas|/gear/",
    # Vanilla (dz/) models known to Patch Atlas but left out of the official building
    # data are not buildings (tanks, pipes, sheds-as-props ...). false = judge them by path.
    "vanillaUsesOfficialFilter": True,
    "bushes": "/bush/|/bushes/|/b_[a-z]",
    # plants that never go in the tree layer (they go to <id>_bushes.json instead)
    "undergrowth": "bush|shrub|hedge|/b_[a-z]|stump|fallen|/cutted|_cut[._]|/d_[a-z]|/clutter/|/p_[a-z]|grass|reed|fern|flower|nettle|log_",
    # Bare-terrain surfaces ("T:" codes) -> land cover colour on the topo base.
    "landcover": [
        ["forest|conifer|leaf|needle|wood|mulch", "forest", "#6f8f55"],
        ["grass|meadow|field|crop|hay|moss|tundra", "grass", "#a9bd7c"],
        ["sand|beach|desert|dune", "sand", "#dccb98"],
        ["rock|stone|cliff|gravel|scree|boulder", "rock", "#a8a39a"],
        ["snow|ice|glacier", "snow", "#f1f3f5"],
        ["dirt|mud|soil|ground|earth|clay|ash|lava", "dirt", "#bda77f"],
        ["concrete|asphalt|tarmac|urban|city|paving", "urban", "#b9b5ad"],
        [".*", "other", "#b8b48e"]
    ],
    "roadStyle": {
        "referenceZoom": 6, "innerWidthPixels": 2.6, "outerWidthPixels": 4.6,
        "innerColor": "rgba(238,226,199,0.90)", "outerColor": "rgba(52,46,36,0.65)",
        "lineCap": "round", "lineJoin": "round"
    },
    "footpathStyle": {
        "referenceZoom": 6, "innerWidthPixels": 1.4, "outerWidthPixels": 2.6,
        "innerColor": "rgba(232,214,170,0.85)", "outerColor": "rgba(60,48,30,0.45)",
        "lineCap": "round", "lineJoin": "round", "dash": [4, 3]
    }
}

LABEL_TIERS = {
    "namecitycapital": "major", "capital": "major", "namecity": "minor", "city": "minor",
    "namevillage": "village", "village": "village",
}


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def first_match(rules, text, default=None):
    for rule in rules:
        if re.search(rule[0], text):
            return rule[1:] if len(rule) > 2 else rule[1]
    return default


def norm_model(model):
    m = (model or "").replace("\\", "/").strip().lower().lstrip("/")
    # GetDebugNameNative fallback looks like "NOID 1234: dz/.../x.p3d" or "12345: x.p3d"
    if ":" in m and ".p3d" in m:
        m = m.split(":", 1)[1].strip()
    return m


def write_json(path, data, compact=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if compact:
            json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
        else:
            json.dump(data, f, indent=2, ensure_ascii=False)


# --------------------------------------------------------------------------- reading the export

class Export:
    def __init__(self, folder):
        self.folder = folder
        self.meta = {}
        self.places = []
        self._read_meta()
        self.world = self.meta["world"]
        self.size = int(self.meta["worldSize"])

    def path(self, name):
        return os.path.join(self.folder, name)

    def has(self, name):
        return os.path.exists(self.path(name))

    def _read_meta(self):
        p = self.path("meta.txt")
        if not os.path.exists(p):
            sys.exit(f"{self.folder} has no meta.txt. Point this tool at the folder the exporter wrote, e.g. Exports\\deerisle")
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.rstrip("\r\n").split("|")
                if parts[0] == "place" and len(parts) >= 6:
                    self.places.append({"id": parts[1], "name": parts[2], "type": parts[3],
                                        "x": int(parts[4]) / 100, "z": int(parts[5]) / 100})
                elif len(parts) >= 2:
                    self.meta[parts[0]] = parts[1]

    def heights(self):
        """Return (heights in metres, rows north->south as float32, cell size)."""
        p = self.path("height_cm.asc")
        header = {}
        rows = []
        with open(p, encoding="ascii", errors="replace") as f:
            for _ in range(6):
                k, v = f.readline().split()
                header[k.lower()] = float(v)
            n = int(header["ncols"])
            for line in f:
                line = line.strip()
                if not line:
                    continue
                row = np.fromstring(line, dtype=np.float32, sep=" ")
                if row.size != n:
                    raise ValueError(f"height row {len(rows)} has {row.size} values, expected {n}")
                rows.append(row)
        if len(rows) != int(header["nrows"]):
            raise ValueError(f"height grid has {len(rows)} rows, expected {int(header['nrows'])}. Was the export finished?")
        return np.vstack(rows) / 100.0, header["cellsize"]

    def objects(self):
        out = []
        seen = set()
        self.duplicates = 0
        with open(self.path("objects.txt"), encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("#"):
                    continue
                p = line.rstrip("\r\n").split("|")
                if len(p) < 15:
                    continue
                try:
                    nums = [int(v) / 100 for v in p[3:15]]
                except ValueError:
                    continue
                key = (p[2], p[3], p[5])
                if key in seen:
                    self.duplicates += 1
                    continue
                seen.add(key)
                out.append({
                    "class": p[1], "model": norm_model(p[2]),
                    "x": nums[0], "y": nums[1], "z": nums[2],
                    "yaw": nums[3], "pitch": nums[4], "roll": nums[5],
                    "bounds": nums[6:12], "flags": p[15] if len(p) > 15 else "",
                })
        return out

    def surface_names(self):
        names = {}
        with open(self.path("surface_names.txt"), encoding="utf-8", errors="replace") as f:
            for line in f:
                i, _, name = line.rstrip("\r\n").partition("|")
                if i.strip().isdigit():
                    names[int(i)] = name
        return names

    @staticmethod
    def _rle(line, out):
        pos = 0
        for run in line.split():
            v, _, c = run.partition("*")
            c = int(c)
            out[pos:pos + c] = int(v)
            pos += c
        return pos

    def coarse(self):
        spacing = int(self.meta.get("coarseSpacing", 4))
        block = int(self.meta.get("blockSize", 32))
        cols = math.ceil(self.size / block) * (block // spacing)
        rows = []
        with open(self.path("surface_coarse.txt"), encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("#") or not line.strip():
                    continue
                row = np.zeros(cols, dtype=np.uint16)
                self._rle(line, row)
                rows.append(row)
        return np.vstack(rows), spacing

    def fine_blocks(self):
        block = int(self.meta.get("blockSize", 32))
        spacing = int(self.meta.get("fineSpacing", 1))
        per = block // spacing
        blocks = {}
        with open(self.path("surface_fine.txt"), encoding="ascii", errors="replace") as f:
            current, r = None, 0
            for line in f:
                if line.startswith("#"):
                    continue
                if line.startswith("B|"):
                    _, bc, br = line.strip().split("|")
                    current = np.zeros((per, per), dtype=np.uint16)
                    blocks[(int(bc), int(br))] = current
                    r = 0
                elif current is not None and r < per and line.strip():
                    self._rle(line, current[r])
                    r += 1
        return blocks, per, spacing


# --------------------------------------------------------------------------- objects -> buildings, trees

class Known:
    def __init__(self):
        self.models = {}
        self.tree_layer = {}
        p = os.path.join(HERE, "known_models.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            self.models = data["models"]
            self.tree_layer = data.get("treeLayer", {})

    def get(self, model):
        return self.models.get(model) or self.models.get(model.split("/", 1)[-1] if model.startswith("dz/") else "dz/" + model)


def footprint(o):
    h = math.radians(o["yaw"])
    ch, sh = math.cos(h), math.sin(h)
    minx, _, minz, maxx, _, maxz = o["bounds"]
    pts = []
    for lx, lz in ((minx, minz), (maxx, minz), (maxx, maxz), (minx, maxz)):
        pts.append([round(o["x"] + lx * ch + lz * sh, 3), round(o["z"] - lx * sh + lz * ch, 3)])
    return pts


def classify_objects(objs, rules, known):
    buildings, trees, bushes, road_objs = [], [], [], []
    under_re = re.compile(rules["undergrowth"])
    inc = re.compile(rules["buildingInclude"])
    exc = re.compile(rules["buildingExclude"])
    tree_re = re.compile(rules["trees"])
    bush_re = re.compile(rules["bushes"])
    road_re = re.compile(rules["roadObjects"])
    road_exc = re.compile(rules["roadObjectsExclude"])
    dead_re = re.compile(rules["treesExclude"])
    for o in objs:
        m = o["model"]
        k = known.get(m)
        sub = (k[3] or "") if k else ""
        if dead_re.search(m):
            continue
        is_plant = ("T" in o["flags"] or "B" in o["flags"] or tree_re.search(m) or bush_re.search(m)
                    or under_re.search(m) and "/plants" in m or sub in ("Trees", "Bushes", "Fallen trees & stumps"))
        if is_plant:
            # Standing trees only, like the official tree data. Known models follow
            # the official files; others are judged by their model path.
            layer = known.tree_layer.get(m)
            standing = bool(layer) if layer is not None else not under_re.search(m)
            (trees if standing else bushes).append(o)
            continue
        if (road_re.search(m) and not road_exc.search(m)) or (sub == "Roads & bridges" and not road_exc.search(m)):
            road_objs.append(o)
            continue
        category = k[0] if k and k[0] else None
        if category is None and k and m.startswith("dz/") and rules.get("vanillaUsesOfficialFilter", True):
            continue
        if category is None:
            looks_building = inc.search(m) or "H" in o["flags"] or "h" in o["flags"]
            if not looks_building or exc.search(m) or sub in ("Walls & fences", "Signs", "Props & furniture", "Rail", "Underground"):
                continue
            minx, miny, minz, maxx, maxy, maxz = o["bounds"]
            if (maxx - minx) * (maxz - minz) < 6 or (maxy - miny) < 1.5:
                continue  # small props and flat pieces
            category = first_match(rules["buildingCategories"], m + " " + o["class"].lower(), "other")
        buildings.append((o, category, k[1] if k else None))
    return buildings, trees, bushes, road_objs


def build_buildings(map_id, map_name, size, buildings, rules):
    recs = []
    for o, cat, img in buildings:
        recs.append({
            "model": o["model"], "class": o["class"] or os.path.splitext(os.path.basename(o["model"]))[0],
            "x": round(o["x"], 3), "z": round(o["z"], 3), "elevation": round(o["y"], 3),
            "yaw": round(o["yaw"], 3), "pitch": round(o["pitch"], 3), "roll": round(o["roll"], 3),
            "modelBounds": [round(v, 5) for v in o["bounds"]],
            "category": cat, "imagePath": img, "footprintXZ": footprint(o),
        })
    recs.sort(key=lambda b: (-round(b["z"], 0), b["x"]))
    return {
        "mapId": map_id, "mapName": map_name, "worldSizeMetres": size,
        "coordinateSystem": {"x": "east, metres", "z": "north, metres", "elevation": "metres above sea level",
                             "imageOrigin": "top-left; imageY = worldSizeMetres - z"},
        "sourceFilter": "Patch Atlas Map Exporter: static map objects filtered to standalone buildings and building ruins. Known vanilla models use the official-map categories; others are classified by model path.",
        "count": len(recs), "sortOrder": "north to south, then west to east",
        "categoryColors": rules["categoryColors"],
        "footprintConvention": "Four ordered [X east, Z north] world-metre corners of the yaw-oriented model bounds. Close the ring when drawing. yaw, pitch and roll are in degrees.",
        "buildings": recs,
    }


def build_trees(map_id, size, trees):
    models, rows = {}, []
    for o in trees:
        mid = models.setdefault(o["model"], len(models))
        rows.append([round(o["x"], 3), round(o["z"], 3), mid])
    rows.sort(key=lambda r: (-r[1], r[0]))
    model_dict = {str(i): m for m, i in models.items()}
    full = {"mapId": map_id, "worldSizeMetres": size, "count": len(rows),
            "fields": ["xEastMetres", "zNorthMetres", "modelId"], "models": model_dict, "trees": rows}
    chunk = size / 16
    chunks = {}
    for r in rows:
        cx = min(15, max(0, int(r[0] // chunk)))
        cy = min(15, max(0, int((size - r[1]) // chunk)))
        chunks.setdefault((cx, cy), []).append(r)
    index = {"worldSizeMetres": size, "count": len(rows), "fields": full["fields"], "models": model_dict,
             "chunkSizeMetres": chunk, "layout": "XYZ zoom 4, northwest origin. Load listed {x}/{y}.json relative to this index.",
             "chunks": [f"{x}/{y}" for (x, y) in sorted(chunks, key=lambda c: (-c[1], c[0]))]}
    return full, index, chunks


# --------------------------------------------------------------------------- raster helpers (numpy only)

def shift(a, dy, dx):
    """a shifted by (dy, dx) with zero fill."""
    out = np.zeros_like(a)
    h, w = a.shape
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = a[ys, xs]
    return out


def erode(a):
    out = a.copy()
    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        out &= shift(a, dy, dx)
    return out


def dilate(a):
    out = a.copy()
    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        out |= shift(a, dy, dx)
    return out


def close(a, n=1):
    for _ in range(n):
        a = dilate(a)
    for _ in range(n):
        a = erode(a)
    return a


def thin(mask):
    """Zhang-Suen thinning of a boolean array (vectorised)."""
    img = np.pad(mask.astype(np.uint8), 1)
    while True:
        changed = False
        for step in (0, 1):
            p2, p3, p4 = img[:-2, 1:-1], img[:-2, 2:], img[1:-1, 2:]
            p5, p6, p7 = img[2:, 2:], img[2:, 1:-1], img[2:, :-2]
            p8, p9 = img[1:-1, :-2], img[:-2, :-2]
            core = img[1:-1, 1:-1]
            nb = (p2.astype(np.int8) + p3 + p4 + p5 + p6 + p7 + p8 + p9)
            seq = (p2, p3, p4, p5, p6, p7, p8, p9, p2)
            trans = np.zeros(core.shape, np.int8)
            for i in range(8):
                trans += (seq[i] == 0) & (seq[i + 1] == 1)
            if step == 0:
                c = (p2 * p4 * p6 == 0) & (p4 * p6 * p8 == 0)
            else:
                c = (p2 * p4 * p8 == 0) & (p2 * p6 * p8 == 0)
            kill = (core == 1) & (nb >= 2) & (nb <= 6) & (trans == 1) & c
            if kill.any():
                core[kill] = 0
                changed = True
        if not changed:
            return img[1:-1, 1:-1].astype(bool)


NEIGHBOURS = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


def trace(skel):
    """Skeleton pixel set {(row, col)} -> list of pixel polylines."""
    def nbrs(p):
        r, c = p
        return [(r + dr, c + dc) for dr, dc in NEIGHBOURS if (r + dr, c + dc) in skel]

    deg = {p: len(nbrs(p)) for p in skel}
    seen = set()
    lines = []

    def edge(a, b):
        return (a, b) if a < b else (b, a)

    nodes = [p for p, d in deg.items() if d != 2]
    for start in nodes:
        for nxt in nbrs(start):
            if edge(start, nxt) in seen:
                continue
            line = [start, nxt]
            seen.add(edge(start, nxt))
            prev, cur = start, nxt
            while deg[cur] == 2:
                step = [q for q in nbrs(cur) if q != prev and edge(cur, q) not in seen]
                if not step:
                    break
                prev, cur = cur, step[0]
                seen.add(edge(prev, cur))
                line.append(cur)
            lines.append(line)
    # closed loops with no junction
    for p in skel:
        if deg[p] != 2 or any(edge(p, q) in seen for q in nbrs(p)):
            continue
        line, prev, cur = [p], None, p
        while True:
            step = [q for q in nbrs(cur) if q != prev and edge(cur, q) not in seen]
            if not step:
                break
            seen.add(edge(cur, step[0]))
            prev, cur = cur, step[0]
            line.append(cur)
            if cur == p:
                break
        if len(line) > 2:
            lines.append(line)
    return lines


def merge_segments(lines):
    """Join traced pieces end to end through junction clusters with only two
    ends. Thinned diagonals leave clumps of 'junction' pixels in the middle of
    plain roads; this undoes that before short pieces are filtered."""
    node_pix = {}
    for i, ln in enumerate(lines):
        node_pix.setdefault(ln[0], []).append((i, 0))
        node_pix.setdefault(ln[-1], []).append((i, 1))
    parent = {p: p for p in node_pix}

    def find(p):
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p

    for p in node_pix:
        r, c = p
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                q = (r + dr, c + dc)
                if q in parent:
                    parent[find(q)] = find(p)
    ends = {}
    for p, lst in node_pix.items():
        ends.setdefault(find(p), []).extend(lst)
    # internal links inside a cluster (pieces with both ends in one cluster, length <= 3) are dropped
    alive = [True] * len(lines)
    for i, ln in enumerate(lines):
        if len(ln) <= 3 and find(ln[0]) == find(ln[-1]):
            alive[i] = False
    for k in ends:
        ends[k] = [e for e in ends[k] if alive[e[0]]]
    used = [False] * len(lines)
    out = []

    def other(i, side):
        return lines[i][-1] if side == 0 else lines[i][0]

    for i in range(len(lines)):
        if used[i] or not alive[i]:
            continue
        used[i] = True
        chain = list(lines[i])
        for direction in (1, 0):  # extend from the tail, then from the head
            while True:
                tip = chain[-1] if direction == 1 else chain[0]
                cl = ends[find(tip)]
                nxt = [e for e in cl if not used[e[0]]]
                if len(cl) != 2 or len(nxt) != 1:
                    break
                j, side = nxt[0]
                used[j] = True
                seg = lines[j] if side == 0 else lines[j][::-1]
                if direction == 1:
                    chain.extend(seg)
                else:
                    chain[:0] = seg[::-1]
        dangling = sum(1 for tip in (chain[0], chain[-1]) if len(ends[find(tip)]) <= 1)
        out.append((chain, dangling))
    return out


def rdp(pts, eps):
    if len(pts) < 3:
        return pts
    a = np.asarray(pts, dtype=np.float64)
    keep = np.zeros(len(a), bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(a) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        seg = a[j] - a[i]
        L = math.hypot(*seg)
        d = a[i + 1:j] - a[i]
        dist = np.abs(seg[0] * d[:, 1] - seg[1] * d[:, 0]) / L if L > 0 else np.hypot(d[:, 0], d[:, 1])
        k = int(np.argmax(dist))
        if dist[k] > eps:
            m = i + 1 + k
            keep[m] = True
            stack += [(i, m), (m, j)]
    return a[keep].tolist()


def chaikin(pts, n=2):
    for _ in range(n):
        if len(pts) < 3:
            return pts
        out = [pts[0]]
        for p, q in zip(pts[:-1], pts[1:]):
            out.append([0.75 * p[0] + 0.25 * q[0], 0.75 * p[1] + 0.25 * q[1]])
            out.append([0.25 * p[0] + 0.75 * q[0], 0.25 * p[1] + 0.75 * q[1]])
        out.append(pts[-1])
        pts = out
    return pts


def path_length(pts):
    return sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(pts[:-1], pts[1:]))


def trace_segments(segs, size, spacing=1.0, width=5, tile=1024, margin=48):
    """Draw line segments [((x, z), (x, z)), ...] (world metres) onto a raster
    and trace the centreline: overlapping, wandering pieces become one line."""
    n = math.ceil(size / spacing)
    buckets = {}
    for (ax, az), (bx, bz) in segs:
        c0 = int((min(ax, bx) / spacing - margin) // tile)
        c1 = int((max(ax, bx) / spacing + margin) // tile)
        r0 = int(((size - max(az, bz)) / spacing - margin) // tile)
        r1 = int(((size - min(az, bz)) / spacing + margin) // tile)
        for tr in range(max(0, r0), r1 + 1):
            for tc in range(max(0, c0), c1 + 1):
                buckets.setdefault((tr, tc), []).append(((ax, az), (bx, bz)))
    skel = set()
    for (tr, tc), lst in buckets.items():
        ty, tx = tr * tile, tc * tile
        if ty >= n or tx >= n:
            continue
        y0, x0 = max(0, ty - margin), max(0, tx - margin)
        y1, x1 = min(n, ty + tile + margin), min(n, tx + tile + margin)
        img = Image.new("L", (x1 - x0, y1 - y0), 0)
        d = ImageDraw.Draw(img)
        for (ax, az), (bx, bz) in lst:
            p = [(ax / spacing - x0, (size - az) / spacing - y0), (bx / spacing - x0, (size - bz) / spacing - y0)]
            d.line(p, fill=1, width=width)
            for x, y in p:
                d.ellipse([x - width / 2, y - width / 2, x + width / 2, y + width / 2], fill=1)
        sk = thin(np.asarray(img, dtype=np.uint8) > 0)
        iy0, ix0 = ty - y0, tx - x0
        rr, cc = np.nonzero(sk[iy0:iy0 + min(tile, n - ty), ix0:ix0 + min(tile, n - tx)])
        skel.update(zip((rr + ty).tolist(), (cc + tx).tolist()))
    out = []
    for line, dangling in merge_segments(trace(skel)):
        pts = [[(c + 0.5) * spacing, size - (r + 0.5) * spacing] for r, c in line]
        L = path_length(pts)
        if L < 2 or (dangling == 1 and L < 4) or (dangling == 2 and L < 6):
            continue
        out.append([[round(x, 2), round(z, 2)] for x, z in chaikin(rdp(pts, 0.8 * spacing), 2)])
    return out


# --------------------------------------------------------------------------- roads

def build_roads(exp, rules, road_objs, buildings, report):
    names = exp.surface_names()
    blocks, per, spacing = exp.fine_blocks()
    size = exp.size
    n = math.ceil(size / spacing)
    nblk = math.ceil(size / (per * spacing))

    # surface id -> class index: 0 none, 1 paved, 2 gravel, 3 dirt, 4 path, 5 main road
    cls_names = ["none", "paved", "gravel", "dirt", "path", "main"]
    lut = np.zeros(max(names) + 1 if names else 1, dtype=np.uint8)
    surf_report = {}
    for i, nm in names.items():
        if nm.startswith("R:"):
            c = first_match(rules["surfaces"], nm[2:], "ignore")
            lut[i] = cls_names.index(c) if c in cls_names else 0
            surf_report[nm[2:]] = c
    report.append("Laid surfaces found by the sampler, and what they were treated as:")
    for k in sorted(surf_report):
        report.append(f"    {k:40s} -> {surf_report[k]}")
    if not surf_report:
        report.append("    (none: roads come only from road objects. If the map has roads, the game reported no separate road surface for them.)")

    log(f"Roads: {len(blocks)} detailed 1 m blocks, {len(road_objs)} road objects")

    # Full-resolution class raster, filled block by block (uint8, 1 byte per m^2).
    cls = np.zeros((n, n), dtype=np.uint8)
    for (bc, br), arr in blocks.items():
        r0, c0 = br * per, bc * per
        sub = lut[np.minimum(arr, len(lut) - 1)]
        cls[r0:r0 + per, c0:c0 + per] = sub[:max(0, min(per, n - r0)), :max(0, min(per, n - c0))]

    # Road objects (road pieces, bridges, placed asphalt). A piece whose model says
    # what kind of road it is (roadObjectClasses) sets that class, over the surface's;
    # other pieces fill only where no surface was found, as paved.
    if road_objs:
        obj_rules = [(re.compile(pat, re.I), cls_names.index(c)) for pat, c in rules.get("roadObjectClasses", [])
                     if c in cls_names]
        img = Image.fromarray(np.zeros((n, n), np.uint8))
        draw = ImageDraw.Draw(img)
        by_cls = {}
        # wide classes first, so a footpath or track crossing a road does not cut it
        order = {4: 0, 3: 1, 2: 2, 1: 3, 5: 4, 255: 5}
        typed = []
        for o in road_objs:
            minx, miny, minz, maxx, maxy, maxz = o["bounds"]
            if (maxx - minx) < 1.2 or (maxz - minz) < 1.2 or (maxy - miny) > 25:
                continue
            c = next((v for r, v in obj_rules if r.search(o["model"])), 255)
            typed.append((order[c], c, o))
            by_cls[cls_names[c] if c != 255 else "untyped"] = by_cls.get(cls_names[c] if c != 255 else "untyped", 0) + 1
        for _, c, o in sorted(typed, key=lambda t: t[0]):
            draw.polygon([((x / spacing) - 0.5, ((size - z) / spacing) - 0.5) for x, z in footprint(o)], fill=c)
        objmask = np.asarray(img, dtype=np.uint8)
        cls = np.where((objmask > 0) & (objmask < 255), objmask,
                       np.where((objmask == 255) & (cls == 0), 1, cls)).astype(np.uint8)
        report.append("Road pieces by kind: " + ", ".join(f"{k} {v}" for k, v in sorted(by_cls.items())))
        del img, objmask

    # Building floors are not roads.
    if buildings:
        img = Image.fromarray(np.zeros((n, n), np.uint8))
        draw = ImageDraw.Draw(img)
        for o, _, _ in buildings:
            draw.polygon([((x / spacing) - 0.5, ((size - z) / spacing) - 0.5) for x, z in footprint(o)], fill=1)
        cls[np.asarray(img) > 0] = 0
        del img

    tile, margin = 1024, 48
    area_r = max(1, int(rules["areaMinWidth"] / spacing / 2))
    foot_r = rules["footpathMaxWidth"] / spacing / 2
    skel = {}
    depth_at = {}
    total_tiles = math.ceil(n / tile) ** 2
    done = 0
    for ty in range(0, n, tile):
        for tx in range(0, n, tile):
            done += 1
            y0, x0 = max(0, ty - margin), max(0, tx - margin)
            y1, x1 = min(n, ty + tile + margin), min(n, tx + tile + margin)
            sub = cls[y0:y1, x0:x1]
            if not sub.any():
                continue
            mask = close(sub > 0, 1)
            # depth = how many erosions a pixel survives (~ half width in pixels)
            depth = np.zeros(mask.shape, np.uint8)
            e = mask.copy()
            core = None
            for d in range(1, area_r + 1):
                e = erode(e)
                if not e.any():
                    break
                depth[e] += 1
                if d == area_r:
                    core = e
            if core is not None and core.any():
                wide = core
                for _ in range(area_r + 1):
                    wide = dilate(wide)
                mask &= ~wide
            sk = thin(mask)
            iy0, ix0 = ty - y0, tx - x0
            iy1, ix1 = iy0 + min(tile, n - ty), ix0 + min(tile, n - tx)
            rr, cc = np.nonzero(sk[iy0:iy1, ix0:ix1])
            for r, c in zip(rr.tolist(), cc.tolist()):
                gr, gc = r + ty, c + tx
                skel[(gr, gc)] = int(sub[r + iy0, c + ix0]) or 3
                depth_at[(gr, gc)] = int(depth[r + iy0, c + ix0])
            if done % 32 == 0:
                log(f"Roads: tile {done}/{total_tiles}")
    del cls
    log(f"Roads: tracing {len(skel)} centreline pixels")

    pix_lines = merge_segments(trace(set(skel)))
    roads, road_cls, foot = [], [], []
    for line, dangling in pix_lines:
        if len(line) < 3:
            continue
        classes = [skel.get(p, 3) for p in line]
        depths = sorted(depth_at.get(p, 0) for p in line)
        med_depth = depths[len(depths) // 2]
        main = max(set(classes), key=classes.count)
        pts = [[(c + 0.5) * spacing, size - (r + 0.5) * spacing] for r, c in line]
        L = path_length(pts)
        is_foot = main == 4 or (med_depth + 0.5) <= foot_r
        # drop specks and short spurs; keep short links between two junctions
        if (dangling == 2 and L < 15) or (dangling == 1 and L < (5 if is_foot else 8)) or L < 2:
            continue
        pts = chaikin(rdp(pts, 0.6 * spacing), 2)
        pts = [[round(x, 2), round(z, 2)] for x, z in pts]
        if is_foot:
            foot.append(pts)
        else:
            roads.append(pts)
            road_cls.append(cls_names[main])
    # Traced pieces end on different pixels of a junction, and the surface raster
    # has short breaks (bridges, culverts, buildings): join those ends up.
    joined, moved, bridged, carried = join_ends([roads, foot])
    report.append(f"Road ends joined: {joined} at junctions, {moved} onto other lines, "
                  f"{bridged} across short breaks, {carried} carried on to the line they point at.")
    d1, s1, t1 = tidy(roads, road_cls)
    d2, s2, t2 = tidy(foot)
    report.append(f"Tidied: {d1 + d2} odd points, {s1 + s2} stubs and {t1 + t2} overhangs past junctions taken out.")
    report.append(f"Roads traced: {len(roads)} road paths ({sum(path_length(p) for p in roads)/1000:.1f} km), "
                  f"{len(foot)} footpaths ({sum(path_length(p) for p in foot)/1000:.1f} km).")
    return roads, road_cls, foot


def build_roads_from_pieces(exp, rules, objs, report):
    """Roads straight from the game's road pieces (road_pieces.py): exact lines and
    road types. None when the map has too few pieces (then roads are traced from
    the ground surface instead)."""
    roads, road_cls, foot = build_piece_roads(objs, rules, report,
                                              lambda segs: trace_segments(segs, exp.size))
    km = sum(path_length(p) for p in roads) / 1000
    if rules.get("roadSource", "auto") == "auto" and km < rules.get("roadPiecesMinKm", 20):
        report.append(f"Road pieces give only {km:.1f} km of road: tracing roads from the ground surface instead.")
        return None
    # Pieces already meet end to end; only carry loose ends on to the line they
    # point at (side streets stop at the edge of the road they meet), then take
    # out spikes, overhangs past junctions and tiny stubs.
    carried = extend_ends([roads, foot])
    d1, s1, t1 = tidy(roads, road_cls)
    d2, s2, t2 = tidy(foot)
    km = sum(path_length(p) for p in roads) / 1000
    report.append(f"Road ends carried on to the line they point at: {carried}. Tidied: {d1 + d2} odd points, "
                  f"{s1 + s2} stubs and {t1 + t2} overhangs past junctions taken out.")
    report.append(f"Roads from road pieces: {len(roads)} road paths ({km:.1f} km), "
                  f"{len(foot)} footpaths ({sum(path_length(p) for p in foot)/1000:.1f} km).")
    return roads, road_cls, foot


def roads_json(name, size, paths, style, classes=None):
    d = {"map": name, "worldSizeMetres": size, "coordinates": "[X east, Z north] metres from southwest",
         "geometry": "LineString", "paths": paths, "style": style}
    if classes is not None:
        d["pathClasses"] = classes
        d["pathClassValues"] = {"main": "main road", "paved": "asphalt/concrete", "gravel": "gravel", "dirt": "dirt track"}
    return d


# --------------------------------------------------------------------------- terrain tiles

def terrain_tiles(heights, cell, size, out_dir, max_zoom=None):
    h, w = heights.shape
    lo, hi = float(heights.min()), float(heights.max())
    if max_zoom is None:
        max_zoom = max(0, min(6, round(math.log2(size / (256 * cell)))))
    src = Image.fromarray(heights.astype(np.float32), "F")
    count = 0
    for z in range(max_zoom + 1):
        S = 256 * 2 ** z
        H = np.asarray(src.resize((S, S), Image.BILINEAR if S >= w else Image.BOX), dtype=np.float64)
        v = np.round((H + 32768.0) * 256.0).astype(np.int64)
        rgb = np.stack([(v >> 16) & 255, (v >> 8) & 255, v & 255], -1).astype(np.uint8)
        pc = size / S
        P = np.pad(H, 1, mode="edge")
        dx = (P[1:-1, 2:] - P[1:-1, :-2]) / (2 * pc)
        north = (P[:-2, 1:-1] - P[2:, 1:-1]) / (2 * pc)
        light = np.clip((0.5 * dx - 0.5 * north + math.sqrt(0.5)) / np.sqrt(1 + dx * dx + north * north), 0, 1)
        d = light - math.sqrt(0.5)
        tone = np.where(d >= 0, 255, 0).astype(np.uint8)
        shade = np.stack([tone, tone, tone, np.minimum(210, np.abs(d) * 310).astype(np.uint8)], -1)
        for ty in range(2 ** z):
            for tx in range(2 ** z):
                sl = (slice(ty * 256, ty * 256 + 256), slice(tx * 256, tx * 256 + 256))
                for layer, arr, mode in (("terrain", rgb, "RGB"), ("hillshade", shade, "RGBA")):
                    p = os.path.join(out_dir, layer, str(z), str(tx), f"{ty}.png")
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    Image.fromarray(arr[sl], mode).save(p, compress_level=6)
                count += 1
    settings = {"layout": "square", "scheme": "xyz", "encoding": "terrarium", "tileSize": 256,
                "minzoom": 0, "maxzoom": max_zoom, "referenceZoom": 0, "pixelEdges": [0, 0, 256, 256],
                "dayzBoundsMetres": [0, 0, size, size], "minHeight": round(lo, 3), "maxHeight": round(hi, 3),
                "sourceSpacingMetres": round(cell, 4)}
    write_json(os.path.join(out_dir, "tile-settings.json"), settings, compact=False)
    # full-resolution 16-bit heightmap: height = minHeight + value / 65535 * (maxHeight - minHeight)
    span = (hi - lo) or 1.0
    h16 = np.round((heights - lo) / span * 65535).astype(np.uint16)
    return settings, count, h16


# --------------------------------------------------------------------------- optional raster tiles

def parse_rgba(s):
    m = re.match(r"rgba?\(([^)]+)\)", s)
    if m:
        p = [float(v) for v in m.group(1).split(",")]
        return (int(p[0]), int(p[1]), int(p[2]), int(round((p[3] if len(p) > 3 else 1) * 255)))
    s = s.lstrip("#")
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)


def render_tiles(exp, rules, out_root, map_id, max_zoom, heights, roads, foot, buildings_json):
    size = exp.size
    log("Tiles: preparing topo base")
    # land cover from the coarse surface grid
    coarse, cs = exp.coarse()
    names = exp.surface_names()
    pal = np.zeros((max(names) + 1, 3), np.uint8)
    water = np.zeros(max(names) + 1, bool)
    for i, nm in names.items():
        if nm.startswith("W:"):
            water[i] = True
            pal[i] = (138, 180, 214)
        else:
            col = first_match(rules["landcover"], nm[2:])
            col = col[1] if isinstance(col, list) else "#b8b48e"
            pal[i] = parse_rgba(col)[:3]
    cover = Image.fromarray(pal[coarse])
    wmask = Image.fromarray((water[coarse] * 255).astype(np.uint8))
    # padded by one sample so the slope window never leaves the image
    hpad = np.pad(heights.astype(np.float32), 1, mode="edge")
    hsrc = Image.fromarray(hpad, "F")
    hw = heights.shape[1]

    feats = []  # (bbox, kind, data)
    for b in buildings_json["buildings"]:
        xs = [p[0] for p in b["footprintXZ"]]
        zs = [p[1] for p in b["footprintXZ"]]
        feats.append(((min(xs), min(zs), max(xs), max(zs)), "b", b))
    for kind, paths in (("r", roads), ("f", foot)):
        for p in paths:
            xs = [q[0] for q in p]
            zs = [q[1] for q in p]
            feats.append(((min(xs), min(zs), max(xs), max(zs)), kind, p))
    bucket = size / 64
    grid = {}
    for i, (bb, _, _) in enumerate(feats):
        for gx in range(int(bb[0] // bucket), int(bb[2] // bucket) + 1):
            for gy in range(int(bb[1] // bucket), int(bb[3] // bucket) + 1):
                grid.setdefault((gx, gy), []).append(i)

    rs, fs = rules["roadStyle"], rules["footpathStyle"]
    colors = {k: parse_rgba(v) for k, v in rules["categoryColors"].items()}
    count = 0
    for z in range(max_zoom + 1):
        S = 256 * 2 ** z
        scale = S / size
        zf = 2 ** (z - rs["referenceZoom"])
        ow, iw = max(1, rs["outerWidthPixels"] * zf), max(1, rs["innerWidthPixels"] * zf)
        fow, fiw = max(1, fs["outerWidthPixels"] * zf), max(1, fs["innerWidthPixels"] * zf)
        for ty in range(2 ** z):
            for tx in range(2 ** z):
                x0w, x1w = tx * 256 / scale, (tx + 1) * 256 / scale
                z1w, z0w = size - ty * 256 / scale, size - (ty + 1) * 256 / scale
                # --- topo base
                box = (x0w / size * cover.width, (size - z1w) / size * cover.height,
                       x1w / size * cover.width, (size - z0w) / size * cover.height)
                base = np.asarray(cover.resize((256, 256), Image.BILINEAR, box=box), dtype=np.float64)
                wm = np.asarray(wmask.resize((256, 256), Image.BILINEAR, box=box), dtype=np.float64) / 255
                k = hw / size  # height samples per metre; +1 for the padding
                fx0, fx1 = x0w * k + 1, x1w * k + 1
                fy0, fy1 = (size - z1w) * k + 1, (size - z0w) * k + 1
                ex, ey = (fx1 - fx0) / 256, (fy1 - fy0) / 256
                ht = np.asarray(hsrc.resize((258, 258), Image.BILINEAR,
                                            box=(max(0, fx0 - ex), max(0, fy0 - ey),
                                                 min(hsrc.width, fx1 + ex), min(hsrc.height, fy1 + ey))), dtype=np.float64)
                pc = size / S
                dx = (ht[1:-1, 2:] - ht[1:-1, :-2]) / (2 * pc)
                north = (ht[:-2, 1:-1] - ht[2:, 1:-1]) / (2 * pc)
                light = np.clip((0.5 * dx - 0.5 * north + math.sqrt(0.5)) / np.sqrt(1 + dx * dx + north * north), 0, 1)
                shade = (0.55 + 0.6 * light)[..., None]
                topo = base * (1 - wm[..., None] * 0.35) * np.where(wm[..., None] > 0.5, 1.0, shade)
                p = os.path.join(out_root, "topo", str(z), str(tx), f"{ty}.jpg")
                os.makedirs(os.path.dirname(p), exist_ok=True)
                Image.fromarray(np.clip(topo, 0, 255).astype(np.uint8)).save(p, quality=86)

                # --- overlays
                ids = set()
                for gx in range(int(x0w // bucket) - 1, int(x1w // bucket) + 2):
                    for gy in range(int(z0w // bucket) - 1, int(z1w // bucket) + 2):
                        ids.update(grid.get((gx, gy), ()))

                def px(pt):
                    return ((pt[0] - x0w) * scale, (z1w - pt[1]) * scale)

                road_img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
                bld_img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
                rd, bd = ImageDraw.Draw(road_img), ImageDraw.Draw(bld_img)
                sel = [feats[i] for i in ids]
                for passno in range(2):
                    for _, kind, data in sel:
                        if kind == "r":
                            w_, c_ = (ow, rs["outerColor"]) if passno == 0 else (iw, rs["innerColor"])
                        elif kind == "f":
                            w_, c_ = (fow, fs["outerColor"]) if passno == 0 else (fiw, fs["innerColor"])
                        else:
                            continue
                        rd.line([px(q) for q in data], fill=parse_rgba(c_), width=int(round(w_)), joint="curve")
                for _, kind, data in sel:
                    if kind == "b" and z >= 2:
                        bd.polygon([px(q) for q in data["footprintXZ"]], fill=colors.get(data["category"], (182, 175, 191, 255)),
                                   outline=(40, 34, 30, 200) if z >= 4 else None)
                for layer, img in (("roads", road_img), ("buildings", bld_img)):
                    p = os.path.join(out_root, layer, str(z), str(tx), f"{ty}.webp")
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    img.save(p, lossless=True)
                count += 1
        log(f"Tiles: zoom {z} done")
    return count


def sat_sources(exp, given):
    """Where to look for the map's PBOs: --sat-from, else mods.txt written by Export-Map.ps1."""
    if given:
        return [p for p in given.split(";") if p.strip()]
    p = exp.path("mods.txt")
    if os.path.exists(p):
        with open(p, encoding="utf-8-sig", errors="replace") as f:
            return [ln.strip() for ln in f if ln.strip()]
    return []


def private_sat(map_id, distribution="private"):
    """How a pack marks its satellite layer: private, never for the public repo or CDN."""
    return {"distribution": distribution, "dataset": f"{map_id}.imagery.2d",
            "files": f"maps/atlas/tiles/{map_id}/sat/",
            "publicRollout": "not approved: screenshots only, kept private unless Simon approves a public release"}


def private_prefixes(pack_dir):
    """Folders (relative, '/' separated) that pack.json marks private."""
    try:
        with open(os.path.join(pack_dir, "pack.json"), encoding="utf-8") as f:
            layers = json.load(f).get("privateLayers") or {}
    except (OSError, ValueError):
        return []
    return [v["files"] for v in layers.values() if isinstance(v, dict) and v.get("files")]


def tile_manifest_entry(map_id, name, size, max_zoom, sat=False):
    def layer(n, ext, fmt, mz=max_zoom):
        return {"tileTemplate": f"tiles/{map_id}/{n}/{{z}}/{{x}}/{{y}}.{ext}", "format": fmt, "tileSize": 256,
                "minZoom": 0, "maxNativeZoom": mz, "maxZoom": mz,
                "tilesPerPyramid": sum(4 ** z for z in range(mz + 1))}
    return {map_id: {"name": name, "worldSizeMetres": size, "alignedBaseImageSize": size, "normalizedSourceSize": size,
                     "tileMatrixWidthAtMaxZoom": 2 ** max_zoom,
                     "layers": {"topo": layer("topo", "jpg", "image/jpeg"),
                                "roads": layer("roads", "webp", "image/webp"),
                                "buildings": layer("buildings", "webp", "image/webp"),
                                **({"sat": layer("sat", "jpg", "image/jpeg")} if sat else {})}}}


# --------------------------------------------------------------------------- install into a repo

def install(pack_dir, repo, map_id, map_name, size, building_count, manifest_entry):
    private = private_prefixes(pack_dir)
    if private:
        log("Install: private layers are not copied into the repo: " + ", ".join(private))
        manifest_entry = json.loads(json.dumps(manifest_entry or {})) or None
        for e in (manifest_entry or {}).values():
            e["layers"].pop("sat", None)
    for root, _, files in os.walk(pack_dir):
        for fn in files:
            rel = os.path.relpath(os.path.join(root, fn), pack_dir)
            if rel in ("pack.json", "report.txt") or rel.startswith(os.path.join("maps", "atlas", "tile-manifest-")):
                continue
            if any(rel.replace(os.sep, "/").startswith(p) for p in private):
                continue
            dst = os.path.join(repo, rel)
            if rel.startswith(os.path.join("data", "roads", "edits", "")):
                # keep edits the repo already has for this map as well
                road_edits.save(dst, road_edits.merge(road_edits.load(dst, map_id),
                                                      road_edits.load(os.path.join(root, fn), map_id)))
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(root, fn), dst)
    idx_path = os.path.join(repo, "data", "buildings", "index.json")
    if os.path.exists(idx_path):
        with open(idx_path, encoding="utf-8") as f:
            idx = json.load(f)
        idx["maps"] = [m for m in idx["maps"] if m["mapId"] != map_id]
        idx["maps"].append({"mapId": map_id, "mapName": map_name, "worldSizeMetres": size,
                            "count": building_count, "file": f"{map_id}_buildings.json"})
        write_json(idx_path, idx, compact=False)
    if manifest_entry:
        man_path = os.path.join(repo, "maps", "atlas", "tile-manifest.json")
        if os.path.exists(man_path):
            with open(man_path, encoding="utf-8") as f:
                man = json.load(f)
            man.setdefault("maps", {}).update(manifest_entry)
            write_json(man_path, man, compact=False)
    log(f"Installed into {repo}")


# --------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="Build a Patch Atlas map pack from a Patch Atlas Map Exporter folder.")
    ap.add_argument("export", help="folder the exporter wrote (contains meta.txt)")
    ap.add_argument("--map-id", help="short id used in file names (default: the world name)")
    ap.add_argument("--map-name", help="display name (default: from the map's config, else the id)")
    ap.add_argument("--out", help="pack folder (default: <export>/pack)")
    ap.add_argument("--rules", help="atlas-rules.json overriding the classification rules")
    ap.add_argument("--tiles", action="store_true", help="also render topo, road and building raster tiles")
    ap.add_argument("--max-zoom", type=int, default=6, help="highest zoom for --tiles (default 6)")
    ap.add_argument("--accept-sat-qa", action="store_true",
                    help="with --sat-from-captures: build even if the shot check (map_capture.py check) finds bad shots")
    ap.add_argument("--sat-from-captures", metavar="FOLDER",
                    help="with --tiles: build the satellite layer from top-down in-game screenshots taken with "
                         "map_capture.py (its captures folder). Without it the pack has no satellite layer.")
    ap.add_argument("--no-sat", action="store_true", help="with --tiles: skip the satellite layer")
    ap.add_argument("--sat-pbo-private-test", action="store_true",
                    help="PRIVATE TESTING ONLY, never for a pack that is shared or installed: take the satellite "
                         "layer from the map's own texture files (PAA-derived, excluded by the compliance plan)")
    ap.add_argument("--sat-from", metavar="FOLDERS",
                    help="with --sat-pbo-private-test: mod folders (or .pbo files) holding the map, separated by ';' "
                         "(default: the folders listed in <export>/mods.txt)")
    ap.add_argument("--sat-quality", type=int, default=90, help="JPEG quality of the satellite tiles, 1-95 (default 90)")
    ap.add_argument("--sat-sharpen", action="store_true", help="lightly sharpen the satellite image (crisper edges)")
    ap.add_argument("--terrain-zoom", type=int, help="highest zoom for terrain tiles (default: matches the height spacing)")
    ap.add_argument("--no-zip", action="store_true", help="skip the zip")
    ap.add_argument("--road-edits", metavar="FILE",
                    help="hand road edits from the Road Editor to apply (default: <export>/road-edits.json if there)")
    ap.add_argument("--install", metavar="REPO", help="also copy the pack into a DayZ-Mod-Teamhub checkout and update its indexes")
    a = ap.parse_args()

    exp = Export(os.path.abspath(a.export))
    map_id = re.sub(r"[^a-z0-9_\-]", "", (a.map_id or exp.world).lower()) or "map"
    map_name = a.map_name or exp.meta.get("description") or map_id.title()
    out = os.path.abspath(a.out or os.path.join(exp.folder, "pack"))
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)

    rules = json.loads(json.dumps(DEFAULT_RULES))
    rules_path = a.rules or (os.path.join(exp.folder, "atlas-rules.json") if os.path.exists(os.path.join(exp.folder, "atlas-rules.json")) else None)
    if rules_path:
        with open(rules_path, encoding="utf-8") as f:
            rules.update(json.load(f))
        log(f"Rules from {rules_path}")

    report = [f"Patch Atlas map pack: {map_name} ({map_id}), world '{exp.world}', {exp.size} m square",
              f"Built {time.strftime('%Y-%m-%d %H:%M')} from {exp.folder}", ""]
    pack = {"schema": "PatchAtlasMapPack/1", "mapId": map_id, "mapName": map_name, "world": exp.world,
            "worldSizeMetres": exp.size, "coordinateSystem": "DayZ world metres: X east, Z north, origin south-west",
            "exporter": {k: exp.meta.get(k) for k in ("format", "heightSpacing", "coarseSpacing", "fineSpacing")},
            "files": {}, "counts": {}}
    missing = [n for n in ("height_cm.done.txt", "objects.done.txt", "surfaces.done.txt") if not exp.has(n)]
    if missing:
        report.append("WARNING: unfinished passes: " + ", ".join(missing) + ". Their layers are skipped.")
        log("Unfinished passes: " + ", ".join(missing))

    # terrain
    heights = None
    if exp.has("height_cm.done.txt"):
        log("Terrain: reading heights")
        heights, cell = exp.heights()
        elev_dir = os.path.join(out, "maps", map_id, "elevation")
        settings, n_tiles, h16 = terrain_tiles(heights, cell, exp.size, elev_dir, a.terrain_zoom)
        Image.fromarray(h16).save(os.path.join(elev_dir, f"{map_id}_height16.png"))
        pack["files"]["terrainTiles"] = f"maps/{map_id}/elevation/terrain/{{z}}/{{x}}/{{y}}.png"
        pack["files"]["hillshadeTiles"] = f"maps/{map_id}/elevation/hillshade/{{z}}/{{x}}/{{y}}.png"
        pack["files"]["terrainSettings"] = f"maps/{map_id}/elevation/tile-settings.json"
        pack["files"]["heightmap16"] = f"maps/{map_id}/elevation/{map_id}_height16.png"
        pack["terrain"] = settings
        report.append(f"Terrain: {heights.shape[1]} x {heights.shape[0]} samples at {cell:g} m, "
                      f"{settings['minHeight']} to {settings['maxHeight']} m, tiles z0-{settings['maxzoom']}.")
        log(f"Terrain: {n_tiles} tiles")

    # objects
    known = Known()
    buildings, road_objs, bj = [], [], None
    if exp.has("objects.done.txt"):
        log("Objects: reading")
        objs = exp.objects()
        buildings, trees, bushes, road_objs = classify_objects(objs, rules, known)
        bj = build_buildings(map_id, map_name, exp.size, buildings, rules)
        write_json(os.path.join(out, "data", "buildings", f"{map_id}_buildings.json"), bj)
        full, index, chunks = build_trees(map_id, exp.size, trees)
        bfull, _, _ = build_trees(map_id, exp.size, bushes)
        bfull["note"] = "Bushes, stumps, fallen trees and small plants: everything left out of the tree layer."
        write_json(os.path.join(out, "data", "trees", f"{map_id}_bushes.json"), bfull)
        write_json(os.path.join(out, "data", "trees", f"{map_id}_trees.json"), full)
        write_json(os.path.join(out, "data", "trees", map_id, "index.json"), index)
        for (cx, cy), rows in chunks.items():
            write_json(os.path.join(out, "data", "trees", map_id, str(cx), f"{cy}.json"), rows)
        dump = {"mapId": map_id, "worldSizeMetres": exp.size,
                "fields": ["class", "model", "x", "elevation", "z", "yaw", "pitch", "roll", "modelBounds"],
                "objects": [[o["class"], o["model"], o["x"], o["y"], o["z"], o["yaw"], o["pitch"], o["roll"], o["bounds"]] for o in objs]}
        os.makedirs(os.path.join(out, "data", "objects"), exist_ok=True)
        with gzip.open(os.path.join(out, "data", "objects", f"{map_id}_objects.json.gz"), "wt", encoding="utf-8") as f:
            json.dump(dump, f, separators=(",", ":"))
        with_photo = sum(1 for b in bj["buildings"] if b["imagePath"])
        cats = {}
        for b in bj["buildings"]:
            cats[b["category"]] = cats.get(b["category"], 0) + 1
        pack["files"].update({"buildings": f"data/buildings/{map_id}_buildings.json",
                              "trees": f"data/trees/{map_id}_trees.json",
                              "treeChunks": f"data/trees/{map_id}/index.json",
                              "bushes": f"data/trees/{map_id}_bushes.json",
                              "objects": f"data/objects/{map_id}_objects.json.gz"})
        pack["counts"].update({"objects": len(objs), "buildings": len(bj["buildings"]), "buildingsWithPhoto": with_photo,
                               "trees": len(trees), "bushes": len(bushes), "roadObjects": len(road_objs)})
        if exp.duplicates:
            report.append(f"Removed {exp.duplicates} duplicate object records (same model at the same position).")
        report.append(f"Objects: {len(objs)} placed objects; {len(bj['buildings'])} buildings ({with_photo} with photos), "
                      f"{len(trees)} standing trees, {len(bushes)} bushes/stumps/undergrowth, {len(road_objs)} road/bridge pieces.")
        report.append("Buildings by category: " + ", ".join(f"{k} {v}" for k, v in sorted(cats.items())))
        unknown = {}
        for o, cat, img in buildings:
            if not known.get(o["model"]):
                unknown[o["model"]] = unknown.get(o["model"], 0) + 1
        if unknown:
            report.append(f"{len(unknown)} building models are not in the Patch Atlas catalogue (no photo; category from model path). Most common:")
            for m, c in sorted(unknown.items(), key=lambda kv: -kv[1])[:25]:
                report.append(f"    {c:6d}  {m}")

    # roads
    roads, foot = [], []
    piece_roads = None
    if rules.get("roadSource", "auto") in ("auto", "pieces") and exp.has("objects.done.txt"):
        piece_roads = build_roads_from_pieces(exp, rules, objs, report)
    if piece_roads is not None or exp.has("surfaces.done.txt"):
        if piece_roads is not None:
            roads, road_cls, foot = piece_roads
        else:
            roads, road_cls, foot = build_roads(exp, rules, road_objs, buildings, report)
        # bridges, from the map's placed bridge objects, drawn on the map beside the roads;
        # a road piece laid across a bridge (a bridge model fitted crosswise) is dropped
        bdoc = None
        if exp.has("objects.done.txt"):
            bdoc, nb = bridges.build_bridges(objs, roads, map_id, exp.size, road_cls)
            stubs = set(bridges.cross_stubs(roads, bdoc["bridges"]))
            if stubs:
                roads = [p for i, p in enumerate(roads) if i not in stubs]
                road_cls = [c for i, c in enumerate(road_cls) if i not in stubs] if road_cls else road_cls
            write_json(os.path.join(out, "data", "roads", f"{map_id}_bridges.json"), bdoc)
            pack["files"]["bridges"] = f"data/roads/{map_id}_bridges.json"
            pack["counts"]["bridges"] = len(bdoc["bridges"])
            report.append(f"Bridges: {nb} bridge pieces -> {len(bdoc['bridges'])} bridges"
                          + (f"; {len(stubs)} road pieces laid across them taken out." if stubs else "."))
        write_json(os.path.join(out, "data", "roads", f"{map_id}_smooth.json"),
                   roads_json(map_name, exp.size, roads, rules["roadStyle"], road_cls))
        write_json(os.path.join(out, "data", "roads", f"{map_id}_footpaths_smooth.json"),
                   roads_json(map_name, exp.size, foot, rules["footpathStyle"]))
        pack["files"]["roads"] = f"data/roads/{map_id}_smooth.json"
        pack["files"]["footpaths"] = f"data/roads/{map_id}_footpaths_smooth.json"
        # hand edits from the Road Editor: applied again on every build, and kept in the pack
        # so the website's installer keeps them with the map
        edits_path = a.road_edits or os.path.join(exp.folder, "road-edits.json")
        if os.path.exists(edits_path):
            doc = road_edits.load(edits_path, map_id)
            if road_edits.count(doc):
                said = road_edits.apply_to_files(doc, os.path.join(out, "data", "roads", f"{map_id}_smooth.json"),
                                                 os.path.join(out, "data", "roads", f"{map_id}_footpaths_smooth.json"), log)
                road_edits.save(os.path.join(out, "data", "roads", "edits", f"{map_id}.json"), doc)
                pack["files"]["roadEdits"] = f"data/roads/edits/{map_id}.json"
                report.append(f"Hand road edits from {edits_path}: " + ("; ".join(said) or "nothing to change") + ".")
                with open(os.path.join(out, "data", "roads", f"{map_id}_smooth.json"), encoding="utf-8") as f:
                    roads = json.load(f)["paths"]
                with open(os.path.join(out, "data", "roads", f"{map_id}_footpaths_smooth.json"), encoding="utf-8") as f:
                    foot = json.load(f)["paths"]
        pack["counts"].update({"roadPaths": len(roads), "footpaths": len(foot),
                               "roadKm": round(sum(path_length(p) for p in roads) / 1000, 2),
                               "footpathKm": round(sum(path_length(p) for p in foot) / 1000, 2)})

    # labels
    if exp.places:
        labels = []
        for p in exp.places:
            labels.append({"name": p["name"] or p["id"], "type": p["type"], "tier": LABEL_TIERS.get(p["type"].lower(), "local"),
                           "x": p["x"], "z": p["z"]})
        write_json(os.path.join(out, "data", "labels", f"{map_id}_labels.json"),
                   {"mapId": map_id, "worldSizeMetres": exp.size, "coordinates": "[X east, Z north] metres",
                    "tiers": "major = capitals, minor = cities, village, local = everything else (hills, bays, local names)",
                    "labels": labels}, compact=False)
        pack["files"]["labels"] = f"data/labels/{map_id}_labels.json"
        pack["counts"]["labels"] = len(labels)
        report.append(f"Place names: {len(labels)} from CfgWorlds {exp.world} Names.")

    # optional raster tiles
    manifest_entry = None
    if a.tiles:
        if heights is None or bj is None or not exp.has("surfaces.done.txt"):
            report.append("Tiles skipped: they need all three passes.")
        else:
            root = os.path.join(out, "maps", "atlas", "tiles", map_id)
            n_tiles = render_tiles(exp, rules, root, map_id, a.max_zoom, heights, roads, foot, bj)
            n_sat = 0
            if a.no_sat:
                pass
            elif a.sat_from_captures:
                from map_capture import Ground, build_capture_tiles
                try:
                    cap_dir = os.path.abspath(a.sat_from_captures)
                    n_sat, prov = build_capture_tiles(cap_dir, exp.size, root, a.max_zoom, report,
                                                      max(1, min(95, a.sat_quality)), a.sat_sharpen,
                                                      ground=Ground(exp.folder, cap_dir),
                                                      accept_qa=a.accept_sat_qa)
                    prov.update(private_sat(map_id))
                    pack.setdefault("provenance", {})["satellite"] = prov
                    pack["privateLayers"] = {"sat": private_sat(map_id)}
                    report.append(f"Satellite: PRIVATE layer (dataset {map_id}.imagery.2d). It must not be published "
                                  "in the public repo; a website install routes it to private storage.")
                except Exception as e:
                    shutil.rmtree(os.path.join(root, "sat"), ignore_errors=True)
                    if type(e).__name__ == "CaptureQAFailed":
                        sys.exit(f"Satellite check failed: {e}")
                    n_sat = 0
                    report.append(f"Satellite: captures could not be used ({type(e).__name__}: {e}); the pack has no sat layer.")
                    log(f"Satellite: failed ({e})")
            elif not a.sat_pbo_private_test:
                report.append("Satellite: none. Take top-down screenshots with map_capture.py and build with "
                              "--sat-from-captures to add one.")
            elif not sat_sources(exp, a.sat_from):
                report.append("Satellite: no map folders given (--sat-from or mods.txt), so the pack has no sat layer.")
            else:
                try:
                    n_sat = build_sat_tiles(sat_sources(exp, a.sat_from), exp.world, exp.size, root, a.max_zoom, report,
                                            max(1, min(95, a.sat_quality)), a.sat_sharpen)
                    if n_sat:
                        pack.setdefault("provenance", {})["satellite"] = {
                            "method": "PAA-derived imagery: the map's satellite textures read from its PBO files",
                            "notGameFiles": False,
                            "note": "Game texture conversion. Excluded under the content compliance plan; "
                                    "private testing only, never share or install this pack.",
                            **private_sat(map_id, "private-test-only")}
                        pack["privateLayers"] = {"sat": private_sat(map_id, "private-test-only")}
                        report.append("Satellite: WARNING PRIVATE TEST ONLY. This layer was converted from the game's own "
                                      "texture files (PAA-derived). Do not share or install this pack.")
                except Exception as e:  # imagery is a bonus: never lose the rest of the pack over it
                    shutil.rmtree(os.path.join(root, "sat"), ignore_errors=True)
                    report.append(f"Satellite: failed ({type(e).__name__}: {e}); the pack has no sat layer.")
                    log(f"Satellite: failed ({e})")
            manifest_entry = tile_manifest_entry(map_id, map_name, exp.size, a.max_zoom, sat=n_sat > 0)
            if n_sat:
                manifest_entry[map_id]["layers"]["sat"].update(private=True, dataset=f"{map_id}.imagery.2d")
            write_json(os.path.join(out, "maps", "atlas", f"tile-manifest-{map_id}.json"), {"maps": manifest_entry}, compact=False)
            pack["files"]["tiles"] = f"maps/atlas/tiles/{map_id}/{{layer}}/{{z}}/{{x}}/{{y}}"
            pack["files"]["tileManifestEntry"] = f"maps/atlas/tile-manifest-{map_id}.json"
            report.append(f"Raster tiles: topo, roads and buildings{', satellite' if n_sat else ''}, z0-{a.max_zoom} ({n_tiles} per layer).")

    pack["rules"] = rules
    write_json(os.path.join(out, "pack.json"), pack, compact=False)
    with open(os.path.join(out, "report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
    print("\n".join(report))

    if not a.no_zip:
        zpath = os.path.join(os.path.dirname(out) if a.out else exp.folder, f"PatchAtlas-{map_id}-pack.zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for root, _, files in os.walk(out):
                for fn in files:
                    full = os.path.join(root, fn)
                    z.write(full, os.path.relpath(full, out).replace(os.sep, "/"))
        log(f"Pack: {zpath} ({os.path.getsize(zpath) / 1048576:.1f} MiB)")

    if a.install:
        install(out, os.path.abspath(a.install), map_id, map_name, exp.size, len(bj["buildings"]) if bj else 0, manifest_entry)
    log("Done.")


if __name__ == "__main__":
    main()
