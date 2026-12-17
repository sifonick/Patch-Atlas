"""The satellite layer is private: the exporter marks it, installs keep it out of the repo.

    python -m pytest tools/MapExporter/tests
"""
import json
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "MapPackInstaller"))
import build_atlas_pack  # noqa: E402
import install_map_pack  # noqa: E402

PID = "testworld"
SAT = f"maps/atlas/tiles/{PID}/sat/0/0/0.jpg"
TOPO = f"maps/atlas/tiles/{PID}/topo/0/0/0.jpg"


def screenshot_prov():
    return {"method": "Top-down in-game screenshots", "notGameFiles": True, **build_atlas_pack.private_sat(PID)}


def make_pack_dir(root, prov):
    manifest = build_atlas_pack.tile_manifest_entry(PID, "Test", 1024, 0, sat=True)
    pack = {"schema": "PatchAtlasMapPack/1", "mapId": PID, "mapName": "Test", "worldSizeMetres": 1024,
            "counts": {"buildings": 0}, "files": {}, "provenance": {"satellite": prov}}
    if prov.get("distribution"):
        pack["privateLayers"] = {"sat": build_atlas_pack.private_sat(PID, prov["distribution"])}
    files = {"pack.json": json.dumps(pack),
             f"data/buildings/{PID}_buildings.json": json.dumps({"mapId": PID, "buildings": []}),
             SAT: "sat", TOPO: "topo",
             f"maps/atlas/tile-manifest-{PID}.json": json.dumps({"maps": manifest})}
    for rel, text in files.items():
        full = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
    return manifest


def zip_dir(src, path):
    with zipfile.ZipFile(path, "w") as z:
        for r, _, fs in os.walk(src):
            for fn in fs:
                full = os.path.join(r, fn)
                z.write(full, os.path.relpath(full, src).replace(os.sep, "/"))
    return path


def make_repo(root):
    os.makedirs(os.path.join(root, "data", "buildings"))
    os.makedirs(os.path.join(root, "maps", "atlas"))
    with open(os.path.join(root, "maps", "atlas", "tile-manifest.json"), "w") as f:
        json.dump({"maps": {}}, f)
    return root


def test_private_marking():
    m = build_atlas_pack.private_sat(PID)
    assert m["distribution"] == "private" and m["dataset"] == f"{PID}.imagery.2d"
    assert m["files"] == f"maps/atlas/tiles/{PID}/sat/"


def test_builder_install_skips_private_sat(tmp_path):
    pack, repo = tmp_path / "pack", make_repo(str(tmp_path / "repo"))
    manifest = make_pack_dir(str(pack), screenshot_prov())
    build_atlas_pack.install(str(pack), repo, PID, "Test", 1024, 0, manifest)
    assert not os.path.exists(os.path.join(repo, *SAT.split("/")))
    assert os.path.exists(os.path.join(repo, *TOPO.split("/")))
    with open(os.path.join(repo, "maps", "atlas", "tile-manifest.json")) as f:
        assert "sat" not in json.load(f)["maps"][PID]["layers"]
    assert "sat" in manifest[PID]["layers"]        # the caller's entry is left alone


def test_website_install_routes_screenshot_sat_to_private_out(tmp_path):
    pack, repo, priv = tmp_path / "pack", make_repo(str(tmp_path / "repo")), str(tmp_path / "private")
    make_pack_dir(str(pack), screenshot_prov())
    z = zip_dir(str(pack), str(tmp_path / "p.zip"))
    res = install_map_pack.install([z], repo, "testkey", "Test", private_out=priv)
    assert not os.path.exists(os.path.join(repo, "maps", "atlas", "tiles", "testkey", "sat"))
    assert os.path.exists(os.path.join(priv, "maps", "atlas", "tiles", "testkey", "sat", "0", "0", "0.jpg"))
    assert res["privateLayers"]["sat"]["dataset"] == "testkey.imagery.2d"
    with open(os.path.join(repo, "maps", "atlas", "tile-manifest.json")) as f:
        sat = json.load(f)["maps"]["testkey"]["layers"]["sat"]
    assert sat.get("standIn") == "topo"            # public map shows the topo base, not the private image


def test_website_install_drops_paa_sat(tmp_path):
    pack, repo, priv = tmp_path / "pack", make_repo(str(tmp_path / "repo")), str(tmp_path / "private")
    make_pack_dir(str(pack), {"method": "PAA-derived imagery", "notGameFiles": False})
    z = zip_dir(str(pack), str(tmp_path / "p.zip"))
    res = install_map_pack.install([z], repo, "testkey", "Test", private_out=priv)
    assert res["privateLayers"] == {}
    assert not os.path.exists(os.path.join(repo, "maps", "atlas", "tiles", "testkey", "sat"))
    assert not os.path.exists(priv)
