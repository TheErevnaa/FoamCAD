# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X5: the Publish tab defects W7-R-H-001, 002, 004, 005 and 007 at unit level.

The live half (buttons, panels, status bar) is Test/w7x5_publish_p24_gui_check.py.
"""

from __future__ import annotations

import os
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _app = types.ModuleType("FoamApp")
    _app.Console = SimpleNamespace(PrintMessage=lambda *a: None, PrintWarning=lambda *a: None,
                                   PrintError=lambda *a: None, PrintLog=lambda *a: None)
    _app.ActiveDocument = None
    _app.Version = lambda: ("1", "0", "0")
    _STUBS.stubs["FoamApp"] = _app
if "FoamGui" not in sys.modules:
    _gui = types.ModuleType("FoamGui")
    _gui.Selection = SimpleNamespace(getSelection=lambda: [])
    _gui.addCommand = lambda *a: None
    _gui.getMainWindow = lambda: None
    _STUBS.stubs["FoamGui"] = _gui

with _STUBS:
    from Gui import commands_publish as publish  # noqa: E402
    from Gui import commands_query as query_commands  # noqa: E402
    from Gui import panel_publish  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

from foamcad.cad.bim_ops import ifc_class  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402

WALL_CLASSES = ["Building Element Proxy", "Wall", "Wall Elemented Case", "Wall Standard Case", "Window"]


class IfcClassSpelling(unittest.TestCase):
    """W7-R-H-007: IFC Elements takes the schema spelling of a class as well as the BIM property's."""

    def test_schema_spelling_names_the_listed_class(self):
        self.assertEqual(ifc_class("IfcWallStandardCase", WALL_CLASSES, "W"), "Wall Standard Case")
        self.assertEqual(ifc_class("IfcWall", WALL_CLASSES, "W"), "Wall")

    def test_listed_spelling_case_and_spacing(self):
        self.assertEqual(ifc_class("Wall Standard Case", WALL_CLASSES, "W"), "Wall Standard Case")
        self.assertEqual(ifc_class("wall_standard_case", WALL_CLASSES, "W"), "Wall Standard Case")
        self.assertEqual(ifc_class("WALL", WALL_CLASSES, "W"), "Wall")

    def test_unknown_class_is_refused_with_examples(self):
        with self.assertRaises(GeometryError) as caught:
            ifc_class("IfcWallBogus", WALL_CLASSES, "W1")
        text = str(caught.exception)
        self.assertIn("'IfcWallBogus' is not an IFC class W1 accepts", text)
        self.assertIn("Wall Standard Case", text)

    def test_no_list_takes_the_value_as_given(self):
        self.assertEqual(ifc_class("IfcAnything", [], "W"), "IfcAnything")


class DefaultOutput(unittest.TestCase):
    """W7-R-H-002/004: the export panels open with somewhere to write."""

    def test_beside_a_saved_document(self):
        doc = SimpleNamespace(FileName=os.path.join("C:" + os.sep, "work", "Duct.foamcad"), Label="Duct")
        self.assertEqual(publish.default_output(doc), os.path.join("C:" + os.sep, "work", "Duct_package"))
        self.assertEqual(publish.default_output(doc, ".ifc"), os.path.join("C:" + os.sep, "work", "Duct.ifc"))

    def test_unsaved_document_goes_home(self):
        doc = SimpleNamespace(FileName="", Label="My model: v2")
        self.assertEqual(publish.default_output(doc, "_cfd_geometry"),
                         os.path.join(os.path.expanduser("~"), "My_model__v2_cfd_geometry"))

    def test_no_document(self):
        self.assertEqual(publish.default_output(None), os.path.join(os.path.expanduser("~"), "foamcad_package"))


class QueryNotice(unittest.TestCase):
    """W7-R-H-001: a query button says where its answer is."""

    def test_names_the_inspection(self):
        text = query_commands.query_notice("Revision Summary")
        self.assertIn("Revision Summary", text)
        self.assertIn("Inspect", text)
        self.assertTrue(text.endswith("\n"))


