# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PB: the pure parts of the panel rows PN04-PN08, PN11-PN19, PN22-PN23 and SC19 / PF08 / PF29.

The widgets themselves are driven by Test/p28_pb_panels_gui_check.py in a live FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.scene import model as m  # noqa: E402
from Gui.scene_fx import light_card as card  # noqa: E402
from Gui.scene_fx import panels  # noqa: E402
from Gui.scene_fx import pb_floating as fl  # noqa: E402
from Gui.scene_fx import pb_scene as ps  # noqa: E402

class LightCardTests(unittest.TestCase):
    """PN11-PN15, PN18: the reference card's size, place, burst and dial (PN16/17/19: test_p28_pa_lights)."""

    def test_size_place_and_burst(self):
        self.assertEqual((card.WIDTH, card.TOP, card.MARGIN, card.COMMIT_MS), (330, 150, 14, 700))
        self.assertEqual(card.card_origin(1000), (1000 - 330 - 14, 150))
        self.assertEqual(card.card_origin(200), (14, 150))
        self.assertEqual(card.HINT, "Double click for every option")

    def test_steps_aside_of_a_floating_panel(self):
        self.assertEqual(card.step_aside((600, 150, 330, 200), (700, 100, 300, 500)), 700 - 330 - 14)
        self.assertEqual(card.step_aside((100, 150, 330, 200), (700, 100, 300, 500)), 100)

    def test_compass_dial_round_trip(self):
        for azimuth in (0.0, 90.0, 135.0, 270.0, 359.0):
            self.assertEqual(card.dial_azimuth(card.dial_value(azimuth)), azimuth)
        self.assertEqual(card.dial_value(0.0), 180)


class ScenePanelTests(unittest.TestCase):
    """PN04, PN06-PN08 and the first open (SC14 with SC18)."""

    def test_hidden_keys(self):
        self.assertEqual(set(panels.hidden_keys({})), set(panels.SHADOW_DETAIL + panels.AO_DETAIL))
        self.assertEqual(panels.hidden_keys({"shadows": True, "ambient_occlusion": True}), [])
        self.assertEqual(panels.hidden_keys({"shadow_catcher": True}), list(panels.AO_DETAIL))
        keys = {f.key for f in m.SCENE_FIELDS}
        self.assertTrue(set(panels.SHADOW_DETAIL + panels.AO_DETAIL) <= keys)

    def test_info_chips(self):
        slot = m.LightSlot if hasattr(m, "LightSlot") else None
        make = (lambda **k: slot(**k)) if slot else (lambda **k: SimpleNamespace(**k))
        slots = [make(name="A", kind=m.KIND_DIRECTIONAL, on=True, cast_shadows=True),
                 make(name="B", kind=m.KIND_POINT, on=True, cast_shadows=True),
                 make(name="C", kind=m.KIND_SPOT, on=False, cast_shadows=True)]
        self.assertEqual(panels.info_chips(slots, True),
                         [("Lights on", "2 of 3", "none"), ("Shadow casters", "1", "ok")])
        self.assertEqual(panels.info_chips(slots[1:], True)[1], ("Shadow casters", "none: no shadows", "warn"))
        self.assertEqual(panels.info_chips(slots[1:], False)[1], ("Shadow casters", "0", "none"))

    def test_ao_radius_maximum(self):
        self.assertEqual(panels.ao_radius_maximum(100.0), 50.0)
        self.assertEqual(panels.ao_radius_maximum(0.0), 0.5)
        self.assertEqual(panels.AUTO_TEXT, "Auto")

    def test_first_open_base_has_the_switches_off(self):
        current = {f.key: f.default for f in m.SCENE_FIELDS}
        base = panels.implicit_base(current)
        self.assertFalse(base["shadows"] or base["ambient_occlusion"] or base["shadow_catcher"])
        params = panels.changed_params(m.SCENE_FIELDS, dict(current), base)
        self.assertEqual(params, {"shadows": True, "ambient_occlusion": True})

    def test_preview_properties(self):
        values = {"shadows": True, "shadow_darkness": 0.7, "ao_radius": 3.0, "while_navigating": m.NAV_KEEP,
                  "reset": "No"}
        out = panels.preview_properties(values)
        self.assertEqual(out, {"Shadows": True, "ShadowDarkness": 0.7, "AORadius": 3.0,
                               "WhileNavigating": m.NAV_KEEP})

    def test_hint_and_actions(self):
        self.assertEqual(panels.SCENE_HINT, "Done keeps the changes, Cancel puts everything back as it was.")
        self.assertEqual([a for a, _ in panels.SCENE_ACTIONS], ["rig:three", "rig:studio", "rig:sun", "turntable"])


