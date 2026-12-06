"""Photograph the next batch of objects and put them straight into the Object Finder.

    python tools/object-search/studio/run_batch.py 100           # the next 100 objects
    python tools/object-search/studio/run_batch.py 1000 --push   # 1000, then upload to GitHub

Run from the repo root (or use Batch_100.bat / Batch_1000.bat in this folder). It:
  1. lists the next objects that have no studio picture yet (make_capture_list.py),
  2. starts Patch Atlas Studio and takes the pictures (capture.py), restarting the studio if
     the game crashes (the object it crashed on is skipped from then on),
  3. cuts every new picture out of its background (cutout.py) and copies the pictures of
     Patch Atlas's own PA_ objects into assets/model-images-pa (collect_pa.py),
  4. rebuilds the Object Finder's catalogue so the new pictures show up,
  5. with --push, commits the cut-outs and the catalogue and pushes them to GitHub, so the
     website shows them too.
Leave the PC alone while it runs: anything covering the DayZ window ends up in the pictures.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SEARCH = os.path.dirname(HERE)
DEFAULT_STUDIO = r"C:\Program Files (x86)\Steam\steamapps\common\DayZ\@PatchAtlas_Studio"
PY = sys.executable


def step(title):
    print(f"\n=== {title} ===", flush=True)


def py(script, *args, check=True):
    r = subprocess.run([PY, os.path.join(HERE, script), *args])
    if check and r.returncode != 0:
        sys.exit(f"{script} stopped with an error (code {r.returncode}).")
    return r.returncode


def close_game():
    subprocess.run(["taskkill", "/IM", "DayZ_x64.exe", "/F"], capture_output=True)
    time.sleep(3)


def install_mission(studio):
    """Keep the studio's mission script up to date: the copy in this repo (studio/mission/init.c)
    is the master; when the mod's copy differs, replace it (keeping the old one as
    init.c.before_update the first time). So a git pull is all a PC needs."""
    src = os.path.join(HERE, "mission", "init.c")
    dst = os.path.join(studio, "missions", "PAStudio.pa_studio", "init.c")
    if not (os.path.exists(src) and os.path.isdir(os.path.dirname(dst))):
        return
    new = open(src, "rb").read()
    if os.path.exists(dst) and open(dst, "rb").read() == new:
        return
    backup = dst + ".before_update"
    if os.path.exists(dst) and not os.path.exists(backup):
        shutil.copy2(dst, backup)
    with open(dst, "wb") as fh:
        fh.write(new)
    print("Updated the studio's mission script from the repo.")


def start_studio(studio):
    bat = os.path.join(studio, "Start_PA_Studio.bat")
    if not os.path.exists(bat):
        sys.exit(f"Can't find {bat}. Pass --studio with the @PatchAtlas_Studio folder.")
    # Opened the same way as a double-click. "cmd /c <path>" breaks on paths with brackets,
    # such as "Program Files (x86)", and then the game never starts.
    os.startfile(bat)
    for _ in range(60):                       # wait up to a minute for DayZ to appear
        time.sleep(1)
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq DayZ_x64.exe"], capture_output=True, text=True)
        if "DayZ_x64.exe" in r.stdout:
            print("DayZ started.")
            return
    print("DayZ did not start within a minute. Is Steam running? Try Start_PA_Studio.bat by hand to see why.")


# Made from everything else on every run, so never merged: always rebuilt after getting the
# other PCs' work, then uploaded.
GENERATED = ["tools/object-search/catalogue.json", "tools/object-search/map_images.json"]
UPLOAD = ["assets/model-images-studio", "assets/model-images-cutout", "assets/model-images-photo",
          "assets/model-images-pa", "tools/object-search"]


def git(*args):
    return subprocess.run(["git", *args]).returncode


def upload(message):
    """Upload this PC's new pictures, safely alongside other PCs doing the same.

    1. commit this PC's pictures and capture log (not the catalogue);
    2. get the other PCs' uploads (their capture-log lines are kept alongside ours, see
       .gitattributes), throwing away our own copy of the catalogue first;
    3. rebuild the catalogue from everyone's pictures, commit it and upload;
    4. if another PC uploaded in the meantime, take the catalogue commit back and go round again.
    """
    step("Uploading to GitHub")
    if not shutil.which("git"):
        print("Git isn't installed for the command line on this PC (GitHub Desktop's own copy can't be used\n"
              "from here). Install Git for Windows from https://git-scm.com/download/win, then double-click\n"
              "Push_Object_Finder.bat to upload. The pictures from this batch are kept on this PC until then.")
        return False
    git("add", "-A", "--", *[p for p in UPLOAD if os.path.exists(p)])
    git("reset", "-q", "--", *GENERATED)
    if git("diff", "--cached", "--quiet"):
        git("commit", "-q", "-m", message)
    for attempt in range(1, 6):
        git("checkout", "-q", "HEAD", "--", *GENERATED)          # rebuilt below
        if git("pull", "--rebase", "--autostash", "-q"):
            git("rebase", "--abort")
            print("Could not merge with GitHub. Your pictures are kept here; send Claude a screenshot.")
            return False
        if subprocess.run([PY, os.path.join(SEARCH, "build_catalogue.py")], capture_output=True).returncode:
            print("build_catalogue.py stopped with an error.")
            return False
        git("add", "--", *GENERATED)
        made = bool(git("diff", "--cached", "--quiet"))
        if made:
            git("commit", "-q", "-m", "Object Finder: catalogue update")
        if git("push", "-q") == 0:
            print("Uploaded.")
            return True
        print(f"Another PC uploaded at the same time; trying again ({attempt}/5)...")
        if made:
            git("reset", "-q", "--soft", "HEAD~1")              # drop our catalogue commit
            git("reset", "-q", "--", *GENERATED)
        time.sleep(5 + 10 * attempt)
    print("Could not upload after 5 tries. Your pictures are kept here; the next batch uploads them.")
    return False


def queue_advanced(attempted):
    """A repeated log row or image overwrite is not a newly resolved object."""
    from make_capture_list import crashed_spawns, normal_capture_queue, profile_dir

    crashed = crashed_spawns(profile_dir())
    remaining = {entry["spawn"].lower() for entry in normal_capture_queue(attempted)
                 if entry["spawn"].lower() not in crashed}
    return any(entry["spawn"].lower() not in remaining for entry in attempted)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("count", type=int, nargs="?", default=0, help="how many objects to photograph (each gets two pictures)")
    ap.add_argument("--no-photos", action="store_true", help="don't start the game: only remake the pictures, catalogue and map files")
    ap.add_argument("--studio", default=DEFAULT_STUDIO, help="the @PatchAtlas_Studio folder")
    ap.add_argument("--only", default=None, help="categories, e.g. Structures,Vehicles")
    ap.add_argument("--restarts", type=int, default=5, help="how often to restart the studio after a crash")
    ap.add_argument("--push", action="store_true", help="commit and push the new cut-outs and catalogue to GitHub")
    ap.add_argument("--upload-only", action="store_true", help="just upload what's here (no game, no rebuilding pictures)")
    ap.add_argument("--retry-failed", action="store_true", help="also include missing objects that failed to spawn twice")
    ap.add_argument("--missing-set", choices=("buildings", "loot", "studio"))
    ap.add_argument("--decals", action="store_true", help="decals only, each turned to face the camera")
    ap.add_argument("--redo", action="store_true", help="photograph the selection again, even objects that already have a picture")
    ap.add_argument("--one-pc", action="store_true", help="this PC does everything, even with two PCs set up")
    ap.add_argument("--all-decals", action="store_true", help="with --decals: photograph every decal again, even ones already done")
    ap.add_argument("--test", action="store_true", help="with --decals: a trial of a few decals into a test folder; nothing uploaded")
    ap.add_argument("--check-progress", action="store_true", help="report if a normal batch left its queue unchanged")
    ap.add_argument("--vehicles-props", action="store_true", help="focus Studio backfill on vehicles and props")
    ap.add_argument("--bags-gloves", action="store_true", help="focus Studio backfill on backpacks and gloves")
    args = ap.parse_args()
    if args.bags_gloves and args.vehicles_props:
        ap.error("choose only one Studio focus")
    if (args.vehicles_props or args.bags_gloves) and (args.missing_set != "studio" or args.decals):
        ap.error("Studio focus requires --missing-set studio without --decals")
    if args.check_progress and (args.decals or args.redo or args.missing_set or args.retry_failed
                                or args.no_photos or args.upload_only):
        ap.error("--check-progress is only for normal photo batches")
    if not os.path.isdir("assets") or not os.path.isdir(os.path.join("tools", "object-search")):
        sys.exit("Run this from the repo root (the folder with assets/ and tools/).")
    if args.upload_only:
        sys.exit(0 if upload("Object Finder: page, search data and studio pictures") else 12)

    list_args = ["--limit", str(args.count)] + (["--only", args.only] if args.only else [])
    if args.missing_set:
        list_args.extend(["--missing-set", args.missing_set])
    if args.vehicles_props:
        list_args.append("--vehicles-props")
    if args.bags_gloves:
        list_args.append("--bags-gloves")
    if args.retry_failed:
        list_args.append("--retry-failed")
    if args.decals:
        list_args.append("--decals")
    if args.test:
        list_args.append("--test")
    log_path = os.path.join(HERE, "studio_captures.jsonl")
    log_start = os.path.getsize(log_path) if os.path.exists(log_path) else 0
    if args.one_pc:
        list_args.append("--one-pc")
    if args.redo and not args.decals:
        # everything again; after a crash, carry on with what this run hasn't done yet
        list_args.extend(["--redo", "--redo-since", str(log_start)])
    if args.decals and args.all_decals:
        # everything again; after a crash, carry on with the ones this run hasn't done yet
        list_args.extend(["--decals-since", str(log_start)])
    attempted = False
    attempted_entries = {}
    stalled = False
    attempt = 0
    nothing_left = False
    while not args.no_photos:
        step("Listing the next objects" if attempt == 0 else f"Restarting after a crash ({attempt}/{args.restarts})")
        py("make_capture_list.py", *list_args)
        plan = os.path.join(HERE, "capture_plan.json")
        with open(plan, encoding="utf-8") as fh:
            entries = json.load(fh)
        if not entries:
            print("No eligible objects remain in this selection.")
            nothing_left = True
            break
        close_game()
        step("Starting Patch Atlas Studio")
        install_mission(args.studio)
        start_studio(args.studio)
        step("Taking pictures")
        attempted = True
        if args.check_progress:
            attempted_entries.update((entry["spawn"].lower(), entry) for entry in entries.values())
        code = py("capture.py", "--wait-window", "180", *(["--test-log"] if args.test else []), check=False)
        close_game()
        if code == 0:
            break
        attempt += 1
        if attempt > args.restarts:
            print("Too many crashes in a row; stopping here. The pictures taken so far are kept.")
            break
        # An explicit override applies only to the first plan in this run.
        if "--retry-failed" in list_args:
            list_args.remove("--retry-failed")

    if args.test:
        print("\nTrial finished. The pictures are in assets\\model-images-studio\\_decal_test - nothing was"
              "\nuploaded or changed on the website. Send Claude a screenshot of that folder.")
        return
    if attempted:
        # What happened to each object tried. Blank pictures and objects that won't spawn are
        # still progress (they're logged and not tried forever); only a batch that recorded
        # nothing at all means the studio itself isn't working.
        saved = blank = failed = 0
        if os.path.exists(log_path):
            with open(log_path, "rb") as log:
                log.seek(log_start)
                for line in log:
                    try:
                        r = json.loads(line)
                    except (ValueError, UnicodeDecodeError):
                        continue
                    saved += bool(r.get("file"))
                    blank += bool(r.get("empty") or (r.get("stuck") and args.missing_set != "studio"))
                    failed += bool(r.get("spawn_failed"))
        if not (saved or blank or failed):
            print("Stopped: the studio didn't report a single object. Check pa_studio_log.txt.")
            sys.exit(11)
        stalled = args.check_progress and not nothing_left and not queue_advanced(list(attempted_entries.values()))
        if stalled:
            print("No new objects left the missing-photo queue in this batch.")
        print(f"This batch: {saved} pictures saved, {blank} came back blank, {failed} objects wouldn't spawn.")

    step("Cutting the pictures out of the background")
    py("cutout.py")
    step("Copying the PA_ object pictures to assets/model-images-pa")
    py("collect_pa.py")
    step("Updating the Object Finder catalogue")
    r = subprocess.run([PY, os.path.join(SEARCH, "build_catalogue.py")])
    if r.returncode:
        sys.exit("build_catalogue.py stopped with an error.")

    if args.push and not upload(f"Object Finder: studio pictures, batch of {args.count}"):
        sys.exit(12)
    print("\nDone. Refresh the Object Finder to see the new pictures.")
    if nothing_left:
        sys.exit(10)  # tells Batch_Continuous.bat that everything has been photographed
    if stalled:
        sys.exit(13)  # batch was saved, but the normal queue did not advance


if __name__ == "__main__":
    main()
