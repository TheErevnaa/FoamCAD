# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P7-NAT: the native-command broker (Gui/native_tasks.py) and the drop/open router (Gui/open_router.py).

Plain CPython: FoamApp, FoamGui, the scheduler hand-off and the Qt timer are stubs.
"""
import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "Gui"))
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import native_tasks as nt  # noqa: E402
import open_router as orr  # noqa: E402


class Obj:
    def __init__(self, label, type_id="Part::Feature", state=()):
        self.Label = label
        self.TypeId = type_id
        self.State = list(state)
        self.recomputed = 0

    def recompute(self):
        self.recomputed += 1
        self.State = [s for s in self.State if s != "Touched"]


class Doc:
    def __init__(self, name="D"):
        self.Name = name
        self.Label = name
        self.RecomputesFrozen = False
        self.Objects = []
        self.frozen_during = None


class Stubs:
    """Installs stubs on native_tasks and records what the broker did."""

    def __init__(self):
        self.doc = Doc()
        self.timers = []
        self.invoked = []
        self.ran = []
        self.dialog = False
        self.raise_in_command = False
        self.touch_on_run = None

        outer = self
        console = types.SimpleNamespace(PrintWarning=lambda m: outer.ran.append(("warn", m)))
        self.app = types.SimpleNamespace(
            ActiveDocument=self.doc, Console=console,
            listDocuments=lambda: {outer.doc.Name: outer.doc} if outer.doc is not None else {},
            setActiveDocument=lambda n: None)

        def run_command(name, *args):
            outer.ran.append(("run", name, outer.doc.RecomputesFrozen))
            if outer.raise_in_command:
                raise RuntimeError("boom")
            if outer.touch_on_run:
                outer.doc.Objects.append(outer.touch_on_run)
            return "ok"
        control = types.SimpleNamespace(activeDialog=lambda: outer.dialog)
        self.gui = types.SimpleNamespace(runCommand=run_command, Control=control)

    def install(self):
        self.saved = (nt.FoamApp, nt.FoamGui, nt._schedule, nt._invoke)
        nt.FoamApp, nt.FoamGui = self.app, self.gui
        nt._schedule = lambda ms, fn: self.timers.append(fn)
        nt._invoke = lambda: (lambda op, **kw: self.invoked.append((op, kw)) or "receipt")
        nt._pending.clear()
        return self

    def restore(self):
        nt.FoamApp, nt.FoamGui, nt._schedule, nt._invoke = self.saved
        nt._pending.clear()

    def fire(self):
        fns, self.timers = self.timers, []
        for fn in fns:
            fn()


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.s = Stubs().install()
        self.addCleanup(self.s.restore)
        self._env = {k: os.environ.pop(k, None) for k in ("FOAMCAD_EXECUTION", "FOAMCAD_NATIVE_TASKS")}
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) for k, v in self._env.items() if v is not None])
        # The mechanics are tested with the part family brokered; INLINE_FAMILIES keeps it stock in the product.
        inline, nt.INLINE_FAMILIES = nt.INLINE_FAMILIES, frozenset()
        self.addCleanup(lambda: setattr(nt, "INLINE_FAMILIES", inline))

    def test_family_table(self):
        self.assertEqual(nt.family_of("Std_Paste"), "edit")
        self.assertEqual(nt.family_of("Sketcher_LeaveSketch"), "sketch")
        self.assertEqual(nt.family_of("Part_Cut"), "part")
        self.assertEqual(nt.family_of("PartDesign_Pad"), "part")
        self.assertEqual(nt.family_of("Surface_Filling"), "part")
        for name in ("FoamCAD_Pull", "Draft_Line", "Arch_Wall", "Assembly_CreateJointFixed", "Std_Undo"):
            self.assertIsNone(nt.family_of(name), name)

    def test_deny_list_runs_inline(self):
        old = nt.NATIVE_INLINE
        nt.NATIVE_INLINE = frozenset({"Part_Cut"})
        self.addCleanup(lambda: setattr(nt, "NATIVE_INLINE", old))
        nt.run_command("Part_Cut")
        self.assertFalse(self.s.doc.RecomputesFrozen)
        self.assertEqual(self.s.timers, [])

    def test_inline_family_runs_stock(self):
        nt.INLINE_FAMILIES = frozenset({"part"})
        nt.run_command("Part_Cut")
        self.assertFalse(self.s.doc.RecomputesFrozen)
        self.assertEqual(self.s.timers, [])

    def test_unbrokered_command_is_untouched(self):
        self.assertEqual(nt.run_command("FoamCAD_Pull"), "ok")
        self.assertEqual(self.s.ran, [("run", "FoamCAD_Pull", False)])
        self.assertEqual(self.s.timers, [])

    def test_brokered_command_runs_frozen_then_one_recompute(self):
        self.s.touch_on_run = Obj("Cut", state=("Touched",))
        self.assertEqual(nt.run_command("Part_Cut"), "ok")
        self.assertEqual(self.s.ran, [("run", "Part_Cut", True)])  # frozen while the stock command ran
        self.assertTrue(self.s.doc.RecomputesFrozen)
        self.assertEqual(self.s.invoked, [])  # nothing submitted before the flush
        self.s.fire()
        self.assertFalse(self.s.doc.RecomputesFrozen)
        self.assertEqual([op for op, _kw in self.s.invoked], ["DOC.RECOMPUTE"])
        self.assertEqual(nt._pending, {})

    def test_nothing_touched_submits_nothing(self):
        nt.run_command("Std_Paste")
        self.s.fire()
        self.assertFalse(self.s.doc.RecomputesFrozen)
        self.assertEqual(self.s.invoked, [])

    def test_exception_unfreezes_and_reraises(self):
        self.s.raise_in_command = True
        with self.assertRaises(RuntimeError):
            nt.run_command("Part_Cut")
        self.assertFalse(self.s.doc.RecomputesFrozen)
        self.assertEqual(nt._pending, {})
        self.assertEqual(self.s.timers, [])

    def test_user_hold_rebuild_wins(self):
        self.s.doc.RecomputesFrozen = True
        nt.run_command("Part_Cut")
        self.assertTrue(self.s.doc.RecomputesFrozen)  # still the user's
        self.assertEqual(self.s.timers, [])
        self.assertEqual(nt._pending, {})

    def test_inline_execution_and_switch_pass_through(self):
        for var, value in (("FOAMCAD_EXECUTION", "inline"), ("FOAMCAD_NATIVE_TASKS", "0")):
            os.environ[var] = value
            try:
                nt.run_command("Part_Cut")
            finally:
                del os.environ[var]
            self.assertEqual(self.s.ran[-1], ("run", "Part_Cut", False), var)
        self.assertEqual(self.s.timers, [])

    def test_flush_waits_while_a_dialog_is_open(self):
        self.s.doc.Objects.append(Obj("Pad", state=("Touched",)))
        nt.run_command("PartDesign_Pad")
        self.s.dialog = True
        self.s.fire()
        self.assertTrue(self.s.doc.RecomputesFrozen)
        self.assertEqual(self.s.invoked, [])
        self.assertEqual(len(self.s.timers), 1)  # re-armed
        self.s.dialog = False
        self.s.fire()
        self.assertFalse(self.s.doc.RecomputesFrozen)
        self.assertEqual(len(self.s.invoked), 1)

    def test_flush_waits_while_a_draft_tool_runs(self):
        """BUG-3059: a running Draft tool is FoamApp.activeDraftCommand (FoamGui has none) and holds the flush."""
        self.s.doc.Objects.append(Obj("Pad", state=("Touched",)))
        nt.run_command("PartDesign_Pad")
        self.s.app.activeDraftCommand = object()
        self.s.gui.activeDraftCommand = None
        self.s.fire()
        self.assertTrue(self.s.doc.RecomputesFrozen)
        self.assertEqual(self.s.invoked, [])
        self.s.app.activeDraftCommand = None
        self.s.fire()
        self.assertFalse(self.s.doc.RecomputesFrozen)
        self.assertEqual(len(self.s.invoked), 1)

    def test_second_command_during_pending_flush_shares_the_freeze(self):
        self.s.doc.Objects.append(Obj("X", state=("Touched",)))
        nt.run_command("Part_Cut")
        nt.run_command("Part_Fuse")
        self.assertEqual(len(self.s.timers), 1)  # one flush, not two
        self.s.fire()
        self.assertEqual(len(self.s.invoked), 1)
        self.assertFalse(self.s.doc.RecomputesFrozen)

    def test_sketch_family_solves_its_own_sketch_inline(self):
        sketch = Obj("Sketch", "Sketcher::SketchObject", ("Touched",))
        other = Obj("Pad", "PartDesign::Pad", ("Touched",))
        self.s.doc.Objects += [sketch, other]
        nt.run_command("Sketcher_LeaveSketch")
        self.s.fire()
        self.assertEqual((sketch.recomputed, other.recomputed), (1, 0))
        self.assertEqual(len(self.s.invoked), 1)  # the downstream chain still goes to the pool

    def test_closed_document_drops_the_flush(self):
        nt.run_command("Part_Cut")
        self.s.doc_closed = self.s.doc
        self.s.doc = None
        self.s.fire()
        self.assertEqual(nt._pending, {})
        self.assertEqual(self.s.invoked, [])

    def test_hold_rebuild_toggled_during_pending_is_not_overwritten(self):
        self.s.doc.Objects.append(Obj("X", state=("Touched",)))
        nt.run_command("Part_Cut")
        self.s.doc.RecomputesFrozen = False  # the user released it meanwhile
        self.s.fire()
        self.assertEqual(self.s.invoked, [])

    def test_recompute_scheduled_submits_doc_recompute(self):
        self.assertEqual(nt.recompute_scheduled(), "receipt")
        self.assertEqual(self.s.invoked[0][0], "DOC.RECOMPUTE")
        self.assertIsNotNone(self.s.invoked[0][1]["then"])
        self.assertIsNone(nt.recompute_scheduled(None) if self.s.app.ActiveDocument is None else None)

    def test_refresh_is_the_facade_recompute(self):
        nt.run_command("Std_Refresh")
        self.assertEqual([op for op, _kw in self.s.invoked], ["DOC.RECOMPUTE"])
        self.assertEqual(self.s.ran, [])
        os.environ["FOAMCAD_EXECUTION"] = "inline"
        try:
            nt.run_command("Std_Refresh")
        finally:
            del os.environ["FOAMCAD_EXECUTION"]
        self.assertEqual(self.s.ran, [("run", "Std_Refresh", False)])

    def test_cut_is_an_edit_family_command(self):
        self.assertEqual(nt.family_of("Std_Cut"), "edit")

    def test_open_commands_go_to_the_router(self):
        calls = []
        fake = types.ModuleType("open_router")
        fake.open_dialog = lambda: calls.append("dialog") or 3
        saved = sys.modules.get("open_router")
        sys.modules["open_router"] = fake
        try:
            # run_command imports `.open_router` first and falls back to the flat name
            self.assertEqual(nt.run_command("Std_Open"), 3)
        except Exception:
            self.fail("Std_Open did not reach the router")
        finally:
            sys.modules["open_router"] = saved
        self.assertEqual(calls, ["dialog"])
        self.assertEqual(self.s.ran, [])  # the stock command was not started

    def test_the_ribbon_print_opens_the_foamcad_print_form(self):
        """BUG-3212: Std_Print from FoamCAD's buttons opens the print form an agent can answer."""
        calls = []
        fake = types.ModuleType("commands_views")
        fake.print_dialog = lambda: calls.append("print form") or 4
        saved = sys.modules.get("commands_views")
        sys.modules["commands_views"] = fake
        try:
            self.assertEqual(nt.run_command("Std_Print"), 4)
        finally:
            if saved is None:
                del sys.modules["commands_views"]
            else:
                sys.modules["commands_views"] = saved
        self.assertEqual(calls, ["print form"])
        self.assertEqual(self.s.ran, [])  # the stock command was not started

    def test_the_ribbon_print_to_pdf_opens_the_foamcad_pdf_form(self):
        """BUG-3284: Std_PrintPdf from FoamCAD's buttons opens the PDF form an agent can answer, not the OS dialog."""
        calls = []
        fake = types.ModuleType("commands_views")
        fake.pdf_dialog = lambda: calls.append("pdf form") or 5
        saved = sys.modules.get("commands_views")
        sys.modules["commands_views"] = fake
        try:
            self.assertEqual(nt.run_command("Std_PrintPdf"), 5)
        finally:
            if saved is None:
                del sys.modules["commands_views"]
            else:
                sys.modules["commands_views"] = saved
        self.assertEqual(calls, ["pdf form"])
        self.assertEqual(self.s.ran, [])  # the stock command was not started


