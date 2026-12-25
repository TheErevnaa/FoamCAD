# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane A2: false or stale status text, refusal wording, silent failures.

Pure halves on plain doubles; each fails on the text or behaviour PLAN-026 logged. Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_GUI = types.ModuleType("FoamGui")
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from foamcad.cad import features  # noqa: E402
    from foamcad.cad import handlers as cad_handlers  # noqa: E402
    from foamcad.facade import dispatch, messages  # noqa: E402
    from Gui import commands as base  # noqa: E402
    from Gui import toolmode  # noqa: E402
    from Gui import commands_direct, commands_export, history_observer, options_host, result_text  # noqa: E402
    from foamcad.cad import partdesign  # noqa: E402
    from foamcad.direct import stack  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

SOURCE = _MODULE


def _src(rel):
    return (SOURCE / rel).read_text(encoding="utf-8")


class Blend3794(unittest.TestCase):
    """BUG-3794: a too-large chamfer / round said 'command not done' or 'failed to recompute'."""

    def test_kernel_failure_reads_as_too_large(self):
        for cid, msg in (("CAD.CHAMFER", "CAD.CHAMFER: Chamfer failed to recompute (state: ['Touched', 'Invalid'])"),
                         ("CAD.FILLET", "CAD.FILLET: BRep_API: command not done"),
                         ("DIRECT.PULL.EDGE_ROUND", "DIRECT.PULL.EDGE_ROUND: StdFail_NotDone")):
            text = messages.blend_text(cid, msg)
            self.assertIn("too large", text, cid)
            self.assertEqual(messages.leaks(text), [])
        self.assertIn("smaller size", messages.blend_text("CAD.CHAMFER", "command not done"))

    def test_other_failures_are_left_alone(self):
        self.assertEqual(messages.blend_text("CAD.SHELL", "BRep_API: command not done"), "")
        self.assertEqual(messages.blend_text("CAD.FILLET", "select the edges"), "")

    def test_result_paths_use_it(self):
        result = SimpleNamespace(command_id="CAD.FILLET", message="CAD.FILLET: BRep_API: command not done",
                                 error_code="", artifacts=())
        self.assertIn("radius is probably too large", messages.result_user_text(result))
        self.assertIn("blend_text(getattr(result, \"command_id\", \"\"), message)", _src("Gui/options_host.py"))

    def test_tangent_diagnosis_is_kept(self):
        """BUG-3833 (R113): M10 Edge152 is tangent; Fillet and Chamfer said "probably too large" over the
        diagnosis that named the smooth edge."""
        for cid, verb in (("CAD.FILLET", "round"), ("CAD.CHAMFER", "chamfer")):
            note = (f"Edge152: its two faces already meet smoothly (tangent), so there is no corner to {verb}; "
                    "leave it out.")
            text = messages.blend_text(cid, f"{cid}: BRep_API: command not done {note}")
            self.assertEqual(text, f"The {verb} could not be built: {note}", cid)
            self.assertNotIn("too large", text)
            self.assertEqual(messages.leaks(text), [])

    def test_a_radius_too_small_for_the_ball_is_not_called_too_large(self):
        """BUG-5051: at r 0.02 on a propeller's root the panel said "too large, reduce the size"; the rolling ball
        had named the radius that works."""
        ball = ("a ball of radius 0.02 mm is too small for these loops (118.4 mm round in all): it would trace 11840 "
                "stations (limit 600, about 4 min of work); use a radius of at least 0.395 mm")
        text = messages.blend_text(
            "CAD.FILLET", f"CAD.FILLET: Fillet failed to recompute The rolling-ball fallback was not used: it failed "
            f"too ({ball}). These edges fail even on their own at radius 0.02 mm: Edge12 (line, 20 mm, mid (1.000, "
            f"2.000, 3.000)). Next, reduce the size or change the selection and retry.")
        self.assertEqual(text, f"The round could not be built: {ball}.")
        self.assertEqual(messages.leaks(text), [])

    def test_failing_edges_stay_named(self):
        """BUG-1462 (BUG-4163): the "too large" wording replaced the diagnosis that names the failing edges."""
        alone = ("These edges fail even on their own at radius 90 mm: Edge5 (line, 20 mm, mid (1.000, 2.000, "
                 "3.000)). No radius down to 9 mm blends the whole selection.")
        pairs = ("Every edge blends on its own, but these adjoining edges fail together (the blends cannot be "
                 "joined at their shared corner): Edge1+Edge2 at (0.000, 0.000, 10.000). Blend them in separate "
                 "steps, or leave one out. The same selection blends at distance 2.5 mm.")
        for cid, lead, note in (("CAD.FILLET", "radius is probably too large", alone),
                                ("DIRECT.PULL.EDGE_ROUND", "radius is probably too large", alone),
                                ("CAD.CHAMFER", "size is probably too large", pairs)):
            text = messages.blend_text(cid, f"{cid}: BRep_API: command not done {note}")
            self.assertIn(lead, text, cid)
            self.assertTrue(text.endswith(note), text)
            self.assertNotIn("Try a smaller", text)
            self.assertEqual(messages.leaks(text), [])
        result = SimpleNamespace(command_id="CAD.FILLET", message=f"CAD.FILLET: StdFail_NotDone {alone}",
                                 error_code="", artifacts=())
        self.assertIn("Edge5", messages.result_user_text(result))
        # a note that names no edge (the diagnosis ran out of time) keeps the general advice
        text = messages.blend_text("CAD.FILLET", "command not done (diagnosis stopped at its time limit)")
        self.assertTrue(text.endswith("Try a smaller radius."), text)


