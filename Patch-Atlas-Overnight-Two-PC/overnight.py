import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

BASE = Path(__file__).resolve().parent
PLAN = BASE / "queues.json"
JOB = hashlib.sha256(PLAN.read_bytes()).hexdigest()[:16]
QUEUES = json.loads(PLAN.read_bytes())
PROJECT = Path(r"C:\Github Projects\Patch Atlas")
BATCH = 100


def side(entry, view):
    path = entry["file"]
    return path if view == 0 else path[:-4] + "_2.jpg"


def load_rows(path):
    if not path.exists():
        return []
    rows = []
    for n, line in enumerate(path.read_bytes().splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError as err:
                raise ValueError(f"Incomplete log at {path}, line {n}. Keep the file for recovery.") from err
    return rows


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(data)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def lock(path):
    import msvcrt
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError(f"Another job is already using {path.parent}")
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def find_folder(candidates, required, label):
    for folder in candidates:
        if all((folder / item).is_file() for item in required):
            return folder.resolve()
    folder = Path(input(f"Enter the {label} folder: ").strip().strip('"'))
    if not all((folder / item).is_file() for item in required):
        raise ValueError(f"Missing {required} in {folder}")
    return folder.resolve()


def valid_rows(work, entries):
    known = {e["spawn"].lower(): e for e in entries}
    for row in load_rows(work / "studio_captures.jsonl"):
        e = known.get(row["spawn"].lower())
        view = row.get("view", 0)
        if not e or view not in (0, 1):
            raise ValueError("Capture log does not match this device's queue.")
        if row.get("file"):
            if row["file"] != side(e,view) or not (work / row["file"]).is_file():
                raise ValueError(f"Missing or unexpected photo: {row['file']}")
        elif not any(row.get(k) for k in ("spawn_failed","empty","stuck")):
            raise ValueError("Unrecognised capture outcome.")
        yield e, row


def remaining(work, entries):
    views = {}
    for e, r in valid_rows(work, entries):
        done = views.setdefault(e["spawn"].lower(),set())
        done.update((0,1) if r.get("spawn_failed") else (r.get("view",0),))
    for name in ("pa_studio_crashed.txt","pa_studio_current.txt"):
        p = work / "profile" / name
        if p.exists():
            for sp in p.read_text(encoding="utf-8-sig").lower().splitlines():
                views[sp.strip()] = {0,1}
    return [dict(e,done=sorted(views.get(e["spawn"].lower(),()))) for e in entries
            if len(views.get(e["spawn"].lower(),())) < 2]


def run_one(work, dayz, mods, entries):
    profile = work / "profile"
    profile.mkdir(exist_ok=True)
    plan = {str(i): e for i,e in enumerate(entries)}
    atomic(work/"capture_plan.json",json.dumps(plan).encode())
    lines = [k+"|"+e["spawn"]+("|"+e["fallback"] if e.get("fallback") else "") for k,e in plan.items()]
    atomic(profile/"pa_studio_list.txt",("\r\n".join(lines)+"\r\n").encode())
    for name in ("pa_studio_ready.txt","pa_studio_done.txt"):
        (profile/name).unlink(missing_ok=True)
    game = subprocess.Popen([str(dayz/"DayZ_x64.exe"),f"-mission={BASE/'Studio.pa_studio'}",
                             "-mod="+";".join(map(str,mods)),f"-profiles={profile}",
                             "-window","-nosplash","-nopause","-skipIntro"],cwd=dayz)
    proc = None
    try:
        proc = subprocess.Popen([sys.executable,str(work/"capture.py"),"--profile",str(profile),
                                 "--wait-window","180"],cwd=work)
        activity = time.monotonic()
        previous = None
        while proc.poll() is None:
            files = [profile/"pa_studio_ready.txt",work/"studio_captures.jsonl"]
            state = tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in files)
            if state != previous:
                activity = time.monotonic()
                previous = state
            if time.monotonic()-activity > 240:
                print("No studio activity for four minutes. Restarting this batch.",flush=True)
                return False
            if game.poll() is not None and proc.poll() is None:
                try: proc.wait(timeout=3)
                except subprocess.TimeoutExpired: return False
            time.sleep(2)
        return proc.returncode == 0
    finally:
        for child in (proc,game):
            if child is not None and child.poll() is None:
                child.terminate()
                child.wait()


