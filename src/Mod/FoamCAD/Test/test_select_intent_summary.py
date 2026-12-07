# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-356: Select Tangent Chain / Coplanar / Same Radius / Holes state their result.

Runs without FoamCAD (empty stubs, as in test_direct_gui_commands.py).  The live
GUI path is Test/select_intent_gui_check.py.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


_stub("FoamApp").ActiveDocument = None
_stub("FoamGui")

with _STUBS:
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _payload(intent, faces, types_=("Plane",), seed="Face1"):
    return {"intent": intent, "seed": seed, "faces": list(faces), "count": len(faces),
            "surface_types": list(types_)}


class SelectionIntentSummaryTests(unittest.TestCase):
    def test_match_reports_count_and_faces(self):
        text = commands.selection_intent_summary(
            _payload("coplanar", ["Face1", "Face3", "Face5"]))
        self.assertIn("3 faces selected", text)
        self.assertIn("Face3", text)

    def test_seed_only_coplanar_is_a_clear_no_match(self):
        text = commands.selection_intent_summary(_payload("coplanar", ["Face1"]))
        self.assertIn("No match", text)
        self.assertIn("Face1", text)

    def test_seed_only_tangent_chain_is_a_clear_no_match(self):
        text = commands.selection_intent_summary(_payload("tangent_chain", ["Face2"], seed="Face2"))
        self.assertIn("No match", text)

    def test_same_radius_on_a_plane_is_no_match(self):
        text = commands.selection_intent_summary(_payload("same_radius", ["Face1"]))
        self.assertIn("No match", text)
        self.assertIn("cylind", text)

    def test_holes_without_a_hole_is_no_match(self):
        text = commands.selection_intent_summary(_payload("all_holes", ["Face1"]))
        self.assertIn("No match", text)

    def test_single_hole_is_a_match(self):
        text = commands.selection_intent_summary(
            _payload("all_holes", ["Face7"], ("Cylinder",), seed="Face7"))
        self.assertIn("1 face selected", text)
        self.assertNotIn("No match", text)


class StaleSelectionTests(unittest.TestCase):
    """BUG-2424: a power selection that ends after the user picked something else leaves their pick alone."""

    def _run(self, stamps):
        from types import SimpleNamespace
        from unittest import mock

        obj = SimpleNamespace(Name="Box", Document=SimpleNamespace(Name="Doc"))
        result = SimpleNamespace(artifacts=[SimpleNamespace(payload=_payload("coplanar", ["Face1", "Face3"]))])
        shows, calls = [], {"reflect": [], "inspect": [], "message": []}
        with mock.patch.object(commands, "_selected_faces", return_value=(obj, [1])), \
                mock.patch.object(commands, "_selection_stamp", side_effect=stamps), \
                mock.patch.object(commands, "invoke_then", side_effect=lambda op, then, **kw: shows.append(then)), \
                mock.patch.object(commands, "_reflect_selection", side_effect=lambda *a: calls["reflect"].append(a)), \
                mock.patch.object(commands, "show_result_in_inspect",
                                  side_effect=lambda *a: calls["inspect"].append(a)), \
                mock.patch.object(commands, "user_message", side_effect=lambda text: calls["message"].append(text)):
            commands.SelectCoplanar().Activated()
            self.assertEqual(len(shows), 1)
            shows[0](result)  # the worker ends
        return calls

    def test_unchanged_selection_is_reflected(self):
        pick = frozenset({("Doc", "Box", "Face1")})
        calls = self._run([pick, pick])
        self.assertEqual(len(calls["reflect"]), 1)
        self.assertEqual(len(calls["inspect"]), 1)

    def test_changed_selection_drops_the_result(self):
        calls = self._run([frozenset({("Doc", "Box", "Face1")}), frozenset({("Doc", "Box", "Face9")})])
        self.assertEqual(calls["reflect"], [])
        self.assertEqual(calls["inspect"], [])
        self.assertEqual(len(calls["message"]), 1)
        self.assertIn("selection changed", calls["message"][0])


if __name__ == "__main__":
    unittest.main()
