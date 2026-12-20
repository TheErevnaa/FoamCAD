# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the ISSUE-27/28/33/37/39 fixes from the GUI.

- ISSUE-28: "Move to Top Level" takes an object out of its folder (CAD.GROUP.ASSIGN
  group "/"), and the checkpoint-pruning setting is on the Preferences page.
- ISSUE-39: the Appearance form previews on the model while it is open, and
  Cancel puts the old colour back.
- ISSUE-37: after a native colour change, inspect reports the colour on screen.
- ISSUE-33: an exploded assembly collapses (one undo step) when it enters edit
  mode, which every stock part-moving Assembly tool needs.
- ISSUE-27: an extension tab is shown, kept (not rebuilt) on an unchanged sync,
  hidden when disabled, and the Add-ons page (PLAN-034 R3b) holds the setting.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity
    from foamcad.cad import assembly_configs
    from foamcad.agent.inspection import inspect_document
    from foamcad import ribbon as public
    from foamcad.ribbon import ButtonSpec, Contribution, GroupSpec, TabSpec
    display = sys.modules.get("Gui.commands_display")
    if display is None:
        import Gui.commands_display as display
    ribbon = sys.modules.get("Gui.ribbon")
    extensions = sys.modules.get("Gui.ribbon_extensions")
    if extensions is None:
        import Gui.ribbon_extensions as extensions

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def select(*objects):
        FoamGui.Selection.clearSelection()
        for obj in objects:
            FoamGui.Selection.addSelection(obj)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def box(name, size, at=(0, 0, 0)):
        return doc.getObject(run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size),
                                 width=mm(size), height=mm(size),
                                 position=tuple(mm(v) for v in at)).created[0].identifier)

    def rgb(view):
        return tuple(round(c, 3) for c in tuple(view.ShapeColor)[:3])

    doc = FoamApp.newDocument("IssueLimitsGUI")
    patched = display._ask_appearance
    disabled_patch = extensions.disabled_extensions
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)

        # -- ISSUE-28: Move to Top Level ------------------------------------------
        filed = box("Filed", 10)
        run("CAD.GROUP.ASSIGN", group="Bodies", objects=[filed.Name])
        groups = [(o.Name, o.Label, [m.Name for m in o.Group]) for o in doc.Objects
                  if o.isDerivedFrom("App::DocumentObjectGroup")]
        # the folder that holds the body (a new document can hold other folders before it)
        folder = next((o for o in doc.Objects if o.isDerivedFrom("App::DocumentObjectGroup") and filed in o.Group), None)
        check("fixture: the body is in a folder (%s)" % groups, folder is not None)
        select(filed)
        settle()
        check("tree menu offers Move to Top Level", {"insert": "FoamCAD_MoveToTopLevel"} in [
            {"insert": e.get("insert")} for e in display._TREE_MENU[0].modifyContextMenu("Tree")]
            if display._TREE_MENU[0] else False)
        FoamGui.runCommand("FoamCAD_MoveToTopLevel")
        settle()
        check("Move to Top Level takes the body out of its folder (%s)" % [o.Name for o in filed.InList],
              not any(o.isDerivedFrom("App::DocumentObjectGroup") for o in filed.InList))
        check("the folder itself stays", folder is not None and doc.getObject(folder.Name) is not None)

        # -- ISSUE-39: live preview in the Appearance form ------------------------
        seen = {}

        def drive():
            dialog = next((w for w in _qt_live.top_level_widgets() if w.objectName() == "FoamCADAppearanceDialog" and w.isVisible()), None)  # A4-15: modeless
            if dialog is None or dialog.objectName() != "FoamCADAppearanceDialog":
                seen["dialog"] = None
                return
            seen["dialog"] = True
            dialog._foamcad_color[0] = QtGui.QColor("#ff0000")
            dialog._foamcad_refresh()
            seen["color"] = rgb(filed.ViewObject)
            dialog.findChild(QtWidgets.QSpinBox, "FoamCADAppearanceTransparency").setValue(30)
            seen["transparency"] = filed.ViewObject.Transparency
            dialog.reject()

        filed.ViewObject.ShapeColor = (0.8, 0.8, 0.8)
        before = rgb(filed.ViewObject)
        undo_before = doc.UndoCount
        select(filed)
        FoamGui.runCommand("FoamCAD_Appearance")
        settle()
        drive()  # the form is modeless (A4-15): drive it once it is shown
        settle()
        check("the Appearance form opened", seen.get("dialog") is True)
        check("picking red previews red on the body (%s)" % (seen.get("color"),),
              seen.get("color") == (1.0, 0.0, 0.0))
        check("changing transparency previews it (%s)" % (seen.get("transparency"),),
              seen.get("transparency") == 30)
        check("Cancel restores the colour (%s -> %s)" % (before, rgb(filed.ViewObject)),
              rgb(filed.ViewObject) == before and filed.ViewObject.Transparency == 0)
        check("Cancel records no undo step", doc.UndoCount == undo_before)

        # -- ISSUE-37: inspect reports the colour after a native change -------------
        display._ask_appearance = lambda color, transparency, preview=None, then=None: then(("#00ff00", 0))
        select(filed)
        FoamGui.runCommand("FoamCAD_Appearance")
        settle()
        filed.ViewObject.ShapeColor = (0.0, 0.0, 1.0)  # what native Std_SetAppearance writes
        settle()
        entry = next((e for e in inspect_document(doc)["objects"] if e.get("id") == filed.Name), {})
        look = entry.get("appearance", {})
        check("inspect reports the native colour on screen (%s, source %s)"
              % (look.get("color"), look.get("source")),
              look.get("color") == [0.0, 0.0, 1.0] and look.get("source") == "view")
        check("inspect keeps the stored colour beside it (%s)" % (look.get("stored"),),
              (look.get("stored") or {}).get("color") == [0.0, 1.0, 0.0])

        # -- ISSUE-33: an exploded assembly collapses when it enters edit ---------
        base = box("AsmBase", 20, (0, 200, 0))
        arm = box("AsmArm", 10, (40, 200, 0))
        asm = doc.getObject(run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier)
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=base.Name).created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=arm.Name).created[0].identifier
        run("CAD.ASSEMBLY.GROUND", assembly=asm.Name, target=lb)
        links = [doc.getObject(lb), doc.getObject(la)]
        settle()
        assembled = [FoamApp.Placement(o.Placement) for o in links]
        run("CAD.ASSEMBLY.EXPLODE", assembly=asm.Name, name="Exploded",
            factor=Quantity(2.0, "ratio"), apply=True)
        settle()
        exploded = [FoamApp.Placement(o.Placement) for o in links]
        check("fixture: the assembly is exploded",
              assembly_configs.exploded_target(asm) is not None
              and not all(a.isSame(b, 1e-6) for a, b in zip(assembled, exploded)))
        guard = sys.modules.get("Gui.commands_assembly_config")
        check("the exploded-state edit guard is installed",
              guard is not None and bool(getattr(guard, "_EDIT_GUARD", None)))
        check("the guard names this assembly for edit",
              [a.Name for a in assembly_configs.exploded_for_edit(asm)] == [asm.Name])
        real_collapse = guard.collapse_for_edit
        FoamGui.Selection.clearSelection()  # editing a sketch or body inside moves no part
        undo_before = doc.UndoCount
        fired = []
        guard.collapse_for_edit = lambda d, n: fired.append(n) or real_collapse(d, n)
        FoamGui.ActiveDocument.setEdit(base)  # the linked source body, not a part
        settle(0.6)
        FoamGui.ActiveDocument.resetEdit()
        settle(0.4)
        guard.collapse_for_edit = real_collapse
        check("editing the source body (not a part of the assembly) collapses nothing (%s, %d -> %d)"
              % (fired, undo_before, doc.UndoCount),
              assembly_configs.exploded_target(asm) is not None and not fired and doc.UndoCount == undo_before)

        undo_before = doc.UndoCount
        entered = FoamGui.ActiveDocument.setEdit(asm)  # what drag / joint tools do first
        check("the assembly enters edit mode", entered)
        settle(1.0)
        check("entering edit collapses the exploded state",
              assembly_configs.exploded_target(asm) is None)
        check("the parts are back at the assembled pose",
              all(a.isSame(o.Placement, 1e-6) for a, o in zip(assembled, links)))
        FoamGui.ActiveDocument.resetEdit()
        settle(0.6)
        check("the collapse is one undo step (%d -> %d)" % (undo_before, doc.UndoCount),
              doc.UndoCount == undo_before + 1)
        FoamGui.runCommand("Std_Undo")
        settle(0.8)
        check("one Undo returns the exploded state",
              assembly_configs.exploded_target(asm) is not None
              and all(a.isSame(o.Placement, 1e-6) for a, o in zip(exploded, links)))

        # -- ISSUE-27: extension tab gate and incremental sync --------------------
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        check("fixture: the ribbon is up", tabs is not None and ribbon is not None)
        public.register(Contribution("issue27.check", "1.0", (TabSpec("main", "Gate Check", (
            GroupSpec("Build", (ButtonSpec("Box", "FoamCAD_Primitive_Box"),)),)),)))

        def page():
            for index in range(tabs.count()):
                if getattr(tabs.widget(index), "_foamcad_ext_key", "").startswith("ext:issue27.check"):
                    return tabs.widget(index)
            return None

        settle(1.0)
        first = page()
        check("a registered extension shows its tab", first is not None)
        changed = ribbon._reconcile_extension_tabs(tabs)
        check("an unchanged sync rebuilds nothing (%s)" % changed, changed is False and page() is first)
        public.register(Contribution("issue27.other", "1.0", (TabSpec("main", "Other Check", (
            GroupSpec("Build", (ButtonSpec("Box", "FoamCAD_Primitive_Box"),)),)),)))
        settle(1.0)
        check("adding another extension keeps the first tab's page", page() is first)
        extensions.disabled_extensions = lambda: frozenset({"issue27.check"})
        ribbon._reconcile_extension_tabs(tabs)
        settle(0.4)
        check("a disabled extension's tab is hidden at once", page() is None)
        extensions.disabled_extensions = disabled_patch
        ribbon._reconcile_extension_tabs(tabs)
        settle(0.4)
        check("re-enabled, the tab comes back", page() is not None)
        public.unregister("issue27.check")
        public.unregister("issue27.other")
        settle(1.0)
        check("unregistered, the tab goes", page() is None)

        # -- Preferences page rows (load only; nothing is saved) ------------------
        prefs = sys.modules.get("Gui.preferences_page")
        if prefs is None:
            import Gui.preferences_page as prefs
        form = prefs.PreferencesPage()
        form.loadSettings()
        check("Preferences > FoamCAD shows CheckpointPruneAppData",
              form.form.findChild(QtWidgets.QWidget, "FoamCADPref_CheckpointPruneAppData") is not None)
        check("the Disabled extensions field is gone from that page (PLAN-034 R3b)",
              form.form.findChild(QtWidgets.QWidget, "FoamCADPref_Disabled") is None)
        form.form.deleteLater()
        from Gui.addons_page import AddonsPage
        addons_form = AddonsPage()
        check("Preferences > FoamCAD > Add-ons lists add-ons with an Enabled tick",
              addons_form.form.findChild(QtWidgets.QTreeWidget, "FoamCADAddons_List") is not None)
        addons_form.form.deleteLater()
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        display._ask_appearance = patched
        extensions.disabled_extensions = disabled_patch
        for ext in ("issue27.check", "issue27.other"):
            try:
                public.unregister(ext)
            except Exception:  # noqa: BLE001
                pass
        try:
            FoamGui.ActiveDocument.resetEdit()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("ISSUE LIMITS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "issue_limits_gui_check"):
    sys.exit(main())
