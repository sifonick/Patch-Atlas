#!/usr/bin/env python3
"""Install a Patch Atlas map pack (PatchAtlas-<id>-pack.zip) into this repository.

The website's map reads each map's files by the map's short key (the "Tile key" of its
Map base layer in Bubble, for example chernarus, livonia or custommap1), while a pack
names its files by the DayZ world name (chernarusplus, enoch, deerisle). This script
copies a pack into the repo under the key the website uses, updates the indexes and
writes a summary the website uses to set up the map's layer.

    python install_map_pack.py PACK.zip --key chernarus --map-name Chernarus \
        [--repo .] [--result result.json] [--dry-run]

A pack that is split into parts (PACK.zip.001, .002 ...) can be given as several
arguments: they are joined in the order given.

What goes where (<id> = the pack's mapId, <key> = --key):

    data/buildings/<id>_buildings.json      -> same path; index.json entry for the map replaced
    data/roads/<id>_smooth.json             -> data/roads/<key>_smooth.json
    data/roads/<id>_footpaths_smooth.json   -> data/roads/<key>_footpaths_smooth.json
    data/roads/edits/<id>.json              -> merged into data/roads/edits/<key>.json
    data/roads/<id>_bridges.json            -> data/roads/<key>_bridges.json (made from the
                                               objects dump when an older pack has none)
    data/trees/<id>_trees.json, _bushes     -> data/trees/<key>_trees.json, <key>_bushes.json
    data/trees/<id>/...                     -> data/trees/<key>/...
    data/labels/<id>_labels.json            -> data/labels/<key>_labels.json
    data/objects/<id>_objects.json.gz       -> data/objects/<key>_objects.json.gz
    maps/<id>/...                           -> maps/<key>/...   (elevation tiles, heightmap)
    maps/atlas/tiles/<id>/...               -> maps/atlas/tiles/<key>/...  (only with --tiles packs)
    maps/atlas/tile-manifest-<id>.json      -> merged into maps/atlas/tile-manifest.json as <key>

Satellite imagery never goes into this (public) repository. A pack whose satellite layer
was made from top-down in-game screenshots (pack.json provenance.satellite) has its sat tiles
packed for the private Cloudflare map gateway instead (--private-imagery DIR, uploaded by
publish_private_imagery.py); the public manifest then shows the relief base for that map.
A satellite layer taken from the game's texture files (PAA) or of unknown origin is dropped.

Tile layers are replaced one by one: a layer the pack doesn't carry (paper, labels ...) is
left as it is. The satellite layer is only replaced when the pack's imagery has at least
about as much detail as the map's current satellite tiles, so a pack built from a
low-resolution source can't blur a map that already has sharp imagery.

Hand road edits (made with the Road Editor, tools/MapExporter/road_editor.py) are kept in
data/roads/edits/<key>.json and applied to the map's roads after every install, so a
re-exported map keeps them.

Nothing outside data/ and maps/ is ever written, and every path in the zip is checked.
Standard library only, so it runs on a plain GitHub Actions runner.
"""
import argparse
import io
import json
import os
import re
import shutil
import sys
import zipfile

# road_edits.py lives with the Map Exporter (it is standard library only too)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "MapExporter"))
try:
    import road_edits
except ImportError:  # pragma: no cover - the workflow checks it out
    road_edits = None
try:
    import bridges
except ImportError:  # pragma: no cover - the workflow checks it out
    bridges = None

SCHEMA = "PatchAtlasMapPack/1"
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_UNPACKED = 4 * 1024 ** 3  # refuse zip bombs: 4 GB unpacked at most
# GitHub refuses a push holding any file over 100 MB, which would lose the whole install.
# No file the website reads is anywhere near that (tiles are KB, data JSON a few MB), so a
# bigger file (e.g. a raw 16-bit height map) is left out instead.
MAX_FILE = 95 * 1024 ** 2
# private satellite tiles are packed into .bin files of about this size for the map gateway
PRIVATE_BIN = 90 * 1024 ** 2
GATEWAY_ASSETS = "https://nasdara.patch-atlas.com/_team/assets/maps/atlas/"


class PackError(Exception):
    pass


