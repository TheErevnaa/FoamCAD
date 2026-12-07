# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3072: the shared live-check helper ``Test/p24_live.py`` brings a field into view and types only into a focused
editor. Scripted MCP replies; no FoamCAD process."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock()})
with _STUBS:
    import p24_live as L  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def field(key=None, rect=(8, 100, 200, 24), visible=True, label="", text=None):
    return {"field": key, "rect": list(rect), "visible": visible, "label": label, "text": text}


FOOTER = [field(label="Keep tool open", rect=(4, 300, 267, 20)), field(label="Done", text="Done", rect=(4, 322, 133, 24)),
          field(label="Cancel", text="Cancel", rect=(139, 322, 132, 24)),
          field(label="Dimension to drag", rect=(4, 26, 267, 24))]


class FakeLive(L.Live):
    """A Live whose MCP calls are scripted: panels in order, a focus class per click."""

    def __init__(self, panels, focus):
        self.panels, self.focus, self.calls = list(panels), list(focus), []

    def panel(self, name=None):
        return self.panels[0] if len(self.panels) == 1 else self.panels.pop(0)

    def geometry(self, widget):
        return {"width": 275, "height": 360}

    def ptr(self, **kw):
        self.calls.append(("ptr", kw))
        if kw.get("action") == "click" and "point" in kw:
            return {"focus": {"class": self.focus.pop(0) if self.focus else ""}}, False
        return {}, False

    def keys(self, *k, **kw):
        self.calls.append(("keys", k))
        after = getattr(self, "key_focus", None)  # BUG-3147: the focus each Ctrl+A reply reports, in order
        if k == ("Ctrl+A",) and after:
            return {"focus": {"class": after.pop(0)} if after[0] else None}, False
        return {}, False

    def typ(self, text, **kw):
        self.calls.append(("typ", text))
        self.typed = self.shown.pop(0) if getattr(self, "shown", None) else text
        return {}, False

    def field(self, key, panel=None):
        found = super().field(key, panel)
        if found is not None and getattr(self, "typed", None) is not None:
            found = dict(found, value=self.typed)
        return found


class BandTests(unittest.TestCase):
    def test_band_is_between_the_drag_box_and_the_footer(self):
        self.assertEqual(L.Live.band({"fields": FOOTER}, 360), (50, 300))

    def test_group_toggle_is_the_next_shown_button(self):
        panel = {"fields": [field("focal_length", visible=False), field(label="x unit", visible=False),
                            field(label="Browse", text="Browse", visible=False),
                            field(label="Lens", text="Lens", rect=(8, 280, 59, 25)), *FOOTER]}
        self.assertEqual(L.Live.group_toggle(panel, "focal_length"), "Lens")
        self.assertIsNone(L.Live.group_toggle({"fields": [field("a", visible=False), *FOOTER]}, "a"))


