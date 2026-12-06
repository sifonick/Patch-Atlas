"""Make the list of objects for Patch Atlas Studio to photograph.

Run from the repo root:
    python tools/object-search/studio/make_capture_list.py            # everything not yet captured
    python tools/object-search/studio/make_capture_list.py --limit 25 # a short test
    python tools/object-search/studio/make_capture_list.py --only Rocks,Plants

Writes:
  %LOCALAPPDATA%\\DayZ\\pa_studio_list.txt     the list the studio mission reads (id|class or p3d)
  tools/object-search/studio/capture_plan.json which picture belongs to which catalogue images
"""
import argparse
from collections import deque
import json
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pc_share import describe, is_mine, read_share  # noqa: E402

sys.path.insert(0, os.path.dirname(HERE))
import decal_rules  # noqa: E402
SEARCH = os.path.dirname(HERE)
OUT_DIR = "assets/model-images-studio"
DEFAULT_CATS = "Structures,Plants,Rocks,Vehicles"
# --only all: every category, so nothing is left without a studio picture
ALL_CATS = ["Structures", "Plants", "Rocks", "Vehicles", "Animals", "Characters", "Weapons", "Gear",
            "Effects & data", "Compositions", "Water"]


def profile_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "DayZ")


def out_name(spawn, category):
    base = spawn.replace("\\", "/").rsplit("/", 1)[-1]
    base = re.sub(r"\.p3d$", "", base, flags=re.I)
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", base).lower()
    return f"{OUT_DIR}/{category.lower().replace(' & ', '_')}/{base}.jpg"


def old_model_failure(r):
    return (r.get("spawn_failed") and r.get("spawn", "").lower().endswith(".p3d")
            and not r.get("classFallbackChecked"))


def studio_angles(file):
    """The two filenames written by the standard studio mission."""
    stem, ext = os.path.splitext(file)
    return file, f"{stem}_2{ext}"


def capture_history():
    blank_views = {}
    failures = {}
    path = os.path.join(HERE, "studio_captures.jsonl")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as log:
            for line in log:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                key = record.get("spawn", "").lower()
                if old_model_failure(record):
                    continue
                if record.get("spawn_failed"):
                    failures[key] = failures.get(key, 0) + 1
                    continue
                if record.get("file") or record.get("empty"):
                    failures.pop(key, None)
                # A decal is a different capture mode, handled by decals_taken().
                # In normal mode a successful view clears only that view's blank.
                if record.get("decal"):
                    continue
                view = record.get("view", 0)
                if record.get("file"):
                    if key in blank_views:
                        blank_views[key].discard(view)
                elif record.get("empty") and record.get("sens", 0) >= 2:
                    blank_views.setdefault(key, set()).add(view)
    return blank_views, failures


def normal_capture_queue(entries, retry_failed=False, report=False):
    """Return objects still eligible for the ordinary missing-photo queue."""
    blank_views, failures = capture_history()
    entries = [e for e in entries
               if not any(os.path.isfile(p) for p in studio_angles(e["file"]))
               and not {0, 1}.issubset(blank_views.get(e["spawn"].lower(), ()))]
    if not retry_failed:
        before = len(entries)
        entries = [e for e in entries if failures.get(e["spawn"].lower(), 0) < 2]
        if report and before != len(entries):
            print(f"Skipped {before - len(entries)} objects after two failed spawn attempts.")
    # Give fresh objects a turn before retrying failures.
    return sorted(entries, key=lambda e: failures.get(e["spawn"].lower(), 0))


def crashed_spawns(profile):
    path = os.path.join(profile, "pa_studio_crashed.txt")
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8", errors="replace") as log:
        return {line.strip().lower() for line in log if line.strip()}


WEARABLES = {"tops", "headgear", "pants", "shoes", "backpacks", "vests",
             "gloves", "glasses", "masks", "belts"}


def nested_model_paths():
    path = os.path.join(HERE, "nested_model_paths.txt")
    with open(path, encoding="utf-8") as fh:
        return {line.strip().lower() for line in fh if line.strip() and not line.startswith("#")}