def worker(number):
    from PIL import ImageGrab
    import numpy  # Used by the studio to detect blank frames.
    work = BASE / f"Results-PC{number}"
    work.mkdir(exist_ok=True)
    with lock(BASE/"worker.lock"):
        role = BASE/"device-role.txt"
        if role.exists() and role.read_text().strip()!=str(number):
            raise ValueError("This extracted folder already belongs to the other worker.")
        atomic(role,str(number).encode())
        identity=work/"job.txt"
        if identity.exists() and identity.read_text().strip()!=JOB:
            raise ValueError("Use a new folder for a different queue.")
        atomic(identity,JOB.encode())
        if "dayz_x64.exe" in subprocess.check_output(["tasklist","/FI","IMAGENAME eq DayZ_x64.exe"],text=True).lower():
            raise RuntimeError("Finish the existing DayZ session before starting this worker.")
        dayz=find_folder([Path(r"C:\Program Files (x86)\Steam\steamapps\common\DayZ")],["DayZ_x64.exe"],"DayZ game")
        studio=find_folder([dayz/"@PatchAtlas_Studio",dayz/"!Workshop/@PatchAtlas_Studio"],["addons/pa_studio.pbo"],"@PatchAtlas_Studio mod")
        objects=next((p for base in (dayz,dayz/"!Workshop") for name in ("@PatchAtlas_Objects","@PatchAtlas Objects")
                      if ((p:=base/name)/"addons").is_dir()),None)
        if not objects:
            print("PatchAtlas_Objects is absent. Its custom classes may fail to spawn.",flush=True)
        mods=[studio]+([objects] if objects else [])
        shutil.copy2(BASE/"capture.py",work/"capture.py")
        entries=QUEUES[number-1]
        stalls=0
        while True:
            todo=remaining(work,entries)
            print(f"PC {number}: {len(todo)} objects left of {len(entries)}.",flush=True)
            if not todo or (BASE/"STOP.txt").exists():
                break
            ok=run_one(work,dayz,mods,todo[:BATCH])
            after=remaining(work,entries)
            stalls=stalls+1 if len(after)>=len(todo) else 0
            if stalls>=3:
                raise RuntimeError("No completed objects after three starts. Check DayZ and the profile logs.")
            if not ok: time.sleep(8)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").digest() if hasattr(hashlib,"file_digest") else hashlib.sha256(f.read()).digest()


def merge(root):
    studio=root/"tools/object-search/studio"
    log=studio/"studio_captures.jsonl"
    with lock(BASE/"worker.lock"):
        existing=load_rows(log)
        seen={r.get("overnightId") for r in existing}
        add=[]
        photos={}
        for number,entries in enumerate(QUEUES,1):
            work=BASE/f"Results-PC{number}"
            if not (work/"job.txt").is_file() or (work/"job.txt").read_text().strip()!=JOB:
                raise ValueError(f"Place this run's entire Results-PC{number} folder beside the importer.")
            for e,r in valid_rows(work,entries):
                view=r.get("view",0)
                key=f"{JOB}/{number}/{e['spawn'].lower()}/{view}"
                if key in seen: continue
                if r.get("file"):
                    src=work/r["file"]; dst=root/r["file"]
                    if dst.exists() and digest(src)!=digest(dst):
                        raise ValueError(f"Photo conflict at {dst}. Both copies have been preserved.")
                    photos[dst]=src
                seen.add(key)
                add.append(dict(r,imgs=e["imgs"],overnightId=key))
        for dst,src in photos.items():
            if not dst.exists(): atomic(dst,src.read_bytes())
        if add:
            old=log.read_bytes() if log.exists() else b""
            payload=b"".join(json.dumps(r).encode()+b"\n" for r in add)
            atomic(log,old+(b"\n" if old and not old.endswith(b"\n") else b"")+payload)
        print(f"Imported {len(photos)} images and {len(add)} capture records.",flush=True)
    for script in (studio/"cutout.py",studio/"collect_pa.py",studio.parent/"build_catalogue.py"):
        subprocess.run([sys.executable,str(script)],cwd=root,check=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["1","2","merge"])
    args=parser.parse_args()
    if args.action=="merge":
        merge(find_folder([PROJECT,BASE,BASE.parent],["tools/object-search/studio/capture.py"],"Patch Atlas"))
    else:
        worker(int(args.action))
