"""Capture up to 100 gear and wearable objects with a separate close-up studio mission."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(r"C:\Github Projects\DayZ Map Tile Project")
DAYZ = Path(r"C:\Program Files (x86)\Steam\steamapps\common\DayZ")
MOD = DAYZ / "@PatchAtlas_Studio"
STUDIO = ROOT / "tools/object-search/studio"
WEARABLES = {"belts", "headgear", "gloves", "glasses", "masks", "vests", "backpacks",
             "shoes", "tops", "pants"}
TAG = "gearCloseupV1"


def once(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"Studio source changed. Could not locate {before!r} exactly once.")
    return source.replace(before, after)


def mission_text():
    s = (MOD / "missions/PAStudio.pa_studio/init.c").read_text(encoding="utf-8-sig")
    for key, value in {"PAS_MARGIN": "1.04", "PAS_SETTLE": "2.5"}.items():
        s, n = re.subn(rf"(const float {key}\s*=\s*)[\d.]+;", rf"\g<1>{value};", s)
        if n != 1:
            raise ValueError(f"Missing mission setting {key}")
    s = once(s, "SetNearPlane(0.05)", "SetNearPlane(0.015)")
    s = once(s, "float dist = 0.3;", "float dist = 0.06;")
    # Preserve the eight-corner fit. Horizontal items can use more of a wide game window.
    s = once(s, "float tanHalf = Math.Tan(PAS_FOV * 0.5);",
             "int screenW, screenH;\n\t\tGetScreenSize(screenW, screenH);\n"
             "\t\tfloat aspect = 1.0;\n\t\tif (screenH > 0)\n"
             "\t\t\taspect = Math.Clamp(screenW * 1.0 / screenH, 1.0, 1.5);\n"
             "\t\tfloat tanHalf = Math.Tan(PAS_FOV * 0.5);")
    return once(s, "Math.Max(px, py) / tanHalf", "Math.Max(px / aspect, py) / tanHalf")


def capture_text():
    s = (STUDIO / "capture.py").read_text(encoding="utf-8-sig")
    s = once(s, 'LOG = os.path.join(HERE, "studio_captures.jsonl")',
             "LOG = " + repr(str(STUDIO / "studio_captures.jsonl")))
    s = once(s, 'recovery = {"recovery": True} if entry.get("recovery") else {}',
             f'recovery = {{"{TAG}": True}}')
    s = once(s, 'user32.SetForegroundWindow(hwnd)', 'user32.ShowWindow(hwnd, 3)\n    user32.SetForegroundWindow(hwnd)')
    s = once(s, 'pad=1.15', 'pad=1.07')
    return once(s, 'img.save(out_file, "JPEG", quality=92)',
                'img.save(out_file + ".tmp", "JPEG", quality=97, subsampling=0)\n'
                '            os.replace(out_file + ".tmp", out_file)')


def plan(profile):
    sys.path.insert(0, str(STUDIO))
    from make_capture_list import out_name, old_model_failure
    attempted = set()
    saved = set()
    with (STUDIO / "studio_captures.jsonl").open(encoding="utf-8") as history:
        for line in history:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get(TAG) and not old_model_failure(r):
                attempted.add(r["spawn"].lower())
            if r.get("file") and Path(r["file"]).is_file():
                saved.update(r.get("imgs", []))
    for base in (profile, Path(os.environ["LOCALAPPDATA"]) / "DayZ"):
        skip = base / "pa_studio_crashed.txt"
        if skip.exists():
            attempted.update(skip.read_text(encoding="utf-8-sig").lower().splitlines())
    objects = {}
    items = json.loads((STUDIO.parent / "catalogue.json").read_bytes())["items"]
    for item in items:
        parts = item["img"].lower().split("/")
        wearable = item["category"] == "Characters" and len(parts) > 3 and parts[3] in WEARABLES
        if item["category"] != "Gear" and not wearable:
            continue
        if "proxy" in " ".join(str(item.get(k) or "") for k in ("class","model","img","name")).lower():
            continue
        cls, model = item.get("class"), item.get("model")
        spawn = cls if cls and not (cls.startswith("PA_") and model) else (model or "").replace("/", "\\")
        if not spawn or spawn.lower() in attempted:
            continue
        path = out_name(cls or spawn, item["category"])
        entry = objects.setdefault(path.lower(), {"spawn": spawn, "file": path, "imgs": [], "rank": 2})
        entry["imgs"].append(item["img"])
        if spawn.lower().endswith(".p3d") and cls:
            entry.setdefault("fallback", cls)
        if item["img"] in saved:
            entry["rank"] = min(entry["rank"], 0 if parts[3] in {"belts","headgear","glasses","masks"} else 1)
    return sorted(objects.values(), key=lambda e:e["rank"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--count", type=int, default=100)
    args = ap.parse_args()
    if args.count < 1:
        ap.error("Count must be positive")
    os.chdir(ROOT)
    profile = Path(os.environ["LOCALAPPDATA"]) / "PatchAtlasGearCloseup"
    entries = plan(profile)
    active = entries[:args.count]
    mission = mission_text()
    capture = capture_text()
    compile(capture, "capture.py", "exec")
    print(f"{len(entries)} queued. This batch: {len(active)}. First five:", flush=True)
    for e in active[:5]:
        print(e["spawn"], flush=True)
    if args.preview or not active:
        return
    if "dayz_x64.exe" in subprocess.check_output(["tasklist", "/FI", "IMAGENAME eq DayZ_x64.exe"], text=True).lower():
        sys.exit("Finish the current DayZ session before starting gear capture.")
    profile.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="PatchAtlasGear-") as temp:
        temp = Path(temp)
        mission_dir = temp / "GearCloseup.pa_studio"
        mission_dir.mkdir()
        (mission_dir/"init.c").write_text(mission, encoding="utf-8")
        (temp/"capture.py").write_text(capture, encoding="utf-8")
        (temp/"capture_plan.json").write_text(json.dumps(dict(enumerate(active))),encoding="utf-8")
        (profile/"pa_studio_list.txt").write_text("".join(f"{i}|{e['spawn']}" + ("|" + e["fallback"] if e.get("fallback") else "") + "\n" for i,e in enumerate(active)),encoding="utf-8")
        mods = [MOD] + [p for p in (DAYZ/"@PatchAtlas_Objects",DAYZ/"@PatchAtlas Objects") if (p/"addons").is_dir()]
        game = subprocess.Popen([str(DAYZ/"DayZ_x64.exe"),f"-mission={mission_dir}",
                                 "-mod="+";".join(map(str, mods)), f"-profiles={profile}",
                                 "-window","-nosplash","-nopause","-skipIntro"],cwd=DAYZ)
        try:
            result = subprocess.run([sys.executable,str(temp/"capture.py"),"--profile",str(profile),
                                     "--wait-window","180","--min-wait","1.0"])
        finally:
            if game.poll() is None:
                game.terminate()
            game.wait()
    subprocess.run([sys.executable,str(STUDIO/"cutout.py")],check=True)
    subprocess.run([sys.executable,str(STUDIO/"collect_pa.py")],check=True)
    subprocess.run([sys.executable,str(STUDIO.parent/"build_catalogue.py")],check=True)
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()

# Patch Atlas class fallback v1