class MergeGap3721(unittest.TestCase):
    """BUG-3721: a Merge gap refusal named an 87.21 mm tolerance and PREP.FIX_INEXACT_EDGES."""

    FAULT = ("carries a 87.21 mm tolerance where its geometry needs 1.2e-07 mm (more than 100x; run "
             "PREP.FIX_INEXACT_EDGES or rebuild without refine)")

    def test_gap_refusal_in_words(self):
        text = dispatch.tolerance_refusal("DIRECT.COMBINE.MERGE", "Fusion", self.FAULT, 50.0)
        shown = messages.user_text(text)
        self.assertIn("Merge gap of 50 mm is too large", shown)
        self.assertNotIn("tolerance", shown)
        self.assertNotIn("FIX_INEXACT", shown)
        self.assertEqual(messages.leaks(shown), [])

    def test_other_commands_keep_the_rule_text(self):
        text = dispatch.tolerance_refusal("DIRECT.PULL.PLANAR", "Pull", self.FAULT, 0.0)
        self.assertEqual(text, "DIRECT.PULL.PLANAR: Pull " + self.FAULT + "; nothing was committed.")

    def test_rule_uses_it(self):
        self.assertIn("raise HandlerError(tolerance_refusal(ctx.command.command_id, obj.Label, fault, given,",
                      _src("foamcad/facade/dispatch.py"))

    def test_a_repair_names_the_working_tolerance(self):
        """D-B049-2: Heal at 0.01 mm whose result carries 0.02 mm said the numbers but not the field to change."""
        text = dispatch.tolerance_refusal("PREP.HEAL", "Healed", self.FAULT.replace("87.21", "0.02"), 0.01, 0.0200001)
        self.assertIn("Raise Working tolerance to 0.021 mm (it is 0.01 mm)", text)


class Subtract3725(unittest.TestCase):
    """BUG-3725: Subtract of disjoint bodies was a silent no-op with an undo step."""

    def test_nothing_removed_is_refused(self):
        self.assertEqual(cad_handlers.cut_removed_nothing("DIRECT.COMBINE.SUBTRACT", "Part::Cut", 24000.0, 24000.0),
                         "does not overlap")
        self.assertEqual(cad_handlers.cut_removed_nothing("CAD.BOOLEAN.CUT", "Part::Cut", 24000.0, 24000.0001),
                         "does not overlap")

    def test_a_real_cut_or_other_op_passes(self):
        self.assertEqual(cad_handlers.cut_removed_nothing("DIRECT.COMBINE.SUBTRACT", "Part::Cut", 24000.0, 18993.97),
                         "")
        self.assertEqual(cad_handlers.cut_removed_nothing("CAD.THICKEN", "Part::Cut", 1.0, 1.0), "")
        self.assertEqual(cad_handlers.cut_removed_nothing("DIRECT.COMBINE.MERGE", "Part::MultiFuse", 1.0, 1.0), "")
        self.assertEqual(cad_handlers.cut_removed_nothing("DIRECT.COMBINE.SUBTRACT", "Part::Cut", None, 1.0), "")

    def test_boolean_raises_it(self):
        self.assertIn("so nothing would be removed", _src("foamcad/cad/handlers.py"))


