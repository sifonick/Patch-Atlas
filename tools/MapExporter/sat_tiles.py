#!/usr/bin/env python3
"""Satellite imagery for Patch Atlas map packs, read from the map's own files.

Every DayZ terrain carries its satellite image: the map maker's satellite texture is
cut into overlapping squares (`<world>/data/layers/s_XXX_YYY_lco.paa`), and each
square has a terrain material (`p_XXX-YYY_lNN.rvmat`) that says exactly where it
lies on the ground. This module finds those files inside the map's PBOs, decodes
them (PAA = DXT1/DXT5, usually LZO-compressed), cuts off the overlaps and writes
256 px XYZ tiles in the same layout as the official maps' `sat` layer:

    maps/atlas/tiles/<id>/sat/{z}/{x}/{y}.jpg

Nothing needs installing beyond numpy and Pillow; PBO, rapified config, PAA,
LZO and DXT are all read here in plain Python.

    python sat_tiles.py <mod folder or .pbo> [...] --world deerisle --size 16384 --out <folder> [--max-zoom 6]
    python sat_tiles.py <mod folder> --world deerisle --size 16384 --preview sat.jpg
"""
import argparse
import concurrent.futures as cf
import glob
import math
import os
import re
import struct
import sys
import time

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


# --------------------------------------------------------------------------- PBO

CPRS = 0x43707273
VERS = 0x56657273


def _cstr(buf, pos):
    end = buf.index(b"\0", pos)
    return buf[pos:end].decode("latin-1"), end + 1


def lzss_decompress(data, out_len):
    out = bytearray()
    i = 0
    while len(out) < out_len and i < len(data):
        flags = data[i]
        i += 1
        for bit in range(8):
            if len(out) >= out_len or i >= len(data):
                break
            if flags & (1 << bit):
                out.append(data[i])
                i += 1
            else:
                if i + 1 >= len(data):
                    break
                b1, b2 = data[i], data[i + 1]
                i += 2
                rpos = len(out) - (b1 | ((b2 & 0xF0) << 4))
                for k in range((b2 & 0x0F) + 3):
                    p = rpos + k
                    out.append(out[p] if 0 <= p < len(out) else 0x20)
    return bytes(out[:out_len])


class Pbo:
    """Reads a PBO's file list, and single files on demand (no need to load the whole archive)."""

    def __init__(self, path):
        self.path = path
        self.prefix = ""
        self.entries = {}  # lower-case name -> (name, method, orig, offset, size)
        with open(path, "rb") as fh:
            head = fh.read(1 << 20)
            pos, first, raw = 0, True, []
            while True:
                while True:
                    try:
                        name, p2 = _cstr(head, pos)
                        if p2 + 20 > len(head):
                            raise ValueError
                        break
                    except ValueError:
                        more = fh.read(1 << 20)
                        if not more:
                            raise ValueError("not a readable PBO")
                        head += more
                pos = p2
                method, orig, _r, _t, size = struct.unpack_from("<5I", head, pos)
                pos += 20
                if first and name == "" and method == VERS:
                    while True:
                        while b"\0\0" not in head[pos:] and len(head) - pos < 65536:
                            more = fh.read(1 << 20)
                            if not more:
                                break
                            head += more
                        k, pos = _cstr(head, pos)
                        if not k:
                            break
                        v, pos = _cstr(head, pos)
                        if k.lower() == "prefix":
                            self.prefix = v
                    first = False
                    continue
                first = False
                if name == "":
                    break
                raw.append((name, method, orig, size))
        off = pos
        for name, method, orig, size in raw:
            self.entries[name.replace("/", "\\").lower()] = (name, method, orig, off, size)
            off += size
        self.prefix = self.prefix.replace("/", "\\").strip("\\").lower()

    def read(self, key):
        name, method, orig, off, size = self.entries[key]
        with open(self.path, "rb") as fh:
            fh.seek(off)
            data = fh.read(size)
        if method == CPRS and orig and orig != size:
            data = lzss_decompress(data, orig)
        return data


# --------------------------------------------------------------------------- rapified config (binarized .rvmat)

def _cint(b, p):
    v = s = 0
    while True:
        c = b[p]
        p += 1
        v |= (c & 0x7F) << s
        s += 7
        if not c & 0x80:
            return v, p


