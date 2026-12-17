"""The satellite review page's server: state, pictures, and setting marked shots aside."""
import json
import os
import sys
import threading
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import map_capture  # noqa: E402
import sat_review  # noqa: E402
from test_shot_qa import make_captures  # noqa: E402


def test_review_server(tmp_path):
    folder = str(tmp_path / "cap")
    make_captures(folder)
    cap = map_capture.Captures(folder)
    cap.prepare()
    map_capture.capture_qa(cap, map_capture.planned_cells(cap), recheck=True)
    sat_review.OVERVIEW_MAX = 256
    sat_review.Handler.review = sat_review.Review(folder)
    srv = sat_review.Server(("127.0.0.1", 0), sat_review.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    u = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        st = json.load(urllib.request.urlopen(u + "/api/state"))
        assert len(st["cells"]) == 64 and sum(c["have"] for c in st["cells"]) == 63
        assert set(st["selected"]) == {"r002_c005.jpg", "r003_c003.jpg", "r006_c006.jpg"}   # the check's list
        for path in ("/", "/overview.jpg", "/view.jpg?x0=100&z1=700&mpp=0.5&w=200&h=100", "/shot/r003_c003.jpg"):
            assert urllib.request.urlopen(u + path).status == 200
        req = urllib.request.Request(u + "/api/save", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"selected": ["r001_c001.jpg", "r003_c003.jpg", "../x.jpg"],
                                                      "setAside": True}).encode())
        assert json.load(urllib.request.urlopen(req)) == {"saved": 2, "moved": 2}
        left = map_capture.read_shots(folder)
        assert (1, 1) not in left and (3, 3) not in left and len(left) == 61
        with open(os.path.join(folder, "qa", "retake.txt")) as f:
            assert f.read().split() == ["r001_c001.jpg", "r003_c003.jpg"]
    finally:
        srv.shutdown()