class _P:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Box:
    def __init__(self, lo, hi):
        self.XMin, self.YMin, self.ZMin = lo
        self.XMax, self.YMax, self.ZMax = hi
        self.DiagonalLength = sum((b - a) ** 2 for a, b in zip(lo, hi)) ** 0.5


class _Shape:
    def __init__(self, points, area, volume):
        xs, ys, zs = zip(*points)
        self.BoundBox = _Box((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))
        self.Vertexes = [SimpleNamespace(Point=_P(*p)) for p in points]
        self.Area, self.Volume = area, volume

    def isNull(self):
        return False


def _box(x0=0.0):
    pts = [(x0 + x, y, z) for x in (0, 40) for y in (0, 30) for z in (0, 20)]
    return _Shape(pts, 2 * (40 * 30 + 40 * 20 + 30 * 20), 24000.0)


class Coincident3727(unittest.TestCase):
    """BUG-3727/3938/3567: a mirror about the body's own symmetry plane, or a copy moved by zero, coincides."""

    def test_same_place(self):
        a = _box()
        mirrored = _Shape(list(reversed([(v.Point.x, v.Point.y, v.Point.z) for v in a.Vertexes])), a.Area, a.Volume)
        self.assertTrue(features.same_place(a, mirrored))
        self.assertFalse(features.same_place(a, _box(45.0)))
        self.assertFalse(features.same_place(a, None))

    def test_flat_surface(self):
        face = _Shape([(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)], 100.0, 0.0)
        self.assertTrue(features.same_place(face, face))

    def test_warning_and_call_sites(self):
        text = messages.user_text(features.coincident_warning("CAD.MIRROR", "Mirror", "K15"))
        self.assertIn("lies exactly on K15", text)
        self.assertEqual(messages.leaks(text), [])
        self.assertIn("same_place(base.Shape, obj.Shape)", _src("foamcad/cad/features.py"))
        self.assertIn("_warn_coincident(ctx, copy, target)", _src("foamcad/direct/handlers.py"))


class Pick(SimpleNamespace):
    pass


class MoveWholeBody3707(unittest.TestCase):
    """BUG-3707: Move with a whole body picked refused 'select faces, not the whole object'."""

    def test_whole_object_pick(self):
        body = SimpleNamespace(Placement=object())
        self.assertTrue(base.whole_object_pick([Pick(Object=body, SubElementNames=())]))
        self.assertFalse(base.whole_object_pick([Pick(Object=body, SubElementNames=("Face1",))]))
        self.assertFalse(base.whole_object_pick([]))
        self.assertFalse(base.whole_object_pick([Pick(Object=SimpleNamespace(), SubElementNames=())]))

    def test_move_routes_it(self):
        self.assertIn('return FoamGui.runCommand("FoamCAD_DirectMoveBody")', _src("Gui/commands.py"))


class Chamfer3710(unittest.TestCase):
    """BUG-3710: Chamfer with a face picked said 'nothing is picked', or another text."""

    def test_face_pick_is_named(self):
        mode = toolmode.TOOL_MODES["FoamCAD_Chamfer"]
        # PLAN-027 RP2: a face is now a pick Chamfer uses (its edges); a whole body is the pick it cannot use
        text = toolmode.not_ready_reason(mode, [""])
        self.assertIn("cannot use the picked whole body", text)
        self.assertNotIn("nothing is picked", text)
        self.assertIn("nothing is picked", toolmode.not_ready_reason(mode, []))
        self.assertTrue(toolmode.ready(mode, ["Face16"]))

    def test_activated_uses_the_same_words(self):
        self.assertIn('not_ready_reason(TOOL_MODES["FoamCAD_Chamfer"]', _src("Gui/commands.py"))


class Shell3713(unittest.TestCase):
    """BUG-3713: Shell on a surface or a sketch gave no usable message."""

    def test_surface_and_sketch_named(self):
        surface = SimpleNamespace(Label="K15", Name="K15", TypeId="Part::Feature",
                                  Shape=SimpleNamespace(Solids=[], Faces=[1]))
        sketch = SimpleNamespace(Label="K16", Name="K16", TypeId="Sketcher::SketchObject",
                                 Shape=SimpleNamespace(Solids=[], Faces=[]))
        self.assertIn("K15 is a surface", base.shell_refusal(surface))
        self.assertIn("Thicken", base.shell_refusal(surface))
        self.assertIn("K16 is a sketch", base.shell_refusal(sketch))
        self.assertIn("select the face(s)", base.shell_refusal(None))


