# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 P29-175: CAD.REVOLVE project_axis (plain CPython). The geometry is p29_e_revolve_project_check.py."""

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from foamcad.cad import partdesign
from foamcad.facade.param_spec_p29e import SPEC_P29E

ROOT = Path(__file__).resolve().parents[1]


def _ctx(**params):
    return SimpleNamespace(command=SimpleNamespace(params=params))


class TestProjectAxisInput(unittest.TestCase):
    def test_declared_for_revolve_default_off(self):
        spec = SPEC_P29E["CAD.REVOLVE"]["project_axis"]
        self.assertIn("False", str(spec.default))

    def test_asks_for_the_body_path(self):
        self.assertTrue(partdesign.wanted(_ctx(project_axis=True)))
        self.assertFalse(partdesign.wanted(_ctx()))
        self.assertFalse(partdesign.wanted(_ctx(project_axis=False)))

    def test_feature_property_set_only_when_asked(self):
        source = (ROOT / "foamcad" / "cad" / "partdesign.py").read_text(encoding="utf-8")
        self.assertIn('if ctx.command.params.get("project_axis"):', source)
        self.assertIn("feature.ProjectAxis = True", source)


class TestRevolvePanelField(unittest.TestCase):
    def test_field_in_advanced_off_and_sent_only_when_ticked(self):
        tree = ast.parse((ROOT / "Gui" / "commands.py").read_text(encoding="utf-8"))
        revolve = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Revolve")
        text = ast.get_source_segment((ROOT / "Gui" / "commands.py").read_text(encoding="utf-8"), revolve)
        self.assertIn('OptionField("project_axis", "Project axis onto profile", "bool", False, group="Advanced"', text)
        self.assertIn('payload["project_axis"] = True', text)
        self.assertIn('project = values.pop("project_axis", False)', text)


if __name__ == "__main__":
    unittest.main()
