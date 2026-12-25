# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 fix lane AT: BUG-3769, BUG-4126, BUG-4128, BUG-4129.

BUG-3769: Esc after Done stops the commit still running (owner D2); the Close button still leaves it to finish.
BUG-4126: an agent's drone inventory measured freeform volumes on the GUI thread (fault.log: SessionService.query ->
          _on_owner -> ReadModels._volume -> toNurbs); the session thread measures them now.
BUG-4128: ui_state (and the other reads) brought the session document's view back over the tab the user shows.
BUG-4129: a hang restart forced the recovery dialog with every pending checkpoint (670) instead of the hung window's.
BUG-4132: a closed document's checkpoints were never retired, so every start offered them again.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "Test"))
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import input_tools, options_host, recovery_dialog  # noqa: E402
    from Gui.history_observer import HistoryObserver  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.query import read_models  # noqa: E402
from foamcad.release.recovery_store import RecoveryStore  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic.region import RegionTable  # noqa: E402


def _source(relative):
    return (ROOT / relative).read_text(encoding="utf-8").replace("\r\n", "\n")


# -- BUG-3769 ------------------------------------------------------------------------------------------------


class EscStopsARunningCommit3769(unittest.TestCase):
    def test_esc_cancels_a_pending_commit_and_nothing_else(self):
        self.assertTrue(options_host.escape_cancels_commit(True))
        self.assertFalse(options_host.escape_cancels_commit(False))
        self.assertFalse(options_host.escape_cancels_commit(None))

    def test_the_close_button_still_leaves_done_to_finish(self):
        self.assertTrue(options_host.keeps_commit_on_close("done", [True]))

    def test_escape_clears_the_detach_before_close_options_cancels(self):
        text = _source("Gui/options_host.py")
        body = text[text.index("    def escape("):]
        body = body[:body.index("\n    def ", 10)]
        wiring = re.search(r"waiting = deferred_receipt\[0\]\n\s+if escape_cancels_commit\(waiting is not None and "
                           r"not waiting\.done\):\n\s+detached\[0\] = False.*\n\s+closed_by_user\(\)", body)
        self.assertIsNotNone(wiring, body)
        by_user = text[text.index("    def closed_by_user("):]
        self.assertIn("close_options()", by_user[:by_user.index("\n    def ", 10)].split('"""')[2])
        close = text[text.index("    def close_options("):]
        self.assertRegex(close[:close.index("\n    def ", 10)], r"not detached\[0\][\s\S]*waiting\.cancel\(\)")

    def test_the_cancel_button_says_that_the_apply_goes_on(self):
        """BUG-5121: the panel closed and the job ran on without a word. Shown live in bug5121_shell_limit_gui_check."""
        self.assertIn("Shell: Done was pressed, so it is still being applied", options_host.still_applying_text("Shell"))


# -- BUG-4126 ------------------------------------------------------------------------------------------------


class _Surface:
    pass


class BSplineSurface(_Surface):
    pass


class Plane(_Surface):
    pass


class _Face:
    def __init__(self, surface):
        self.Surface = surface


class _Solid:
    def __init__(self, log, freeform=True):
        self.log = log
        self.Faces = [_Face(BSplineSurface() if freeform else Plane()), _Face(Plane())]
        self.Solids, self.Shells, self.Edges, self.Vertexes = (self,), (self,), [1], [1]
        self.Area, self.CenterOfMass = 4.0, None

    def isNull(self):
        return False

    def isClosed(self):
        return True

    def isValid(self):
        return True


class _Object:
    def __init__(self, name, shape):
        self.Name = self.Label = name
        self.TypeId = "Part::Feature"
        self.State, self.OutList, self.InList = [], [], []
        self.Shape = shape


class _Document:
    def __init__(self, objects):
        self.Name = self.Label = "Drone"
        self.FileName = ""
        self.Restoring = False
        self.Objects = objects

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