def _rap_array(b, p):
    n, p = _cint(b, p)
    out = []
    for _ in range(n):
        t = b[p]
        p += 1
        if t in (0, 4):
            s, p = _cstr(b, p)
            out.append(s)
        elif t == 1:
            out.append(struct.unpack_from("<f", b, p)[0])
            p += 4
        elif t == 2:
            out.append(struct.unpack_from("<i", b, p)[0])
            p += 4
        elif t == 3:
            sub, p = _rap_array(b, p)
            out.append(sub)
        else:
            raise ValueError("bad array element")
    return out, p


def _rap_class(b, p):
    _inh, p = _cstr(b, p)
    n, p = _cint(b, p)
    cls = {}
    for _ in range(n):
        t = b[p]
        p += 1
        if t == 0:
            name, p = _cstr(b, p)
            off = struct.unpack_from("<I", b, p)[0]
            p += 4
            cls[name.lower()] = _rap_class(b, off)[0]
        elif t == 1:
            sub = b[p]
            p += 1
            name, p = _cstr(b, p)
            if sub in (0, 4):
                v, p = _cstr(b, p)
            elif sub == 1:
                v = struct.unpack_from("<f", b, p)[0]
                p += 4
            else:
                v = struct.unpack_from("<i", b, p)[0]
                p += 4
            cls[name.lower()] = v
        elif t == 2:
            name, p = _cstr(b, p)
            cls[name.lower()], p = _rap_array(b, p)
        elif t in (3, 4):
            _name, p = _cstr(b, p)
        elif t == 5:
            p += 4
            name, p = _cstr(b, p)
            cls[name.lower()], p = _rap_array(b, p)
        else:
            raise ValueError("bad class entry")
    return cls, p


_TOK = re.compile(r'"(?:[^"]|"")*"|[A-Za-z_][\w.]*(?:\[\])?|-?[\d.]+(?:e[-+]?\d+)?|[{}=;,:]', re.I)


def _text_config(s):
    s = re.sub(r"//[^\n]*|/\*.*?\*/", "", s, flags=re.S)
    toks = _TOK.findall(s)
    i = 0

    def val(t):
        if t.startswith('"'):
            return t[1:-1].replace('""', '"')
        try:
            return float(t)
        except ValueError:
            return t

    def arr():
        nonlocal i
        out = []
        i += 1  # {
        while toks[i] != "}":
            if toks[i] == "{":
                out.append(arr())
            elif toks[i] != ",":
                out.append(val(toks[i]))
                i += 1
            else:
                i += 1
        i += 1
        return out

    def body(stop):
        nonlocal i
        cls = {}
        while i < len(toks) and toks[i] != stop:
            t = toks[i]
            if t.lower() == "class":
                name = toks[i + 1].lower()
                i += 2
                if toks[i] == ":":
                    i += 2
                if toks[i] == "{":
                    i += 1
                    cls[name] = body("}")
                    i += 1
                if i < len(toks) and toks[i] == ";":
                    i += 1
            elif i + 1 < len(toks) and toks[i + 1] == "=":
                name = t.lower().rstrip("[]")
                i += 2
                if toks[i] == "{":
                    cls[name] = arr()
                else:
                    cls[name] = val(toks[i])
                    i += 1
                if i < len(toks) and toks[i] == ";":
                    i += 1
            else:
                i += 1
        return cls

    return body(None)


def read_config(data):
    if data[:4] == b"\0raP":
        enum_off = struct.unpack_from("<I", data, 12)[0]  # noqa: F841  (enums unused in materials)
        return _rap_class(data, 16)[0]
    return _text_config(data.decode("latin-1"))


def sat_transform(cfg):
    """(texture name, uvTransform dict) of the material's satellite stage, or None."""
    for k, v in cfg.items():
        if not (k.startswith("stage") and isinstance(v, dict)):
            continue
        tex = str(v.get("texture", ""))
        base = re.split(r"[\\/]", tex.lower())[-1]
        if not re.match(r"s_\d+_\d+_", base):
            continue
        tg = v.get("texgen")
        tgc = cfg.get(f"texgen{int(float(tg))}") if tg is not None else None
        uvt = (tgc or v).get("uvtransform")
        if isinstance(uvt, dict):
            return base, uvt
    return None


# --------------------------------------------------------------------------- PAA