class CancelledApply3769(unittest.TestCase):
    """BUG-3769: Esc while the apply ran in the background closed the form with no word."""

    def test_cancel_is_said(self):
        text = options_host.cancelled_apply_text("Pull")
        self.assertIn("Pull: cancelled", text)
        self.assertIn("nothing was applied", text)
        src = _src("Gui/options_host.py")
        self.assertIn("user_warning(cancelled_apply_text(shown_title))", src)
        self.assertIn("cancel_noted[0] = True", src)


class KeptOpen3618(unittest.TestCase):
    """BUG-3618: Keep tool open reset the form and the status read as if nothing was committed."""

    def test_commit_named_when_tool_stays_open(self):
        text = result_text.kept_open_text("Hole", "committed")
        self.assertTrue(text.startswith("Hole applied (one undo step)"))
        self.assertIn("Hole applied", result_text.kept_open_text("Hole", "2 faces changed"))
        self.assertIn("2 faces changed", result_text.kept_open_text("Hole", "2 faces changed"))

    def test_no_change_report_kept(self):
        self.assertEqual(result_text.kept_open_text("Hole", "No change: same value"), "No change: same value")
        self.assertIn("kept_open_text(shown_title", _src("Gui/options_host.py"))


class SaveExport3750(unittest.TestCase):
    """BUG-3750: Save and Export finished with no status-line confirmation."""

    def test_saved_named(self):
        self.assertEqual(history_observer.saved_text("C:/m/K08.foamcad"), "[FoamCAD] Saved K08.foamcad\n")
        self.assertIn("user_message(saved_text(", _src("Gui/history_observer.py"))

    def test_export_outcome(self):
        ok = SimpleNamespace(succeeded=True)
        text, failed = commands_export.export_outcome_text("C:/m/K08.step", ok)
        self.assertIn("Exported K08.step to C:/m", text)  # D-B026-6: the name first
        self.assertFalse(failed)
        bad = SimpleNamespace(succeeded=False, status="ROLLED_BACK", message="disk full", warnings=[],
                              command_id="EXPORT.STEP")
        text, failed = commands_export.export_outcome_text("C:/m/K08.step", bad)
        self.assertIn("Export of K08.step failed", text)
        self.assertTrue(failed)
        self.assertEqual(commands_export.export_outcome_text("x", None), ("", False))


class Draft3931(unittest.TestCase):
    """BUG-3931: Draft on a surface refused without saying it needs a solid."""

    def test_surface_named(self):
        surface = SimpleNamespace(Label="K15", Name="K15", TypeId="Part::Feature",
                                  Shape=SimpleNamespace(Solids=[], Faces=[1]))
        text = base.not_a_solid_text("Draft", surface, "Draft tapers the faces of a solid")
        self.assertIn("K15 is a surface, not a solid", text)
        self.assertIn("not_a_solid_text(", _src("Gui/commands_direct.py"))


class FillNoop3895(unittest.TestCase):
    """BUG-3895: Fill that changed nothing committed an identical body and an undo step."""

    def test_unchanged_detected(self):
        self.assertTrue(stack.fill_changed_nothing((12, 600.0, 1000.0), (12, 600.0, 1000.0 + 1e-9)))
        self.assertFalse(stack.fill_changed_nothing((12, 600.0, 1000.0), (11, 590.0, 1010.0)))
        self.assertFalse(stack.fill_changed_nothing((12, 600.0, 1000.0), (12, 600.0, 1001.0)))
        self.assertIn("and fill_changed_nothing(", _src("foamcad/direct/stack.py"))


class RevolveAxis3778(unittest.TestCase):
    """BUG-3778/3979: Revolve with axis auto did not say which sketch line it used."""

    def test_axis_named(self):
        sk = SimpleNamespace(Label="K20", Name="Sketch")
        self.assertIn("vertical axis of K20", partdesign.sketch_axis_words(sk, (sk, ["V_Axis"])))
        self.assertIn("construction line 1 of K20", partdesign.sketch_axis_words(sk, (sk, ["Axis0"])))
        self.assertEqual(partdesign.sketch_axis_words(sk, (object(), ["X_Axis"])), "")
        self.assertEqual(partdesign.sketch_axis_words(sk, None), "")
        self.assertIn("revolved about", _src("foamcad/cad/partdesign.py"))


