# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane B2: tool defaults, value entry and stale-target rules of PLAN-026 rows.

Each rule is a module-level helper the form calls, tested on stand-ins, plus a wiring check that the form calls
it. GUI replay for the lead: the row's own replay in Plan/artifacts/plan-027-20261124/B2/FIXES.md.
"""
import inspect
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _box(x=(0, 10), y=(0, 10), z=(0, 10)):
    return types.SimpleNamespace(XMin=x[0], XMax=x[1], YMin=y[0], YMax=y[1], ZMin=z[0], ZMax=z[1])


class WholeTargetTest(unittest.TestCase):
    """BUG-3822: a face of the body a tool acts on whole is still that body (no "Still targeting")."""

    def test_face_of_whole_body_is_within(self):
        captured = (("Doc", "K01_box", ()),)
        self.assertTrue(options_host.within_whole_target(captured, (("Doc", "K01_box", ("Face6",)),)))

    def test_other_body_or_face_target_is_not(self):
        self.assertFalse(options_host.within_whole_target((("Doc", "A", ()),), (("Doc", "B", ()),)))
        self.assertFalse(options_host.within_whole_target((("Doc", "A", ("Face1",)),), (("Doc", "A", ("Face2",)),)))
        self.assertFalse(options_host.within_whole_target((("Doc", "A", ()),), ()))

    def test_run_uses_it(self):
        # BUG-4260: the run's check moved into still_targeting, which keeps the whole-target rule
        self.assertIn("still_targeting(selection_stamp, current, follows_selection)",
                      inspect.getsource(options_host.show_options))
        self.assertIn("within_whole_target(captured, current)", inspect.getsource(options_host.still_targeting))


class KeptClickTest(unittest.TestCase):
    """BUG-3720: an empty click the tool did not commit puts its target back."""

    def test_actions(self):
        for action in ("none", "keep", "refuse"):
            self.assertTrue(options_host.kept_click_restores(action))
        for action in ("accept", "commit", "cancel"):
            self.assertFalse(options_host.kept_click_restores(action))

    def test_wired(self):
        self.assertIn("kept_click_restores(action)", inspect.getsource(options_host.show_options))


class ViewKeyTest(unittest.TestCase):
    """BUG-3788: a digit typed in the view with a form open goes to its first value field."""

    def _go(self, text, **kw):
        args = dict(held=False, pill=False, field=True, picking=False)
        args.update(kw)
        return options_host.view_key_to_field(text, **args)

    def test_digit_goes_to_field(self):
        for text in "05.-":
            self.assertTrue(self._go(text))

    def test_not_redirected(self):
        self.assertFalse(self._go("a"))
        self.assertFalse(self._go(""))
        self.assertFalse(self._go("12"))
        self.assertFalse(self._go("1", held=True))
        self.assertFalse(self._go("1", pill=True))
        self.assertFalse(self._go("1", field=False))
        self.assertFalse(self._go("1", picking=True))

    def test_wired(self):
        source = inspect.getsource(options_host.show_options)
        self.assertIn("def view_value_key", source)
        self.assertIn("return view_value_key(event)", source)


class FilterForNameTest(unittest.TestCase):
    """BUG-3751: the save dialog's type box follows a typed extension."""

    FILTERS = "STEP (*.step *.stp);;IGES (*.igs *.iges);;BREP (*.brep)"

    def test_follows_extension(self):
        self.assertEqual(options_host.filter_for_name("part.IGS", self.FILTERS), "IGES (*.igs *.iges)")
        self.assertEqual(options_host.filter_for_name("C:/x/part.stp", self.FILTERS), "STEP (*.step *.stp)")

    def test_none(self):
        self.assertEqual(options_host.filter_for_name("part", self.FILTERS), "")
        self.assertEqual(options_host.filter_for_name("part.obj", self.FILTERS), "")

    def test_wired(self):
        self.assertIn("follow_extension", inspect.getsource(options_host._qt_file_dialog))


class PatternSpacingTest(unittest.TestCase):
    """BUG-3728: the Linear Pattern opens on a spacing whose copies clear the seed."""

    def test_extent_along(self):
        box = _box(x=(0, 100), y=(0, 30), z=(0, 5))
        self.assertAlmostEqual(commands.extent_along(box, (1, 0, 0)), 100.0)
        self.assertAlmostEqual(commands.extent_along(box, (0, 2, 0)), 30.0)
        self.assertEqual(commands.extent_along(box, (0, 0, 0)), 0.0)

    def test_clear_spacing(self):
        self.assertEqual(commands.clear_spacing(10.0), 20.0)
        self.assertEqual(commands.clear_spacing(100.0), 120.0)
        self.assertEqual(commands.clear_spacing(37.0), 45.0)
        self.assertEqual(commands.clear_spacing(None), 20.0)
        self.assertEqual(commands.clear_spacing(float("nan")), 20.0)
        self.assertGreater(commands.clear_spacing(20.0), 20.0)

    def test_wired(self):
        self.assertIn("pattern_seed_spacing(", inspect.getsource(commands.PatternLinear))


class RevolveAxisTest(unittest.TestCase):
    """BUG-3826: Revolve opens on an axis the profile touches, else on Picked edge."""

    def test_touching_axis(self):
        tried = [("V_Axis", True, 0.0), ("H_Axis", False, 0.0), ("Y", False, 0.0)]
        self.assertEqual(commands.revolve_axis_pick(tried), "H_Axis")

    def test_untouched_profile_opens_on_picked_edge(self):
        tried = [("V_Axis", False, 40.0), ("H_Axis", False, 25.0)]
        self.assertEqual(commands.revolve_axis_pick(tried), commands.PICKED_AXIS)

    def test_all_crossed_keeps_v_axis(self):
        self.assertEqual(commands.revolve_axis_pick([("V_Axis", True, 0.0), ("H_Axis", True, 0.0)]), "V_Axis")
        self.assertEqual(commands.revolve_axis_pick([]), "V_Axis")


if __name__ == "__main__":
    unittest.main()