def lzo1x_decompress(src, out_len):
    """Plain-Python LZO1X decompressor (the format PAA uses for large DXT mipmaps)."""
    dst = bytearray()
    ip = 0
    n = len(src)

    def lits(cnt):
        nonlocal ip
        dst.extend(src[ip:ip + cnt])
        ip += cnt

    def copy_match(dist, cnt):
        start = len(dst) - dist
        if start < 0:
            raise ValueError("LZO: bad match")
        if dist >= cnt:
            dst.extend(dst[start:start + cnt])
        else:
            chunk = dst[start:]
            reps, rem = divmod(cnt, dist)
            dst.extend(chunk * reps + chunk[:rem])

    state = None  # None: expect a literal run; else: in match loop with t already read
    t = src[0]
    if t > 17:
        ip = 1
        t -= 17
        if t < 4:
            lits(t)
            t = src[ip]
            ip += 1
            state = "match"
        else:
            lits(t)
            state = "first"
    while True:
        if state is None:
            t = src[ip]
            ip += 1
            if t >= 16:
                state = "match"
            else:
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 15 + src[ip]
                    ip += 1
                lits(t + 3)
                state = "first"
            continue
        if state == "first":
            t = src[ip]
            ip += 1
            if t < 16:
                dist = 1 + 0x0800 + (t >> 2) + (src[ip] << 2)
                ip += 1
                copy_match(dist, 3)
                st = src[ip - 2] & 3
                if st == 0:
                    state = None
                    continue
                lits(st)
                t = src[ip]
                ip += 1
            state = "match"
        # state == "match": t holds the instruction byte
        while True:
            if t >= 64:
                dist = 1 + ((t >> 2) & 7) + (src[ip] << 3)
                ip += 1
                copy_match(dist, (t >> 5) + 1)
            elif t >= 32:
                t &= 31
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 31 + src[ip]
                    ip += 1
                dist = 1 + ((src[ip] | (src[ip + 1] << 8)) >> 2)
                ip += 2
                copy_match(dist, t + 2)
            elif t >= 16:
                hi = (t & 8) << 11
                t &= 7
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 7 + src[ip]
                    ip += 1
                d = hi + ((src[ip] | (src[ip + 1] << 8)) >> 2)
                ip += 2
                if d == 0:
                    return bytes(dst[:out_len])
                copy_match(d + 0x4000, t + 2)
            else:
                dist = 1 + (t >> 2) + (src[ip] << 2)
                ip += 1
                copy_match(dist, 2)
            st = src[ip - 2] & 3
            if st == 0:
                state = None
                break
            lits(st)
            t = src[ip]
            ip += 1
            if ip > n:
                raise ValueError("LZO: overrun")
        if len(dst) >= out_len and state is None and ip >= n:
            return bytes(dst[:out_len])


def lz4_block_decompress(src, out_len):
    dst = bytearray()
    i, n = 0, len(src)
    while i < n:
        tok = src[i]
        i += 1
        ln = tok >> 4
        if ln == 15:
            while True:
                c = src[i]
                i += 1
                ln += c
                if c != 255:
                    break
        dst.extend(src[i:i + ln])
        i += ln
        if i >= n or len(dst) >= out_len:
            break
        off = src[i] | (src[i + 1] << 8)
        i += 2
        ml = tok & 15
        if ml == 15:
            while True:
                c = src[i]
                i += 1
                ml += c
                if c != 255:
                    break
        ml += 4
        start = len(dst) - off
        if off <= 0 or start < 0:
            raise ValueError("LZ4: bad match")
        if off >= ml:
            dst.extend(dst[start:start + ml])
        else:
            chunk = dst[start:]
            reps, rem = divmod(ml, off)
            dst.extend(chunk * reps + chunk[:rem])
    return bytes(dst[:out_len])


def _rgb565(c):
    c = c.astype(np.uint32)
    r = (c >> 11) & 31
    g = (c >> 5) & 63
    b = c & 31
    return np.stack([(r * 527 + 23) >> 6, (g * 259 + 33) >> 6, (b * 527 + 23) >> 6], -1).astype(np.int32)