class InventoryVolumeOffTheOwnerThread4126(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.document = _Document([_Object("Fuselage", _Solid(self.log)), _Object("Block", _Solid(self.log, False))])
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                             document=self.document)
        self.owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="owner-gui")
        self.addCleanup(self.owner.shutdown)
        read_models._MASSES.clear()
        self.addCleanup(read_models._MASSES.clear)

        def measured(shape, document=None):
            self.log.append((shape, threading.current_thread().name))
            return 1000.0, [1.0, 2.0, 3.0], {"x_min": 0.0}

        patcher = mock.patch.object(read_models, "_volume_centre_box", measured)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _rows(self, service):
        answer = service.query({"query_id": "QUERY.DOCUMENT_INVENTORY"})
        self.assertEqual(answer["status"], "ANSWERED", answer.get("message"))
        return {row["name"]: row for row in answer["payload"]["objects"]}

    # After the lane AU merge (BUG-4131) every inventory shape is measured on the session thread in a live
    # session, not only the freeform ones lane AT split off (`_measure_later` and `measure=` are gone).

    def test_a_live_session_measures_a_freeform_solid_on_its_own_thread(self):
        service = SessionService(self.facade, owner_mode="live_gui")
        service.set_owner_dispatcher(lambda callback: self.owner.submit(callback).result())
        rows = self._rows(service)
        self.assertEqual(rows["Fuselage"]["volume_mm3"], 1000.0)
        self.assertEqual(rows["Fuselage"]["center_of_mass"], [1.0, 2.0, 3.0])
        self.assertEqual(rows["Fuselage"]["bounding_box"], {"x_min": 0.0})
        self.assertEqual(rows["Block"]["volume_mm3"], 1000.0)
        fuselage = self.document.Objects[0].Shape
        threads = {name for shape, name in self.log if shape is fuselage}
        self.assertTrue(threads, self.log)
        self.assertFalse([n for n in threads if n.startswith("owner-gui")], self.log)

    def test_a_turn_never_lands_inside_an_executor_submit(self):
        # The unit suite hung here: the session thread, paced, took its owner turn inside `pool.map`'s `submit`
        # (which holds concurrent.futures' process-wide lock) and the turn's own `submit` waited for that lock.
        turns = []
        owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="owner-paced")  # shut down only if it finished

        def dispatch(callback):
            turns.append(1)
            return owner.submit(callback).result()

        service = SessionService(self.facade, owner_mode="live_gui")
        service.set_owner_dispatcher(dispatch)
        answers = []
        with mock.patch.object(read_models, "PACE_S", -1.0), \
                mock.patch.object(read_models, "_measure_workers", lambda: 2):
            runner = threading.Thread(target=lambda: answers.append(self._rows(service)), daemon=True)
            runner.start()
            runner.join(30)
        self.assertFalse(runner.is_alive(), "the paced inventory read hung")
        owner.shutdown()
        self.assertEqual(answers[0]["Fuselage"]["volume_mm3"], 1000.0)
        self.assertGreater(len(turns), 1, "the owner thread still gets its turns")

    def test_headless_answers_measure_in_place(self):
        rows = self._rows(SessionService(self.facade))
        self.assertEqual(rows["Fuselage"]["volume_mm3"], 1000.0)

    def test_check_deferred_fills_volume_for_two_and_three_part_entries(self):
        answer = {"payload": {"objects": [{"name": "A"}, {"name": "B"}]}}
        a, b = _Solid(self.log), _Solid(self.log, False)
        self.assertEqual(read_models.check_deferred_validity(answer, [("A", a, self.document), ("B", b)]), 2)
        rows = answer["payload"]["objects"]
        self.assertEqual(rows[0]["volume_mm3"], 1000.0)
        self.assertEqual(rows[1]["volume_mm3"], 1000.0)

    def test_the_part_module_releases_the_gil_for_volume_and_nurbs(self):
        text = (ROOT.parents[1] / "Mod/Part/App/TopoShapePyImp.cpp").read_text(encoding="utf-8")
        for method in ("preciseVolume", "preciseMassProperties", "toNurbs", "optimalBoundingBox"):
            body = text[text.index("PyObject* TopoShapePy::%s(" % method):]
            body = body[:body.index("\nPyObject* TopoShapePy::", 10)]
            self.assertIn("GilFreeRegion nogil(keys);", body, method)
            self.assertIn("detached(*getTopoShapePtr())", body, method)


