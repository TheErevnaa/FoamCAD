# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W6 lane OD-A2: the OD-A follow-ups (pure CPython).

BUG-3283 (a Body Pad / Pocket hides its profile), the tapped Hole on the Body path (BUG-3023 follow-up),
BUG-3284 (Print to PDF is FoamCAD's form, no OS file dialog) and BUG-3285 (bug902_shell uses the current
named-view API). Each case was written to fail on the lane base f6c3e062be.
Run: python -m unittest discover -s Test -p "test_od_a2_followups.py"
"""

from __future__ import annotations

import sys
import types
import unittest
import unittest.mock
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_MODULE))

from foamcad.cad import partdesign  # noqa: E402


class _Shape:
    def __init__(self, volume):
        self.Volume = volume
        self.Solids = [object()] if volume else []


class _Body:
    Name = "Body"

    def __init__(self):
        self.Shape = _Shape(0.0)
        self.added = []

    def addObject(self, obj):  # noqa: N802 - FoamCAD API
        self.added.append(obj)
        self.Shape = _Shape(1000.0)  # the feature added material


class _Doc:
    def addObject(self, type_id, name):  # noqa: N802 - FoamCAD API
        return types.SimpleNamespace(TypeId=type_id, Name=name, PropertiesList=[])


class Bug3283ProfileHidden(unittest.TestCase):
    """A PartDesign profile feature hides the sketch it consumed, as the stock PartDesign tools do."""

    def _add(self, kind="pad"):
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(params={}, command_id="CAD." + kind.upper()),
                                    modified=[], created=[], warnings=[])
        profile = types.SimpleNamespace(Name="S", Visibility=True)
        with unittest.mock.patch.multiple(partdesign, _doc=lambda c: _Doc(), apply_end_condition=lambda *a, **k: None,
                                          _custom_direction=lambda *a: None, _recompute=lambda *a: None,
                                          _record=lambda *a: None):
            partdesign.add_feature(ctx, _Body(), "PartDesign::Pad", "Pad", profile, kind, "length")
        return ctx, profile

    def test_the_profile_is_hidden(self):
        ctx, profile = self._add()
        self.assertFalse(profile.Visibility)
        self.assertIn("S", [ref.identifier for ref in ctx.modified])


class TappedHoleBodyDefault(unittest.TestCase):
    """The Hole tool's Body box covers Tapped (its panel always sends the thread): MCP takes the Body path too."""

    def test_a_tapped_hole_with_its_thread_takes_the_body(self):
        base = dict(face="Face6", diameter=5)
        self.assertTrue(partdesign.hole_body_by_default(dict(base, hole_type="tapped", thread="M6x1.0")))
        self.assertTrue(partdesign.hole_body_by_default(dict(base, threaded=True, thread="M6")))
        self.assertTrue(partdesign.hole_wanted(dict(base, hole_type="tapped", thread="M6x1.0")))

    def test_what_stays_on_the_part_hole(self):
        base = dict(face="Face6", diameter=5, hole_type="tapped", thread="M6x1.0")
        self.assertFalse(partdesign.hole_body_by_default(dict(base, thread="")))  # no thread to size the tap
        self.assertFalse(partdesign.hole_body_by_default(dict(base, body=False)))
        self.assertFalse(partdesign.hole_body_by_default(dict(base, hole_type="pipe_tap", thread="G1/4")))
        self.assertFalse(partdesign.hole_body_by_default(dict(base, end_condition="up_to_surface")))


class Bug3285ShellCheckApi(unittest.TestCase):
    """bug902_shell_gui_check reads the saved view from the camera store; named_views has no load() any more."""

    def test_the_check_uses_the_camera_store(self):
        source = (_HERE / "bug902_shell_gui_check.py").read_text(encoding="utf-8")
        self.assertNotIn("named_views.load(", source)
        self.assertIn("camera_ops.load_store(doc)", source)
        self.assertNotIn("def load(", (_MODULE / "Gui" / "named_views.py").read_text(encoding="utf-8"))

    def test_the_check_answers_print_to_pdf_through_the_form(self):
        source = (_HERE / "bug902_shell_gui_check.py").read_text(encoding="utf-8")
        self.assertIn('native_tasks.run_command("Std_PrintPdf")', source)


class FrameChipBackgroundWindow(unittest.TestCase):
    """bug902 r3: the frame chip read "frames: no view" on a spreadsheet page while another window was in front."""

    def test_the_chip_reads_the_current_subwindow_not_only_an_active_one(self):
        src = (_MODULE / "Gui" / "frame_sampler.py").read_text(encoding="utf-8")
        self.assertIn("current_tab(mdi)", src)  # BUG-5114: currentSubWindow() can be None as well
        self.assertNotIn("mdi.activeSubWindow()", src)

