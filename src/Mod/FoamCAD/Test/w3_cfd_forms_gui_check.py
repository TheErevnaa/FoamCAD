# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3 N9-18b, the region commands as panels.

Split Region, Create Interface, Bulk Rename and Save Selection used to ask their questions as chains of
QInputDialog prompts.  They are Options-dock forms now.  Input route: real QTest input (key clicks into
the form's own widgets, mouse clicks on the check boxes, Return and Escape on the focused field).  The
commands are started with FoamGui.runCommand (the registered command, the same call the ribbon makes);
nothing in this file opens a modal, so a modal appearing is itself a failure.

For each command: the form opens as a dock (no modal), the geometry/selection drives the defaults, a
refusal (empty name, same side twice, nothing ticked) leaves the form open with the typed values and
explains itself, Return commits exactly one undo step with the result asserted on the document's regions,
and Escape commits nothing.  Auto-Prep's hidden transport field no longer says "names".
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtTest, QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def dock_now():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def type_into(widget, text):
        widget.setFocus()
        settle(0.1)
        widget.selectAll()
        QtTest.QTest.keyClicks(widget, text)
        settle(0.1)

    def choose(combo, text):
        combo.setFocus()
        settle(0.1)
        QtTest.QTest.keyClicks(combo, text)
        settle(0.15)

    def key(widget, which):
        widget.setFocus()
        settle(0.1)
        QtTest.QTest.keyClick(widget, which)
        settle(1.0)
        if which == QtCore.Qt.Key_Return:  # E3-1: a commit is scheduled; read the document once it has landed
            from job_wait import wait_idle
            wait_idle(60)
            settle(0.3)

    def escape(widget):
        """Esc on a field: the first press reverts a typed edit, the next cancels the tool."""
        presses = 0
        while dock_now() is not None and presses < 2:
            key(widget, QtCore.Qt.Key_Escape)
            presses += 1
        return presses

    def tick_row(listing, needle):
        for i in range(listing.count()):
            if needle in listing.item(i).text():
                rect = listing.visualItemRect(listing.item(i))
                QtTest.QTest.mouseClick(listing.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                        QtCore.QPoint(rect.left() + 10, rect.center().y()))
                settle(0.15)
                return listing.item(i).checkState() == QtCore.Qt.Checked
        return False

    def modal_open():
        widget = app.activeModalWidget()
        return widget is not None

    FoamGui.activateWorkbench("FoamCADRegions") if "FoamCADRegions" in FoamGui.listWorkbenches() \
        else FoamGui.activateWorkbench("FoamCADPrepare")
    settle(0.8)
    doc = FoamApp.newDocument("W3CfdForms")
    try:
        import Gui.commands as gcommands
        import Gui.commands_regions as regions_cmd
        import Gui.panel_regions as panels

        recorded = []
        real_invoke = regions_cmd.invoke

        def recording_invoke(operation_id, **params):
            result = real_invoke(operation_id, **params)
            recorded.append((operation_id, params, result))
            return result

        regions_cmd.invoke = recording_invoke

        block = doc.addObject("Part::Feature", "Block")
        block.Shape = Part.makeBox(40, 30, 10)
        doc.recompute()
        from job_wait import resolve  # A-D5: a scheduled command returns a pending Receipt; settle it before reading

        def make(*args, **kwargs):
            return resolve(gcommands.invoke(*args, **kwargs))
        made = [
            make("SEM.SURFACE.CREATE", name="Walls", role="wall", members=["Block.Face%d" % i for i in (1, 2, 3, 4)]),
            make("SEM.SURFACE.CREATE", name="CapLow", role="wall", members=["Block.Face5"]),
            make("SEM.SURFACE.CREATE", name="CapHigh", role="wall", members=["Block.Face6"]),
        ]
        check("three named regions exist to operate on", all(r is not None and r.succeeded for r in made))

        def rows():
            return {r["display_name"]: r for r in panels.region_rows(kind="surfreg")}

        def select(*faces):
            FoamGui.Selection.clearSelection()
            for face in faces:
                FoamGui.Selection.addSelection(doc.Name, "Block", face)
            settle(0.3)

        def start(command):
            from job_wait import wait_idle
            wait_idle(60)  # E3-1: earlier commits (the fixture's regions) finish before the next tool opens
            try:
                from Gui.options_host import _dispose_existing
                _dispose_existing()
            except Exception:  # noqa: BLE001
                pass
            settle(0.2)
            del recorded[:]
            FoamGui.runCommand(command)
            settle(0.8)
            return dock_now()

        def undo_count():
            return doc.UndoCount

        # ---- 0. the four commands carry no prompt chain ------------------------------------------
        source = (here.parent / "Gui" / "commands_regions.py").read_text(encoding="utf-8")
        for cls, following in (("SplitRegion", "class MergeRegions"), ("CreateInterface", "class CreatePeriodicInterface"),
                               ("BulkRename", "class RemapNames"), ("SaveSelection", "#: GUI command name")):
            body = source[source.index("class %s(" % cls):source.index(following)]
            check("%s has no QInputDialog" % cls, "QInputDialog" not in body)
        check("no region picker in panel_regions uses QInputDialog",
              "QInputDialog" not in (here.parent / "Gui" / "panel_regions.py").read_text(encoding="utf-8"))
        auto = (here.parent / "Gui" / "commands_autoprep.py").read_text(encoding="utf-8")
        check("Auto-Prep's protect field is not labelled as names", "names, comma separated" not in auto)
        check("PrepProtect has no QInputDialog", "QInputDialog" not in auto)

        # ---- 1. Split Region ---------------------------------------------------------------------
        select("Face3", "Face4")
        n_regions, n_undo = len(rows()), undo_count()
        dock = start("FoamCAD_SplitRegion")
        check("Split Region opens an Options dock, not a modal", dock is not None and not modal_open())
        if dock is not None:
            source_box = dock._foamcad_fields["source"][0]
            name_edit = dock._foamcad_fields["name"][0]
            check("the source region defaults to the one that owns the picked faces (%s)" % source_box.currentText(),
                  source_box.currentText().startswith("Walls"))
            key(name_edit, QtCore.Qt.Key_Return)
            key(name_edit, QtCore.Qt.Key_Return)  # D5 (owner 2026-11-24): on untouched values the first Enter asks
            check("an empty name is refused and the form stays open", dock_now() is not None and len(rows()) == n_regions)
            check("the refusal is explained beside the form (%r)" % dock._foamcad_status.text(),
                  "name" in dock._foamcad_status.text())
            type_into(name_edit, "Sides")
            check("editing a field clears the shown refusal", dock._foamcad_status.text() == "")
            key(name_edit, QtCore.Qt.Key_Return)
            after = rows()
            check("Return splits: a new region 'Sides' with the 2 picked faces (%s; status %r)"
                  % (sorted(after), dock._foamcad_status.text() if dock_now() is not None else "closed"),
                  "Sides" in after and after["Sides"]["member_count"] == 2)
            check("the source kept its other 2 faces", after.get("Walls", {}).get("member_count") == 2)
            check("the split is one undo step (%d -> %d)" % (n_undo, undo_count()), undo_count() == n_undo + 1)
            splits = [r for r in recorded if r[0] == "SEM.SURFACE.SPLIT"]
            check("SEM.SURFACE.SPLIT got region, members and name from the form",
                  len(splits) == 1 and splits[0][1].get("name") == "Sides" and len(splits[0][1].get("members", [])) == 2)
            check("the dock closes after a committed split", dock_now() is None)

        select("Face1")
        n_regions, n_undo = len(rows()), undo_count()
        dock = start("FoamCAD_SplitRegion")
        if dock is not None:
            type_into(dock._foamcad_fields["name"][0], "Never")
            escape(dock._foamcad_fields["name"][0])
            check("Esc cancels Split Region: nothing created, no undo step",
                  dock_now() is None and len(rows()) == n_regions and undo_count() == n_undo)
        else:
            check("Split Region reopened for the Esc case", False)

        # ---- 2. Create Interface ----------------------------------------------------------------
        select("Face5", "Face6")
        n_regions, n_undo = len(rows()), undo_count()
        dock = start("FoamCAD_CreateInterface")
        check("Create Interface opens an Options dock, not a modal", dock is not None and not modal_open())
        if dock is not None:
            fields = dock._foamcad_fields
            check("the picked faces fill side A and side B (%s | %s)" % (
                fields["side_a"][0].currentText(), fields["side_b"][0].currentText()),
                fields["side_a"][0].currentText().startswith("CapLow")
                and fields["side_b"][0].currentText().startswith("CapHigh"))
            check("the pair kind is a choice of interface/periodic/coupled",
                  [fields["kind"][0].itemText(i) for i in range(fields["kind"][0].count())]
                  == ["interface", "periodic", "coupled"])
            key(fields["name"][0], QtCore.Qt.Key_Return)
            check("a missing name is refused with the form still open", dock_now() is not None)
            choose(fields["side_b"][0], "CapLow")
            check("side B changed to the same region as side A", fields["side_b"][0].currentText().startswith("CapLow"))
            type_into(fields["name"][0], "Flange pair")
            key(fields["name"][0], QtCore.Qt.Key_Return)
            check("the same region on both sides is refused (%r)" % dock._foamcad_status.text(),
                  dock_now() is not None and "different" in dock._foamcad_status.text()
                  and not [r for r in recorded if r[0] == "SEM.INTERFACE.CREATE"])
            choose(fields["side_b"][0], "CapHigh")
            key(fields["name"][0], QtCore.Qt.Key_Return)
            made = [(o, p, resolve(r)) for o, p, r in recorded if o == "SEM.INTERFACE.CREATE"]  # A-D5
            check("Return creates the interface from the form (kind %s)" % [m[1].get("kind") for m in made],
                  len(made) == 1 and made[0][1].get("kind") == "interface" and made[0][2].succeeded
                  or (len(made) == 1 and made[0][2] is not None and made[0][2].needs_review))
            check("the interface is one undo step (%d -> %d)" % (n_undo, undo_count()), undo_count() == n_undo + 1)
            check("the dock closes after a committed interface", dock_now() is None)

        FoamGui.Selection.clearSelection()
        dock = start("FoamCAD_CreatePeriodicInterface")
        check("Periodic Pair is the same form with the kind fixed (no kind row)",
              dock is not None and "kind" not in dock._foamcad_fields)
        if dock is not None:
            escape(dock._foamcad_fields["name"][0])

        # ---- 3. Save Selection ------------------------------------------------------------------
        select("Face1", "Face2")
        n_undo = undo_count()
        dock = start("FoamCAD_SaveSelection")
        check("Save Selection opens an Options dock, not a modal", dock is not None and not modal_open())
        if dock is not None:
            name_edit = dock._foamcad_fields["name"][0]
            key(name_edit, QtCore.Qt.Key_Return)
            check("an empty group name is refused with the form open", dock_now() is not None)
            type_into(name_edit, "Pair of sides")
            key(name_edit, QtCore.Qt.Key_Return)
            saved = [(o, p, resolve(r)) for o, p, r in recorded if o == "SEM.SELECTION.SAVE"]  # A-D5
            payload = next((a.payload for a in saved[0][2].artifacts if a.kind == "named_selection"), {}) if saved else {}
            check("the group was saved with its 2 faces (%s; status %r)"
                  % (payload, dock._foamcad_status.text() if dock_now() is not None else "closed"),
                  payload.get("name") == "Pair of sides" and payload.get("member_count") == 2)
            check("saving is one undo step (%d -> %d)" % (n_undo, undo_count()), undo_count() == n_undo + 1)

        # ---- 4. Bulk Rename ---------------------------------------------------------------------
        FoamGui.Selection.clearSelection()
        before_names = sorted(rows())
        n_undo = undo_count()
        dock = start("FoamCAD_BulkRename")
        check("Bulk Rename opens an Options dock, not a modal", dock is not None and not modal_open())
        if dock is not None:
            listing = dock.findChild(QtWidgets.QListWidget, "FoamCADBulkRenameRegions")
            operation = dock._foamcad_fields["operation"][0]
            check("the region checklist lists every region and nothing is ticked",
                  listing is not None and listing.count() >= 3 and not any(
                      listing.item(i).checkState() == QtCore.Qt.Checked for i in range(listing.count())))
            choose(operation, "Find and replace")
            check("find_replace is the chosen operation (%s)" % operation.currentText(),
                  operation.currentText() == "find_replace")  # typed as shown (M7 D-B034-8), kept as the engine's name
            check("only the rows find_replace uses are shown (find/replace/match yes, prefix/template no)",
                  dock._foamcad_fields["find"][0].isVisible() and dock._foamcad_fields["match"][0].isVisible()
                  and not dock._foamcad_fields["prefix"][0].isVisible()
                  and not dock._foamcad_fields["template"][0].isVisible())
            type_into(dock._foamcad_fields["find"][0], "Cap")
            type_into(dock._foamcad_fields["replace"][0], "Lid")
            key(dock._foamcad_fields["replace"][0], QtCore.Qt.Key_Return)
            check("nothing ticked is refused with the form open (%r)" % dock._foamcad_status.text(),
                  dock_now() is not None and "tick" in dock._foamcad_status.text() and sorted(rows()) == before_names)
            check("clicking CapLow's box ticks it", tick_row(listing, "CapLow"))
            check("clicking CapHigh's box ticks it", tick_row(listing, "CapHigh"))
            check("the typed find/replace values survived the refusal",
                  dock._foamcad_fields["find"][0].text() == "Cap" and dock._foamcad_fields["replace"][0].text() == "Lid")
            key(dock._foamcad_fields["replace"][0], QtCore.Qt.Key_Return)
            after = sorted(rows())
            check("Return renamed the two ticked regions (%s)" % after,
                  "LidLow" in after and "LidHigh" in after and "CapLow" not in after)
            check("regions that were not ticked kept their names", "Walls" in after and "Sides" in after)
            check("the bulk rename is one undo step (%d -> %d)" % (n_undo, undo_count()), undo_count() == n_undo + 1)
            bulk = [r for r in recorded if r[0] == "SEM.BULK_RENAME"]
            check("SEM.BULK_RENAME got operation, regions and find/replace from the form",
                  len(bulk) == 1 and bulk[0][1].get("operation") == "find_replace"
                  and bulk[0][1].get("find") == "Cap" and bulk[0][1].get("replace") == "Lid"
                  and len(bulk[0][1].get("regions", [])) == 2)

        dock = start("FoamCAD_BulkRename")
        if dock is not None:
            operation = dock._foamcad_fields["operation"][0]
            choose(operation, "Name")  # M7 D-B034-8: readable names; a space would open the list, so Down goes on
            for _ in range(2):
                QtTest.QTest.keyClick(operation, QtCore.Qt.Key_Down)
            settle(0.2)
            listing = dock.findChild(QtWidgets.QListWidget, "FoamCADBulkRenameRegions")
            check("interface_pairs hides the checklist and the parameter rows",
                  operation.currentText() == "interface_pairs" and not listing.isVisible()
                  and not dock._foamcad_fields["find"][0].isVisible())
            escape(operation)
            check("Esc cancels Bulk Rename", dock_now() is None)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            regions_cmd.invoke = real_invoke
        except Exception:  # noqa: BLE001
            pass
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if doc.Name in FoamApp.listDocuments():
            FoamApp.closeDocument(doc.Name)
    print("W3 CFD FORMS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_cfd_forms_gui_check"):
    sys.exit(main())
