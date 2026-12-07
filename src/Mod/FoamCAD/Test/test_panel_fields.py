# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 0-D: the panel field recorder's pure half (Test/harness/panel_fields.py), without FoamCAD."""
from __future__ import annotations

import enum
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import panel_fields as pf  # noqa: E402


@dataclass
class Q:
    value: float
    unit: str


class Mode(str, enum.Enum):
    EXECUTE = "execute"


class PlainTest(unittest.TestCase):
    def test_quantity_enum_and_nesting(self):
        self.assertEqual(pf.plain({"d": Q(7, "mm"), "faces": ("Face6",), "m": Mode.EXECUTE}),
                         {"d": [7.0, "mm"], "faces": ["Face6"], "m": "execute"})

    def test_same_value(self):
        self.assertTrue(pf.same_value("7 mm", [7.0, "mm"]))
        self.assertTrue(pf.same_value("7,0 mm", 7))
        self.assertTrue(pf.same_value("Add", "add"))
        self.assertFalse(pf.same_value("7 mm", [8.0, "mm"]))
        self.assertFalse(pf.same_value(True, 1.0))


class ReportTest(unittest.TestCase):
    FIELDS = [
        {"field": "distance", "label": "Distance", "kind": "spin", "value": "7 mm", "enabled": True, "visible": True},
        {"field": "distance", "label": "", "kind": "combo", "value": "mm", "enabled": True, "visible": True},
        {"field": "draft", "label": "Draft", "kind": "spin", "value": "0 deg", "enabled": True, "visible": False},
        {"field": "result_policy", "label": "Result", "kind": "combo", "value": "Add", "enabled": True,
         "visible": True},
        {"label": "Done", "kind": "button", "value": None},
    ]
    VALUES = {"distance": [7.0, "mm"], "draft": [0.0, "deg"], "result_policy": "merge", "body_name": "Pulled"}
    PARAMS = {"distance": [7.0, "mm"], "faces": ["Face6"], "base": "Box", "result_policy": "merge",
              "component_name": "Pulled"}

    def test_name_then_value_match(self):
        report = pf.field_report(self.FIELDS, self.VALUES, self.PARAMS)
        rows = {r["field"]: r for r in report["rows"]}
        self.assertEqual(rows["distance"]["matched_by"], "name")
        self.assertEqual(rows["distance"]["value_sent"], [7.0, "mm"])
        self.assertEqual(rows["result_policy"]["facade_key"], "result_policy")
        self.assertEqual(rows["body_name"]["facade_key"], "component_name")  # by value; a hidden form value
        self.assertEqual(rows["body_name"]["matched_by"], "value")
        self.assertIsNone(rows["draft"]["facade_key"])
        self.assertEqual(report["fields_not_sent"], ["draft"])
        self.assertEqual(sorted(report["keys_without_field"]), ["base", "faces"])
        self.assertEqual(len(report["rows"]), 4)  # the unit combo is the same field; the button is not a field

    def test_ambiguous_value_is_not_guessed(self):
        report = pf.field_report([{"field": "a"}, {"field": "b"}], {"a": 5.0, "b": 5.0}, {"x": 5.0, "y": 5.0})
        self.assertEqual(report["fields_not_sent"], ["a", "b"])

    def test_nothing_sent(self):
        report = pf.field_report(self.FIELDS, self.VALUES, None)
        self.assertEqual(report["sent"], {})
        self.assertIn("distance", report["fields_not_sent"])

    def test_table_has_every_row(self):
        text = pf.format_table(pf.field_report(self.FIELDS, self.VALUES, self.PARAMS))
        self.assertIn("component_name", text)
        self.assertIn("(no field)", text)
        self.assertEqual(len(text.splitlines()), 1 + 4 + 2)


