# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane RP1 (step-7 replay packet P1): product faults behind replay rows R102 and R118.

R118 (BUG-3737/3971, D20): a Pull by 0 raised "Pull distance must be nonzero" in the stack and came back
ROLLED_BACK; it is now the quiet COMMITTED "No change" result a zero Move already gave (no revision, no undo step).
R102 (BUG-3941/3596): the GUI report line of a refused command read "<Name>: done"; it now reads "Not applied: ..."
in plain words, as the panel's text does. gui_evidence printed no session record path (the driver's record lives in
a temp folder; the evidence document at build/release is shared by every session): it now prints it.
Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import handlers as direct_handlers  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


class _Place:
    def isSame(self, other, tol):  # noqa: N802 - FreeCAD spelling
        return other is self


class _Box:
    XMin = YMin = ZMin = 0.0
    XMax, YMax, ZMax = 40.0, 30.0, 20.0
    DiagonalLength = 53.85


class _Shape:
    Faces = [object()] * 6
    Edges = [object()] * 12
    Solids = [object()]
    Volume, Area = 24000.0, 5200.0
    BoundBox = _Box()
    Placement = _Place()

    def isNull(self):  # noqa: N802
        return False


class _Doc:
    Name = "doc"
    UndoMode = 1

    def __init__(self):
        self.calls = []
        self.box = SimpleNamespace(Name="K01_box", Label="K01_box", Shape=_Shape(), InList=[])
        self.Objects = [self.box]

    def getObject(self, name):  # noqa: N802
        return self.box if name == "K01_box" else None

    def openTransaction(self, label):  # noqa: N802
        self.calls.append("open")

    def commitTransaction(self):  # noqa: N802
        self.calls.append("commit")

    def abortTransaction(self):  # noqa: N802
        self.calls.append("abort")


class PullByZero(unittest.TestCase):
    def setUp(self):
        self.doc = _Doc()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                             document=self.doc)

    def run_pull(self, op, handler, distance=0.0):
        self.facade.register(op, handler)
        command = Command(command_id=op, actor=Actor.USER, source=Source.GUI, expected_revision=self.facade.head,
                          idempotency_key="k", mode=ExecutionMode.EXECUTE,
                          params={"base": "K01_box", "faces": [6], "distance": Quantity(distance, "mm")})
        return self.facade.execute(command)

    def assert_no_change(self, result):
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertIn("No change", result.message)
        self.assertIn("no_change", [a.kind for a in result.artifacts])
        self.assertIsNone(result.new_revision)
        self.assertEqual(self.doc.calls, ["open", "abort"])  # no undo step left

    def test_planar_pull_by_zero_is_no_change(self):
        self.assert_no_change(self.run_pull("DIRECT.PULL.PLANAR", direct_handlers.pull_planar))

    def test_cylindrical_pull_by_zero_is_no_change(self):
        self.assert_no_change(self.run_pull("DIRECT.PULL.CYLINDRICAL", direct_handlers.pull_cylindrical))

    def test_handler_pushes_nothing_for_zero(self):
        ctx = SimpleNamespace(command=SimpleNamespace(command_id="DIRECT.PULL.PLANAR", params={
            "base": "K01_box", "faces": [6], "distance": Quantity(0.0, "mm")}), document=self.doc,
            created=[], modified=[], deleted=[], warnings=[])
        original = direct_handlers.fold_repeat_pull
        direct_handlers.fold_repeat_pull = lambda *a: self.fail("a zero pull reaches the stack")
        try:
            direct_handlers.pull_planar(ctx)
        finally:
            direct_handlers.fold_repeat_pull = original
        self.assertEqual((ctx.created, ctx.modified), ([], []))


