"""Check top-down captures for bad shots before they are stitched into satellite tiles.

Every patch of ground is seen by more than one screenshot (the shots overlap), so each shot can be
compared with its neighbours over the same ground. That finds, without any reference image:

  blurry      the shot is much less sharp than its neighbours over the same ground (the game had not
              finished loading its textures, or the picture was taken while it was still changing)
  mismatch    the shot shows something different from its neighbours (a window or pop-up over the game,
              objects or trees not loaded yet, a misplaced camera)
  frozen      the shot is the same picture as the one taken before it (the game stopped drawing)
  duplicate   two shots have the same file contents
  dark/blank  almost black or almost flat
  brightness  its exposure is far off from its neighbours (brightness matching had to clamp it)
  seam        after brightness matching, two neighbours still differ in brightness along their edge
  missing     a planned shot was never saved

check() writes <captures>/qa/qa.json, qa/report.html (an overview and side-by-side crops of each problem)
and qa/retake.txt. retake() moves the listed shots aside (shots-rejected/<time>/) and takes them off
shots.jsonl, so running the capture again takes just those again.
"""
import datetime
import html
import json
import math
import os
import shutil

import numpy as np
from PIL import Image

QA_VERSION = "shot_qa 3"
BLOCK_M = 32.0          # ground compared in blocks of this size
MIN_TEXTURE = 1.2       # blocks flatter than this (mean |Laplacian|, both shots) say nothing about sharpness
BLUR_RATIO = 1.6        # one shot this many times less sharp than the other over the same block = blurry there
MISMATCH_NCC = 0.45     # blocks with both shots textured but correlating less than this = different content
SEAM_STEP = 0.12        # brightness step left along an edge after matching (fraction)
BLEND_M = 40.0          # only the ground the map takes from each shot is compared: its cell plus this
                        # band past the edge (the stitch blends over it). Farther out the game draws
                        # buildings in less detail or not at all, which says nothing about the map.
COARSE_M = 4.0          # ... and compared again at this coarser size, where leaf texture no longer counts
PARALLAX_M = 8.0        # tall things (tree tops, roofs) lean away from each camera, so neighbours see
                        # them a few metres apart: a block that matches once shifted this far is fine
MIN_LAND = 0.2          # shots with less land than this (open sea) skip the frozen/flat checks: calm sea
                        # looks the same from shot to shot
# a shot is flagged when this share of its compared blocks (and at least MIN_BLOCKS of them) is bad
BLUR_SHARE, MISMATCH_SHARE, MIN_BLOCKS = 0.25, 0.25, 6
FATAL = ("blurry", "mismatch", "frozen", "duplicate", "dark", "blank", "missing")


def _gray(a):
    return a @ np.array([0.299, 0.587, 0.114], np.float32)


def _lap(g):
    """|Laplacian| of a 2-D array (same shape, edges zero)."""
    out = np.zeros_like(g)
    out[1:-1, 1:-1] = np.abs(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:])
    return out


