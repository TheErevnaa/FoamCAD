# SPDX-License-Identifier: LGPL-2.1-or-later
"""A10 ux-shell: pure logic behind the shell features (plain CPython, no Qt/FoamCAD).

UX-3 named views, IO-6 capture, UX-0.6 duplicates, UX-0.10 simple mode,
UX-0.8 frame sampler, UX-9 help / shortcuts / ribbon customisation, UX-10
accessibility presets, UX-8 installer script, BUG-366 / 365 / 267.
"""

import ast
import json
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui.ribbon_spec import RIBBON_SPEC, TAB_BY_LABEL, iter_buttons  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402
from unittest import mock  # noqa: E402

# BUG-2453: the stand-ins live only while this module runs; setdefault into sys.modules left them for
# every later module (test_publish then found a MagicMock "FoamCAD runtime").
_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _stub_foamcad():
    """preferences_page imports FoamCAD at module level; the empty stand-ins are _STUBS, installed for this module."""


class NamedViewTests(unittest.TestCase):
    """The store itself (save, rename, delete, older files) is CAD.CAMERA.* (test_camera_ops NamedViewStoreTests,
    BUG-2779); this is what restoring a view changes and Save View's facade call (BUG-2855)."""

    def test_view_restores_display_state_not_only_camera(self):
        from Gui import named_views as nv

        view = {"hidden": ["Bolt", "Lid"], "shown": ["Base"]}
        objs = {"Lid": True, "Bolt": False, "Base": False, "Later": False}
        self.assertEqual(sorted(nv.visibility_changes(view, objs)),
                         [("Base", True), ("Lid", False)])
        self.assertEqual(nv.visibility_changes({"style": "Shaded"}, objs), [])  # camera-only: nothing changes

    def test_view_restores_its_draw_style_through_the_viewer_api(self):
        """BUG-902: a saved view carries the viewer's override mode and puts it back. BUG-2855: Save View stores
        it with CAD.CAMERA.SET (the facade, one undo step), not by writing the document's Meta."""
        from unittest import mock

        _stub_foamcad()
        from Gui import named_views as nv

        self.assertEqual(nv.style_to_apply({"style": "Wireframe"}, "Shaded"), "Wireframe")
        self.assertIsNone(nv.style_to_apply({"style": "Wireframe"}, "Wireframe"))
        self.assertIsNone(nv.style_to_apply({"style": ""}, "Shaded"))  # saved before styles were kept
        self.assertIsNone(nv.style_to_apply({"style": "Made Up"}, "Shaded"))  # never forwarded to the viewer
        self.assertIsNone(nv.style_to_apply({}, "Shaded"))

        from foamcad.cad import camera as cam
        from Gui import commands_views as cv

        viewer = mock.MagicMock()
        viewer.getOverrideMode.return_value = "Flat Lines"
        view = mock.MagicMock()
        view.getViewer.return_value = viewer
        view.getSize.return_value = (800, 600)
        lid = mock.MagicMock(Name="Lid", Visibility=False)
        doc = mock.MagicMock()
        doc.Objects = [lid]
        doc.getObject = {"Lid": lid}.get
        doc.Meta = {}
        shot = cam.Camera(eye=(0, -100, 0), target=(0, 0, 0), fov=30, width=800, height=600)
        calls = []
        with mock.patch.object(cv.camera_view, "read_exact", return_value=shot), \
                mock.patch.object(cv, "invoke", lambda op, then=None, **params: calls.append((op, params))):
            cv.save_view("  Flat ", doc=doc, view=view)
        self.assertEqual(len(calls), 1)
        op, params = calls[0]
        self.assertEqual(op, "CAD.CAMERA.SET")
        self.assertEqual(params["name"], "Flat")
        self.assertEqual(params["view"], {"style": "Flat Lines", "hidden": ["Lid"], "shown": []})
        self.assertEqual(params["eye"], [0, -100, 0])
        self.assertNotIn("FoamCAD.NamedViews", doc.Meta)

        stored = {"Flat": {"camera": {k: v for k, v in params.items() if k not in ("name", "view")},
                           "photo": None, "view": params["view"]}}
        viewer.getOverrideMode.return_value = "Shaded"
        lid.Visibility = True
        with mock.patch("foamcad.cad.camera_ops.load_store", return_value=stored), \
                mock.patch.object(cv.camera_view, "apply_exact") as applied:
            cv.restore_view("Flat", doc=doc, view=view)
        viewer.setOverrideMode.assert_called_once_with("Flat Lines")
        self.assertEqual(applied.call_args[0][1].eye, (0, -100, 0))
        self.assertFalse(lid.Visibility)

    def test_name_rules_are_actionable(self):
        from Gui import named_views as nv

        with self.assertRaisesRegex(ValueError, "name"):
            nv.clean_name("   ")
        with self.assertRaisesRegex(ValueError, "already"):
            nv.clean_name("iso", existing=["Iso"])
        with self.assertRaisesRegex(ValueError, "characters"):
            nv.clean_name("x" * 200)
        self.assertEqual(nv.clean_name("  Left side "), "Left side")


