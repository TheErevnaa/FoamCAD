# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-058 Interference options from the ribbon.

Two boxes overlap by 0.001 mm (numeric noise) and a third by 5 mm. A person
selects all three and clicks the ribbon Interference button: the Options dock
shows Contact tolerance (0.01 mm) and Minimum interference volume (0); Apply
reports the 0.001 mm pair as contact below the threshold and the 5 mm pair as
interference. Setting the minimum volume to 0.01 mm³ and applying again
reports the noise pair as interference. Every press is the real ribbon button
and dock Apply; every result the real CAD.INTERFERENCE op (the module's
``invoke`` is wrapped only to read the result back).
"""
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    gp7 = sys.modules.get("Gui.commands_gp7")
    if gp7 is None:
        import Gui.commands_gp7 as gp7
    from Gui.result_text import artifact_lines

    shots = Path(os.environ.get(
        "FOAMCAD_INTERFERENCE_SHOTS",
        os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-interference_options_gui_check"))).resolve()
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

    results = []
    real_invoke = gp7.invoke

    def recording_invoke(*args, **kwargs):
        result = real_invoke(*args, **kwargs)
        results.append(result)
        return result

    doc = FoamApp.newDocument("InterferenceOptionsGUI")
    gp7.invoke = recording_invoke
    try:
        for name, x in (("P", 0.0), ("Q", 9.999), ("R", 5.0)):
            obj = doc.addObject("Part::Feature", name)
            obj.Shape = Part.makeBox(10, 10, 10, FoamApp.Vector(x, 0, 0))
        doc.recompute()
        FoamGui.Selection.clearSelection()
        for name in ("P", "Q", "R"):
            FoamGui.Selection.addSelection(doc.getObject(name))
        settle()

        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Interference")
        check("ribbon button Interference exists", button is not None)
        button.click()
        settle(0.8)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check("Interference opens the Options dock", dock is not None and dock.isVisible())
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("the dock shows tolerance and min_volume (%s)" % sorted(fields),
              {"tolerance", "min_volume"} <= set(fields))
        tolerance = fields["tolerance"]
        check("Contact tolerance defaults to 0.01 mm (%s %s)"
              % (tolerance[0].value(), tolerance[1].currentText() if tolerance[1] else None),
              abs(tolerance[0].value() - 0.01) < 1e-12
              and tolerance[1] is not None and tolerance[1].currentText() == "mm")
        check("Minimum interference volume defaults to 0", fields["min_volume"][0].value() == 0.0)

        dock._foamcad_apply_button.click()
        settle(0.8)
        report = next((a.payload for a in results[-1].artifacts if a.kind == "interference_report"),
                      None) if results else None
        rows = {(r["left"], r["right"]): r for r in (report or {}).get("pairs", ())}
        lines = artifact_lines(results[-1].artifacts) if results else []
        print("  default:", lines, flush=True)
        check("Apply runs CAD.INTERFERENCE: 0.001 mm overlap P/Q is contact below the threshold",
              rows.get(("P", "Q"), {}).get("interferes") is False
              and rows[("P", "Q")].get("below_threshold") is True)
        check("the 5 mm overlap P/R interferes", rows.get(("P", "R"), {}).get("interferes") is True)
        check("the Inspect text says the overlap is below the threshold",
              any("P / Q" in line and "below the" in line for line in lines))
        shots.mkdir(parents=True, exist_ok=True)
        shot = shots / "gui-interference-options.png"
        window.grab().save(str(shot))

        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        print("  form still open after Apply:", "min_volume" in fields, flush=True)
        if "min_volume" not in fields:  # the form closed on Apply: select and open it again
            FoamGui.Selection.clearSelection()
            for name in ("P", "Q"):
                FoamGui.Selection.addSelection(doc.getObject(name))
            settle()
            button.click()
            settle(0.8)
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            fields = getattr(dock, "_foamcad_fields", {})
        fields["min_volume"][0].setValue(0.01)
        dock._foamcad_apply_button.click()
        settle(0.8)
        report = next((a.payload for a in results[-1].artifacts if a.kind == "interference_report"),
                      None)
        rows = {(r["left"], r["right"]): r for r in (report or {}).get("pairs", ())}
        check("with min_volume 0.01 mm3 the same P/Q overlap interferes (%s)"
              % (report or {}).get("min_volume_mm3"),
              rows.get(("P", "Q"), {}).get("interferes") is True
              and (report or {}).get("min_volume_mm3") == 0.01)
        check("screenshot saved: %s" % shot, shot.is_file())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        gp7.invoke = real_invoke
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("INTERFERENCE OPTIONS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "interference_options_gui_check"):
    sys.exit(main())
