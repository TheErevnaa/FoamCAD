# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 MD-A0060/A0064/A0065: Check Self-Intersection, Curve Analysis and Edge Tolerances answer above the fold."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
with _STUBS:
    import result_text as rt  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _lines(kind, payload):
    return rt.header_lines("Title", {"artifacts": [{"kind": kind, "payload": payload}]})[1:]


class InspectLines(unittest.TestCase):
    def test_a_refusal_says_why(self):
        """M7 D-B046-4: Wall Thickness on an open shell gave the title and no reason; the refusal is a line."""
        text = "Tray has no solid; wall thickness is measured through material, so close or sew the shell first"
        lines = rt.header_lines("Wall Thickness: Tray", {"status": "FAILED", "message": text, "artifacts": []})
        self.assertEqual(lines, ["Wall Thickness: Tray", text])
        self.assertEqual(rt.header_lines("T", {"status": "COMMITTED", "message": "done", "artifacts": []}), ["T"])

    def test_restoring_a_component_is_named_apart_in_undo(self):  # M7 D-B054-10
        from foamcad.facade.dispatch import undo_label_for  # noqa: PLC0415
        op = "CAD.ASSEMBLY.SUPPRESS.COMPONENT"
        self.assertEqual(undo_label_for(op, {"suppressed": True}), "FoamCAD: Assembly Suppress Component")
        self.assertEqual(undo_label_for(op, {}), "FoamCAD: Assembly Suppress Component")
        self.assertEqual(undo_label_for(op, {"suppressed": False}), "FoamCAD: Assembly Restore Component")
        self.assertEqual(undo_label_for("CAD.PATTERN.LINEAR", {"suppressed": False}), "FoamCAD: Pattern Linear")

    def test_a_batch_is_named_after_its_step(self):
        """M7 D-B051-2: Insert part's first placement (CREATE + INSERT in one batch) read "Batch: done"."""
        from types import SimpleNamespace as N  # noqa: PLC0415

        from foamcad.facade.dispatch import batch_named_after, undo_label  # noqa: PLC0415

        steps = [{"operation": "CAD.ASSEMBLY.CREATE"}, {"operation": "CAD.ASSEMBLY.INSERT"}]
        result = N(command_id="CAD.BATCH", artifacts=[N(kind="batch", payload={"steps": steps})])
        self.assertEqual(rt.named_operation(result), "CAD.ASSEMBLY.INSERT")
        self.assertEqual(rt.humanize(rt.named_operation(result)), "Assembly insert")
        self.assertEqual(undo_label(batch_named_after(["CAD.ASSEMBLY.CREATE", "CAD.ASSEMBLY.INSERT"])),
                         "FoamCAD: Assembly Insert")
        self.assertEqual(batch_named_after(["CAD.DELETE", "CAD.FILLET", "CAD.OBJECT.RENAME"]), "CAD.FILLET")
        self.assertEqual(batch_named_after(["CAD.DELETE", "CAD.DELETE"]), "CAD.DELETE")
        self.assertEqual(batch_named_after([]), "CAD.BATCH")
        self.assertEqual(rt.named_operation(N(command_id="CAD.BATCH", artifacts=[])), "CAD.BATCH")

    def test_geometry_check_verdict(self):
        self.assertEqual(_lines("geometry_check", {"summary": "Plate: no faces cross each other."}),
                         ["Plate: no faces cross each other."])

    def test_compare_bodies(self):
        """M7 D-B043-2: Compare Bodies' figures are in Inspect, not only at the foot of the Options panel."""
        lines = _lines("part_comparison", {
            "target": "Revised", "reference": "Reference", "identical": False,
            "volume": {"added": 500.0, "removed": 1131.0, "common": 22869.0},
            "status_counts": {"target": {"added": 6, "unchanged": 6}, "reference": {"changed": 2, "unchanged": 4}}})
        self.assertEqual(lines, ["Revised against Reference: added 500 mm3 (green), removed 1131 mm3 (red), common 22869 mm3",
                                 "new body faces: 6 added, 6 unchanged; reference faces: 2 changed, 4 unchanged"])
        self.assertEqual(_lines("part_comparison", {"identical": True, "tolerance_mm": 0.001}),
                         ["The bodies are identical within 0.001 mm."])

    def test_edge_tolerances(self):
        lines = _lines("surface_tolerance_report", {
            "target": "Tray", "passed": True, "edges": 20, "max_edge_mm": 1e-7, "max_gap_mm": 2.5e-7, "limit_mm": 0.01,
            "edges_over_limit": 0, "edges_gap_over_limit": 0, "open_gaps_over_limit": 0, "free_edges": 4})
        self.assertEqual(lines[0], "Tray: passed - 20 edges, largest tolerance 1e-07 mm, largest gap 2.5e-07 mm (limit 0.01 mm)")
        self.assertIn("4 free edges", lines[1])

    def test_curve_analysis(self):
        lines = _lines("curve_analysis", {
            "min_radius": 25.0, "min_radius_edge": 2, "inflection_count": 1, "worst_continuity": "G0",
            "joins": [{"edges": [1, 2], "continuity": "G1"}, {"edges": [2, 3], "continuity": "G0"}]})
        self.assertEqual(lines, ["Smallest radius 25 mm on Edge2", "1 inflection(s)", "2 join(s), weakest G0",
                                 "Edge1 - Edge2: G1", "Edge2 - Edge3: G0"])


if __name__ == "__main__":
    unittest.main()