class RefusalReportLine(unittest.TestCase):
    def setUp(self):
        from Gui import result_text
        self.rt = result_text

    def result(self, status, message):
        return SimpleNamespace(status=status, command_id="CAD.PATTERN.LINEAR", message=message, artifacts=[],
                               created=[], modified=[], deleted=[], warnings=[], error_code="", succeeded=False)

    def test_refusal_is_not_done(self):
        message = ("CAD.PATTERN.LINEAR: LinearPattern failed to recompute (state: ['Touched', 'Invalid']) -- the "
                   "copies could not be fused into one valid solid")
        for status in (LifecycleState.ROLLED_BACK, LifecycleState.FAILED):
            line = self.rt.report_line(self.result(status, message))
            self.assertTrue(line.startswith("Not applied: "), line)
            self.assertNotIn("done", line)
            self.assertNotIn("CAD.PATTERN.LINEAR", line)
            self.assertNotIn("Touched", line)

    def test_cancelled_says_cancelled(self):
        self.assertEqual(self.rt.report_line(self.result(LifecycleState.CANCELLED, "")), "Pattern linear: cancelled")

    def test_commit_still_done(self):
        result = self.result(LifecycleState.COMMITTED, "")
        self.assertEqual(self.rt.report_line(result), "Pattern linear: done")


class ShellOfACheckedCrossingBody(unittest.TestCase):
    """R116 (BUG-3666/3983, D22): after Check Self-Intersection stored "crossing", Shell answers at once naming the
    step; it tried the thickness, the closed-shell fallback and a 0.1 mm wall first (62-72 s on the M8 walk)."""

    def _body(self):
        from foamcad.cad import crossing

        class Feature(SimpleNamespace):
            def addProperty(self, kind, name, group, doc):  # noqa: N802 - FreeCAD API
                setattr(self, name, "")

            def setPropertyStatus(self, name, status):  # noqa: N802 - FreeCAD API
                self.status = status

        shape = SimpleNamespace(Faces=[object()] * 6, Solids=[object()], Area=5200.0, Volume=24000.0)
        fusion = Feature(Name="Fusion", Label="Fusion", Shape=shape, OutList=[])
        fillet = Feature(Name="Fillet", Label="Fillet", Shape=shape, OutList=[fusion])
        body = Feature(Name="PullRadius002", Label="PullRadius002", Shape=shape, OutList=[fillet])
        crossing.store(fusion, crossing.CLEAN)
        crossing.store(fillet, crossing.CROSSING)
        crossing.store(body, crossing.CROSSING)
        self.assertEqual(body.status, ["Hidden", "Output"])  # keeping a verdict touches nothing: no rebuild after it
        return body

    def _ctx(self, op):
        return SimpleNamespace(command=SimpleNamespace(command_id=op, params={
            "base": "PullRadius002", "faces": [1], "thickness": Quantity(1.0, "mm"), "inward": True}))

    def test_cad_shell_refuses_before_any_offset(self):
        from unittest import mock

        from foamcad.cad import features
        from foamcad.cad.handlers import GeometryError

        body = self._body()
        with mock.patch.object(features, "_object", return_value=body), \
                mock.patch.object(features, "_doc", return_value=SimpleNamespace(
                    addObject=mock.Mock(side_effect=AssertionError("no feature may be made")))), \
                mock.patch.object(features, "_recompute", side_effect=AssertionError("no recompute")):
            with self.assertRaises(GeometryError) as caught:
                features.shell(self._ctx("CAD.SHELL"))
        self.assertIn("faces cross each other", str(caught.exception))
        self.assertIn("starts at the step Fillet", str(caught.exception))

    def test_direct_shell_refuses_before_any_offset(self):
        from unittest import mock

        from foamcad.cad.handlers import GeometryError

        body = self._body()
        with mock.patch.object(direct_handlers, "_object", return_value=body), \
                mock.patch.object(direct_handlers, "_thickness_ok", side_effect=AssertionError("no probe offset")), \
                mock.patch.object(direct_handlers, "_push", side_effect=AssertionError("no stack shell")):
            with self.assertRaises(GeometryError) as caught:
                direct_handlers.direct_shell(self._ctx("DIRECT.SHELL"))
        self.assertTrue(str(caught.exception).startswith("DIRECT.SHELL: PullRadius002 cannot be hollowed"))
        self.assertIn("starts at the step Fillet", str(caught.exception))


