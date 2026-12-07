# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X12 rows (plain CPython; each test fails on the f34a729a26 baseline).

- BUG-3332: a 0-based ``wire`` index refusal hints "pick a number from 0 to N-1", not "from 1 to N";
- BUG-3335: the status-bar body readout gives nothing for an unbounded construction shape (a datum) and no volume
  for a shape without solids;
- BUG-3375: a refused preview's own reason leads the commit refusal, without the status code, instead of the
  generic "Correct them to continue" with the reason cut off behind it;
- BUG-3402: Layout Update / Update Mode with nothing consumed name Use Master... (CAD.LAYOUT.CONSUME);
- BUG-3407: Region Display survives the document it last coloured being closed (its Name raises ReferenceError);
- BUG-3449: the card activation helper disconnects focusWindowChanged once, so libpyside does not warn;
- BUG-3458: a plain assembly source name another open document also holds runs in the GUI process (which refuses
  it as ambiguous) instead of a worker replica that sees one document and commits it.
"""

from __future__ import annotations

import ast
import importlib
import math
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

from foamcad.facade.envelope import ExecutionMode  # noqa: E402
from foamcad.facade.params import add_next_action  # noqa: E402
from foamcad.sched import scheduler as sched  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import toolmode
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class WireIndexHintTests(unittest.TestCase):
    """BUG-3332 (W7-B-008): CAD.SURFACE.LOOP_PATCH wire=1 on a one-wire face said "pick a number from 1 to 1"."""

    def test_a_zero_based_index_hints_from_zero(self):
        for message in ("CAD.SURFACE.LOOP_PATCH: wire 1 does not exist; Face has 1 wires (0-based)",
                        "CAD.SURFACE.FILL: wire 3 does not exist; Sk has 2 wires (0-based)"):
            text = add_next_action(message)
            self.assertNotIn("from 1 to", text)
        self.assertTrue(add_next_action(
            "CAD.SURFACE.LOOP_PATCH: wire 1 does not exist; Face has 1 wires (0-based)").endswith(
            "pick a number from 0 to 0"))
        self.assertTrue(add_next_action("X: wire 3 does not exist; Sk has 2 wires (0-based)").endswith(
            "pick a number from 0 to 1"))

    def test_the_handlers_say_their_index_is_zero_based(self):
        for rel in ("foamcad/cad/filling.py", "foamcad/cad/features.py"):
            source = (_MODULE / rel).read_text(encoding="utf-8")
            self.assertIn("wires (0-based)", source, rel)

    def test_one_based_counts_keep_their_hint_and_a_second_pass_changes_nothing(self):
        text = add_next_action("CAD.X: face 9 does not exist; Box has 6 faces")
        self.assertTrue(text.endswith("pick a number from 1 to 6"), text)
        self.assertEqual(add_next_action(text), text)
        zero = add_next_action("X: wire 3 does not exist; Sk has 2 wires (0-based)")
        self.assertEqual(add_next_action(zero), zero)


class _Box:
    def __init__(self, diagonal):
        self.DiagonalLength = diagonal


class _Shape:
    def __init__(self, volume=0.0, area=0.0, solids=None, diagonal=10.0):
        self.Volume, self.Area, self.BoundBox = volume, area, _Box(diagonal)
        if solids is not None:
            self.Solids = [object()] * solids

    def isNull(self):  # noqa: N802 - FoamCAD API
        return False


class BodyReadoutTests(unittest.TestCase):
    """BUG-3335 (W7-B-011, T104): a datum selection read "Δ volume 1333...e+95 m³" in the status bar."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(_MODULE / "Gui"))
        cls.mz = importlib.import_module("measure_zone")

    def test_an_unbounded_construction_shape_reads_as_nothing(self):
        self.assertEqual(self.mz.describe_shape(_Shape(volume=1.33e95 * 1e9, area=4e200, solids=0,
                                                       diagonal=3.4e100)), "")
        self.assertEqual(self.mz.describe_shape(_Shape(volume=5.0, area=5.0, diagonal=math.inf)), "")

    def test_no_solid_means_no_volume(self):
        self.assertEqual(self.mz.describe_shape(_Shape(volume=1000.0, area=600.0, solids=0)),
                         self.mz.PREFIX + " area 600.00 mm²")

    def test_a_solid_still_reads_as_its_volume(self):
        self.assertEqual(self.mz.describe_shape(_Shape(volume=1000.0, area=600.0, solids=1)),
                         self.mz.PREFIX + " volume 1000.00 mm³")


