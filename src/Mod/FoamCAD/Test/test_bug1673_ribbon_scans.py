# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673: a click on a 2000-occurrence assembly re-tests the ribbon's commands (four passes per selection
change). Two probes walked the whole document each time (sampled on ERE-3, about 50 ms of a 150 ms click):

- the scene toggles' ``fx.scene_object`` read every object's PropertiesList; the Name prefix now goes first;
- Show hidden / Invert visibility asked each of a linked source's ~500 links whether it consumes the source before
  rejecting the source for being linked; the cheap rejection now goes first.

The answers do not change. Plain CPython, FoamCAD faked."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import test_visibility_invert as base  # noqa: E402  (installs the FoamCAD fakes)
setUpModule, tearDownModule = base._STUBS.install, base._STUBS.remove  # BUG-2453: base's fakes, while this runs

from foamcad.facade import dispatch  # noqa: E402
from foamcad.scene import fx  # noqa: E402
from foamcad.scene import model as m  # noqa: E402

display = base.display


class _Counted(SimpleNamespace):
    reads = 0

    @property
    def PropertiesList(self):  # noqa: N802 - FoamCAD API
        type(self).reads += 1
        return [key for key in vars(self) if key[0].isupper()]


class SceneLookup(unittest.TestCase):
    def doc(self):
        _Counted.reads = 0
        objects = [_Counted(Name="Occ%05d" % i, TypeId="App::Link") for i in range(2000)]
        objects.insert(7, _Counted(Name=m.SCENE_OBJECT, **{m.TYPE_PROPERTY: m.TYPE_SCENE}))
        objects.insert(9, _Counted(Name=m.LIGHT_OBJECT, **{m.TYPE_PROPERTY: m.TYPE_LIGHT}))
        objects.insert(11, _Counted(Name=m.LIGHT_OBJECT + "001", **{m.TYPE_PROPERTY: m.TYPE_LIGHT}))
        objects.append(_Counted(Name="FoamCADLightish"))  # a name is not a type
        return SimpleNamespace(Objects=objects)

    def test_only_scene_named_objects_are_read(self):
        doc = self.doc()
        self.assertEqual(fx.scene_object(doc).Name, m.SCENE_OBJECT)
        self.assertEqual([o.Name for o in fx.light_objects(doc)], [m.LIGHT_OBJECT, m.LIGHT_OBJECT + "001"])
        self.assertLess(_Counted.reads, 20)  # the 4 scene-named objects; before: 2004 per call

    def test_no_scene_object(self):
        doc = SimpleNamespace(Objects=[_Counted(Name="Box")])
        self.assertIsNone(fx.scene_object(doc))

    def test_a_document_finds_them_by_name_without_listing_its_objects(self):
        import re

        everything = self.doc().Objects

        class Doc:
            @property
            def Objects(self):  # noqa: N802 - FoamCAD API
                raise AssertionError("listed every object")

            def findObjects(self, Name):  # noqa: N802,N803 - FoamCAD API (C++ regex search on the Name)
                return [o for o in everything if re.search(Name, o.Name)]

        self.assertEqual(fx.scene_object(Doc()).Name, m.SCENE_OBJECT)
        self.assertEqual([o.Name for o in fx.light_objects(Doc())], [m.LIGHT_OBJECT, m.LIGHT_OBJECT + "001"])


class _FilteringDoc(base._Doc):
    def findObjects(self, type_name):  # noqa: N802 - FoamCAD API
        return [o for o in self.Objects if o.TypeId == type_name]


class LinkedSources(unittest.TestCase):
    def doc(self, extra=()):
        assembly = base._Obj("Assembly", type_id="Assembly::AssemblyObject", container="App::Part")
        sources = [base._Obj("Rep%d" % i, visible=False) for i in range(4)]
        links = []
        for i in range(2000):
            link = base._Obj("Occ%05d" % i, type_id="App::Link")
            link.InList.append(assembly)
            sources[i % 4].InList.append(link)
            links.append(link)
        return _FilteringDoc(*(sources + [assembly] + links + list(extra)))

    def test_linked_sources_are_rejected_before_the_top_level_test(self):
        doc = self.doc()
        with mock.patch.object(dispatch, "_consumes", wraps=dispatch._consumes) as consumes:
            self.assertFalse(display.has_visibility_group(doc))
            self.assertFalse(display.has_visibility_group(doc, hidden_only=True))
        self.assertEqual(consumes.call_count, 0)  # before: every link of every source, each probe

    def test_a_body_beside_them_still_counts(self):
        doc = self.doc(extra=[base._Obj("Loose", visible=False)])
        self.assertTrue(display.has_visibility_group(doc))
        self.assertTrue(display.has_visibility_group(doc, hidden_only=True))
        self.assertEqual(display.visibility_groups(doc), ([], ["Loose"]))


class TickPassIsSliced(unittest.TestCase):
    def test_the_tick_after_a_selection_asks_the_trigger(self):
        # R30 part B (ERE-3): the 350 ms tick after a selection change ran the whole pass in one go (60-70 ms at
        # 2,000 lightweight bodies) inside the next click; with the ribbon off the click p95 was 133 ms, not 366
        source = (HERE.parent / "Gui" / "ribbon.py").read_text(encoding="utf-8").replace("\r\n", "\n")
        body = source.split("def _sync_active_tab(widget):", 1)[1].split("\ndef ", 1)[0]
        first = body.split("release_find_command_key()", 1)[0]
        self.assertIn("trigger = _REFRESH_TRIGGER[0]", first)
        self.assertIn("trigger.request()", first)
        self.assertIn("else:\n        _refresh_button_actions()", first)  # only before the trigger is installed

    def test_the_frame_warmer_leaves_the_click_turn(self):
        # the face-frame warmer's 10 ms slices ran inside the clicks too (about 20 ms a click, run 4 probe p2s1)
        source = (HERE.parent / "Gui" / "statusbar.py").read_text(encoding="utf-8").replace("\r\n", "\n")
        warmer = source.split("class _FrameWarmer:", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("INTERVAL_MS = 16", warmer)
        self.assertIn("_FRAME_PRODUCTS = 1_000_000", source)
        self.assertIn("min(_FRAME_CHUNK, _FRAME_PRODUCTS // (3 * len(cloud)))", source)


if __name__ == "__main__":
    unittest.main()
