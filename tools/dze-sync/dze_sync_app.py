"""Patch Atlas DZE Sync: a small Windows app around dze_sync.py.

Double-click it to set up: your Patch Atlas community ID and sync key, the folders of .dze
files (each with a build type), and how often to sync. It then syncs in the background on a
schedule (Windows Task Scheduler runs it with --run, so no window ever opens), and you can open
it again any time to see what's on the map, check your files against your linked sheets,
change settings, sync now or read the log.

Settings, the list of already-sent files and the log live in %APPDATA%\\Patch Atlas DZE Sync.
Built into one .exe with Build-Exe.cmd (PyInstaller); also runs as a plain script.

  PatchAtlasDzeSync.exe          open the window
  PatchAtlasDzeSync.exe --run    sync once, silently (what the schedule runs)
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

import dze_sync

APP = "Patch Atlas DZE Sync"
VERSION = "1.4.1"
BUILT = "4 December 2026"
CHANGELOG = [   # newest first. Pushing a new VERSION releases it: GitHub builds the .exe, every installed
                # copy updates itself, and the first entry's notes are posted to Discord.
    ("1.4.1", ["About: join the Patch Atlas Discord, or support Patch Atlas on Ko-fi"]),
    ("1.4.0", ["Updates itself: new versions install automatically as soon as they're released",
               "Sheet check flags sheets that haven't synced to Patch Atlas for over a day"]),
    ("1.3.0", ["Sheet check: your files compared with your linked Google Sheets",
               "File names match tasks even with small differences (case, _ and -, 02 = 2, typos)",
               "New pins get the map icon of their build type",
               "A new look, with a dashboard, help and this About page"]),
]
WHATS_NEW = CHANGELOG[0][1]
EXE_NAME = "PatchAtlasDzeSync.exe"
TASK = "Patch Atlas DZE sync"          # same name as the old Setup-Hourly-Sync.cmd task, so it replaces it
FROZEN = getattr(sys, "frozen", False)
WINDOWS = os.name == "nt"


def _packaged():
    """True when running from the Microsoft Store (MSIX) package. Store copies don't install or update
    themselves: the Store does both, and the package gives the app a fixed command to schedule."""
    if not WINDOWS:
        return False
    try:
        import ctypes
        length = ctypes.c_uint32(0)
        # APPMODEL_ERROR_NO_PACKAGE (15700) means an ordinary .exe; anything else means packaged
        return ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None) != 15700
    except Exception:
        return False


PACKAGED = _packaged()
# The package's App Execution Alias (AppxManifest.xml): a stable path the scheduled task can run
ALIAS = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Microsoft" / "WindowsApps" / "PatchAtlasDzeSync.exe"

DATA = Path(os.environ.get("APPDATA") or Path.home()) / APP
CFG = DATA / "config.json"
STATE = DATA / "state.json"
LOG = DATA / "sync.log"
STATUS = DATA / "last_run.json"
CHECK = DATA / "sheet_check.json"
UPDATE_STATE = DATA / "update.json"
LOCK = DATA / "running.lock"
INSTALL_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Programs" / APP
SHORTCUT = Path(os.environ.get("APPDATA") or Path.home()) / "Microsoft/Windows/Start Menu/Programs" / (APP + ".lnk")
NO_WINDOW = 0x08000000 if WINDOWS else 0   # CREATE_NO_WINDOW: schtasks/powershell never flash a window
MAPS = ["", "Chernarus", "Livonia", "Sakhal", "Nasdara"]

# Patch Atlas brand (from the site's colour settings)
BG, NAV, SURFACE, FIELD, LINE = "#0f1114", "#13161a", "#1a1e23", "#23282e", "#323840"
INK, SOFT, MUTED = "#e6e8df", "#c9ccc2", "#9aa092"
OLIVE, OLIVE_HI, AMBER, AMBER_HI, AMBER_INK = "#6b7c3e", "#7d9149", "#e5a830", "#f0b94a", "#0f1114"
GOOD, BAD, WARN_BG, WARN_LINE = "#8fbf5a", "#e0705c", "#2a2412", "#6b5520"
TYPE_COLOURS = ["#e5a830", "#7d9149", "#6aa7d8", "#c78bd6", "#e0705c", "#5fc2b0"]
SLOGAN = "Map it. Find it. Ship it."
DISCORD_URL = "https://discord.gg/jmNDv79YG"
COFFEE_URL = "https://ko-fi.com/sifonick"   # the "Buy me a coffee" button (Ko-fi)


def resource(name):
    """A file bundled into the .exe (PyInstaller --add-data brand;brand), or next to this script."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    p = base / "brand" / name
    return p if p.exists() else None


# ---------------------------------------------------------------- settings
def here():
    return Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent


def load_settings():
    """This app's settings; on first run, the old config.json next to the script/exe if there is one."""
    src = CFG
    if not CFG.exists():
        old = here() / "config.json"
        src = old if old.exists() else CFG
    try:
        cfg = dze_sync.load_config(src)
    except SystemExit:                 # unreadable file: start fresh rather than refuse to open
        cfg = dict(dze_sync.DEFAULTS, folders=[])
    cfg.setdefault("auto", True)
    cfg.setdefault("interval", 60)
    cfg.setdefault("auto_update", True)
    cfg["folders"] = [{"path": str(p), "type": t} for p, t in dze_sync.folder_entries(cfg)]
    return cfg


def save_settings(cfg):
    DATA.mkdir(parents=True, exist_ok=True)
    out = {k: cfg.get(k, v) for k, v in dze_sync.DEFAULTS.items()}
    out["auto"], out["interval"] = bool(cfg.get("auto")), int(cfg.get("interval") or 60)
    out["auto_update"] = bool(cfg.get("auto_update", True))
    CFG.write_text(json.dumps(out, indent=2), encoding="utf-8")


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def last_status():
    return read_json(STATUS)


# ---------------------------------------------------------------- one sync
def log_line(text):
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        if LOG.exists() and LOG.stat().st_size > 2_000_000:          # keep the log small
            LOG.replace(LOG.with_name("sync.old.log"))
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    except OSError:
        pass


def sync_once(all_files=False, force=False, dry_run=False, out=None):
    """Run one sync with the saved settings. Every line goes to the log and to `out` (if given)."""
    lines = []

    def emit(line):
        log_line(line)
        lines.append(line)
        if out:
            out(line)

    if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 2 * 3600:
        emit("A sync is already running; skipped.")
        return {"error": "A sync is already running."}
    DATA.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(str(os.getpid()), encoding="utf-8")
    try:
        cfg = load_settings()
        emit(("Checking (nothing is sent)" if dry_run else "Sync") + " started " + time.strftime("%Y-%m-%d %H:%M"))
        try:
            res = dze_sync.run_sync(cfg, STATE, all_files=all_files, force=force, dry_run=dry_run, out=emit)
        except Exception as e:                                       # never crash silently in the background
            res = {"sent": 0, "unchanged": 0, "empty": 0, "problems": 0, "error": f"Unexpected error: {e}"}
        if res.get("error"):
            emit("  ! " + res["error"])
        if not dry_run:
            keep = [ln for ln in lines if not ln.startswith(time.strftime("%Y-"))][-300:]
            STATUS.write_text(json.dumps(dict(res, time=time.strftime("%Y-%m-%d %H:%M"), lines=keep)),
                              encoding="utf-8")
        return res
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- Windows schedule and install
def run_hidden(args):
    return subprocess.run(args, capture_output=True, text=True, creationflags=NO_WINDOW)


def installed_exe():
    return INSTALL_DIR / EXE_NAME