class SetFieldTests(unittest.TestCase):
    def test_a_field_under_the_footer_is_scrolled_clear_before_the_click(self):
        low = {"fields": [field("eye_z", rect=(8, 310, 120, 23)), *FOOTER]}
        shown = {"fields": [field("eye_z", rect=(8, 200, 120, 23)), *FOOTER]}
        live = FakeLive([low, low, shown], ["QuantitySpinBox"])
        _out, err = live.set_field("eye_z", "5 mm")
        self.assertFalse(err)
        kinds = [c[0] if c[0] != "ptr" else c[1]["action"] for c in live.calls]
        self.assertEqual(kinds[0], "scroll")
        click = next(c[1] for c in live.calls if c[0] == "ptr" and c[1]["action"] == "click")
        self.assertEqual(click["point"][1], 211)  # on the scrolled field, not on Keep tool open
        self.assertIn(("typ", "5 mm"), live.calls)

    def test_a_collapsed_group_is_opened_first(self):
        hidden = {"fields": [field("focal_length", visible=False), field(label="Lens", text="Lens",
                                                                         rect=(8, 280, 59, 25)), *FOOTER]}
        open_ = {"fields": [field("focal_length", rect=(8, 150, 120, 23)), *FOOTER]}
        live = FakeLive([hidden, open_], ["QuantitySpinBox"])
        live.set_field("focal_length", "50 mm")
        self.assertEqual(live.calls[0], ("ptr", {"action": "click", "widget": "FoamCADOptions", "item": "Lens",
                                                 "wait_ms": 500}))

    def test_nothing_is_typed_without_a_focused_editor(self):
        panel = {"fields": [field("name", rect=(8, 100, 200, 24)), *FOOTER]}
        live = FakeLive([panel], ["QCheckBox", "View3DInventorViewer"])
        out, err = live.set_field("name", "Cam 1")
        self.assertTrue(err, out)
        self.assertFalse([c for c in live.calls if c[0] in ("typ", "keys")])
        self.assertEqual(live.missed, ["name"])

    def test_a_click_that_focused_the_box_beside_the_field_types_nothing_there(self):
        """Live I3 camera g1: the click for Up X focused the Fit choice box; Ctrl+A reached the window (Select All)
        and "0" read back as typed because Up X already showed 0. The field's own focus is checked first."""
        live = FakeLive([{"fields": [field("up_x", rect=(8, 100, 200, 24)), *FOOTER]}], ["QComboBox", "ExpressionSpinBox"])
        plain = FakeLive.field

        def field_now(self, key, panel=None):  # the field holds the focus once a click focused a spin box
            found = plain(self, key, panel)
            clicks = [c for c in self.calls if c[0] == "ptr" and c[1].get("action") == "click"]
            return dict(found, focused=len(clicks) > 1) if found else found
        with mock.patch.object(FakeLive, "field", field_now):
            out, err = live.set_field("up_x", "0", verify=False)
        self.assertFalse(err, out)
        clicks = [c for c in live.calls if c[0] == "ptr" and c[1].get("action") == "click"]
        self.assertEqual(len(clicks), 2)
        first_key = next(i for i, c in enumerate(live.calls) if c[0] == "keys")
        self.assertGreater(first_key, live.calls.index(clicks[1]), "Ctrl+A was sent before the field had the focus")