def compare_pair(cap, s, t, mpp, land_level=1.0):
    """Compare shots s and t over the ground the map takes from both: where their cells, each grown by
    the blend band (BLEND_M), meet. Returns per-block arrays and the sampling box, or None when they
    share too little."""
    ax0, az0, ax1, az1 = s["cell"]
    bx0, bz0, bx1, bz1 = t["cell"]
    x0, z0 = max(ax0, bx0) - BLEND_M, max(az0, bz0) - BLEND_M
    x1, z1 = min(ax1, bx1) + BLEND_M, min(az1, bz1) + BLEND_M
    size = getattr(cap.ground, "size", None)
    if size:                        # past the map's edge the game draws nothing worth comparing
        x0, z0, x1, z1 = max(x0, 0.0), max(z0, 0.0), min(x1, size), min(z1, size)
    if x1 <= x0 or z1 <= z0:
        return None
    # where both pictures reach: a coarse look first, then sample only that box at full detail
    cx, cz = np.meshgrid(np.arange(x0, x1, 8.0) + 4, np.arange(z1, z0, -8.0) - 4)
    _, oka = cap.sample(s, cx, cz)
    _, okb = cap.sample(t, cx, cz)
    both = (oka & okb).reshape(cx.shape)
    if both.sum() < 4:
        return None
    rows, cols = np.where(both)
    bx0_, bx1_ = x0 + cols.min() * 8.0, x0 + (cols.max() + 1) * 8.0
    bz1_, bz0_ = z1 - rows.min() * 8.0, z1 - (rows.max() + 1) * 8.0
    nb_x, nb_z = int((bx1_ - bx0_) // BLOCK_M), int((bz1_ - bz0_) // BLOCK_M)
    if nb_x < 1 or nb_z < 1:
        return None
    bp = int(round(BLOCK_M / mpp))
    X = bx0_ + (np.arange(nb_x * bp) + 0.5) * mpp
    Z = bz1_ - (np.arange(nb_z * bp) + 0.5) * mpp
    XX, ZZ = np.meshgrid(X, Z)
    a, oka = cap.sample(s, XX, ZZ)
    b, okb = cap.sample(t, XX, ZZ)
    shape = XX.shape
    ok = (oka & okb).reshape(shape)
    land = (cap.ground.at_raw(XX, ZZ) > land_level).reshape(shape)
    ga, gb = _gray(a).reshape(shape), _gray(b).reshape(shape)
    la, lb = _lap(ga), _lap(gb)

    def blocks(v):
        return v.reshape(nb_z, bp, nb_x, bp).swapaxes(1, 2)          # (nb_z, nb_x, bp, bp)

    use = blocks(ok & land)
    valid = use.mean(axis=(2, 3)) > 0.9
    Ba, Bb = blocks(ga), blocks(gb)
    sa, sb = blocks(la)[..., 1:-1, 1:-1].mean(axis=(2, 3)), blocks(lb)[..., 1:-1, 1:-1].mean(axis=(2, 3))
    ma, mb = Ba.mean(axis=(2, 3)), Bb.mean(axis=(2, 3))
    da, db = Ba - ma[..., None, None], Bb - mb[..., None, None]
    ncc = (da * db).mean(axis=(2, 3)) / (np.sqrt((da * da).mean(axis=(2, 3)) * (db * db).mean(axis=(2, 3))) + 1e-6)
    textured = valid & (np.minimum(sa, sb) > MIN_TEXTURE * 0.5) & (np.maximum(sa, sb) > MIN_TEXTURE)
    # a block that only disagrees because tall things lean differently: match it again, shifted
    from map_capture import phase_shift
    lim = PARALLAX_M / mpp
    for bz, bx in zip(*np.where(textured & (ncc < MISMATCH_NCC))):
        A, B = Ba[bz, bx], Bb[bz, bx]
        du, dv, _ = phase_shift(A, B)
        if math.hypot(du, dv) > lim:
            continue
        iu, iv = int(round(du)), int(round(dv))
        h, w = A.shape
        a2 = A[max(0, -iv):h - max(0, iv), max(0, -iu):w - max(0, iu)]
        b2 = B[max(0, iv):h - max(0, -iv), max(0, iu):w - max(0, -iu)]
        if a2.size < 0.4 * A.size:
            continue
        ncc[bz, bx] = max(ncc[bz, bx], _ncc(a2, b2), _ncc(_coarse(a2, COARSE_M / mpp), _coarse(b2, COARSE_M / mpp)))
    return {"box": [bx0_, bz0_, bx1_, bz1_], "valid": valid, "textured": textured, "sharp": (sa, sb),
            "mean": (ma, mb), "ncc": ncc, "nb": (nb_x, nb_z)}


def _ncc(a, b):
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).mean() / (np.sqrt((a * a).mean() * (b * b).mean()) + 1e-6))