def install_self():
    """Copy the .exe to %LOCALAPPDATA%\\Programs and add a Start menu shortcut, so the schedule
    keeps working if the downloaded copy is moved or deleted. Returns the path to schedule."""
    if not FROZEN:
        return None
    if PACKAGED:                 # the Store installed it and made the Start menu entry
        return ALIAS
    me = Path(sys.executable).resolve()
    target = installed_exe()
    if me != target.resolve():
        INSTALL_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(me, target)
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');$s.TargetPath='{exe}';"
          "$s.WorkingDirectory='{dir}';$s.Description='{app}';$s.Save()").format(
        lnk=str(SHORTCUT).replace("'", "''"), exe=str(target).replace("'", "''"),
        dir=str(INSTALL_DIR).replace("'", "''"), app=APP)
    run_hidden(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps])
    return target


def task_command():
    if FROZEN:
        return f'"{install_self()}" --run'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pyw if pyw.exists() else sys.executable}" "{Path(__file__).resolve()}" --run'


def set_schedule(on, minutes):
    """Create or remove the scheduled task. Returns (ok, message)."""
    if not WINDOWS:
        return False, "Automatic sync is only set up on Windows."
    if not on:
        r = run_hidden(["schtasks", "/Delete", "/F", "/TN", TASK])
        return True, "Automatic sync is off." if r.returncode == 0 else "Automatic sync was already off."
    minutes = max(5, min(1439, int(minutes)))
    r = run_hidden(["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", str(minutes), "/TN", TASK,
                    "/TR", task_command()])
    if r.returncode:
        return False, "Couldn't set up the schedule: " + (r.stderr or r.stdout).strip()
    return True, f"Syncs automatically every {minutes} minutes while you're logged in."


def schedule_exists():
    return WINDOWS and run_hidden(["schtasks", "/Query", "/TN", TASK]).returncode == 0


# ---------------------------------------------------------------- updates
# GitHub builds the .exe whenever a new VERSION is pushed (tools/dze-sync/release.py) and keeps the
# newest on the "dze-sync" release, with version.json describing it.
REPO = "sifonick/Patch-Atlas"
UPDATE_URL = os.environ.get("PA_DZE_UPDATE_URL",
                            f"https://github.com/{REPO}/releases/download/dze-sync/version.json")
CHECK_EVERY = 3 * 3600          # background syncs look for an update at most this often


def version_tuple(v):
    try:
        return tuple(int(x) for x in str(v).strip().lstrip("v").split("."))
    except ValueError:
        return (0,)