def log(msg):
    print(msg, flush=True)


def site_key(name):
    """The key the website derives from a map's display name (lower case, letters and digits)."""
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def open_zip(paths):
    if len(paths) == 1:
        return zipfile.ZipFile(paths[0])
    buf = io.BytesIO()
    for p in paths:
        with open(p, "rb") as f:
            shutil.copyfileobj(f, buf)
    buf.seek(0)
    return zipfile.ZipFile(buf)


def safe_members(zf):
    total = 0
    out = []
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if info.is_dir():
            continue
        if name.startswith("/") or re.match(r"^[A-Za-z]:", name) or ".." in name.split("/"):
            raise PackError(f"Unsafe path in the zip: {info.filename}")
        total += info.file_size
        if total > MAX_UNPACKED:
            raise PackError("The pack unpacks to more than 4 GB, which is too big to install.")
        out.append((name, info))
    return out


def strip_common_root(members):
    """Packs zipped from Explorer often have one top folder; find pack.json wherever it is."""
    roots = [n[: -len("pack.json")] for n, _ in members if n == "pack.json" or n.endswith("/pack.json")]
    if not roots:
        raise PackError("This zip has no pack.json, so it isn't a Patch Atlas map pack.")
    root = min(roots, key=len)
    return root, [(n[len(root):], i) for n, i in members if n.startswith(root)]


def rename_path(rel, pid, key):
    """Map a pack path to its repo path, or None to skip it."""
    p = rel
    if p in ("pack.json", "report.txt"):
        return None
    if p == f"data/roads/edits/{pid}.json":
        return f"data/roads/edits/{key}.json"
    if p.startswith("data/buildings/"):
        return p if p.endswith(".json") else None
    for folder in ("data/roads/", "data/trees/", "data/labels/", "data/objects/"):
        if p.startswith(folder):
            rest = p[len(folder):]
            if rest.startswith(pid + "/"):
                return folder + key + "/" + rest[len(pid) + 1:]
            if rest.startswith(pid + "_"):
                return folder + key + "_" + rest[len(pid) + 1:]
            return None
    if p.startswith(f"maps/{pid}/"):
        rest = p[len(f"maps/{pid}/"):]
        if rest == f"elevation/{pid}_height16.png":
            rest = f"elevation/{key}_height16.png"
        return f"maps/{key}/" + rest
    if p.startswith(f"maps/atlas/tiles/{pid}/"):
        return f"maps/atlas/tiles/{key}/" + p[len(f"maps/atlas/tiles/{pid}/"):]
    if p == f"maps/atlas/tile-manifest-{pid}.json":
        return None  # merged separately
    return None