class InCommandTests(unittest.TestCase):
    """BUG-3282: Std_Paste of the pavilion processes events while it restores the body; the ribbon's sync and an
    open form's context check ran inside it (~150-400 ms of a 430-640 ms turn). While a brokered command runs,
    ``in_command()`` is true and both skip that tick."""

    def setUp(self):
        self.s = Stubs().install()
        self.addCleanup(self.s.restore)
        self._env = {k: os.environ.pop(k, None) for k in ("FOAMCAD_EXECUTION", "FOAMCAD_NATIVE_TASKS")}
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) for k, v in self._env.items() if v is not None])
        self.seen = []
        run = self.s.gui.runCommand
        self.s.gui.runCommand = lambda name, *a: (self.seen.append(nt.in_command()), run(name, *a))[1]

    def test_true_only_while_the_command_runs(self):
        self.assertFalse(nt.in_command())
        nt.run_command("Std_Paste")
        self.assertEqual(self.seen, [True])
        self.assertFalse(nt.in_command())

    def test_false_again_after_a_failing_command(self):
        self.s.raise_in_command = True
        with self.assertRaises(RuntimeError):
            nt.run_command("Std_Paste")
        self.assertEqual(self.seen, [True])
        self.assertFalse(nt.in_command())

    def test_the_periodic_refreshes_skip_while_it_runs(self):
        def body(path, start):
            text = open(os.path.join(ROOT, "Gui", path), encoding="utf-8").read()
            begin = text.index(start)
            return text[begin:text.index("\n\n", begin)]
        tick = body("ribbon.py", "    def tick():")
        self.assertIn("if in_native_command():", tick.splitlines()[1])
        check = body("options_host.py", "    def check_context():")
        self.assertIn("if running[0] or in_native_command():", check.splitlines()[2])  # after the BUG-4713 line