class RecorderFilterTest(unittest.TestCase):
    def test_commits_and_previews(self):
        rec = pf.Recorder()
        rec._log("preview", "DIRECT.PULL.PLANAR", "preview", "gui", {"distance": Q(3, "mm")})
        mark = rec.mark()
        rec._log("command", "DIRECT.PULL.PLANAR", "execute", "gui", {"distance": Q(7, "mm")})
        rec._log("command", "CAD.PRIMITIVE.CREATE", "execute", "foamagent", {})
        self.assertEqual([c["params"]["distance"] for c in rec.commits()], [[7.0, "mm"]])
        self.assertEqual(len(rec.commits(mark)), 1)
        self.assertEqual(len(rec.previews()), 1)


    def test_a_rebuilt_copy_is_logged_once(self):
        rec = pf.Recorder()
        rec._log("command", "DIRECT.PULL.PLANAR", "execute", "gui", {"distance": Q(7, "mm")})
        rec._log("command", "DIRECT.PULL.PLANAR", "execute", "gui", {"distance": Q(7, "mm")})
        rec._log("command", "DIRECT.PULL.PLANAR", "execute", "gui", {"distance": Q(8, "mm")})
        self.assertEqual(len(rec.commits()), 2)
        self.assertEqual(rec.commits()[0]["copies"], 2)

    def test_a_copy_before_the_mark_does_not_hide_the_commit(self):
        rec = pf.Recorder()
        rec._log("command", "DIRECT.PULL.PLANAR", "execute", "gui", {"distance": Q(7, "mm")})  # built at preview
        mark = rec.mark()
        rec._log("command", "DIRECT.PULL.PLANAR", "execute", "gui", {"distance": Q(7, "mm")})  # sent at Enter
        self.assertEqual(len(rec.commits(mark)), 1)

    def test_a_preview_build_is_never_a_commit(self):  # BUG-3052 / BUG-3140 (fixed by BUG-3057)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from foamcad.facade.envelope import Actor, Command, Source
        rec = pf.Recorder()
        rec.install()
        try:
            # Gui.preview builds an EXECUTE-mode Command with a preview- key and runs it on a clone
            Command(command_id="DIRECT.PULL.PLANAR", actor=Actor.USER, source=Source.GUI, expected_revision="r",
                    idempotency_key="preview-abc", params={"distance": 3.0})
            Command(command_id="DIRECT.PULL.PLANAR", actor=Actor.USER, source=Source.GUI, expected_revision="r",
                    idempotency_key="gui-1", params={"distance": 7.0})
        finally:
            rec.uninstall()
        self.assertEqual([c["params"]["distance"] for c in rec.commits()], [7.0])
        self.assertEqual([c["via"] for c in rec.calls], ["preview_command", "command"])

    def test_a_camera_preview_is_logged_with_the_panel_field_names(self):  # BUG-3133
        import types
        from _module_stubs import patch_modules
        moved = []
        camera_view = types.ModuleType("Gui.camera_view")
        camera_view.apply_exact = lambda view, camera, aspect: moved.append(camera.eye)
        gui = types.ModuleType("Gui")
        gui.camera_view = camera_view
        with patch_modules({"Gui": gui, "Gui.camera_view": camera_view}):
            rec = pf.Recorder()
            rec._install_camera()
            camera = types.SimpleNamespace(eye=(34.5, 1.0, 2.0), target=(0.0, 0.0, 0.0), up=(0.0, 0.0, 1.0))
            camera_view.apply_exact("view", camera, 1.5)
            rec.uninstall()
            camera_view.apply_exact("view", camera, 1.5)
        self.assertEqual(moved, [(34.5, 1.0, 2.0)] * 2)  # the view still moves
        self.assertEqual(len(rec.previews()), 1)  # logged while installed only
        self.assertEqual(rec.previews()[0]["params"]["eye_x"], 34.5)
        self.assertEqual(rec.previews()[0]["command_id"], "CAD.CAMERA.SET")
        self.assertEqual(rec.commits(), [])


if __name__ == "__main__":
    unittest.main()
