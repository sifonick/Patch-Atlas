"""Satellite tiles never land in the repo: screenshot ones are packed for the map gateway,
game-texture or unknown ones are dropped. Run: python3 tools/MapPackInstaller/test_private_sat.py"""
import json, os, shutil, sys, tempfile, zipfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import install_map_pack as imp


def make_repo(d, with_old_sat):
    os.makedirs(os.path.join(d, "data", "buildings"))
    os.makedirs(os.path.join(d, "maps", "atlas"))
    json.dump({"maps": []}, open(os.path.join(d, "data", "buildings", "index.json"), "w"))
    man = {"maps": {}}
    if with_old_sat:
        os.makedirs(os.path.join(d, "maps", "atlas", "tiles", "testmap", "sat", "0", "0"))
        open(os.path.join(d, "maps", "atlas", "tiles", "testmap", "sat", "0", "0", "0.jpg"), "wb").write(b"OLD")
        man["maps"]["testmap"] = {"layers": {"sat": {"tileTemplate": "tiles/testmap/sat/{z}/{x}/{y}.jpg", "maxZoom": 6}}}
    json.dump(man, open(os.path.join(d, "maps", "atlas", "tile-manifest.json"), "w"))


def make_pack(path, provenance):
    pack = {"schema": imp.SCHEMA, "mapId": "testworld", "mapName": "Test", "worldSizeMetres": 2048,
            "counts": {"buildings": 1}}
    if provenance is not None:
        pack["provenance"] = {"satellite": provenance}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("pack.json", json.dumps(pack))
        z.writestr("data/buildings/testworld_buildings.json", json.dumps({"mapId": "testworld", "buildings": []}))
        for zxy in ("0/0/0", "1/0/0", "1/1/1", "2/3/3"):
            z.writestr(f"maps/atlas/tiles/testworld/sat/{zxy}.jpg", b"JPG" + zxy.encode())
            z.writestr(f"maps/atlas/tiles/testworld/topo/{zxy}.jpg", b"TOPO")
        z.writestr("maps/atlas/tile-manifest-testworld.json", json.dumps({"maps": {"testworld": {"layers": {
            "sat": {"tileTemplate": "tiles/testworld/sat/{z}/{x}/{y}.jpg", "maxZoom": 2},
            "topo": {"tileTemplate": "tiles/testworld/topo/{z}/{x}/{y}.jpg", "maxZoom": 2}}}}}))


def run(provenance, with_old_sat=False):
    d = tempfile.mkdtemp()
    try:
        repo, priv, pk = os.path.join(d, "repo"), os.path.join(d, "priv"), os.path.join(d, "p.zip")
        os.makedirs(repo)
        make_repo(repo, with_old_sat)
        make_pack(pk, provenance)
        imp.PRIVATE_BIN = 8  # force several bins
        res = imp.install([pk], repo, "testmap", "Test", private_dir=priv, version=7)
        man = json.load(open(os.path.join(repo, "maps", "atlas", "tile-manifest.json")))["maps"]["testmap"]["layers"]
        new_sat = os.path.join(repo, "maps", "atlas", "tiles", "testmap", "sat")
        sat_files = [f for _, _, fs in os.walk(new_sat) for f in fs]
        privfiles = sorted(os.listdir(priv)) if os.path.isdir(priv) else []
        idx = json.load(open(os.path.join(priv, "sat-v7-index.json"))) if "sat-v7-index.json" in privfiles else {}
        blobs = {}
        for zxy, (b, off, ln) in idx.items():
            with open(os.path.join(priv, f"sat-v7-{b}.bin"), "rb") as f:
                f.seek(off); blobs[zxy] = f.read(ln)
        return res, man, sat_files, privfiles, blobs
    finally:
        shutil.rmtree(d)


fails = 0
def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name)
    fails += 0 if cond else 1

res, man, sat, priv, blobs = run({"method": "Top-down in-game screenshots", "notGameFiles": True, "distribution": "private", "shots": 4})
check("screenshots: no sat tiles in repo", sat == [])
check("screenshots: packed for gateway", res["privateSat"]["tiles"] == 4 and res["privateSat"]["bins"] >= 2)
check("screenshots: blobs round-trip", blobs == {z: b"JPG" + z.encode() for z in ("0/0/0", "1/0/0", "1/1/1", "2/3/3")})
check("screenshots: manifest privateSat", man.get("privateSat", {}).get("dataset") == "testmap.imagery.2d" and man["privateSat"]["maxZoom"] == 2)
check("screenshots: public sat is the topo stand-in", man["sat"].get("standIn") == "topo")
check("screenshots: imagery.json", "imagery.json" in priv)

res, man, sat, priv, _ = run({"method": "PAA textures from PBO", "paaDerived": True})
check("textures: dropped, nothing packed", sat == [] and priv == [] and res["satSource"] == "textures")
check("textures: public sat is the stand-in", man["sat"].get("standIn") == "topo" and "privateSat" not in man)

res, man, sat, priv, _ = run({"method": "Top-down in-game screenshots"})
check("screenshots without private marking: dropped", sat == [] and priv == [])

res, man, sat, priv, _ = run(None)
check("unknown: dropped", sat == [] and priv == [] and res["satSource"] == "unknown")

res, man, sat, priv, _ = run({"method": "Top-down in-game screenshots", "notGameFiles": True, "distribution": "private"}, with_old_sat=True)
check("replacing old public sat: manifest no longer points at it", man["sat"].get("standIn") == "topo")
print("all passed" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
