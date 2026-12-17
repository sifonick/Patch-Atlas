"""Patch Atlas Map Exporter - the window.

A friendly front end for Export-Map.ps1 (and through it build_atlas_pack.py). It does not
export anything itself: it finds the DayZ Server and the map's mods, builds the same command
you would type for Start-Map-Export.bat, runs it, and turns its output into a progress bar,
a log and a "your pack is ready" panel.

Start it with "Open Map Exporter.bat" in the folder above, or: pyw -3 map_exporter_gui.py
Needs Python 3 with tkinter (the python.org installer includes it).
"""
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

APP = "Patch Atlas Map Exporter"
HERE = Path(__file__).resolve().parent            # tools/MapExporter/gui
TOOL = HERE.parent                                # tools/MapExporter
EXPORT_PS1 = TOOL / "Export-Map.ps1"
WINDOWS = os.name == "nt"
DATA = Path(os.environ.get("APPDATA") or Path.home()) / "PatchAtlas" / "MapExporter"
SETTINGS = DATA / "gui-settings.json"
SITE_URL = "https://patch-atlas.com"
HELP_URL = "https://github.com/sifonick/Patch-Atlas/blob/main/tools/MapExporter/README.md"
NO_WINDOW = 0x08000000 if WINDOWS else 0
# Windows groups taskbar buttons, pins and jump lists by this ID, so the app never shares
# a button or icon with Python or the DZE Sync app. Keep it the same in a Store package.
APP_ID = "PatchAtlas.MapExporter"

# Maps that ship with the DayZ server (DLC maps included, so no mod is needed).
OFFICIAL = {"chernarusplus": "Chernarus", "enoch": "Livonia", "sakhal": "Sakhal", "nasdara": "Nasdara"}

# Patch Atlas brand: the website's colour variables (same as the DZE Sync app)
BG, NAV, SURFACE, FIELD, LINE = "#0f1114", "#13161a", "#1a1e23", "#23282e", "#323840"
INK, SOFT, MUTED = "#e6e8df", "#c9ccc2", "#9aa092"
OLIVE, OLIVE_HI, AMBER, AMBER_HI, AMBER_INK = "#6b7c3e", "#7d9149", "#e5a830", "#f0b94a", "#0f1114"
HIGHLIGHT, GOOD, BAD = "#b5c97c", "#8fbf5a", "#e0705c"
SLOGAN = "Map it. Find it. Ship it."

STAGES = ["Start server", "Heights", "Objects", "Roads & surfaces", "Sat screenshots", "Build pack"]
CAPTURE, PACK = 4, 5          # STAGES index of the screenshot pass and of the pack build


# ---------------------------------------------------------------- settings
def load_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(cfg):
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except Exception:
        pass


# ---------------------------------------------------------------- finding things
def steam_libraries():
    """Every Steam library folder (the steamapps parent), main install first."""
    roots = []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base:
            roots.append(Path(base) / "Steam")
    if WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                roots.insert(0, Path(winreg.QueryValueEx(k, "SteamPath")[0]))
        except Exception:
            pass
    libs = []
    for r in roots:
        vdf = r / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            libs.append(r)
            try:
                for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
                    libs.append(Path(m.group(1).replace("\\\\", "\\")))
            except OSError:
                pass
    out, seen = [], set()
    for lib in libs:
        key = str(lib).lower().rstrip("\\/")
        if key not in seen and (lib / "steamapps").is_dir():
            seen.add(key)
            out.append(lib)
    return out


def find_server():
    for lib in steam_libraries():
        p = lib / "steamapps" / "common" / "DayZServer"
        if (p / "DayZServer_x64.exe").exists():
            return str(p)
    return ""


def workshop_folders(server=""):
    """Folders that hold Steam Workshop mods for DayZ (app 221100)."""
    found = [lib / "steamapps" / "workshop" / "content" / "221100" for lib in steam_libraries()]
    if server:   # the library the server is in, even if Steam's config wasn't readable
        found.insert(0, Path(server).parent.parent / "workshop" / "content" / "221100")
    out, seen = [], set()
    for f in found:
        if f.is_dir() and str(f).lower() not in seen:
            seen.add(str(f).lower())
            out.append(f)
    return out


def mod_name(folder):
    """The mod's display name from meta.cpp / mod.cpp, else the folder name."""
    folder = Path(folder)
    for fn in ("meta.cpp", "mod.cpp"):
        p = folder / fn
        try:
            m = re.search(r'^\s*name\s*=\s*"([^"]+)"', p.read_text(encoding="utf-8", errors="ignore"), re.M)
            if m and m.group(1).strip():
                return m.group(1).strip()
        except OSError:
            pass
    return folder.name


def addons_dir(folder):
    for name in ("addons", "Addons", "AddOns", "ADDONS"):
        p = Path(folder) / name
        if p.is_dir():
            return p
    return None


def _cstr(f):
    b = bytearray()
    while len(b) < 1024:
        c = f.read(1)
        if not c or c == b"\0":
            break
        b += c
    return b.decode("latin-1")


def pbo_names(path, limit=200000):
    """File names in a .pbo's header (the header is plain text, so no unpacking needed)."""
    names = []
    try:
        with open(path, "rb") as f:
            first = True
            while len(names) < limit:
                name = _cstr(f)
                hdr = f.read(20)
                if len(hdr) < 20:
                    break
                if not name:
                    if first and struct.unpack("<I", hdr[:4])[0] == 0x56657273:   # 'Vers' header extension
                        while _cstr(f):
                            _cstr(f)
                        first = False
                        continue
                    break
                first = False
                names.append(name)
    except OSError:
        pass
    return names


def detect_worlds(folder):
    """World names a map mod carries: the names of its .wrp terrain files."""
    worlds = []
    add = addons_dir(folder)
    if not add:
        return worlds
    for pbo in sorted(add.glob("*.pbo")):
        for n in pbo_names(pbo):
            if n.lower().endswith(".wrp"):
                w = re.split(r"[\\/]", n)[-1][:-4].lower()
                if w and w not in worlds:
                    worlds.append(w)
    return worlds


def find_python():
    """The Python that Export-Map.ps1 will use for the pack builder: py -3, else python."""
    for cmd in (["py", "-3"], ["python"]):
        if shutil.which(cmd[0]):
            return cmd
    return [sys.executable]