# -- BUG-4128 ------------------------------------------------------------------------------------------------


class ReadsLeaveTheShownTab4128(unittest.TestCase):
    def _hidden_view(self):
        viewport = mock.Mock()
        viewport.isVisible.return_value = False
        view = mock.Mock()
        view.graphicsView.return_value.viewport.return_value = viewport
        return view, viewport

    def test_only_input_brings_the_session_view_to_the_front(self):
        view, viewport = self._hidden_view()
        raised = []

        class Active:
            def __init__(self, document, restore=True):
                raised.append(document)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        tools = types.SimpleNamespace(_view=lambda document: (None, view), _Active=Active)
        with patch_modules({"Gui.view_tools": tools}), \
                mock.patch.object(sys.modules["Gui"], "view_tools", tools, create=True):
            self.assertEqual(input_tools._view_widgets("bodies", front=False), (view, viewport))
            self.assertEqual(raised, [])
            input_tools._view_widgets("bodies")
            self.assertEqual(raised, ["bodies"])

    def test_a_view_behind_another_tab_is_not_in_front(self):
        import os

        from PySide6 import QtCore, QtWidgets

        app = QtWidgets.QApplication.instance()
        if app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                app = QtWidgets.QApplication([])
        area = QtWidgets.QMdiArea()
        area.setViewMode(QtWidgets.QMdiArea.ViewMode.TabbedView)
        views = [QtWidgets.QWidget(), QtWidgets.QWidget()]
        subs = [area.addSubWindow(v) for v in views]
        area.show()
        for sub in subs:
            sub.show()
        area.setActiveSubWindow(subs[1])
        app.processEvents()
        try:
            self.assertFalse(input_tools._in_front(views[0]))
            self.assertTrue(input_tools._in_front(views[1]))
            self.assertTrue(input_tools._in_front(area))  # not in a sub-window: as visible
        finally:
            # unit-exit-segv: delete the area now. processEvents() never runs a deferredDelete, so the area and
            # the Python-held views in it were left to the garbage collector, which freed them in any order and
            # crashed (access violation) at interpreter exit whenever another module's QApplication outlived it.
            area.close()
            area.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(area, QtCore.QEvent.Type.DeferredDelete)
            del area, views, subs

    def test_every_read_passes_front_false(self):
        text = _source("Gui/input_tools.py")
        for name in ("_probe", "_handles", "_pill", "_view_state"):
            body = text[text.index("\ndef %s(" % name):]
            body = body[:body.index("\ndef ", 5)]
            calls = re.findall(r"_view_widgets\(document[^)]*\)", body)
            self.assertTrue(calls, name)
            self.assertTrue(all("front=False" in c for c in calls), (name, calls))
        body = text[text.index("\ndef _screenshot("):]  # BUG-5073: grabs the tabs as they are, asks for no view
        self.assertNotIn("_view_widgets(", body[:body.index("\ndef ", 5)])

    def test_a_view_click_says_which_document_it_hit(self):
        body = _source("Gui/input_tools.py")
        body = body[body.index("\ndef _pointer("):]
        self.assertIn('info["view_document"], info["raised_view"] = document.Name, raised', body)


# -- BUG-4129 ------------------------------------------------------------------------------------------------


class _Record:
    def __init__(self, owner):
        self.owner = owner


class _Catalog:
    def __init__(self, records, errors=()):
        self.records, self.errors = tuple(records), tuple(errors)