class SketcherHorVer3622(unittest.TestCase):
    """BUG-3622/3787: Horizontal with nothing picked, or on a vertical line, gave a misleading warning (C++)."""

    def test_messages(self):
        src = (SOURCE.parent / "Sketcher" / "Gui" / "CommandConstraints.cpp").read_text(encoding="utf-8")
        body = src.split("void horVerActivated")[1].split("void CmdSketcherConstrainHorVer::activated")[0]
        self.assertIn("Select a line, or two points, to constrain horizontally or vertically.", body)
        self.assertLess(body.index("if (edgegeoids.empty() && refusedEdge)"), body.index("cannot be constrained horizontally"))  # BUG-4287
        block = src.split("bool canHorVerBlock")[1].split("void horVerActivated")[0]
        self.assertEqual(block.count(".arg(number)"), 3)


class ScopeWarning3890(unittest.TestCase):
    """BUG-3890: leaving a sketch showed "Link(s) ... go out of the allowed scope" (C++ core text)."""

    def test_plain_words(self):
        src = (SOURCE.parents[1] / "App" / "DocumentObject.cpp").read_text(encoding="utf-8")
        body = src.split("void DocumentObject::printInvalidLinks")[1].split("DocumentObject::recompute")[0]
        self.assertNotIn("allowed scope", body)
        self.assertNotIn("getTypeId().getName()", body)
        self.assertIn("which is outside its own body or part", body)


class _Placed(SimpleNamespace):
    def isNull(self):
        return False


def _placed(box, place):
    shape = _box(box)
    return _Placed(Faces=[1] * 6, Edges=[1] * 12, Volume=shape.Volume, Area=shape.Area,
                   BoundBox=shape.BoundBox, Placement=place)


class Noop3737(unittest.TestCase):
    """BUG-3737/3971: a Move or Pull that changed nothing committed an undo step."""

    def test_identical_refused(self):
        text = dispatch.noop_refusal("DIRECT.MOVE.BODY", [("K08", _placed(0.0, (0, 0)), _placed(0.0, (0, 0)))])
        self.assertIn("No change: K08", text)
        self.assertIn("nothing was committed", text)

    def test_change_or_unjudged_passes(self):
        self.assertEqual(dispatch.noop_refusal("DIRECT.MOVE.BODY",
                                               [("K08", _placed(0.0, (0, 0)), _placed(5.0, (5, 0)))]), "")
        self.assertEqual(dispatch.noop_refusal("DIRECT.MOVE.BODY",
                                               [("K08", _placed(0.0, (0, 0)), _placed(0.0, (0, 1)))]), "")
        self.assertEqual(dispatch.noop_refusal("DIRECT.MOVE.BODY", [("K08", None, _placed(0.0, (0, 0)))]), "")
        self.assertEqual(dispatch.noop_refusal("CAD.BOOLEAN.FUSE",
                                               [("K08", _placed(0.0, (0, 0)), _placed(0.0, (0, 0)))]), "")
        self.assertEqual(dispatch.noop_refusal("DIRECT.PULL.PLANAR", []), "")
        self.assertIn("self._noop_rule(ctx, shapes_before)", _src("foamcad/facade/dispatch.py"))


class DxfOpenChain3874(unittest.TestCase):
    """BUG-3874: a DXF outline with a gap imported as hidden construction lines, said only as "1 open chain"."""

    def test_gap_and_note(self):
        from foamcad.cad import dxf_import  # noqa: PLC0415

        ends = [[(0.0, 0.0), (0.05, 0.0)]]
        gap = dxf_import.open_chain_gap(ends)
        self.assertAlmostEqual(gap, 0.05)
        self.assertIsNone(dxf_import.open_chain_gap([[(0.0, 0.0)]]))
        report = {"open_chains": 1, "open_chains_as": "construction", "open_gap_mm": gap, "tolerance": 0.01}
        note = dxf_import.open_chain_note(report)
        self.assertIn("construction lines, which are not shown outside sketch edit", note)
        self.assertIn("at least 0.0505 mm", note)
        self.assertEqual(dxf_import.open_chain_note({"open_chains": 0}), "")
        self.assertEqual(dxf_import.open_chain_note(dict(report, open_chains_as="geometry")), "")
        source = _src("foamcad/cad/dxf_import.py")  # BUG-4864: the note is one of the import's notes, all shown
        self.assertIn("notes = [open_chain_note(plan.report)]", source)
        self.assertIn("ctx.warnings.extend(\"%s: %s\" % (OP, note) for note in notes if note)", source)

    def test_dialog_summary(self):
        with _STUBS:
            from Gui import dxf_import_dialog  # noqa: PLC0415
        text = dxf_import_dialog.summary_text({"closed_regions": 0, "open_chains": 1, "open_gap_mm": 0.05,
                                               "open_chains_as": "construction"})
        self.assertIn("construction lines; gap 0.05 mm", text)