# ---------------------------------------------------------------- progress
class Progress:
    """Turns the exporter's log lines into a stage and an overall fraction."""
    RX = [
        (re.compile(r"Exporting '"), 0, None),
        (re.compile(r"Satellite image: taking top-down screenshots"), CAPTURE, 0.0),
        (re.compile(r"\d+ shots of [\d.]+ m cover the area"), CAPTURE, 0.01),
        (re.compile(r"Calibrat"), CAPTURE, 0.02),
        (re.compile(r"(\d+)/(\d+) shots \("), CAPTURE, "shots"),
        (re.compile(r"Satellite screenshots: done|Satellite screenshots not finished"), CAPTURE, 1.0),
        (re.compile(r"Starting export of"), 1, None),
        (re.compile(r"Heights rows (\d+)/(\d+)"), 1, "frac"),
        (re.compile(r"Objects: scanning"), 2, None),
        (re.compile(r"Objects rows (\d+)/(\d+)"), 2, "frac"),
        (re.compile(r"Surfaces: \d+ block rows"), 3, None),
        (re.compile(r"Surface block rows (\d+)/(\d+)"), 3, "frac"),
        (re.compile(r"Raw export ready"), "raw", 0.0),
        (re.compile(r"Terrain: reading heights"), PACK, 0.04),
        (re.compile(r"Terrain: \d+ tiles"), PACK, 0.12),
        (re.compile(r"Objects: reading"), PACK, 0.18),
        (re.compile(r"Roads: tile (\d+)/(\d+)"), PACK, "roads"),
        (re.compile(r"Roads: tracing"), PACK, 0.45),
        (re.compile(r"Road pieces|Roads from road pieces"), PACK, 0.45),
        (re.compile(r"Tiles: preparing topo base"), PACK, 0.55),
        (re.compile(r"Tiles: zoom (\d+) done"), PACK, "zoom"),
        (re.compile(r"Satellite: looking|Satellite: stitching"), PACK, 0.80),
        (re.compile(r"Satellite: row (\d+)/(\d+)"), PACK, "sat"),
        (re.compile(r"Satellite: zoom (\d+) done"), PACK, 0.95),
        (re.compile(r"Pack: .+\.zip"), PACK, 0.98),
        (re.compile(r"^\s*(\[[\d:]+\]\s*)?Done\.\s*$"), PACK, 1.0),
    ]

    def __init__(self, tiles, capture=False):
        # rough share of the total time each stage takes
        if not tiles:
            w = [1, 14, 30, 35, 0, 20]
        elif not capture:
            w = [1, 11, 24, 29, 0, 35]
        else:
            w = [1, 8, 17, 20, 30, 24]
        tot = float(sum(w))
        self.start = [sum(w[:i]) / tot for i in range(len(w))]
        self.size = [x / tot for x in w]
        self.stage, self.frac = 0, 0.0
        self.tiles, self.capture = tiles, bool(tiles and capture)
        self.shots = None           # (taken, of) during the screenshot pass

    def feed(self, line):
        for rx, stage, how in self.RX:
            m = rx.search(line)
            if not m:
                continue
            if stage == "raw":
                stage = CAPTURE if self.capture else PACK
            if how == "shots":
                a, b = int(m.group(1)), max(1, int(m.group(2)))
                self.shots = (a, b)
                f = 0.03 + 0.97 * a / b
            elif how == "frac":
                a, b = int(m.group(1)), max(1, int(m.group(2)))
                f = a / b
            elif how == "roads":
                f = 0.2 + 0.25 * int(m.group(1)) / max(1, int(m.group(2)))
            elif how == "zoom":
                f = 0.55 + 0.25 * (int(m.group(1)) + 1) / 7.0
            elif how == "sat":
                f = 0.80 + 0.14 * int(m.group(1)) / max(1, int(m.group(2)))
            elif how is None:
                f = 0.0 if stage != self.stage else self.frac
            else:
                f = how
            if stage < self.stage:      # never go backwards (the builder repeats some words)
                return False
            if stage > self.stage:
                self.stage, self.frac = stage, 0.0
            self.frac = max(self.frac, min(1.0, f))
            return True
        return False

    @property
    def overall(self):
        return min(1.0, self.start[self.stage] + self.size[self.stage] * self.frac)