def full_model_path(model, nested=()):
    """Use only complete DayZ asset paths; never guess from a class or filename."""
    parts = (model or "").replace(chr(92), "/").lstrip("/").split("/")
    if (len(parts) < 3 or parts[0].lower() != "dz"
            or not parts[-1].lower().endswith(".p3d")
            or any(part in ("", ".", "..") or "|" in part for part in parts)):
        return None
    if "/".join(parts).lower() in nested:
        parts.insert(-1, parts[-1][:-4])
    return chr(92).join(["dz", *parts[1:]])


STUDIO_FOCUS_ORDER = ("Cars & trucks", "Boats", "Bikes", "Props & furniture", "Other vehicles")


def studio_focus_group(it):
    category, sub = it.get("category"), it.get("sub")
    if category == "Vehicles":
        return sub if sub in STUDIO_FOCUS_ORDER[:3] else "Other vehicles"
    if category == "Structures" and sub == "Props & furniture":
        return sub
    return None


WEAR_FOCUS_ORDER = ("Backpacks", "Gloves")
# Match legacy Finder labels to exact vanilla CfgVehicles names listed in Bohemia's
# DayZ Central Economy. Do not guess colour or class for unclear labels.
# https://github.com/BohemiaInteractive/DayZ-Central-Economy/blob/master/dayzOffline.chernarusplus/db/types.xml
WEAR_CLASSES = {
    "alice_bag_black": "AliceBag_Black",
    "alice_bag_camo": "AliceBag_Camo",
    "alice_bag_green": "AliceBag_Green",
    "army_pouch_beige": "ArmyPouch_Beige",
    "army_pouch_black": "ArmyPouch_Black",
    "army_pouch_camo": "ArmyPouch_Camo",
    "army_pouch_green": "ArmyPouch_Green",
    "assault_bag_black": "AssaultBag_Black",
    "assault_bag_green": "AssaultBag_Green",
    "assault_bag_ttsko": "AssaultBag_Ttsko",
    "assault_bag_winter": "AssaultBag_Winter",
    "burlap_backpack": "ImprovisedBag",
    "burlap_courier_bag": "CourierBag",
    "canvas_bag_medical": "CanvasBag_Medical",
    "canvas_bag_olive": "CanvasBag_Olive",
    "combat_backpack": "TortillaBag",
    "combat_backpack_winter": "TortillaBag_Winter",
    "coyote_brown": "CoyoteBag_Brown",
    "coyote_green": "CoyoteBag_Green",
    "coyote_winter": "CoyoteBag_Winter",
    "drysack_bag_green": "DrysackBag_Green",
    "drysack_bag_green 2": "DrysackBag_Green",
    "drysack_bag_orange": "DrysackBag_Orange",
    "drysack_bag_yellow": "DrysackBag_Yellow",
    "duffel_bag_green": "DuffelBagSmall_Green",
    "fur_backpack": "FurImprovisedBag",
    "fur_courier_bag": "FurCourierBag",
    "hiking_backpack_blue": "TaloonBag_Blue",
    "hiking_backpack_green": "TaloonBag_Green",
    "hiking_backpack_orange": "TaloonBag_Orange",
    "hiking_backpack_violet": "TaloonBag_Violet",
    "hunting_bag": "HuntingBag",
    "hunting_bag_hannah": "HuntingBag_Hannah",
    "leather_gloves_beige": "LeatherGloves_Beige",
    "leather_gloves_black": "LeatherGloves_Black",
    "leather_gloves_brown": "LeatherGloves_Brown",
    "leather_gloves_natural": "LeatherGloves_Natural",
    "mountain_bag_blue": "MountainBag_Blue",
    "mountain_bag_green": "MountainBag_Green",
    "mountain_bag_orange": "MountainBag_Orange",
    "mountain_bag_red": "MountainBag_Red",
    "nbc_gloves_gray": "NBCGlovesGray",
    "nbc_gloves_yellow": "NBCGlovesYellow",
    "omno_gloves_brown": "OMNOGloves_Brown",
    "omno_gloves_gray": "OMNOGloves_Gray",
    "padded_gloves_beige": "PaddedGloves_Beige",
    "padded_gloves_brown": "PaddedGloves_Brown",
    "padded_gloves_threat": "PaddedGloves_Threat",
    "school_backpack_blue": "ChildBag_Blue",
    "school_backpack_green": "ChildBag_Green",
    "school_backpack_red": "ChildBag_Red",
    "ski_gloves_90s": "SkiGloves_90s",
    "ski_gloves_blue": "SkiGloves_Blue",
    "ski_gloves_red": "SkiGloves_Red",
    "sling_bag_black": "Slingbag_Black",
    "sling_bag_brown": "Slingbag_Brown",
    "sling_bag_grey": "Slingbag_Gray",
    "surgical_gloves_blue": "SurgicalGloves_Blue",
    "surgical_gloves_green": "SurgicalGloves_Green",
    "surgical_gloves_light_blue": "SurgicalGloves_LightBlue",
    "surgical_gloves_white": "SurgicalGloves_White",
    "tactical_gloves_beige": "TacticalGloves_Beige",
    "tactical_gloves_black": "TacticalGloves_Black",
    "tactical_gloves_green": "TacticalGloves_Green",
    "utility_buttpack": "SmershBag",
    "wool_gloves_black": "WoolGloves_Black",
    "wool_gloves_christmas_blue": "WoolGloves_ChristmasBlue",
    "wool_gloves_christmas_red": "WoolGloves_ChristmasRed",
    "wool_gloves_fingerless_black": "WoolGlovesFingerless_Black",
    "wool_gloves_fingerless_christmas_blue": "WoolGlovesFingerless_ChristmasBlue",
    "wool_gloves_fingerless_christmas_red": "WoolGlovesFingerless_ChristmasRed",
    "wool_gloves_fingerless_green": "WoolGlovesFingerless_Green",
    "wool_gloves_fingerless_tan": "WoolGlovesFingerless_Tan",
    "wool_gloves_fingerless_white": "WoolGlovesFingerless_White",
    "wool_gloves_green": "WoolGloves_Green",
    "wool_gloves_tan": "WoolGloves_Tan",
    "wool_gloves_white": "WoolGloves_White",
    "working_gloves_beige": "WorkingGloves_Beige",
    "working_gloves_black": "WorkingGloves_Black",
    "working_gloves_brown": "WorkingGloves_Brown",
    "working_gloves_yellow": "WorkingGloves_Yellow",
}


