"""Camera height for capture shots on hills (map_capture.shot_height). Run: python -m pytest tests/test_shot_height.py"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import map_capture  # noqa: E402


class Flat:
    """Ground that is one height everywhere."""
    def __init__(self, h):
        self.h = h

    def max_in(self, *a):
        return self.h

    def min_in(self, *a):
        return self.h

    def mean_in(self, *a):
        return self.h


class Slope:
    """Ground rising by `rate` metres per metre of x, from `base` at x=0."""
    def __init__(self, base, rate):
        self.base, self.rate = base, rate

    def _at(self, x):
        return self.base + self.rate * x

    def max_in(self, x0, z0, x1, z1):
        return self._at(x1)

    def min_in(self, x0, z0, x1, z1):
        return self._at(x0)

    def mean_in(self, x0, z0, x1, z1):
        return self._at((x0 + x1) / 2)


FOV = 2 * math.atan(0.1)  # test value: keeps flat ground at the nominal height; the real fov comes from the calibration
W, H = 1920, 1080


def test_flat_ground_keeps_the_nominal_height():
    y, slant = map_capture.shot_height(Flat(100.0), 0, 0, 1000, 1500.0, FOV, W, H)
    assert y == 1600.0
    assert slant <= 1550.0


def test_hill_lowers_the_camera_so_the_far_corner_is_in_range():
    # ground climbs steeply: the low corners of a 1 km cell end up over 1.6 km away
    ground = Slope(base=0.0, rate=0.6)
    y, slant = map_capture.shot_height(ground, 0, 0, 1000, 1500.0, FOV, W, H, max_range=1550.0)
    assert y < ground.max_in(0, 0, 1000, 1000) + 1500.0
    assert slant <= 1550.0 + 1e-6
    assert y >= ground.max_in(0, 0, 1000, 1000) + 300.0


def test_never_goes_below_the_minimum_height():
    # impossible to fit: the floor wins
    ground = Slope(base=0.0, rate=5.0)
    y, _ = map_capture.shot_height(ground, 0, 0, 1000, 1500.0, FOV, W, H, max_range=100.0, min_alt=300.0)
    assert y == ground.max_in(0, 0, 1000, 1000) + 300.0


if __name__ == "__main__":
    test_flat_ground_keeps_the_nominal_height()
    test_hill_lowers_the_camera_so_the_far_corner_is_in_range()
    test_never_goes_below_the_minimum_height()
    print("all passed")