class DragCard3922(unittest.TestCase):
    """BUG-3922: the Drag card said "Moves to (-26.363, ...)" (the placement origin) while the centre ended at 48.6."""

    def test_centre_said(self):
        with _STUBS:
            from Gui import commands_assembly_review as review  # noqa: PLC0415
        text = review.drag_summary({"position_mm": [-26.363, -30, 44], "centre_mm": [48.6, 0, 10]})
        self.assertIn("Centre moves to (48.600, 0.000, 10.000) mm", text)
        self.assertIn("Placement origin moves to (1.000", review.drag_summary({"position_mm": [1, 2, 3]}))
        self.assertIn("centre_mm=centre", _src("foamcad/cad/assembly_review.py"))


class ScaleReport3551(unittest.TestCase):
    """BUG-3551: CAD.SCALE reported volume_before by the fast integral and the loose B-spline box."""

    def test_tight_box_and_one_measure(self):
        from foamcad.cad import scale_feature  # noqa: PLC0415

        tight, loose = SimpleNamespace(YLength=26.88), SimpleNamespace(YLength=53.06)
        shape = SimpleNamespace(optimalBoundingBox=lambda: tight, BoundBox=loose)
        self.assertIs(scale_feature.tight_box(shape), tight)
        self.assertIs(scale_feature.tight_box(SimpleNamespace(BoundBox=loose)), loose)
        src = _src("foamcad/cad/scale_feature.py")
        self.assertIn('"volume_before_mm3": round(before_volume, 9)', src)
        self.assertNotIn("round(shape.Volume, 9)", src)


class PropertyHolder3872(unittest.TestCase):
    """BUG-3872: FEATURE.SET Diameter on a Hole cut said only "no property Diameter"."""

    def test_holder_named(self):
        tool = SimpleNamespace(Name="HoleTool001", PropertiesList=["Diameter", "Depth"], OutList=[])
        cut = SimpleNamespace(Name="HoleR", PropertiesList=["Base", "Tool"], OutList=[tool])
        text = features.missing_property_text(cut, "Diameter")
        self.assertIn("HoleR has no property Diameter", text)
        self.assertIn("set on HoleTool001", text)
        from foamcad.facade import params  # noqa: PLC0415

        self.assertNotIn("check the spelling", params.add_next_action(text))
        self.assertEqual(features.missing_property_text(cut, "Radius"), "HoleR has no property Radius")


class WallThickness3760(unittest.TestCase):
    """BUG-3760: Wall Thickness on a large shell showed nothing while it measured."""

    def test_started_is_said(self):
        with _STUBS:
            from Gui import commands_gp7  # noqa: PLC0415
        self.assertIn("Wall Thickness: measuring K15", commands_gp7.measuring_text("Wall Thickness", "K15"))
        self.assertIn("user_message(measuring_text(", _src("Gui/commands_gp7.py"))


class LaneRWording(unittest.TestCase):
    """M7 lane r: wording rows D-B031-3/5, D-B032-3 (pure halves)."""

    def test_symmetry_plane_value_survives_the_gui_wording(self):  # D-B031-3
        from foamcad.facade.messages import user_text
        self.assertIn("on Y = 0 mm", user_text("1 face(s) on Y = 0 mm are tagged symmetry. FoamCAD did NOT check"))

    def test_fan_note_reads_along_the_normal(self):  # D-B031-5
        from foamcad.cfd.solver_hints import fan_note
        self.assertEqual(fan_note("normal", None), "fan flow along the face normal")
        self.assertEqual(fan_note("reverse", None), "fan flow against the face normal")

    def test_keep_through_names_the_tick_box(self):  # D-B032-3
        from foamcad.facade.messages import user_text
        text = user_text("Removing them closes a path flow could take. Pass keep_through=true to keep them.")
        self.assertIn("Tick Keep through holes to keep them.", text)
        self.assertNotIn("keep through to", text)


if __name__ == "__main__":
    unittest.main()
