# SPDX-License-Identifier: LGPL-2.1-or-later
"""R5 P13 and P14: the seeded defaults, checked against FoamCAD's own source.

Two kinds of claim are made by `foamcad/support/defaults.py` and both are
checkable here without a running application.

The first is a *correspondence* claim: every key named is a parameter FoamCAD
actually reads, and the navigation style named really does bind the middle
button to spin and Shift with it to pan. Asserting that against strings typed
in this file would only prove they were copied twice, so these tests read the
FoamCAD sources out of the tree -- `Gui/Navigation/` for the style's combo
switch, `Quarter/Mouse.cpp` for which physical button `BUTTON3` is,
`Mod/Sketcher/Gui/` for the grid and snap keys. A rebase that renamed or
rebound any of them fails here rather than at the user's mouse.

The second is a *behavioural* claim about seeding: it happens once, and it
never overwrites a value the user already has. `apply_defaults` takes the
parameter-group factory as an argument, so stub groups exercise all of it.
"""

from __future__ import annotations

import ast
import re
import sys
import unittest
from pathlib import Path


_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_MODULE))

from foamcad.support.defaults import (  # noqa: E402
    DEFAULT_UNDO_DEPTH,
    DEFAULTS,
    DOCUMENT_GROUP,
    DRAFT_GROUP,
    GENERAL_GROUP,
    MARKER_GROUP,
    PART_GROUP,
    PROFILE_REVISION,
    REVISIONS,
    SEED_MARKER,
    SETTERS,
    SKETCH_GROUP,
    SKETCHER_GROUP,
    SNAP_GROUP,
    VIEW_GROUP,
    apply_defaults,
    describe,
    existing_names,
    groups,
    pending,
    settings,
)


#: The bare `case BUTTON3DOWN:` arm and the mode it sets, skipping any
#: intervening statements but stopping at the next `case`.
_BARE_MIDDLE = r"case BUTTON3DOWN:(?:[^c]|c(?!ase))*?newmode = NavigationStyle::(\w+);"

#: The navigation style the profile names, read off the table rather than
#: repeated, so this file cannot disagree with the module about it.
STYLE = dict(
    (setting.name, setting.value) for setting in settings("P14")
)["NavigationStyle"]


def _foamcad_source(relative):
    """A file under the FoamCAD source tree, or `None` when it is not here.

    The distribution is built from this tree, so the sources are normally
    present. When they are not -- an installed-package run -- the
    correspondence tests skip rather than fail, because their absence says
    nothing about whether the defaults are right.
    """
    root = _MODULE.parents[1]  # .../src/Mod/FoamCAD -> .../src
    path = root / relative
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def _style_source(style):
    return _foamcad_source("Gui/Navigation/%s.cpp" % style.split("::", 1)[1])


#: P24 lane 3-C: the r16 keys (Hatch and Scale panels start on the MCP route's defaults).
R16 = ("HatchPatternName", "HatchPatternScale", "ScaleUniform")
#: PLAN-027 D33: the r17 key (Sketcher removes redundant constraints itself).
R17 = ("AutoRemoveRedundants",)
#: BUG-4500: the r19 key (vertex buffers instead of immediate mode).
R19 = ("UseVBO",)
#: PLAN-034 D4: the r20 key (the default workbench is FoamCAD Model).
R20 = ("AutoloadModule",)


def before_r16(plan):
    """*plan* without the r16 and later settings: the tests of earlier revisions are about those revisions."""
    return tuple(setting for setting in plan if setting.since not in ("r16", "r17", "r18", "r19", "r20"))


def before_r17(plan):
    """*plan* without the r17 and later settings."""
    return tuple(setting for setting in plan if setting.since not in ("r17", "r18", "r19", "r20"))


def before_r18(plan):
    """*plan* without the r18 and later settings."""
    return tuple(setting for setting in plan if setting.since not in ("r18", "r19", "r20"))


def before_r19(plan):
    """*plan* without the r19 and later settings."""
    return tuple(setting for setting in plan if setting.since not in ("r19", "r20"))


def before_r20(plan):
    """*plan* without the r20 settings."""
    return tuple(setting for setting in plan if setting.since != "r20")


class TestTheStyleIsOneFoamCADShips(unittest.TestCase):
    """P14's style must exist, spelled the way the type system spells it."""

    def test_the_profile_names_a_style_by_its_registered_type_name(self):
        # TYPESYSTEM_SOURCE stringifies its first argument, so the value in
        # the parameter file is exactly "Gui::<Class>".
        self.assertTrue(STYLE.startswith("Gui::"), STYLE)
        self.assertTrue(STYLE.endswith("NavigationStyle"), STYLE)

    def test_the_style_class_is_in_the_tree(self):
        source = _style_source(STYLE)
        if source is None:
            self.skipTest("FoamCAD Gui/Navigation sources are not in this tree")
        self.assertIn("TYPESYSTEM_SOURCE(%s," % STYLE, source)

    def test_the_style_binds_the_middle_button_to_spin(self):
        source = _style_source(STYLE)
        if source is None:
            self.skipTest("FoamCAD Gui/Navigation sources are not in this tree")
        spin = re.search(_BARE_MIDDLE, source)
        self.assertIsNotNone(spin, "no bare middle-button case")
        self.assertEqual(
            spin.group(1),
            "DRAGGING",
            "the middle button no longer spins in %s" % STYLE,
        )

    def test_the_style_binds_shift_and_the_middle_button_to_pan(self):
        source = _style_source(STYLE)
        if source is None:
            self.skipTest("FoamCAD Gui/Navigation sources are not in this tree")
        pan = re.search(
            r"case SHIFTDOWN \| BUTTON3DOWN:\s*newmode = NavigationStyle::(\w+);",
            source,
        )
        self.assertIsNotNone(pan, "no Shift + middle-button case")
        self.assertEqual(
            pan.group(1),
            "PANNING",
            "Shift with the middle button no longer pans in %s" % STYLE,
        )

    def test_the_middle_button_is_the_one_qt_calls_middle(self):
        # BUTTON3 is only "the middle button" because Quarter maps it that way;
        # the two tests above mean nothing without this one.
        source = _foamcad_source("Gui/Quarter/Mouse.cpp")
        if source is None:
            self.skipTest("FoamCAD Quarter sources are not in this tree")
        mapping = re.search(
            r"case Qt::MiddleButton:\s*this->mousebutton->setButton\("
            r"SoMouseButtonEvent::(BUTTON\d)\);",
            source,
        )
        self.assertIsNotNone(mapping, "the Qt button mapping changed shape")
        self.assertEqual(mapping.group(1), "BUTTON3")

    def test_the_foamcad_default_is_not_what_we_want(self):
        # P14 exists because the shipped default differs. If CAD ever bound the
        # middle button to spin, this profile would be redundant and should be
        # reconsidered rather than left in place unexamined.
        self.assertNotEqual(STYLE, "Gui::CADNavigationStyle")
        source = _foamcad_source("Gui/Navigation/CADNavigationStyle.cpp")
        if source is None:
            self.skipTest("FoamCAD Gui/Navigation sources are not in this tree")
        bare = re.search(_BARE_MIDDLE, source)
        self.assertIsNotNone(bare)
        self.assertEqual(
            bare.group(1),
            "PANNING",
            "FoamCAD's default now spins on the middle button; re-read P14",
        )


