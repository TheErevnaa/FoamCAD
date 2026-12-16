# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 R3b: the Add-on Manager in the live GUI (Preferences > FoamCAD > Add-ons).

An add-on loads when FoamCAD starts, so this check is three sessions on ONE profile that is kept between
them. Run the same command three times; each run does the next phase and says which one it did:

    set FOAMCAD_GUI_PROFILE=real
    set FOAMCAD_USER_HOME=<an empty folder made for this check, with Distribution/gui_profile/user.cfg and
                           system.cfg copied into it>
    python Distribution/gui_evidence.py --script Test/p34_r3b_addons_gui_check.py     (three times)

It refuses to run on a profile that is not ``FOAMCAD_USER_HOME`` (it never installs into the real one), and
keeps its approvals file inside that folder. Delete the folder to start again.

1  install: the page is in the preference dialog; the sample add-on (``Test/fixtures/sample_addon``, packaged
   as a .zip here) installs through the page, a damaged package is refused with the reason, the row says
   "Loads at the next start", and no tab or command exists yet.
2  loaded (after the restart): the tab "Sample Blocks (unverified)" is on the ribbon and its button makes a
   block; Approve takes "(unverified)" off; unticking Enabled and saving takes the tab off at once.
3  disabled (after the restart): no tab and no command (its InitGui.py did not run); the row is unticked;
   Remove deletes the folder and the row.