class ColumnShellBudget(unittest.TestCase):
    """BUG-4009: the face-by-face wall cut tool after tool for about 8 h on the M8 walk (rp1_probe.py); it now stops
    at its time budget and says what to do, and compute_shell passes that reason on."""

    def test_the_cuts_stop_at_the_budget(self):
        from unittest import mock

        from _module_stubs import patch_modules
        from foamcad.cad import thicken_robust
        from foamcad.direct import stack

        class Face:
            Surface = type("Plane", (), {})()

            def __init__(self, area):
                self.Area, self.CenterOfMass = area, (0.0, 0.0, area)

            def extrude(self, vector):
                return "slab"

        opened = Face(1.0)
        material = SimpleNamespace(Faces=[opened, Face(2.0), Face(3.0)], Edges=[],
                                   cut=mock.Mock(side_effect=AssertionError("no cut after the budget")))
        expired = SimpleNamespace(expired=lambda: True)
        with patch_modules({"Part": SimpleNamespace(Face=object)}), \
                mock.patch.object(thicken_robust, "Deadline", lambda budget: expired), \
                mock.patch.object(stack, "outward_normal", lambda face: 1.0):
            with self.assertRaises(stack.ShellSlowError) as caught:
                stack.column_shell(material, [opened], 1.0)
        self.assertIn("with 0 of 2 cuts made", str(caught.exception))
        self.assertIn("Check Self-Intersection", str(caught.exception))
        source = open(stack.__file__, encoding="utf-8").read()
        body = source[source.index("def compute_shell("):source.index("def _offset_shell(")]
        self.assertIn("except (ShellSplitError, ShellFaceError, ShellSlowError):", body)  # the reason is kept

    def test_minutes_of_cutting_are_put_off_when_asked(self):
        """BUG-5044: the first cut of the P911 body (a 209 x 19 pole face) ran 5 minutes, past any budget."""
        from unittest import mock

        from _module_stubs import patch_modules
        from foamcad.direct import stack

        def face(area, poles):
            surface = type("BSplineSurface", (), {"NbUPoles": poles, "NbVPoles": 19})()
            slab = SimpleNamespace(Solids=["slab"], isValid=lambda: True)
            made = SimpleNamespace(Area=area, CenterOfMass=(0.0, 0.0, area), Surface=surface)
            made.copy = lambda: SimpleNamespace(makeOffsetShape=lambda *a, **k: slab)
            return made

        for poles, put_off in ((209, True), (4, False)):
            opened = face(1.0, 4)
            material = SimpleNamespace(Faces=[opened, face(2.0, poles)], Edges=[],
                                       cut=mock.Mock(side_effect=ArithmeticError("a cut was made")))
            with patch_modules({"Part": SimpleNamespace(Face=object)}):
                with stack.column_put_off(), self.assertRaises(stack.ShellPutOffError if put_off else ArithmeticError):
                    stack.column_shell(material, [opened], 1.0)
                with self.assertRaises(ArithmeticError):  # the wall itself, when nothing else is left to try
                    stack.column_shell(material, [opened], 1.0)


class SessionRecordPath(unittest.TestCase):
    def test_main_prints_the_session_record(self):
        import contextlib
        import io
        import os
        import tempfile
        from unittest import mock

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Distribution"))
        import gui_evidence

        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "x_check.py"
            script.write_text("pass", encoding="utf-8")
            record = Path(temporary) / "session.json"
            record.write_text("{}", encoding="utf-8")  # BUG-3999 record_lines names only a written record

            def fake_session(root, scripts, **kw):
                return gui_evidence.GuiSessionResult(ok=True, returncode=0, timed_out=False, scripts=(),
                                                     session={"records": []}, session_file=str(record))

            out = io.StringIO()
            with mock.patch.dict(os.environ, {"FOAMCAD_GUI_LOCK": str(Path(temporary) / "GUI.lock")}),                     mock.patch.object(gui_evidence, "run_gui_session", fake_session),                     mock.patch.object(gui_evidence, "evidence_document", lambda r, x: {}),                     mock.patch.object(gui_evidence, "atomic_json", lambda *a, **k: None),                     contextlib.redirect_stdout(out):
                gui_evidence.main(["--script", str(script), "--skip-build-check"])
        self.assertIn("session record: %s" % record, out.getvalue())


if __name__ == "__main__":
    unittest.main()