class CommitRefusalTextTests(unittest.TestCase):
    """BUG-3375 (W7-E-006): Fix Orientation on a clean box showed "The preview was refused for these values. Correct
    them to continue. ROLLED_BACK: PRE…" -- no value was wrong, and the real reason was cut off."""

    def test_the_preview_reason_leads_without_its_status_code(self):
        allowed, text = toolmode.commit_gate(
            toolmode.PREVIEW_ERROR, detail="ROLLED_BACK: PREP.ORIENT_FIX: every face already points outward")
        self.assertFalse(allowed)
        self.assertTrue(text.startswith("Not applied: every face"), text)  # PLAN-027 RW: no operation id (BUG-3928)
        self.assertNotIn("Correct them", text)
        self.assertNotIn("ROLLED_BACK", text)
        self.assertIn("count must be", toolmode.commit_gate(toolmode.PREVIEW_ERROR,
                                                            detail="refused: count must be 2 or more")[1])
        self.assertNotIn("refused:", toolmode.commit_gate(toolmode.PREVIEW_ERROR,
                                                          detail="refused: count must be 2 or more")[1])

    def test_without_a_reason_the_generic_line_stays(self):
        self.assertIn("Correct them", toolmode.commit_gate(toolmode.PREVIEW_ERROR)[1])
        self.assertEqual(toolmode.refusal_reason("Box is not a solid"), "Box is not a solid")

    def test_the_options_host_passes_the_reason_to_the_gate(self):
        source = (_MODULE / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("detail=preview_detail[0])"), 2)


class _Gone:
    """A closed FoamCAD document: reading any attribute raises ReferenceError."""

    def __getattr__(self, name):
        raise ReferenceError("Cannot access attribute '%s' of deleted object" % name)


class _Doc:
    Name = "Live"
    Objects = ()

    def getObject(self, _name):
        return None


class RegionDisplayClosedDocumentTests(unittest.TestCase):
    """BUG-3407 (W7-I-001, T418-T421): view_regions raised INTERNAL_FAILURE "Cannot access attribute 'Name' of deleted
    object" on its first call after the document it last coloured was closed."""

    def setUp(self):
        patch_modules({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")}).start()
        self.addCleanup(patch.stopall)
        sys.modules.pop("Gui.region_display", None)
        self.rd = importlib.import_module("Gui.region_display")
        self.addCleanup(sys.modules.pop, "Gui.region_display", None)
        self.watched = []
        patch.object(self.rd._fh, "unwatch_mesh", lambda *_a: None).start()
        patch.object(self.rd._fh, "watch_mesh_objects", lambda *a: self.watched.append(a[1])).start()

    def closed_controller(self):
        controller = self.rd.RegionDisplayController()
        controller._document = _Gone()
        controller._snapshots["Box"] = object()
        controller._active.add("color-by-region")
        return controller

    def test_switching_away_from_a_closed_document(self):
        controller = self.closed_controller()
        live = _Doc()
        controller._switch_document(live)
        self.assertIs(controller._document, live)
        self.assertEqual(controller._snapshots, {})
        controller._watch(True)
        self.assertEqual(self.watched, ["Live"])

    def test_restore_and_state_of_a_closed_document(self):
        controller = self.closed_controller()
        self.assertEqual(controller.state()["document"], "")
        with patch.object(self.rd.RegionDisplayController, "_finish", lambda _self, result: result):
            result = controller.restore()
        self.assertTrue(result.applied)
        self.assertEqual(result.object_count, 0)
        self.assertEqual(controller._snapshots, {})


class _Signal:
    def __init__(self):
        self.slots, self.failed = [], 0

    def connect(self, slot):
        self.slots.append(slot)

    def disconnect(self, slot):
        if slot in self.slots:
            self.slots.remove(slot)
        else:
            self.failed += 1  # libpyside: RuntimeWarning "Failed to disconnect (...) from signal"
            return False
        return True


class CardActivationDisconnectTests(unittest.TestCase):
    """BUG-3449 (W7-X4 new 2): assembly_ui.front's stop ran twice (claims spent, then the 1 s timer) and the second
    disconnect made libpyside warn "Failed to disconnect ... focusWindowChanged"."""

    def front(self):
        source = (_MODULE / "Gui" / "assembly_ui.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "front")
        timers = []
        signal = _Signal()
        app = types.SimpleNamespace(focusWindowChanged=signal, activePopupWidget=lambda: None,
                                    activeWindow=lambda: None)
        QtCore = types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda _ms, fn: timers.append(fn)))
        QtWidgets = types.SimpleNamespace(QApplication=types.SimpleNamespace(instance=lambda: app))
        namespace = {"qt": lambda: (QtCore, QtWidgets),
                     "FoamGui": types.SimpleNamespace(getMainWindow=lambda: None)}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "assembly_ui.py", "exec"), namespace)  # noqa: S102
        return namespace["front"], timers, signal

    def test_stop_disconnects_once(self):
        front, timers, signal = self.front()
        dialog = types.SimpleNamespace(isVisible=lambda: False, windowHandle=lambda: "card",
                                       activateWindow=lambda: None)
        front(dialog)
        self.assertEqual(len(signal.slots), 1)
        changed = signal.slots[0]
        for _ in range(3):  # three hand-backs to the main window spend the claims and stop
            changed("main")
        for fn in list(timers):  # then the activation retries and the 1 s stop run
            fn()
        self.assertEqual(signal.slots, [])
        self.assertEqual(signal.failed, 0)