class CaptureTests(unittest.TestCase):
    def test_turntable_renders_each_camera_step_before_saving(self):
        """BUG-2434: the six frames were one picture; each step must render with the moved camera first."""
        from unittest import mock

        _stub_foamcad()
        from Gui import commands_views as cv

        order = []
        camera = mock.MagicMock()
        camera.position.setValue.side_effect = lambda v: order.append(("position", v))
        camera.orientation.setValue.side_effect = lambda v: order.append(("orientation", v))
        view = mock.MagicMock()
        view.redraw.side_effect = lambda: order.append(("redraw",))
        result = cv.turntable_step(view, camera, "P", "R", lambda: order.append(("save",)) or "frame.png")
        self.assertEqual(result, "frame.png")
        self.assertEqual(order, [("position", "P"), ("orientation", "R"), ("redraw",), ("save",)])

        source = (Path(__file__).resolve().parents[1] / "Gui" / "commands_views.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        body = next(ast.get_source_segment(source, n) for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == "run_turntable")
        self.assertIn("turntable_step(view, camera,", body, "every frame goes through the render-then-save step")
        self.assertNotIn("camera.position.setValue", body, "no camera move that skips the render")

    def test_resolution_presets_and_validation(self):
        from Gui import capture as cap

        sizes = dict(cap.RESOLUTION_PRESETS)
        self.assertEqual(sizes["Full HD 1920 x 1080"], (1920, 1080))
        self.assertEqual(sizes["4K 3840 x 2160"], (3840, 2160))
        self.assertIsNone(sizes["Current window"])
        self.assertEqual(cap.validate_size(1920, 1080), (1920, 1080))
        with self.assertRaisesRegex(ValueError, "at least"):
            cap.validate_size(4, 4)
        with self.assertRaisesRegex(ValueError, "megapixel"):
            cap.validate_size(16000, 16000)

    def test_transparent_capture_needs_the_alpha_capable_renderer(self):
        from Gui import capture as cap

        self.assertEqual(cap.safe_save_picture("GrabFramebuffer"), "GrabFramebuffer")
        self.assertEqual(cap.safe_save_picture("GrabFramebuffer", transparent=True), "FramebufferObject")
        self.assertEqual(cap.safe_save_picture("", transparent=False), "FramebufferObject")

    def test_transparent_background_needs_png(self):
        from Gui import capture as cap

        self.assertEqual(cap.background_arg("Transparent"), "Transparent")
        self.assertEqual(cap.background_arg("Current"), "Current")
        cap.check_format("a.png", "Transparent")
        with self.assertRaisesRegex(ValueError, "PNG"):
            cap.check_format("a.jpg", "Transparent")
        cap.check_format("a.jpg", "White")

    def test_turntable_plan_covers_one_full_turn_once(self):
        from Gui import capture as cap

        angles = cap.turntable_angles(36)
        self.assertEqual(len(angles), 36)
        self.assertAlmostEqual(angles[0], 0.0)
        self.assertAlmostEqual(angles[1], 10.0)
        self.assertLess(angles[-1], 360.0)  # the last frame is not a copy of the first
        self.assertAlmostEqual(cap.turntable_angles(4, degrees=180.0)[-1], 135.0)
        with self.assertRaisesRegex(ValueError, "frames"):
            cap.turntable_angles(1)
        names = cap.turntable_names("C:/out", "spin", 36)
        self.assertEqual(names[0].replace("\\", "/"), "C:/out/spin_001.png")
        self.assertEqual(names[-1].replace("\\", "/"), "C:/out/spin_036.png")

    def test_save_picture_guard_keeps_only_safe_renderers(self):
        from Gui import capture as cap

        self.assertEqual(cap.safe_save_picture("FramebufferObject"), "FramebufferObject")
        self.assertEqual(cap.safe_save_picture("GrabFramebuffer"), "GrabFramebuffer")
        for unsafe in ("", "CoinOffscreenRenderer", "Default"):
            self.assertEqual(cap.safe_save_picture(unsafe), "FramebufferObject")


class FrameChipPersistenceTests(unittest.TestCase):
    def test_document_key_identifies_a_saved_document_only(self):
        """BUG-902: the chip is remembered per saved document; a never-saved one has no key."""
        from Gui.frame_sampler import document_key

        self.assertIsNone(document_key(""))
        self.assertIsNone(document_key(None))
        a = document_key("D:/work/a.FCStd")
        self.assertEqual(len(a), 16)
        self.assertEqual(a, document_key("D:/work/../work/a.FCStd"))
        self.assertNotEqual(a, document_key("D:/work/b.FCStd"))


class FrameSamplerTests(unittest.TestCase):
    def test_statistics_ignore_idle_gaps_and_report_hitches(self):
        from Gui.frame_sampler import FrameSampler

        sampler = FrameSampler(idle_gap_s=0.5)
        now = 10.0
        for _ in range(120):
            sampler.frame(now)
            now += 1 / 60
        now += 2.0  # the view sat idle; that is not a slow frame
        sampler.frame(now)
        now += 0.12  # a real hitch
        sampler.frame(now)
        stats = sampler.stats()
        self.assertEqual(stats["frames"], 120)  # 119 steady intervals + the hitch; the idle gap is not counted
        self.assertAlmostEqual(stats["p50_ms"], 16.7, delta=0.5)
        self.assertAlmostEqual(stats["max_ms"], 120.0, delta=1.0)
        self.assertGreater(stats["max_ms"], stats["p99_ms"] * 5)  # one hitch moves max, not the 99th percentile
        self.assertAlmostEqual(stats["fps"], 1000.0 / stats["mean_ms"], delta=0.01)

    def test_extra_render_passes_in_one_frame_count_once(self):  # BUG-2243
        from Gui.frame_sampler import FrameSampler

        sampler = FrameSampler()
        now = 5.0
        for _ in range(40):
            sampler.frame(now)
            sampler.frame(now + 0.0005)   # the nav cube's own render action
            sampler.frame(now + 0.001)
            now += 1 / 25
        stats = sampler.stats()
        self.assertAlmostEqual(stats["fps"], 25.0, delta=0.5)
        self.assertEqual(stats["frames"], 39)

    def test_window_is_bounded_and_reset_clears(self):
        from Gui.frame_sampler import FrameSampler

        sampler = FrameSampler(window=50)
        for index in range(500):
            sampler.frame(index * 0.01)
        self.assertEqual(sampler.stats()["frames"], 50)
        self.assertIn("fps", sampler.chip_text())
        sampler.reset()
        self.assertEqual(sampler.stats()["frames"], 0)
        self.assertEqual(sampler.chip_text(), "frames: waiting")


class RibbonCustomizeTests(unittest.TestCase):
    def test_parse_serialize_round_trip(self):
        from Gui import ribbon_customize as rc

        hidden = rc.parse("Design/Editing;Display/Panels;;bogus")
        self.assertEqual(hidden, frozenset({"Design/Editing", "Display/Panels"}))
        self.assertEqual(rc.parse(rc.serialize(hidden)), hidden)

    def test_a_tab_keeps_at_least_one_group(self):
        from Gui import ribbon_customize as rc

        groups = [group.label for group in TAB_BY_LABEL["Publish"].groups]
        hidden = frozenset()
        for label in groups[:-1]:
            hidden = rc.toggle(hidden, "Publish", label, True, groups)
        with self.assertRaisesRegex(ValueError, "at least one group"):
            rc.toggle(hidden, "Publish", groups[-1], True, groups)
        shown = rc.toggle(hidden, "Publish", groups[0], False, groups)
        self.assertNotIn(rc.key("Publish", groups[0]), shown)

    def test_visibility_flags_follow_the_hidden_set(self):
        from Gui import ribbon_customize as rc

        groups = [group.label for group in TAB_BY_LABEL["Display"].groups]
        flags = rc.visibility("Display", groups, frozenset({"Display/Panels", "Design/Editing"}))
        self.assertEqual(len(flags), len(groups))
        self.assertEqual(flags[groups.index("Panels")], False)
        self.assertEqual(sum(flags), len(groups) - 1)

    def test_stale_entries_are_reported_not_applied(self):
        from Gui import ribbon_customize as rc

        stale = rc.stale(frozenset({"Display/Panels", "Display/Gone", "Nowhere/Group"}), RIBBON_SPEC)
        self.assertEqual(stale, frozenset({"Display/Gone", "Nowhere/Group"}))


class CommandHelpTests(unittest.TestCase):
    def test_help_for_a_facade_command_names_parameters_and_example(self):
        from Gui import command_help as ch

        entry = ch.help_for("FoamCAD_Fillet", tooltip="Round selected edges")
        self.assertEqual(entry["title"], "Fillet")
        self.assertEqual(entry["where"], "Design > Dress-Up")
        self.assertEqual(entry["operation"], "CAD.FILLET")
        names = {row["name"]: row for row in entry["parameters"]}
        # radius is one of radius / width / rows / full_round (AnyRequired), so it is not required on its own,
        # but the example must still be a valid call.
        self.assertTrue(names["base"]["required"])
        self.assertFalse(names["radius"]["required"])
        self.assertIn("radius", entry["example"])
        text = ch.format_text(entry)
        self.assertIn("Round selected edges", text)
        self.assertIn("CAD.FILLET", text)

    def test_help_for_a_native_command_has_no_invented_example(self):
        from Gui import command_help as ch

        entry = ch.help_for("Std_ViewFitAll", tooltip="Fit all")
        self.assertEqual(entry["operation"], "")
        self.assertEqual(entry["example"], "")
        self.assertIn("Fit all", ch.format_text(entry))

    def test_unknown_action_has_no_entry(self):
        from Gui import command_help as ch

        self.assertIsNone(ch.help_for("FoamCAD_DoesNotExist"))

    def test_every_ribbon_command_resolves_to_help(self):
        from Gui import command_help as ch

        missing = sorted({button.action for _t, _g, button in iter_buttons()
                          if ch.help_for(button.action, tooltip=button.label) is None})
        self.assertEqual(missing, [])


class ShortcutConflictTests(unittest.TestCase):
    ROWS = [("FoamCAD", "Ctrl+X", "Cut", "FoamCAD_CutToClipboard"),
            ("Std", "Ctrl+X", "Cut", "Std_Cut"),
            ("Std", "Ctrl+Shift+P", "Find", "Std_Find"),
            ("3D view (single key)", "P", "Pull", "FoamCAD_Pull"),
            ("Std", "P", "Print", "Std_Print"),
            ("Std", "Ctrl+S", "Save", "Std_Save")]

    def test_find_conflicts_normalises_and_lists_every_clash(self):
        from Gui import shortcuts

        self.assertEqual([shortcuts.spoken(k) for k in ("V, O", "Ctrl+,", "F3", "")],
                         ["V then O", "Ctrl+,", "F3", ""])  # BUG-4659
        clashes = shortcuts.find_conflicts(self.ROWS + [("Std", "shift+ctrl+p", "Palette", "Std_Palette")])
        self.assertEqual(sorted(clashes), ["Ctrl+Shift+P", "Ctrl+X", "P"])
        self.assertEqual([name for _label, name in clashes["Ctrl+X"]],
                         ["FoamCAD_CutToClipboard", "Std_Cut"])

    def test_a_key_a_window_action_holds_for_a_command_is_listed_for_it(self):
        # BUG-4697: Ctrl+C lives on FoamCAD's window action (BUG-3708); Std_Copy itself has no shortcut, and
        # assigning Ctrl+C to Save was called "Free."
        from Gui import shortcuts

        class Action:
            def __init__(self, name, keys):
                self.name, self.keys = name, keys

            def property(self, key):
                return self.name if key == "foamcadShortcutFor" else None

            def shortcut(self):
                return mock.Mock(isEmpty=lambda: not self.keys, toString=lambda: self.keys)

        window = mock.Mock(actions=lambda: [Action("Std_Copy", "Ctrl+C"), Action(None, "Ctrl+Q"),
                                            Action("Std_Cut", "")])
        self.assertEqual(shortcuts._claimed_keys(window), {"Std_Copy": "Ctrl+C"})
        self.assertEqual(shortcuts._claimed_keys(None), {})

    def test_only_commands_foamcad_offers_are_listed(self):
        """D-B028-1: after Customize loaded every workbench, Arch and BIM keys filled the sheet and its conflicts."""
        from Gui import shortcuts

        self.assertTrue(shortcuts.in_foamcad("FoamCAD_Pull"))
        self.assertTrue(shortcuts.in_foamcad("Std_Save"))
        self.assertTrue(shortcuts.in_foamcad("Sketcher_CreateLine"))  # on the Sketch tab
        self.assertFalse(shortcuts.in_foamcad("Arch_Wall"))
        self.assertFalse(shortcuts.in_foamcad("BIM_Wall"))
        # a Sketcher key lives only in sketch edit: it clashes with another Sketcher key, not with a tool key
        rows = [("3D view (single key)", "P", "Pull", "FoamCAD_Pull"),
                ("Sketcher", "P", "Parallel Constraint", "Sketcher_ConstrainParallel"),
                ("Sketcher", "G, R", "Toggle Grid", "Sketcher_ToggleGrid"),
                ("Sketcher", "G, R", "Rectangle", "Sketcher_CreateRectangle")]
        self.assertEqual(list(shortcuts.find_conflicts(rows)), ["G, R"])

    def test_check_assignment_excludes_the_command_itself(self):
        from Gui import shortcuts

        others = shortcuts.check_assignment(self.ROWS, "Std_Save", "ctrl+s")
        self.assertEqual(others, [])
        others = shortcuts.check_assignment(self.ROWS, "Std_Save", "Ctrl+X")
        self.assertEqual([name for _label, name in others], ["FoamCAD_CutToClipboard", "Std_Cut"])
        self.assertEqual(shortcuts.check_assignment(self.ROWS, "Std_Save", ""), [])

    def test_viewport_key_conflicts_cannot_be_reassigned(self):
        from Gui import shortcuts

        others = shortcuts.check_assignment(self.ROWS, "Std_Print", "P")
        self.assertEqual([name for _label, name in others], ["FoamCAD_Pull"])
        self.assertTrue(shortcuts.is_fixed_viewport_key(self.ROWS, "FoamCAD_Pull"))
        self.assertFalse(shortcuts.is_fixed_viewport_key(self.ROWS, "Std_Print"))


class SimpleModeTests(unittest.TestCase):
    def test_simple_mode_shows_exactly_five_tabs(self):
        from Gui.layout_context import SIMPLE_TABS, visible_tab_labels
        from Gui.ribbon_spec import TAB_ORDER

        self.assertEqual(SIMPLE_TABS, ("Sketch", "Design", "Display", "Assembly", "Measure"))
        shown = visible_tab_labels(TAB_ORDER, mode="simple", pinned={"Surface"}, current="Prepare")
        self.assertEqual(shown, frozenset(SIMPLE_TABS))
        self.assertEqual(len(shown), 5)

    def test_simple_is_a_preference_choice_beside_all_and_compact(self):
        _stub_foamcad()
        from Gui.preferences_page import PRESETS

        self.assertEqual(PRESETS, ("all", "compact", "simple", "custom"))

    def test_menu_offers_simple_mode(self):
        source = (MODULE / "Gui" / "layout_context.py").read_text(encoding="utf-8")
        self.assertRegex(source, r"apply\('simple'\)")


class DuplicateRemovalTests(unittest.TestCase):
    def test_one_home_each(self):
        homes = Counter(button.action for _t, _g, button in iter_buttons())
        for action in ("FoamCAD_PrepAnalyze", "FoamCAD_Interference", "FoamCAD_Curvature",
                       "FoamCAD_Zebra", "FoamCAD_CurvatureMap"):
            self.assertEqual(homes[action], 1, action)

    def test_canonical_places(self):
        where = {button.action: tab.label for tab, _g, button in iter_buttons()}
        self.assertEqual(where["FoamCAD_PrepAnalyze"], "Measure")
        self.assertEqual(where["FoamCAD_Interference"], "Measure")
        for action in ("FoamCAD_Curvature", "FoamCAD_Zebra", "FoamCAD_CurvatureMap"):
            self.assertEqual(where[action], "Surface")

    def test_no_group_is_left_empty(self):
        for tab in RIBBON_SPEC:
            for group in tab.groups:
                self.assertTrue(group.buttons, f"{tab.label}/{group.label}")


class ViewRibbonTests(unittest.TestCase):
    def test_display_tab_carries_named_views_camera_planes_and_capture(self):
        display = {button.action: button for button in
                   (b for g in TAB_BY_LABEL["Display"].groups for b in g.buttons)}
        everything = {entry.action for button in display.values() for entry in (button, *button.menu)}
        for action in ("FoamCAD_NamedViews", "FoamCAD_SaveNamedView", "Std_PerspectiveCamera",
                       "Std_OrthographicCamera", "Std_ToggleClipPlane", "FoamCAD_CaptureImage",
                       "FoamCAD_Turntable"):
            self.assertIn(action, everything)

    def test_file_tab_prints(self):
        file_tab = {entry.action for g in TAB_BY_LABEL["File"].groups for b in g.buttons
                    for entry in (b, *b.menu)}
        for action in ("Std_Print", "Std_PrintPdf", "Std_PrintPreview"):
            self.assertIn(action, file_tab)

    def test_new_icons_are_stock_and_distinct_within_the_display_tab(self):
        from Gui.icon_map import icon_path

        seen = {}
        for tab, _g, button in iter_buttons():
            if tab.label != "Display":
                continue
            owner = seen.setdefault(icon_path(button.icon), button.action)
            self.assertEqual(owner, button.action, (button.label, button.icon))


class AccessibilityTests(unittest.TestCase):
    def test_modes_and_default(self):
        from Gui import accessibility as ax

        self.assertEqual(ax.MODES, ("default", "high-contrast", "colour-blind"))
        self.assertIsNone(ax.palette_for("default"))
        with self.assertRaises(ValueError):
            ax.palette_for("sepia")

    def test_high_contrast_meets_aaa_for_every_text_pair(self):
        from Gui import accessibility as ax

        palette = ax.palette_for("high-contrast")
        for background, text in (("Window", "WindowText"), ("Base", "Text"), ("Button", "ButtonText"),
                                 ("Highlight", "HighlightedText"), ("ToolTipBase", "ToolTipText")):
            self.assertGreaterEqual(ax.contrast_ratio(palette[background], palette[text]), 7.0,
                                    (background, text))

    def test_colour_blind_selection_colours_are_okabe_ito_and_readable(self):
        from Gui import accessibility as ax

        palette = ax.palette_for("colour-blind")
        selection = ax.selection_colours("colour-blind")
        self.assertEqual(selection["selection"].upper(), "#E69F00")
        self.assertEqual(selection["highlight"].upper(), "#56B4E9")
        self.assertNotEqual(selection["selection"], selection["highlight"])
        self.assertGreaterEqual(ax.contrast_ratio(palette["Highlight"], palette["HighlightedText"]), 4.5)
        self.assertIsNone(ax.selection_colours("default"))

    def test_preference_lists_the_modes(self):
        _stub_foamcad()
        from Gui import preferences_page as pp

        entry = [row for row in pp.SETTINGS if row[1] == "AccessibilityMode"]
        self.assertEqual(len(entry), 1)
        self.assertEqual(entry[0][3], ("default", "high-contrast", "colour-blind"))


class UpdateCheckTests(unittest.TestCase):
    def test_off_by_default_and_never_contacts_without_a_feed(self):
        from Gui import update_check as uc

        calls = []
        result = uc.check(enabled=False, url="https://example.invalid/feed.json", current="1.0",
                          fetch=lambda url: calls.append(url))
        self.assertFalse(calls)
        self.assertEqual(result["status"], "disabled")
        result = uc.check(enabled=True, url="", current="1.0", fetch=lambda url: calls.append(url))
        self.assertFalse(calls)
        self.assertEqual(result["status"], "no-feed")
        self.assertIn("feed", result["message"])

    def test_installer_opt_in_reads_the_recorded_choice(self):
        from Gui import update_check as uc

        def missing(_hive):
            raise OSError("no key")

        self.assertFalse(uc.installer_opt_in(missing))
        self.assertTrue(uc.installer_opt_in(lambda hive: 1 if hive == "machine" else missing(hive)))
        self.assertFalse(uc.installer_opt_in(lambda _hive: 0))

    def test_newer_version_and_failure_messages(self):
        from Gui import update_check as uc

        feed = json.dumps({"version": "0.12.0", "url": "https://example.invalid/d"})
        result = uc.check(True, "https://example.invalid/f", "0.11.0", fetch=lambda url: feed)
        self.assertEqual(result["status"], "newer")
        result = uc.check(True, "https://example.invalid/f", "0.12.0", fetch=lambda url: feed)
        self.assertEqual(result["status"], "current")

        def offline(url):
            raise OSError("no route")

        result = uc.check(True, "https://example.invalid/f", "0.11.0", fetch=offline)
        self.assertEqual(result["status"], "unreachable")
        self.assertIn("offline", result["message"].lower())
        self.assertEqual(uc.check(True, "ftp://x/f", "1", fetch=lambda u: "")["status"], "bad-feed")

    def test_a_missing_feed_file_is_said_in_words_without_its_path(self):
        """D-B027-8: the message carried "<urlopen error [WinError 2] ...: 'C:\\Users\\...\\feed-missing.json'>"."""
        from urllib.error import URLError

        from Gui import update_check as uc

        def missing(url):
            raise URLError(FileNotFoundError(2, "The system cannot find the file specified", r"C:\x\feed.json"))

        message = uc.check(True, "file:///C:/x/feed.json", "1.0", fetch=missing)["message"]
        self.assertIn("there is no file at the feed address", message)
        self.assertNotIn("feed.json", message)
        self.assertNotIn("WinError", message)


class InstallerScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (MODULE / "Distribution" / "FoamCAD-installer.nsi").read_text(encoding="utf-8")

    def test_per_user_install_without_elevation(self):
        """BUG-761 / BUG-1203: per-user only; "Highest" raised UAC for administrator accounts."""
        self.assertIn("MultiUser.nsh", self.text)
        self.assertRegex(self.text, r"(?m)^!define MULTIUSER_EXECUTIONLEVEL\s+Standard\s*$")
        self.assertNotIn("MULTIUSER_PAGE_INSTALLMODE", self.text)
        self.assertNotRegex(self.text, r"(?m)^RequestExecutionLevel\s+(admin|highest)")
        self.assertNotRegex(self.text, r"(?m)^SetShellVarContext\s+all")
        self.assertNotIn("HKLM", self.text.replace("MULTIUSER", ""))  # SHCTX picks the hive

    def test_fcstd_association_is_a_section_and_is_removed_on_uninstall(self):
        self.assertRegex(self.text, r'Section\s+"[^"]*\.FCStd[^"]*"')
        self.assertIn("Software\\Classes\\.FCStd", self.text)
        self.assertIn("SHChangeNotify", self.text)
        uninstall = self.text.split('Section "Uninstall"')[1]
        self.assertIn("Software\\Classes\\.FCStd", uninstall)
        # Windows keeps another program's default for .FCStd; Open with must still list FoamCAD.
        for ext in (".foamcad", ".FCStd"):
            key = f'"Software\\Classes\\{ext}\\OpenWithProgids" "FoamCAD.Document"'
            self.assertIn("WriteRegStr SHCTX " + key, self.text)
            self.assertIn("DeleteRegValue SHCTX " + key, uninstall)

    def test_repair_and_modify_are_enabled(self):
        self.assertRegex(self.text, r'"NoModify"\s+0')
        self.assertRegex(self.text, r'"NoRepair"\s+0')
        self.assertIn("ModifyPath", self.text)
        self.assertIn("/MODIFY", self.text)
        self.assertIn("/REPAIR", self.text)

    def test_update_check_is_opt_in(self):
        self.assertRegex(self.text, r'Section\s+/o\s+"[^"]*[Uu]pdate[^"]*"')
        self.assertIn("UpdateCheck", self.text)

    def test_no_download_at_install_still_holds(self):
        self.assertNotRegex(self.text, r"inetc|NSISdl|InetLoad")

    def test_set_reg_view_is_not_a_top_level_command(self):
        """BUG-1201: makensis 3.12 refuses SetRegView outside a function or section."""
        self.assertNotRegex(self.text, r"(?m)^SetRegView\b")
        self.assertEqual(len(re.findall(r"(?m)^\s+SetRegView 64", self.text)), 2)

    def test_uninstall_keeps_the_application_settings_key(self):
        """BUG-1200: HKCU\\Software\\FoamCAD\\FoamCAD is the app's QSettings store."""
        uninstall = self.text.split('Section "Uninstall"')[1]
        self.assertNotRegex(uninstall, r'DeleteRegKey\s+SHCTX\s+"Software\\FoamCAD"')
        self.assertRegex(uninstall, r'DeleteRegKey\s+/ifempty\s+SHCTX\s+"Software\\FoamCAD"')

    def test_command_line_folder_survives_multiuser_init(self):
        """BUG-1202: MULTIUSER_INIT replaced $INSTDIR, so /D=<dir> was ignored."""
        init = self.text.split("Function .onInit")[1].split("FunctionEnd")[0]
        self.assertLess(init.index("StrCpy $CmdLineInstDir $INSTDIR"), init.index("!insertmacro MULTIUSER_INIT"))
        self.assertLess(init.index("!insertmacro MULTIUSER_INIT"), init.index("StrCpy $INSTDIR $CmdLineInstDir"))

    def test_uninstaller_removes_only_its_own_folder(self):
        """MULTIUSER_UNINIT sets $INSTDIR from the registry, i.e. the latest install's folder."""
        init = self.text.split("Function un.onInit")[1].split("FunctionEnd")[0]
        self.assertLess(init.index("StrCpy $CmdLineInstDir $INSTDIR"), init.index("!insertmacro MULTIUSER_UNINIT"))
        self.assertLess(init.index("!insertmacro MULTIUSER_UNINIT"), init.index("StrCpy $INSTDIR $CmdLineInstDir"))

    def test_compiles_with_makensis(self):
        """BUG-1013: compile the shipped script against a minimal staged tree.

        Uses FOAMCAD_MAKENSIS or makensis on PATH (NSIS is zlib-licensed; conda-forge `nsis`).
        """
        import os
        import shutil
        import subprocess
        import tempfile

        compiler = os.environ.get("FOAMCAD_MAKENSIS") or shutil.which("makensis")
        if not compiler:
            self.skipTest("makensis not available (set FOAMCAD_MAKENSIS)")
        with tempfile.TemporaryDirectory() as temporary:
            stage, out = Path(temporary) / "stage", Path(temporary) / "out"
            (stage / "bin").mkdir(parents=True)
            branding = stage / "Mod" / "FoamCAD" / "Resources" / "branding"
            branding.mkdir(parents=True)
            out.mkdir()
            (stage / "LICENSES").mkdir()
            (stage / "LICENSES" / "LGPL-2.1.txt").write_text("licence\n", encoding="utf-8")
            (stage / "bin" / "foamcad.bat").write_text("@echo off\n", encoding="utf-8")
            (stage / "bundle-manifest.json").write_text("{}\n", encoding="utf-8")
            shutil.copy2(MODULE / "Resources" / "branding" / "foamcad.ico", branding)
            done = subprocess.run(
                [compiler, "-V2", f"-DSTAGE_DIR={stage}", f"-DOUTPUT_DIR={out}",
                 str(MODULE / "Distribution" / "FoamCAD-installer.nsi")],
                capture_output=True, text=True, errors="replace", timeout=300)
            self.assertEqual(done.returncode, 0, done.stdout[-2000:] + done.stderr[-2000:])
            built = list(out.glob("FoamCAD-*-Windows-x86_64.exe"))
            self.assertEqual(len(built), 1)
            # BUG-1203: the embedded manifest decides whether Windows raises UAC.
            manifest = built[0].read_bytes()
            self.assertIn(b'level="asInvoker"', manifest)
            self.assertNotIn(b"highestAvailable", manifest)
            self.assertNotIn(b"requireAdministrator", manifest)


class ShellFixTests(unittest.TestCase):
    def test_cut_is_ctrl_x_and_replaces_the_stock_cut_in_the_tree(self):
        source = (MODULE / "Gui" / "commands_display.py").read_text(encoding="utf-8")
        self.assertRegex(source, r'"Accel":\s*"Ctrl\+X"')
        self.assertRegex(source, r'\{"remove": "Std_Cut"\}')
        self.assertRegex(source, r'\{"insert": "FoamCAD_CutToClipboard", "menuItem": "Std_Cut"\}')

    def test_history_menu_inserts_do_not_depend_on_std_cut_surviving(self):
        # BUG-2955 r2: the history rows ride in the manipulator that removes Std_Cut, ahead of the removal; a
        # manipulator of their own (anchored on either Cut) depends on an order manipulators do not have.
        source = (MODULE / "Gui" / "commands_history.py").read_text(encoding="utf-8")
        self.assertNotIn("addWorkbenchManipulator", source)
        display = (MODULE / "Gui" / "commands_display.py").read_text(encoding="utf-8")
        self.assertLess(display.index("*_history_tree_entries()"), display.index('{"remove": "Std_Cut"}'))

    def test_preferences_icon_is_a_stock_svg(self):
        from Gui.icon_map import ICON_MAP, missing_source_icons

        self.assertIn("options", ICON_MAP)
        self.assertEqual(missing_source_icons().get("options"), None)
        source = (MODULE / "Gui" / "preferences_page.py").read_text(encoding="utf-8")
        self.assertIn('name = "preferences-foamcad"', source)
        self.assertIn('icon_path("options")', source)


class CMakeListingTests(unittest.TestCase):
    def test_new_sources_are_listed(self):
        cmake = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        for path in ("Gui/named_views.py", "Gui/capture.py", "Gui/frame_sampler.py",
                     "Gui/ribbon_customize.py", "Gui/command_help.py", "Gui/accessibility.py",
                     "Gui/update_check.py", "Gui/commands_views.py", "Test/test_a10_ux_shell.py"):
            self.assertRegex(cmake, re.escape(path))


if __name__ == "__main__":
    unittest.main()