# ---------------------------------------------------------------- the window
class App:
    def __init__(self, root):
        self.root = root
        self.cfg = load_settings()
        self.mods = [m for m in self.cfg.get("mods", []) if Path(m).is_dir()]
        self.proc = None
        self.q = queue.Queue()
        self.running = False
        self.stopping = False
        self.started_at = None
        self.zip_path = None
        self.editors = []
        self.error_line = ""
        self.auto_world = self.cfg.get("auto_world", "")
        self.auto_name = self.cfg.get("auto_name", "")
        self._fonts()
        self._style()
        self._build()
        self._load_values()
        self.root.after(100, self._pump)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------- look
    def _fonts(self):
        fams = set(tkfont.families(self.root))
        body = "Barlow" if "Barlow" in fams else ("Segoe UI" if WINDOWS else "DejaVu Sans")
        semi = "Barlow SemiBold" if "Barlow SemiBold" in fams else None
        title = "Barlow Condensed" if "Barlow Condensed" in fams else body
        mono = "Consolas" if WINDOWS else "DejaVu Sans Mono"
        self.F = lambda size=10, weight="normal": (body, size, weight)
        self.FS = lambda size=10: (semi, size) if semi else (body, size, "bold")
        self.FT = lambda size=16: (title, size, "bold")
        self.FM = (mono, 9)

    def _style(self):
        r = self.root
        st = ttk.Style(r)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("PA.Horizontal.TProgressbar", troughcolor=FIELD, background=AMBER, bordercolor=LINE,
                     lightcolor=AMBER, darkcolor=AMBER, thickness=16)
        st.configure("PA.TCombobox", fieldbackground=FIELD, background=FIELD, foreground=INK, arrowcolor=AMBER,
                     bordercolor=LINE, lightcolor=FIELD, darkcolor=FIELD, insertcolor=INK, padding=5)
        st.map("PA.TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", INK)],
               selectbackground=[("focus", FIELD)], selectforeground=[("focus", INK)])
        for name in ("PA.Vertical.TScrollbar", "Vertical.TScrollbar"):
            st.configure(name, background=LINE, troughcolor=NAV, bordercolor=NAV, arrowcolor=MUTED,
                         lightcolor=LINE, darkcolor=LINE, gripcount=0)
            st.map(name, background=[("active", MUTED), ("!active", LINE)], troughcolor=[("!disabled", NAV)])
        r.option_add("*TCombobox*Listbox.background", FIELD)
        r.option_add("*TCombobox*Listbox.foreground", INK)
        r.option_add("*TCombobox*Listbox.selectBackground", OLIVE)
        r.option_add("*TCombobox*Listbox.font", self.F(10))

    # ---------- small widget helpers
    def label(self, parent, text="", size=10, colour=INK, bg=None, semi=False, **kw):
        return tk.Label(parent, text=text, font=self.FS(size) if semi else self.F(size), fg=colour,
                        bg=bg or parent["bg"], **kw)

    def button(self, parent, text, command, kind="normal", size=10):
        colours = {"normal": (FIELD, INK, LINE), "amber": (AMBER, AMBER_INK, AMBER_HI),
                   "olive": (OLIVE, "#ffffff", OLIVE_HI), "ghost": (parent["bg"], AMBER, FIELD)}
        bg, fg, hover = colours[kind]
        b = tk.Button(parent, text=text, command=command, font=self.FS(size), bg=bg, fg=fg,
                      activebackground=hover, activeforeground=fg, relief="flat", bd=0,
                      padx=14, pady=6 if kind != "amber" else 10, cursor="hand2",
                      disabledforeground=MUTED, highlightthickness=0)
        b.bind("<Enter>", lambda e: b["state"] != "disabled" and b.configure(bg=hover))
        b.bind("<Leave>", lambda e: b.configure(bg=bg))
        b._pa_bg = bg
        return b

    def entry(self, parent, var, width=10):
        return tk.Entry(parent, textvariable=var, width=width, font=self.F(10), bg=FIELD, fg=INK,
                        insertbackground=INK, relief="flat", highlightthickness=1,
                        highlightbackground=LINE, highlightcolor=AMBER, disabledbackground=NAV)

    def card(self, parent, number, title, hint=""):
        outer = tk.Frame(parent, bg=SURFACE, highlightthickness=1, highlightbackground=LINE)
        head = tk.Frame(outer, bg=SURFACE)
        head.pack(fill="x", padx=14, pady=(12, 4))
        if number:
            tk.Label(head, text=str(number), font=self.FT(13), bg=AMBER, fg=AMBER_INK, width=2).pack(side="left", padx=(0, 10))
        tk.Label(head, text=title.upper(), font=self.FT(15), bg=SURFACE, fg=INK).pack(side="left")
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        if hint:
            self.label(body, hint, 9, MUTED, wraplength=420, justify="left").pack(anchor="w", pady=(0, 6))
        return outer, body

    # ---------- layout
    def _build(self):
        r = self.root
        # header
        head = tk.Frame(r, bg=NAV, height=78)
        head.pack(fill="x")
        brand = tk.Frame(head, bg=NAV)
        brand.pack(side="left", padx=18, pady=8)
        try:
            self.logo_img = tk.PhotoImage(file=str(HERE / "brand" / "mark-56.png"))
            tk.Label(brand, image=self.logo_img, bg=NAV).pack(side="left", padx=(0, 12))
        except tk.TclError:
            tk.Label(brand, text="PA", font=self.FT(16), bg=AMBER, fg=AMBER_INK, width=3).pack(side="left", padx=(0, 12))
        words = tk.Frame(brand, bg=NAV)
        words.pack(side="left")
        line1 = tk.Frame(words, bg=NAV)
        line1.pack(anchor="w")
        tk.Label(line1, text="PATCH ATLAS", font=self.FT(24), bg=NAV, fg=INK).pack(side="left")
        tk.Label(line1, text=" MAP EXPORTER", font=self.FT(24), bg=NAV, fg=AMBER).pack(side="left")
        self.label(words, "Turn any DayZ map into a Patch Atlas map pack.  " + SLOGAN, 9, MUTED, bg=NAV).pack(anchor="w")
        links = tk.Frame(head, bg=NAV)
        links.pack(side="right", padx=14)
        for text, cmd in (("Help", lambda: webbrowser.open(HELP_URL)),
                          ("patch-atlas.com", lambda: webbrowser.open(SITE_URL)),
                          ("Edit roads…", lambda: self.edit_roads(ask=True))):
            self.button(links, text, cmd, "ghost", 9).pack(side="right")
        if WINDOWS:
            self.button(links, "Add shortcuts", self.make_shortcut, "ghost", 9).pack(side="right")
        tk.Frame(r, bg=AMBER, height=3).pack(fill="x")

        main = tk.Frame(r, bg=BG)
        main.pack(fill="both", expand=True, padx=16, pady=14)
        main.columnconfigure(0, weight=0, minsize=470)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)
        left = tk.Frame(main, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        right = tk.Frame(main, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")

        # 1 server
        c, b = self.card(left, 1, "DayZ Server",
                         "The free \"DayZ Server\" from Steam (Library > Tools). Found for you if installed.")
        c.pack(fill="x")
        self.server = tk.StringVar()
        row = tk.Frame(b, bg=SURFACE)
        row.pack(fill="x")
        self.entry(row, self.server).pack(side="left", fill="x", expand=True, ipady=4)
        self.button(row, "Browse…", self.pick_server).pack(side="left", padx=(8, 0))
        self.server_ok = self.label(b, "", 9)
        self.server_ok.pack(anchor="w", pady=(6, 0))
        self.server.trace_add("write", lambda *a: self.check_server())

        # 2 map
        c, b = self.card(left, 2, "Map",
                         "Add the map's mod and the mods it needs (usually CF). Leave the list empty for an official map.")
        c.pack(fill="x", pady=(12, 0))
        lb_box = tk.Frame(b, bg=FIELD, highlightthickness=1, highlightbackground=LINE)
        lb_box.pack(fill="x")
        self.mod_list = tk.Listbox(lb_box, height=3, font=self.F(10), bg=FIELD, fg=INK, relief="flat", bd=0,
                                   selectbackground=OLIVE, selectforeground="#ffffff", highlightthickness=0,
                                   activestyle="none", exportselection=False)
        self.mod_list.pack(fill="x", padx=6, pady=4)
        row = tk.Frame(b, bg=SURFACE)
        row.pack(fill="x", pady=(8, 0))
        self.button(row, "Add from Workshop…", self.pick_workshop, "olive").pack(side="left")
        self.button(row, "Add folder…", self.pick_mod_folder).pack(side="left", padx=(8, 0))
        self.button(row, "Remove", self.remove_mod).pack(side="left", padx=(8, 0))

        grid = tk.Frame(b, bg=SURFACE)
        grid.pack(fill="x", pady=(12, 0))
        grid.columnconfigure(1, weight=1)
        self.label(grid, "World name", semi=True).grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.world = tk.StringVar()
        cb = ttk.Combobox(grid, textvariable=self.world, values=list(OFFICIAL), style="PA.TCombobox", font=self.F(10))
        cb.grid(row=0, column=1, sticky="ew")
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_world_pick())
        self.world_hint = self.label(grid, "", 9, MUTED, wraplength=330, justify="left")
        self.world_hint.grid(row=1, column=1, sticky="w", pady=(2, 6))
        self.label(grid, "Map name", semi=True).grid(row=2, column=0, sticky="w", padx=(0, 12))
        self.map_name = tk.StringVar()
        self.entry(grid, self.map_name).grid(row=2, column=1, sticky="ew", ipady=4)
        self.label(grid, "How it's named on the website, e.g. Deer Isle.", 9, MUTED).grid(row=3, column=1, sticky="w", pady=(2, 0))
        self.world.trace_add("write", lambda *a: self.update_world_hint())

        # 3 options
        c, b = self.card(left, 3, "Options")
        c.pack(fill="x", pady=(12, 0))
        self.tiles = tk.BooleanVar()
        tk.Checkbutton(b, text="Include map imagery (tiles)", variable=self.tiles, font=self.FS(10), bg=SURFACE,
                       fg=INK, selectcolor=FIELD, activebackground=SURFACE, activeforeground=INK,
                       highlightthickness=0, bd=0).pack(anchor="w")
        self.label(b, "Base map, roads and buildings as map tiles. Adds some time.", 9, MUTED).pack(anchor="w", padx=(24, 0))
        self.sat_shots = tk.BooleanVar()
        tk.Checkbutton(b, text="Satellite image: top-down in-game screenshots", variable=self.sat_shots, font=self.FS(10),
                       bg=SURFACE, fg=INK, selectcolor=FIELD, activebackground=SURFACE, activeforeground=INK,
                       highlightthickness=0, bd=0).pack(anchor="w", padx=(24, 0), pady=(6, 0))
        self.label(b, "DayZ opens and photographs the map from straight above (one to two hours for a large map). "
                      "Leave the PC alone while it runs: anything over the DayZ window ends up in the map. "
                      "The image is kept private.", 9, MUTED, wraplength=330, justify="left").pack(anchor="w", padx=(48, 0))
        self.sat_sharpen = tk.BooleanVar()
        tk.Checkbutton(b, text="Sharpen the satellite image", variable=self.sat_sharpen, font=self.FS(10), bg=SURFACE,
                       fg=INK, selectcolor=FIELD, activebackground=SURFACE, activeforeground=INK,
                       highlightthickness=0, bd=0).pack(anchor="w", padx=(24, 0), pady=(6, 0))
        self.label(b, "Crisper roads and edges. It can't add detail the map doesn't have.", 9, MUTED).pack(anchor="w", padx=(48, 0))
        row = tk.Frame(b, bg=SURFACE)
        row.pack(fill="x", pady=(10, 0))
        self.label(row, "Save to", semi=True).pack(side="left", padx=(0, 12))
        self.out = tk.StringVar()
        self.entry(row, self.out).pack(side="left", fill="x", expand=True, ipady=4)
        self.button(row, "Browse…", self.pick_out).pack(side="left", padx=(8, 0))
        self.more_btn = tk.Label(b, text="▸ More settings", font=self.F(9), fg=HIGHLIGHT, bg=SURFACE, cursor="hand2")
        self.more_btn.pack(anchor="w", pady=(8, 0))
        self.more_btn.bind("<Button-1>", lambda e: self.toggle_more())
        self.more = tk.Frame(b, bg=SURFACE)
        self.height_spacing = tk.StringVar(value="4")
        self.port = tk.StringVar(value="2462")
        self.label(self.more, "Height detail (m)").grid(row=0, column=0, sticky="w")
        ttk.Combobox(self.more, textvariable=self.height_spacing, values=["1", "2", "4", "8"], width=5,
                     state="readonly", style="PA.TCombobox").grid(row=0, column=1, sticky="w", padx=8, pady=2)
        self.label(self.more, "Lower is finer but slower. 4 suits most maps.", 9, MUTED).grid(row=0, column=2, sticky="w")
        self.label(self.more, "Server port").grid(row=1, column=0, sticky="w")
        self.entry(self.more, self.port, 7).grid(row=1, column=1, sticky="w", padx=8, pady=2, ipady=3)
        self.label(self.more, "Change it if another server uses 2462.", 9, MUTED).grid(row=1, column=2, sticky="w")

        # 4 export + progress
        c, b = self.card(right, 4, "Export")
        c.pack(fill="x")
        go = tk.Frame(b, bg=SURFACE)
        go.pack(fill="x", pady=(2, 12))
        self.start_btn = self.button(go, "START EXPORT", self.start, "amber", 13)
        self.start_btn.configure(font=self.FT(18))
        self.start_btn.pack(side="left", fill="x", expand=True)
        self.stop_btn = self.button(go, "Stop", self.stop)
        self.stop_btn.pack(side="left", padx=(10, 0), fill="y")
        self.stop_btn.configure(state="disabled")
        chips = tk.Frame(b, bg=SURFACE)
        chips.pack(fill="x", pady=(2, 10))
        self.chips = []
        for i, s in enumerate(STAGES):
            lab = tk.Label(chips, text=s, font=self.F(9), bg=FIELD, fg=MUTED, padx=8, pady=3)
            lab.pack(side="left", padx=(0, 6))
            self.chips.append(lab)
        self.bar = ttk.Progressbar(b, style="PA.Horizontal.TProgressbar", maximum=1000)
        self.bar.pack(fill="x")
        row = tk.Frame(b, bg=SURFACE)
        row.pack(fill="x", pady=(8, 0))
        self.status = self.label(row, "Ready when you are.", 11, INK, semi=True, anchor="w", justify="left",
                                 wraplength=560)
        self.status.pack(side="left", fill="x", expand=True)
        self.clock = self.label(row, "", 10, MUTED)
        self.clock.pack(side="right")

        # 5 roads
        c, b = self.card(right, 5, "Fix roads",
                         "Correct the roads by hand over the satellite or paper map. Fixes are kept when you export again.")
        c.pack(fill="x", pady=(12, 0))
        row = tk.Frame(b, bg=SURFACE)
        row.pack(fill="x")
        self.button(row, "Open Road Editor", self.edit_roads, "olive").pack(side="left")
        self.button(row, "Other folder…", lambda: self.edit_roads(ask=True)).pack(side="left", padx=(8, 0))
        self.button(row, "Review satellite", self.review_sat).pack(side="left", padx=(8, 0))

        # result
        self.result = tk.Frame(right, bg=SURFACE, highlightthickness=1, highlightbackground=OLIVE)
        rb = tk.Frame(self.result, bg=SURFACE)
        rb.pack(fill="x", padx=14, pady=12)
        self.result_title = tk.Label(rb, text="", font=self.FT(16), bg=SURFACE, fg=GOOD)
        self.result_title.pack(anchor="w")
        self.result_text = self.label(rb, "", 9, SOFT, wraplength=520, justify="left")
        self.result_text.pack(anchor="w", pady=(2, 8))
        rrow = tk.Frame(rb, bg=SURFACE)
        rrow.pack(anchor="w")
        self.show_zip_btn = self.button(rrow, "Show pack in folder", self.show_zip, "amber", 10)
        self.show_zip_btn.configure(pady=6)
        self.show_zip_btn.pack(side="left")
        self.button(rrow, "Open output folder", self.open_out).pack(side="left", padx=(8, 0))
        self.edit_btn = self.button(rrow, "Fix roads", self.edit_roads)
        self.edit_btn.pack(side="left", padx=(8, 0))
        self.upload_btn = self.button(rrow, "Upload on Patch Atlas", lambda: webbrowser.open(SITE_URL), "olive")
        self.upload_btn.pack(side="left", padx=(8, 0))
        self.result_upload_hint = self.label(rb, "On the website: Settings > General > Install a map pack, then choose "
                                             "Custom Map 1 or 2 and upload the zip.", 9, MUTED, wraplength=520,
                                             justify="left")
        self.result_upload_hint.pack(anchor="w", pady=(8, 0))

        # log
        self.log_card, b = self.card(right, 0, "Log")
        self.log_card.pack(fill="both", expand=True, pady=(12, 0))
        box = tk.Frame(b, bg=NAV)
        box.pack(fill="both", expand=True)
        self.log = tk.Text(box, wrap="word", font=self.FM, bg=NAV, fg=SOFT, insertbackground=INK, relief="flat",
                           bd=0, highlightthickness=0, padx=8, pady=6, state="disabled")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.log.yview, style="PA.Vertical.TScrollbar")
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("err", foreground=BAD)
        self.log.tag_configure("me", foreground=HIGHLIGHT)
        self.log.tag_configure("good", foreground=GOOD)
        row = tk.Frame(b, bg=SURFACE)
        row.pack(fill="x", pady=(8, 0))
        self.button(row, "Copy log", self.copy_log).pack(side="left")
        self.button(row, "Open output folder", self.open_out).pack(side="left", padx=(8, 0))

    # ---------- values
    def _load_values(self):
        c = self.cfg
        self.server.set(c.get("server") or find_server())
        self.world.set(c.get("world", ""))
        self.map_name.set(c.get("map_name", ""))
        self.tiles.set(bool(c.get("tiles", True)))
        self.sat_shots.set(bool(c.get("sat_screenshots", True)))
        self.sat_sharpen.set(bool(c.get("sat_sharpen", False)))
        self.out.set(c.get("out") or str(TOOL / "Exports"))
        self.height_spacing.set(str(c.get("height_spacing", 4)))
        self.port.set(str(c.get("port", 2462)))
        self.refresh_mods()
        self.check_server()
        self.update_world_hint()
        self.say("Fill in steps 1 to 3, then press Start export. Your choices are remembered for next time.", "me")

    def remember(self):
        self.cfg.pop("sat_upscale", None)  # setting of the AI upscale option, since removed
        self.cfg.update(server=self.server.get().strip(), world=self.world.get().strip(), map_name=self.map_name.get().strip(),
                        tiles=self.tiles.get(), sat_screenshots=self.sat_shots.get(),
                        sat_sharpen=self.sat_sharpen.get(), out=self.out.get().strip(), mods=self.mods,
                        height_spacing=self.height_spacing.get(), port=self.port.get().strip(),
                        auto_world=self.auto_world, auto_name=self.auto_name)
        save_settings(self.cfg)

    # ---------- step 1
    def check_server(self):
        p = self.server.get().strip().strip('"')
        if p and (Path(p) / "DayZServer_x64.exe").exists():
            self.server_ok.configure(text="✓  DayZ Server found", fg=GOOD)
        elif p:
            self.server_ok.configure(text="✗  No DayZServer_x64.exe in this folder", fg=BAD)
        else:
            self.server_ok.configure(text="Not found. Install \"DayZ Server\" from Steam, or pick its folder.", fg=AMBER)

    def pick_server(self):
        d = filedialog.askdirectory(title="Pick the DayZServer folder (it contains DayZServer_x64.exe)",
                                    initialdir=self.server.get() or None)
        if d:
            self.server.set(str(Path(d)))

    # ---------- step 2
    def refresh_mods(self):
        self.mod_list.delete(0, "end")
        for m in self.mods:
            p = Path(m)
            tail = p.name if not p.name.isdigit() else "Workshop " + p.name
            self.mod_list.insert("end", f"  {mod_name(p)}    ·  {tail}")
        if not self.mods:
            self.mod_list.insert("end", "  No mods: exporting an official map")
            self.mod_list.itemconfigure(0, fg=MUTED)

    def add_mods(self, folders):
        added = []
        for f in folders:
            f = str(Path(f))
            if f.lower() not in (m.lower() for m in self.mods):
                self.mods.append(f)
                added.append(f)
        self.refresh_mods()
        # guess the world and map name from the first added mod that carries a terrain
        for f in added:
            worlds = detect_worlds(f)
            if worlds:
                w = worlds[0]
                if not self.world.get().strip() or self.world.get().strip() in (self.auto_world, *OFFICIAL):
                    self.auto_world = w
                    self.world.set(w)
                name = mod_name(f).lstrip("@").strip()
                if not self.map_name.get().strip() or self.map_name.get().strip() in (self.auto_name, *OFFICIAL.values()):
                    self.auto_name = name
                    self.map_name.set(name)
                extra = f" (it also has {', '.join(worlds[1:])})" if len(worlds) > 1 else ""
                self.say(f"Found the map '{w}' in {mod_name(f)}{extra}.", "me")
                break
        self.update_world_hint()

    def pick_mod_folder(self):
        start = None
        ws = workshop_folders(self.server.get().strip())
        if ws:
            start = str(ws[0])
        d = filedialog.askdirectory(title="Pick a mod folder (the one with an addons folder inside)", initialdir=start)
        if not d:
            return
        if not addons_dir(d):
            if not messagebox.askyesno(APP, "That folder has no 'addons' folder inside, so it may not be a mod.\n\n"
                                            "Add it anyway?", parent=self.root):
                return
        self.add_mods([d])

    def remove_mod(self):
        sel = self.mod_list.curselection()
        if not sel or not self.mods:
            return
        del self.mods[sel[0]]
        self.refresh_mods()
        self.update_world_hint()

    def pick_workshop(self):
        folders = workshop_folders(self.server.get().strip())
        mods = []
        for wf in folders:
            for d in sorted(wf.iterdir()):
                if d.is_dir():
                    mods.append((mod_name(d), d))
        if not mods:
            messagebox.showinfo(APP, "No Steam Workshop mods for DayZ were found on this PC.\n\n"
                                     "Subscribe to the map (and CF) on the Steam Workshop and let Steam download it, "
                                     "or use Add folder… to pick a mod folder yourself.", parent=self.root)
            return
        mods.sort(key=lambda t: t[0].lower())
        WorkshopPicker(self, mods)

    def on_world_pick(self):
        w = self.world.get().strip()
        if w in OFFICIAL and (not self.map_name.get().strip() or self.map_name.get().strip() in (self.auto_name, *OFFICIAL.values())):
            self.auto_name = OFFICIAL[w]
            self.map_name.set(OFFICIAL[w])

    def update_world_hint(self):
        w = self.world.get().strip().lower()
        if not w:
            txt = ("Picked up from the map mod when you add it. Official maps: chernarusplus (Chernarus), "
                   "enoch (Livonia), sakhal (Sakhal), nasdara (Nasdara).")
        elif w in OFFICIAL:
            txt = f"Official map: {OFFICIAL[w]}."
        elif w == self.auto_world:
            txt = "Found in the map mod. Change it if the map maker's notes say otherwise."
        else:
            txt = "The part after the dot in the map's mission folder name, e.g. empty.deerisle → deerisle."
        self.world_hint.configure(text=txt)

    # ---------- step 3
    def pick_out(self):
        d = filedialog.askdirectory(title="Where should the exports go?", initialdir=self.out.get() or None)
        if d:
            self.out.set(str(Path(d)))

    def toggle_more(self):
        if self.more.winfo_ismapped():
            self.more.pack_forget()
            self.more_btn.configure(text="▸ More settings")
        else:
            self.more.pack(fill="x", pady=(6, 0))
            self.more_btn.configure(text="▾ More settings")

    # ---------- log + status
    def say(self, text, tag=None):
        self.log.configure(state="normal")
        at_end = self.log.yview()[1] > 0.98
        self.log.insert("end", text.rstrip() + "\n", (tag,) if tag else ())
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > 5000:
            self.log.delete("1.0", f"{lines - 5000}.0")
        if at_end:
            self.log.see("end")
        self.log.configure(state="disabled")

    def copy_log(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log.get("1.0", "end-1c"))
        self.say("Log copied to the clipboard.", "me")

    def set_stage(self, stage, done=False, failed=False):
        prog = getattr(self, "prog", None)
        capture = prog.capture if prog else (self.tiles.get() and self.sat_shots.get())
        for i, chip in enumerate(self.chips):
            if i == CAPTURE:
                chip.configure(text=STAGES[i] if capture else STAGES[i] + " (off)")
                if not capture:
                    chip.configure(bg=FIELD, fg=LINE)
                    continue
            if failed and i == stage:
                chip.configure(bg=BAD, fg=AMBER_INK)
            elif i < stage or (done and i == stage):
                chip.configure(bg=OLIVE, fg="#ffffff")
            elif i == stage and self.running:
                chip.configure(bg=AMBER, fg=AMBER_INK)
            else:
                chip.configure(bg=FIELD, fg=MUTED)

    def tick(self):
        if not self.running:
            return
        s = int(time.time() - self.started_at)
        self.clock.configure(text=f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}   {self.prog.overall * 100:.0f}%")
        self.root.after(1000, self.tick)

    # ---------- run
    def validate(self):
        server = self.server.get().strip().strip('"').rstrip("\\/")
        world = self.world.get().strip().lower()
        if not (Path(server) / "DayZServer_x64.exe").exists():
            return "Step 1: pick the DayZ Server folder (the one with DayZServer_x64.exe in it)."
        if not world:
            return "Step 2: enter the world name, or add the map's mod so it can be found."
        if not re.fullmatch(r"[a-z0-9_\-]+", world):
            return "Step 2: the world name can only have letters, digits, - and _ (e.g. deerisle)."
        if world not in OFFICIAL and not self.mods:
            if not messagebox.askyesno(APP, f"'{world}' isn't an official map and no mods are added.\n\n"
                                            "The server can only load it if its mod is in the list. Start anyway?",
                                       parent=self.root):
                return ""
        missing = [m for m in self.mods if not Path(m).is_dir()]
        if missing:
            return "This mod folder no longer exists: " + missing[0]
        try:
            port = int(self.port.get())
            assert 1024 < port < 65000
        except Exception:
            return "More settings: the server port should be a number like 2462."
        if not self.out.get().strip():
            return "Step 3: choose where to save the export."
        if not WINDOWS and not os.environ.get("PA_EXPORTER_TEST_CMD"):
            return "The exporter runs on Windows only."
        return None

    def command(self):
        server = self.server.get().strip().strip('"').rstrip("\\/")
        out = self.out.get().strip().strip('"').rstrip("\\/")
        args = ["-World", self.world.get().strip().lower(), "-ServerFolder", server, "-OutputFolder", out,
                "-HeightSpacing", self.height_spacing.get(), "-Port", self.port.get().strip()]
        if self.mods:
            args += ["-Mods", ";".join(m.rstrip("\\/") for m in self.mods)]
        if self.map_name.get().strip():
            args += ["-MapName", self.map_name.get().strip()]
        if self.tiles.get():
            args.append("-Tiles")
            args += ["-SatSource", "screenshots" if self.sat_shots.get() else "none"]
            if self.sat_shots.get() and self.sat_sharpen.get():
                args.append("-SatSharpen")
        test = os.environ.get("PA_EXPORTER_TEST_CMD")
        if test:
            return json.loads(test) + args
        return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(EXPORT_PS1)] + args

    def start(self):
        if self.running:
            return
        problem = self.validate()
        if problem is None:
            pass
        elif problem == "":
            return
        else:
            messagebox.showwarning(APP, problem, parent=self.root)
            return
        capture = self.tiles.get() and self.sat_shots.get()
        if capture and not os.environ.get("PA_EXPORTER_TEST_CMD") and not messagebox.askokcancel(
                APP, "After the export, DayZ opens in a window and takes the satellite image as top-down "
                     "screenshots (one to two hours for a large map).\n\nLeave the PC alone during that pass: don't "
                     "move or cover the DayZ window, and don't use the mouse or keyboard. Anything over the "
                     "window ends up in the map.\n\nSteam must be running and signed in. Start now?", parent=self.root):
            return
        self.remember()
        self.running, self.stopping = True, False
        self.zip_path, self.error_line = None, ""
        self.prog = Progress(self.tiles.get(), capture)
        self.started_at = time.time()
        self.result.pack_forget()
        self.start_btn.configure(state="disabled", text="EXPORTING…", bg=FIELD, fg=MUTED)
        self.stop_btn.configure(state="normal")
        self.bar["value"] = 0
        self.set_stage(0)
        self.status.configure(text="Getting ready…", fg=INK)
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        cmd = self.command()
        self.say("Running: " + subprocess.list2cmdline(cmd), "me")
        self.tick()
        threading.Thread(target=self._worker, args=(cmd,), daemon=True).start()

    def _worker(self, cmd):
        try:
            self._check_python()
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            self.proc = subprocess.Popen(cmd, cwd=str(TOOL), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, env=env, creationflags=NO_WINDOW)
            t = threading.Thread(target=self._read, args=(self.proc.stderr, "err"), daemon=True)
            t.start()
            self._read(self.proc.stdout, None)
            t.join(timeout=5)
            code = self.proc.wait()
        except Exception as e:
            self.q.put(("line", f"Couldn't start the exporter: {e}", "err"))
            code = -1
        self.q.put(("end", code))

    def _check_python(self):
        """The pack builder needs numpy and Pillow, the screenshot pass mss; install them now rather than fail after hours."""
        if os.environ.get("PA_EXPORTER_TEST_CMD"):
            return
        py = find_python()
        kw = dict(stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=NO_WINDOW)
        try:
            ok = subprocess.run(py + ["-c", "import numpy, PIL, mss"], timeout=60, **kw).returncode == 0
        except Exception:
            return
        if ok:
            return
        self.q.put(("line", "Installing numpy, Pillow and mss for the pack builder (one time only)…", "me"))
        r = subprocess.run(py + ["-m", "pip", "install", "--user", "numpy", "pillow", "mss"], timeout=900, **kw)
        for line in (r.stdout + r.stderr).splitlines()[-6:]:
            self.q.put(("line", line, "err" if r.returncode else None))

    def _read(self, stream, tag):
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line.strip():
                self.q.put(("line", line, tag))
        stream.close()

    def _pump(self):
        try:
            while True:
                ev = self.q.get_nowait()
                if ev[0] == "line":
                    self.on_line(ev[1], ev[2])
                elif ev[0] == "end":
                    self.on_end(ev[1])
        except queue.Empty:
            pass
        self.root.after(100, self._pump)

    def on_line(self, line, tag):
        if tag is None and re.search(r"WARNING|not found|Could not|failed", line, re.I):
            tag = "err"
        self.say(line, tag)
        if tag == "err" and not self.error_line:
            msg = re.sub(r"^.*?Export-Map\.ps1\s*:\s*", "", line).strip()
            if msg and not msg.startswith(("At ", "+", "CategoryInfo", "FullyQualifiedErrorId")):
                self.error_line = msg
        m = re.search(r"Pack: (.+\.zip) \(([\d.]+) MiB\)", line)
        if m:
            self.zip_path = m.group(1).strip()
            self.zip_size = m.group(2)
        if self.running and self.prog.feed(line):
            self.bar["value"] = int(self.prog.overall * 1000)
            self.set_stage(self.prog.stage)
            text = re.sub(r"^\[[\d:]+\]\s*", "", line).strip()
            if self.prog.stage == CAPTURE:
                eta = re.search(r"about ([\d.]+) h left \(finish around ([\d:]+)\)", line)
                if self.prog.shots:
                    a, n = self.prog.shots
                    text = f"{a} of {n} shots" + (f", about {eta.group(1)} h left (done around {eta.group(2)})" if eta else "")
                text += ". Leave the PC alone until this pass ends."
            self.status.configure(text=f"{STAGES[self.prog.stage]}: {text}" if self.prog.stage else
                                  "Starting the DayZ server. Large maps take a few hours in all.")

    def on_end(self, code):
        self.running = False
        self.proc = None
        self.start_btn.configure(state="normal", text="START EXPORT", bg=AMBER, fg=AMBER_INK)
        self.stop_btn.configure(state="disabled")
        s = int(time.time() - self.started_at)
        took = f"{s // 3600} h {s // 60 % 60} min" if s >= 3600 else f"{s // 60} min {s % 60} s"
        self.clock.configure(text=took)
        world = self.world.get().strip().lower()
        if code == 0 and not self.stopping:
            self.bar["value"] = 1000
            self.set_stage(len(STAGES) - 1, done=True)
            folder = Path(self.out.get().strip()) / world
            if not self.zip_path:
                z = list(folder.glob("PatchAtlas-*-pack.zip"))
                self.zip_path = str(z[0]) if z else None
            if self.zip_path and Path(self.zip_path).exists():
                size = Path(self.zip_path).stat().st_size / 1048576
                self.status.configure(text="Done! Your map pack is ready.", fg=GOOD)
                self.result_title.configure(text="YOUR MAP PACK IS READY", fg=GOOD)
                self.result_text.configure(text=f"{self.zip_path}\n{size:.1f} MB · finished in {took}")
                self.show_zip_btn.pack(side="left")
                self.upload_btn.pack(side="left", padx=(8, 0))
                self.result_upload_hint.pack(anchor="w", pady=(8, 0))
            else:
                self.status.configure(text="The raw export finished, but no pack was built.", fg=AMBER)
                self.result_title.configure(text="RAW EXPORT READY", fg=AMBER)
                self.result_text.configure(text=f"{folder}\nThe log above says why no pack was made "
                                                "(usually Python is missing).")
                self.show_zip_btn.pack_forget()
                self.upload_btn.pack_forget()
                self.result_upload_hint.pack_forget()
            self.result.pack(fill="x", pady=(12, 0), before=self.log_card)
            self.root.after(50, lambda: self.log.see("end"))
            self.say("Finished in " + took + ".", "good")
            self._flash()
        elif self.stopping:
            self.set_stage(self.prog.stage, failed=True)
            self.status.configure(text="Stopped. Start again to carry on from the last finished pass.", fg=AMBER)
            self.say("Stopped. Finished passes are kept, so the next run carries on from there.", "me")
        else:
            self.set_stage(self.prog.stage, failed=True)
            msg = self.error_line or "The exporter stopped with an error. See the log."
            self.status.configure(text="Something went wrong: " + msg, fg=BAD)
            self.say("Stopped with an error. Fix the problem above and press Start export: finished passes are kept.", "err")

    def _flash(self):
        try:
            self.root.bell()
            if WINDOWS:
                import ctypes
                ctypes.windll.user32.FlashWindow(ctypes.windll.user32.GetParent(self.root.winfo_id()), True)
        except Exception:
            pass

    def stop(self):
        if not self.running or not self.proc:
            return
        if not messagebox.askyesno(APP, "Stop the export?\n\nFinished passes are kept, so starting again "
                                        "carries on from where it got to.", parent=self.root):
            return
        self.stopping = True
        self.status.configure(text="Stopping…", fg=AMBER)
        self._kill()

    def _kill(self):
        p = self.proc
        if not p:
            return
        if WINDOWS:   # the whole tree: PowerShell, the DayZ server it started and Python
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW)
        else:
            p.kill()
        self.root.after(1500, self._tidy_server)

    def _tidy_server(self):
        """Killing PowerShell skips its clean-up, so remove the temporary mission, config and profile link."""
        server = Path(self.server.get().strip().strip('"'))
        removed = 0
        try:
            for cfg in server.glob("PatchAtlasExport_*.cfg"):
                cfg.unlink()
                removed += 1
            for m in (server / "mpmissions").glob("PatchAtlasExport_*"):
                shutil.rmtree(m, ignore_errors=True)
                removed += 1
            for j in server.glob("PAExportProfile_*"):
                try:
                    os.rmdir(j)      # removes the junction only, never the export behind it
                    removed += 1
                except OSError:
                    pass
        except OSError:
            pass
        if removed:
            self.say(f"Tidied {removed} temporary server file(s).", "me")

    # ---------- folders
    def open_path(self, p):
        p = str(p)
        if WINDOWS:
            os.startfile(p)
        else:
            subprocess.Popen(["xdg-open", p])

    def open_out(self):
        out = Path(self.out.get().strip() or TOOL / "Exports")
        w = out / self.world.get().strip().lower()
        target = w if self.world.get().strip() and w.is_dir() else out
        if not target.is_dir():
            messagebox.showinfo(APP, f"Nothing has been exported here yet:\n{target}", parent=self.root)
            return
        self.open_path(target)

    def show_zip(self):
        if self.zip_path and Path(self.zip_path).exists():
            if WINDOWS:
                subprocess.Popen(f'explorer /select,"{self.zip_path}"')
            else:
                self.open_path(Path(self.zip_path).parent)

    # ---------- road editor
    @staticmethod
    def has_roads(folder):
        f = Path(folder)
        return ((f / "meta.txt").exists() and (f / "pack" / "data" / "roads").is_dir()) or \
            (f / "pack.json").exists() or (f / "data" / "roads").is_dir()

    def edit_roads(self, ask=False):
        """Open the Road Editor (road_editor.py) in the browser on this export, or a folder the user picks."""
        out = Path(self.out.get().strip() or TOOL / "Exports")
        folder = out / self.world.get().strip().lower()
        if ask or not self.world.get().strip() or not self.has_roads(folder):
            picked = filedialog.askdirectory(
                parent=self.root, title="Choose an export folder (or the Patch Atlas repo) to edit its roads",
                initialdir=str(folder if folder.is_dir() else out if out.is_dir() else TOOL))
            if not picked:
                return
            folder = Path(picked)
            if not self.has_roads(folder):
                messagebox.showwarning(APP, "No roads in that folder.\n\nChoose a finished export folder (it holds "
                                            "meta.txt and pack), a map pack folder or the Patch Atlas repo.",
                                       parent=self.root)
                return
        py = find_python()
        if WINDOWS and py[0].lower() == "py":
            py = ["pyw", "-3"] if shutil.which("pyw") else py
        try:
            # its own app window (no tabs or address bar); it closes with this app
            self.editors.append(subprocess.Popen(py + [str(TOOL / "road_editor.py"), str(folder), "--window"],
                                                 cwd=str(TOOL), creationflags=NO_WINDOW))
        except OSError as e:
            messagebox.showwarning(APP, f"Couldn't start the Road Editor: {e}", parent=self.root)
            return
        self.say(f"Road Editor opening for {folder}. Saving there also updates the pack, ready to upload.", "me")

    def review_sat(self):
        """Open the satellite review (sat_review.py): the whole stitched map with the shot grid, to mark
        bad shots for retaking. Uses this export's captures folder, or one the user picks."""
        out = Path(self.out.get().strip() or TOOL / "Exports")
        world = self.world.get().strip().lower()
        folder = out / "captures" / world if world else None
        if not folder or not (folder / "capture.json").exists():
            picked = filedialog.askdirectory(
                parent=self.root, title="Choose a satellite captures folder (Exports\\captures\\<world>)",
                initialdir=str(out / "captures" if (out / "captures").is_dir() else out))
            if not picked:
                return
            folder = Path(picked)
            if not (folder / "capture.json").exists():
                messagebox.showwarning(APP, "No satellite captures in that folder (it has no capture.json).",
                                       parent=self.root)
                return
        py = find_python()
        if WINDOWS and py[0].lower() == "py":
            py = ["pyw", "-3"] if shutil.which("pyw") else py
        try:
            self.editors.append(subprocess.Popen(py + [str(TOOL / "sat_review.py"), str(folder), "--window"],
                                                 cwd=str(TOOL), creationflags=NO_WINDOW))
        except OSError as e:
            messagebox.showwarning(APP, f"Couldn't start the satellite review: {e}", parent=self.root)
            return
        self.say(f"Satellite review opening for {folder}. The first time, stitching the whole-map picture takes a "
                 "minute or two.", "me")

    def make_shortcut(self):
        """Desktop and Start menu shortcuts with the app's icon and AppUserModelID (see make_shortcuts.ps1)."""
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe
        r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(HERE / "make_shortcuts.ps1"), "-Target", str(pyw), "-Script", str(Path(__file__).resolve()),
                            "-Icon", str(HERE / "brand" / "icon.ico"), "-WorkDir", str(TOOL), "-AppId", APP_ID],
                           capture_output=True, text=True, creationflags=NO_WINDOW)
        if r.returncode == 0 and r.stdout.strip():
            messagebox.showinfo(APP, "Added \"Patch Atlas Map Exporter\" to your desktop and Start menu.\n\n"
                                     "To pin it to the taskbar, right-click the Start menu entry and choose Pin to taskbar.",
                                parent=self.root)
        else:
            messagebox.showwarning(APP, "Couldn't make the shortcuts:\n" + (r.stderr or r.stdout)[-400:], parent=self.root)

    def on_close(self):
        if self.running:
            if not messagebox.askyesno(APP, "An export is running. Stop it and close?\n\n"
                                            "Finished passes are kept for next time.", parent=self.root):
                return
            self.stopping = True
            self._kill()
            self.root.after(2000, self._close_now)
            return
        self._close_now()

    def _close_now(self):
        for p in getattr(self, "editors", []):
            if p.poll() is None:   # close Road Editor windows with the app (unsaved work prompts there first)
                if WINDOWS:
                    subprocess.run(["taskkill", "/T", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW)
                else:
                    p.terminate()
        self.remember()
        self.root.destroy()


class WorkshopPicker:
    """A list of the DayZ Workshop mods on this PC with tick boxes."""

    def __init__(self, app, mods):
        self.app = app
        w = self.win = tk.Toplevel(app.root, bg=SURFACE)
        w.title("Add mods from the Steam Workshop")
        w.geometry("560x560")
        w.transient(app.root)
        w.grab_set()
        app.label(w, "Tick the map and every mod it needs, then press Add.", 11, INK, semi=True).pack(anchor="w", padx=16, pady=(14, 2))
        app.label(w, "Map mods usually need CF. The map's Workshop page lists what else it needs.", 9, MUTED).pack(anchor="w", padx=16)
        self.filter = tk.StringVar()
        row = tk.Frame(w, bg=SURFACE)
        row.pack(fill="x", padx=16, pady=(10, 6))
        app.label(row, "Search", semi=True).pack(side="left", padx=(0, 8))
        e = app.entry(row, self.filter)
        e.pack(side="left", fill="x", expand=True, ipady=4)
        e.focus_set()
        box = tk.Frame(w, bg=FIELD, highlightthickness=1, highlightbackground=LINE)
        box.pack(fill="both", expand=True, padx=16)
        canvas = tk.Canvas(box, bg=FIELD, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(box, orient="vertical", command=canvas.yview, style="PA.Vertical.TScrollbar")
        self.inner = tk.Frame(canvas, bg=FIELD)
        self.inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))
        self.canvas = canvas
        have = {m.lower() for m in app.mods}
        self.rows = []
        for name, path in mods:
            var = tk.BooleanVar(value=str(path).lower() in have)
            r = tk.Frame(self.inner, bg=FIELD)
            cb = tk.Checkbutton(r, text=name, variable=var, font=app.F(10), bg=FIELD, fg=INK, selectcolor=NAV,
                                activebackground=FIELD, activeforeground=INK, highlightthickness=0, bd=0, anchor="w")
            cb.pack(side="left")
            worlds = detect_worlds(path)
            if worlds:
                tk.Label(r, text="MAP: " + ", ".join(worlds), font=app.F(8, "bold"), bg=OLIVE, fg="#ffffff",
                         padx=5).pack(side="left", padx=8)
            tk.Label(r, text=path.name, font=app.F(8), bg=FIELD, fg=MUTED).pack(side="right", padx=8)
            self.rows.append((name, path, var, r, bool(worlds)))
        # maps first, then the rest
        self.rows.sort(key=lambda t: (not t[4], t[0].lower()))
        self.filter.trace_add("write", lambda *a: self.show())
        self.show()
        row = tk.Frame(w, bg=SURFACE)
        row.pack(fill="x", padx=16, pady=12)
        app.button(row, "Add", self.ok, "amber", 11).pack(side="right")
        app.button(row, "Cancel", self.close).pack(side="right", padx=(0, 8))
        w.bind("<Escape>", lambda e: self.close())

    def show(self):
        f = self.filter.get().strip().lower()
        for name, path, var, r, _ in self.rows:
            r.pack_forget()
        for name, path, var, r, _ in self.rows:
            if not f or f in name.lower() or f in path.name:
                r.pack(fill="x", padx=6, pady=2)
        self.canvas.yview_moveto(0)

    def ok(self):
        picked = [str(path) for name, path, var, r, _ in self.rows if var.get()]
        self.close()
        self.app.add_mods(picked)

    def close(self):
        self.canvas.unbind_all("<MouseWheel>")
        self.win.grab_release()
        self.win.destroy()