class LayoutRefusalTests(unittest.TestCase):
    """BUG-3402 (W7-H-007): Layout Update / Update Mode on a document that consumes nothing said only "this document
    consumes no layout interfaces"; the refusal names the step that creates what they act on."""

    def test_both_refusals_name_the_consume(self):
        source = (_MODULE / "foamcad" / "cad" / "layout.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        value = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                     and any(getattr(t, "id", "") == "NO_LINKS" for t in node.targets))
        text = ast.literal_eval(value)
        self.assertIn("CAD.LAYOUT.CONSUME", text)
        self.assertIn("Use Master", text)
        self.assertEqual(source.count("raise LayoutRefusal(NO_LINKS)"), 2)
        self.assertNotIn('LayoutRefusal("this document consumes no layout interfaces")', source)


def _command(cid, **params):
    return types.SimpleNamespace(command_id=cid, mode=ExecutionMode.EXECUTE, params=params)


class _OpenDoc:
    def __init__(self, name, *objects):
        self.Name, self._objects = name, set(objects)

    def getObject(self, name):
        return object() if name in self._objects else None


class PlainSourceRouteTests(unittest.TestCase):
    """BUG-3458 (P24-W7X6-001): one rule on every route -- a plain source name two open documents hold is refused
    as ambiguous. The in-process handler refuses it; routed, the worker's replica saw one document and committed."""

    def scheduler(self, *docs):
        s = object.__new__(sched.Scheduler)
        s._is_instant = lambda _id: False
        s.facade = types.SimpleNamespace(document=docs[0])
        patch.object(sched, "_open_documents", lambda: docs).start()
        self.addCleanup(patch.stopall)
        return s

    def test_an_ambiguous_plain_name_runs_where_every_document_is(self):
        s = self.scheduler(_OpenDoc("Asm", "Bolt", "Asm1"), _OpenDoc("Parts", "Bolt"))
        self.assertEqual(s.classify(_command("CAD.ASSEMBLY.INSERT", assembly="Asm1", source="Bolt")), "pinned")
        self.assertEqual(s.classify(_command("CAD.ASSEMBLY.INSERT", assembly="Asm1",
                                             sources=["Plate", {"object": "Bolt"}])), "pinned")

    def test_an_unambiguous_or_qualified_name_still_routes(self):
        s = self.scheduler(_OpenDoc("Asm", "Bolt", "Plate"), _OpenDoc("Parts", "Bolt"))
        self.assertEqual(s.classify(_command("CAD.ASSEMBLY.INSERT", assembly="A", source="Plate")), "routed")
        self.assertEqual(s.classify(_command("CAD.ASSEMBLY.INSERT", assembly="A", source="Bolt",
                                             source_document="Asm")), "routed")
        self.assertEqual(s.classify(_command("CAD.ASSEMBLY.INSERT", assembly="A",
                                             source={"object": "Bolt", "document": "Asm"})), "routed")
        self.assertEqual(s.classify(_command("DIRECT.PULL.PLANAR", source="Bolt")), "routed")

    def test_the_handler_refuses_the_same_plain_name(self):
        source = (_MODULE / "foamcad" / "cad" / "assembly_operations.py").read_text(encoding="utf-8")
        self.assertIn("exists in several open documents", source)


if __name__ == "__main__":
    unittest.main()
