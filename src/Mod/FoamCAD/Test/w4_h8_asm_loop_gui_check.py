# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1823 loop (H-8): the tail of w4_n923 scenario_conflict, repeated in one session.

Each round: new document, three boxes, an assembly with three links, the Place Component dock (type x, Done), the
Interference card (Check), then the document is closed and the cards are rejected and pumped -- the step at
which the single run fails about every second time with ``SystemError: unknown opcode``. The round count is
FOAMCAD_H8_ROUNDS (default 12); FOAMCAD_H8_VARIANT: ``full`` (default), ``nodock`` (no Place dock), ``nocard`` (no
Interference card), ``bare`` (neither). Progress goes to FOAMCAD_H8_LOG after every step (flushed).
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
LOG = os.environ.get("FOAMCAD_H8_LOG", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h8_asm_loop_gui_check-asm-loop.log"))


def _log(text):
    with open(LOG, "a", encoding="utf-8") as handle:
        handle.write("%s %s\n" % (time.strftime("%H:%M:%S"), text))
        handle.flush()
        os.fsync(handle.fileno())


def main():
    import FoamApp
    from w4_n923_common import Kit
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    g = Kit()
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    rounds = int(os.environ.get("FOAMCAD_H8_ROUNDS", "12"))
    variant = os.environ.get("FOAMCAD_H8_VARIANT", "full")
    _log("loop start rounds=%d variant=%s" % (rounds, variant))

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, getattr(result, "message", "no result")))
        return result

    def close_cards():
        for dialog in g.window.findChildren(g.QtWidgets.QDialog):
            if dialog.objectName().startswith("FoamCAD") and dialog.isVisible():
                dialog.reject()
        g.pump(100)

    failures = 0
    for index in range(1, rounds + 1):
        step = "start"
        try:
            step = "newDocument"
            doc = FoamApp.newDocument("H8Loop%d" % index)
            FoamApp.setActiveDocument(doc.Name)
            g.FoamGui.setActiveDocument(doc.Name)
            g.settle()
            for name in ("X", "Y", "Z"):
                box = doc.addObject("Part::Box", name)
                box.Length, box.Width, box.Height = 10, 10, 10
            doc.recompute()
            step = "assembly"
            asm = run("CAD.ASSEMBLY.CREATE", name="Pair").created[0].identifier
            for name, base in (("X", (0, 0, 0)), ("Y", (0, 0, 50)), ("Z", (6, 0, 0))):
                run("CAD.ASSEMBLY.INSERT", assembly=asm, source=name, name="L" + name, position=[mm(v) for v in base])
            run("CAD.ASSEMBLY.GROUND", assembly=asm, target="LX")
            if variant in ("full", "nodock"):
                step = "interference"
                g.press_ribbon("FoamCAD_AssemblyInterference")
                dialog = g.card("FoamCADAssemblyInterferenceCard")
                if dialog is not None:
                    g.click(dialog.findChild(g.QtWidgets.QPushButton, "FoamCADInterferenceCheck"), 500)
                    _idle()
                    table = dialog.findChild(g.QtWidgets.QTableWidget, "FoamCADInterferenceTable")
                    if table.rowCount():
                        table.selectRow(0)
                        g.pump(100)
                close_cards()
            if variant in ("full", "nocard"):
                step = "place"
                g.FoamGui.Selection.clearSelection()
                g.FoamGui.Selection.addSelection(doc.Name, "LZ")
                g.press_ribbon("FoamCAD_AssemblyPlace")
                g.pump(500)
                dock = g.dock("FoamCADAssemblyPlace")
                if dock is not None:
                    g.pump(400)
                    g.type_into(dock._foamcad_position["x"], "30")
                    g.wait(lambda: dock._foamcad_place.isEnabled(), 90.0)  # BUG-2583: the preview lane answers later
                    if dock._foamcad_place.isEnabled():
                        g.click(dock._foamcad_place, 500)
            step = "closeDocument"
            FoamApp.closeDocument(doc.Name)
            _log("round %d: document closed" % index)
            step = "close_cards"
            close_cards()
            _log("round %d: ok" % index)
            print("[PASS] round %d (%s) closed the document and the cards without error" % (index, variant))
        except BaseException as exc:  # noqa: BLE001
            failures += 1
            _log("round %d FAILED at %s: %s: %s" % (index, step, type(exc).__name__, exc))
            print("[FAIL] round %d at %s: %s: %s" % (index, step, type(exc).__name__, exc))
            _log(traceback.format_exc())
            for name in list(FoamApp.listDocuments()):
                if name.startswith("H8Loop"):
                    try:
                        FoamApp.closeDocument(name)
                    except BaseException:  # noqa: BLE001
                        pass
            if "unknown opcode" in str(exc):
                break
    _log("loop end failures=%d" % failures)
    print("H8 LOOP: %d round(s), %d failure(s)" % (rounds, failures))
    return 1 if failures else 0


if __name__ in ("__main__", "w4_h8_asm_loop_gui_check"):
    sys.exit(main())
