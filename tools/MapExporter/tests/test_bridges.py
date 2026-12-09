"""Tests for bridges.py: finding bridge objects, joining pieces, crosswise road stubs."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import bridges  # noqa: E402

WOOD = "dz/structures/roads/bridges/bridge_wood_25.p3d"   # long side along the model's X
WOOD_B = [-16.72, -2.6, -4.55, 16.72, 2.6, 4.55]


def obj(model, x, z, yaw, bounds, y=10.0):
    return {"model": model, "x": x, "y": y, "z": z, "yaw": yaw, "bounds": bounds}


class BridgeTests(unittest.TestCase):
    def test_finds_bridges_but_not_parts_or_lookalikes(self):
        objs = [obj(WOOD, 0, 0, 0, WOOD_B),
                obj("dz/structures_takistan/roads/bridges/bridge_highway_pillar_1.p3d", 0, 0, 0, WOOD_B),
                obj("dz/structures/industrial/cementworks/cementworks_silobig1bridge.p3d", 0, 0, 0, WOOD_B),
                obj("dz/structures/roads/parts/asf1_25.p3d", 0, 0, 0, WOOD_B)]
        self.assertEqual([o["model"] for o in bridges.find(objs)], [WOOD])

    def test_pieces_in_a_row_become_one_bridge(self):
        objs = [obj(WOOD, 100 + i * 33.44, 200, 0, WOOD_B) for i in range(3)]
        doc, n = bridges.build_bridges(objs)
        self.assertEqual(n, 3)
        self.assertEqual(len(doc["bridges"]), 1)
        b = doc["bridges"][0]
        self.assertEqual(b["kind"], "road")
        self.assertAlmostEqual(b["width"], 9.1)
        xs = sorted(p[0] for p in b["points"])
        self.assertAlmostEqual(xs[0], 100 - 16.72, places=1)
        self.assertAlmostEqual(xs[-1], 100 + 2 * 33.44 + 16.72, places=1)

    def test_runs_along_the_road_that_crosses_it(self):
        # a square-ish model: only the road says which way it runs
        sq = [-10, -2, -9, 10, 2, 9]
        road = [[[50, 0], [50, 100]]]                        # a road running north (along Z)
        doc, _ = bridges.build_bridges([obj(WOOD, 50, 50, 0, sq)], road)
        (a, b), = [doc["bridges"][0]["points"]]
        self.assertAlmostEqual(a[0], b[0], places=1)          # the bridge runs north too

    def test_rail_bridges(self):
        doc, _ = bridges.build_bridges([obj("dz/structures/rail/bridges/rail_bridge_40.p3d", 0, 0, 0, [-5.8, -8, -24.8, 5.8, 8, 24.8])])
        self.assertEqual(doc["bridges"][0]["kind"], "rail")

    def test_cross_stub_on_a_bridge_is_found(self):
        doc, _ = bridges.build_bridges([obj(WOOD, 100, 200, 0, WOOD_B)])   # runs east-west
        roads = [[[60, 200], [140, 200]],          # the road over the bridge: kept
                 [[100, 195.5], [100, 204.5]],     # laid across the deck: a stub
                 [[100, 200], [100, 260]]]         # a road leaving north from the middle: kept (too long)
        self.assertEqual(bridges.cross_stubs(roads, doc["bridges"]), [1])


if __name__ == "__main__":
    unittest.main()
