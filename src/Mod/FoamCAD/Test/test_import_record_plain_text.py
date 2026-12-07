# SPDX-License-Identifier: LGPL-2.1-or-later
"""ISSUE-26: the saved import record (L5-016) and plain status wording.

1. An import writes its report onto the first imported body, so Import Report
   can show it for a document reopened from FCStd; a native model says it was
   not imported instead of showing an empty panel.
2. Findings reach the status bar and panel headers in words
   (``The shape contains no solids``), not as ``GEOM.NO_SOLID: ...``; the code
   stays in the Report view, the details and Copy JSON.

Runs on plain CPython. The FCStd save/reopen round trip under FoamCADCmd is
`import_record_roundtrip_check.py`.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
_GUI = _MODULE / "Gui"
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_GUI))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})


def _stub_foamcad() -> None:
    if "FoamApp" not in sys.modules:
        foamcad = types.ModuleType("FoamApp")
        foamcad.Console = types.SimpleNamespace(
            PrintMessage=lambda *a: None, PrintWarning=lambda *a: None,
            PrintError=lambda *a: None, PrintLog=lambda *a: None)
        foamcad.ActiveDocument = None
        foamcad.Version = lambda: ("1", "0", "0")
        _STUBS.stubs["FoamApp"] = foamcad
    if "FoamGui" not in sys.modules:
        gui = types.ModuleType("FoamGui")
        gui.Selection = types.SimpleNamespace(getSelection=lambda: [])
        gui.addCommand = lambda *a: None
        gui.getMainWindow = lambda: None
        _STUBS.stubs["FoamGui"] = gui
    elif not hasattr(sys.modules["FoamGui"], "Selection"):
        sys.modules["FoamGui"].Selection = types.SimpleNamespace(getSelection=lambda: [])


_stub_foamcad()

with _STUBS:
    import result_text as rt  # noqa: E402
    from foamcad.prep import import_record  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Obj:
    """Enough of a DocumentObject for addProperty/setattr/PropertiesList."""

    def __init__(self, name):
        self.Name = name
        self.PropertiesList = ["Label"]

    def addProperty(self, kind, name, group, doc):  # noqa: N802 - FoamCAD API
        self.PropertiesList.append(name)
        setattr(self, name, "")

    def setPropertyStatus(self, name, status):  # noqa: N802 - FoamCAD API
        self.status = (name, status)


REPORT = {
    "path": "cube.step", "size_bytes": 1234, "objects": ["Cube"],
    "inventory": [{"entity": "Cube", "classification": "open_shell", "is_closed": False,
                   "is_valid": True, "solids": 0, "shells": 1, "faces": 5, "free_edges": 4,
                   "volume_mm3": 0.0, "area_mm2": 500.0,
                   "findings": [{"id": "GEOM.NO_SOLID", "severity": "warning",
                                 "explanation": "the shape contains no solids"}]}],
    "healing_proposal": [],
}


class TestPlainMessage(unittest.TestCase):
    def test_finding_code_is_dropped_and_sentence_capitalised(self):
        text = ("[FoamCAD]   GEOM.NO_SOLID: the shape contains no solids; it is a "
                "surface model.")
        self.assertEqual(rt.plain_message(text),
                         "The shape contains no solids; it is a surface model.")

    def test_operation_prefix_becomes_words(self):
        self.assertEqual(rt.plain_message("PREP.ANALYZE: unknown surface_quality ['x']"),
                         "Analyze: unknown surface_quality ['x']")
        self.assertEqual(rt.plain_message("DOC.IMPORT.STEP: cube.step was scaled"),
                         "Import step: cube.step was scaled")

    def test_plain_text_is_unchanged(self):
        self.assertEqual(rt.plain_message("[FoamCAD] Pull planar: done\n"), "Pull planar: done")
        self.assertEqual(rt.plain_message("Distance 5 mm"), "Distance 5 mm")

    def test_header_shows_warnings_in_words_and_details_keep_the_code(self):
        payload = {"artifacts": [{"kind": "diagnosis",
                                  "payload": {"findings": [{"id": "GEOM.NO_SOLID"}]}}],
                   "warnings": ["GEOM.NO_SOLID: the shape contains no solids"]}
        lines = rt.header_lines("Geometry Analysis", payload, "PREP.ANALYZE findings")
        self.assertEqual(lines, ["Geometry Analysis", "1 finding(s)",
                                 "The shape contains no solids", "Analyze findings"])
        self.assertNotIn("GEOM.", "\n".join(lines))
        self.assertIn("GEOM.NO_SOLID", rt.payload_json("Geometry Analysis", payload))

    def test_status_bar_and_inspect_summary_use_the_plain_wording(self):
        notify = (_GUI / "statusbar.py").read_text(encoding="utf-8")
        notify = notify[notify.index("def notify("):notify.index("def user_error(")]
        self.assertIn("prompt.setText(plain_message(text))", notify)
        query = (_GUI / "panel_query.py").read_text(encoding="utf-8")
        self.assertIn("tr('Warning: {warning}').format(warning=plain_message(warning))", query)


class TestImportRecord(unittest.TestCase):
    def test_record_round_trips_through_the_hidden_property(self):
        body, other = _Obj("Cube"), _Obj("Native")
        record = {"operation_id": "DOC.IMPORT.STEP", "path": "C:/x/cube.step",
                  "import_report": REPORT, "warnings": ["GEOM.NO_SOLID: no solids"]}
        import_record.attach(body, record)
        self.assertEqual(body.status, (import_record.PROPERTY, "Hidden"))
        doc = types.SimpleNamespace(Objects=[other, body])
        self.assertEqual(import_record.records(doc), [record])

    def test_native_model_has_no_record(self):
        doc = types.SimpleNamespace(Objects=[_Obj("Box")])
        self.assertEqual(import_record.records(doc), [])

    def test_import_handler_attaches_the_record(self):
        source = (_MODULE / "foamcad" / "prep" / "handlers.py").read_text(encoding="utf-8")
        body = source[source.index("def _import(ctx"):source.index("def import_step(")]
        self.assertIn("import_record.attach(imported[0]", body)


class TestImportReportForDocument(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from Gui import panel_document  # noqa: PLC0415

        cls.panels = panel_document

    def test_reopened_import_renders_its_saved_report(self):
        body = _Obj("Cube")
        import_record.attach(body, {"operation_id": "DOC.IMPORT.STEP",
                                    "path": "C:/x/cube.step", "import_report": REPORT,
                                    "warnings": ["GEOM.NO_SOLID: no solids"]})
        text = self.panels.document_import_report_text(types.SimpleNamespace(Objects=[body]))
        self.assertIn("File: C:/x/cube.step", text)
        self.assertIn("Cube: open_shell", text)
        self.assertIn("Imported 1 object(s), 1234 bytes", text)

    def test_native_document_says_it_was_not_imported(self):
        text = self.panels.document_import_report_text(types.SimpleNamespace(Objects=[_Obj("Box")]))
        self.assertEqual(text, "This document was not imported; there is no import report.")

    def test_no_document_keeps_the_empty_state(self):
        self.assertEqual(self.panels.document_import_report_text(None),
                         self.panels.IMPORT_REPORT_EMPTY)

    def test_toggle_reads_the_record_for_a_different_document(self):
        source = (_GUI / "panel_document.py").read_text(encoding="utf-8")
        toggle = source[source.index("def toggle_import_report("):
                        source.index("IMPORT_REPORT_NOT_IMPORTED =")]
        self.assertIn("document_import_report_text(doc)", toggle)


if __name__ == "__main__":
    unittest.main()
