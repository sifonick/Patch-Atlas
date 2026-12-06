"""Report Studio coverage by Finder entry, without running DayZ or modifying photos."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path, PurePosixPath

from make_capture_list import WEAR_CLASSES, crashed_spawns, full_model_path, out_name, profile_dir, studio_angles

HERE = Path(__file__).resolve().parent
SEARCH = HERE.parent
ROOT = SEARCH.parent.parent
DEFAULT_CATS = "Structures,Plants,Rocks,Vehicles"
STUDIO = "assets/model-images-studio/"
# Mirrors the Object Finder's explicit quarantine of Steam-overlay captures.
QUARANTINE = {
    STUDIO + "weapons/" + name + ".jpg"
    for name in ("1pn51_opticview", "opticview_longrange", "opticview_mark4",
                 "opticview_mark4_off", "opticview_pso1_vss",
                 "starlightscope_cover_opticview", "starlightscope_opticview")
}
COVERAGE = ("Both sides", "Side 1 only", "Side 2 only", "Decal complete",
            "Angle unverified", "No Studio photo")
FIELDS = (
    "Category", "Subcategory", "Object", "Finder ID", "Catalogue coverage", "Needs",
    "Catalogue Side 1", "Catalogue Side 2", "Decal / unverified paths",
    "Local unlisted Side 1", "Local unlisted Side 2", "Other local unlisted paths",
    "Capture notes", "Blank sides in log", "Spawn failures in log", "Class",
    "Full model path", "Original image path", "Hidden bad shot",
)


def key(value):
    return (value or "").replace("/", chr(92)).lower()


def safe_studio_path(path):
    return (isinstance(path, str) and path.startswith(STUDIO) and chr(92) not in path
            and all(part not in ("", ".", "..") for part in path.split("/"))
            and PurePosixPath(path).suffix.lower() in (".jpg", ".webp", ".png"))


def by_studio_stem(path):
    return str(PurePosixPath(path).with_suffix("")).lower()


def capture_index(path):
    by_img, by_spawn = defaultdict(list), defaultdict(list)
    views = defaultdict(set)
    if not path.is_file():
        return by_img, by_spawn, views
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            spawn = key(row.get("spawn"))
            if spawn:
                by_spawn[spawn].append(row)
            for img in row.get("imgs") or ():
                by_img[img].append(row)
            file = row.get("file")
            if safe_studio_path(file):
                view = "decal" if row.get("decal") else row.get("view")
                if view in (0, 1, "decal"):
                    views[by_studio_stem(file)].add(view)
    return by_img, by_spawn, views


def angles(paths, views, expected=()):
    """Classify measured views before using filename relationships."""
    result = {0: [], 1: [], "decal": [], "?": []}
    paths = list(dict.fromkeys(p for p in paths if safe_studio_path(p) and p not in QUARANTINE))
    stems = {by_studio_stem(p) for p in paths}
    base_files = {by_studio_stem(p): v for v, p in enumerate(expected)}
    for p in paths:
        stem = by_studio_stem(p)
        hint = views.get(stem, ())
        if len(hint) == 1:
            side = next(iter(hint))
        elif stem + "_2" in stems:
            side = 0
        elif stem.endswith("_2") and stem[:-2] in stems:
            side = 1
        elif stem in base_files:
            side = base_files[stem]
        elif len(hint) > 1 or stem.endswith("_2"):
            side = "?"
        else:
            side = 0
        result[side].append(p)
    return result


def coverage(side, decal):
    if decal and any(side.values()):
        return "Decal complete", "None"
    if side[0] and side[1]:
        return "Both sides", "None"
    if side[0]:
        return "Side 1 only", "Side 2"
    if side[1]:
        return "Side 2 only", "Side 1"
    if side["?"]:
        return "Angle unverified", "Verify side"
    return "No Studio photo", "One decal image" if decal else "Side 1 and Side 2"


def object_report(it, log, crashed, published_only):
    by_img, by_spawn, views = log
    name, img = it.get("name", ""), it.get("img", "")
    cls, model = it.get("class") or "", it.get("model") or ""
    modelpath = full_model_path(model)
    wearable = (it.get("category") == "Characters" and it.get("sub") in ("Backpacks", "Gloves"))
    alias = WEAR_CLASSES.get(name.lower(), "") if wearable and not cls else ""
    spawn = cls if cls and not (cls.startswith("PA_") and model) else model
    expected = studio_angles(out_name(cls or spawn, "Vehicles" if "wreck" in f"{name} {cls} {model}".lower()
                                       else it["category"])) if spawn else ()
    paths = [p for p in [*(it.get("studioImgs") or []), it.get("studioImg")] if safe_studio_path(p)]
    result = angles(paths, views, expected)
    decal = bool(it.get("decal") or result["decal"])
    label, needs = coverage(result, decal)
    known = {key(k) for k in (model, cls, alias) if k}
    exact_rows = by_img.get(img, ())
    known.update(key(r["spawn"]) for r in exact_rows if r.get("spawn"))
    associated = list(exact_rows) + [r for s in known for r in by_spawn.get(s, ())]
    unique = list({id(r): r for r in associated}.values())
    # Side-specific blank evidence; ignore obsolete blanks when that angle was later saved.
    blank = set()
    for s in known:
        current = set()
        for r in by_spawn.get(s, ()):
            if r.get("decal"):
                continue
            v = r.get("view", 0)
            if r.get("file"):
                current.discard(v)
            elif r.get("empty") and r.get("sens", 0) >= 2 and v in (0, 1):
                current.add(v)
        blank.update(current)
    blank -= {v for v in (0, 1) if result[v]}
    failures = sum(bool(r.get("spawn_failed")) for r in unique)
    local = {0: [], 1: [], "decal": [], "?": []}
    if not published_only:
        candidates = list(expected) + [r["file"] for r in exact_rows if r.get("file")]
        local = angles([p for p in candidates if safe_studio_path(p) and p not in paths
                        and (ROOT / p).is_file()], views, expected)
    notes = []
    if known.intersection(crashed):
        notes.append("Crash recorded on this PC")
    if failures and needs != "None":
        notes.append("Spawn failure recorded")
    if blank and needs != "None":
        notes.append("Blank capture recorded")
    if not cls and not model:
        notes.append("No spawn identifier")
    if "proxy" in f"{name} {cls} {model} {img}".lower() and not cls.startswith("PA_"):
        notes.append("Proxy: normal batch skips")
    if name.lower() == "bare_hands":
        notes.append("Not a wearable glove")
    if decal:
        notes.append("Decal: one image expected")
    if "pair" in it or "pairOf" in it:
        notes.append("Finder Side buttons may switch loose item / box")
    if needs != "None" and not notes and not any(local.values()):
        notes.append("No matching issue in capture records")
    first, second = result[0], result[1]
    other = result["decal"] + result["?"]
    if decal:
        first, second, other = [], [], first + second + other
    return (
        it["category"], it.get("sub", ""), name, it.get("id", ""), label, needs,
        "; ".join(first), "; ".join(second), "; ".join(other),
        "; ".join(local[0]), "; ".join(local[1]), "; ".join(local["decal"] + local["?"]),
        "; ".join(notes), ", ".join(str(v + 1) for v in sorted(blank)), failures, cls or alias,
        modelpath or model, img, "; ".join(sorted(set(paths) & QUARANTINE)),
    )


def csv_cell(value):
    # Excel must not execute any formula-looking catalogue strings.
    if isinstance(value, str) and (value.lstrip()[:1] in {"=", "+", "-", "@"}
                                   or value.startswith((chr(9), chr(10), chr(13)))):
        return "'" + value
    return value


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only", default=DEFAULT_CATS, help="comma-separated categories or all")
    ap.add_argument("--profile", default=profile_dir(), help="DayZ profile folder")
    ap.add_argument("--list-remaining", type=int, default=0, metavar="N")
    ap.add_argument("--csv", type=Path, help="write one row per Finder catalogue entry")
    ap.add_argument("--published-only", action="store_true", help="do not check for unlisted local photos")
    args = ap.parse_args()

    items = json.loads((SEARCH / "catalogue.json").read_text(encoding="utf-8"))["items"]
    cats = {c.strip().lower() for c in args.only.split(",") if c.strip()}
    log = capture_index(HERE / "studio_captures.jsonl")
    crashed = set() if args.published_only else crashed_spawns(args.profile)
    rows = [object_report(i, log, crashed, args.published_only)
            for i in items if "all" in cats or i["category"].lower() in cats]
    rows.sort(key=lambda r: (r[0].casefold(), r[1].casefold(), r[2].casefold(), r[3]))
    grouped = defaultdict(Counter)
    for r in rows:
        grouped[r[0]][r[4]] += 1
    print(f"{'Category':<19}{'Total':>7}{'Both':>7}{'S1 only':>9}{'S2 only':>9}{'Decal':>7}{'Unclear':>9}{'None':>7}")
    def show(label, c):
        line = "".join(f"{c[name]:>{w}}" for name, w in zip(COVERAGE, (7,9,9,7,9,7)))
        print(f"{label:<19}{sum(c.values()):>7}{line}")
    for cat, counts in grouped.items():
        show(cat, counts)
    show("TOTAL", sum(grouped.values(), Counter()))
    print("\nCounts are Finder catalogue entries, not unique capture jobs.")
    print("Decals normally need one photo. An older non-Studio picture is not a Studio photo.")
    print("The report does not apply owner visibility rules from the website.")
    if not args.published_only:
        print(f"Entries with unlisted Studio files on this PC: {sum(any(r[9:12]) for r in rows)}.")
    remaining = [r for r in rows if r[5] != "None"]
    if args.list_remaining > 0:
        print(f"First {min(args.list_remaining, len(remaining))} of {len(remaining)} entries needing review:")
        for r in remaining[:args.list_remaining]:
            print(f"  {r[0]} / {r[2]}: {r[5]} ({r[12] or 'missing angle'})")
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(FIELDS)
            writer.writerows([csv_cell(v) for v in r] for r in rows)
        print(f"Full report: {args.csv}")


if __name__ == "__main__":
    main()
