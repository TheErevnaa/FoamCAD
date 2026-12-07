# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W4 N9-29 (M6) in the live GUI.

  * Help > Support Bundle shows a preview dialog BEFORE anything is written; Cancel writes nothing; Save
    writes the zip; the zip holds no user name, no user folders, no geometry.
  * F1 help for Pull shows the option-panel items and every accepted parameter.
  * A refused facade command surfaces the next-action text through the same path the ribbon uses.

Route: GUI (real dialog found by objectName and clicked through Qt) for the dialog; the refusal is a
facade call through Gui.commands.invoke (the ribbon's own entry point).
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import getpass
import os
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import command_help, commands_support

    out = Path(os.environ.get("FOAMCAD_W4_DIAG_OUT") or tempfile.mkdtemp(prefix="w4diag_"))
    out.mkdir(parents=True, exist_ok=True)
    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(n=20):
        for _ in range(n):
            app.processEvents()

    doc = FoamApp.newDocument("W4Diag")
    try:
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(40, 40, 20)
        doc.recompute()
        user = getpass.getuser()
        home_report = "C:" + chr(92) + "Users" + chr(92) + user + chr(92) + "Documents" + chr(92) + "ClientZ" + chr(92) + "wing.FCStd"
        FoamApp.Console.PrintMessage("W4DIAG opened %s password=hunter2\n" % home_report)
        settle()

        print("-- support bundle preview", flush=True)
        target = out / "w4-support.zip"
        if target.exists():
            target.unlink()
        shown = {}
        commands_support._choose_output = lambda default: str(target)

        # real dialog: press Cancel on it
        def press(button_text):
            box_ = app.activeModalWidget()
            if box_ is None or box_.objectName() != "FoamCADSupportBundlePreview":
                QtCore.QTimer.singleShot(100, lambda: press(button_text))
                return
            shown["text"] = box_.text()
            for b in box_.buttons():
                if button_text in b.text():
                    b.click()
                    return
        QtCore.QTimer.singleShot(200, lambda: press("Cancel"))
        result = commands_support.SupportBundle().Activated()
        settle()
        check("the preview dialog opened before anything was written", "support bundle will contain" in shown.get("text", ""))
        check("Cancel returns nothing and writes no file", result is None and not target.exists())
        check("the preview lists fault/report/system/crash entries",
              all(n in shown.get("text", "") for n in ("report-view.txt", "system.txt", "crash-dumps.txt")))
        check("the preview says no geometry is included", "Model geometry: none included." in shown.get("text", ""))

        QtCore.QTimer.singleShot(200, lambda: press("Choose where"))
        manifest = commands_support.SupportBundle().Activated()
        settle()
        check("Save writes the zip", manifest is not None and target.exists())
        if target.exists():
            from foamcad.release import support_bundle
            check("the bundle verifies", support_bundle.verify(target) == ())
            with zipfile.ZipFile(target) as archive:
                names = archive.namelist()
                blob = b"\n".join(archive.read(n) for n in names).decode("utf-8", "replace")
            check("the user's report line reached the bundle (file name kept)", "wing.FCStd" in blob)
            check("no user name in the bundle", user not in blob)
            check("no user folders in the bundle", "ClientZ" not in blob and "Documents" not in blob)
            check("no secret in the bundle", "hunter2" not in blob)
            check("no geometry file or dump in the bundle",
                  not [n for n in names if Path(n).suffix.lower() in support_bundle.GEOMETRY_SUFFIXES])
            check("ids are in system.txt", "build_revision:" in blob and "active_document_id:" in blob)

        print("-- command help", flush=True)
        dialog = command_help.show_help("FoamCAD_Pull")
        settle()
        text = dialog.text() if dialog is not None else ""
        check("Pull help opens", dialog is not None)
        check("Pull help lists the option-panel items", "Options panel:" in text and "Promote to parameter" in text)
        check("Pull help names a parameter past the old 8-row cap", "Also accepts:" in text)
        if dialog is not None:
            dialog.close()

        print("-- refusal text through the ribbon entry point", flush=True)
        from Gui.commands import invoke
        from foamcad.facade import Quantity
        result = _settled(invoke("CAD.FILLET", base="Nope", edges=[1], radius=Quantity(1.0, "mm")))
        message = getattr(result, "message", "") or ""
        check("a refused command carries operation, target, condition and next action (%s)" % message[:160],
              "CAD.FILLET" in message and "'Nope'" in message and "no object named" in message
              and "model tree" in message)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("W4 DIAG GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w4_diag_gui_check"):
    sys.exit(main())
