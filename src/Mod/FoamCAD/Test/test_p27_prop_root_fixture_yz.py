# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4003: the prop-root checks build the same propeller after D47 (plain CPython).

D47 (BUG-3609) turned a YZ sketch's local (x, y) from world (Z, Y) into world (Y, Z). The prop-root fixture
(prop_root_fillet_gui_check, which p24_w6e_rows_check reuses, and the two native checks) drew its blade sections in
YZ sketches, so every blade was silently mirrored about Y = Z: OCCT's own fillet then committed r 0.02 in 196 s and
the BUG-3230 refusal the check measures was never reached. Each section's world points must equal the benchmark's
(world Z, world Y) pairs whatever the YZ sketch frame is."""
import ast
import math
import unittest
from pathlib import Path

from test_p27_d47_yz_sketch import _APP, _Vector, handlers

HERE = Path(__file__).resolve().parent
FIXTURES = ("prop_root_fillet_gui_check.py", "prop_root_fillet_native_check.py",
            "prop_root_boolean_fillet_native_check.py")


def _benchmark(c, t, beta, n=24, g=0.12):
    """parts_PROP.blade_section as world (Z, Y) pairs: the propeller every prop-root expectation was measured on."""
    def h(s):
        u = s * s
        f = 0.2969 * s - 0.1260 * u - 0.3516 * u ** 2 + 0.2843 * u ** 3 - 0.1036 * u ** 4
        return 5 * t * c * f + (g / 2.0) * u ** 4
    ss = [i / n for i in range(n + 1)]
    pts = [(c * s * s, h(s)) for s in reversed(ss)] + [(c * s * s, -h(s)) for s in ss[1:]]
    b = math.radians(beta)
    return [((x - 0.25 * c) * math.sin(b) + v * math.cos(b),
             -(x - 0.25 * c) * math.cos(b) + v * math.sin(b)) for x, v in pts]


def _fixture(name):
    """STATIONS and section_points of one check file, without running its FoamApp imports."""
    tree = ast.parse((HERE / name).read_text(encoding="utf8"))
    keep = [node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "section_points"
            or isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "STATIONS" for t in node.targets)]
    ns = {"math": math}
    exec(compile(ast.Module(body=keep, type_ignores=[]), name, "exec"), ns)
    return ns["STATIONS"], ns["section_points"]


class PropRootFixtureTest(unittest.TestCase):
    def test_sections_lie_where_the_benchmark_put_them(self):
        yz = handlers._sketch_rotations(_APP)["YZ"]
        for name in FIXTURES:
            stations, section_points = _fixture(name)
            self.assertEqual(len(stations), 8, name)
            for _radius, chord, thick, beta in stations:
                for (px, py), (z, y) in zip(section_points(chord, thick, beta), _benchmark(chord, thick, beta)):
                    world = yz.multVec(_Vector(px, py, 0.0))
                    self.assertAlmostEqual(world[0], 0.0, places=7, msg=name)
                    self.assertAlmostEqual(world[1], y, places=7, msg=name)
                    self.assertAlmostEqual(world[2], z, places=7, msg=name)


if __name__ == "__main__":
    unittest.main()
