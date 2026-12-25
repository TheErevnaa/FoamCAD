# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-closing live-Qt evidence for the approved FoamCAD GUI implementation."""

from __future__ import annotations

from pathlib import Path
import tempfile

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

from job_wait import resolve, wait_idle  # noqa: E402


PASS = "  [PASS]"
FAIL = "  [FAIL]"
_failures = []


def check(condition, description):
    line = f"{PASS if condition else FAIL} {description}"
    print(line, flush=True)
    if not condition:
        _failures.append(description)
    return condition


def _dock(window, name):
    return window.findChild(QtWidgets.QDockWidget, name)


def _process():
    QtWidgets.QApplication.processEvents()


def _wait(milliseconds=425):
    QtTest.QTest.qWait(milliseconds)
    _process()


def main():
    print("=" * 72)
    print("FoamCAD GUI implementation evidence")
    print("=" * 72)

    from Gui.icon_map import ICON_MAP
    from Gui.ribbon import RIBBON_NAME, _command_action, set_ui_mode
    from Gui.ribbon_spec import RIBBON_SPEC, TAB_ORDER, iter_buttons

    window = FoamGui.getMainWindow()
    check(isinstance(window, QtWidgets.QMainWindow), "the real FoamCAD main window is active")

    ribbon = _dock(window, RIBBON_NAME)
    check(ribbon is not None, "the singleton FoamCAD ribbon is installed")
    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    labels = tuple(tabs.tabText(index) for index in range(tabs.count())) if tabs else ()
    check(labels == TAB_ORDER, f"ribbon tab order is exact: {labels}")

    # The current default deliberately hides secondary tabs and keeps a
    # second, compact Design page in the widget tree. Expose All tools for
    # this full-inventory/reverse-sync check, then restore the user's preset.
    layout_prefs = FoamApp.ParamGet(
        "User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout")
    original_preset = layout_prefs.GetString("Preset", "compact")
    # D8 (BUG-3529): the Advanced tab of developer tools shows only in Advanced/Developer mode or with
    # ShowAdvancedTab, whatever the preset; turn it on for the full inventory and restore it afterwards.
    foamcad_prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    original_advanced = foamcad_prefs.GetBool("ShowAdvancedTab", False)
    if tabs is not None:
        foamcad_prefs.SetBool("ShowAdvancedTab", True)
        layout_prefs.SetString("Preset", "all")
        tabs._foamcad_layout_apply()
        check(all(tabs.isTabVisible(index) for index in range(tabs.count())),
              "All tools reveals every ribbon tab")

    # GP4 is interaction, not inventory.  Most ribbon tabs intentionally share
    # a workbench, so a naive workbench->tab timer can make them flash and jump
    # back to Design/Prepare.  Hold every tab beyond the 350 ms sync interval
    # and prove both the selected label and the owning workbench remain exact.
    if tabs is not None:
        for index, tab in enumerate(RIBBON_SPEC):
            tabs.setCurrentIndex(index)
            _wait()
            active = FoamGui.activeWorkbench()
            active_name = active.name() if active is not None else ""
            check(
                tabs.currentIndex() == index and tabs.currentWidget() is not None,
                f"{tab.label} remains selected after workbench reverse-sync",
            )
            check(
                active_name == tab.workbench,
                f"{tab.label} owns exact workbench {tab.workbench} ({active_name})",
            )

        # Direct Edit is merged into Design rather than owning a separate tab.
        # An external workbench change must still select the merged tab.
        FoamGui.activateWorkbench("FoamCADDirectEdit")
        _wait()
        check(tabs.tabText(tabs.currentIndex()) == "Design",
              "external Direct Edit activation synchronizes to Design")

    # QWidget, not QGroupBox.  A group box paints a titled rectangle with its
    # own background -- a shade off the tab page under every theme, and absent
    # from the approved design -- so ribbon groups are plain widgets now. The
    # base class also still matches a QGroupBox, so this cannot pass by simply
    # failing to notice a regression back to one; the explicit check below is
    # what forbids that.
    compact_page = tabs._foamcad_design_compact.widget(1) if tabs else None
    def full_page(widget):
        return compact_page is None or not compact_page.isAncestorOf(widget)

    groups = [
        widget for widget in window.findChildren(QtWidgets.QWidget)
        if widget.objectName().startswith("FoamCADRibbonGroup_") and full_page(widget)
    ]
    buttons = [
        widget for widget in window.findChildren(QtWidgets.QToolButton)
        if widget.objectName().startswith("FoamCADRibbon_") and full_page(widget)
    ]
    expected_groups = sum(len(tab.groups) for tab in RIBBON_SPEC)
    expected_buttons = sum(len(group.buttons) for tab in RIBBON_SPEC for group in tab.groups)
    check(len(groups) == expected_groups, f"ribbon has all {expected_groups} specified groups")
    check(len(buttons) == expected_buttons, f"ribbon has all {expected_buttons} specified buttons")

    # ---- chrome: the group must not draw a box (R3 WP-D) ------------------
    boxed = [group.objectName() for group in groups if isinstance(group, QtWidgets.QGroupBox)]
    check(not boxed, f"no ribbon group is a framed QGroupBox ({boxed})")

    captionless = []
    misplaced = []
    for group in groups:
        caption = getattr(group, "_foamcad_caption", None)
        if caption is None:
            captionless.append(group.objectName())
            continue
        if group.isHidden():
            # BUG-1094: the layout hides Measure/Drawing while the Drawing tab shows; a hidden group is never
            # laid out, so its caption is checked below where that group shows (BUG-3529).
            continue
        # The design puts the caption under the tools, not above them.
        siblings = [
            child for child in group.findChildren(QtWidgets.QWidget)
            if child.parent() is group and child is not caption
        ]
        if siblings and caption.y() <= max(child.y() for child in siblings):
            misplaced.append(group.objectName())
    check(not captionless, f"every ribbon group carries a caption ({captionless})")
    check(not misplaced, f"every caption sits below its tools ({misplaced})")

    separators = [
        widget for widget in window.findChildren(QtWidgets.QFrame)
        if widget.objectName() == "FoamCADRibbonSeparator" and full_page(widget)
    ]
    expected_separators = sum(max(0, len(tab.groups) - 1) for tab in RIBBON_SPEC)
    check(
        len(separators) == expected_separators,
        f"groups are divided by {expected_separators} rules, not frames ({len(separators)})",
    )

    # The mockup's "FC" marker is a reviewer overlay (body.show-fx), not chrome.
    marked = []
    for group in groups:
        caption = getattr(group, "_foamcad_caption", None)
        # Fall back to whatever title the widget carries, so a regression to a
        # QGroupBox is reported by this check rather than crashing it.
        text = caption.text() if caption is not None else (
            group.title() if hasattr(group, "title") else ""
        )
        if "FC" in text.split():
            marked.append(group.objectName())
    check(not marked, f"no caption leaks the review-mode FC marker ({marked})")

    # ---- split buttons: every variant is reachable (R3 WP-A) --------------
    menu_specs = {
        entry.action
        for tab in RIBBON_SPEC for group in tab.groups
        for button in group.buttons for entry in button.menu
    }
    live_menu_actions = set()
    for button in buttons:
        menu = button.menu()
        if menu is None:
            continue
        live_menu_actions.update(
            getattr(action, "_foamcad_action_name", "") for action in menu.actions()
        )
    unreachable = sorted(menu_specs - live_menu_actions)
    check(
        not unreachable,
        f"every split-button variant is on a live menu ({unreachable})",
    )
    check(
        len(menu_specs) >= 37,
        f"at least the original 37 tool variants remain specified ({len(menu_specs)})",
    )

    registered = set(FoamGui.listCommands())
    missing_actions = sorted({
        button.action for _tab, _group, button in iter_buttons()
        if button.action.startswith("FoamCAD_") and button.action not in registered
    })
    check(not missing_actions, f"all FoamCAD ribbon actions are registered ({missing_actions})")

    wrong_action = []
    for button in buttons:
        action_name = getattr(button, "_foamcad_action_name", "")
        action = getattr(button, "_foamcad_action", None)
        if action_name.startswith("FoamCAD_") and action is not _command_action(action_name):
            wrong_action.append(action_name)
    check(not wrong_action, f"ribbon buttons reuse the legacy command QActions ({wrong_action})")

    iconless = []
    for name in sorted({
        button.action for _tab, _group, button in iter_buttons()
        if button.action.startswith("FoamCAD_")
    }):
        try:
            info = FoamGui.Command.get(name).getInfo()
            pixmap = info.get("pixmap") or info.get("Pixmap") or ""
            if not pixmap or (
                not str(pixmap).startswith(":/") and not Path(str(pixmap)).is_file()
            ):
                iconless.append(f"{name}: {pixmap}")
        except Exception as exc:
            iconless.append(f"{name}: {exc}")
    blank_button_icons = sorted(
        getattr(button, "_foamcad_action_name", button.text())
        for button in buttons if button.icon().isNull()
    )
    # BUG-621/662: no literal ICON_MAP size (it broke on every concurrent icon addition).
    # The live shell must map every specified control's icon (rendering is checked below).
    unmapped = sorted({button.icon for _tab, _group, button in iter_buttons()} - set(ICON_MAP))
    check(not unmapped, f"the live shell's ICON_MAP covers every specified control ({unmapped})")
    check(not blank_button_icons, f"every specified ribbon button renders an icon ({blank_button_icons})")
    check(not iconless, f"every FoamCAD ribbon command reports a stock Pixmap ({iconless})")

    # BUG-3529: Simple hides the Drawing tab, so the Measure tab shows its Drawing group, caption under its tools.
    layout_prefs.SetString("Preset", "simple")
    tabs._foamcad_layout_apply()
    measure_drawing = next((group for group in groups
                            if group.objectName() == "FoamCADRibbonGroup_Measure_Drawing"), None)
    measure_index = next((index for index, tab in enumerate(RIBBON_SPEC) if tab.label == "Measure"), -1)
    if measure_index >= 0:
        tabs.setCurrentIndex(measure_index)
        _wait()
    drawing_caption = getattr(measure_drawing, "_foamcad_caption", None)
    drawing_tools = [child for child in measure_drawing.findChildren(QtWidgets.QWidget)
                     if child.parent() is measure_drawing and child is not drawing_caption
                     and not child.isHidden()] if measure_drawing is not None else []
    check(measure_drawing is not None and measure_drawing.isVisible() and drawing_caption is not None
          and drawing_tools and drawing_caption.y() > max(child.y() for child in drawing_tools),
          "Simple shows the Measure tab's Drawing group with its caption below its tools")

    layout_prefs.SetString("Preset", original_preset)
    foamcad_prefs.SetBool("ShowAdvancedTab", original_advanced)
    tabs._foamcad_layout_apply()

    expected_shell = (
        (QtWidgets.QDockWidget, "FoamCADStructure"),
        (QtWidgets.QDockWidget, "FoamCADOptions"),
        (QtWidgets.QDockWidget, "FoamCADToolGuides"),
        (QtWidgets.QToolBar, "FoamCADMiniBar"),
        (QtWidgets.QDockWidget, "FoamCADRuler"),
        (QtWidgets.QWidget, "FoamCADStatusZones"),
    )
    # Options is contextual and is installed by the first exact-entry command below.
    for cls, name in expected_shell[:1] + expected_shell[2:]:
        check(window.findChild(cls, name) is not None, f"{name} is installed")

    document = FoamApp.newDocument("GuiShellEvidence")
    FoamApp.setActiveDocument(document.Name)
    _process()

    FoamGui.runCommand("FoamCAD_CreateBox", 0)
    _process()
    options = _dock(window, "FoamCADOptions")
    check(options is not None and options._foamcad_tool_id == "Box", "Box activates contextual exact entry")
    if options is not None:
        exact = {"length": 12.5, "width": 7.25, "height": 3.5}
        for name, value in exact.items():
            options._foamcad_fields[name][0].setValue(value)
        result = resolve(options._foamcad_apply())
        document.recompute()
        boxes = [obj for obj in document.Objects if obj.TypeId == "Part::Box"]
        created = boxes[-1] if boxes else None
        check(result is not None and result.succeeded, "typed Box values commit through the Facade")
        check(
            created is not None
            and abs(float(created.Length) - 12.5) < 1e-9
            and abs(float(created.Width) - 7.25) < 1e-9
            and abs(float(created.Height) - 3.5) < 1e-9,
            "typed dimensions reach the created geometry exactly",
        )

    # Phase 2: Structure hosts FoamCAD's one native Gui::TreeWidget.  Assert
    # provenance and exercise native selection/visibility instead of a Python
    # copy with heuristic categories.
    structure = _dock(window, "FoamCADStructure")
    structure_tabs = getattr(structure, "_foamcad_tabs", None)
    structure_labels = tuple(
        structure_tabs.tabText(index) for index in range(structure_tabs.count())
    ) if structure_tabs else ()
    check(
        structure_labels == ("Structure", "Layers", "Selection", "Groups", "Views"),
        f"Structure panel tab strip is exact: {structure_labels}",
    )
    structure_tree = getattr(structure, "_foamcad_tree", None)
    check(
        structure_tree is not None
        and structure_tree is getattr(structure, "_foamcad_native_tree", None)
        and "TreeWidget" in str(structure_tree.metaObject().className()),
        "Structure embeds FoamCAD's native Gui::TreeWidget without a duplicate model",
    )

    def find_item(parent, label):
        children = (
            (parent.topLevelItem(index) for index in range(parent.topLevelItemCount()))
            if parent is structure_tree
            else (parent.child(index) for index in range(parent.childCount()))
        )
        for child in children:
            if child.text(0) == label:
                return child
            nested = find_item(child, label)
            if nested is not None:
                return nested
        return None

    # Polled, not sampled once: FoamCAD's tree repopulates on its own deferred
    # schedule after a document change, so a single lookup races the rebuild.
    box_item = None
    if structure_tree is not None and created is not None:
        for _attempt in range(20):
            _wait(100)
            box_item = find_item(structure_tree, created.Label)
            if box_item is not None:
                break
    _tree_state = (
        "dock=%s tree=%s top=%r" % (
            structure is not None,
            None if structure_tree is None else structure_tree.metaObject().className(),
            [] if structure_tree is None else [
                structure_tree.topLevelItem(i).text(0)
                for i in range(structure_tree.topLevelItemCount())
            ],
        )
    )
    check(box_item is not None,
          f"created source geometry appears in the native Structure tree ({_tree_state})")

    # Selection is exercised through Gui::Selection rather than by holding
    # QTreeWidgetItem handles.  FoamCAD's tree owns its items in C++ and
    # destroys and recreates them whenever a branch is populated, so a Python
    # wrapper returned by `child()` can already reference freed memory by the
    # next statement -- reproduced here with both FoamCAD timers stopped, which
    # rules out this shell as the cause and leaves it a property of the native
    # tree under PySide.  The product guarantee does not depend on those
    # handles: the dock hosts FoamCAD's own TreeWidget (asserted above) and that
    # tree stays wired to the one selection the rest of the application uses.
    FoamGui.Selection.clearSelection()
    _process()
    check(
        structure_tree is not None and not structure_tree.selectedItems(),
        "the hosted native tree starts from an empty selection",
    )
    FoamGui.Selection.addSelection(document.Name, created.Name)
    # FoamCAD applies a selection change to the tree from `selectTimer`, not
    # inline -- `TreeParams::SelectionTimeout` is 100 ms by default -- so a
    # single processEvents() samples before the sync has run.
    _synced = False
    for _attempt in range(12):
        _wait(80)
        if structure_tree.selectedItems():
            _synced = True
            break
    check(_synced, "selection reaches the hosted native Structure tree")
    before = bool(created.ViewObject.Visibility)
    FoamGui.runCommand("Std_ToggleVisibility")
    _process()
    check(
        bool(created.ViewObject.Visibility) is not before,
        "a native command acts on what the Structure tree shows as selected",
    )

    second = document.addObject("Part::Box", "ContextTool")
    second.Length, second.Width, second.Height = 2, 2, 2
    second.Placement.Base.x = 20
    document.recompute()

    context_cases = (
        ("FoamCAD_Select", "Select", ("intent", "selection_rules", "save_selection"), "face"),
        ("FoamCAD_Pull", "Pull", ('distance', 'mode', 'result_policy', 'symmetric', 'no_merge', 'target_body', 'up_to', 'up_to_offset', 'component_name', 'through_all', 'thickness', 'direction', 'direction_ref', 'direction_flip', 'draft', 'intent', 'seed', 'name', 'maintain_relations', 'relations', 'promote'), "face"),
        ("FoamCAD_MoveFace", "Move", ('target', 'copy', 'face_motion', 'distance', 'direction', 'face_rotation', 'face_axis', 'position_x', 'position_y', 'position_z', 'feature_x', 'feature_y', 'feature_z', 'rotation', 'axis', 'frame', 'reference', 'anchor_x', 'anchor_y', 'anchor_z', 'intent', 'seed', 'name', 'maintain_relations', 'relations'), "face"),
        ("FoamCAD_Fill", "Fill", ('variant', 'remap', 'intent', 'seed', 'name'), "face"),
        ("FoamCAD_DirectCombineMerge", "Combine", ('operation', 'base', 'tool', 'refine', 'merge_gap', 'swap', 'body_merge', 'suggest_walls', 'keep_overlap', 'keep_first', 'keep_second', 'name'), "two"),
        ("FoamCAD_EnclosureBox", "Enclosure", ('shape', 'template', 'upstream', 'downstream', 'side', 'top', 'bottom', 'flow_axis', 'up_axis', 'clearance_mode', 'pad_xmin', 'pad_xmax', 'pad_ymin', 'pad_ymax', 'pad_zmin', 'pad_zmax', 'sphere_size', 'radius', 'subtract_obstacles', 'suggest_farfield', 'name', 'tag_ground', 'tag_symmetry', 'tag_flow_ends', 'tag_rest'), "object"),
        ("FoamCAD_ExtractInternal", "Volume Extract", ("cap_openings", "name_caps", "use_seed", "seed_x", "seed_y", "seed_z", "leak_max_gap", "contact_tolerance", "classify_fluid"), "object"),
        ("FoamCAD_NameSurface", "Name Surface", ('members', 'name', 'export_name', 'role', 'lock_after_review', 'description', 'intent', 'remainder_of'), "face"),
        ("FoamCAD_NameVolume", "Name Volume", ('name', 'export_name', 'role', 'publish', 'description', 'lock_after_review'), "object"),
        ("FoamCAD_PrepSew", "Stitch", ('close_gaps', 'solid', 'remap', 'name', 'policy', 'tolerance', 'max_deviation'), "object"),
        ("FoamCAD_Measure", "Measure", ('whole_body', 'project_on', 'mass', 'material', 'density', 'section_plane', 'section_offset', 'show_com'), "object"),
    )
    for command, tool, expected_fields, selection_kind in context_cases:
        FoamGui.Selection.clearSelection()
        if selection_kind == "face":
            FoamGui.Selection.addSelection(document.Name, created.Name, "Face1")
        elif selection_kind == "two":
            FoamGui.Selection.addSelection(document.Name, created.Name)
            FoamGui.Selection.addSelection(document.Name, second.Name)
        else:
            FoamGui.Selection.addSelection(document.Name, created.Name)
        FoamGui.runCommand(command, 0)
        _process()
        options = _dock(window, "FoamCADOptions")
        actual_fields = tuple(options._foamcad_fields) if options is not None else ()
        check(
            options is not None and options._foamcad_tool_id == tool,
            f"active {tool} swaps the contextual Options content",
        )
        check(
            actual_fields == expected_fields,
            f"{tool} Options fields are exact: {actual_fields}",
        )
        if tool == "Name Surface" and options is not None:
            export = options._foamcad_fields["export_name"][0]
            export.setText("Bad Name")
            _process()
            check(not options._foamcad_apply_button.isEnabled(),
                  "invalid export name is refused live")
            export.setText("inlet_01")
            _process()
            check(options._foamcad_apply_button.isEnabled(),
                  "valid unique export name is accepted live")

    # Phase 3: viewport furniture and status zones are controls, not labels.
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(document.Name, created.Name, "Face1")
    FoamGui.runCommand("FoamCAD_Pull", 0)
    _process()
    options = _dock(window, "FoamCADOptions")
    guides = _dock(window, "FoamCADToolGuides")
    guide_buttons = getattr(guides, "_foamcad_buttons", [])
    check(
        tuple(button.text() for button in guide_buttons) ==
        ("Planar", "Radius", "Sketch Region", "Edge Round", "Revolve", "Sweep", "Conical", "Up To"),
        "Pull guides expose every implemented variant including Up To",
    )
    check(
        tuple(button.isEnabled() for button in guide_buttons) ==
        (True, True, True, True, True, True, True, True),
        "every implemented Pull guide is enabled",
    )
    if len(guide_buttons) >= 2:
        # A widget in a dock that is not the current tab cannot take keyboard
        # focus, so make the guides current before asking them to cycle -- the
        # same state the user is in when they reach for Tab.
        guides.show()
        guides.raise_()
        window.activateWindow()
        _wait(80)
        from Gui.toolguides import next_guide

        check(
            guide_buttons[0].focusPolicy() == QtCore.Qt.StrongFocus,
            "Pull guides accept keyboard focus (QToolButton defaults to NoFocus)",
        )
        check(
            next_guide(guide_buttons, guide_buttons[0]) is guide_buttons[1]
            and next_guide(guide_buttons, guide_buttons[-1]) is guide_buttons[0]
            and next_guide(guide_buttons, guide_buttons[0], True) is guide_buttons[-1],
            "Tab cycles the enabled right-edge Pull guides, wrapping at both ends",
        )
        # The end-to-end key path needs the OS to make this window active, which
        # a session launched from a background terminal cannot force. Assert it
        # where that holds; state plainly where it does not, rather than
        # reporting a pass for something unobserved.
        if window.isActiveWindow():
            guide_buttons[0].setFocus(QtCore.Qt.OtherFocusReason)
            _process()
            QtTest.QTest.keyClick(guide_buttons[0], QtCore.Qt.Key_Tab)
            _process()
            check(QtWidgets.QApplication.focusWidget() is guide_buttons[1],
                  "Tab moves focus to the next guide in an active window")
        else:
            print("  [INFO] keyboard focus not evidenced: the session's main "
                  "window was never made active by the desktop")

    ruler = _dock(window, "FoamCADRuler")
    check(ruler is None or not ruler.isVisible(),
          "advanced Exact Distance ruler stays hidden in the simple default layout")
    distance_entry = options._foamcad_fields["distance"][0]
    distance_entry.setValue(8.75)
    _process()
    check(abs(distance_entry.value() - 8.75) < 1e-9,
          "contextual Pull exact entry accepts the typed distance")

    minibar = window.findChild(QtWidgets.QToolBar, "FoamCADMiniBar")
    check(
        minibar is not None
        and window.toolBarArea(minibar) == QtCore.Qt.NoToolBarArea
        and bool(minibar.windowFlags() & QtCore.Qt.ToolTip),
        "selection minibar is cursor-side floating furniture, not a fixed app toolbar",
    )

    status = window.findChild(QtWidgets.QWidget, "FoamCADStatusZones")
    prompt_text = status._foamcad_prompt.text() if status is not None else "(status missing)"
    prompt_tip = status._foamcad_prompt.toolTip() if status is not None else ""
    # The zone elides to its width; its tooltip keeps the whole prompt. PLAN-034 E0: the prompt is one line and the
    # full instructions are the tip of the tool's name in the Options panel.
    prompt_width = status._foamcad_prompt.width() if status is not None else -1
    options = _dock(window, "FoamCADOptions")
    heading = options.findChild(QtWidgets.QLabel, "FoamCADOptionsHeading") if options is not None else None
    name_tip = heading.toolTip() if heading is not None else ""
    check(prompt_tip == "Drag or type a distance from the face." and prompt_text
          and prompt_tip.startswith(prompt_text.rstrip("…"))
          and "Distance is measured from the starting face" in name_tip and "Cancel discards" in name_tip,
          f"active-tool prompt reaches the status bar and the full instructions the tool's name "
          f"(visible={prompt_text!r}, width={prompt_width}, tooltip={prompt_tip!r}, name tip={name_tip!r})")
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(document.Name, created.Name)
    _process()
    check("volume" in status._foamcad_measure.text().lower(),
          "quick measurement reflects selected geometry")
    check(all(
        status.findChild(QtWidgets.QToolButton, "FoamCADSelect" + label) is not None
        for label in ("Box", "Lasso", "Paint")
    ), "Box, Lasso, and Paint are real status-bar controls")
    status._foamcad_select_buttons["lasso"].click(); _process()
    check(status._foamcad_gesture.mode == "lasso", "Lasso enters an interactive selection gesture")
    status._foamcad_gesture.finish()

    # GP7 selection filtering is live behavior, not a disabled placeholder.
    from Gui.statusbar import set_selection_filter

    set_selection_filter("Face", status)
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(document.Name, created.Name, "Edge1")
    _process()
    check(not FoamGui.Selection.getSelection(),
          "Face filter rejects a newly picked edge")
    FoamGui.Selection.addSelection(document.Name, created.Name, "Face1")
    # Native selection and the status filter are synchronized on Qt timers.
    # Wait for the observable pick rather than sampling one event-loop turn.
    for _attempt in range(10):
        _wait(40)
        if FoamGui.Selection.getSelection() == [created]:
            break
    face_selection = FoamGui.Selection.getSelection()
    check(face_selection == [created],
          f"Face filter accepts a newly picked face ({[o.Name for o in face_selection]})")
    set_selection_filter("Smart", status)
    status._foamcad_select_buttons["paint"].click(); _process()
    check(status._foamcad_gesture.mode == "paint", "Paint enters an interactive selection gesture")
    status._foamcad_gesture.finish()

    container = document.addObject("App::Part", "NavigationContainer")
    container.addObject(second)
    document.recompute()
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(second)
    _process()
    status._foamcad_parent.click(); _process()
    check(FoamGui.Selection.getSelection() == [container],
          "selection parent arrow navigates to the native parent")
    status._foamcad_child.click(); _process()
    check(FoamGui.Selection.getSelection() == [second],
          "selection child arrow navigates to the native child")
    status._foamcad_revert.click(); _process()
    check(FoamGui.Selection.getSelection() == [container],
          "selection revert restores the preceding native selection")

    for command, object_name in (
        ("FoamCAD_CreationPanel", "FoamCADCreationPanel"),
        ("FoamCAD_SectionPanel", "FoamCADSectionEdit"),
        ("FoamCAD_FeatureBrowser", "FoamCADFeatureBrowser"),
    ):
        FoamGui.runCommand(command, 0)
        _process()
        check(_dock(window, object_name) is not None, f"{command} opens frozen dock {object_name}")

    # GP0 requires the recovery *discovery UI*, not only a running autosave
    # timer or a store unit test. Seed a real integrity-checked FCStd copy,
    # inject only the temporary store/watermark, and drive the production
    # non-modal dialog. Nothing is restored and no profile watermark persists.
    from Gui import recovery_dialog
    from foamcad.release import RecoveryStore

    # BUG-158: the prompt waits while a tool is open (recovery_tool_focus_gui_check
    # covers that); end the open tool so this checks the prompt itself.
    open_tool = _dock(window, "FoamCADOptions")
    if open_tool is not None and open_tool.isVisible():
        open_tool.close()
        _process()

    original_recovery = (
        recovery_dialog._store,
        recovery_dialog._watermark,
        recovery_dialog._set_watermark,
        recovery_dialog._DIALOG[0],
    )
    recovery = None
    try:
        with tempfile.TemporaryDirectory(prefix="foamcad-gp0-recovery-") as temporary:
            store = RecoveryStore(temporary, clock_ns=lambda: 101)
            store.checkpoint(document, reason="GP0 seeded recovery evidence")
            recovery_dialog._store = lambda: store
            recovery_dialog._watermark = lambda: 0
            recovery_dialog._set_watermark = lambda _value: None
            recovery_dialog._DIALOG[0] = None
            recovery = recovery_dialog.show_pending_recovery(automatic=False)
            _process()
            check(
                recovery is not None
                and recovery.objectName() == "FoamCADRecoveryDialog"
                and recovery.isVisible(),
                "a seeded integrity-checked checkpoint opens the recovery dialog",
            )
            table = (
                recovery.findChild(QtWidgets.QTreeWidget, "FoamCADRecoveryCandidates")
                if recovery is not None else None
            )
            check(
                table is not None and table.topLevelItemCount() == 1,
                "the recovery dialog renders the seeded checkpoint candidate",
            )
            if recovery is not None:
                recovery.reject()
                _process()
    finally:
        if recovery is not None and recovery.isVisible():
            recovery.reject()
        (
            recovery_dialog._store,
            recovery_dialog._watermark,
            recovery_dialog._set_watermark,
            recovery_dialog._DIALOG[0],
        ) = original_recovery

    FoamGui.runCommand("FoamCAD_NamedRegionsPanel", 0)
    _process()
    regions = _dock(window, "FoamCADNamedRegions")
    region_tabs = regions.findChild(QtWidgets.QTabWidget) if regions else None
    region_labels = tuple(
        region_tabs.tabText(index).split(" (", 1)[0] for index in range(region_tabs.count())
    ) if region_tabs else ()
    # Report leads, by request from review: FoamCAD's report view is moved into
    # this tab bar rather than left as a separate dock competing for the same
    # bottom strip. It is first in position but not the tab that opens --
    # activating the Regions workspace still lands on Surfaces.
    check(
        region_labels == ("Report", "Surfaces", "Volumes", "Interfaces", "Selection Sets", "Unassigned", "Invalid", "Usage"),
        f"Named Regions manager exposes every specified view: {region_labels}",
    )
    opening_tab = region_tabs.tabText(region_tabs.currentIndex()) if region_tabs else ""
    check(
        opening_tab.startswith("Surfaces"),
        f"opening the panel lands on regions, not on the report log ({opening_tab})",
    )
    # A control that cannot act on what is in front of it should not look
    # available: none of Rename/Classify/Add/Accept/Reject apply to the log.
    actions = getattr(regions, "_foamcad_region_actions", [])
    region_tabs.setCurrentIndex(0)
    _process()
    on_report = [button.text() for button in actions if button.isEnabled()]
    region_tabs.setCurrentIndex(region_tabs.indexOf(regions._foamcad_tables["Surfaces"]))
    _process()
    on_surfaces = [button.text() for button in actions if not button.isEnabled()]
    check(
        actions and not on_report and not on_surfaces,
        f"region actions follow the active tab (enabled on Report: {on_report}; "
        f"disabled on Surfaces: {on_surfaces})",
    )

    from Gui.commands import invoke, session
    from Gui.panel import _refresh as refresh_regions

    saved = resolve(invoke("SEM.SELECTION.SAVE", name="evidence faces", members=[created.Name + ".Face1"]))
    wait_idle()
    check(saved is not None and saved.succeeded, "a selection set saves through the Facade")
    before_refresh = str(session(document).head)
    refresh_regions(regions)
    _process()
    after_refresh = str(session(document).head)
    check(before_refresh == after_refresh, "Regions refresh is a read and does not advance revision state")
    check(regions._foamcad_tables["Selection Sets"].rowCount() == 1,
          "Selection Sets renders the Facade saved-selection read model")
    check(regions._foamcad_tables["Unassigned"].rowCount() > 0,
          "Unassigned renders live partition findings instead of staying empty")
    check(regions._foamcad_tables["Usage"].columnCount() == 8,
          "the Regions tables carry no external-usage column (8 columns)")

    # GP7 Region Display reads current memberships and stored semantic
    # colours, then restores the exact ViewObject baseline on toggle-off.
    surface = resolve(invoke(
        "SEM.SURFACE.CREATE",
        name="Display evidence wall",
        members=[created.Name + ".Face1"],
    ))
    check(surface is not None and surface.succeeded,
          "Region Display evidence creates membership through the Facade")
    if surface is not None and surface.semantic_impacts:
        sem_id = surface.semantic_impacts[0].sem_id
        facade = session(document)
        facade._regions.get_region(sem_id).color = (0.15, 0.55, 0.85)
        from foamcad.cad.appearance_style import face_colours
        baseline = tuple(face_colours(created.ViewObject))
        from Gui.region_display import controller as region_controller

        colored = region_controller().set_enabled("color-by-region", True)
        _process()
        check(colored.applied and colored.face_count >= 1,
              "Color by Region applies stored region colour to current members")
        restored = region_controller().set_enabled("color-by-region", False)
        _process()
        check(restored.applied and tuple(face_colours(created.ViewObject)) == baseline,
              "Region Display toggle restores the exact viewport baseline")

    from Gui.ribbon import _custom

    check(_custom("ui:3d-mode") is True,
          "3D Mode executes as a native presentation-state transition")

    from Gui.panel_publish import _show_findings, show_publish_panel, validate_package

    publish = show_publish_panel()
    check(publish._foamcad_categories.rowCount() == 5, "publication gate shows all five required categories")
    check(not publish._foamcad_publish.isEnabled(), "Publish starts disabled at NOT CHECKED")
    gate_rows = []
    validate_package(publish, then=gate_rows.extend)
    wait_idle()  # PLAN-019 W3: the gate is scheduled; the rows arrive on completion
    rows = list(gate_rows)
    check(bool(rows), "a Facade refusal renders blocking finding rows")
    check(not publish._foamcad_publish.isEnabled(), "a Facade refusal keeps Publish disabled")
    visible_next_steps = [
        publish._foamcad_findings.item(row, 3).text()
        for row in range(publish._foamcad_findings.rowCount())
    ]
    check(any(visible_next_steps), "blocking findings include next-step wording")

    _show_findings(
        publish,
        {"partition_checked": True, "publishable": True, "blocking": []},
    )
    unchecked_states = [
        publish._foamcad_categories.item(row, 1).text()
        for row in range(publish._foamcad_categories.rowCount())
    ]
    check(
        not publish._foamcad_publish.isEnabled()
        and unchecked_states == ["NOT CHECKED"] * 5,
        "an empty findings list cannot manufacture PASS for untested categories",
    )
    category_evidence = [
        {
            "id": category_id,
            "label": label,
            "checked": True,
            "passed": True,
            "blocking": 0,
            "warnings": 0,
            "finding_ids": [],
            "checks": ["seeded live display evidence"],
        }
        for category_id, label in (
            ("geometry", "Geometry"),
            ("domain", "Domain"),
            ("naming", "Naming"),
            ("interfaces", "Interfaces"),
            ("units", "Units & CS"),
        )
    ]
    _show_findings(
        publish,
        {
            "partition_checked": True,
            "publishable": True,
            "blocking": [],
            "category_evidence": category_evidence,
        },
    )
    checked_states = [
        publish._foamcad_categories.item(row, 1).text()
        for row in range(publish._foamcad_categories.rowCount())
    ]
    check(
        publish._foamcad_publish.isEnabled() and checked_states == ["PASS"] * 5,
        "five explicit checked passes enable Publish",
    )
    if document.Objects:
        document.Objects[0].Label = "Changed after validation"
        _process()
    check(not publish._foamcad_publish.isEnabled(), "document changes invalidate the visual publication gate")

    try:
        advanced = set_ui_mode("advanced")
        check(advanced.mode.value == "advanced", "Advanced UI mode applies through capability policy")
        _wait(50)
        legacy_titles = {
            "FoamCAD Model", "FoamCAD Direct Edit", "FoamCAD Prepare",
            "FoamCAD Named Regions", "FoamCAD Parameters",
            "FoamCAD Validate and Publish",
        }
        legacy = {
            toolbar.windowTitle(): toolbar
            for toolbar in window.findChildren(QtWidgets.QToolBar)
            if toolbar.windowTitle() in legacy_titles
        }
        check(set(legacy) == legacy_titles,
              f"all six legacy FoamCAD toolbars were initialized ({sorted(legacy)})")
        # "Available" is per-workbench, not all-at-once.  FoamCAD's own
        # ToolBarManager shows the active workbench's toolbars and hides the
        # rest, so demanding six simultaneously visible toolbars would assert
        # something no FoamCAD build does -- and forcing it would mean fighting
        # the manager on every workbench switch.  What Advanced mode owes the
        # user is that FoamCAD stops suppressing them: activate a workspace and
        # its legacy toolbar is there.
        restored = {}
        for title, workbench in (
            ("FoamCAD Model", "FoamCADModel"),
            ("FoamCAD Direct Edit", "FoamCADDirectEdit"),
            ("FoamCAD Prepare", "FoamCADPrepare"),
            ("FoamCAD Named Regions", "FoamCADNamedRegions"),
            ("FoamCAD Parameters", "FoamCADParameters"),
            ("FoamCAD Validate and Publish", "FoamCADValidatePublish"),
        ):
            FoamGui.activateWorkbench(workbench)
            _wait(120)
            live = [
                toolbar for toolbar in window.findChildren(QtWidgets.QToolBar)
                if toolbar.windowTitle() == title
            ]
            # "Available", precisely: the user can bring the toolbar back.
            # Whether it is on screen at any instant belongs to FoamCAD's
            # ToolBarManager, which shows the active workbench's toolbars and
            # hides the rest on every activation; what Advanced mode owes is
            # that FoamCAD has stopped suppressing it, so the standard
            # View > Toolbars affordance works again.
            available = False
            for toolbar in live:
                action = toolbar.toggleViewAction()
                if not action.isEnabled():
                    continue
                if not toolbar.isVisible():
                    action.trigger()
                    _wait(60)
                available = available or toolbar.isVisible()
            restored[title] = (available, len(live))
        check(all(state[0] for state in restored.values()),
              f"Advanced mode restores each workspace's legacy toolbar on activation: {restored}")
        standard = set_ui_mode("standard")
        check(standard.mode.value == "standard", "Standard UI mode restores curated policy")
        _wait()
        check(all(not toolbar.isVisible() for toolbar in legacy.values()),
              "Standard mode hides every legacy toolbar, including lazily initialized ones")
    except Exception as exc:
        check(False, f"UI modes apply without bypassing build policy: {exc}")

    disabled = {
        name for name in FoamApp.ParamGet(
            "User parameter:BaseApp/Preferences/Workbenches"
        ).GetString("Disabled", "").split(",") if name
    }
    from foamcad.capability import HIDDEN_WORKBENCHES, RETAINED_WORKBENCHES

    check(set(RETAINED_WORKBENCHES).issubset(disabled), "Standard mode hides retained native workbenches via supported parameters")
    check(set(HIDDEN_WORKBENCHES).issubset(disabled), "Standard mode hides unsupported workbenches via supported parameters")

    _process()
    selectors = [
        combo for combo in window.findChildren(QtWidgets.QComboBox)
        if combo.metaObject().className().endswith("WorkbenchComboBox")
    ]
    selector_items = tuple(
        selectors[0].itemText(index) for index in range(selectors[0].count())
    ) if selectors else ()
    expected_workspaces = {
        "FoamCAD Model", "FoamCAD Direct Edit", "FoamCAD Prepare",
        "FoamCAD Named Regions", "FoamCAD Parameters",
        "FoamCAD Validate and Publish",
    }
    check(bool(selectors), "the native workbench selector is present")
    check(set(selector_items) == expected_workspaces,
          f"Standard mode's native selector shows only curated workspaces: {selector_items}")

    FoamGui.Selection.clearSelection()
    FoamApp.closeDocument(document.Name)
    if _failures:
        raise SystemExit(1)
    print(f"{PASS} GUI implementation evidence complete")


if __name__ == "__main__" or globals().get("__spec__") is None:
    try:
        main()
    finally:
        # Positional-script and --run-test launches must both be self-closing;
        # otherwise a green evidence run leaves FoamCAD waiting for a user.
        live_window = FoamGui.getMainWindow()
        if live_window is not None:
            QtCore.QTimer.singleShot(0, live_window.close)