class TestEveryKeyIsOneFoamCADReads(unittest.TestCase):
    """Configuration, not code: nothing here may be a FoamCAD invention."""

    def test_the_view_keys_are_read_by_the_navigation_style(self):
        source = _foamcad_source("Gui/Navigation/NavigationStyle.cpp")
        if source is None:
            self.skipTest("FoamCAD Gui/Navigation sources are not in this tree")
        checked = 0
        for setting in settings("P14"):
            if setting.name == "NavigationStyle":
                continue  # read by View3DSettings, checked below
            self.assertIn(
                '"%s"' % setting.name,
                source,
                "%s is not a parameter NavigationStyle reads" % setting.name,
            )
            checked += 1
        self.assertGreaterEqual(checked, 2, "nothing was audited")

    def test_the_style_key_is_read_where_the_viewer_reads_it(self):
        source = _foamcad_source("Gui/View3DSettings.cpp")
        if source is None:
            self.skipTest("FoamCAD Gui sources are not in this tree")
        self.assertIn('GetASCII("NavigationStyle"', source)

    def test_the_grid_key_is_read_by_the_sketch_view_provider(self):
        source = _foamcad_source("Mod/Sketcher/Gui/ViewProviderSketch.cpp")
        if source is None:
            self.skipTest("FoamCAD Sketcher sources are not in this tree")
        self.assertIn('updateBoolProperty("ShowGrid"', source)
        self.assertIn(SKETCH_GROUP, source)

    def test_the_snap_key_is_read_by_the_snap_manager(self):
        source = _foamcad_source("Mod/Sketcher/Gui/SnapManager.cpp")
        if source is None:
            self.skipTest("FoamCAD Sketcher sources are not in this tree")
        self.assertIn('{"SnapToGrid"', source)
        self.assertIn(SNAP_GROUP.rsplit(":", 1)[-1], source)

    def test_the_draft_grid_key_is_read_by_the_snapper_and_ships_on(self):
        # BUG-012: the seed is worth having only because Draft ships it true.
        snapper = _foamcad_source("Mod/Draft/draftguitools/gui_snapper.py")
        prefs = _foamcad_source("Mod/Draft/Resources/ui/preferences-draftsnap.ui")
        if snapper is None or prefs is None:
            self.skipTest("FoamCAD Draft sources are not in this tree")
        self.assertIn('params.get_param("alwaysShowGrid")', snapper)
        self.assertRegex(
            prefs,
            r'(?s)checkBox_alwaysShowGrid.*?<bool>true</bool>.*?<cstring>alwaysShowGrid</cstring>',
        )

    def test_the_sketch_escape_key_is_read_by_the_sketch_editor(self):
        # PLAN-021 A3-04: off, so Esc never leaves the sketch (the editor clears the selection instead).
        provider = _foamcad_source("Mod/Sketcher/Gui/ViewProviderSketch.cpp")
        dialog = _foamcad_source("Mod/Sketcher/Gui/TaskDlgEditSketch.cpp")
        if provider is None or dialog is None:
            self.skipTest("FoamCAD Sketcher sources are not in this tree")
        self.assertIn('GetBool("LeaveSketchWithEscape", true)', provider)
        self.assertIn(SKETCHER_GROUP, provider)
        self.assertIn('setEscapeButtonEnabled(hGrp->GetBool("LeaveSketchWithEscape", true))', dialog)

    def test_the_draft_snap_key_is_read_by_the_snapper_in_its_snap_order(self):
        # PLAN-021 A3-20: one character per entry of Snapper.snaps, stock "100000000000000" (lock only).
        snapper = _foamcad_source("Mod/Draft/draftguitools/gui_snapper.py")
        params = _foamcad_source("Mod/Draft/draftutils/params.py")
        if snapper is None or params is None:
            self.skipTest("FoamCAD Draft sources are not in this tree")
        self.assertIn('params.get_param("snapModes")', snapper)
        self.assertRegex(params, r'"snapModes":\s+\("string",\s+"100000000000000"\)')
        names = re.findall(r"'(\w+)',?\s+# \d+|\"(\w+)\",\s+# \d+",
                           snapper[snapper.index("self.snaps = ["):snapper.index("self.init_active_snaps()")])
        order = [a or b for a, b in names]
        self.assertEqual(len(order), 15)
        value = next(s.value for s in settings("A3-20"))
        self.assertEqual(len(value), len(order))
        self.assertEqual({name for name, bit in zip(order, value) if bit == "1"},
                         {"Lock", "Extension", "Endpoint", "Midpoint", "Perpendicular", "Center", "Ortho",
                          "Intersection"})

    def test_the_deviation_key_is_read_by_the_part_view_provider(self):
        # BUG-078: seeded only because the stock default is the finer 0.2.
        source = _foamcad_source("Mod/Part/Gui/ViewProviderExt.cpp")
        if source is None:
            self.skipTest("FoamCAD Part sources are not in this tree")
        self.assertIn('hGrp->GetFloat("MeshDeviation", 0.2)', source)
        # BUG-2167: the cap is off (0) in stock FoamCAD; FoamCAD seeds it.
        self.assertIn('GetFloat("MeshDeviationMaxAbsolute", 0.0)', source)
        # BUG-2268: so is the angle cap.
        self.assertIn('GetFloat("MeshAngularDeflectionMax", 0.0)', source)
        self.assertIn('"User parameter:BaseApp/Preferences/Mod/Part"', source)

    def test_the_undo_depth_key_is_read_by_the_gui_document_and_ships_at_20(self):
        # BUG-242: seeded only because the stock default is 20.
        document = _foamcad_source("Gui/Document.cpp")
        page = _foamcad_source("Gui/PreferencePages/DlgSettingsDocument.ui")
        if document is None or page is None:
            self.skipTest("FoamCAD Gui sources are not in this tree")
        self.assertIn('hGrp->GetInt("MaxUndoSize", 20)', document)
        self.assertIn('"User parameter:BaseApp/Preferences/Document"', document)
        # The Preferences spin box edits the same key, so it shows the seeded value.
        self.assertRegex(page, r'(?s)prefUndoRedoSize.*?<cstring>MaxUndoSize</cstring>\s*</property>\s*'
                               r'<property name="prefPath" stdset="0">\s*<cstring>Document</cstring>')
        self.assertEqual(DEFAULT_UNDO_DEPTH, 100)

    def test_both_sketch_keys_ship_off(self):
        # P13 is only worth doing because they do. If FoamCAD ever defaulted
        # them on, these entries become noise and should be removed.
        grid = _foamcad_source("Mod/Sketcher/Gui/ViewProviderSketch.cpp")
        snap = _foamcad_source("Mod/Sketcher/Gui/SnapManager.cpp")
        if grid is None or snap is None:
            self.skipTest("FoamCAD Sketcher sources are not in this tree")
        self.assertIn('updateBoolProperty("ShowGrid", &Client.ShowGrid, false)', grid)
        self.assertIn(
            'client.snapToGridRequested = hGrp->GetBool(parametername.c_str(), false)',
            snap,
        )

    def test_the_docstring_says_both_sketch_keys_are_seeded_on(self):
        # BUG-2935: the module text said both keys "ship off" while the table seeds them on.
        import foamcad.support.defaults as module

        seeded = {s.name: s.value for s in DEFAULTS if s.name in ("ShowGrid", "SnapToGrid")}
        self.assertEqual(seeded, {"ShowGrid": True, "SnapToGrid": True})
        text = " ".join(module.__doc__.split())
        self.assertIn("ship off in the stock Sketcher, so FoamCAD seeds both on", text)
        self.assertNotIn("`SnapToGrid` both ship off.", text)

    def test_the_groups_are_foamcads_groups(self):
        self.assertEqual(VIEW_GROUP, "User parameter:BaseApp/Preferences/View")
        self.assertEqual(
            SKETCH_GROUP, "User parameter:BaseApp/Preferences/Mod/Sketcher/General"
        )
        self.assertEqual(
            SNAP_GROUP, "User parameter:BaseApp/Preferences/Mod/Sketcher/Snap"
        )
        self.assertEqual(DRAFT_GROUP, "User parameter:BaseApp/Preferences/Mod/Draft")
        self.assertEqual(PART_GROUP, "User parameter:BaseApp/Preferences/Mod/Part")
        self.assertEqual(DOCUMENT_GROUP, "User parameter:BaseApp/Preferences/Document")
        self.assertEqual(SKETCHER_GROUP, "User parameter:BaseApp/Preferences/Mod/Sketcher")
        self.assertEqual(groups(), (VIEW_GROUP, SKETCH_GROUP, SNAP_GROUP, DRAFT_GROUP, PART_GROUP,
                                    DOCUMENT_GROUP, SKETCHER_GROUP, GENERAL_GROUP))

    def test_the_marker_lives_in_foamcads_own_group(self):
        # A FoamCAD key written into FoamCAD's namespace would follow the user
        # into a plain FoamCAD install and mean nothing there.
        self.assertEqual(
            MARKER_GROUP, "User parameter:BaseApp/Preferences/Mod/FoamCAD"
        )
        self.assertNotIn(SEED_MARKER, {setting.name for setting in DEFAULTS})
        self.assertNotIn(MARKER_GROUP, groups())

    def test_every_setting_names_a_plan_item_and_a_reason(self):
        for setting in DEFAULTS:
            self.assertIn(setting.kind, SETTERS, setting.name)
            self.assertRegex(setting.item, r"^(P\d+|BUG-\d{3,}|A\d-\d\d|PLAN-\d+ D\d+)$", setting.name)
            self.assertGreater(len(setting.why), 20, setting.name)

    def test_the_kinds_are_the_ones_getcontents_reports(self):
        # `pending` compares a plan against a group's contents by name, and the
        # kinds are spelled to match so the two vocabularies cannot drift.
        self.assertTrue(set(SETTERS) <= {"String", "Boolean", "Integer", "Float"})

    def test_the_table_covers_both_plan_items_and_nothing_else(self):
        self.assertEqual({setting.item for setting in DEFAULTS}, {"P13", "P14", "BUG-078", "BUG-242", "BUG-347", "BUG-2166", "BUG-2268", "BUG-2271",
                                                                  "A3-04", "A3-20", "BUG-2945", "BUG-3088", "BUG-3786",
                                                                  "BUG-4500", "PLAN-034 D4"})
        # PLAN-021 A3-04: Esc never leaves the sketch; A3-20: Draft snaps to ends, middles and centres by default.
        self.assertEqual([(s.group, s.name, s.value) for s in settings("A3-04")],
                         [(SKETCHER_GROUP, "LeaveSketchWithEscape", False)])
        self.assertEqual([(s.group, s.name, s.value) for s in settings("A3-20")],
                         [(DRAFT_GROUP, "snapModes", "101001110111000")])
        self.assertEqual({setting.name for setting in settings("BUG-078")}, {"MeshDeviation"})
        self.assertEqual({setting.name for setting in settings("BUG-242")}, {"MaxUndoSize"})
        self.assertEqual({setting.name for setting in settings("BUG-347")}, {"SavePicture"})
        # BUG-2268 took over BUG-2167's sag cap (5 -> 0.5 -> 2 mm, BUG-2276) and added the angle cap.
        self.assertEqual({setting.name for setting in settings("BUG-2268")},
                         {"MeshDeviationMaxAbsolute", "MeshAngularDeflectionMax"})
        self.assertEqual({setting.name for setting in settings("BUG-2166")}, {"BackgroundMeshFaces"})
        self.assertEqual({setting.name for setting in settings("BUG-2271")}, {"UseFCBakExtension"})
        # PLAN-019 P4: the topology copy before the mesh thread costs ~0.23 ms a face; BUG-4409: 20 faces and up go to
        # the thread, the value the offload host sets
        self.assertEqual(next(s.value for s in settings("BUG-2166")), 20)
        self.assertEqual(
            {setting.name for setting in settings("P14")},
            {"NavigationStyle", "ZoomAtCursor", "RotationMode"},
        )
        self.assertEqual(
            {setting.name for setting in settings("P13")},
            {"ShowGrid", "SnapToGrid", "alwaysShowGrid"},
        )
        self.assertEqual(settings(), DEFAULTS)
        self.assertEqual(settings("P9"), ())

    def test_no_key_is_listed_twice_in_a_group(self):
        seen = set()
        for setting in DEFAULTS:
            key = (setting.group, setting.name)
            self.assertNotIn(key, seen, "%s is listed twice" % setting.name)
            seen.add(key)