def _coarse(a, f):
    """Block-average a 2-D array by about f pixels (fine leaf texture that sways and leans between shots
    averages out; buildings, roads and anything covering the picture stay)."""
    f = max(1, int(round(f)))
    h, w = (a.shape[0] // f) * f, (a.shape[1] // f) * f
    return a[:h, :w].reshape(h // f, f, w // f, f).mean(axis=(1, 3))


def _neighbours(shots, key):
    i, j = key
    for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        if (i + di, j + dj) in shots:
            yield (i + di, j + dj)


def check(cap, size=None, planned=None, mpp=None, log=print, progress_every=200):
    """Run every check on a Captures object (aligned and brightness-matched first, here if not yet), so
    it judges the shots as the map will use them. planned: optional list of (i, j) cells that should
    exist. Returns the result dict (also written)."""
    if not cap.gains or getattr(cap, "reg", None) is None:
        cap.prepare(gains=True, water=False)
    mpp = mpp or float(cap.meta["calibration"]["metresPerPixel"])
    shots = cap.shots
    keys = sorted(shots)
    per = {k: {"blocks": 0, "blur": 0, "mismatch": 0, "worst": None, "issues": {}} for k in keys}
    seams = []
    pairs = [(k, (k[0] + 1, k[1])) for k in keys if (k[0] + 1, k[1]) in shots] + \
            [(k, (k[0], k[1] + 1)) for k in keys if (k[0], k[1] + 1) in shots]
    mism_with = {k: set() for k in keys}
    log(f"Checking {len(keys)} shots: {len(pairs)} overlapping pairs")
    for n, (ka, kb) in enumerate(pairs, 1):
        r = compare_pair(cap, shots[ka], shots[kb], mpp)
        if n % progress_every == 0:
            log(f"  {n}/{len(pairs)} pairs")
        if r is None:
            continue
        sa, sb = r["sharp"]
        tex = r["textured"]
        blur_a = tex & (sb > sa * BLUR_RATIO)
        blur_b = tex & (sa > sb * BLUR_RATIO)
        # content that differs, not explained by one side being blurred
        mism = tex & (r["ncc"] < MISMATCH_NCC) & ~blur_a & ~blur_b
        ntex = int(tex.sum())
        for k, bl, other in ((ka, blur_a, kb), (kb, blur_b, ka)):
            p = per[k]
            p["blocks"] += ntex
            p["blur"] += int(bl.sum())
            p["mismatch"] += int(mism.sum())
            if mism.sum() >= 2:
                mism_with[k].add(other)
            score = int(bl.sum()) * 2 + int(mism.sum())
            if score and (p["worst"] is None or score > p["worst"]["score"]):
                bz, bx = np.unravel_index(np.argmax(bl * 2 + mism), bl.shape)
                x0, z0, x1, z1 = r["box"]
                p["worst"] = {"score": score, "with": shots[other]["file"],
                              "at": [x0 + (bx + 0.5) * BLOCK_M, z1 - (bz + 0.5) * BLOCK_M]}
        # brightness step left after matching, along the shared edge (land, valid blocks)
        ma, mb = r["mean"]
        v = r["valid"]
        if v.sum() >= 3:
            ga = cap.gains.get(shots[ka]["file"], np.ones(3)).mean()
            gb = cap.gains.get(shots[kb]["file"], np.ones(3)).mean()
            step = abs(math.log((float(ma[v].mean()) + 1) / (float(mb[v].mean()) + 1)))
            if step > SEAM_STEP:
                seams.append({"a": shots[ka]["file"], "b": shots[kb]["file"], "step": round(step, 3),
                              "gains": [round(float(ga), 3), round(float(gb), 3)]})

    for k in keys:
        p = per[k]
        nb = max(p["blocks"], 1)
        if p["blocks"] >= MIN_BLOCKS and p["blur"] >= max(MIN_BLOCKS, BLUR_SHARE * nb):
            p["issues"]["blurry"] = f"less sharp than its neighbours in {p['blur']} of {p['blocks']} compared blocks"
        # content differences: blame the shot that disagrees with two or more neighbours; when only one
        # pair disagrees and neither side does elsewhere, both are listed (retaking two shots is cheap)
        if p["blocks"] >= MIN_BLOCKS and p["mismatch"] >= max(MIN_BLOCKS // 2, MISMATCH_SHARE * nb):
            if len(mism_with[k]) >= 2 or all(len(mism_with[o]) < 2 for o in mism_with[k]):
                p["issues"]["mismatch"] = (f"shows something different from {len(mism_with[k])} neighbour(s) "
                                           f"in {p['mismatch']} of {p['blocks']} blocks")

    # whole-picture checks
    by_sha, order = {}, []
    with open(os.path.join(cap.folder, "shots.jsonl"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                order.append(json.loads(line))
    last = {(s["i"], s["j"]): n for n, s in enumerate(order)}
    order = [s for n, s in enumerate(order) if last[(s["i"], s["j"])] == n]      # a retaken shot: its newest line
    prev_small = None
    for s in order:
        k = (s["i"], s["j"])
        if k not in per:
            continue
        sha = s.get("sha256")
        if sha:
            if sha in by_sha and by_sha[sha] != k:
                per[k]["issues"]["duplicate"] = f"same file as {shots[by_sha[sha]]['file']}"
            by_sha.setdefault(sha, k)
        img = cap.image(s)
        g = _gray(np.asarray(Image.fromarray(img).resize((160, 90), Image.BILINEAR), np.float32))
        cx0, cz0, cx1, cz1 = s["cell"]
        gx, gz = np.meshgrid(np.linspace(cx0, cx1, 9), np.linspace(cz0, cz1, 9))
        sea = float((cap.ground.at_raw(gx, gz) > 1.0).mean()) < MIN_LAND
        if g.mean() < 25:
            per[k]["issues"]["dark"] = f"almost black (mean {g.mean():.0f})"
        elif g.std() < 5 and not sea:
            per[k]["issues"]["blank"] = f"almost flat (spread {g.std():.1f})"
        if prev_small is not None and float(np.abs(g - prev_small).mean()) < 0.6 and not sea:
            per[k]["issues"]["frozen"] = "same picture as the shot taken before it"
        prev_small = g
        gain = cap.gains.get(s["file"])
        if gain is not None and float(np.abs(np.log(gain)).max()) > 0.38:
            per[k]["issues"]["brightness"] = f"exposure far off its neighbours (factor {float(gain.mean()):.2f})"

    missing = [list(c) for c in (planned or []) if c not in shots]
    flagged = {shots[k]["file"]: {"cell": list(k), "issues": p["issues"], "worst": p["worst"]}
               for k, p in per.items() if p["issues"]}
    retake = sorted(f for f, v in flagged.items() if any(i in FATAL for i in v["issues"]))
    res = {"schema": "PatchAtlasCaptureQA/1", "tool": QA_VERSION,
           "checked": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
           "shots": len(keys), "pairs": len(pairs), "flagged": flagged, "retake": retake,
           "seams": sorted(seams, key=lambda d: -d["step"])[:200], "missing": missing,
           "status": "passed" if not retake and not missing else "flagged",
           "shotsManifestSha256": cap._cache_key(),
           "thresholds": {"blockMetres": BLOCK_M, "blurRatio": BLUR_RATIO, "mismatchNcc": MISMATCH_NCC,
                          "blurShare": BLUR_SHARE, "mismatchShare": MISMATCH_SHARE, "seamStep": SEAM_STEP,
                          "blendMetres": BLEND_M, "minLand": MIN_LAND}}
    qa = os.path.join(cap.folder, "qa")
    os.makedirs(qa, exist_ok=True)
    with open(os.path.join(qa, "qa.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    with open(os.path.join(qa, "retake.txt"), "w", encoding="utf-8") as f:
        f.write("".join(n + "\n" for n in retake))
    write_report(cap, res, mpp)
    log(f"Check: {len(retake)} shot(s) to retake, {len(flagged) - len(retake)} warning(s), "
        f"{len(res['seams'])} seam(s), {len(missing)} missing. Report: {os.path.join(qa, 'report.html')}")
    return res


COLOURS = {"blurry": (230, 60, 60), "mismatch": (245, 150, 30), "frozen": (170, 70, 220), "duplicate": (170, 70, 220),
           "dark": (90, 90, 90), "blank": (90, 90, 90), "brightness": (240, 220, 60)}


def write_report(cap, res, mpp):
    """qa/report.html: an overview of the grid (problem shots coloured) and side-by-side crops."""
    qa = os.path.join(cap.folder, "qa")
    keys = list(cap.shots)
    if not keys:
        return
    i0, i1 = min(k[0] for k in keys), max(k[0] for k in keys)
    j0, j1 = min(k[1] for k in keys), max(k[1] for k in keys)
    for c in res["missing"]:
        i0, i1, j0, j1 = min(i0, c[0]), max(i1, c[0]), min(j0, c[1]), max(j1, c[1])
    px = 12
    ov = np.zeros(((j1 - j0 + 1) * px, (i1 - i0 + 1) * px, 3), np.uint8)
    ov[:] = (40, 40, 40)
    for k in keys:
        x, y = (k[0] - i0) * px, (j1 - k[1]) * px
        ov[y + 1:y + px - 1, x + 1:x + px - 1] = (60, 140, 80)
    for name, v in res["flagged"].items():
        k = v["cell"]
        col = next((COLOURS[i] for i in COLOURS if i in v["issues"]), (200, 200, 200))
        x, y = (k[0] - i0) * px, (j1 - k[1]) * px
        ov[y + 1:y + px - 1, x + 1:x + px - 1] = col
    for c in res["missing"]:
        x, y = (c[0] - i0) * px, (j1 - c[1]) * px
        ov[y + 1:y + px - 1, x + 1:x + px - 1] = (15, 15, 15)
    Image.fromarray(ov).save(os.path.join(qa, "overview.png"))
    rows = []
    crops = os.path.join(qa, "crops")
    shutil.rmtree(crops, ignore_errors=True)
    os.makedirs(crops, exist_ok=True)
    by_file = {s["file"]: s for s in cap.shots.values()}
    for name, v in sorted(res["flagged"].items(), key=lambda kv: kv[0]):
        cell = ""
        w = v.get("worst")
        if w:
            x, z = w["at"]
            half = 64 * mpp
            X = x - half + (np.arange(128) + 0.5) * mpp
            Z = z + half - (np.arange(128) + 0.5) * mpp
            XX, ZZ = np.meshgrid(X, Z)
            pics = []
            for f in (name, w["with"]):
                smp, ok = cap.sample(by_file[f], XX, ZZ)
                pics.append(np.clip(smp, 0, 255).astype(np.uint8).reshape(128, 128, 3))
            pair = np.concatenate([pics[0], np.full((128, 4, 3), 255, np.uint8), pics[1]], axis=1)
            cp = os.path.join(crops, name.replace(".jpg", "") + ".jpg")
            Image.fromarray(pair).resize((520, 256), Image.NEAREST).save(cp, quality=90)
            cell = (f'<img src="crops/{html.escape(os.path.basename(cp))}" alt="this shot (left) and '
                    f'{html.escape(w["with"])} (right) over the same ground"><br>'
                    f'<small>left: this shot, right: {html.escape(w["with"])}, around x {x:.0f}, z {z:.0f}</small>')
        issues = "<br>".join(f"<b>{html.escape(i)}</b>: {html.escape(t)}" for i, t in v["issues"].items())
        retake = "retake" if name in res["retake"] else "warning"
        rows.append(f'<tr><td><a href="../shots/{html.escape(name)}">{html.escape(name)}</a><br>{retake}</td>'
                    f"<td>{issues}</td><td>{cell}</td></tr>")
    seams = "".join(f"<li>{html.escape(s['a'])} / {html.escape(s['b'])}: {s['step'] * 100:.0f}% brighter/darker</li>"
                    for s in res["seams"][:40])
    legend = " ".join(f'<span style="background:rgb{c};padding:0 6px">&nbsp;</span> {n}' for n, c in COLOURS.items())
    doc = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Capture check</title>
<style>body{{font:14px system-ui;margin:24px;background:#111;color:#eee}}td{{vertical-align:top;padding:8px;border-top:1px solid #333}}
a{{color:#fdb92e}}img{{max-width:100%}}.ov{{image-rendering:pixelated;width:{min(900, ov.shape[1] * 2)}px}}</style></head><body>
<h1>Capture check: {html.escape(res['status'])}</h1>
<p>{res['shots']} shots, {res['pairs']} overlapping pairs compared. <b>{len(res['retake'])}</b> to retake,
{len(res['flagged']) - len(res['retake'])} warnings, {len(res['missing'])} missing, {len(res['seams'])} seams.
Checked {html.escape(res['checked'])} ({html.escape(res['tool'])}).</p>
<p>To fix: <code>map_capture.py retake --captures "{html.escape(cap.folder)}"</code>, then run the capture again
(it takes only those shots), then check again.</p>
<p>North is up. Green = fine, black = missing. {legend}</p><img class="ov" src="overview.png" alt="grid of shots">
<table>{''.join(rows) or '<tr><td>No problem shots.</td></tr>'}</table>
<h2>Seams left after brightness matching</h2><ul>{seams or '<li>None.</li>'}</ul></body></html>"""
    with open(os.path.join(qa, "report.html"), "w", encoding="utf-8") as f:
        f.write(doc)


def retake(folder, names):
    """Move these shots aside and drop them from shots.jsonl, so the next capture run takes them again.
    Returns the number moved."""
    names = set(names)
    if not names:
        return 0
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    rej = os.path.join(folder, "shots-rejected", stamp)
    os.makedirs(rej, exist_ok=True)
    src = os.path.join(folder, "shots.jsonl")
    shutil.copyfile(src, os.path.join(rej, "shots.jsonl.before"))
    keep, moved = [], 0
    with open(src, encoding="utf-8") as f:
        lines = [l for l in f if l.strip()]
    for line in lines:
        s = json.loads(line)
        if s["file"] in names:
            continue
        keep.append(line if line.endswith("\n") else line + "\n")
    for n in names:
        p = os.path.join(folder, "shots", n)
        if os.path.exists(p):
            shutil.move(p, os.path.join(rej, n))
            moved += 1
    tmp = src + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(keep)
    os.replace(tmp, src)
    return moved


def summary(res, accepted=False):
    """What goes into pack.json provenance.satellite.qa."""
    return {"tool": res["tool"], "checked": res["checked"], "status": "accepted" if accepted and res["status"] != "passed"
            else res["status"], "retake": len(res["retake"]), "warnings": len(res["flagged"]) - len(res["retake"]),
            "missing": len(res["missing"]), "seams": len(res["seams"]), "shotsManifestSha256": res["shotsManifestSha256"]}