def wear_focus_group(it):
    sub = it.get("sub")
    if it.get("category") == "Characters" and sub in WEAR_FOCUS_ORDER and it["name"] != "bare_hands":
        return sub
    return None


def interleave_studio_focus(entries, order=STUDIO_FOCUS_ORDER):
    # The small trial must include different kinds, not just the first alphabetical vehicles.
    groups = {group: deque() for group in order}
    for entry in entries:
        groups[entry["studio_focus_group"]].append(entry)
    result = []
    while any(groups.values()):
        for group in groups.values():
            if group:
                result.append(group.popleft())
    return result


def studio_backfill(entries, focus=False, order=STUDIO_FOCUS_ORDER):
    """Retry missing Finder photos, using full model paths for failed classes."""
    tried, failed, covered_imgs = set(), set(), set()
    history = os.path.join(HERE, "studio_captures.jsonl")
    if os.path.isfile(history):
        with open(history, encoding="utf-8", errors="replace") as log:
            for line in log:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                key = (r.get("spawn") or "").lower()
                if r.get("spawn_failed"):
                    failed.add(key)
                elif r.get("file") or r.get("empty"):
                    failed.discard(key)
                if r.get("file") and os.path.isfile(r["file"]):
                    covered_imgs.update(r.get("imgs", []))
                if r.get("studioBackfill") and (not focus or r.get("studioFocus")) and (
                        r.get("empty") or (r.get("spawn_failed") and r.get("fullModelPath"))):
                    tried.add(key)

    selected, seen_files = [], set()
    for entry in entries:
        key = entry["spawn"].lower()
        file = entry["file"]
        output = os.path.normcase(os.path.normpath(file))
        if (key in tried or output in seen_files
                or any(os.path.isfile(path) for path in studio_angles(file))
                or all(img in covered_imgs for img in entry["imgs"])):
            continue
        path = entry.get("model_path")
        if key in failed or key.endswith(".p3d") or entry.get("corrected_path"):
            if not path:
                continue
            entry["target"] = path
            if not key.endswith(".p3d"):
                entry["fallback"] = entry["spawn"]
        entry["studio_backfill"] = True
        seen_files.add(output)
        selected.append(entry)
    # Try formerly unspawnable objects first now that we can use their full paths.
    selected.sort(key=lambda e: e["spawn"].lower() not in failed)
    if focus and order == WEAR_FOCUS_ORDER:
        # Test real class spawns before the legacy raw-only rows.
        selected.sort(key=lambda e: e["spawn"].lower().endswith(".p3d"))
    return interleave_studio_focus(selected, order) if focus else selected


