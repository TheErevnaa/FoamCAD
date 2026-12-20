# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: M7 fix2 fault 1, Combine (Merge) with a BIM Column selected.

A BIM Column (made by CAD.BIM.STRUCTURE, the BIM Column tool's operation) selected with an object that has no
shape (a Scene object) is refused by the ribbon's Combine with a message naming that object; it was "FoamCAD hit an
internal error". The column with a box that overlaps its top merges: one solid whose volume is the column's plus the
box's less their overlap, one undo step, and undo takes it back.
"""
import sys
import time
import traceback
from pathlib import Path

from job_wait import wait_idle  # noqa: E402


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    direct = sys.modules.get("Gui.commands_direct")
    if direct is None:
        import Gui.commands_direct as direct
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        wait_idle()

    def tool_button(action):
        found = window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + action.replace(":", "_"))
        return found[0] if found else None

    results = []  # what Done (invoke) and the live preview returned
    real_invoke, real_preview = direct.invoke, direct.preview

    def recording_invoke(*args, **kwargs):
        result = real_invoke(*args, **kwargs)
        results.append(("done", result))
        return result

    def recording_preview(*args, **kwargs):
        result = real_preview(*args, **kwargs)
        results.append(("preview", result))
        return result

    V = FoamApp.Vector
    doc = FoamApp.newDocument("Fix2BimCombine")
    direct.invoke, direct.preview = recording_invoke, recording_preview
    try:
        from Gui.commands import invoke
        from foamcad.facade.envelope import TERMINAL_STATES
        from foamcad.facade import Quantity
        from job_wait import resolve

        made = resolve(invoke("CAD.BIM.STRUCTURE", kind="column", position=[Quantity(0.0, "mm")] * 3))
        settle(1.0)
        column = doc.getObject(made.created[0].identifier) if made is not None and made.created else None
        check("fixture: the BIM Column tool's operation made an Arch Structure with one solid (%s)"
              % (made.message if made is not None else None),
              column is not None and len(column.Shape.Solids) == 1)
        top = column.Shape.BoundBox.ZMax
        block = doc.addObject("Part::Feature", "Block")
        block.Shape = Part.makeBox(500, 500, 500, V(-250, -250, top - 250))
        scene = doc.addObject("App::FeaturePython", "Scene")  # a selectable object with no shape
        doc.recompute()
        settle(0.5)
        expected = column.Shape.Volume + block.Shape.Volume - column.Shape.common(block.Shape).Volume

        def combine(*objs):
            FoamGui.Selection.clearSelection()
            for obj in objs:
                FoamGui.Selection.addSelection(doc.Name, obj.Name)
            settle(0.3)
            del results[:]
            tool_button("FoamCAD_DirectCombineMerge").click()
            settle(1.0)
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
            check("Combine on %s opens preset to Merge" % [o.Label for o in objs],
                  "operation" in fields and fields["operation"][0].currentText() == "Merge")
            if "operation" not in fields:
                return None
            dock._foamcad_apply_button.click()
            settle(3.0)
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            status = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus") if dock is not None else None
            shown = status.text() if status is not None and status.isVisible() else ""
            settled = [(kind, resolve(r)) for kind, r in results if r is not None]
            settled = [(kind, r) for kind, r in settled if getattr(r, "command_id", "") == "DIRECT.COMBINE.MERGE"
                       and getattr(r, "status", None) in TERMINAL_STATES]  # a started exact preview is not a verdict
            del results[:]
            return settled, shown

        check("the Combine button is on the ribbon", tool_button("FoamCAD_DirectCombineMerge") is not None)
        # the BIM Column with an object that has no shape: a refusal that names it, not an internal error
        undo_before = doc.UndoCount
        # the exact preview refuses in the background and the panel shows it; Done then applies nothing (D5)
        settled, shown = combine(column, scene)
        seen = ["%s %s %s: %s" % (kind, r.status, getattr(r, "error_code", None), r.message) for kind, r in settled]
        check("Column + Scene is not an internal error %s %r" % (seen, shown),
              "internal error" not in shown.lower() and all(
                  not r.succeeded and "INTERNAL" not in str(getattr(r, "error_code", None)) for _, r in settled))
        check("the panel shows the refusal naming %s (%r)" % (scene.Label, shown),
              scene.Label in shown and "no shape" in shown)
        check("the refusal changed nothing (undo %d -> %d)" % (undo_before, doc.UndoCount),
              doc.UndoCount == undo_before and not any(o.TypeId == "Part::MultiFuse" for o in doc.Objects))
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        settle(0.5)
        # the BIM Column with a solid: merged
        settled, _ = combine(column, block)
        merged = next((r for kind, r in reversed(settled) if kind == "done"), None)
        check("Merge with the BIM Column committed (%s, %s)"
              % (getattr(merged, "error_code", None), merged.message if merged else None),
              merged is not None and merged.succeeded)
        result = next((o for o in doc.Objects if o.TypeId == "Part::MultiFuse"), None)
        volume = result.Shape.Volume if result is not None else -1.0
        check("the result is one solid of volume %.1f == %.1f" % (volume, expected),
              result is not None and len(result.Shape.Solids) == 1 and abs(volume - expected) < 1e-6 * expected)
        check("one undo step (%d -> %d)" % (undo_before, doc.UndoCount), doc.UndoCount == undo_before + 1)
        doc.undo()
        settle(1.0)
        check("undo takes the merge back", not any(o.TypeId == "Part::MultiFuse" for o in doc.Objects))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        direct.invoke, direct.preview = real_invoke, real_preview
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("FIX2 BIM COMBINE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "m7_fix2_bim_combine_gui_check"):
    sys.exit(main())