class _Group:
    """What `ParameterGrp` gives back, reduced to what `apply_defaults` uses."""

    KINDS = {str: "String", bool: "Boolean", int: "Integer", float: "Float"}

    def __init__(self, contents=None):
        self.values = dict(contents or {})
        self.writes = []

    def GetContents(self):  # noqa: N802 - FoamCAD API
        if not self.values:
            return None
        return [
            (self.KINDS[type(value)], name, value)
            for name, value in self.values.items()
        ]

    def GetString(self, name, default=""):  # noqa: N802 - FoamCAD API
        return self.values.get(name, default)

    def _set(self, kind, name, value):
        self.writes.append((kind, name, value))
        self.values[name] = value

    def SetString(self, name, value):  # noqa: N802 - FoamCAD API
        self._set("String", name, value)

    def SetBool(self, name, value):  # noqa: N802 - FoamCAD API
        self._set("Boolean", name, value)

    def SetInt(self, name, value):  # noqa: N802 - FoamCAD API
        self._set("Integer", name, value)

    def SetFloat(self, name, value):  # noqa: N802 - FoamCAD API
        self._set("Float", name, value)



class _ParamGet:
    """`FoamApp.ParamGet`, reduced to handing back one group per path."""

    def __init__(self, contents=None):
        self.groups = {}
        for path, values in (contents or {}).items():
            self.groups[path] = _Group(values)
        self.asked = []

    def __call__(self, path):
        self.asked.append(path)
        if path not in self.groups:
            self.groups[path] = _Group()
        return self.groups[path]

    def writes(self, path=""):
        if path:
            return list(self.groups[path].writes)
        return [w for group in self.groups.values() for w in group.writes]