Not covered here: hiding the tab on the Ribbon tabs page (D14, "Show tab"): that page is step R1.
"""
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

EXT = "sample.blocks"
KEY = "ext:sample.blocks/blocks"
COMMAND = "SampleBlocks_MakeBlock"


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    module = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(module))
    from foamcad import addons, ribbon
    from Gui import addons_page

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.8):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def ext_tab():
        """The text of the sample's ribbon tab, or None when the ribbon has no such tab."""
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        for index in range(tabs.count() if tabs is not None else 0):
            if getattr(tabs.widget(index), "_foamcad_ext_key", None) == KEY:
                return tabs.tabText(index)
        return None

    def row(page):
        page.refresh()
        return next((state for state in page.states if state.extension_id == EXT), None)

    def status(page):
        state = row(page)
        return addons_page.status_text(state) if state is not None else None

    home = os.environ.get("FOAMCAD_USER_HOME", "")
    data = Path(FoamApp.getUserAppDataDir())
    if not home or Path(home).resolve() != data.resolve():
        check("the session runs on its own profile (FOAMCAD_USER_HOME=%r, user data %s)" % (home, data), False)
        return 1
    os.environ["FOAMCAD_APPROVALS_FILE"] = str(data / "ext-approvals.json")
    mod = Path(addons_page.mod_dir())
    phase_file = data / "p34_r3b_phase.json"
    phase = json.loads(phase_file.read_text(encoding="utf-8"))["next"] if phase_file.is_file() else 1
    print("[INFO] PLAN-034 R3b add-ons check, phase %d of 3; profile %s" % (phase, data), flush=True)
    settle(1.5)
    page = addons_page.AddonsPage()

    if phase == 1:
        found = {}

        def drive(tries=[0]):
            modal = app.activeModalWidget()
            tree = modal.findChild(QtWidgets.QTreeWidget, "FoamCADAddons_List") if modal else None
            if tree is None and tries[0] < 60:
                tries[0] += 1
                QtCore.QTimer.singleShot(100, drive)
                return
            if modal is not None:
                found["page"] = tree is not None
                found["buttons"] = sorted(b.objectName() for b in modal.findChildren(QtWidgets.QPushButton)
                                          if b.objectName().startswith("FoamCADAddons_"))
                found["old"] = modal.findChild(QtWidgets.QWidget, "FoamCADPref_Disabled") is not None
                modal.reject()

        QtCore.QTimer.singleShot(300, drive)
        FoamGui.showPreferences("FoamCAD", 1)
        check("Preferences > FoamCAD has the Add-ons page (needs r3b-pending.patch in preferences_page.py)",
              found.get("page"))
        check("the page has Install from file, Approve, Remove and Open folder (%s)" % found.get("buttons"),
              found.get("buttons") == ["FoamCADAddons_Approve", "FoamCADAddons_Install",
                                       "FoamCADAddons_OpenFolder", "FoamCADAddons_Remove"])
        check("the free-text Disabled extensions field is gone from the FoamCAD page", found.get("old") is False)
        note = page.form.findChild(QtWidgets.QLabel, "FoamCADAddons_Note")
        check("one visible line says installing runs the add-on's code; the explanation is its hover tip",
              note is not None and "runs its code" in note.text() and "\n" not in note.text()
              and len(note.toolTip()) > len(note.text()))
        check("every button and column has a hover tip",
              all(button.toolTip() for button in page.buttons.values())
              and all(page.tree.headerItem().toolTip(c) for c in range(page.tree.columnCount())))
        check("no add-on is installed at the start", row(page) is None and ext_tab() is None)

        scratch = Path(tempfile.mkdtemp(prefix="p34r3b-"))
        package = scratch / "sample.blocks.zip"
        addons.pack(module / "Test" / "fixtures" / "sample_addon", package)
        import zipfile

        damaged = scratch / "damaged"
        with zipfile.ZipFile(package) as archive:
            archive.extractall(damaged)
        (damaged / "sample_blocks_addon.py").write_text("changed\n", encoding="utf-8")
        try:
            page.install_path(str(damaged))
            reason = ""
        except addons.AddonError as exc:
            reason = str(exc)
        check("a package with a changed file is refused with the reason (%s)" % reason,
              "digest mismatch: sample_blocks_addon.py" in reason and not (mod / EXT).exists())

        state = page.install_path(str(package))
        check("the sample installs from its .zip into the user Mod folder (%s)" % state.path,
              (mod / EXT / "InitGui.py").is_file() and (mod / EXT / addons.MANIFEST_NAME).is_file())
        item = page.tree.currentItem()
        cells = [item.text(c) for c in range(page.tree.columnCount())] if item is not None else []
        check("its row shows name, version, publisher, tab, trust and the restart note (%s)" % cells,
              cells == ["", "Sample Blocks", "0.1.0", "FoamCAD", "Sample Blocks", "Unverified",
                        "Loads at the next start"]
              and item.checkState(0) == QtCore.Qt.Checked)
        check("Approve and Remove are live for the picked row",
              page.buttons["Approve"].isEnabled() and page.buttons["Remove"].isEnabled())
        try:
            page.install_path(str(package))
            reason = ""
        except addons.AddonError as exc:
            reason = str(exc)
        check("installing it a second time is refused (%s)" % reason, "already installed" in reason)
        settle(1.0)
        check("nothing loaded in this session: no tab, no command",
              ext_tab() is None and COMMAND not in FoamGui.listCommands())

    elif phase == 2:
        check("after the restart the add-on's tab is on the ribbon, unverified (%r)" % ext_tab(),
              ext_tab() == "Sample Blocks (unverified)")
        state = row(page)
        check("its row: loaded, enabled, Unverified, no status (%s)" % (state,),
              state is not None and state.loaded and state.enabled and state.trust == "unverified"
              and status(page) == "")
        check("its command is registered", COMMAND in FoamGui.listCommands())
        doc = FoamApp.newDocument("P34R3b")
        FoamApp.setActiveDocument(doc.Name)
        settle(1.0)
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        for index in range(tabs.count()):
            if getattr(tabs.widget(index), "_foamcad_ext_key", None) == KEY:
                tabs.setCurrentIndex(index)
        settle(1.0)
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + COMMAND)
        check("the tab's Block button is there and enabled", button is not None and button.isEnabled())
        if button is not None:
            button.click()
        end = time.time() + 20
        while time.time() < end and not any(o.isDerivedFrom("Part::Feature") for o in doc.Objects):
            settle(0.2)
        solids = [o for o in doc.Objects if o.isDerivedFrom("Part::Feature")]
        check("the button makes the 20 mm block through the facade (%s)"
              % [round(o.Shape.Volume, 3) for o in solids],
              len(solids) == 1 and abs(solids[0].Shape.Volume - 8000.0) < 1e-6)
        FoamApp.closeDocument(doc.Name)
        settle(0.5)

        page.select(EXT)
        page.approve_selected()
        settle(1.5)
        check("Approve: the row reads Approved and the approvals file holds the version",
              row(page).trust == "approved" and ribbon.read_approvals().get(EXT) == "0.1.0")
        check("Approve: \"(unverified)\" is off the tab (%r)" % ext_tab(), ext_tab() == "Sample Blocks")
        check("Approve is off for an approved add-on",
              page.select(EXT) and not page.buttons["Approve"].isEnabled())

        page.set_enabled_tick(EXT, False)
        check("an unticked row changes nothing until the dialog is saved", ext_tab() == "Sample Blocks")
        page.saveSettings()
        settle(1.5)
        check("saving writes the Disabled extensions setting (%r)" % addons_page.params().GetString("Disabled", ""),
              EXT in addons.disabled_names(addons_page.params()))
        check("Disabled: the tab is off the ribbon at once", ext_tab() is None)
        check("Disabled: the row says it is unloaded at the next start (%r)" % status(page),
              status(page) == "Disabled; unloaded at the next start" and not row(page).enabled)
        FoamApp.saveParameter()

    else:
        check("after the restart the disabled add-on has no tab", ext_tab() is None)
        check("its GUI code did not run: no command, no contribution",
              COMMAND not in FoamGui.listCommands()
              and EXT not in [c.extension_id for c in ribbon.contributions()])
        state = row(page)
        check("its row is still there, unticked, Approved, Disabled (%r)" % status(page),
              state is not None and not state.enabled and not state.loaded and state.trust == "approved"
              and status(page) == "Disabled")
        page.select(EXT)
        check("Remove is live for it", page.buttons["Remove"].isEnabled())
        outcome = page.remove_selected()
        settle(1.0)
        check("Remove deletes the add-on's folder (%s)" % outcome,
              outcome == "removed" and not (mod / EXT).exists())
        check("its row is gone and it is no longer in the Disabled extensions setting",
              row(page) is None and EXT not in addons.disabled_names(addons_page.params()))
        check("nothing is left scheduled", addons.pending_removals(mod) == ())
        FoamApp.saveParameter()

    if not failed:
        phase_file.write_text(json.dumps({"next": phase + 1 if phase < 3 else 1}), encoding="utf-8")
    print("P34 R3B ADD-ONS GUI phase %d: %d pass, %d fail%s" % (
        phase, passed, failed,
        "" if failed else ("; all three phases done" if phase == 3 else "; run it again for phase %d" % (phase + 1))),
        flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p34_r3b_addons_gui_check"):
    try:
        code = main()
    except Exception:  # noqa: BLE001 - a crash is a failed check, with its traceback in the record
        traceback.print_exc()
        print("[FAIL] the check raised", flush=True)
        code = 1
    sys.exit(code)