class SessionExecuteAnswersQueries(unittest.TestCase):
    """W7-R-H-001: session_execute with a QUERY.* id is answered as a query, never executed."""

    def _server(self, live):
        from foamcad.agent.mcp import Server
        server = Server(None)
        server.initialized = True
        server.live = live
        server.drop_gone_live = lambda: None
        return server

    @staticmethod
    def _call(server, name, arguments):
        reply = server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": name, "arguments": arguments}})
        return reply["result"]

    def test_query_id_goes_to_the_read_side(self):
        calls = []

        class Live:
            session_id = "s"

            def query(self, args):
                calls.append(("query", args))
                return {"status": "ANSWERED", "query_id": args["query_id"]}

            def execute(self, request, wait=True):
                calls.append(("execute", request))
                raise AssertionError("a query must not reach the mutation path")

        result = self._call(self._server(Live()), "session_execute", {
            "operation_id": "QUERY.REVISION_COMPARISON", "expected_revision": "r",
            "params": {"left": "rev_a", "right": "rev_b"}})
        self.assertFalse(result["isError"], result)
        self.assertEqual(result["structuredContent"]["status"], "ANSWERED")
        self.assertEqual(calls, [("query", {"query_id": "QUERY.REVISION_COMPARISON",
                                            "params": {"left": "rev_a", "right": "rev_b"}})])

    def test_refused_query_is_an_error(self):
        class Live:
            session_id = "s"

            def query(self, args):
                return {"status": "REFUSED", "refusal": {"message": "parameter 'left' is not a semantic ID"}}

        result = self._call(self._server(Live()), "session_execute", {
            "operation_id": "QUERY.REVISION_COMPARISON", "expected_revision": "r", "params": {"left": "x"}})
        self.assertTrue(result["isError"])

    def test_facade_names_a_query_as_a_query(self):
        from foamcad.facade.dispatch import Facade
        source = Path(sys.modules[Facade.__module__].__file__).read_text(encoding="utf-8")
        self.assertIn("is a read-only query, not an operation", source)


class ExportForSolverPassesTheFlag(unittest.TestCase):
    """W7-R-H-005: PUB.EXPORT_FOR_SOLVER hands require_fluid_volume to its PUB.CFD_GEOMETRY stage."""

    def test_flag_reaches_every_gated_stage(self):
        import tempfile

        from foamcad.cfd import solver_prep
        from foamcad.facade.envelope import OperationArtifact

        staged = {}

        def fake_stage(ctx, operation_id, params, handler):
            staged[operation_id] = dict(params)
            kind = {"PUB.VALIDATE_PACKAGE": "package_validation", "PUB.CFD_GEOMETRY": "cfd_geometry",
                    "PUB.PUBLISH_PACKAGE": "package"}[operation_id]
            ctx.artifacts.append(OperationArtifact(kind=kind, path="p", payload={
                "publishable": True, "summary": {}, "files": []}))

        with tempfile.TemporaryDirectory() as out:
            ctx = SimpleNamespace(command=SimpleNamespace(params={"output_dir": out, "require_fluid_volume": False}),
                                  artifacts=[], revision=SimpleNamespace(rev_id="rev_x"))
            original = solver_prep._stage
            solver_prep._stage = fake_stage
            try:
                solver_prep.export_for_solver(ctx)
            finally:
                solver_prep._stage = original
        for operation_id in ("PUB.VALIDATE_PACKAGE", "PUB.CFD_GEOMETRY", "PUB.PUBLISH_PACKAGE"):
            self.assertIs(staged[operation_id].get("require_fluid_volume"), False, operation_id)


class PublishOutcomeReachesTheStatusBar(unittest.TestCase):
    """BUG-3450 (P24-W7X5-001): a generator or package outcome is said in the status bar too, not only in the dock's
    state line, and a refusal is a warning there."""

    def _said(self, text):
        from unittest import mock
        results, messages, warnings = [], [], []
        state = SimpleNamespace(widget=None, set_result=lambda ok, t: results.append((ok, t)))
        with mock.patch.object(panel_publish.helpers, "user_message", messages.append),                 mock.patch.object(panel_publish.helpers, "user_warning", warnings.append):
            proxy = panel_publish._StatusProxy(state)
            proxy.setText(text)
        return proxy, results, messages, warnings

    def test_a_written_package_is_a_status_bar_message(self):
        proxy, results, messages, warnings = self._said("package written to C:/out/pkg")
        self.assertEqual(results, [(True, "package written to C:/out/pkg")])
        self.assertEqual(len(messages), 1)
        self.assertIn("package written to C:/out/pkg", messages[0])
        self.assertEqual(warnings, [])
        self.assertEqual(proxy.text(), "package written to C:/out/pkg")

    def test_a_refusal_is_a_status_bar_warning_naming_the_reason(self):
        _proxy, results, messages, warnings = self._said("refused: 1 blocking finding (open edges)")
        self.assertEqual(results[0][0], False)
        self.assertEqual(messages, [])
        self.assertIn("open edges", warnings[0])


if __name__ == "__main__":
    unittest.main()