class FloatingPanelTests(unittest.TestCase):
    """PN22, PN23, PF34: the floating property view's decisions."""

    def test_modes(self):
        self.assertEqual(fl.mode_of("Rolled up"), "Rolled up")
        self.assertEqual(fl.mode_of("Sideways"), "Fixed")
        self.assertEqual([fl.next_mode(x) for x in m.PANEL_VISIBILITIES], ["Rolled up", "Autohide", "Fixed"])
        self.assertEqual((fl.HIDE_DELAY_MS, fl.GRACE_MS), (1500, 3000))

    def test_easing_and_time(self):
        self.assertEqual(len(m.PANEL_EASINGS), 8)
        self.assertEqual(fl.easing_of("OutBack"), "OutBack")
        self.assertEqual(fl.easing_of("Bounce"), "OutQuart")
        self.assertEqual((fl.anim_ms(-5), fl.anim_ms(5000), fl.anim_ms("x")), (0, 2000, 200))

    def test_geometry_round_trip(self):
        self.assertEqual(fl.parse_geometry(""), fl.DEFAULT_GEOMETRY)
        self.assertEqual(fl.parse_geometry("1,2,3"), fl.DEFAULT_GEOMETRY)
        self.assertEqual(fl.parse_geometry("10,20,300,400"), (10, 20, 300, 400))
        self.assertEqual(fl.geometry_text(10, 20, 300, 400, 1200), "10,20,300,400")
        right = fl.geometry_text(800, 20, 300, 400, 1200)
        self.assertEqual(right, "-101,20,300,400")
        self.assertEqual(fl.placed(fl.parse_geometry(right), 1200, 900), (800, 20, 300, 400))
        self.assertEqual(fl.placed((-16, 16, 340, 560), 1000, 400), (1000 - 16 - 340 + 1, 0, 340, 400))
        self.assertEqual(fl.placed((0, 0, 50, 50), 1000, 800)[2:], fl.MIN_SIZE)

    def test_tick(self):
        self.assertEqual(fl.tick("Fixed", inside=False, busy=False, outside_ms=5000), (None, 0))
        self.assertEqual(fl.tick("Rolled up", inside=True, busy=False, outside_ms=1400), (None, 0))
        self.assertEqual(fl.tick("Rolled up", inside=False, busy=True, outside_ms=1400), (None, 0))
        self.assertEqual(fl.tick("Rolled up", inside=False, busy=False, outside_ms=1300), (None, 1400))
        self.assertEqual(fl.tick("Rolled up", inside=False, busy=False, outside_ms=1400), ("roll", 0))
        self.assertEqual(fl.tick("Autohide", inside=False, busy=False, outside_ms=1400), ("slide", 0))

    def test_edges_selection_and_tasks(self):
        self.assertTrue(fl.at_edge("left", 0, 1000) and fl.at_edge("right", 997, 1000))
        self.assertFalse(fl.at_edge("right", 900, 1000))
        self.assertEqual(fl.side_of(800, 300, 1200), "right")
        self.assertTrue(fl.reveal_on_selection("Fixed", False, False))
        self.assertFalse(fl.reveal_on_selection("Autohide", False, False))
        self.assertTrue(fl.reveal_on_selection("Autohide", True, False))
        self.assertFalse(fl.reveal_on_selection("Fixed", True, True))
        self.assertEqual(fl.task_tab(True, True, False), "Task")
        self.assertEqual(fl.task_tab(True, False, True), "Properties")
        self.assertIsNone(fl.task_tab(True, True, True))
        self.assertIsNone(fl.task_tab(False, True, False))

    def test_preferences(self):
        p = m.PB_PREFERENCES
        self.assertEqual((p["FloatingPanel"], p["PanelVisibility"], p["AutoTask"], p["KeepOpenOnTask"],
                          p["ShowOnSelection"], p["PanelAnimMs"], p["PanelEasing"], p["PanelGeometry"]),
                         (False, "Fixed", True, True, True, 200, "OutQuart", ""))