def check_update(timeout=15):
    """The newest release's version.json if it's newer than this copy, else None. Never raises."""
    if PACKAGED:                 # Store copies are updated by the Store
        return None
    import urllib.request
    try:
        req = urllib.request.Request(UPDATE_URL, headers={"User-Agent": f"PatchAtlasDzeSync/{VERSION}",
                                                          "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            info = json.loads(r.read().decode("utf-8"))
    except Exception:
        return None
    st = read_json(UPDATE_STATE)
    st["checked"] = time.time()
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        UPDATE_STATE.write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass
    if version_tuple(info.get("version")) > version_tuple(VERSION) and info.get("url") and info.get("sha256"):
        return info
    return None


def download_update(info):
    """Download and check the new .exe. Returns its path, or raises with a reason."""
    import hashlib
    import urllib.request
    folder = DATA / "update"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"PatchAtlasDzeSync-{info['version']}.exe"
    req = urllib.request.Request(info["url"], headers={"User-Agent": f"PatchAtlasDzeSync/{VERSION}"})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=120) as r, open(target, "wb") as fh:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            fh.write(chunk)
    if h.hexdigest().lower() != str(info["sha256"]).lower():
        target.unlink(missing_ok=True)
        raise RuntimeError("the download was damaged (checksum didn't match); it'll try again later")
    return target


def apply_update(new_exe, restart=False):
    """Replace this .exe (and the installed copy, if that's a different file) with the new one.
    Windows won't overwrite a program while it runs, so a small hidden helper waits for this one to
    close, copies the new .exe into place and, with restart, opens it again."""
    if not FROZEN:
        raise RuntimeError("only the .exe updates itself; for the script, git pull instead")
    targets = [Path(sys.executable).resolve()]
    inst = installed_exe()
    if inst.exists() and inst.resolve() not in targets:
        targets.append(inst.resolve())
    lines = ["@echo off", "setlocal"]
    for n, t in enumerate(targets):
        lines += [f"set /a tries=0",
                  f":copy{n}",
                  f'copy /y "{new_exe}" "{t}" >nul 2>&1 && goto done{n}',
                  "set /a tries+=1",
                  f"if %tries% geq 60 goto done{n}",
                  "ping -n 2 127.0.0.1 >nul",
                  f"goto copy{n}",
                  f":done{n}"]
    if restart:
        lines.append(f'start "" "{targets[0]}"')
    lines.append('del "%~f0"')
    helper = DATA / "update" / "apply_update.cmd"
    helper.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    subprocess.Popen(["cmd", "/c", str(helper)], creationflags=NO_WINDOW | 0x00000008,   # + DETACHED_PROCESS
                     close_fds=True)
    return targets[0]


def cleanup_old_versions():
    if not FROZEN:
        return
    upd = DATA / "update"
    if upd.is_dir():
        for f in upd.glob("*.exe"):
            try:
                f.unlink()
            except OSError:
                pass


def background_update(emit):
    """Called by scheduled syncs: install a newer release quietly (it's used from the next run)."""
    cfg = load_settings()
    if not FROZEN or PACKAGED or not cfg.get("auto_update", True):
        return
    if time.time() - read_json(UPDATE_STATE).get("checked", 0) < CHECK_EVERY:
        return
    info = check_update()
    if not info:
        return
    try:
        apply_update(download_update(info))
        emit(f"  Downloaded version {info['version']} of the app; it's used from the next sync.")
    except Exception as e:
        emit(f"  ! Couldn't update the app to {info.get('version')}: {e}")


def open_path(p):
    p = str(p)
    if WINDOWS:
        os.startfile(p)
    else:
        webbrowser.open("file://" + p)


def site_url(cfg):
    base = (cfg.get("base_url") or f"https://{cfg.get('app') or 'dayz-mod-hq'}.bubbleapps.io").rstrip("/")
    return base + ("" if cfg.get("version") == "live" else "/version-test")


# ---------------------------------------------------------------- the window
def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    if WINDOWS:                                   # sharp text on high-DPI screens
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    cfg = load_settings()
    root = tk.Tk()
    root.title(f"{APP} {VERSION}")
    root.geometry("1060x720")
    root.minsize(940, 640)
    root.configure(bg=BG)
    icon = resource("icon.png")
    if icon:
        try:
            root.iconphoto(True, tk.PhotoImage(file=str(icon)))
        except tk.TclError:
            pass
    if WINDOWS:                                   # dark title bar to match (Windows 10 20H1+ / 11)
        try:
            import ctypes
            root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            on = ctypes.c_int(1)
            for attr in (20, 19):
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                    break
        except Exception:
            pass

    UI = "Segoe UI" if WINDOWS else "DejaVu Sans"
    MONO = "Consolas" if WINDOWS else "DejaVu Sans Mono"
    F = lambda size=10, weight="normal": (UI, size, weight)  # noqa: E731

    st = ttk.Style()
    try:
        st.theme_use("clam")                      # the only built-in theme that takes custom colours
    except tk.TclError:
        pass
    st.configure(".", background=SURFACE, foreground=INK, fieldbackground=FIELD, bordercolor=LINE,
                 lightcolor=SURFACE, darkcolor=SURFACE, troughcolor=BG, focuscolor=AMBER,
                 selectbackground=OLIVE, selectforeground=INK, insertcolor=INK, font=F())
    st.configure("Treeview", background=NAV, fieldbackground=NAV, foreground=INK, bordercolor=LINE, rowheight=30)
    st.map("Treeview", background=[("selected", OLIVE)], foreground=[("selected", "#ffffff")])
    st.configure("Treeview.Heading", background=NAV, foreground=MUTED, bordercolor=LINE, relief="flat",
                 font=F(9, "bold"), padding=(8, 6))
    st.map("Treeview.Heading", background=[("active", SURFACE)])
    st.configure("Vertical.TScrollbar", background=FIELD, troughcolor=NAV, bordercolor=NAV, arrowcolor=INK)
    st.configure("TCombobox", fieldbackground=FIELD, background=FIELD, foreground=INK, arrowcolor=INK,
                 bordercolor=LINE, padding=4)
    st.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", INK)],
           selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", INK)])
    st.configure("TSpinbox", fieldbackground=FIELD, background=FIELD, foreground=INK, arrowcolor=INK,
                 bordercolor=LINE, padding=4)
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", INK)
    root.option_add("*TCombobox*Listbox.selectBackground", OLIVE)

    # ---- small building blocks
    def label(parent, text="", size=10, colour=INK, weight="normal", bg=None, **kw):
        return tk.Label(parent, text=text, font=F(size, weight), fg=colour, bg=bg or parent["bg"],
                        anchor="w", justify="left", **kw)

    def card(parent, bg=SURFACE, line=LINE, **kw):
        return tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=line, highlightcolor=line, **kw)

    def button(parent, text, command, kind="plain", **kw):
        colours = {"plain": (SURFACE, INK, LINE, F(10)), "accent": (AMBER, AMBER_INK, AMBER_HI, F(10, "bold")),
                   "olive": (OLIVE, "#ffffff", OLIVE_HI, F(10, "bold")), "ghost": (parent["bg"], AMBER, parent["bg"], F(10))}
        bg, fg, hover, font = colours[kind]
        b = tk.Button(parent, text=text, command=command, font=font, bg=bg, fg=fg, activebackground=hover,
                      activeforeground=fg, disabledforeground=MUTED, relief="flat", bd=0, cursor="hand2",
                      padx=kw.pop("padx", 16), pady=kw.pop("pady", 7),
                      highlightthickness=1 if kind == "plain" else 0, highlightbackground=LINE, **kw)
        b.bind("<Enter>", lambda e: b.configure(bg=hover) if str(b["state"]) != "disabled" else None)
        b.bind("<Leave>", lambda e: b.configure(bg=bg))
        return b

    def entry(parent, var, show=""):
        return tk.Entry(parent, textvariable=var, show=show, font=F(10), bg=FIELD, fg=INK, insertbackground=INK,
                        relief="flat", highlightthickness=1, highlightbackground=LINE, highlightcolor=AMBER)

    def check(parent, text, var):
        return tk.Checkbutton(parent, text=text, variable=var, font=F(10), bg=parent["bg"], fg=INK,
                              activebackground=parent["bg"], activeforeground=INK, selectcolor=FIELD,
                              highlightthickness=0, bd=0, cursor="hand2")

    def radio(parent, text, var, value):
        return tk.Radiobutton(parent, text=text, variable=var, value=value, font=F(10), bg=parent["bg"], fg=INK,
                              activebackground=parent["bg"], activeforeground=INK, selectcolor=FIELD,
                              highlightthickness=0, bd=0, cursor="hand2")

    def log_view(parent, height=10):
        box = tk.Frame(parent, bg=NAV)
        t = tk.Text(box, height=height, wrap="none", font=(MONO, 9), bg=NAV, fg=SOFT, insertbackground=INK,
                    relief="flat", bd=0, padx=12, pady=8, highlightthickness=0)
        sb = ttk.Scrollbar(box, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set, state="disabled")
        sb.pack(side="right", fill="y")
        t.pack(side="left", fill="both", expand=True)
        for tag, colour in (("ok", GOOD), ("warn", AMBER), ("bad", BAD), ("muted", MUTED), ("head", INK)):
            t.tag_configure(tag, foreground=colour)
        t.tag_configure("head", font=(MONO, 9, "bold"))
        return box, t

    def log_tag(line):
        s = line.lstrip()
        if s.startswith("!"):
            return "bad"
        if s.startswith("?"):
            return "warn"
        if s.startswith("-") or s.startswith("(") or line[:2].isdigit():
            return "muted"
        if " -> " in line:
            return "ok"
        if s.startswith("Sent ") or s.startswith("Sync started") or s.startswith("Checking"):
            return "head"
        return None

    def log_write(t, line, clear=False):
        t.configure(state="normal")
        if clear:
            t.delete("1.0", "end")
        if line is not None:
            t.insert("end", line + "\n", log_tag(line) or ())
        t.see("end")
        t.configure(state="disabled")

    # ---- shared settings variables
    community = tk.StringVar(value=cfg.get("community", ""))
    key = tk.StringVar(value=cfg.get("sync_key", ""))
    version = tk.StringVar(value=cfg.get("version", "live") or "live")
    recursive = tk.BooleanVar(value=bool(cfg.get("recursive", True)))
    default_map = tk.StringVar(value=cfg.get("default_map", ""))
    auto = tk.BooleanVar(value=bool(cfg.get("auto", True)))
    interval = tk.StringVar(value=str(cfg.get("interval", 60)))
    auto_update = tk.BooleanVar(value=bool(cfg.get("auto_update", True)))

    # ---- layout: menu on the left, pages on the right
    nav = tk.Frame(root, bg=NAV, width=220)
    nav.pack(side="left", fill="y")
    nav.pack_propagate(False)
    tk.Frame(root, bg=LINE, width=1).pack(side="left", fill="y")
    content = tk.Frame(root, bg=BG)
    content.pack(side="left", fill="both", expand=True)
    content.rowconfigure(1, weight=1)
    content.columnconfigure(0, weight=1)

    brand = tk.Frame(nav, bg=NAV)
    brand.pack(fill="x", padx=16, pady=(20, 22))
    logo = resource("icon.png")
    shown_logo = False
    if logo:
        try:
            img = tk.PhotoImage(file=str(logo))
            if img.width() > 40:
                img = img.subsample(max(1, img.width() // 40))
            root._pa_icon = img                   # keep a reference so Tk doesn't drop it
            tk.Label(brand, image=img, bg=NAV).pack(side="left", padx=(0, 10))
            shown_logo = True
        except tk.TclError:
            pass
    if not shown_logo:
        tk.Label(brand, text="PA", font=F(12, "bold"), bg=AMBER, fg=AMBER_INK, width=3, height=1).pack(side="left", padx=(0, 10))
    words = tk.Frame(brand, bg=NAV)
    words.pack(side="left")
    label(words, "Patch Atlas", 13, INK, "bold").pack(anchor="w")
    label(words, "DZE Sync", 9, MUTED).pack(anchor="w")

    pages, nav_items = {}, {}
    current = {"page": None}

    def nav_item(name, title):
        row = tk.Frame(nav, bg=NAV, cursor="hand2")
        row.pack(fill="x", padx=10, pady=1)
        bar = tk.Frame(row, bg=NAV, width=3)
        bar.pack(side="left", fill="y")
        txt = label(row, title, 10, MUTED, bg=NAV, padx=12, pady=9)
        txt.pack(side="left", fill="x", expand=True)
        badge = tk.Label(row, text="", font=F(8, "bold"), bg=NAV, fg=AMBER_INK, padx=6)
        badge.pack(side="right", padx=8)
        for w in (row, txt, badge):
            w.bind("<Button-1>", lambda e, n=name: show(n))
            w.bind("<Enter>", lambda e, n=name: hover(n, True))
            w.bind("<Leave>", lambda e, n=name: hover(n, False))
        nav_items[name] = {"row": row, "bar": bar, "text": txt, "badge": badge}

    def paint_nav(name, bg):
        it = nav_items[name]
        for w in (it["row"], it["text"]):
            w.configure(bg=bg)
        if not it["badge"]["text"]:
            it["badge"].configure(bg=bg)

    def hover(name, on):
        if current["page"] != name:
            paint_nav(name, SURFACE if on else NAV)

    def set_badge(name, count):
        b = nav_items[name]["badge"]
        if count:
            b.configure(text=str(count), bg=AMBER)
        else:
            b.configure(text="", bg=nav_items[name]["row"]["bg"])

    def show(name):
        for n, it in nav_items.items():
            sel = n == name
            paint_nav(n, FIELD if sel else NAV)
            it["bar"].configure(bg=AMBER if sel else NAV)
            it["text"].configure(fg=INK if sel else MUTED, font=F(10, "bold" if sel else "normal"))
        current["page"] = name
        pages[name]["frame"].tkraise()
        if pages[name].get("on_show"):
            pages[name]["on_show"]()

    for name, title in (("dash", "Dashboard"), ("sheet", "Sheet check"), ("folders", "Folders"),
                        ("settings", "Settings"), ("log", "Activity log"), ("help", "Help"), ("about", "About")):
        nav_item(name, title)
    foot = tk.Frame(nav, bg=NAV)
    foot.pack(side="bottom", fill="x", padx=18, pady=16)
    tk.Frame(nav, bg=LINE, height=1).pack(side="bottom", fill="x", padx=14)
    links = tk.Frame(foot, bg=NAV)
    links.pack(anchor="w", pady=(0, 8))
    for text, url in (("Discord", DISCORD_URL), ("Buy me a coffee", COFFEE_URL)):
        if url:
            l_ = label(links, text, 9, AMBER, cursor="hand2")
            l_.pack(side="left", padx=(0, 12))
            l_.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))
    label(foot, f"Version {VERSION}", 9, MUTED).pack(anchor="w")
    label(foot, SLOGAN, 9, MUTED).pack(anchor="w")

    def page(name, title, subtitle=""):
        f = tk.Frame(content, bg=BG)
        f.grid(row=1, column=0, sticky="nsew")
        head = tk.Frame(f, bg=BG)
        head.pack(fill="x", padx=28, pady=(22, 14))
        left = tk.Frame(head, bg=BG)
        left.pack(side="left")
        label(left, title, 18, INK, "bold").pack(anchor="w")
        sub = label(left, subtitle, 9, MUTED)
        sub.pack(anchor="w")
        actions = tk.Frame(head, bg=BG)
        actions.pack(side="right")
        body = tk.Frame(f, bg=BG)
        body.pack(fill="both", expand=True, padx=28, pady=(0, 22))
        pages[name] = {"frame": f, "actions": actions, "body": body, "sub": sub}
        return body, actions, sub

    # ---- sync runner shared by the buttons
    lines = queue.Queue()
    busy_buttons = []
    state = {"busy": False}

    def gather():
        try:
            minutes = int(float(interval.get()))
        except ValueError:
            minutes = 60
        return {"community": community.get().strip(), "sync_key": key.get().strip(), "version": version.get(),
                "folders": [{"path": folder_tree.item(i, "values")[0], "type": folder_tree.item(i, "values")[1]}
                            for i in folder_tree.get_children()],
                "recursive": recursive.get(), "default_map": default_map.get(), "auto": auto.get(),
                "interval": max(15, min(1440, minutes)), "app": cfg.get("app", "dayz-mod-hq"),
                "base_url": cfg.get("base_url", ""), "auto_update": auto_update.get()}

    def save(quiet=False):
        new = gather()
        save_settings(new)
        cfg.update(new)
        ok, msg = set_schedule(new["auto"], new["interval"])
        toast(("Saved. " if ok else "Saved, but: ") + msg, ok)
        if FROZEN and not PACKAGED and new["auto"] and ok and Path(sys.executable).resolve() != installed_exe().resolve():
            toast(f"Installed with a Start menu shortcut, so you can delete the downloaded copy.", True)
        refresh_dash()
        if not ok and not quiet:
            messagebox.showwarning(APP, msg, parent=root)
        return new

    def start(**kw):
        if state["busy"]:
            return
        save(quiet=True)
        state["busy"] = True
        for b in busy_buttons:
            b.configure(state="disabled")
        log_write(dash_log, None, clear=True)
        show("dash")

        def work():
            sync_once(out=lines.put, **kw)
            lines.put(None)
        threading.Thread(target=work, daemon=True).start()

    def pump():
        try:
            while True:
                item = lines.get_nowait()
                if item is None:
                    state["busy"] = False
                    for b in busy_buttons:
                        b.configure(state="normal")
                    refresh_dash(keep_log=True)
                else:
                    log_write(dash_log, item)
        except queue.Empty:
            pass
        root.after(150, pump)

    toast_var = tk.StringVar()
    toast_label = tk.Label(content, textvariable=toast_var, font=F(9), bg=FIELD, fg=INK, padx=14, pady=8)

    def toast(text, ok=True):
        toast_var.set(text)
        toast_label.configure(fg=GOOD if ok else AMBER)
        toast_label.place(relx=1.0, rely=1.0, x=-24, y=-20, anchor="se")
        toast_label.lift()
        root.after(5000, lambda: toast_label.place_forget() if toast_var.get() == text else None)

    # ================================================================ Dashboard
    body, actions, dash_sub = page("dash", "Dashboard")
    b = button(actions, "Check files", lambda: start(dry_run=True))
    b.pack(side="left", padx=(0, 8))
    busy_buttons.append(b)
    b = button(actions, "Sync now", start, "accent", padx=24)
    b.pack(side="left")
    busy_buttons.append(b)

    stats = tk.Frame(body, bg=BG)
    stats.pack(fill="x")
    stat_cards = {}
    for i, (k, title) in enumerate((("last", "Last sync"), ("next", "Next sync"), ("placed", "On the map"),
                                    ("unmatched", "Need a row in your sheet"))):
        c = card(stats)
        c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 12, 0))
        stats.columnconfigure(i, weight=1, uniform="stat")
        inner = tk.Frame(c, bg=SURFACE)
        inner.pack(fill="both", expand=True, padx=16, pady=12)
        label(inner, title.upper(), 8, MUTED, "bold").pack(anchor="w")
        big = label(inner, "–", 18, INK, "bold")
        big.pack(anchor="w", pady=(4, 0))
        small = label(inner, "", 9, MUTED)
        small.pack(anchor="w")
        stat_cards[k] = {"card": c, "big": big, "small": small}

    types_row = tk.Frame(body, bg=BG)
    types_row.pack(fill="x", pady=(14, 0))

    logcard = card(body, bg=NAV)
    logcard.pack(fill="both", expand=True, pady=(14, 0))
    lh = tk.Frame(logcard, bg=NAV)
    lh.pack(fill="x", padx=14, pady=(10, 6))
    label(lh, "Latest sync", 10, INK, "bold").pack(side="left")
    button(lh, "Open full log", lambda: show("log"), "ghost", padx=0, pady=0).pack(side="right")
    tk.Frame(logcard, bg=LINE, height=1).pack(fill="x")
    box, dash_log = log_view(logcard)
    box.pack(fill="both", expand=True)

    def refresh_dash(keep_log=False):
        stt = last_status()
        site = "Live site" if version.get() == "live" else "Development (Main)"
        dash_sub.configure(text=f"{site}  ·  {len(folder_tree.get_children())} folders"
                                + (f"  ·  default map {default_map.get()}" if default_map.get() else ""))
        sched = schedule_exists()
        last = stat_cards["last"]
        if stt:
            last["big"].configure(text=stt.get("time", "?")[-5:])
            bad = stt.get("error") or stt.get("problems")
            last["small"].configure(text=("● " + (stt.get("error") or f"{stt.get('problems')} problems")) if bad
                                    else f"● All good · {stt.get('time', '')[:10]}", fg=BAD if bad else GOOD)
        else:
            last["big"].configure(text="Not yet")
            last["small"].configure(text="Press Sync now to start", fg=MUTED)
        nxt = stat_cards["next"]
        if sched and auto.get():
            try:
                mins = int(float(interval.get() or 60))
            except ValueError:
                mins = 60
            try:
                t = datetime.strptime(stt["time"], "%Y-%m-%d %H:%M") + timedelta(minutes=mins)
                while t < datetime.now():
                    t += timedelta(minutes=mins)
                nxt["big"].configure(text=t.strftime("%H:%M"))
            except (KeyError, ValueError):
                nxt["big"].configure(text="Soon")
            nxt["small"].configure(text=f"Every {mins} min, in the background", fg=MUTED)
        else:
            nxt["big"].configure(text="Off")
            nxt["small"].configure(text="Turn it on in Settings", fg=AMBER)
        types = stt.get("types") or {}
        placed = sum(v.get("placed", 0) for v in types.values()) or (stt.get("sent", 0) + stt.get("unchanged", 0))
        total = sum(v.get("files", 0) - v.get("empty", 0) for v in types.values())
        stat_cards["placed"]["big"].configure(text=str(placed) if stt else "–")
        stat_cards["placed"]["small"].configure(text=f"of {total} files with builds" if total else "")
        um = stt.get("unmatched", 0)
        u = stat_cards["unmatched"]
        u["big"].configure(text=str(um) if stt else "–", fg=AMBER if um else INK)
        u["small"].configure(text="See Sheet check" if um else "Every file has a row")
        u["card"].configure(highlightbackground=WARN_LINE if um else LINE)
        for w in types_row.winfo_children():
            w.destroy()
        for i, (t, v) in enumerate(sorted(types.items())):
            c = card(types_row)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 12, 0))
            types_row.columnconfigure(i, weight=1, uniform="type")
            inner = tk.Frame(c, bg=SURFACE)
            inner.pack(fill="x", padx=14, pady=10)
            tk.Frame(inner, bg=TYPE_COLOURS[i % len(TYPE_COLOURS)], width=8, height=8).pack(side="left", padx=(0, 10))
            txt = tk.Frame(inner, bg=SURFACE)
            txt.pack(side="left", fill="x")
            label(txt, t, 10, INK, "bold").pack(anchor="w")
            files = v.get("files", 0) - v.get("empty", 0)
            label(txt, f"{files} files · {v.get('placed', 0)} on the map"
                  + (f" · {v['unmatched']} need a row" if v.get("unmatched") else ""), 9, MUTED).pack(anchor="w")
        if not keep_log:
            log_write(dash_log, None, clear=True)
            for ln in stt.get("lines") or ["Nothing synced yet."]:
                log_write(dash_log, ln)

    # ================================================================ Sheet check
    body, actions, sheet_sub = page("sheet", "Sheet check",
                                    "Your .dze files compared with the rows in your linked Google Sheets")
    refresh_btn = button(actions, "Refresh", lambda: run_check())
    refresh_btn.pack(side="left")
    sheets_row = tk.Frame(body, bg=BG)
    sheets_row.pack(fill="x")
    chips = tk.Frame(body, bg=BG)
    chips.pack(fill="x", pady=(12, 10))
    tablecard = card(body, bg=NAV)
    tablecard.pack(fill="both", expand=True)
    tree_box = tk.Frame(tablecard, bg=NAV)
    tree_box.pack(fill="both", expand=True)
    check_tree = ttk.Treeview(tree_box, show="headings", selectmode="extended")
    tsb = ttk.Scrollbar(tree_box, orient="vertical", command=check_tree.yview)
    check_tree.configure(yscrollcommand=tsb.set)
    tsb.pack(side="right", fill="y")
    check_tree.pack(side="left", fill="both", expand=True)
    check_tree.tag_configure("odd", background=SURFACE)
    tfoot = tk.Frame(tablecard, bg=NAV)
    tfoot.pack(fill="x", padx=12, pady=8)
    hint = label(tfoot, "", 9, MUTED)
    hint.pack(side="left")
    button(tfoot, "Copy all names", lambda: copy_names(all_rows=True), "accent").pack(side="right")
    button(tfoot, "Copy selected", lambda: copy_names(all_rows=False)).pack(side="right", padx=8)

    chk = {"data": read_json(CHECK), "tab": "no_row", "loaded": False}
    TABS = (("no_row", "Files with no row"), ("no_file", "Rows with no file"),
            ("renamed", "Matched with a different name"))
    COLUMNS = {
        "no_row": (("file", "File", 300), ("type", "Type", 110), ("closest", "Closest row (a guess)", 260),
                   ("why", "Why it didn't match", 160)),
        "no_file": (("task", "Row in the sheet", 320), ("type", "Type", 120), ("sheet", "Sheet", 260)),
        "renamed": (("file", "File", 300), ("task", "Matched to row", 280), ("sheet", "Sheet", 200)),
    }
    HINTS = {"no_row": "Add these as rows in your sheet (Copy all names), then press Refresh.",
             "no_file": "Rows no .dze file matches: check the spelling, or save the build with this name.",
             "renamed": "These work. Make the names the same if you want them tidy."}
    chip_buttons = {}

    def paint_chips():
        d = chk["data"]
        for k, title in TABS:
            n = len(d.get(k, []))
            sel = k == chk["tab"]
            chip_buttons[k].configure(text=f"{title}  ·  {n}", bg=AMBER if sel else BG, fg=AMBER_INK if sel else SOFT,
                                      font=F(9, "bold" if sel else "normal"),
                                      activebackground=AMBER_HI if sel else SURFACE)

    for k, title in TABS:
        cb = tk.Button(chips, text=title, relief="flat", bd=0, padx=14, pady=5, cursor="hand2",
                       highlightthickness=1, highlightbackground=LINE, command=lambda k=k: pick_tab(k))
        cb.pack(side="left", padx=(0, 8))
        chip_buttons[k] = cb

    def pick_tab(k):
        chk["tab"] = k
        fill_table()

    def fill_table():
        k, d = chk["tab"], chk["data"]
        cols = COLUMNS[k]
        check_tree.delete(*check_tree.get_children())
        check_tree.configure(columns=[c[0] for c in cols])
        for cid, title, width in cols:
            check_tree.heading(cid, text=title, anchor="w")
            check_tree.column(cid, width=width, anchor="w", stretch=True)
        for i, row in enumerate(d.get(k, [])):
            vals = [row.get(cid, "") or ("No close match" if cid == "closest" else "") for cid, _, _ in cols]
            check_tree.insert("", "end", values=vals, tags=("odd",) if i % 2 else ())
        hint.configure(text=d.get("error") or HINTS[k], fg=BAD if d.get("error") else MUTED)
        paint_chips()

    def fill_sheets():
        for w in sheets_row.winfo_children():
            w.destroy()
        d = chk["data"]
        when = d.get("checked", "")
        sheet_sub.configure(text="Your .dze files compared with the rows in your linked Google Sheets"
                                 + (f"  ·  checked {when}" if when else ""))
        sheets = d.get("sheets") or []
        if not sheets:
            label(sheets_row, "No linked sheets yet. Link one on Patch Atlas › Settings › Sheets."
                  if d.get("checked") else "Press Refresh to compare your files with your sheets.", 10, MUTED).pack(anchor="w")
            return
        stale = []
        for i, s in enumerate(sheets[:4]):
            c = card(sheets_row)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            sheets_row.columnconfigure(i, weight=1, uniform="sheet")
            inner = tk.Frame(c, bg=SURFACE)
            inner.pack(fill="x", padx=12, pady=9)
            tk.Label(inner, text="S", font=F(9, "bold"), bg="#1e8e4f", fg="#ffffff", width=2).pack(side="left", padx=(0, 10))
            txt = tk.Frame(inner, bg=SURFACE)
            txt.pack(side="left", fill="x", expand=True)
            label(txt, s["name"], 10, INK, "bold").pack(anchor="w")
            when_s, old = synced_text(s.get("synced", ""))
            if old:
                stale.append(s["name"])
            meta = " · ".join(x for x in ((s["rows"] + " rows") if s.get("rows") else "", when_s) if x)
            label(txt, meta, 9, AMBER if old else MUTED).pack(anchor="w")
            if s.get("url"):
                button(inner, "Open ↗", lambda u=s["url"]: webbrowser.open(u), "ghost", padx=4, pady=0).pack(side="right")
        if len(sheets) > 4:
            label(sheets_row, f"+{len(sheets) - 4} more", 9, MUTED).grid(row=1, column=0, sticky="w", pady=(4, 0))
        if stale:
            warn = tk.Frame(sheets_row, bg=WARN_BG, highlightthickness=1, highlightbackground=WARN_LINE)
            warn.grid(row=2, column=0, columnspan=max(1, min(4, len(sheets))), sticky="we", pady=(10, 0))
            msg = label(warn, f"{', '.join(stale)} last synced to Patch Atlas over a day ago, so rows added to "
                        "the sheet since then show as missing here. Sync them on Patch Atlas › Settings › Sheets, "
                        "then press Refresh.", 9, "#d8d2bf", bg=WARN_BG)
            msg.pack(side="left", fill="x", expand=True, padx=12, pady=8)
            msg.bind("<Configure>", lambda e, m=msg: m.configure(wraplength=max(200, e.width - 4)))
            button(warn, "Open Patch Atlas", lambda: webbrowser.open(site_url(gather())), "ghost",
                   padx=12, pady=0).pack(side="right")

    def synced_text(stamp):
        """("synced 25 Nov 22:05", True if over a day old) for a sheet's last-synced time."""
        try:
            t = datetime.strptime(stamp.strip(), "%Y-%m-%d %H:%M")
        except ValueError:
            return (("synced " + stamp) if stamp else ""), False
        old = datetime.now() - t > timedelta(hours=24)
        if t.date() == datetime.now().date():
            return "synced today " + t.strftime("%H:%M"), old
        return "synced " + t.strftime("%d %b %H:%M").lstrip("0"), old

    def run_check():
        if state.get("checking"):
            return
        state["checking"] = True
        refresh_btn.configure(state="disabled", text="Checking…")
        current_cfg = dict(cfg, **gather())

        def work():
            try:
                res = dze_sync.sheet_check(current_cfg)
            except Exception as e:
                res = {"error": f"Unexpected error: {e}", "sheets": [], "no_row": [], "no_file": [], "renamed": []}
            res["checked"] = time.strftime("%Y-%m-%d %H:%M")
            root.after(0, lambda: check_done(res))
        threading.Thread(target=work, daemon=True).start()

    def check_done(res):
        state["checking"] = False
        refresh_btn.configure(state="normal", text="Refresh")
        chk["data"] = res
        if not res.get("error"):
            try:
                DATA.mkdir(parents=True, exist_ok=True)
                CHECK.write_text(json.dumps(res), encoding="utf-8")
            except OSError:
                pass
        set_badge("sheet", len(res.get("no_row", [])))
        fill_sheets()
        fill_table()

    def copy_names(all_rows):
        k = chk["tab"]
        rows = chk["data"].get(k, [])
        if all_rows:
            names = [r.get("name") or r.get("task") or r.get("file") for r in rows]
        else:
            idx = [check_tree.index(i) for i in check_tree.selection()]
            names = [(rows[i].get("name") or rows[i].get("task") or rows[i].get("file")) for i in idx if i < len(rows)]
        names = [n for n in names if n]
        if not names:
            return toast("Nothing to copy: pick a row first." if not all_rows else "The list is empty.", False)
        root.clipboard_clear()
        root.clipboard_append("\n".join(names))
        toast(f"Copied {len(names)} name{'s' if len(names) != 1 else ''}. Paste them into your sheet.", True)

    def sheet_on_show():
        if not chk["loaded"]:
            chk["loaded"] = True
            run_check()
    pages["sheet"]["on_show"] = sheet_on_show

    # ================================================================ Folders
    body, actions, _ = page("folders", "Folders", "Each folder of .dze files and its build type on the map")
    button(actions, "Save", lambda: save(), "olive").pack(side="left")
    fc = card(body, bg=NAV)
    fc.pack(fill="both", expand=True)
    folder_tree = ttk.Treeview(fc, columns=("folder", "type"), show="headings", height=8)
    folder_tree.heading("folder", text="Folder", anchor="w")
    folder_tree.heading("type", text="Build type (its switch on the map)", anchor="w")
    folder_tree.column("folder", width=520, anchor="w")
    folder_tree.column("type", width=220, anchor="w")
    folder_tree.pack(fill="both", expand=True)
    for f in cfg["folders"]:
        folder_tree.insert("", "end", values=(f["path"], f["type"]))

    def add_folder():
        p = filedialog.askdirectory(title="Choose a folder of .dze files", mustexist=True, parent=root)
        if not p:
            return
        p = os.path.normpath(p)
        default = dze_sync.folder_entries({"folders": [p]})[0][1]
        t = simpledialog.askstring("Build type", "What type of builds are in this folder?\n"
                                   "(This is the name of its switch on the map, e.g. Builds, Prefabs, Roadblocks.)",
                                   initialvalue=default, parent=root)
        if t is not None:
            folder_tree.insert("", "end", values=(p, t.strip() or default))

    def change_type():
        sel = folder_tree.selection()
        if not sel:
            return messagebox.showinfo(APP, "Pick a folder in the list first.", parent=root)
        p, t = folder_tree.item(sel[0], "values")
        n = simpledialog.askstring("Build type", "Build type for\n" + p, initialvalue=t, parent=root)
        if n:
            folder_tree.item(sel[0], values=(p, n.strip()))

    def remove_folder():
        for s_ in folder_tree.selection():
            folder_tree.delete(s_)

    fb = tk.Frame(body, bg=BG)
    fb.pack(fill="x", pady=(12, 0))
    button(fb, "Add folder…", add_folder).pack(side="left")
    button(fb, "Change type…", change_type).pack(side="left", padx=8)
    button(fb, "Remove", remove_folder).pack(side="left")
    check(fb, "Include subfolders", recursive).pack(side="right")
    mf = tk.Frame(body, bg=BG)
    mf.pack(fill="x", pady=(14, 0))
    label(mf, "Map for files that don't say which map they're on", 10, SOFT).pack(side="left")
    ttk.Combobox(mf, textvariable=default_map, values=MAPS, width=14, state="readonly").pack(side="left", padx=10)

    # ================================================================ Settings
    body, actions, _ = page("settings", "Settings", "Your Patch Atlas community and how often to sync")
    button(actions, "Save", lambda: save(), "olive").pack(side="left")
    acc = card(body)
    acc.pack(fill="x")
    ai = tk.Frame(acc, bg=SURFACE)
    ai.pack(fill="x", padx=18, pady=14)
    label(ai, "PATCH ATLAS", 8, AMBER, "bold").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
    label(ai, "Community ID", 10, SOFT).grid(row=1, column=0, sticky="w", pady=5)
    entry(ai, community).grid(row=1, column=1, columnspan=2, sticky="we", padx=(14, 0), pady=5, ipady=4)
    label(ai, "DZE sync key", 10, SOFT).grid(row=2, column=0, sticky="w", pady=5)
    key_entry = entry(ai, key, show="•")
    key_entry.grid(row=2, column=1, sticky="we", padx=(14, 0), pady=5, ipady=4)
    show_key = tk.BooleanVar(value=False)
    tk.Checkbutton(ai, text="Show", variable=show_key, font=F(9), bg=SURFACE, fg=MUTED, selectcolor=FIELD,
                   activebackground=SURFACE, activeforeground=INK, bd=0, highlightthickness=0,
                   command=lambda: key_entry.config(show="" if show_key.get() else "•")).grid(row=2, column=2, padx=(10, 0))
    label(ai, "Site", 10, SOFT).grid(row=3, column=0, sticky="w", pady=5)
    vf = tk.Frame(ai, bg=SURFACE)
    vf.grid(row=3, column=1, columnspan=2, sticky="w", padx=(14, 0))
    radio(vf, "Live site", version, "live").pack(side="left")
    radio(vf, "Development (Main)", version, "test").pack(side="left", padx=16)
    label(ai, "Both are on Patch Atlas › Settings › Sheets › DZE build sync.", 9, MUTED).grid(
        row=4, column=1, columnspan=2, sticky="w", padx=(14, 0), pady=(2, 0))
    ai.columnconfigure(1, weight=1)

    sc = card(body)
    sc.pack(fill="x", pady=(14, 0))
    si = tk.Frame(sc, bg=SURFACE)
    si.pack(fill="x", padx=18, pady=14)
    label(si, "AUTOMATIC SYNC", 8, AMBER, "bold").pack(anchor="w", pady=(0, 8))
    row = tk.Frame(si, bg=SURFACE)
    row.pack(fill="x")
    check(row, "Sync automatically every", auto).pack(side="left")
    ttk.Spinbox(row, from_=15, to=1440, increment=15, textvariable=interval, width=6).pack(side="left", padx=8)
    label(row, "minutes, in the background (no window opens)", 10, SOFT).pack(side="left")
    if not PACKAGED:             # the Store keeps Store copies up to date
        check(si, "Install new versions of this app automatically", auto_update).pack(anchor="w", pady=(8, 0))

    adv = card(body)
    adv.pack(fill="x", pady=(14, 0))
    advi = tk.Frame(adv, bg=SURFACE)
    advi.pack(fill="x", padx=18, pady=14)
    label(advi, "MORE", 8, AMBER, "bold").pack(anchor="w", pady=(0, 8))
    arow = tk.Frame(advi, bg=SURFACE)
    arow.pack(fill="x")

    def send_all():
        if messagebox.askyesno(APP, "Send every .dze file again, even ones that haven't changed?", parent=root):
            start(all_files=True)
    b = button(arow, "Send everything again", send_all)
    b.pack(side="left")
    busy_buttons.append(b)
    label(arow, "Use this after a map's calibration changes on Patch Atlas.", 9, MUTED).pack(side="left", padx=12)

    # ================================================================ Activity log
    body, actions, _ = page("log", "Activity log", f"Every sync, newest at the bottom  ·  {LOG}")
    lc = card(body, bg=NAV)
    lc.pack(fill="both", expand=True)
    box, full_log = log_view(lc, 20)
    box.pack(fill="both", expand=True)

    def load_log():
        log_write(full_log, None, clear=True)
        try:
            text = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-600:]
        except OSError:
            text = ["There's no log yet; it starts with the first sync."]
        for ln in text:
            log_write(full_log, ln)
    button(actions, "Refresh", load_log).pack(side="left", padx=(0, 8))
    button(actions, "Open log file", lambda: open_path(LOG) if LOG.exists() else toast("No log yet.", False)).pack(side="left")
    pages["log"]["on_show"] = load_log

    # ================================================================ Help
    body, actions, _ = page("help", "Help", "How the sync works and what to do when something's missing")
    HELP = (
        ("Getting started",
         "1.  Copy your community ID and DZE sync key from Patch Atlas › Settings › Sheets › DZE build sync, "
         "into Settings here.\n"
         "2.  In Folders, add each folder of .dze files and give it a build type (Builds, Prefabs, Roadblocks…). "
         "The build type is the name of its switch on the map.\n"
         "3.  Press Save, then Sync now. After that it syncs by itself in the background."),
        ("A build isn't on the map",
         "Every .dze file needs a row with the same name in your linked Google Sheet. Small differences are fine: "
         "capitals, spaces, _ and -, the .dze ending, 02 = 2 and small typos. Numbers must match exactly. "
         "Sheet check lists every file without a row, so you can copy the names into your sheet."),
        ("A pin is in the wrong place",
         "Pins someone moved by hand on the map are never moved by the sync. If a map's calibration was "
         "changed on Patch Atlas, use Settings › Send everything again."),
        ("Prefabs and empty saves",
         "Prefabs are saved around their building, so only their object count is sent and they show on every "
         "building of that kind. Empty saves (no objects) are skipped."),
    )
    for title, text in HELP:
        c = card(body)
        c.pack(fill="x", pady=(0, 10))
        inner = tk.Frame(c, bg=SURFACE)
        inner.pack(fill="x", padx=18, pady=12)
        label(inner, title, 11, INK, "bold").pack(anchor="w")
        msg = label(inner, text, 10, SOFT)
        msg.pack(anchor="w", fill="x", pady=(4, 0))
        msg.bind("<Configure>", lambda e, m=msg: m.configure(wraplength=max(200, e.width - 4)))
    hb = tk.Frame(body, bg=BG)
    hb.pack(fill="x", pady=(4, 0))
    button(hb, "Open the log", lambda: show("log")).pack(side="left")
    button(hb, "Open Patch Atlas", lambda: webbrowser.open(site_url(gather()))).pack(side="left", padx=8)
    button(hb, "Open the data folder", lambda: (DATA.mkdir(parents=True, exist_ok=True), open_path(DATA))).pack(side="left")

    # ================================================================ About
    body, actions, _ = page("about", "About")
    top = card(body)
    top.pack(fill="x")
    ti = tk.Frame(top, bg=SURFACE)
    ti.pack(fill="x", padx=22, pady=20)
    big_logo = resource("logo.png")
    if big_logo:
        try:
            limg = tk.PhotoImage(file=str(big_logo))
            root._pa_logo = limg
            tk.Label(ti, image=limg, bg=SURFACE).pack(side="left", padx=(0, 20))
        except tk.TclError:
            pass
    at = tk.Frame(ti, bg=SURFACE)
    at.pack(side="left")
    label(at, APP, 15, INK, "bold").pack(anchor="w")
    label(at, f"Version {VERSION}", 22, AMBER, "bold").pack(anchor="w", pady=(2, 0))
    label(at, f"Built {BUILT}  ·  {SLOGAN}", 9, MUTED).pack(anchor="w")
    urow = tk.Frame(ti, bg=SURFACE)
    urow.pack(side="right", anchor="n")
    update_status = label(urow, "", 9, MUTED, bg=SURFACE)
    if PACKAGED:
        update_status.configure(text="Updates come from the Microsoft Store.")
    else:
        button(urow, "Check for updates", lambda: look_for_update(manual=True)).pack(anchor="e")
    update_status.pack(anchor="e", pady=(6, 0))
    grid = tk.Frame(body, bg=BG)
    grid.pack(fill="x", pady=(14, 0))
    grid.columnconfigure(0, weight=1, uniform="about")
    grid.columnconfigure(1, weight=1, uniform="about")
    info = card(grid)
    info.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
    ii = tk.Frame(info, bg=SURFACE)
    ii.pack(fill="x", padx=18, pady=14)
    label(ii, "THIS COMPUTER", 8, AMBER, "bold").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
    about_vals = {}
    for r_, (k, title) in enumerate((("site", "Site"), ("community", "Community ID"), ("sched", "Automatic sync"),
                                     ("data", "Data folder")), start=1):
        label(ii, title, 9, MUTED).grid(row=r_, column=0, sticky="nw", pady=3)
        v = label(ii, "", 9, SOFT)
        v.grid(row=r_, column=1, sticky="w", padx=(14, 0), pady=3)
        about_vals[k] = v
    about_vals["data"].configure(text=str(DATA), fg=AMBER, cursor="hand2", wraplength=300)
    about_vals["data"].bind("<Button-1>", lambda e: (DATA.mkdir(parents=True, exist_ok=True), open_path(DATA)))
    new = card(grid)
    new.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
    ni = tk.Frame(new, bg=SURFACE)
    ni.pack(fill="x", padx=18, pady=14)
    label(ni, f"WHAT'S NEW IN {VERSION}", 8, AMBER, "bold").pack(anchor="w", pady=(0, 8))
    for item in WHATS_NEW:
        w = label(ni, "•  " + item, 9, SOFT, wraplength=360)
        w.pack(anchor="w", pady=2)

    comm = card(body)
    comm.pack(fill="x", pady=(14, 0))
    ci = tk.Frame(comm, bg=SURFACE)
    ci.pack(fill="x", padx=18, pady=14)
    ct = tk.Frame(ci, bg=SURFACE)
    ct.pack(side="left", fill="x", expand=True)
    label(ct, "COMMUNITY", 8, AMBER, "bold").pack(anchor="w", pady=(0, 6))
    label(ct, "Questions, ideas or a bug? Come and say hello on the Patch Atlas Discord."
          + ("\nIf Patch Atlas saves you time, you can buy me a coffee to help keep it running." if COFFEE_URL else ""),
          10, SOFT).pack(anchor="w")
    cb_ = tk.Frame(ci, bg=SURFACE)
    cb_.pack(side="right")
    if COFFEE_URL:
        button(cb_, "☕  Buy me a coffee", lambda: webbrowser.open(COFFEE_URL), "accent").pack(side="right")
    discord_btn = button(cb_, "Join the Discord", lambda: webbrowser.open(DISCORD_URL))
    discord_btn.configure(bg="#5865F2", fg="#ffffff", activebackground="#4752c4", activeforeground="#ffffff",
                          highlightthickness=0, font=F(10, "bold"))
    discord_btn.bind("<Enter>", lambda e: discord_btn.configure(bg="#4752c4"))
    discord_btn.bind("<Leave>", lambda e: discord_btn.configure(bg="#5865F2"))
    discord_btn.pack(side="right", padx=(0, 8) if COFFEE_URL else 0)

    def about_on_show():
        about_vals["site"].configure(text="Live site" if version.get() == "live" else "Development (Main)")
        about_vals["community"].configure(text=community.get() or "Not set")
        about_vals["sched"].configure(text=(f"On, every {interval.get()} min" if schedule_exists() else "Off"))
    pages["about"]["on_show"] = about_on_show

    # ================================================================ updates
    banner = tk.Frame(content, bg=WARN_BG, highlightthickness=1, highlightbackground=WARN_LINE)
    banner_text = label(banner, "", 10, "#e8dfc4", bg=WARN_BG)
    banner_text.pack(side="left", padx=16, pady=10, fill="x", expand=True)
    banner_btns = tk.Frame(banner, bg=WARN_BG)
    banner_btns.pack(side="right", padx=12)
    upd = {"info": None, "busy": False}

    def offer_update(info):
        upd["info"] = info
        notes = "; ".join(info.get("notes") or [])
        banner_text.configure(text=f"Version {info['version']} is ready." + (f"  New: {notes}" if notes else ""),
                              wraplength=560)
        for w in banner_btns.winfo_children():
            w.destroy()
        if FROZEN:
            button(banner_btns, "Update and restart", install_update, "accent").pack(side="left")
            button(banner_btns, "Later", lambda: banner.grid_remove(), "ghost", padx=10).pack(side="left", padx=(6, 0))
        else:
            label(banner_btns, "Run git pull to update this script.", 9, MUTED, bg=WARN_BG).pack(side="left")
        banner.grid(row=0, column=0, sticky="we", padx=28, pady=(14, 0))
        update_status.configure(text=f"Version {info['version']} is available.", fg=AMBER)

    def look_for_update(manual=False):
        if upd["busy"]:
            return
        upd["busy"] = True
        if manual:
            update_status.configure(text="Checking…", fg=MUTED)

        def work():
            info = check_update()
            root.after(0, lambda: found(info))

        def found(info):
            upd["busy"] = False
            if info:
                offer_update(info)
            elif manual:
                update_status.configure(text="You have the newest version.", fg=GOOD)
        threading.Thread(target=work, daemon=True).start()

    def install_update():
        info = upd["info"]
        if not info or upd["busy"]:
            return
        upd["busy"] = True
        banner_text.configure(text=f"Downloading version {info['version']}…")
        for w in banner_btns.winfo_children():
            w.configure(state="disabled")

        def work():
            try:
                new_exe = download_update(info)
                root.after(0, lambda: restart(new_exe))
            except Exception as e:
                msg = str(e)
                root.after(0, lambda: failed(msg))

        def restart(new_exe):
            save(quiet=True)          # keep any unsaved settings
            try:
                apply_update(new_exe, restart=True)
            except Exception as e:
                return failed(str(e))
            root.destroy()

        def failed(msg):
            upd["busy"] = False
            banner_text.configure(text=f"Couldn't update: {msg}")
            for w in banner_btns.winfo_children():
                w.configure(state="normal")
        threading.Thread(target=work, daemon=True).start()

    # ---- start
    set_badge("sheet", len(chk["data"].get("no_row", [])))
    fill_sheets()
    fill_table()
    refresh_dash()
    if not CFG.exists():
        show("settings")
        toast("Welcome! Fill in your community ID and sync key, add your folders, then press Save.", True)
        if (here() / "config.json").exists():
            toast("Settings were copied from the old config.json; check them and press Save.", True)
    else:
        show("dash")
    pump()
    root.after(1500, look_for_update)
    root.mainloop()


def main():
    if "--run" in sys.argv:
        cleanup_old_versions()
        res = sync_once()
        background_update(log_line)
        return 1 if res.get("error") or (res.get("problems") and not res.get("sent")) else 0
    if "--version" in sys.argv:
        print(f"{APP} {VERSION}")
        return 0
    cleanup_old_versions()
    gui()
    return 0


if __name__ == "__main__":
    sys.exit(main())
