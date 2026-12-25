# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-5006, the lines about work under way can be seen in the status bar.

They went to the native message place, which has no width beside FoamCAD's zone. Each line is asked for by the code that
says it; what counts is the text drawn in a label a user can see, not QStatusBar.currentMessage().
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import autosave, commands_rebuild, job_host, notices, save_driver, statusbar

    passed = failed = 0

    def check(label, condition, seen=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, "" if condition else "; seen: %r" % (seen,)),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.2):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def seen():
        """The texts drawn in the bar's visible labels."""
        return [label.text() for label in window.statusBar().findChildren(QtWidgets.QLabel)
                if label.isVisible() and label.width() > 20 and label.text().strip()]

    def shows(part):
        return any(part in text for text in seen())

    doc = FoamApp.newDocument("Plate")
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    statusbar.set_tool_context()
    settle(1.0)
    statusbar.end_notice()
    rest = seen()

    save_driver.say_save_follows(doc)
    settle()
    check("a save that follows says so", shows("Saving Plate"), seen())
    settle(5.5)
    check("and the bar goes back after 5 s", seen() == rest, seen())
    save_driver.say_waiting_for_file(doc)
    settle()
    check("a save that waits for the file says so", shows("Saving Plate: waiting"), seen())
    job_host.say_runs_here(doc, "linked files are not saved")
    settle()
    check("commands that hold the window say so", shows("Commands of Plate"), seen())

    statusbar.notify("Box: done")
    save_driver.say_save_follows(doc)
    settle()
    check("the line covers a plain notice", shows("Saving Plate"), seen())
    statusbar.notify("Nothing was cut", "error")
    save_driver.say_waiting_for_file(doc)
    settle()
    check("the line does not cover a refusal", shows("Nothing was cut") and not shows("Saving"), seen())
    statusbar.end_notice()
    settle()
    check("it shows once the refusal is gone", shows("Saving Plate"), seen())
    settle(5.5)
    check("and ends in its time", seen() == rest, seen())

    commands_rebuild._status(commands_rebuild.tr(commands_rebuild.HELD_STATUS))
    settle()
    check("a held rebuild says so", shows("Rebuild held"), seen())
    statusbar.set_tool_context("Pull", "Drag the arrow")
    settle()
    check("a tool's instructions come before it", shows("Drag the arrow") and not shows("Rebuild held"), seen())
    autosave._notify("Autosave waits")
    settle()
    check("autosave does not cover a tool's instructions", shows("Drag the arrow"), seen())
    save_driver.say_save_follows(doc)
    settle()
    check("a save does, for its time", shows("Saving Plate"), seen())
    settle(5.5)
    check("then the instructions are back", shows("Drag the arrow"), seen())
    commands_rebuild._status(commands_rebuild.tr(commands_rebuild.HELD_STATUS))
    statusbar.set_tool_context()
    settle()
    check("a held rebuild is said again when the tool has closed", shows("Rebuild held"), seen())
    commands_rebuild._status("Rebuilt once")
    settle()
    check("the release replaces it", shows("Rebuilt once") and not shows("Rebuild held"), seen())
    autosave._notify("")
    settle()
    check("an empty text ends the line", seen() == rest, seen())
    kept = [notices.line(row) for row in notices.NOTICES.entries()]
    check("none of the lines is in the Notices history", not any("Saving" in row or "held" in row for row in kept), kept)

    FoamApp.closeDocument(doc.Name)
    print("SUMMARY: %d passed, %d failed" % (passed, failed), flush=True)
    return failed


if __name__ in ("__main__", "bug5006_status_lines_gui_check"):
    try:
        sys.exit(1 if main() else 0)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        print("[FAIL] the check ran to its end", flush=True)
        sys.exit(1)