class TestWhichSettingsGetWritten(unittest.TestCase):
    def test_a_fresh_profile_gets_the_whole_table(self):
        self.assertEqual(pending({}), DEFAULTS)
        self.assertEqual(pending(None), DEFAULTS)

    def test_a_key_the_user_already_has_is_left_alone(self):
        plan = pending({VIEW_GROUP: {"NavigationStyle"}})
        self.assertNotIn(
            "NavigationStyle",
            {setting.name for setting in plan},
            "an existing navigation choice would be overwritten",
        )
        self.assertEqual(len(plan), len(DEFAULTS) - 1)

    def test_a_key_present_in_another_group_does_not_shadow_this_one(self):
        # ShowGrid lives in the Sketcher group; a ShowGrid in the View group
        # is a different parameter and must not suppress the seed.
        plan = pending({VIEW_GROUP: {"ShowGrid"}})
        self.assertIn("ShowGrid", {setting.name for setting in plan})
        self.assertEqual(len(plan), len(DEFAULTS))

    def test_a_seeded_profile_gets_nothing(self):
        self.assertEqual(pending({}, PROFILE_REVISION), ())
        # A marker this module does not know -- a newer FoamCAD's -- is never
        # read as "older than everything".
        self.assertEqual(pending({}, "anything at all"), ())

    def test_the_marker_beats_the_absence_of_every_key(self):
        # The user cleared the keys after being seeded; that is a choice too.
        self.assertEqual(pending({}, PROFILE_REVISION), ())

    def test_every_setting_names_a_known_revision(self):
        for setting in DEFAULTS:
            self.assertIn(setting.since, REVISIONS, setting.name)
        self.assertEqual(PROFILE_REVISION, REVISIONS[-1])

    def test_an_older_profile_gets_only_the_settings_added_since(self):
        # BUG-012: an r5 profile never saw alwaysShowGrid; BUG-078: nor
        # MeshDeviation, which is all an r6 profile is offered.
        plan = before_r16(pending({}, "r5"))
        CAP, BG, ANG = "MeshDeviationMaxAbsolute", "BackgroundMeshFaces", "MeshAngularDeflectionMax"
        BAK = "UseFCBakExtension"
        ESC, SNAPS = "LeaveSketchWithEscape", "snapModes"
        self.assertEqual([setting.name for setting in plan],
                         ["alwaysShowGrid", "MeshDeviation", "MaxUndoSize", "SavePicture", CAP, ANG, BAK, ESC, SNAPS])
        self.assertEqual(plan, tuple(s for s in DEFAULTS if s.since in ("r6", "r7", "r8", "r9", "r10", "r11", "r12", "r13",
                                                                         "r14", "r15")))
        self.assertEqual([setting.name for setting in before_r16(pending({}, "r6"))],
                         ["MeshDeviation", "MaxUndoSize", "SavePicture", CAP, ANG, BAK, ESC, SNAPS])
        # BUG-242: a profile seeded before r8 gets the undo depth, unless it has its own.
        self.assertEqual([setting.name for setting in before_r16(pending({}, "r7"))],
                         ["MaxUndoSize", "SavePicture", CAP, ANG, BAK, ESC, SNAPS])
        self.assertEqual([setting.name for setting in before_r16(pending({DOCUMENT_GROUP: {"MaxUndoSize"}}, "r7"))],
                         ["SavePicture", CAP, ANG, BAK, ESC, SNAPS])
        # BUG-347: an r8 profile gets the screenshot renderer, unless it has its own.
        self.assertEqual([setting.name for setting in before_r16(pending({}, "r8"))], ["SavePicture", CAP, ANG, BAK, ESC, SNAPS])
        r14 = {SKETCHER_GROUP: {ESC}, DRAFT_GROUP: {SNAPS}}
        self.assertEqual(before_r16(pending({VIEW_GROUP: {"SavePicture"}, PART_GROUP: {CAP, BG, ANG}, DOCUMENT_GROUP: {BAK}, **r14},
                                 "r8")), ())
        # BUG-2166: an r9 profile gets the background mesh threshold (since BUG-4409 with r18), unless it has its own.
        self.assertEqual([setting.name for setting in before_r16(pending({}, "r9"))], [CAP, ANG, BAK, ESC, SNAPS])
        self.assertEqual(before_r16(pending({PART_GROUP: {CAP, BG, ANG}, DOCUMENT_GROUP: {BAK}, **r14}, "r9")), ())
        # PLAN-021 A3-04/A3-20: an r13 profile gets the two r14 keys, unless it has its own.
        self.assertEqual([setting.name for setting in before_r16(pending({}, "r13"))], [ESC, SNAPS])
        self.assertEqual(before_r16(pending(r14, "r13")), ())
        # r15: a profile the stock Sketcher preferences page saved holds LeaveSketchWithEscape = true (the stock
        # default); r14 skipped it, so r15 moves exactly that value to false and keeps a false.
        self.assertEqual([(s.name, s.value) for s in before_r16(pending(r14, "r14", {SKETCHER_GROUP: {ESC: "1"}}))], [(ESC, False)])
        self.assertEqual([(s.name, s.value) for s in before_r16(pending(r14, "r14", {SKETCHER_GROUP: {ESC: True}}))], [(ESC, False)])
        self.assertEqual(before_r16(pending(r14, "r14", {SKETCHER_GROUP: {ESC: False}})), ())
        self.assertEqual([setting.name for setting in before_r16(pending({}, "r14"))], [ESC])

    def test_an_r15_profile_gets_the_hatch_and_scale_defaults(self):
        # BUG-2945 / BUG-3088: the stock panels save their stock defaults on OK, so a profile holding exactly
        # those moves to the MCP route's; any other value is the user's and stays.
        self.assertEqual([(s.name, s.value) for s in before_r17(pending({}, "r15"))],
                         [("HatchPatternName", "Diagonal4"), ("HatchPatternScale", 1.0), ("ScaleUniform", True)])
        have = {DRAFT_GROUP: set(R16)}
        stock = {DRAFT_GROUP: {"HatchPatternName": "Diamond", "HatchPatternScale": 100.0, "ScaleUniform": "0"}}
        self.assertEqual([s.name for s in before_r17(pending(have, "r15", stock))], list(R16))
        own = {DRAFT_GROUP: {"HatchPatternName": "Brick", "HatchPatternScale": 20.0, "ScaleUniform": True}}
        self.assertEqual(before_r17(pending(have, "r15", own)), ())
        self.assertEqual(before_r17(pending({}, "r16")), ())

    def test_an_r16_profile_gets_auto_remove_redundants(self):
        # PLAN-027 D33 (BUG-3786): on, and the stock false the Sketcher page saves on OK moves too.
        self.assertEqual([(s.name, s.value) for s in before_r18(pending({}, "r16"))], [("AutoRemoveRedundants", True)])
        have = {SKETCHER_GROUP: set(R17)}
        self.assertEqual([s.name for s in before_r18(pending(have, "r16", {SKETCHER_GROUP: {"AutoRemoveRedundants": False}}))],
                         list(R17))
        self.assertEqual(before_r18(pending(have, "r16", {SKETCHER_GROUP: {"AutoRemoveRedundants": True}})), ())
        self.assertEqual(before_r18(pending({}, "r17")), ())

    def test_an_r17_profile_meshes_20_face_shapes_in_the_background(self):
        # BUG-4409: r10 seeded 100 and only the offload host lowered it to 20, so a profile that never started the
        # host (ERE-3) meshed the drone's 49-face PullResult in one open slice on the GUI thread (a 5 s hang dump).
        BG = "BackgroundMeshFaces"
        self.assertEqual([(s.group, s.name, s.value) for s in before_r19(pending({}, "r17"))], [(PART_GROUP, BG, 20)])
        have = {PART_GROUP: {BG}}
        for seeded in (100, "100", 500):  # what r10 and the P4 revision before it seeded: FoamCAD's choice
            self.assertEqual([s.name for s in before_r19(pending(have, "r17", {PART_GROUP: {BG: seeded}}))], [BG])
        self.assertEqual(before_r19(pending(have, "r17", {PART_GROUP: {BG: 40}})), ())  # the user's own value stays
        self.assertEqual(before_r19(pending(have, "r17")), ())  # no values: never overwrite
        self.assertEqual(before_r19(pending({}, "r18")), ())

    def test_an_r18_profile_draws_through_vertex_buffers(self):
        # BUG-4500: immediate mode drew a 2000-body assembly at 1.2-1.5 s a frame; vertex buffers at 80-100 ms.
        self.assertEqual([(s.group, s.name, s.value) for s in before_r20(pending({}, "r18"))], [(VIEW_GROUP, "UseVBO", True)])
        have = {VIEW_GROUP: {"UseVBO"}}
        for value in (False, "0", True):  # any value present is the user's: never overwritten, false included
            self.assertEqual(before_r20(pending(have, "r18", {VIEW_GROUP: {"UseVBO": value}})), ())
        self.assertEqual(before_r20(pending(have, "r18")), ())
        self.assertEqual(before_r20(pending({}, "r19")), ())

    def test_an_r19_profile_starts_in_foamcad_model(self):
        # PLAN-034 D4: the default workbench is FoamCAD Model. Part Design is the stock default that startup and
        # the stock Workbenches page wrote, so a profile holding it moves; any other workbench is a choice.
        KEY = "AutoloadModule"
        self.assertEqual([(s.group, s.name, s.value) for s in pending({}, "r19")], [(GENERAL_GROUP, KEY, "FoamCADModel")])
        have = {GENERAL_GROUP: {KEY}}
        self.assertEqual([s.name for s in pending(have, "r19", {GENERAL_GROUP: {KEY: "PartDesignWorkbench"}})], [KEY])
        for chosen in ("FoamCADPrepare", "PartWorkbench", "$LastModule", "FoamCADModel"):
            self.assertEqual(pending(have, "r19", {GENERAL_GROUP: {KEY: chosen}}), (), chosen)
        self.assertEqual(pending(have, "r19"), ())  # no values: never overwrite
        self.assertEqual(pending({}, "r20"), ())
        paramget = _ParamGet({GENERAL_GROUP: {KEY: "PartDesignWorkbench"}})
        marker = _Group()
        marker.SetString(SEED_MARKER, "r19")
        apply_defaults(paramget, marker)
        self.assertEqual(paramget(GENERAL_GROUP).values[KEY], "FoamCADModel")

    def test_an_r10_profile_gets_the_tighter_display_caps(self):
        # BUG-2268: r10 seeded a 5 mm sag cap. A profile still holding exactly that is
        # FoamCAD's choice, so it moves to 0.5 mm; any other value is the user's and stays.
        CAP, ANG, BAK = "MeshDeviationMaxAbsolute", "MeshAngularDeflectionMax", "UseFCBakExtension"
        self.assertEqual([s.name for s in before_r16(pending({}, "r10"))], [CAP, ANG, BAK, "LeaveSketchWithEscape", "snapModes"])
        seeded = {PART_GROUP: {CAP}, SKETCHER_GROUP: {"LeaveSketchWithEscape"}, DRAFT_GROUP: {"snapModes"}}
        self.assertEqual([s.name for s in before_r16(pending(seeded, "r10", {PART_GROUP: {CAP: 5.0}}))], [CAP, ANG, BAK])
        self.assertEqual([s.name for s in before_r16(pending(seeded, "r10", {PART_GROUP: {CAP: 2.0}}))], [ANG, BAK])
        self.assertEqual([s.name for s in before_r16(pending(seeded, "r10"))], [ANG, BAK])  # no values: never overwrite
        self.assertEqual(before_r16(pending({PART_GROUP: {CAP, ANG}, DOCUMENT_GROUP: {BAK}}, "r10", {PART_GROUP: {CAP: 5.0, ANG: 28.0}}))[0].value, 2.0)
        # (r14's two keys ride along with every pre-r14 plan; `seeded` holds them so the lists above stay about r10.)
        self.assertEqual(before_r16(pending({PART_GROUP: {CAP, ANG}}, "r12", {PART_GROUP: {CAP: 5.0}})), before_r16(pending({}, "r12")))

    def test_an_r11_profile_moves_off_the_r11_caps_only(self):
        # BUG-2276: r11 seeded 0.5 mm / 15 deg, which still dented a drone nose.
        # A profile holding exactly those gets 2 mm / 5 deg; its own values stay.
        CAP, ANG = "MeshDeviationMaxAbsolute", "MeshAngularDeflectionMax"
        both = {PART_GROUP: {CAP, ANG}, DOCUMENT_GROUP: {"UseFCBakExtension"},
                SKETCHER_GROUP: {"LeaveSketchWithEscape"}, DRAFT_GROUP: {"snapModes"}}
        plan = before_r16(pending(both, "r11", {PART_GROUP: {CAP: 0.5, ANG: 15.0}}))
        self.assertEqual([(s.name, s.value) for s in plan], [(CAP, 2.0), (ANG, 5.0)])
        self.assertEqual(before_r16(pending(both, "r11", {PART_GROUP: {CAP: 0.3, ANG: 12.0}})), ())
        self.assertEqual([s.name for s in before_r16(pending(both, "r11", {PART_GROUP: {CAP: 5.0, ANG: 9.0}}))], [CAP])

    def test_an_r10_profile_upgrade_rewrites_only_the_seeded_cap(self):
        marker = _Group()
        marker.SetString(SEED_MARKER, "r10")
        paramget = _ParamGet({PART_GROUP: {"MeshDeviationMaxAbsolute": 5.0, "MeshAngularDeflection": 28.5}})
        written = apply_defaults(paramget, marker)
        self.assertEqual([s.name for s in written],  # BUG-4409: the profile has no BackgroundMeshFaces, r18 adds it
                         ["BackgroundMeshFaces", "MeshDeviationMaxAbsolute", "MeshAngularDeflectionMax", "UseFCBakExtension",
                          "LeaveSketchWithEscape", "snapModes", *R16, *R17, *R19, *R20])
        self.assertEqual(paramget(PART_GROUP).values["MeshDeviationMaxAbsolute"], 2.0)
        self.assertEqual(paramget(PART_GROUP).values["MeshAngularDeflectionMax"], 5.0)
        self.assertEqual(paramget(PART_GROUP).values["MeshAngularDeflection"], 28.5)
        self.assertEqual(marker.GetString(SEED_MARKER), PROFILE_REVISION)

    def test_a_carried_over_profile_moves_to_the_dated_backup_name(self):
        # BUG-2271: v0-10 profiles hold UseFCBakExtension=0, which made every save warn.
        BAK = "UseFCBakExtension"
        old = {DOCUMENT_GROUP: {BAK}, SKETCHER_GROUP: {"LeaveSketchWithEscape"}, DRAFT_GROUP: {"snapModes"}}
        self.assertEqual([s.name for s in before_r16(pending(old, "r12", {DOCUMENT_GROUP: {BAK: False}}))], [BAK])
        self.assertEqual([s.name for s in before_r16(pending(old, "r12", {DOCUMENT_GROUP: {BAK: "0"}}))], [BAK])
        self.assertEqual([s.name for s in before_r16(pending(old, "r12", {DOCUMENT_GROUP: {BAK: "false"}}))], [BAK])
        self.assertEqual(before_r16(pending(old, "r12", {DOCUMENT_GROUP: {BAK: True}})), ())
        self.assertEqual(before_r16(pending(old, "r12")), ())  # no values: never overwrite
        self.assertEqual(before_r16(pending(old, "r13", {DOCUMENT_GROUP: {BAK: False}})), ())  # seeded once
        paramget = _ParamGet({DOCUMENT_GROUP: {BAK: False}})
        marker = _Group()
        marker.SetString(SEED_MARKER, "r12")
        apply_defaults(paramget, marker)
        self.assertIs(paramget(DOCUMENT_GROUP).values[BAK], True)

    def test_the_backup_warning_is_translated_and_names_no_legacy_extension(self):
        # BUG-2271: the warning text lives in src/Gui/Application.cpp.
        cpp = Path(__file__).resolve().parents[3] / "Gui" / "Application.cpp"
        text = cpp.read_text(encoding="utf-8")
        start = text.index("void Application::checkForDeprecatedSettings")
        body = text[start:text.index("void Application::checkForPreviousCrashes")]
        self.assertNotIn("FCStd#", body)
        self.assertIn("QCoreApplication::translate", body)

    def test_an_older_profile_keeps_a_new_key_it_already_set(self):
        self.assertEqual(before_r16(pending({DRAFT_GROUP: {"alwaysShowGrid", "snapModes"},
                                  PART_GROUP: {"MeshDeviation", "MeshDeviationMaxAbsolute", "BackgroundMeshFaces",
                                               "MeshAngularDeflectionMax"},
                                  DOCUMENT_GROUP: {"MaxUndoSize", "UseFCBakExtension"}, VIEW_GROUP: {"SavePicture"},
                                  SKETCHER_GROUP: {"LeaveSketchWithEscape"}}, "r5")), ())

    def test_reading_a_groups_contents(self):
        self.assertEqual(existing_names(None), frozenset())
        self.assertEqual(existing_names([]), frozenset())
        self.assertEqual(
            existing_names([("String", "NavigationStyle", "x"), ("Integer", "n", 1)]),
            frozenset({"NavigationStyle", "n"}),
        )