class DraftHelpersTests(unittest.TestCase):
    """BUG-2746: the Draft lifecycle is installed before a command runs once DraftTools is loaded, by anyone."""

    def setUp(self):
        self.s = Stubs().install()
        self.addCleanup(self.s.restore)
        self.calls = []
        self.saved = (nt._install_draft, nt._DRAFT_HELPERS[0], sys.modules.get("DraftTools"))
        nt._install_draft = lambda: self.calls.append("install")
        nt._DRAFT_HELPERS[0] = False
        sys.modules.pop("DraftTools", None)

    def tearDown(self):
        nt._install_draft, nt._DRAFT_HELPERS[0] = self.saved[0], self.saved[1]
        if self.saved[2] is None:
            sys.modules.pop("DraftTools", None)
        else:
            sys.modules["DraftTools"] = self.saved[2]

    def test_nothing_before_draft_is_loaded(self):
        nt.run_command("Std_Undo")
        self.assertEqual(self.calls, [])

    def test_installed_once_when_another_module_loaded_draft(self):
        sys.modules["DraftTools"] = types.ModuleType("DraftTools")  # e.g. the BIM tab's start-up load
        nt.run_command("Draft_Stretch")
        nt.run_command("Draft_Line")
        self.assertEqual(self.calls, ["install"])
        self.assertEqual([r[1] for r in self.s.ran], ["Draft_Stretch", "Draft_Line"])

    def test_a_failed_install_still_runs_the_command(self):
        sys.modules["DraftTools"] = types.ModuleType("DraftTools")
        nt._install_draft = lambda: 1 / 0
        nt.run_command("Draft_Line")
        self.assertEqual(self.s.ran[-1][1], "Draft_Line")
        self.assertTrue(any(r[0] == "warn" and "Draft helpers" in r[1] for r in self.s.ran))


class RouterTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(orr.classify("a.FCStd"), "native")
        self.assertEqual(orr.classify("a.foamcad"), "native")
        for ext in ("step", "STP", "igs", "iges", "brep", "stl", "OBJ", "glb", "gltf"):
            self.assertEqual(orr.classify("x." + ext), "import", ext)
        self.assertEqual(orr.classify("a.dxf"), "other")

    def test_ops_match_the_facade_ops(self):
        self.assertEqual(sorted(set(orr.IMPORT_OPS.values())),
                         ["DOC.IMPORT.BREP", "DOC.IMPORT.GLTF", "DOC.IMPORT.IGES", "DOC.IMPORT.MESH", "DOC.IMPORT.OBJ",
                          "DOC.IMPORT.STEP", "DOC.IMPORT.STL"])
        source = open(os.path.join(ROOT, "foamcad", "facade", "footprint.py"), encoding="utf-8").read()
        for op in set(orr.IMPORT_OPS.values()):
            self.assertIn('"%s"' % op, source)

    def test_consumes_only_with_a_foreign_model(self):
        self.assertTrue(orr.consumes(["a.step"]))
        self.assertTrue(orr.consumes(["a.FCStd", "b.stl"]))
        self.assertFalse(orr.consumes(["a.FCStd", "b.foamcad"]))  # P6's open (and the stock hook) keep these
        self.assertFalse(orr.consumes(["a.dxf"]))
        self.assertFalse(orr.consumes([]))

    def test_open_paths_dispatch(self):
        opened, imported, native = [], [], []
        app = types.SimpleNamespace(openDocument=lambda p: opened.append(p))
        sess = types.ModuleType("open_session")
        sess.open_from_gui = lambda p: native.append(p) or p.endswith(".foamcad")
        sess.request_state = lambda p: "failed" if p == "taken.foamcad" else "pending"
        sess.take_request = lambda p: ("failed", "", p + " is open in another tab")
        saved = {k: sys.modules.get(k) for k in ("FoamApp", "open_session")}
        sys.modules["FoamApp"], sys.modules["open_session"] = app, sess
        old, old_say, said = orr.import_file, orr._say_refused, []
        old_wait, orr._report_failure = orr._report_failure, lambda p: None  # it waits for the queued open
        orr.import_file = lambda p, op: imported.append((p, op))
        orr._say_refused = said.append
        try:
            n = orr.open_paths(["a.foamcad", "b.FCStd", "c.step", "d.dxf", "taken.foamcad"])
        finally:
            orr.import_file, orr._say_refused, orr._report_failure = old, old_say, old_wait
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
        self.assertEqual(n, 5)
        self.assertEqual(native, ["a.foamcad", "b.FCStd", "taken.foamcad"])
        self.assertEqual(said, ["taken.foamcad is open in another tab"])  # BUG-4907
        self.assertEqual(opened, ["b.FCStd", "d.dxf"])  # the stepped open declined b.FCStd: stock open
        self.assertEqual(imported, [("c.step", "DOC.IMPORT.STEP")])