def recovered_spawns():
    path = os.path.join(HERE, "studio_captures.jsonl")
    tried = set()
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as log:
            for line in log:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if record.get("recovery") and record.get("spawn") and not old_model_failure(record):
                    tried.add(record["spawn"].lower())
    return tried



def is_decal(it):
    """Road markings, damage, stains, graffiti and the like (flat pieces seen from one side),
    plus anything listed in use_decal_mode.txt or marked "decal" on the Object Finder."""
    if decal_rules.listed(it):
        return True
    where = " ".join(str(it.get(k) or "") for k in ("class", "model", "name")).lower()
    # sign plates (sign_decal_gov1, _pubcz1, _postoffice...) are solid signs: they look best
    # photographed the normal way, at an angle on the plain background. Only the painted ones
    # (the afs_ numbers and the klen_ lettering) need the wall.
    if "sign_decal_" in where and not re.search(r"sign_decal_(afs|klen)", where):
        return False
    # "nolc" = no land contact: still decals (they go on any surface), so included too
    return "decal" in where or "graffiti" in where


def decals_taken(since=0):
    """Objects already photographed (or found blank) in decal mode; only those logged after
    byte `since` of the log when retaking every decal (so a restart doesn't start over)."""
    done, blanks = set(), {}
    path = os.path.join(HERE, "studio_captures.jsonl")
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as log:
            log.seek(since)
            if since:
                log.readline()          # we may have landed mid-line
            for line in log:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                key = r.get("spawn", "").lower()
                if r.get("decal") and r.get("file"):
                    done.add(key)
                elif r.get("decal") and r.get("empty"):
                    blanks[key] = blanks.get(key, 0) + 1
                    if since or blanks[key] >= 2:   # one blank result could be a slow PC: try again
                        done.add(key)
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=DEFAULT_CATS, help=f"categories (default {DEFAULT_CATS}; add Water if wanted)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--shuffle", action="store_true", help="random order (good for a test)")
    ap.add_argument("--redo", action="store_true", help="include objects that already have a studio picture")
    ap.add_argument("--profile", default=profile_dir(), help="DayZ profile folder (default %%LOCALAPPDATA%%\\DayZ)")
    ap.add_argument("--retry-failed", action="store_true", help="also include missing objects that failed to spawn twice")
    ap.add_argument("--decals", action="store_true",
                    help="decals only, each turned to face the camera (retakes the edge-on ones)")
    ap.add_argument("--test", action="store_true",
                    help="with --decals: a few decals into assets/model-images-studio/_decal_test, logged separately")
    ap.add_argument("--one-pc", action="store_true", help="this PC does everything, even with two PCs set up")
    ap.add_argument("--decals-since", type=int, default=-1,
                    help="with --decals: retake every decal, skipping only those done after this byte of the log")
    ap.add_argument("--redo-since", type=int, default=-1,
                    help="with --redo: skip only the objects photographed after this byte of the log (so a restart carries on)")
    ap.add_argument("--missing-set", choices=("buildings", "loot", "studio"),
                    help="recover missing photos for buildings, loot, or all untagged Finder entries")
    ap.add_argument("--vehicles-props", action="store_true",
                    help="with --missing-set studio, prioritise vehicles and furniture/props")
    ap.add_argument("--bags-gloves", action="store_true", help="focus Studio backfill on backpacks and gloves")
    args = ap.parse_args()
    if args.bags_gloves and args.vehicles_props:
        ap.error("choose only one Studio focus")
    if (args.vehicles_props or args.bags_gloves) and (args.missing_set != "studio" or args.decals):
        ap.error("Studio focus requires --missing-set studio without --decals")
    focus_group = wear_focus_group if args.bags_gloves else studio_focus_group if args.vehicles_props else None
    focus_order = WEAR_FOCUS_ORDER if args.bags_gloves else STUDIO_FOCUS_ORDER

    with open(os.path.join(SEARCH, "catalogue.json"), encoding="utf-8") as fh:
        items = json.load(fh)["items"]
    cats = {c.strip() for c in args.only.split(",") if c.strip()}
    if args.only.strip().lower() == "all":
        cats = set(ALL_CATS)
    nested = nested_model_paths() if args.missing_set == "studio" else ()
    plan = {}
    skipped_proxy = 0
    for it in items:
        if args.decals:
            if not is_decal(it):
                continue
        elif args.missing_set == "studio":
            # The Finder badge comes from the catalogue; don't retake admin-hidden photos.
            if (it.get("studioImg") or not full_model_path(it.get("model"))
                    or (focus_group and not focus_group(it))):
                continue
        elif args.missing_set == "loot":
            parts = it["img"].lower().split("/")
            wearable = it["category"] == "Characters" and len(parts) > 3 and parts[3] in WEARABLES
            if it["category"] not in ("Gear", "Weapons") and not wearable:
                continue
        elif args.missing_set == "buildings":
            if it["category"] != "Structures":
                continue
        elif it["category"] not in cats:
            continue
        where = " ".join(str(it.get(k) or "") for k in ("class", "model", "img", "name")).lower()
        # proxies are pieces of other models, not objects of their own - unless Patch Atlas made
        # them placeable (a PA_ class), like the grass layers on the military hill bunkers
        if "proxy" in where and not (it.get("class") or "").startswith("PA_"):
            skipped_proxy += 1  # proxies are pieces of other models, not objects of their own
            continue
        wear_class = WEAR_CLASSES.get(it["name"].lower()) if args.bags_gloves and not it.get("class") else None
        if wear_class:
            spawn = wear_class
        elif it.get("class") and not (it["class"].startswith("PA_") and it.get("model")):
            spawn = it["class"]
        elif it.get("model"):
            # PA_ classes only name a model: place the model itself, which is safer (no game logic)
            spawn = it["model"].replace("/", "\\")
            spawn = "DZ" + spawn[2:] if spawn.lower().startswith("dz\\") else spawn
        else:
            continue
        key = spawn.lower()
        if key not in plan:
            category = "Vehicles" if "wreck" in where else it["category"]
            # Use the original Finder stem for known class aliases, not a filename
            # belonging to a different (already photographed) catalogue row.
            file_stem = os.path.splitext(os.path.basename(it["img"]))[0] if wear_class else it.get("class") or spawn
            plan[key] = {"spawn": spawn, "file": out_name(file_stem, category), "imgs": []}
        if args.missing_set == "studio":
            if focus_group:
                plan[key].setdefault("studio_focus_group", focus_group(it))
            model = it.get("model")
            path = full_model_path(model, nested)
            if path != full_model_path(model):
                plan[key]["model_path"] = path
                plan[key]["corrected_path"] = True
            else:
                plan[key].setdefault("model_path", path)
        plan[key]["imgs"].append(it["img"])
        if it.get("size") and "size" not in plan[key]:
            plan[key]["size"] = it["size"]      # true model size: tells decal mode which way the face points
        if spawn.lower().endswith(".p3d") and it.get("class"):
            plan[key].setdefault("fallback", it["class"])

    entries = list(plan.values())
    decal_done = decals_taken(args.decals_since) if args.decals and args.decals_since >= 0 else decals_taken()
    if args.decals:
        # retake every decal not yet photographed in decal mode, even if it has an (edge-on) picture
        _, failures = capture_history()
        entries = [e for e in entries if e["spawn"].lower() not in decal_done
                   and failures.get(e["spawn"].lower(), 0) < 2]
        for e in entries:
            e["decal"] = True
            size = e.get("size")
            if size and len(size) == 3:
                # the thin side is the face; ground decals (thin upwards) are photographed lying
                # flat on a slab, upright ones on a wall
                e["axis"] = min(range(3), key=lambda i: size[i])
        if args.test:
            # a trial run: pictures go to a test folder (ignored by everything else) and a
            # separate log, so nothing on the website changes
            n = args.limit or 6                     # a spread across the list: flat, upright, signs...
            entries = entries[:: max(1, len(entries) // n)][:n]
            for e in entries:
                e["file"] = e["file"].replace("assets/model-images-studio/", "assets/model-images-studio/_decal_test/", 1)
    elif args.missing_set != "studio":
        entries = [e for e in entries if e["spawn"].lower() not in decal_done]
    if args.missing_set == "studio":
        entries = studio_backfill(entries, focus=bool(focus_group), order=focus_order)
    elif args.missing_set:
        tried = recovered_spawns()
        captured_imgs = set()
        history = os.path.join(HERE, "studio_captures.jsonl")
        if os.path.isfile(history):
            with open(history, encoding="utf-8") as log:
                for line in log:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if record.get("file") and os.path.isfile(record["file"]):
                        captured_imgs.update(record.get("imgs", []))
        seen_files = set()
        missing = []
        for entry in entries:
            file = entry["file"]
            angles = studio_angles(file)
            if entry["spawn"].lower() in tried or any(os.path.isfile(p) for p in angles):
                continue
            key = os.path.normcase(os.path.normpath(file))
            if key in seen_files or captured_imgs.intersection(entry["imgs"]):
                continue
            entry["recovery"] = True
            seen_files.add(key)
            missing.append(entry)
        entries = missing
    elif args.redo and args.redo_since >= 0 and not args.decals:
        # photographing everything in the selection again: skip what this run has done already
        done = set()
        history = os.path.join(HERE, "studio_captures.jsonl")
        if os.path.isfile(history):
            with open(history, encoding="utf-8", errors="replace") as log:
                log.seek(args.redo_since)
                if args.redo_since:
                    log.readline()
                for line in log:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if record.get("file") or record.get("empty") or record.get("spawn_failed"):
                        done.add(record.get("spawn", "").lower())
        entries = [e for e in entries if e["spawn"].lower() not in done]
    elif not args.redo and not args.decals:
        entries = normal_capture_queue(entries, args.retry_failed, report=True)
    # more than one PC? keep only this PC's share, so no object is photographed twice
    share = read_share()
    if share[1] > 1 and not args.test and not args.one_pc:   # a trial tests the same decals on every PC
        before = len(entries)
        entries = [e for e in entries if is_mine(e["spawn"], share)]
        print(f"{describe(share)[:1].upper() + describe(share)[1:]}: {len(entries)} of the {before} objects left are this PC's; "
              + ("the other PC does the rest." if share[1] == 2 else "the other PCs do the rest."))
    # objects that crashed the game before (the studio notes them in pa_studio_crashed.txt)
    crashed = crashed_spawns(args.profile)
    if crashed:
        before = len(entries)
        entries = [e for e in entries if e["spawn"].lower() not in crashed
                   and e.get("target", e["spawn"]).lower() not in crashed]
        if before != len(entries):
            print(f"Skipped {before - len(entries)} objects that crashed the game before.")
    if args.shuffle:
        random.Random(7).shuffle(entries)
    if args.limit:
        entries = entries[: args.limit]
    for n, e in enumerate(entries):
        e["id"] = str(n)

    if not os.path.isdir(args.profile):
        sys.exit(f"DayZ profile folder not found: {args.profile}\nStart DayZ once, or pass --profile.")
    with open(os.path.join(args.profile, "pa_studio_list.txt"), "w", encoding="utf-8", newline="\r\n") as fh:
        for e in entries:
            alt = "|" + e["fallback"] if e.get("fallback") else ""
            axis = f"{'' if alt else '|'}|{e['axis']}" if "axis" in e else ""
            fh.write(f"{e['id']}|{e.get('target', e['spawn'])}{alt}{axis}\n")
    # tells the studio mission to turn each object to face the camera (decal mode) or not
    mode_path = os.path.join(args.profile, "pa_studio_mode.txt")
    if args.decals:
        with open(mode_path, "w", encoding="utf-8") as fh:
            fh.write("decal\n")
    elif os.path.exists(mode_path):
        os.remove(mode_path)
    with open(os.path.join(HERE, "capture_plan.json"), "w", encoding="utf-8") as fh:
        json.dump({e["id"]: e for e in entries}, fh, indent=1)
    if skipped_proxy:
        print(f"Skipped {skipped_proxy} proxy parts.")
    print(f"{len(entries)} objects to photograph -> {os.path.join(args.profile, 'pa_studio_list.txt')}")


if __name__ == "__main__":
    main()

# Patch Atlas class fallback v1