def write_json(path, data, compact=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        if compact:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")


def relabel_data_file(path, key, map_name, pack_id):
    """Point a copied data file at its site map. The website checks a buildings file's mapId
    against the map it is showing, so a pack installed under another name (Chernarus as
    Custom Map 1) must say so, or its buildings are refused as being for another map."""
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    data = json.loads(text)
    if not isinstance(data, dict):
        return
    changed = False
    for field, value in (("mapId", key), ("mapName", map_name), ("map", map_name)):
        if field in data and data[field] != value:
            data.setdefault("sourceMapId", pack_id)
            data[field] = value
            changed = True
    if changed:
        write_json(path, data, compact=not text.lstrip().startswith("{\n"))


def place_names_json(labels, key, map_name, world, size):
    """Convert data/labels/<id>_labels.json to the Place names JSON format the website parses."""
    prio = {"major": 1, "minor": 2, "village": 3, "local": 4}
    places = []
    for lb in (labels or {}).get("labels", []):
        try:
            x, z = float(lb["x"]), float(lb["z"])
        except (KeyError, TypeError, ValueError):
            continue
        name = str(lb.get("name") or "").strip()
        if not name:
            continue
        tier = str(lb.get("tier") or "local").lower()
        places.append({"x": round(x, 2), "z": round(z, 2), "name": name,
                       "type": lb.get("type") or "", "tier": tier, "priority": prio.get(tier, 4)})
    return {
        "coordinateSystem": "DayZ world metres; X increases east; Z increases north; origin at southwest; "
                            "map extents are square",
        "maps": {key: {"name": map_name, "worldId": world, "size": size, "places": places}},
    }


# A pack's satellite tiles replace the current ones only when their JPEGs are at least this
# share of the current tiles' size at the same zoom. JPEG size follows detail closely: blurred
# imagery from a low-resolution source compresses to a fraction of sharp imagery's size.
SAT_KEEP_RATIO = 0.6


def _tile_zooms(names):
    """{zoom: [sizes]} from (zoom, size) pairs."""
    out = {}
    for z, size in names:
        out.setdefault(z, []).append(size)
    return out


def pack_sat_sizes(plan, key):
    pre = f"maps/atlas/tiles/{key}/sat/"
    pairs = []
    for _, dst, info in plan:
        if dst.startswith(pre) and dst.endswith(".jpg"):
            parts = dst[len(pre):].split("/")
            if len(parts) == 3 and parts[0].isdigit():
                pairs.append((int(parts[0]), info.file_size))
    return _tile_zooms(pairs)


def repo_sat_sizes(repo, key):
    base = os.path.join(repo, "maps", "atlas", "tiles", key, "sat")
    pairs = []
    if os.path.isdir(base):
        for z in os.listdir(base):
            if not z.isdigit():
                continue
            for root, _, files in os.walk(os.path.join(base, z)):
                for f in files:
                    if f.endswith(".jpg"):
                        pairs.append((int(z), os.path.getsize(os.path.join(root, f))))
    return _tile_zooms(pairs)


def sat_is_worse(new, old):
    """True when the pack's sat tiles carry clearly less detail than the repo's.

    Compares the mean tile size at the deepest zoom both have (at most 5, where every map
    has full coverage); returns (worse, zoom, new_mean, old_mean)."""
    common = sorted(set(new) & set(old))
    if not common:
        return False, None, 0, 0
    z = max(c for c in common if c <= 5) if any(c <= 5 for c in common) else common[0]
    n = sum(new[z]) / len(new[z])
    o = sum(old[z]) / len(old[z])
    return n < o * SAT_KEEP_RATIO, z, n, o


def sat_source(pack):
    """'screenshots' only when pack.json says the satellite layer is top-down in-game screenshots,
    not from the game's files, for private distribution (written by the Map Exporter's capture
    step); 'textures' when it is marked as game-texture (PAA) imagery; else 'unknown'."""
    sat = ((pack.get("provenance") or {}).get("satellite")) or {}
    if not isinstance(sat, dict) or not sat:
        return "unknown"
    if sat.get("method") == "Top-down in-game screenshots" and sat.get("notGameFiles") is True \
            and sat.get("distribution") == "private":
        return "screenshots"
    if sat.get("paaDerived") or "paa" in json.dumps(sat).lower() or "texture" in str(sat.get("method", "")).lower():
        return "textures"
    return "unknown"


def pack_private_sat(zf, sat_members, key, out_dir, version, provenance):
    """Pack sat tiles [(zip info, 'z/x/y')] into sat-v<version>-<n>.bin files plus an index
    {"z/x/y": [bin, offset, length]} in out_dir, the layout the map gateway serves."""
    os.makedirs(out_dir, exist_ok=True)
    index, n, off, out, max_z = {}, 0, 0, None, 0
    for info, zxy in sorted(sat_members, key=lambda t: [int(v) for v in t[1].split("/")]):
        data = zf.read(info)
        if out is None or (off and off + len(data) > PRIVATE_BIN):
            if out:
                out.close()
                n += 1
            out, off = open(os.path.join(out_dir, f"sat-v{version}-{n}.bin"), "wb"), 0
        out.write(data)
        index[zxy] = [n, off, len(data)]
        off += len(data)
        max_z = max(max_z, int(zxy.split("/")[0]))
    if out:
        out.close()
    with open(os.path.join(out_dir, f"sat-v{version}-index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, separators=(",", ":"))
    meta = {"key": key, "dataset": f"{key}.imagery.2d", "version": version, "bins": n + 1 if index else 0,
            "maxZoom": max_z, "tiles": len(index), "provenance": provenance}
    with open(os.path.join(out_dir, "imagery.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    return meta


def install(zip_paths, repo, key, map_name, dry_run=False, private_dir=None, version=None):
    if not KEY_RE.match(key):
        raise PackError(f"Map key '{key}' must be lower-case letters, digits, - or _.")
    repo = os.path.abspath(repo)
    if not os.path.isdir(os.path.join(repo, "data")) or not os.path.isdir(os.path.join(repo, "maps")):
        raise PackError(f"{repo} doesn't look like the Patch Atlas repo (no data/ and maps/ folders).")

    with open_zip(zip_paths) as zf:
        root, members = strip_common_root(safe_members(zf))
        by_name = dict(members)
        pack = json.loads(zf.read(by_name["pack.json"]).decode("utf-8-sig"))
        if pack.get("schema") != SCHEMA:
            raise PackError(f"pack.json schema is '{pack.get('schema')}', expected '{SCHEMA}'.")
        pid = str(pack.get("mapId") or "").strip()
        if not KEY_RE.match(pid):
            raise PackError(f"pack.json has an invalid mapId '{pid}'.")
        size = pack.get("worldSizeMetres")
        if not isinstance(size, (int, float)) or not (256 <= size <= 100000):
            raise PackError(f"pack.json has an invalid worldSizeMetres '{size}'.")
        map_name = map_name or pack.get("mapName") or pid

        # buildings keep the pack's world name (as the official maps do), unless another map
        # on the site already uses that file: then they're named by the site key instead
        bid = pid
        idx_path = os.path.join(repo, "data", "buildings", "index.json")
        idx = None
        if os.path.exists(idx_path):
            with open(idx_path, encoding="utf-8") as f:
                idx = json.load(f)
            for m in idx.get("maps", []):
                if m.get("file") == f"{pid}_buildings.json" and site_key(m.get("mapName")) != site_key(map_name):
                    bid = key
        plan = []
        skipped = []
        for rel, info in members:
            dst = rename_path(rel, pid, key)
            if dst and dst == f"data/buildings/{pid}_buildings.json":
                dst = f"data/buildings/{bid}_buildings.json"
            if dst and info.file_size > MAX_FILE:
                log(f"Skipped {rel}: {info.file_size / 1024 ** 2:.1f} MB is too big for GitHub (100 MB per file) "
                    "(the website doesn't need it)")
                skipped.append(dst)
                continue
            if dst:
                plan.append((rel, dst, info))
        # satellite tiles never go into the public repo (see the module notes)
        sat_pre = f"maps/atlas/tiles/{key}/sat/"
        sat_members = [(info, dst[len(sat_pre):-4]) for _, dst, info in plan
                       if dst.startswith(sat_pre) and dst.endswith(".jpg")
                       and re.match(r"^\d+/\d+/\d+$", dst[len(sat_pre):-4])]
        plan = [p for p in plan if not p[1].startswith(sat_pre)]
        sat_src = sat_source(pack)
        private_sat = None
        # the exporter's shot check (map_capture.py check): imagery that failed it is never published
        sat_qa = ((pack.get("provenance") or {}).get("satellite") or {}).get("qa") or {}
        if sat_members and sat_src == "screenshots":
            if sat_qa.get("status") == "flagged":
                log(f"Satellite: held back: the pack's shot check found {sat_qa.get('retake')} bad shot(s) and "
                    f"{sat_qa.get('missing')} missing. Retake them in the Map Exporter and build the pack again.")
                sat_src = "failed-check"
            elif sat_qa.get("status") == "accepted":
                log(f"Satellite: the shot check found {sat_qa.get('retake')} bad shot(s); the pack was built "
                    "with them accepted (--accept-sat-qa)")
            elif sat_qa.get("status") != "passed":
                log("Satellite: WARNING this pack was built before the shot check existed, so its shots "
                    "were not checked")
        if sat_members and sat_src == "screenshots" and private_dir and not dry_run:
            import time
            private_sat = pack_private_sat(zf, sat_members, key, private_dir, version or int(time.time()),
                                           (pack.get("provenance") or {}).get("satellite"))
            log(f"Satellite: {private_sat['tiles']} screenshot tiles packed for the private map gateway "
                f"({private_sat['bins']} files, zoom 0-{private_sat['maxZoom']}); none go into the repo")
        elif sat_members and sat_src == "screenshots":
            log(f"Satellite: {len(sat_members)} screenshot tiles found; no --private-imagery folder, "
                "so they were left out")
        elif sat_members and sat_src == "failed-check":
            pass
        elif sat_members:
            log(f"Satellite: left out {len(sat_members)} tiles: the pack doesn't show they are top-down "
                f"in-game screenshots (source: {sat_src}), and game-texture imagery may not be used")
        if not any(d.startswith("data/buildings/") for _, d, _ in plan) and \
                not any(d.startswith(f"maps/{key}/elevation/") for _, d, _ in plan):
            raise PackError("The pack has neither buildings nor terrain, so there is nothing to install.")
        # keep the map's current satellite imagery when the pack's is clearly blurrier
        # (e.g. an official map re-exported from the game's low-resolution textures)
        man_path = os.path.join(repo, "maps", "atlas", "tile-manifest.json")
        cur_entry = {}
        if os.path.exists(man_path):
            with open(man_path, encoding="utf-8") as f:
                cur_entry = (json.load(f).get("maps") or {}).get(key) or {}
        cur_sat = (cur_entry.get("layers") or {}).get("sat") or {}
        keep_sat = False
        new_sat = pack_sat_sizes(plan, key)
        if new_sat and cur_sat and not cur_sat.get("standIn"):
            worse, z, n, o = sat_is_worse(new_sat, repo_sat_sizes(repo, key))
            if worse:
                keep_sat = True
                log(f"Kept the map's current satellite tiles: the pack's are blurrier "
                    f"(zoom {z}: {n / 1024:.1f} KB per tile against {o / 1024:.1f} KB now)")
                plan = [p for p in plan if not p[1].startswith(f"maps/atlas/tiles/{key}/sat/")]
        tile_pre = f"maps/atlas/tiles/{key}/"
        pack_layers = {d[len(tile_pre):].split("/")[0] for _, d, _ in plan
                       if d.startswith(tile_pre) and "/" in d[len(tile_pre):]}
        log(f"Pack '{pack.get('mapName')}' ({pid}), {size} m, root '{root or '/'}': "
            f"{len(plan)} files -> key '{key}' ({map_name})")

        if not dry_run:
            # a re-install replaces the map's old folders, so no stale tiles stay behind
            for d in (f"maps/{key}/elevation", f"data/trees/{key}"):
                full = os.path.join(repo, d)
                if any(dst.startswith(d + "/") for _, dst, _ in plan) and os.path.isdir(full):
                    shutil.rmtree(full)
            # each tile layer the pack carries replaces that layer's folder; layers the pack
            # doesn't carry (an official map's paper or label tiles) stay as they are
            for layer in sorted(pack_layers):
                full = os.path.join(repo, "maps", "atlas", "tiles", key, layer)
                if os.path.isdir(full):
                    shutil.rmtree(full)
            for rel, dst, info in plan:
                full = os.path.join(repo, *dst.split("/"))
                os.makedirs(os.path.dirname(full), exist_ok=True)
                if dst == f"data/roads/edits/{key}.json" and road_edits and os.path.exists(full):
                    # the map's own hand edits stay; the pack's are added to them
                    extra = json.loads(zf.read(info).decode("utf-8-sig"))
                    road_edits.save(full, road_edits.merge(road_edits.load(full, key), extra))
                    continue
                with zf.open(info) as src, open(full, "wb") as out:
                    shutil.copyfileobj(src, out)

        labels = None
        lab_rel = f"data/labels/{pid}_labels.json"
        if lab_rel in by_name:
            labels = json.loads(zf.read(by_name[lab_rel]).decode("utf-8-sig"))

        manifest_entry = None
        man_rel = f"maps/atlas/tile-manifest-{pid}.json"
        if man_rel in by_name:
            m = json.loads(zf.read(by_name[man_rel]).decode("utf-8-sig"))
            entry = (m.get("maps") or m).get(pid) if isinstance(m, dict) else None
            if entry:
                entry = json.loads(json.dumps(entry).replace(f"tiles/{pid}/", f"tiles/{key}/"))
                entry["name"] = map_name
                lay = entry.get("layers") or {}
                if sat_members:
                    lay.pop("sat", None)  # the pack's own sat layer never goes into the public manifest
                if keep_sat:
                    lay["sat"] = cur_sat
                # layers the pack doesn't carry keep their current entry (their tiles stay too)
                for name, layer in (cur_entry.get("layers") or {}).items():
                    if name not in lay and name not in pack_layers and \
                            os.path.isdir(os.path.join(repo, "maps", "atlas", "tiles", key, name)):
                        lay[name] = layer
                entry["layers"] = lay
                if private_sat:
                    lay["privateSat"] = {"dataset": private_sat["dataset"], "maxZoom": private_sat["maxZoom"],
                                         "version": private_sat["version"], "tileSize": 256,
                                         "tileTemplate": f"tiles/{key}/sat/{{z}}/{{x}}/{{y}}.jpg",
                                         "gateway": GATEWAY_ASSETS}
                if keep_sat:
                    pass
                elif lay.get("sat") and not lay["sat"].get("standIn") and not os.path.isdir(
                        os.path.join(repo, "maps", "atlas", "tiles", key, "sat")):
                    lay.pop("sat")
                if (private_sat or "sat" not in lay) and "topo" in lay:
                    # no satellite imagery in this pack: the relief base stands in for it, so every
                    # map view (2D, 3D, public map) shows a base map instead of empty satellite tiles
                    lay["sat"] = dict(lay["topo"], standIn="topo")
                manifest_entry = entry

    files = pack.get("files") or {}
    counts = pack.get("counts") or {}
    terrain = pack.get("terrain") or {}
    has_bld = f"data/buildings/{bid}_buildings.json" in {d for _, d, _ in plan}
    has_ter = any(d.startswith(f"maps/{key}/elevation/terrain/") for _, d, _ in plan)
    has_hs = any(d.startswith(f"maps/{key}/elevation/hillshade/") for _, d, _ in plan)
    has_roads = f"data/roads/{key}_smooth.json" in {d for _, d, _ in plan}

    if not dry_run:
        for _, dst, _ in plan:
            if dst in (f"data/buildings/{bid}_buildings.json", f"data/labels/{key}_labels.json",
                       f"data/roads/{key}_smooth.json", f"data/roads/{key}_footpaths_smooth.json",
                       f"data/roads/{key}_bridges.json"):
                relabel_data_file(os.path.join(repo, *dst.split("/")), key, map_name, pid)
        edits_path = os.path.join(repo, "data", "roads", "edits", f"{key}.json")
        if has_roads and os.path.exists(edits_path):
            if road_edits is None:
                log("WARNING: the map has hand road edits but road_edits.py is missing, so they were not applied")
            else:
                road_edits.apply_to_files(road_edits.load(edits_path, key),
                                          os.path.join(repo, "data", "roads", f"{key}_smooth.json"),
                                          os.path.join(repo, "data", "roads", f"{key}_footpaths_smooth.json"), log)
        # bridges: packs from before bridges.py carry none, so make them from the objects dump
        dsts = {d for _, d, _ in plan}
        obj_dump = os.path.join(repo, "data", "objects", f"{key}_objects.json.gz")
        if (f"data/roads/{key}_bridges.json" not in dsts and f"data/objects/{key}_objects.json.gz" in dsts
                and bridges is not None and os.path.exists(obj_dump)):
            try:
                objs, _ = bridges.objects_from_dump(obj_dump)
                paths = classes = None
                rp = os.path.join(repo, "data", "roads", f"{key}_smooth.json")
                if os.path.exists(rp):
                    with open(rp, encoding="utf-8") as f:
                        rd = json.load(f)
                    paths, classes = rd.get("paths"), rd.get("pathClasses")
                doc, n = bridges.build_bridges(objs, paths, key, size, classes)
                with open(os.path.join(repo, "data", "roads", f"{key}_bridges.json"), "w", encoding="utf-8") as f:
                    json.dump(doc, f, separators=(",", ":"))
                log(f"Bridges: {n} bridge pieces -> {len(doc['bridges'])} bridges")
            except Exception as e:  # never fail an install over bridges
                log(f"WARNING: couldn't make the bridges file: {e}")
        if has_bld and idx is not None:
            keep = []
            for m in idx.get("maps", []):
                same = site_key(m.get("mapName")) == site_key(map_name) or m.get("file") == f"{bid}_buildings.json"
                if same and m.get("file") != f"{bid}_buildings.json":
                    log(f"index.json: {map_name} now uses {bid}_buildings.json instead of {m.get('file')}")
                if not same:
                    keep.append(m)
            keep.append({"mapId": key, "mapName": map_name, "worldSizeMetres": size,
                         "count": counts.get("buildings", 0), "file": f"{bid}_buildings.json"})
            idx["maps"] = keep
            write_json(idx_path, idx, compact=False)
        if manifest_entry:
            man_path = os.path.join(repo, "maps", "atlas", "tile-manifest.json")
            with open(man_path, encoding="utf-8") as f:
                man = json.load(f)
            man.setdefault("maps", {})[key] = manifest_entry
            write_json(man_path, man, compact=False)

    result = {
        "ok": True,
        "packMapId": pid,
        "packMapName": pack.get("mapName"),
        "key": key,
        "mapName": map_name,
        "world": pack.get("world"),
        "worldSizeMetres": size,
        "minHeight": terrain.get("minHeight"),
        "maxHeight": terrain.get("maxHeight"),
        "terrainMaxZoom": terrain.get("maxzoom"),
        "counts": counts,
        "paths": {
            "buildings": f"data/buildings/{bid}_buildings.json" if has_bld else "",
            "roads": f"data/roads/{key}_smooth.json" if has_roads else "",
            "footpaths": f"data/roads/{key}_footpaths_smooth.json" if files.get("footpaths") else "",
            "terrainTemplate": f"maps/{key}/elevation/terrain/{{z}}/{{x}}/{{y}}.png" if has_ter else "",
            "hillshadeTemplate": f"maps/{key}/elevation/hillshade/{{z}}/{{x}}/{{y}}.png" if has_hs else "",
            "tileSettings": f"maps/{key}/elevation/tile-settings.json" if has_ter else "",
            "tiles": f"maps/atlas/tiles/{key}/" if manifest_entry else "",
        },
        "placeNames": place_names_json(labels, key, map_name, pack.get("world"), size) if labels else None,
        "privateSat": private_sat and {k: private_sat[k] for k in ("dataset", "version", "maxZoom", "tiles", "bins")},
        "satSource": sat_src,
        "files": len(plan),
        "skipped": skipped,
    }
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zip", nargs="+", help="the pack zip, or its parts in order")
    ap.add_argument("--key", help="the website's key for the map (default: from --map-name, else the pack's mapId)")
    ap.add_argument("--map-name", help="display name of the map on the website (default: the pack's mapName)")
    ap.add_argument("--repo", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    ap.add_argument("--result", help="write the summary JSON here")
    ap.add_argument("--dry-run", action="store_true", help="check the pack and list what would change")
    ap.add_argument("--private-imagery", help="pack screenshot satellite tiles into this folder for the map gateway")
    ap.add_argument("--imagery-version", type=int, help="version number for the private imagery (default: now)")
    a = ap.parse_args()
    try:
        key = a.key or site_key(a.map_name)
        if not key:
            with open_zip(a.zip) as zf:
                _, members = strip_common_root(safe_members(zf))
                key = json.loads(zf.read(dict(members)["pack.json"]))["mapId"]
        res = install(a.zip, a.repo, key.lower(), a.map_name, a.dry_run, a.private_imagery, a.imagery_version)
    except (PackError, zipfile.BadZipFile, json.JSONDecodeError, OSError) as e:
        res = {"ok": False, "error": str(e) if not isinstance(e, zipfile.BadZipFile) else
               "The file isn't a valid zip (or a part is missing)."}
        log("ERROR: " + res["error"])
    if a.result:
        write_json(os.path.abspath(a.result), res, compact=False)
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