class MinibarTests(unittest.TestCase):
    def test_minibar_runs_commands_through_the_broker_and_only_foamcad_ones(self):
        import minibar

        source = open(os.path.join(ROOT, "Gui", "minibar.py"), encoding="utf-8").read()
        self.assertNotIn("FoamGui.runCommand", source)
        self.assertIn("native_tasks", source)
        rows = [row for table in list(minibar.ACTIONS.values()) for row in table] if isinstance(
            minibar.ACTIONS, dict) else []
        self.assertTrue(rows, "no minibar rows audited")
        for _label, command, _icon in rows:
            self.assertTrue(command.startswith("FoamCAD_"), command)
            self.assertIsNone(nt.family_of(command), command)  # a FoamCAD command is never brokered


class DynamicSiteTests(unittest.TestCase):
    """NF-052: the FoamGui.runCommand sites that take a variable command name reach only FoamCAD_* or view-only
    stock commands (or Std_Open / Std_Export / Std_Copy, which the broker or the ledger covers)."""

    FILES = ("assembly_tree.py", "commands_repair.py", "context_edit.py", "gestures.py", "options_host.py",
             "startpage.py", "structure.py", "toolguides.py", "toolmode.py", "viewport_menu.py", "onboarding.py")
    NATIVE = r"[\"']((?:Std|Sketcher|Part|PartDesign|Draft|Arch|BIM|Assembly|Surface|Spreadsheet)_\w+)[\"']"
    ALLOWED = {"Std_Open", "Std_Export", "Std_Copy", "Std_TreeSelection",  # TreeSelection: selection mode only
               "Std_Properties",  # BUG-5076: structure.py only listens to its action, to show the Properties dock
               "Std_Undo", "Std_Redo",  # BUG-3108/3092: toolmode runs the undo/redo chords through run_command
               "Assembly_ActivateAssembly"}  # PLAN-035 A1: the tree menu's Activate (ledger NF-047; sets the view's
    # active assembly, no recompute)

    def test_only_foamcad_or_view_only_names(self):
        import re
        import test_nonfacade_paths as gate

        audited = 0
        for name in self.FILES:
            with open(os.path.join(ROOT, "Gui", name), encoding="utf-8") as handle:
                text = handle.read()
            for command in set(re.findall(self.NATIVE, text)):
                audited += 1
                self.assertTrue(gate.is_view_only(command) or command in self.ALLOWED or nt.family_of(command),
                                "%s names the stock command %s: route it through native_tasks.run_command or "
                                "give it a ledger row" % (name, command))
        self.assertGreater(audited, 5)


if __name__ == "__main__":
    unittest.main()