class TestSeedingTheGroups(unittest.TestCase):
    def test_a_first_run_writes_the_table_and_marks_it(self):
        paramget, marker = _ParamGet(), _Group()
        written = apply_defaults(paramget, marker)
        self.assertEqual(written, DEFAULTS)
        self.assertEqual(marker.GetString(SEED_MARKER), PROFILE_REVISION)

    def test_each_key_is_written_into_its_own_group(self):
        paramget, marker = _ParamGet(), _Group()
        apply_defaults(paramget, marker)
        for setting in DEFAULTS:
            self.assertIn(
                (setting.kind, setting.name, setting.value),
                paramget.writes(setting.group),
                "%s did not land in %s" % (setting.name, setting.group),
            )
        self.assertEqual(len(paramget.writes()), len(DEFAULTS))

    def test_every_group_is_asked_for_exactly_once(self):
        paramget, marker = _ParamGet(), _Group()
        apply_defaults(paramget, marker)
        self.assertEqual(paramget.asked, list(groups()))

    def test_each_value_is_written_with_the_setter_for_its_kind(self):
        types = {"String": str, "Boolean": bool, "Integer": int, "Float": float}
        paramget, marker = _ParamGet(), _Group()
        apply_defaults(paramget, marker)
        for kind, name, value in paramget.writes():
            self.assertIn(kind, SETTERS)
            self.assertIsInstance(value, types[kind])
            self.assertTrue(name)

    def test_a_second_run_writes_nothing(self):
        paramget, marker = _ParamGet(), _Group()
        apply_defaults(paramget, marker)
        for group in paramget.groups.values():
            group.writes.clear()
        again = apply_defaults(paramget, marker)
        self.assertEqual(again, ())
        self.assertEqual(
            paramget.writes(), [], "a restart overwrote the user's settings"
        )

    def test_a_restart_after_the_user_changed_a_setting_leaves_it(self):
        paramget, marker = _ParamGet(), _Group()
        apply_defaults(paramget, marker)
        paramget(VIEW_GROUP).SetString("NavigationStyle", "Gui::CADNavigationStyle")
        paramget(SNAP_GROUP).SetBool("SnapToGrid", False)
        for group in paramget.groups.values():
            group.writes.clear()
        apply_defaults(paramget, marker)
        self.assertEqual(paramget.writes(), [])
        self.assertEqual(
            paramget(VIEW_GROUP).GetString("NavigationStyle"),
            "Gui::CADNavigationStyle",
        )

    def test_a_migrating_user_keeps_the_settings_they_had(self):
        paramget = _ParamGet({
            VIEW_GROUP: {"NavigationStyle": "Gui::MayaGestureNavigationStyle"},
            SNAP_GROUP: {"SnapToGrid": False},
        })
        marker = _Group()
        written = apply_defaults(paramget, marker)
        names = {setting.name for setting in written}
        self.assertNotIn("NavigationStyle", names)
        self.assertNotIn("SnapToGrid", names)
        self.assertEqual(
            paramget(VIEW_GROUP).GetString("NavigationStyle"),
            "Gui::MayaGestureNavigationStyle",
        )
        self.assertFalse(paramget(SNAP_GROUP).values["SnapToGrid"])
        # The rest still applies -- zoom-at-cursor and the grid are not
        # bindings their old choices claim.
        self.assertEqual(names, {"ZoomAtCursor", "RotationMode", "ShowGrid", "alwaysShowGrid",
                                 "MeshDeviation", "MaxUndoSize", "SavePicture", "BackgroundMeshFaces",
                                 "MeshDeviationMaxAbsolute", "MeshAngularDeflectionMax", "UseFCBakExtension",
                                 "LeaveSketchWithEscape", "snapModes", *R16, *R17, *R19, *R20})

    def test_an_upgrade_writes_the_new_setting_and_restamps(self):
        marker = _Group()
        marker.SetString(SEED_MARKER, "r5")
        paramget = _ParamGet({VIEW_GROUP: {"NavigationStyle": "Gui::CADNavigationStyle"}})
        written = apply_defaults(paramget, marker)
        self.assertEqual([setting.name for setting in written],
                         ["alwaysShowGrid", "MeshDeviation", "MaxUndoSize", "SavePicture", "BackgroundMeshFaces",
                          "MeshDeviationMaxAbsolute", "MeshAngularDeflectionMax", "UseFCBakExtension",
                          "LeaveSketchWithEscape", "snapModes", *R16, *R17, *R19, *R20])
        self.assertFalse(paramget(DRAFT_GROUP).values["alwaysShowGrid"])
        self.assertEqual(
            paramget(VIEW_GROUP).GetString("NavigationStyle"), "Gui::CADNavigationStyle"
        )
        self.assertEqual(marker.GetString(SEED_MARKER), PROFILE_REVISION)

    def test_a_run_that_writes_nothing_still_marks_the_defaults_seeded(self):
        contents = {}
        for setting in DEFAULTS:
            contents.setdefault(setting.group, {})[setting.name] = setting.value
        paramget, marker = _ParamGet(contents), _Group()
        self.assertEqual(apply_defaults(paramget, marker), ())
        self.assertEqual(marker.GetString(SEED_MARKER), PROFILE_REVISION)

    def test_the_log_line_names_what_was_written(self):
        self.assertEqual(describe(()), "nothing to seed")
        line = describe(DEFAULTS)
        for setting in DEFAULTS:
            self.assertIn(setting.name, line)
        self.assertIn("Gui::BlenderNavigationStyle", line)


