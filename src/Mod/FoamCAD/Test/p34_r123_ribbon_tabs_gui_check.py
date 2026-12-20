# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-034 R1, R2, R3 in the live GUI.

    python Distribution/gui_evidence.py --script Test/p34_r123_ribbon_tabs_gui_check.py

Rows (one [PASS]/[FAIL] line each):
  R2  a fresh profile starts with the D1 tab set (Drafting, BIM, Drawing and Advanced hidden); Drawing still
      comes forward when it becomes the current tab; the Measure tab's Drawing group rule is unchanged;
  R1  the Ribbon tabs page: preset, one tick per tab with one line and a hover tip, primary tabs locked,
      Groups…, the Optional modules note, Restore defaults; a tick on the page shows the tab in the ribbon
      and in More tools, and a pin in More tools shows on the page, both ways (H3);
  R2  a profile at layout version 3 moves once and keeps its pins;
  R3  the Preferences tree has no Available Workbenches page in Standard mode and has it in Developer (or
      Advanced) mode; the Ribbon tabs page is listed under FoamCAD; the default workbench is FoamCAD Model;
  H1  with Drafting and BIM hidden, a Draft-backed and a BIM operation still run through the agent session
      the MCP server uses (job_wait.agent_execute), and the tabs stay hidden; the same with Drawing and
      Material hidden for a drawing sheet, the material list, a material by library id and the domain fluid.
