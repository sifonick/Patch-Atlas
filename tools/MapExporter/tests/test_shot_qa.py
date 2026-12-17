"""The shot check finds blurred, covered, frozen and missing shots in a synthetic capture, and nothing else.

    python -m pytest tools/MapExporter/tests/test_shot_qa.py
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import map_capture  # noqa: E402
import shot_qa  # noqa: E402

SIZE, CELL, MPP, W, H = 800.0, 100.0, 0.5, 480, 270
GROUND, CAMY = 10.0, 1510.0


def world_texture(seed=3):
    rng = np.random.default_rng(seed)
    n = int(SIZE / MPP) + 64
    img = np.zeros((n, n, 3), np.float32)
    for scale, amp in ((64, 70), (16, 40), (4, 25), (1, 18)):
        small = rng.random((n // scale + 2, n // scale + 2, 3)).astype(np.float32)
        big = np.asarray(Image.fromarray((small * 255).astype(np.uint8)).resize(
            ((n // scale + 2) * scale, (n // scale + 2) * scale), Image.BILINEAR), np.float32)[:n, :n] / 255
        img += (big - 0.5) * amp
    return np.clip(img + 120, 0, 255).astype(np.uint8)


def make_captures(folder, cal_x=1.0, bad=True):
    """cal_x: how far off the saved calibration is east-west (1.04 = 4% too big), as on real captures."""
    tex = world_texture()
    D = CAMY - GROUND
    k = D / MPP
    os.makedirs(os.path.join(folder, "shots"), exist_ok=True)
    meta = {"schema": "PatchAtlasMapCapture/1", "method": "Top-down in-game screenshots", "world": "test",
            "worldSizeMetres": SIZE, "area": [0, 0, SIZE, SIZE], "cellMetres": CELL,
            "calibration": {"M": [[k * cal_x, 0.0], [0.0, -k]], "metresPerPixel": MPP, "fov": 0.5, "eyeAccom": 1.0}}
    with open(os.path.join(folder, "capture.json"), "w") as f:
        json.dump(meta, f)
    nh = int(SIZE / 4)
    np.savez_compressed(os.path.join(folder, "heights.npz"), h=np.full((nh, nh), GROUND, np.float32),
                        cell=4.0, size=SIZE)
    cells = map_capture.plan_cells([0, 0, SIZE, SIZE], CELL, SIZE)
    u, v = np.meshgrid(np.arange(W), np.arange(H))
    lines, prev = [], None
    for (i, j) in cells:
        if (i, j) == (0, 7) and bad:
            continue                                            # missing
        cx, cz = (i + 0.5) * CELL, (j + 0.5) * CELL
        X = cx + (u - (W - 1) / 2) * MPP
        Z = cz - (v - (H - 1) / 2) * MPP
        smp, _ = map_capture.bilinear(tex, (X / MPP).ravel(), ((SIZE - Z) / MPP).ravel())
        img = np.clip(smp, 0, 255).astype(np.uint8).reshape(H, W, 3)
        if bad and (i, j) == (3, 3):                                    # textures not loaded yet
            img = np.asarray(Image.fromarray(img).filter(ImageFilter.GaussianBlur(3)))
        if bad and (i, j) == (5, 2):                                    # a window over the game
            img = img.copy()
            img[60:210, 140:340] = (235, 235, 240)
            img[60:80, 140:340] = (40, 90, 200)
        if bad and (i, j) == (6, 6):                                    # the game stopped drawing
            img = prev
        name = map_capture.shot_name(i, j)
        Image.fromarray(img).save(os.path.join(folder, "shots", name), quality=95)
        lines.append({"i": i, "j": j, "file": name, "cell": [i * CELL, j * CELL, (i + 1) * CELL, (j + 1) * CELL],
                      "camera": [cx, CAMY, cz], "fov": 0.5, "groundY": GROUND, "eyeAccom": 1.0, "size": [W, H]})
        prev = img
    with open(os.path.join(folder, "shots.jsonl"), "w") as f:
        f.writelines(json.dumps(s) + "\n" for s in lines)
    return cells


def test_check_finds_the_bad_shots_only(tmp_path):
    folder = str(tmp_path / "cap")
    make_captures(folder)
    cap = map_capture.Captures(folder)
    cap.prepare(gains=True, water=False)
    res = map_capture.capture_qa(cap, map_capture.planned_cells(cap), recheck=True)
    retake = set(res["retake"])
    assert {"r003_c003.jpg", "r002_c005.jpg", "r006_c006.jpg"} <= retake, res["flagged"]
    assert "blurry" in res["flagged"]["r003_c003.jpg"]["issues"]
    assert "mismatch" in res["flagged"]["r002_c005.jpg"]["issues"]
    assert "frozen" in res["flagged"]["r006_c006.jpg"]["issues"]
    assert res["missing"] == [[0, 7]]
    assert len(retake) <= 4, res["flagged"]          # at most one innocent neighbour of the covered shot
    assert res["status"] == "flagged"
    assert os.path.exists(os.path.join(folder, "qa", "report.html"))
    assert os.path.exists(os.path.join(folder, "qa", "overview.png"))

    # the stitch refuses flagged shots unless they are accepted
    try:
        map_capture.build_capture_tiles(folder, SIZE, str(tmp_path / "tiles"), max_zoom=2)
        raise AssertionError("expected CaptureQAFailed")
    except map_capture.CaptureQAFailed:
        pass

    # retake: the shots are set aside and the capture would take them again
    n = shot_qa.retake(folder, res["retake"])
    assert n == len(retake)
    left = map_capture.read_shots(folder)
    assert not any(s["file"] in retake for s in left.values())
    assert len(left) == 63 - len(retake)


def test_clean_capture_passes(tmp_path):
    folder = str(tmp_path / "cap")
    make_captures(folder)
    cap = map_capture.Captures(folder)
    # drop the bad ones: what is left must pass (the missing cell is no longer planned)
    for f in ("r003_c003.jpg", "r002_c005.jpg", "r006_c006.jpg"):
        os.remove(os.path.join(folder, "shots", f))
    cap = map_capture.Captures(folder)
    res = shot_qa.check(cap, planned=list(cap.shots), log=lambda *_: None)
    assert res["retake"] == [], res["flagged"]
    assert res["status"] == "passed"


def test_misaligned_calibration_is_corrected(tmp_path):
    """A calibration a few percent off puts neighbouring shots metres apart at their edges (Chernarus:
    3.2% east-west, 13 m). The alignment step measures that from the overlaps; the check then passes."""
    folder = str(tmp_path / "cap")
    make_captures(folder, cal_x=1.04, bad=False)
    cap = map_capture.Captures(folder)
    info = cap.register()
    assert info is not None
    assert info["mismatchBeforeMedian"] > 2.5, info          # 4% of a 100 m step = 4 m
    assert info["mismatchAfterMedian"] < 0.5, info
    assert abs(info["scaleEast"] * 1.04 - 1) < 0.005, info   # the 4% is found and undone
    res = shot_qa.check(cap, planned=map_capture.planned_cells(cap), log=lambda *_: None)
    assert res["retake"] == [], res["flagged"]
    assert res["status"] == "passed"


def test_review_page_saves_the_marked_squares(tmp_path):
    """The review page's server: state lists the shots and the check's picks; a saved selection
    becomes qa/retake.txt (unknown names dropped); tiles are stitched on request."""
    import shot_review
    folder = str(tmp_path / "cap")
    make_captures(folder, bad=False)
    cap = map_capture.Captures(folder)
    cap.prepare(gains=True, water=False)
    rv = shot_review.Review(cap, log=lambda *_: None)
    st = rv.state()
    assert len(st["shots"]) == 64 and st["selected"] == []
    out = rv.save({"retake": ["r001_c002.jpg", "nonsense.jpg"], "notes": {"r001_c002.jpg": "trees missing"}})
    assert out["count"] == 1
    with open(os.path.join(folder, "qa", "retake.txt")) as f:
        assert f.read().split() == ["r001_c002.jpg"]
    st = rv.state()
    assert st["selected"] == ["r001_c002.jpg"] and st["notes"]["r001_c002.jpg"] == "trees missing"
    jpg = rv.tile(1, 0, 1)
    assert jpg[:2] == b"\xff\xd8"
    assert rv.tile(9, 0, 0) is None
    # the retake step takes the saved list
    assert shot_qa.retake(folder, ["r001_c002.jpg"]) == 1