class TestSketchModeFacesTheSketch(unittest.TestCase):
    """P13's other half: entering the mode points the camera at the plane.

    The mode switch needs a GUI session, so what is checkable here is that it
    folds in the stock behaviour rather than inventing one -- and that the stock
    command still is what this claims it is.
    """

    def setUp(self):
        self.source = (_MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        self.tree = ast.parse(self.source)
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_face_the_sketch":
                self.helper = ast.unparse(node)
                return
        raise AssertionError("_face_the_sketch not found in Gui/ribbon.py")

    def test_the_camera_reads_the_editing_transform(self):
        self.assertIn("editDocument()", self.helper)
        self.assertIn("EditingTransform", self.helper)
        self.assertIn("setCameraOrientation", self.helper)
        self.assertIn("Rotation.Q", self.helper)

    def test_it_does_what_the_stock_command_does(self):
        # If `Sketcher_ViewSketch` ever grew a second step, folding in only the
        # first would leave sketch mode quietly different from the command it
        # replaces.
        source = _foamcad_source("Mod/Sketcher/Gui/Command.cpp")
        if source is None:
            self.skipTest("FoamCAD Sketcher sources are not in this tree")
        start = source.index("CmdSketcherViewSketch::activated")
        body = source[start:start + 900]
        self.assertIn("setCameraOrientation(", body)
        self.assertIn("EditingTransform", body)
        self.assertIn("Rotation.Q", body)
        self.assertEqual(
            body.count("runCommand("), 1, "ViewSketch grew a second step"
        )

    def test_entering_the_mode_faces_the_sketch(self):
        custom = ""
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_custom":
                custom = ast.unparse(node)
        self.assertIn("_face_the_sketch(gui_document)", custom)
        # After the edit opened, not instead of opening it.
        self.assertLess(
            custom.index("setEdit("), custom.index("_face_the_sketch(gui_document)")
        )

    def test_a_view_that_will_not_turn_does_not_fail_the_mode_switch(self):
        # The edit is the operation; the angle is a comfort. §3.10 asks that a
        # control work, and it did -- the sketch is open either way.
        self.assertIn("except Exception as exc:", self.helper)
        self.assertIn("PrintLog", self.helper)

    def test_the_camera_writes_nothing_to_the_document(self):
        for forbidden in ("recompute(", "openTransaction", "addObject("):
            self.assertNotIn(forbidden, self.helper)


class TestInitAppliesThem(unittest.TestCase):
    """The seeding has to be reached, and reached from the App side."""

    def setUp(self):
        self.source = (_MODULE / "Init.py").read_text(encoding="utf-8")
        start = self.source.index("Seeded defaults (R5 P13, P14)")
        end = self.source.index("Operating policy (15.8")
        self.block = self.source[start:end]

    def test_init_seeds_the_defaults(self):
        self.assertIn("apply_defaults(FoamApp.ParamGet, _params)", self.block)

    def test_init_defines_no_helper_and_opens_no_scope(self):
        # Init.py is exec'd with separate globals and locals, so a function or
        # a comprehension written there cannot see the rest of the file. That
        # is why `describe` lives in the module instead of here.
        code = "\n".join(
            line for line in self.block.splitlines()
            if not line.lstrip().startswith("#")
        )
        self.assertNotIn("def ", code)
        self.assertNotIn("lambda", code)
        self.assertNotIn(" for ", code)

    def test_a_failure_to_seed_does_not_stop_startup(self):
        self.assertIn("except Exception as _exc:", self.block)
        self.assertIn("PrintWarning", self.block)

    def test_the_seeding_runs_before_the_policy_resolves(self):
        # Not load-bearing, but ordering that reads as accidental invites a
        # later edit to reorder it: defaults are data and depend on nothing.
        self.assertLess(
            self.source.index("apply_defaults"),
            self.source.index("__foamcad_policy__"),
        )

    def test_the_defaults_module_imports_no_foamcad(self):
        source = (_MODULE / "foamcad" / "support" / "defaults.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("import FoamApp", source)
        self.assertNotIn("import PySide", source)


if __name__ == "__main__":
    unittest.main()
