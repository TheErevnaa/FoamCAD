# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4273 (PLAN-027 audit-8 CP4-2): Move with Relations on K02_cyl, K06_sweep, K11_circpat and K14_step showed
Move X 5 and moved nothing ("Nothing moved yet - no change", undo 0).

Two causes. Enter in the view re-ran the command (the form is "Move", the armed mode "Move with Relations"), which
rebuilt the form at 0: fixed by be16b757a7 (``toolmode.is_own_form`` matches the form's title), checked here. Under
it, K02/K14 (and K11's source) are plain cylinders: the picked wall is the whole body, and the facade refused in
Fill words ("cannot remove every face") or with K11's relation ids. A whole-body wall is now refused in plain words,
at the pick and at the commit. The native part runs under FoamCADCmd.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402
from _native import native_foamcad, native_reason  # noqa: E402

NATIVE = native_foamcad() is not None
if NATIVE:
    import FoamApp
    import Part
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.direct import handlers
    toolmode = None
else:
    _STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})
    with _STUBS:
        from Gui import toolmode  # noqa: E402
    setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


@unittest.skipIf(NATIVE, "plain CPython part")
class EnterReachesTheRelationsForm(unittest.TestCase):
    def test_the_move_with_relations_form_is_the_armed_tools_own(self):
        dock = types.SimpleNamespace(_foamcad_tool_id="Move", _foamcad_title="Move with Relations")
        self.assertTrue(toolmode.is_own_form(dock, types.SimpleNamespace(tool_id="Move with Relations")))
        self.assertFalse(toolmode.is_own_form(dock, types.SimpleNamespace(tool_id="Pull")))


@unittest.skipUnless(NATIVE, native_reason())
class WholeBodyWall(unittest.TestCase):
    def test_a_plain_cylinder_wall_is_the_whole_body(self):
        cyl = Part.makeCylinder(15, 40)
        wall = next(i for i, f in enumerate(cyl.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
        self.assertTrue(handlers.whole_body_wall(cyl, wall))
        self.assertIn("Use Move Body to move K02_cyl", handlers.whole_body_wall_text("Face1", "K02_cyl"))

    def test_a_boss_on_a_box_is_a_feature(self):
        body = Part.makeBox(60, 40, 10).fuse(Part.makeCylinder(10, 20, FoamApp.Vector(30, 20, 10))).removeSplitter()
        wall = next(i for i, f in enumerate(body.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
        self.assertFalse(handlers.whole_body_wall(body, wall))

    def test_a_bent_tube_leg_is_the_whole_body(self):
        """BUG-4276: K06_sweep, an L tube with a right-corner miter: either leg's wall is the whole body."""
        path = Part.Wire([Part.makeLine((0, 0, 0), (0, 0, 30)), Part.makeLine((0, 0, 30), (30, 0, 30))])
        ring = Part.Wire(Part.makeCircle(6, FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1)))
        tube = path.makePipeShell([ring], True, False, 1)
        walls = [i for i, f in enumerate(tube.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]
        self.assertEqual(len(walls), 2)
        for wall in walls:
            self.assertTrue(handlers.whole_body_wall(tube, wall), f"Face{wall}")

    def test_crossing_holes_of_one_radius_are_features(self):
        """BUG-4276: two drilled holes of the same radius that meet stay holes (the box faces are not reached)."""
        box = Part.makeBox(60, 60, 20)
        drill = Part.makeCylinder(5, 60, FoamApp.Vector(0, 30, 10), FoamApp.Vector(1, 0, 0)).fuse(
            Part.makeCylinder(5, 20, FoamApp.Vector(30, 30, 0)))
        body = box.cut(drill).removeSplitter()
        walls = [i for i, f in enumerate(body.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]
        self.assertTrue(walls)
        for wall in walls:
            self.assertFalse(handlers.whole_body_wall(body, wall), f"Face{wall}")


if __name__ == "__main__":
    unittest.main()