class AutoSceneTests(unittest.TestCase):
    """SC19 / PF01 / PF05: which documents get the new-document scene; PF08 and PF29."""

    def test_new_document_rules(self):
        self.assertTrue(ps.new_document_wanted([]))
        self.assertTrue(ps.new_document_wanted(["PartDesign::Body", "App::Origin"]))
        self.assertFalse(ps.new_document_wanted(["Part::Box"]))
        self.assertFalse(ps.new_document_wanted([], file_name="a.foamcad"))
        self.assertFalse(ps.new_document_wanted([], auto_scene=False))
        self.assertFalse(ps.new_document_wanted([], temporary=True))
        self.assertFalse(ps.new_document_wanted([], has_gui=False))

    def test_opened_document_rules(self):
        self.assertFalse(ps.opened_document_wanted(has_scene=False))
        self.assertTrue(ps.opened_document_wanted(has_scene=False, auto_scene_on_open=True))
        self.assertFalse(ps.opened_document_wanted(has_scene=True, auto_scene_on_open=True))

    def test_created_document_route(self):
        # fix-Q (PF05): Python observers never get slotFinishRestoreDocument, so an opened file is recognised from
        # slotCreatedDocument once it is no longer being read
        self.assertFalse(hasattr(ps._Observer, "slotFinishRestoreDocument"))
        self.assertEqual(ps.created_document_route(restoring=True, file_name="a.foamcad"), "wait")
        self.assertEqual(ps.created_document_route(restoring=False, file_name="a.foamcad"), "opened")
        self.assertEqual(ps.created_document_route(restoring=False, file_name=""), "new")

    def test_a_model_foamcad_named_itself_is_new(self):
        """BUG-5117: New Project in an Erevnaa project got no scene, lights or grid."""
        def route(name, file_name):
            return ps.created_document_route(restoring=False, file_name=file_name, own_name=ps._CREATED.get(name, ""))

        with mock.patch.dict(ps._CREATED, {"Design_00": ""}, clear=True):
            self.assertEqual(route("Design_00", "p/Design_00.foamcad"), "opened")
            ps.file_name_given("Design_00", "p/Design_00.foamcad")
            self.assertEqual(route("Design_00", "p/Design_00.foamcad"), "new")
            self.assertEqual(route("Design_00", "p/Other.foamcad"), "opened")
            ps.file_name_given("Looked_at", "p/Looked_at.foamcad")  # its look is over: nothing may stay behind
            self.assertNotIn("Looked_at", ps._CREATED)

    def test_font_scale(self):
        self.assertEqual((ps.font_scale(1.2), ps.font_scale(9), ps.font_scale(0.1), ps.font_scale("x")),
                         (1.2, 2.0, 0.5, 1.0))
        self.assertEqual(m.FONT_SCALE_RANGE, (0.8, 1.4))

    def test_reference_import(self):
        stored = {"DefShadows": False, "DefWhileNavigating": "Pause AO", "StartRig": "Sun", "InViewPanel": False}
        out = ps.reference_values(stored.get)
        self.assertEqual(out, {"Shadows": False, "WhileNavigating": m.NAV_PAUSE_AO, "StartRig": "Sun",
                               "FloatingLightCard": False})
        for ours in ps.REFERENCE_KEYS.values():
            self.assertTrue(ours in m.GUI_PREFERENCES or ours in m.fields_by_name(m.SCENE_FIELDS), ours)

    def test_menu_text(self):
        self.assertEqual(ps.MENU_TEXT, "Display effects…")


if __name__ == "__main__":
    unittest.main()
