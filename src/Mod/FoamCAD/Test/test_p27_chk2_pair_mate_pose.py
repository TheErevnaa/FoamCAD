# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 CHK2, BUG-3997: every Width / Symmetric attempt starts from the pose the user had.

Each native Distance joint's connector snap solves at distance 0 and moves the tab. D3 (f201d41351) drops the
native undo poses before each joint, so that snap, and a failed attempt's solve, were no longer undone: the next
sign attempt started from a moved tab and every attempt failed (assembly_mates_native_check Width, native solve
code -1). Plain CPython: the native joint, solver and placement capture are stand-ins.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.cad import assembly_configs as cfg  # noqa: E402
from foamcad.cad import assembly_mates as AM  # noqa: E402


class _GeometryError(Exception):
    pass


def _plane(x, normal):
    return {"kind": "plane", "origin": (x, 0.0, 0.0), "dir": normal, "radius": None, "concave": False}


class PairMatePose(unittest.TestCase):
    def _run(self, good_signs):
        """Width of a 10 mm tab in a 30 mm slot; the solve holds only from the start pose with ``good_signs``."""
        pose = {"Plug": 12.0}
        removed = []

        class _Doc:
            def removeObject(self, name):
                removed.append(name)

        def new_joint(_ctx, _asm, _type, _ra, _rb, name):
            pose["Plug"] += 7.0  # the connector snap moves the tab
            return types.SimpleNamespace(Name=name, Document=_Doc(), Distance=0.0, Reference2=None)

        joints = []
        real_new = new_joint

        def tracking_new(*args):
            joint = real_new(*args)
            joints.append(joint)
            return joint

        def solve(_asm):
            signs = tuple(1.0 if j.Distance > 0 else -1.0 for j in joints[-2:])
            return 0 if pose["Plug"] == 12.0 and signs == good_signs else -1

        shapes = {"s1": _plane(5.0, (1, 0, 0)), "s2": _plane(35.0, (-1, 0, 0)),
                  "t1": _plane(12.0, (-1, 0, 0)), "t2": _plane(22.0, (1, 0, 0))}
        helpers = (_GeometryError, None, None, None, lambda *_a: None, None)
        with mock.patch.object(AM, "_helpers", lambda: helpers), \
                mock.patch.object(AM, "_AO", lambda: None), \
                mock.patch.object(AM, "descriptor", lambda _asm, ref: shapes[ref]), \
                mock.patch.object(AM, "_new_joint", tracking_new), \
                mock.patch.object(AM, "_solve", solve), \
                mock.patch.object(AM, "_pair_ok", lambda *_a: True), \
                mock.patch.object(AM, "_sides", lambda joint, _tab: (joint.Distance, joint.Distance)), \
                mock.patch.object(cfg, "_capture_placements", lambda _asm: dict(pose)), \
                mock.patch.object(cfg, "_apply_placements", lambda _asm, rows: pose.update(rows)):
            made = AM._create_pair_mate(None, object(), "Width", "s1", "s2", ("t1", "t2"), "M")
        return made, pose, removed

    def test_the_first_attempt_solves_from_the_start_pose(self):
        made, pose, removed = self._run((1.0, 1.0))
        self.assertEqual([j.Name for j in made], ["M_width1", "M_width2"])
        self.assertEqual(removed, [])
        self.assertEqual(pose["Plug"], 12.0)

    def test_a_later_sign_still_starts_from_the_start_pose(self):
        made, pose, removed = self._run((-1.0, -1.0))
        self.assertEqual(len(made), 2)
        self.assertEqual(len(removed), 6)  # three failed attempts, two joints each
        self.assertEqual(pose["Plug"], 12.0)


if __name__ == "__main__":
    unittest.main()
