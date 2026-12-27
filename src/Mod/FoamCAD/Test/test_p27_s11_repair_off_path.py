# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 13 lane A run 16: BUG-3762 / BUG-2372, the legacy-body repair off the vent commit's path.

The VentSmall vent Pull/Offset commit paid a 34 s cold repair, or waited for the rest of the one the document's
opening started without saying so, and 10.4 s warm. Now:

* `closure_health.reclosed` and `tolerance_health._baked_then_healed` bake the location chains without refitting
  every pcurve (`tolerance_health.REFIT_PCURVES`: 11.5 s of the 34 s, no gain measured);
* the reclose guards' integrals and isValid, and the heal's volumes and the caller's validity test, run side by
  side (`occt_threads.side_by_side`; the Part calls release the GIL);
* an edit that waited a second or more for a repair started ahead of it says so in its warnings;
* the offset's validity check runs while the moved faces are checked;
* lane D run 7: a volume measured beside a validity test of the same body is measured on a copy of its topology
  (`occt_threads.apart`): Part holds a lock per TShape during each GIL-free call, so the two ran in turn.

Doubles; runs without FoamCAD.
"""

from __future__ import annotations

import sys
import threading
import types
import unittest
from types import SimpleNamespace
from unittest import mock

try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
from foamcad.cad import closure_health, occt_threads
from foamcad.cad import tolerance_health as th
from foamcad.direct import stack


class SideBySide(unittest.TestCase):
    def test_the_calls_run_at_the_same_time_and_their_results_keep_their_order(self):
        meet = threading.Barrier(3, timeout=10)  # each call waits for the others: one after another never returns
        self.assertEqual(occt_threads.side_by_side(*(lambda n=n: (meet.wait(), n)[1] for n in range(3))), [0, 1, 2])

    def test_the_first_failure_in_order_is_raised(self):
        def fail(text):
            raise ValueError(text)

        with self.assertRaisesRegex(ValueError, "first"):
            occt_threads.side_by_side(lambda: 1, lambda: fail("first"), lambda: fail("second"))

    def test_one_call_runs_here(self):
        self.assertEqual(occt_threads.side_by_side(threading.get_ident), [threading.get_ident()])


class _Chained:
    """A one-solid body whose `removeLocations` records whether it was asked to refit the pcurves."""

    def __init__(self):
        self.asked, self.Solids = [], [self]
        self.Placement = SimpleNamespace(isSame=lambda *_a: False)

    def removeLocations(self, refit):
        self.asked.append(refit)
        return SimpleNamespace(Solids=[SimpleNamespace(copy=lambda *_a: "baked")])


class NoPcurveRefit(unittest.TestCase):
    def test_the_reclose_bakes_the_chains_without_a_refit(self):
        body = _Chained()
        with mock.patch.object(closure_health, "unclosed", return_value=3), \
                mock.patch.object(closure_health, "_same_body", return_value={"faces_reclosed": 3}), \
                mock.patch.object(th, "_fingerprint", return_value="key"), \
                mock.patch.object(closure_health, "_RECLOSED", []),                 patch_modules({name: sys.modules.get(name) or types.ModuleType(name) for name in ("FreeCAD", "Part")}):
            got = closure_health.reclosed(body)
        self.assertEqual(body.asked, [False])  # was: True, 11.5 s of the VentSmall repair
        self.assertEqual(got[1]["route"], "in-memory")

    def test_a_damaged_body_is_baked_without_a_refit(self):
        body = _Chained()
        with mock.patch.object(closure_health, "unclosed", return_value=3), \
                mock.patch.object(closure_health, "_same_body", return_value=None), \
                mock.patch.object(th, "_fingerprint", return_value="key"), mock.patch.object(th, "_BAKED", []):
            self.assertIsNone(th._baked_then_healed(body))
        self.assertEqual(body.asked, [False])


class RepairWaitNamed(unittest.TestCase):
    def _repair(self, waited):
        entry = (object(), None, {"faces_reclosed": 2, "volume_change": 0.0})

        class Held:
            def __init__(self, key):
                self.waited = waited

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch.object(th, "damaged", return_value=True), mock.patch.object(th, "_cache_key", return_value="k"), \
                mock.patch.object(th, "_cache_get", side_effect=[None, entry]), \
                mock.patch.object(th, "_repairing", Held):
            return th.repair(object())

    def test_an_edit_that_waited_for_the_warm_up_says_so(self):
        _fixed, heal, again = self._repair(23.4)
        lines = th.repair_warnings("DIRECT.PULL.PLANAR", "VentSmall", heal, again)
        self.assertIn("DIRECT.PULL.PLANAR: waited 23 s for the rest of VentSmall's one-time repair", lines[-1])

    def test_a_short_wait_is_not_named(self):
        _fixed, heal, again = self._repair(0.4)
        self.assertNotIn("repair_wait_s", again)
        self.assertFalse(any("waited" in line for line in th.repair_warnings("X", "B", heal, again)))


class OffsetValidityAlongside(unittest.TestCase):
    def _check(self, valid, land):
        face = SimpleNamespace(Wires=[1])
        solid = SimpleNamespace(BoundBox=SimpleNamespace(DiagonalLength=100.0), Placement=None,
                                getTolerance=lambda *_a: 1e-7)
        result = SimpleNamespace(Faces=[face])
        with mock.patch.object(stack, "known_valid", return_value=False), \
                mock.patch.object(stack, "_valid_given", side_effect=valid), \
                mock.patch.object(stack, "_offset_points_land", side_effect=land), \
                mock.patch.object(stack, "_ring", return_value=[]), \
                mock.patch.object(stack, "material_volume", return_value=10.0), \
                mock.patch.object(stack, "volume_from", return_value=11.0), \
                mock.patch.object(stack, "_runs_away", return_value=False), \
                mock.patch.object(stack, "seed_volume"):
            return stack._checked_offset(solid, [face], ["Face1"], 1.0, result, "Face1")

    def test_the_validity_check_runs_while_the_moved_faces_are_checked(self):
        meet = threading.Barrier(2, timeout=10)  # run one after the other, the first call never returns
        result = self._check(lambda *_a: meet.wait() >= 0, lambda *_a: meet.wait() >= 0)
        self.assertEqual(len(result.Faces), 1)

    def test_an_invalid_body_is_named_first(self):
        def broken(*_a):
            raise RuntimeError("Standard_Failure")

        with self.assertRaisesRegex(stack.DirectEditError, "makes an invalid body"):
            self._check(lambda *_a: False, broken)

    def test_a_face_that_did_not_move_is_named_on_a_valid_body(self):
        with self.assertRaisesRegex(stack.DirectEditError, "did not move Face1"):
            self._check(lambda *_a: True, lambda *_a: False)


class _Body:
    """A shape that logs which object each Part call was made on (``copy(False)`` gives a new one, ``name'``)."""

    def __init__(self, name, log):
        self.name, self.log = name, log
        self.Placement = SimpleNamespace(isSame=lambda *_a: True)
        self.Faces, self.Edges, self.Vertexes = [], [], []

    @property
    def Volume(self):
        self.log.append(("Volume", self.name))
        return 100.0

    def copy(self, geometry=True):
        self.log.append(("copy", self.name, geometry))
        return _Body(self.name + "'", self.log)


class VolumeBesideValidityOnACopy(unittest.TestCase):
    """Lane D run 7 (BUG-3762): the healed VentSmall's volume and its validity test, both on the healed body, took
    5.8 s side by side on ERE-3 (one after the other); with the volume on a copy of the topology 3.3 s."""

    def test_the_heal_measures_its_volume_on_a_copy_while_the_caller_checks_the_body(self):
        log = []
        shape, fixed = _Body("shape", log), _Body("fixed", log)
        report = {"wide_vertices": 0, "max_tolerance_after_mm": 1e-3}
        with mock.patch.object(th, "_HEALED", []), mock.patch.object(th, "_fingerprint", return_value="key"), \
                mock.patch.object(th, "retolerance", return_value=(fixed, report)), \
                mock.patch.object(th, "bound", return_value=1.0), \
                mock.patch.object(th, "_unshared", side_effect=lambda body: body), \
                mock.patch.object(th, "_remembered", side_effect=lambda body, _r: body), \
                mock.patch("foamcad.cad.shape_memo.recall_volume", return_value=100.0):
            got = th.healed(shape, alongside=lambda body: log.append(("valid", body.name)))
        self.assertIs(got[0], fixed)
        self.assertIn(("valid", "fixed"), log)
        self.assertIn(("Volume", "fixed'"), log)
        self.assertNotIn(("Volume", "fixed"), log)  # was: both on the healed body, one after the other
        self.assertIn(("copy", "fixed", False), log)  # the geometry is shared, only the topology is new

    def test_without_a_caller_check_the_heal_measures_the_body_itself(self):
        log = []
        report = {"wide_vertices": 0, "max_tolerance_after_mm": 1e-3}
        with mock.patch.object(th, "_HEALED", []), mock.patch.object(th, "_fingerprint", return_value="key"), \
                mock.patch.object(th, "retolerance", return_value=(_Body("fixed", log), report)), \
                mock.patch.object(th, "bound", return_value=1.0), \
                mock.patch.object(th, "_unshared", side_effect=lambda body: body), \
                mock.patch.object(th, "_remembered", side_effect=lambda body, _r: body), \
                mock.patch("foamcad.cad.shape_memo.recall_volume", return_value=100.0):
            th.healed(_Body("shape", log))
        self.assertEqual([entry for entry in log if entry[0] != "Volume" or entry[1] != "shape"],
                         [("Volume", "fixed")])

    def test_the_reclose_guard_measures_the_copy_on_a_copy_while_it_checks_the_copy(self):
        log = []
        shape, copy = _Body("shape", log), _Body("baked", log)
        with mock.patch("foamcad.cad.shape_memo.recall_volume",
                        side_effect=lambda body: 100.0 if body is shape else None), \
                mock.patch("foamcad.cad.shape_memo.remember_volume"), \
                mock.patch.object(closure_health, "_valid_in_own_frame",
                                  side_effect=lambda body: log.append(("valid", body.name)) or True), \
                mock.patch.object(closure_health, "unclosed", return_value=0), \
                mock.patch("foamcad.cad.tolerance_health.max_tolerance", return_value=1e-7):
            got = closure_health._same_body(shape, copy, 3)
        self.assertEqual(got["faces_reclosed"], 3)
        self.assertIn(("valid", "baked"), log)
        self.assertIn(("Volume", "baked'"), log)
        self.assertNotIn(("Volume", "baked"), log)

    def _checked(self, same, retolerance):
        log = []
        shape, baked = _Body("shape", log), _Body("baked", log)

        def heal(body, alongside, made):
            alongside(made[0] if made else "own")
            return "healed", made

        with mock.patch("foamcad.cad.shape_memo.recall_volume", return_value=None), \
                mock.patch("foamcad.cad.shape_memo.remember_volume",
                           side_effect=lambda body, volume: log.append(("remember", body.name, volume))), \
                mock.patch.object(th, "retolerance", side_effect=retolerance), \
                mock.patch.object(th, "healed", side_effect=heal), \
                mock.patch.object(th, "valid_in_own_frame", return_value=True), \
                mock.patch.object(closure_health, "_same_body", side_effect=lambda *_a, **_k: log.append("guard") or same):
            return th._checked_and_healed(shape, baked, 3), log

    def test_the_guard_finds_its_volumes_measured_and_the_heal_its_tolerances_made(self):
        # BUG-5098: the guard (4 s) and the heal (7 s) of the VentSmall repair ran one after the other
        (again, got, verdict), log = self._checked({"faces_reclosed": 3}, lambda body: (body.name, {}))
        self.assertEqual((again, got, verdict), ({"faces_reclosed": 3}, ("healed", ("baked'", {})), [True]))
        self.assertLess(log.index(("remember", "shape", 100.0)), log.index("guard"))
        self.assertLess(log.index(("remember", "baked", 100.0)), log.index("guard"))

    def test_a_refused_body_drops_the_heal_made_ahead(self):
        (again, got, _verdict), _log = self._checked(None, lambda body: (body.name, {}))
        self.assertEqual((again, got), (None, None))

    def test_a_failed_head_start_is_met_again_by_the_heal_and_only_for_an_accepted_body(self):
        def fails(_body):
            raise RuntimeError("no tolerances")
        (_again, got, verdict), _log = self._checked({"faces_reclosed": 3}, fails)
        self.assertEqual((got, verdict), (("healed", None), [True]))      # `healed` makes its own, and raises its own
        self.assertEqual(self._checked(None, fails)[0], (None, None, []))

    def test_apart_is_a_topology_copy_sharing_the_geometry(self):
        log = []
        self.assertEqual(occt_threads.apart(_Body("body", log)).name, "body'")
        self.assertEqual(log, [("copy", "body", False)])


if __name__ == "__main__":
    unittest.main()