class RestartOffersTheHungWindow4129(unittest.TestCase):
    def test_the_flag_names_the_hung_window(self):
        self.assertEqual(recovery_dialog.read_restart_flag("1795900000.5 124796"), 124796)
        self.assertEqual(recovery_dialog.read_restart_flag("1795900000.5"), 0)   # an older build's flag
        self.assertEqual(recovery_dialog.read_restart_flag(""), 0)
        self.assertEqual(recovery_dialog.read_restart_flag("x y"), 0)

    def test_only_the_hung_windows_checkpoints_are_forced(self):
        catalog = _Catalog([_Record("124796:1795"), _Record("11:1"), _Record("1247960:2"), _Record(None)], ["e"])
        shown, automatic = recovery_dialog.restart_offer(catalog, 124796)
        self.assertFalse(automatic)
        self.assertEqual([r.owner for r in shown.records], ["124796:1795"])
        self.assertEqual(shown.errors, ("e",))

    def test_no_checkpoint_of_the_hung_window_means_a_quiet_start(self):
        catalog = _Catalog([_Record("11:1")] * 670)
        shown, automatic = recovery_dialog.restart_offer(catalog, 124796)
        self.assertIs(shown, catalog)
        self.assertTrue(automatic)

    def test_restart_writes_the_pid_into_the_flag(self):
        self.assertIn('handle.write("%s %d" % (time.time(), pid))', _source("Gui/native_stacks.py"))

    def test_install_passes_the_hung_pid(self):
        text = _source("Gui/recovery_dialog.py")
        self.assertIn("hung = _consume_restart_flag()", text)
        self.assertIn("discover_pending_recovery(automatic=hung is None, hung_pid=hung or None)", text)


def _doc(name, payload, file_name=""):
    return types.SimpleNamespace(Name=name, Label=name, FileName=file_name,
                                 saveCopy=lambda path: Path(path).write_bytes(payload))


class ClosedDocumentsRetireTheirCheckpoints4132(unittest.TestCase):
    def test_a_clean_close_retires_this_windows_checkpoints(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "recovery"
            store = RecoveryStore(root, owner="10:1", alive=lambda token: False)
            doc = _doc("Scratch", b"work")
            store.checkpoint(doc)
            second = store.checkpoint(doc)
            self.assertEqual(store.retire_closed(doc), 2)
            restarted = RecoveryStore(root, owner="20:1", alive=lambda token: False)
            self.assertEqual(restarted.pending().records, ())     # the next start offers nothing
            self.assertTrue(restarted.verify(second).is_file())   # the payload stays on disk
            self.assertEqual(store.retire_closed(doc), 0)          # ownership is gone after the close

    def test_a_crash_or_hang_keeps_them(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "recovery"
            store = RecoveryStore(root, owner="10:1", alive=lambda token: False)
            record = store.checkpoint(_doc("Lost", b"unsaved work"))
            # The window died (TerminateProcess on a hang restart, or a crash): no close ever reached the store.
            restarted = RecoveryStore(root, owner="20:1", alive=lambda token: False)
            self.assertEqual([r.file for r in restarted.pending().records], [record.file])

    def test_checkpoints_adopted_from_an_earlier_session_stay(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / "model.foamcad"
            source.write_bytes(b"same")
            os.utime(source, ns=(100, 100))
            root = folder / "recovery"
            RecoveryStore(root, owner="10:1", clock_ns=lambda: 200).checkpoint(_doc("Model", b"same", str(source)))
            later = RecoveryStore(root, owner="20:1", alive=lambda token: False)
            reopened = types.SimpleNamespace(Name="Model", Label="Model", FileName=str(source))
            self.assertEqual(later.associate_source(reopened), 1)
            self.assertEqual(later.retire_closed(reopened), 0)

    def test_the_document_close_slot_retires(self):
        calls = []
        observer = HistoryObserver(lambda _doc: None, lambda _doc: None, lambda _facade: None,
                                   recovery_store=types.SimpleNamespace(
                                       retire_closed=lambda document: calls.append(("retire", document)),
                                       forget=lambda document: calls.append(("forget", document))))
        document = types.SimpleNamespace(Name="Closed", Restoring=False)
        observer.slotDeletedDocument(document)
        self.assertEqual(calls, [("retire", document)])


if __name__ == "__main__":
    unittest.main()