Every setting the check changes is put back at the end.
"""
import sys
import time
import traceback
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import _qt_live  # noqa: E402 - BUG-4533

ROOT = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
PRIMARY = {"File", "Design", "Sketch", "Assembly", "Prepare", "Regions"}
D1_HIDDEN = {"Drafting", "BIM", "Drawing", "Advanced"}


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    from Gui import layout_context as lc
    from Gui import ribbon
    from Gui import ribbon_tabs_page as rtp
    from Gui.ribbon_spec import TAB_ORDER

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    layout = FoamApp.ParamGet(ROOT + "/Layout")
    root = FoamApp.ParamGet(ROOT)
    general = FoamApp.ParamGet("User parameter:BaseApp/Preferences/General")
    saved = {"Preset": layout.GetString("Preset", ""), "ShownTabs": layout.GetString("ShownTabs", ""),
             "PinnedTabs": layout.GetString("PinnedTabs", ""), "HiddenGroups": layout.GetString("HiddenGroups", ""),
             "version": layout.GetInt("ReferenceLayoutVersion", 0), "advanced": root.GetBool("ShowAdvancedTab", False),
             "mode": root.GetString("OperatingMode", "standard")}
    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    more = window.findChild(QtWidgets.QToolButton, lc.MORE_TOOLS_NAME)
    document = None
    live = None

    def keys():
        return [lc.tab_key(tabs, index) for index in range(tabs.count())]

    def index_of(label):
        return keys().index(label)

    def visible():
        return {key for index, key in enumerate(keys()) if tabs.isTabVisible(index)}

    def builtin_visible():
        return visible() & set(TAB_ORDER)

    def go(label):
        # the product's routes show a tab before they select it (ribbon._sync_active_tab, More tools > show_tab): Qt does
        # not make a hidden tab current
        tabs.setTabVisible(index_of(label), True)
        tabs.setCurrentIndex(index_of(label))
        tabs._foamcad_layout_apply()
        settle()

    def pin_action(label):
        """The More tools tick of a tab, as the menu shows it now."""
        more.menu().aboutToShow.emit()
        settle(0.1)
        text = tabs.tabText(index_of(label))
        return next((a for a in more.menu().actions() if a.isCheckable() and a.text().endswith(text)
                     and a.text() != text), None)

    def open_page():
        page = rtp.RibbonTabsPage()
        page.loadSettings()
        return page

    def tick_of(page, label):
        return page.form.findChild(QtWidgets.QWidget, "FoamCADRibbonTab_" + label)

    def preferences_tree():
        """Open Edit > Preferences, read its tree and the default-workbench choice, and cancel it."""
        result = {"texts": [], "workbench": None, "error": "the dialog never opened"}
        tries = [150]

        def read(dialog):
            for view in dialog.findChildren(QtWidgets.QTreeView):
                model = _qt_live.view_model(view)  # BUG-4533

                def walk(parent):
                    for row in range(model.rowCount(parent)):
                        index = model.index(row, 0, parent)
                        result["texts"].append(str(index.data()))
                        walk(index)
                if model is not None:
                    walk(QtCore.QModelIndex())
            combo = dialog.findChild(QtWidgets.QComboBox, "AutoloadModuleCombo")
            result["workbench"] = combo.currentText() if combo is not None else None
            result["error"] = ""

        def poll():
            dialog = app.activeModalWidget()
            if dialog is not None:
                try:
                    read(dialog)
                except Exception:  # noqa: BLE001 - reported as a failed row
                    result["error"] = traceback.format_exc()
                dialog.reject()
            elif tries[0] > 0:
                tries[0] -= 1
                QtCore.QTimer.singleShot(200, poll)

        QtCore.QTimer.singleShot(200, poll)
        FoamGui.runCommand("Std_DlgPreferences", 0)
        settle(0.3)
        return result

    def set_mode(mode):
        ribbon.set_ui_mode(mode)
        settle(0.5)  # the core switch follows the parameter on the next event-loop turn

    try:
        check("the ribbon, More tools and the layout hook exist",
              tabs is not None and more is not None and hasattr(tabs, "_foamcad_layout_apply"))
        if saved["mode"] != "standard":
            set_mode("standard")

        # ---------------------------------------------------------------- R2: a fresh profile
        for name in ("Preset", "ShownTabs", "PinnedTabs"):
            layout.RemString(name)
        layout.RemInt("ReferenceLayoutVersion")
        root.SetBool("ShowAdvancedTab", False)
        preset = lc.reference_layout_preset(layout)
        go("Design")
        check("fresh profile: the choice is Custom at layout version 4",
              preset == "custom" and layout.GetInt("ReferenceLayoutVersion", 0) == 4,
              (preset, layout.GetInt("ReferenceLayoutVersion", 0)))
        expected = set(TAB_ORDER) - D1_HIDDEN
        check("fresh profile: the D1 tab set shows (Drafting, BIM, Drawing, Advanced hidden)",
              builtin_visible() == expected, sorted(builtin_visible() ^ expected))
        extension = [key for key in keys() if key.startswith("ext:")]
        check("fresh profile: add-on tabs show like built-in optional tabs (%d here)" % len(extension),
              all(key in visible() for key in extension), extension)
        design = tabs.widget(index_of("Design"))
        check("fresh profile: the Design tab keeps its full page",
              not isinstance(design, QtWidgets.QStackedWidget) or design.currentIndex() == 0)
        group = window.findChild(QtWidgets.QWidget, "FoamCADRibbonGroup_Measure_Drawing")
        go("Measure")
        check("Drawing hidden: the Measure tab's Drawing group shows", group is not None and group.isVisible())
        go("Drawing")
        check("Drawing comes forward when it becomes the current tab (Make Drawing)", "Drawing" in visible())
        go("Measure")
        check("with the Drawing tab showing, the Measure Drawing group hides",
              "Drawing" not in visible() or not group.isVisible(), ("Drawing" in visible(), group.isVisible()))
        go("Design")
        check("leaving Drawing hides it again", "Drawing" not in visible())

        # ---------------------------------------------------------------- R1: the page
        page = open_page()
        combo = page.form.findChild(QtWidgets.QComboBox, "FoamCADRibbonTabsPreset")
        check("page: preset choice All / Compact / Simple / Custom, on Custom",
              combo is not None and [combo.itemData(i) for i in range(combo.count())] == list(lc.PRESETS)
              and combo.currentData() == "custom")
        boxes = {key: tick_of(page, key) for key in keys()}
        check("page: one tick per ribbon tab, add-on tabs included", all(box is not None for box in boxes.values()),
              [key for key, box in boxes.items() if box is None])
        check("page: the ticks are the tabs that show",
              {key for key, box in boxes.items() if box.isChecked()} == visible(),
              sorted({key for key, box in boxes.items() if box.isChecked()} ^ visible()))
        check("page: primary tabs are ticked and locked",
              all(boxes[key].isChecked() and not boxes[key].isEnabled() for key in PRIMARY))
        lines = {key: page.form.findChild(QtWidgets.QLabel, "FoamCADRibbonTabLine_" + key) for key in TAB_ORDER}
        check("page: one short line per tab, the explanation on hover (D16)",
              all(label is not None and label.text() and "\n" not in label.text() and not label.wordWrap()
                  and len(label.toolTip()) > len(label.text()) and boxes[key].toolTip() == label.toolTip()
                  for key, label in lines.items()),
              [key for key, label in lines.items() if label is None or not label.text()])
        note = page.form.findChild(QtWidgets.QLabel, "FoamCADRibbonTabsNote")
        check("page: the Optional modules note says hiding is GUI only (H1)",
              note is not None and "modules stay installed" in note.text() and "MCP keeps them" in note.text())
        groups = page.form.findChild(QtWidgets.QPushButton, "FoamCADRibbonTabGroups_Drafting")
        check("page: Groups… per built-in tab", groups is not None and groups.isEnabled())
        opened = {}

        def read_groups():
            dialog = app.activeModalWidget()
            tree = dialog.findChild(QtWidgets.QTreeWidget, "FoamCADCustomizeRibbonTree") if dialog else None
            if tree is not None:
                item = tree.currentItem()
                opened["tab"] = item.text(0) if item is not None else ""
                opened["expanded"] = bool(item is not None and item.isExpanded())
            if dialog is not None:
                dialog.reject()
        QtCore.QTimer.singleShot(600, read_groups)
        groups.click()
        settle(0.2)
        check("page: Groups… opens the group customiser at that tab", opened == {"tab": "Drafting", "expanded": True},
              opened)

        boxes["Drafting"].click()
        check("page: ticking a tab keeps the choice Custom and changes nothing before OK",
              combo.currentData() == "custom" and "Drafting" not in visible())
        page.saveSettings()
        settle()
        check("page tick + OK: Drafting shows in the ribbon", "Drafting" in visible())
        action = pin_action("Drafting")
        check("page tick + OK: Drafting is ticked in More tools", action is not None and action.isChecked())
        check("page tick + OK: the other tabs stay as they were",
              builtin_visible() == expected | {"Drafting"}, sorted(builtin_visible() ^ (expected | {"Drafting"})))
        action.trigger()  # untick it in More tools
        settle()
        check("More tools untick: Drafting leaves the ribbon", "Drafting" not in visible())
        check("More tools untick: the page shows it unticked", not tick_of(open_page(), "Drafting").isChecked())

        action = pin_action("BIM")
        action.trigger()  # pin it in More tools
        settle()
        check("More tools pin: BIM shows in the ribbon and is pinned",
              "BIM" in visible() and "BIM" in layout.GetString("PinnedTabs", "").split(","))
        page = open_page()
        check("More tools pin: the page shows BIM ticked", tick_of(page, "BIM").isChecked())
        tick_of(page, "BIM").click()
        page.saveSettings()
        settle()
        action = pin_action("BIM")
        check("page untick + OK: BIM leaves the ribbon, More tools and the pins",
              "BIM" not in visible() and action is not None and not action.isChecked()
              and "BIM" not in layout.GetString("PinnedTabs", "").split(","))

        page = open_page()
        tick_of(page, "Display").click()
        page.saveSettings()
        settle()
        check("page untick + OK: an optional tab that shows by default (Display) hides", "Display" not in visible())
        page = open_page()
        page.choose_preset("all")
        check("page: the All preset ticks every tab but Advanced",
              all(tick_of(page, key).isChecked() for key in keys() if key != "Advanced"))
        page.saveSettings()
        settle()
        check("page All + OK: every tab but Advanced shows", builtin_visible() == set(TAB_ORDER) - {"Advanced"},
              sorted(builtin_visible() ^ (set(TAB_ORDER) - {"Advanced"})))
        page = open_page()
        tick_of(page, "Advanced").click()
        page.saveSettings()
        settle()
        check("page: the Advanced tick is the Show Advanced tab setting",
              "Advanced" in visible() and root.GetBool("ShowAdvancedTab", False))
        page = open_page()
        page.form.findChild(QtWidgets.QPushButton, "FoamCADRibbonTabsRestore").click()
        page.saveSettings()
        go("Design")
        check("page Restore defaults + OK: back to the D1 tab set",
              builtin_visible() == expected and not root.GetBool("ShowAdvancedTab", True)
              and layout.GetString("ShownTabs", "x") == "" and layout.GetString("Preset", "") == "custom",
              sorted(builtin_visible() ^ expected))

        # ---------------------------------------------------------------- R2: a version 3 profile
        layout.SetString("Preset", "all")
        layout.SetInt("ReferenceLayoutVersion", 3)
        layout.SetString("PinnedTabs", "BIM")
        layout.RemString("ShownTabs")
        lc.reference_layout_preset(layout)
        go("Design")
        check("version 3 profile: moves to the new defaults and keeps its pin",
              layout.GetString("Preset", "") == "custom" and layout.GetInt("ReferenceLayoutVersion", 0) == 4
              and layout.GetString("PinnedTabs", "") == "BIM" and builtin_visible() == expected | {"BIM"},
              (layout.GetString("Preset", ""), sorted(builtin_visible() ^ (expected | {"BIM"}))))
        layout.SetString("Preset", "all")
        lc.reference_layout_preset(layout)
        check("version 3 profile: moves once (a later All choice stays)", layout.GetString("Preset", "") == "all")
        layout.SetString("Preset", "custom")
        layout.SetString("PinnedTabs", "")
        go("Design")

        # ---------------------------------------------------------------- R3: the Preferences tree
        standard = preferences_tree()
        check("Standard mode: Preferences opens", not standard["error"], standard["error"])
        check("Standard mode: no Available Workbenches page in the tree",
              "Available Workbenches" not in standard["texts"] and "Workbenches" not in standard["texts"],
              standard["texts"])
        check("Standard mode: Ribbon tabs is listed under FoamCAD",
              "Ribbon tabs" in standard["texts"], standard["texts"])
        try:
            set_mode("developer")
            shown_in = "Developer"
        except Exception as exc:  # noqa: BLE001 - the Standard build profile has no Developer mode
            print("  Developer mode is not offered here (%s); Advanced mode is used" % exc, flush=True)
            set_mode("advanced")
            shown_in = "Advanced"
        developer = preferences_tree()
        check("%s mode: the Available Workbenches page is in the tree" % shown_in,
              "Available Workbenches" in developer["texts"], developer["texts"] or developer["error"])
        check("%s mode: its default workbench reads FoamCAD Model" % shown_in,
              developer["workbench"] == "FoamCAD Model", developer["workbench"])
        set_mode("standard")
        again = preferences_tree()
        check("back in Standard mode the page is gone again", "Available Workbenches" not in again["texts"],
              again["texts"] or again["error"])
        check("default workbench: the configured start workbench is FoamCADModel",
              FoamApp.ConfigGet("StartWorkbench") == "FoamCADModel", FoamApp.ConfigGet("StartWorkbench"))
        check("default workbench: the profile's choice is FoamCADModel",
              general.GetString("AutoloadModule", "FoamCADModel") == "FoamCADModel",
              general.GetString("AutoloadModule", ""))

        # ---------------------------------------------------------------- H1: hidden in the GUI, kept for MCP
        from foamcad.agent.protocol import ApiRequest
        from foamcad.facade import Quantity
        from Gui.agent_session import LiveAgentSession
        from Gui.commands import session
        from job_wait import agent_execute

        mm = lambda value: Quantity(float(value), "mm")  # noqa: E731
        go("Design")
        check("H1: Drafting and BIM are hidden", not {"Drafting", "BIM"} & visible())
        document = FoamApp.newDocument("P34Hidden")
        FoamApp.setActiveDocument(document.Name)
        FoamGui.setActiveDocument(document.Name)
        settle()
        facade = session(document)
        live = LiveAgentSession(facade)
        for op, params in (
                ("DRAFT.DRAW", {"kind": "line", "points": [[mm(0), mm(0)], [mm(40), mm(0)]], "name": "HiddenTabLine"}),
                ("CAD.BIM.WALL", {"start": [mm(0), mm(0), mm(0)], "end": [mm(4000), mm(0), mm(0)],
                                  "height": mm(2500), "thickness": mm(200), "label": "HiddenTabWall"})):
            check("H1: %s is registered while its tab is hidden" % op, op in facade.capabilities())
            count = len(document.Objects)
            response = agent_execute(live.service, ApiRequest(
                operation_id=op, params=params, expected_revision=live.service.revision,
                request_id=str(uuid.uuid4())))
            settle(1.0)
            check("H1: %s runs through the agent session while its tab is hidden" % op,
                  response.ok and len(document.Objects) > count,
                  (response.status, [error.get("code") for error in response.errors], len(document.Objects) - count))
        check("H1: the operations did not bring the tabs back", not {"Drafting", "BIM"} & visible(), visible())

        # H1 for Drawing (hidden by default) and Material (shown by default: unticked in More tools)
        action = pin_action("Material")
        if action is not None and action.isChecked():
            action.trigger()
            settle()
        go("Design")
        check("H1: Drawing and Material are hidden", not {"Drawing", "Material"} & visible(), visible())

        def run(op, **params):
            check("H1: %s is registered while its tab is hidden" % op, op in facade.capabilities())
            response = agent_execute(live.service, ApiRequest(
                operation_id=op, params=params, expected_revision=live.service.revision,
                request_id=str(uuid.uuid4())))
            settle(1.0)
            return response

        def payload(response, kind):
            return next((a.get("payload") for a in response.artifacts if a.get("kind") == kind), {}) or {}

        def why(response):
            return (response.status, [error.get("code") for error in response.errors])

        count = len(document.Objects)
        response = run("DRAWING.NEW_SHEET", name="HiddenTabSheet", template="A3_Landscape")
        check("H1: DRAWING.NEW_SHEET adds a sheet while Drawing is hidden",
              response.ok and len(document.Objects) > count, why(response))
        response = run("CAD.PRIMITIVE.CREATE", kind="box", name="HiddenTabBox", length=mm(20), width=mm(20),
                       height=mm(10))
        check("H1: a box for the material is made", response.ok, why(response))
        response = run("CAD.MATERIAL.LIST", search="aluminium 6061", kind="solid")
        listed = [m.get("id") for m in payload(response, "materials").get("materials") or []]
        check("H1: CAD.MATERIAL.LIST finds aluminium 6061 while Material is hidden",
              response.ok and "aluminium_6061_t6" in listed, (why(response), listed[:5]))
        response = run("CAD.MATERIAL.SET", objects=["HiddenTabBox"], material="aluminium_6061_t6")
        check("H1: CAD.MATERIAL.SET assigns it while Material is hidden",
              response.ok and bool(payload(response, "material")), why(response))
        response = run("CAD.MATERIAL.LIST", search="water", kind="fluid")
        fluids = [m.get("id") for m in payload(response, "materials").get("materials") or []]
        fluid = fluids[0] if fluids else "Water"
        response = run("CAD.MATERIAL.FLUID.SET", fluid=fluid)
        read = run("CAD.MATERIAL.LIST", id=fluid)
        kept = payload(read, "materials").get("domain_fluid")
        check("H1: CAD.MATERIAL.FLUID.SET sets the domain fluid while Material is hidden",
              response.ok and kept == fluid, (why(response), fluid, kept))
        check("H1: the operations did not bring Material back", "Material" not in visible(), visible())
        # M7 D-B072-1 (191fd9a7d1): the Drawing tab shows while the document holds a sheet; NEW_SHEET made one
        check("H1: Drawing shows because the document now holds a sheet (D-B072-1)",
              "Drawing" in visible(), visible())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            if live is not None:
                live.stop()
            if document is not None:
                FoamApp.closeDocument(document.Name)
        except Exception:
            traceback.print_exc()
        try:
            if root.GetString("OperatingMode", "standard") != saved["mode"]:
                ribbon.set_ui_mode(saved["mode"])
        except Exception:
            traceback.print_exc()
        for name in ("Preset", "ShownTabs", "PinnedTabs", "HiddenGroups"):
            if saved[name]:
                layout.SetString(name, saved[name])
            else:
                layout.RemString(name)
        layout.SetInt("ReferenceLayoutVersion", saved["version"])
        root.SetBool("ShowAdvancedTab", saved["advanced"])
        try:
            lc.reference_layout_preset(layout)
            tabs._foamcad_layout_apply()
            settle()
        except Exception:
            pass
    print("P34 R123 RIBBON TABS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p34_r123_ribbon_tabs_gui_check"):
    sys.exit(main())