def _dxt_color(blocks, alpha1bit):
    """blocks: (N, 8) uint8 colour blocks -> (N, 16, 3) uint8."""
    c0 = blocks[:, 0].astype(np.uint16) | (blocks[:, 1].astype(np.uint16) << 8)
    c1 = blocks[:, 2].astype(np.uint16) | (blocks[:, 3].astype(np.uint16) << 8)
    p0, p1 = _rgb565(c0), _rgb565(c1)
    four = (c0 > c1)[:, None] | (not alpha1bit)
    pal = np.empty((len(blocks), 4, 3), np.int32)
    pal[:, 0], pal[:, 1] = p0, p1
    pal[:, 2] = np.where(four, (2 * p0 + p1) // 3, (p0 + p1) // 2)
    pal[:, 3] = np.where(four, (p0 + 2 * p1) // 3, 0)
    bits = blocks[:, 4:8].astype(np.uint32)
    idx = bits[:, 0] | (bits[:, 1] << 8) | (bits[:, 2] << 16) | (bits[:, 3] << 24)
    sel = (idx[:, None] >> (2 * np.arange(16, dtype=np.uint32))[None, :]) & 3
    return np.take_along_axis(pal, sel[..., None].astype(np.int64), 1).astype(np.uint8)


def decode_dxt(data, w, h, kind):
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    bsz = 8 if kind == 1 else 16
    raw = np.frombuffer(data, np.uint8, bw * bh * bsz).reshape(-1, bsz)
    col = _dxt_color(raw if kind == 1 else raw[:, 8:], kind == 1)
    img = col.reshape(bh, bw, 4, 4, 3).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 3)
    return img[:h, :w]


def read_paa(data, max_side=None):
    """Decode a PAA to an RGB uint8 array. Takes the largest mipmap no wider than max_side."""
    typ = struct.unpack_from("<H", data, 0)[0]
    p = 2
    offsets = []
    while data[p:p + 4] == b"GGAT":
        name = data[p + 4:p + 8]
        ln = struct.unpack_from("<I", data, p + 8)[0]
        if name == b"SFFO":
            offsets = [o for o in struct.unpack_from(f"<{ln // 4}I", data, p + 12) if o]
        p += 12 + ln
    npal = struct.unpack_from("<H", data, p)[0]
    p += 2 + npal * 3
    if not offsets:
        offsets = [p]
    mips = []
    for off in offsets:
        if off + 7 > len(data):
            break
        w, h = struct.unpack_from("<HH", data, off)
        if w == 0 or h == 0:
            break
        size = data[off + 4] | (data[off + 5] << 8) | (data[off + 6] << 16)
        mips.append((w, h, off + 7, size))
    if not mips:
        raise ValueError("PAA has no mipmaps")
    pick = mips[0]
    if max_side:
        for m in mips:
            if (m[0] & 0x7FFF) <= max_side:
                pick = m
                break
    w, h, off, size = pick
    comp = bool(w & 0x8000)
    w &= 0x7FFF
    body = data[off:off + size]
    if typ in (0xFF01, 0xFF05, 0xFF03):
        kind = 1 if typ == 0xFF01 else 5
        need = max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * (8 if kind == 1 else 16)
        if comp or len(body) != need:
            try:
                body = lzo1x_decompress(body, need)
            except (IndexError, ValueError):
                body = lz4_block_decompress(body, need)
        if len(body) < need:
            raise ValueError("PAA: short mipmap")
        return decode_dxt(body, w, h, kind)
    if typ == 0x8888:
        need = w * h * 4
        if len(body) != need:
            body = lzss_decompress(body, need)
        a = np.frombuffer(body, np.uint8, need).reshape(h, w, 4)
        return a[..., [2, 1, 0]].copy()  # BGRA
    raise ValueError(f"PAA type {typ:#06x} not supported")


# --------------------------------------------------------------------------- find the layers

LAYER_RX = re.compile(r"(^|\\)s_(\d+)_(\d+)_lco\.paa$")
RVMAT_RX = re.compile(r"(^|\\)p_\d+-\d+_l\d+\.rvmat$")


def find_pbos(sources):
    out = []
    for s in sources:
        s = s.strip().strip('"')
        if not s:
            continue
        if os.path.isfile(s) and s.lower().endswith(".pbo"):
            out.append(s)
        elif os.path.isdir(s):
            out += sorted(glob.glob(os.path.join(s, "**", "*.pbo"), recursive=True))
    seen, res = set(), []
    for p in out:
        k = os.path.normcase(os.path.abspath(p))
        if k not in seen:
            seen.add(k)
            res.append(p)
    return res


def find_layers(sources, world=None):
    """Scan PBO file lists. Returns {"tiles": {(i,j): (pbo, key)}, "rvmats": [(pbo, key)], "folder": str} or None."""
    groups = {}
    skipped = []
    for path in find_pbos(sources):
        try:
            pbo = Pbo(path)
        except Exception:
            skipped.append(os.path.basename(path))
            continue
        for key in pbo.entries:
            full = (pbo.prefix + "\\" + key) if pbo.prefix else key
            m = LAYER_RX.search(full)
            if m:
                folder = full[:m.start(2) - 2].rstrip("\\")
                groups.setdefault(folder, {"tiles": {}, "rvmats": []})["tiles"][(int(m.group(2)), int(m.group(3)))] = (pbo, key)
            elif RVMAT_RX.search(full):
                folder = full.rsplit("\\", 1)[0]
                groups.setdefault(folder, {"tiles": {}, "rvmats": []})["rvmats"].append((pbo, key))
    best = None
    for folder, g in groups.items():
        if not g["tiles"]:
            continue
        score = len(g["tiles"]) + (10 ** 6 if world and re.search(r"(^|\\)" + re.escape(world.lower()) + r"(\\|$)", folder) else 0)
        if best is None or score > best[0]:
            best = (score, folder, g)
    if not best:
        return None, skipped
    g = best[2]
    g["folder"] = best[1]
    return g, skipped


# --------------------------------------------------------------------------- where each square lies

def layout_from_rvmats(g, size):
    """Fit the grid from the materials: square i,j covers world X/Z ranges, and its texture
    coordinates are u = au*X + cu, v = av*Z + cv. Returns dict or None."""
    per_tile = {}
    for pbo, key in g["rvmats"]:
        try:
            cfg = read_config(pbo.read(key))
            st = sat_transform(cfg)
        except Exception:
            continue
        if not st:
            continue
        base, uvt = st
        m = re.match(r"s_(\d+)_(\d+)_", base)
        ij = (int(m.group(1)), int(m.group(2)))
        if ij in per_tile:
            continue
        try:
            a, up, d, pos = ([float(x) for x in uvt[k]] for k in ("aside", "up", "dir", "pos"))
        except (KeyError, TypeError, ValueError):
            continue
        # u = a[0]*X + up[0]*Y + d[0]*Z + pos[0];  v = a[1]*X + up[1]*Y + d[1]*Z + pos[1]
        if abs(d[0]) > 1e-9 or abs(a[1]) > 1e-9 or a[0] == 0 or d[1] == 0:
            continue  # not an axis-aligned square
        per_tile[ij] = (a[0], pos[0], d[1], pos[1])
    if not per_tile:
        return None
    au = float(np.median([v[0] for v in per_tile.values()]))
    av = float(np.median([v[2] for v in per_tile.values()]))
    # X where u = 0 for each column, Z where v = 0 for each row; fit linear in the index
    xi = np.array([(ij[0], -v[1] / v[0]) for ij, v in per_tile.items()])
    zj = np.array([(ij[1], -v[3] / v[2]) for ij, v in per_tile.items()])

    def fit(arr, step=None):
        if step is None and len(np.unique(arr[:, 0])) >= 2:
            k, b = np.polyfit(arr[:, 0], arr[:, 1], 1)
            return float(b), float(k)
        step = step or 0.0
        return float(np.median(arr[:, 1] - arr[:, 0] * step)), step

    w_x, w_z = 1 / abs(au), 1 / abs(av)
    x0, sx = fit(xi)
    z0, sz = fit(zj)
    if sx == 0.0 and sz != 0.0:
        x0, sx = fit(xi, abs(sz))
    if sz == 0.0 and sx != 0.0:
        z0, sz = fit(zj, -abs(sx))
    if sx == 0.0 or sz == 0.0:
        return None
    return {"source": f"materials ({len(per_tile)} squares)", "au": au, "av": av,
            "x0": x0, "sx": sx, "z0": z0, "sz": sz, "wx": w_x, "wz": w_z}


def _overlap_px(a, b, axis):
    """Overlap, in pixels, between neighbouring squares a (left/top) and b, by matching their edges."""
    best, best_o = None, 0
    t = a.shape[1 - axis] if axis == 0 else a.shape[0]
    for o in range(2, min(160, t // 3)):
        if axis == 0:
            ea, eb = a[:, -o:], b[:, :o]
        else:
            ea, eb = a[-o:, :], b[:o, :]
        err = float(np.mean(np.abs(ea.astype(np.int16) - eb.astype(np.int16))))
        if best is None or err < best:
            best, best_o = err, o
    return best_o, best


def layout_guess(g, size, decode):
    """No usable materials: assume the squares cover the map edge to edge, and measure the overlap."""
    ii = sorted({ij[0] for ij in g["tiles"]})
    jj = sorted({ij[1] for ij in g["tiles"]})
    n = max(len(ii), len(jj))
    a = decode((0, 0))
    T = a.shape[1]
    o = 32
    if (1, 0) in g["tiles"]:
        o, _err = _overlap_px(a, decode((1, 0)), 0)
    step_px = T - o
    mpp = size / (n * step_px)
    W = T * mpp
    sx = step_px * mpp
    x0 = -(o / 2) * mpp
    return {"source": f"guessed (overlap {o} px)", "au": 1 / W, "av": -1 / W, "x0": x0, "sx": sx,
            "z0": size + (o / 2) * mpp, "sz": -sx, "wx": W, "wz": W}


# --------------------------------------------------------------------------- render

def _decode_job(args):
    path, key, max_side = args
    pbo = _PBO_CACHE.get(path) or Pbo(path)
    _PBO_CACHE[path] = pbo
    return read_paa(pbo.read(key), max_side)


_PBO_CACHE = {}


class SatSource:
    def __init__(self, g, size, max_side=None, workers=None):
        self.g = g
        self.size = size
        self.max_side = max_side
        self.cache = {}
        self.workers = workers or max(1, min(8, (os.cpu_count() or 2) - 1))
        self.lay = layout_from_rvmats(g, size) or layout_guess(g, size, self.decode)
        L = self.lay
        self.cols = sorted({ij[0] for ij in g["tiles"]})
        self.rows = sorted({ij[1] for ij in g["tiles"]})
        # core (non-overlapping) world range of each column / row: halfway through each overlap
        xs = [L["x0"] + i * L["sx"] for i in self.cols]
        zs = [L["z0"] + j * L["sz"] for j in self.rows]  # Z where v = 0 (top edge, sz < 0)
        self.xcore = {}
        for k, i in enumerate(self.cols):
            lo = xs[k] if k == 0 else (xs[k - 1] + L["wx"] + xs[k]) / 2
            hi = xs[k] + L["wx"] if k == len(self.cols) - 1 else (xs[k] + L["wx"] + xs[k + 1]) / 2
            self.xcore[i] = (lo, hi)
        self.zcore = {}
        for k, j in enumerate(self.rows):
            top = zs[k] if k == 0 else (zs[k - 1] - L["wz"] + zs[k]) / 2
            bot = zs[k] - L["wz"] if k == len(self.rows) - 1 else (zs[k] - L["wz"] + zs[k + 1]) / 2
            self.zcore[j] = (bot, top)
        self.pool = None

    def close(self):
        if self.pool is not None:
            self.pool.shutdown()
            self.pool = None
        self.cache.clear()

    def decode(self, ij):
        if ij not in self.cache:
            pbo, key = self.g["tiles"][ij]
            self.cache[ij] = read_paa(pbo.read(key), self.max_side)
        return self.cache[ij]

    def prefetch(self, ijs):
        need = [ij for ij in ijs if ij not in self.cache and ij in self.g["tiles"]]
        if not need:
            return
        jobs = [(self.g["tiles"][ij][0].path, self.g["tiles"][ij][1], self.max_side) for ij in need]
        if self.workers > 1 and len(jobs) > 1:
            if self.pool is None:
                self.pool = cf.ProcessPoolExecutor(self.workers)
            for ij, img in zip(need, self.pool.map(_decode_job, jobs)):
                self.cache[ij] = img
        else:
            for ij, job in zip(need, jobs):
                self.cache[ij] = _decode_job(job)

    def drop_rows_above(self, j):
        for ij in [k for k in self.cache if k[1] < j]:
            del self.cache[ij]

    def texel_m(self):
        a = self.decode(next(iter(sorted(self.g["tiles"]))))
        return self.lay["wx"] / a.shape[1]

    def render_band(self, z_top, z_bot, x0, x1, w, h, fill=(46, 58, 52)):
        """Render world box [x0,x1] x [z_bot,z_top] into a w x h RGB array."""
        out = np.empty((h, w, 3), np.uint8)
        out[:] = fill
        L = self.lay
        sx, sz = w / (x1 - x0), h / (z_top - z_bot)
        for j in self.rows:
            zb, zt = self.zcore[j]
            zb, zt = max(zb, z_bot), min(zt, z_top)
            if zt <= zb:
                continue
            py0, py1 = int(round((z_top - zt) * sz)), int(round((z_top - zb) * sz))
            if py1 <= py0:
                continue
            for i in self.cols:
                if (i, j) not in self.g["tiles"]:
                    continue
                xl, xr = self.xcore[i]
                xl, xr = max(xl, x0), min(xr, x1)
                if xr <= xl:
                    continue
                px0, px1 = int(round((xl - x0) * sx)), int(round((xr - x0) * sx))
                if px1 <= px0:
                    continue
                img = self.decode((i, j))
                th, tw = img.shape[:2]
                # world edges of the output pixels -> texture pixels
                wx0, wx1 = x0 + px0 / sx, x0 + px1 / sx
                wz0, wz1 = z_top - py0 / sz, z_top - py1 / sz
                u0 = (L["au"] * wx0 + (L["x0"] + i * L["sx"]) * -L["au"]) * tw
                u1 = (L["au"] * wx1 + (L["x0"] + i * L["sx"]) * -L["au"]) * tw
                ztop_t = L["z0"] + j * L["sz"]
                v0 = (ztop_t - wz0) / L["wz"] * th
                v1 = (ztop_t - wz1) / L["wz"] * th
                box = (max(0.0, u0), max(0.0, v0), min(float(tw), u1), min(float(th), v1))
                if box[2] <= box[0] or box[3] <= box[1]:
                    continue
                piece = Image.fromarray(img).resize((px1 - px0, py1 - py0), Image.BILINEAR if (u1 - u0) <= (px1 - px0) * 1.5 else Image.BOX, box=box)
                out[py0:py1, px0:px1] = np.asarray(piece)
        return out


def _save_jpg(img, path, quality):
    """Full-colour JPEG (no chroma subsampling: keeps roads, shores and field edges crisp)."""
    img.save(path, quality=quality, subsampling=0, optimize=True)


def _sharpen(arr):
    """Light unsharp mask for the finest level: crisper edges, no new detail."""
    from PIL import ImageFilter
    return np.asarray(Image.fromarray(arr).filter(ImageFilter.UnsharpMask(radius=1.2, percent=55, threshold=3)))


def build_sat_tiles(sources, world, size, out_root, max_zoom=6, report=None, quality=90, sharpen=False):
    """Write maps/atlas/tiles/<id>/sat/{z}/{x}/{y}.jpg under out_root (= the tiles/<id> folder).
    quality: JPEG quality (90 by default, full colour). sharpen: light unsharp mask on the finest level.
    Returns the number of max-zoom tiles written, or 0 when no imagery was found."""
    rep = report if report is not None else []
    log("Satellite: looking for the map's satellite layer")
    g, skipped = find_layers(sources, world)
    if skipped:
        rep.append(f"Satellite: {len(skipped)} PBO(s) could not be read (protected or damaged): " + ", ".join(skipped[:8]))
    if not g:
        rep.append("Satellite: no satellite layer (data\\layers\\s_*_lco.paa) found in the map's PBOs; the pack has no sat layer.")
        log("Satellite: none found")
        return 0
    n = 2 ** max_zoom
    S = 256 * n
    src = SatSource(g, size)
    xs = [max(0.0, min(size, v)) for i in src.cols for v in src.xcore[i]]
    zs = [max(0.0, min(size, v)) for j in src.rows for v in src.zcore[j]]
    cover = (max(xs) - min(xs)) * (max(zs) - min(zs)) / float(size * size)
    if cover < 0.5:
        rep.append(f"Satellite: the layer in {g['folder']} covers only {cover:.0%} of the map, so it was not used "
                   "(wrong map folder, or a different world size).")
        log("Satellite: layer does not fit this map, skipped")
        src.close()
        return 0
    tm = src.texel_m()
    # decode a smaller mipmap when the squares are much finer than the output
    target = size / S
    if tm * 2 <= target:
        a0 = src.decode(next(iter(sorted(g["tiles"]))))
        side = a0.shape[1]
        while side > 64 and (src.lay["wx"] / (side / 2)) <= target * 1.01:
            side //= 2
        src.max_side = side
        src.cache.clear()
    L = src.lay
    log(f"Satellite: {len(g['tiles'])} squares in {g['folder']}, {tm:.2f} m per pixel, layout from {L['source']}")
    rep.append(f"Satellite: {len(g['tiles'])} squares from {g['folder']} ({tm:.2f} m/px source), layout from {L['source']}; tiles z0-{max_zoom}, JPEG quality {quality}{', sharpened' if sharpen else ''}.")
    mpp = size / S
    rows_by_z = sorted(src.rows)
    for ty in range(n):
        z_top = size - ty * 256 * mpp
        z_bot = z_top - 256 * mpp
        need = [(i, j) for j in rows_by_z if src.zcore[j][0] < z_top and src.zcore[j][1] > z_bot for i in src.cols]
        src.prefetch(need)
        band = src.render_band(z_top, z_bot, 0, size, S, 256)
        if sharpen:
            band = _sharpen(band)
        for tx in range(n):
            p = os.path.join(out_root, "sat", str(max_zoom), str(tx), f"{ty}.jpg")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            _save_jpg(Image.fromarray(band[:, tx * 256:(tx + 1) * 256]), p, quality)
        js = [j for j in rows_by_z if src.zcore[j][1] > z_bot]
        if js:
            src.drop_rows_above(min(js))
        if (ty + 1) % max(1, n // 16) == 0 or ty == n - 1:
            log(f"Satellite: row {ty + 1}/{n}")
    src.close()
    build_pyramid(out_root, max_zoom, quality)
    return n * n


def build_pyramid(out_root, max_zoom, quality=90):
    """Make sat zoom levels max_zoom-1 .. 0 from the finest level (four tiles -> one)."""
    for z in range(max_zoom - 1, -1, -1):
        m = 2 ** z
        for tx in range(m):
            for ty in range(m):
                canvas = Image.new("RGB", (512, 512))
                for dx in (0, 1):
                    for dy in (0, 1):
                        p = os.path.join(out_root, "sat", str(z + 1), str(2 * tx + dx), f"{2 * ty + dy}.jpg")
                        with Image.open(p) as im:
                            canvas.paste(im.convert("RGB"), (dx * 256, dy * 256))
                p = os.path.join(out_root, "sat", str(z), str(tx), f"{ty}.jpg")
                os.makedirs(os.path.dirname(p), exist_ok=True)
                _save_jpg(canvas.resize((256, 256), Image.LANCZOS), p, quality)
        log(f"Satellite: zoom {z} done")


def main():
    ap = argparse.ArgumentParser(description="Make Patch Atlas satellite tiles from a DayZ map's own satellite layer.")
    ap.add_argument("sources", nargs="+", help="mod folders or .pbo files holding the map")
    ap.add_argument("--world", help="world name (picks the right layer folder when there are several)")
    ap.add_argument("--size", type=float, required=True, help="world size in metres")
    ap.add_argument("--out", help="tiles folder to write (sat/{z}/{x}/{y}.jpg go inside)")
    ap.add_argument("--max-zoom", type=int, default=6)
    ap.add_argument("--quality", type=int, default=90, help="JPEG quality, 1-95 (default 90)")
    ap.add_argument("--sharpen", action="store_true", help="lightly sharpen the finest level")
    ap.add_argument("--preview", help="write one stitched image of the whole map instead (e.g. sat.jpg)")
    ap.add_argument("--preview-px", type=int, default=4096)
    a = ap.parse_args()
    if a.preview:
        g, skipped = find_layers(a.sources, a.world)
        if not g:
            sys.exit("No satellite layer found." + (" Unreadable: " + ", ".join(skipped) if skipped else ""))
        src = SatSource(g, a.size)
        log(f"{len(g['tiles'])} squares, layout from {src.lay['source']}: {src.lay}")
        src.prefetch(sorted(g["tiles"]))
        img = src.render_band(a.size, 0, 0, a.size, a.preview_px, a.preview_px)
        src.close()
        Image.fromarray(img).save(a.preview, quality=88)
        log(f"Wrote {a.preview}")
        return
    if not a.out:
        sys.exit("--out or --preview is needed")
    rep = []
    build_sat_tiles(a.sources, a.world, a.size, a.out, a.max_zoom, rep, a.quality, a.sharpen)
    print("\n".join(rep))


if __name__ == "__main__":
    main()