class LoadTests(unittest.TestCase):
    """BUG-3072 / 3071: input lost under load is detected from the reply and made again, never silently lost."""

    def setUp(self):
        patcher = mock.patch.object(L.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_field_that_shows_other_text_is_typed_again(self):
        panel = {"fields": [field("eye_x", rect=(8, 100, 200, 24)), *FOOTER]}
        live = FakeLive([panel], ["QuantitySpinBox", "QuantitySpinBox"])
        live.shown = ["205 m", "205 mm"]  # the last key of the first typing was lost
        out, err = live.set_field("eye_x", "205 mm")
        self.assertFalse(err, out)
        self.assertEqual([c for c in live.calls if c[0] == "typ"], [("typ", "205 mm")] * 2)
        self.assertEqual(live.calls[-1], ("keys", ("Tab",)))
        self.assertEqual(len(live.retries), 1)

    def test_a_field_that_never_shows_the_text_is_an_error_and_no_tab_is_pressed(self):
        panel = {"fields": [field("name", rect=(8, 100, 200, 24)), *FOOTER]}
        live = FakeLive([panel], ["QLineEdit"] * 3)
        live.shown = ["Camera"] * 3
        out, err = live.set_field("name", "CamTop")
        self.assertTrue(err)
        self.assertEqual(live.missed, ["name"])
        self.assertNotIn(("keys", ("Tab",)), live.calls)

    def test_nothing_is_typed_when_the_focus_left_the_field_after_ctrl_a(self):  # BUG-3147
        panel = {"fields": [field("name", rect=(8, 100, 200, 24)), *FOOTER]}
        live = FakeLive([panel], ["QLineEdit", "QLineEdit"])
        live.key_focus = ["View3DInventorViewer", "QLineEdit"]  # another window took the activation once
        out, err = live.set_field("name", "CamTop")
        self.assertFalse(err, out)
        self.assertEqual([c for c in live.calls if c[0] == "typ"], [("typ", "CamTop")])
        typed = live.calls.index(("typ", "CamTop"))
        self.assertEqual([c for c in live.calls[:typed] if c[0] == "keys"], [("keys", ("Ctrl+A",))] * 2)
        self.assertIn("lost the focus", live.retries[0])

    def test_a_field_that_keeps_losing_the_focus_is_an_error(self):  # BUG-3147
        panel = {"fields": [field("name", rect=(8, 100, 200, 24)), *FOOTER]}
        live = FakeLive([panel], ["QLineEdit"] * 3)
        live.key_focus = [None, None, None]
        out, err = live.set_field("name", "CamTop")
        self.assertTrue(err)
        self.assertFalse([c for c in live.calls if c[0] == "typ"])
        self.assertEqual(live.missed, ["name"])
        self.assertNotIn(("keys", ("Tab",)), live.calls)

    def test_unverified_text_whose_keys_were_lost_is_typed_again(self):  # BUG-3227
        """'abc' typed into a spin box showing 9.000000 never arrived (three key events, the box unchanged) and the
        refusal check passed on nothing; text not read back still has to change the field before *then*."""
        panel = {"fields": [dict(field("radius", rect=(8, 100, 200, 24)), value="9.000000"), *FOOTER]}
        live = FakeLive([panel], ["ExpressionSpinBox"] * 2)
        live.shown = ["9.000000", "abc"]
        out, err = live.set_field("radius", "abc", verify=False)
        self.assertFalse(err, out)
        self.assertEqual([c for c in live.calls if c[0] == "typ"], [("typ", "abc")] * 2)
        self.assertEqual(live.calls[-1], ("keys", ("Tab",)))
        self.assertIn("radius", live.retries[0])

    def test_unverified_text_a_field_drops_every_time_still_gets_then(self):  # BUG-3227
        panel = {"fields": [dict(field("radius", rect=(8, 100, 200, 24)), value="9.000000"), *FOOTER]}
        live = FakeLive([panel], ["QDoubleSpinBox"] * 3)
        live.shown = ["9.000000"] * 3  # a validator that drops letters: the refusal is the product's answer
        out, err = live.set_field("radius", "abc", verify=False)
        self.assertFalse(err, out)
        self.assertEqual(len([c for c in live.calls if c[0] == "typ"]), 3)
        self.assertEqual(live.calls[-1], ("keys", ("Tab",)))

    def test_shows_compares_numbers_and_text(self):
        self.assertTrue(L.Live.shows("205.0000", "205 mm"))
        self.assertTrue(L.Live.shows("205 mm", "205 mm"))
        self.assertFalse(L.Live.shows("20 mm", "205 mm"))
        self.assertFalse(L.Live.shows("205 in", "205 mm"))
        self.assertFalse(L.Live.shows("Camera", "CamTop"))
        self.assertTrue(L.Live.shows("40 %", "40"))
        self.assertTrue(L.Live.shows("55.0000mm", "55.0000 mm"))  # live: the quantity box drops the space
        self.assertTrue(L.Live.shows("-60mm", "-60 mm"))
        self.assertTrue(L.Live.shows("0,5 mm", "0.5 mm"))
        self.assertFalse(L.Live.shows("-60mm", "60 mm"))

    def test_an_undelivered_call_is_made_again(self):
        replies = [({"code": "UNSUPPORTED_OPERATION", "retryable": True, "details": {"reason": "press_lifted"}}, True),
                   ({"completed": True}, False)]
        live = L.Live.__new__(L.Live)
        live.c = mock.Mock()
        live.c.tool.side_effect = replies
        out, err = live.ptr(action="click", widget="FoamCADOptions", item="Done")
        self.assertEqual((out, err), ({"completed": True}, False))
        self.assertEqual(live.c.tool.call_count, 2)
        self.assertEqual(live.retries, ["press_lifted"])

    def test_a_refusal_that_is_not_retryable_is_returned(self):
        live = L.Live.__new__(L.Live)
        live.c = mock.Mock()
        live.c.tool.return_value = ({"code": "MISSING_REFERENCE", "retryable": False}, True)
        self.assertTrue(live.ptr(action="click", item="Exit Focus")[1])
        self.assertEqual(live.c.tool.call_count, 1)

    def test_a_menu_closed_by_another_window_is_opened_again(self):
        live = L.Live.__new__(L.Live)
        live.geometry = lambda w: {"width": 60, "height": 60}
        clicks = []
        live.ptr = lambda **kw: clicks.append(kw) or ({"menus_closed_by_activation": [{"objectName": "M"}]}, False)
        menus = [[], [{"text": "Exit Focus", "enabled": True}]]
        live.menu_entries = lambda: menus.pop(0) if len(menus) > 1 else menus[0]
        entries, _out = live.open_menu("FoamCADRibbon_FoamCAD_FocusFaces", want="Exit Focus")
        self.assertEqual(len(clicks), 2)
        self.assertEqual(clicks[0]["point"], [52, 30])
        self.assertIsNotNone(L.Live.entry(entries, "Exit Focus"))

    def test_an_entry_whose_menu_closed_under_the_click_is_picked_again(self):
        live = L.Live.__new__(L.Live)
        menu = [{"text": "Exit Focus", "enabled": True}]
        live.open_menu = lambda widget, point=None, want=None: (menu, None)
        replies = [({"triggered": False, "menus_closed_by_activation": [{"objectName": "M"}]}, False),
                   ({"triggered": True}, False)]
        clicks = []
        live.ptr = lambda **kw: clicks.append(kw) or replies.pop(0)
        found, clicked = live.pick("FoamCADRibbon_FoamCAD_FocusFaces", "Exit Focus")
        self.assertEqual(len(clicks), 2)
        self.assertTrue(clicked[0]["triggered"])
        self.assertEqual(len(live.retries), 1)
        self.assertTrue(L.Live.entry_missed({"code": "MISSING_REFERENCE"}, True))
        self.assertFalse(L.Live.entry_missed({"code": "BUSY_DOCUMENT"}, True))
        self.assertFalse(L.Live.entry_missed({}, False))


class TickTests(unittest.TestCase):
    def test_a_click_that_missed_the_box_is_retried_after_a_scroll(self):
        def box(value, y=60):
            return {"fields": [dict(field("fit", rect=(8, y, 300, 20)), value=value, kind="checkbox"), *FOOTER]}
        # the first click lands on a header over the box (still off); a nudge, then the second click ticks it
        live = FakeLive([box(False), box(False), box(False, 120), box(True, 120)], [])
        self.assertTrue(live.tick("fit", True))
        actions = [c[1]["action"] for c in live.calls if c[0] == "ptr"]
        self.assertEqual(actions.count("click"), 2)
        self.assertIn("scroll", actions[actions.index("click"):])

    def test_a_box_already_set_is_left_alone(self):
        live = FakeLive([{"fields": [dict(field("fit"), value=True), *FOOTER]}], [])
        self.assertTrue(live.tick("fit", True))
        self.assertFalse([c for c in live.calls if c[1].get("action") == "click"])


class OpenToolTests(unittest.TestCase):
    class Live(L.Live):
        def __init__(self, ribbon, item_reply):
            self.ribbon, self.item_reply, self.calls, self.ribbon_all = ribbon, item_reply, [], {}
            self.c = types.SimpleNamespace(tool=self.tool)

        def tool(self, name, **kw):
            self.calls.append((name, kw))
            if name == "ui_state":
                return {"menus": [{"title": "m"}]}, False
            return {"widget": {"geometry": {"width": 40, "height": 60}}}, False

        def ptr(self, **kw):
            self.calls.append(("ptr", kw))
            return (self.item_reply, False) if "item" in kw and "widget" not in kw else ({}, False)

    def test_a_ui_action_is_clicked_by_the_ribbon_widget_name(self):
        # BUG-3187: the ribbon names the button of "ui:report-view" FoamCADRibbon_ui_report-view
        live = self.Live({"ui:report-view": ("Display", None, "Report"), "ui:x": ("Display", "ui:menu", "X")}, {})
        live.open_tool("ui:report-view")
        live.open_tool("ui:x")
        names = [kw.get("widget") for n, kw in live.calls if n in ("ptr", "input_probe") and kw.get("widget")]
        self.assertIn("FoamCADRibbon_ui_report-view", names)
        self.assertIn("FoamCADRibbon_ui_menu", names)
        self.assertFalse([n for n in names if n.startswith("FoamCADRibbon_ui:")])

    def test_an_entry_that_opens_a_modal_dialog_is_reached(self):
        # BUG-3142: the entry's click returns while its modal dialog is open; the entry is not "triggered" yet
        live = self.Live({"S": ("Sketch", "P", "Mirror Sketch")},
                         {"triggered": False, "modal": "Select Constraint Axis", "completed": False})
        reply, err = live.open_tool("S")
        self.assertFalse(err)
        self.assertEqual(reply.get("modal"), "Select Constraint Axis")
        self.assertEqual(len([1 for n, kw in live.calls if n == "ptr" and kw.get("item") == "Mirror Sketch"]), 1)


class TranscriptTests(unittest.TestCase):
    def test_a_long_transcript_stays_valid_json_and_keeps_its_tail(self):
        # BUG-3027: the transcript was cut at 4 MB mid-string, so the file was not JSON and the tail was lost.
        import json
        entries = [{"request": {"id": i}, "response": {"text": "x" * 1000}} for i in range(100)]
        text = L.bounded_json(entries, 20_000)
        self.assertLessEqual(len(text), 20_000)
        data = json.loads(text)
        self.assertEqual(data[-1]["request"]["id"], 99)
        self.assertEqual(data[0]["request"]["id"], 0)
        self.assertTrue(any("elided" in e for e in data))
        self.assertEqual(json.loads(L.bounded_json(entries[:3], 20_000)), entries[:3])


class RibbonPlaceTests(unittest.TestCase):
    """BUG-3202 / BUG-3201: open_tool reaches a button that is on several tabs, and a tab click a workbench switch
    undid is made again."""

    def live(self, shown):
        live = FakeLive([], [])
        live.ribbon = {"FoamCAD_DrawingMake": ("Measure", None, "Make Drawing")}
        live.ribbon_all = {"FoamCAD_DrawingMake": [("Measure", None, "Make Drawing"),
                                                   ("Drawing", None, "Make Drawing")]}
        live.tabs = []
        live.tab = live.tabs.append

        def tool(name, **kw):
            live.calls.append((name, kw))
            if shown(live.tabs):
                return {"widget": {"visible": True}}, False
            return {"code": "MISSING_REFERENCE"}, True
        live.c = types.SimpleNamespace(tool=tool)
        return live

    def clicked(self, live):
        return [c[1].get("widget") for c in live.calls if c[0] == "ptr" and c[1].get("action") == "click"]

    def test_a_copy_in_a_hidden_group_is_passed_over_for_the_next_tab(self):  # BUG-3202
        live = self.live(lambda tabs: tabs[-1] == "Drawing")
        live.open_tool("FoamCAD_DrawingMake")
        self.assertEqual(live.tabs[-1], "Drawing")
        self.assertIn("Measure", live.tabs)
        self.assertEqual(self.clicked(live), ["FoamCADRibbon_FoamCAD_DrawingMake"])

    def test_a_tab_click_that_did_not_take_is_made_again(self):  # BUG-3201
        live = self.live(lambda tabs: tabs.count("Measure") >= 2)
        live.open_tool("FoamCAD_DrawingMake")
        self.assertEqual(live.tabs, ["Measure", "Measure"])
        self.assertEqual(self.clicked(live), ["FoamCADRibbon_FoamCAD_DrawingMake"])

    def test_the_index_keeps_the_first_place_and_lists_them_all(self):
        with _STUBS:
            first, every = L._ribbon_index(), L._ribbon_index(every=True)
        self.assertEqual(first["FoamCAD_DrawingMake"], every["FoamCAD_DrawingMake"][0])
        self.assertGreaterEqual({place[0] for place in every["FoamCAD_DrawingMake"]}, {"Drawing"})
        self.assertGreater(len(every["FoamCAD_DrawingMake"]), 1)


if __name__ == "__main__":
    unittest.main()