def load_fonts():
    """Make the bundled Barlow fonts available to this window only (nothing is installed)."""
    if not WINDOWS:
        return
    try:
        import ctypes
        for f in (HERE / "fonts").glob("*.ttf"):
            ctypes.windll.gdi32.AddFontResourceExW(str(f), 0x10, 0)   # FR_PRIVATE
    except Exception:
        pass


def main():
    if WINDOWS:
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)   # before any window
        except Exception:
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    load_fonts()
    root = tk.Tk()
    root.title(APP)
    root.configure(bg=BG)
    root.geometry("1180x800")
    root.minsize(1060, 720)
    try:
        if WINDOWS:
            # the .ico holds every size (16 to 256, with a simpler drawing at 16-32), so Windows picks
            # the right one for the title bar, taskbar and Alt+Tab
            root.iconbitmap(default=str(HERE / "brand" / "icon.ico"))
        else:
            root._pa_icons = [tk.PhotoImage(file=str(HERE / "brand" / f)) for f in ("icon-256.png", "icon-64.png")]
            root.iconphoto(True, *root._pa_icons)
    except tk.TclError:
        pass
    if WINDOWS:   # dark title bar to match (Windows 10 20H1+ / 11)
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
    App(root)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        err = traceback.format_exc()
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            (DATA / "gui-error.log").write_text(err, encoding="utf-8")
        except Exception:
            pass
        if WINDOWS:   # started with pythonw there is no console, so say it in a box
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, err[-1500:], APP + " could not start", 0x10)
        raise
