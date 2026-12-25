# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4909, in the window: the interference card on two plates whose solid common the kernel gives as empty.

The row says they interfere, with no volume; a click on it says why no red volume is shown. A pair nobody could
compare (a report handed to the card) reads "comparison failed", never "clear", and the summary counts it.
Run: python Distribution/gui_evidence.py --script Test/bug4909_empty_common_gui_check.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_live  # noqa: E402
import p24_live as L  # noqa: E402
from PySide6 import QtWidgets  # noqa: E402

NAME = "bug4909_empty_common_gui_check"
CARD, TABLE, SUMMARY = "FoamCADAssemblyInterferenceCard", "FoamCADInterferenceTable", "FoamCADInterferenceSummary"


def plate(n, z, turn, tilt=0.0):
    """A plate with n x n holes."""
    def make(Part, V):
        shape, pitch = Part.makeBox(200, 200, 10), 200.0 / n
        shape = shape.cut(Part.makeCompound([Part.makeCylinder(pitch * .3, 12, V((i + .5) * pitch, (j + .5) * pitch, -1))
                                             for i in range(n) for j in range(n)]))
        shape.rotate(V(100, 100, 5), V(tilt, 1.5 * tilt, 1), turn)
        shape.translate(V(0, 0, z))
        return shape.Solids[0]
    return make


def find(name):
    for top in _qt_live.top_level_widgets():
        for widget in [top] + top.findChildren(QtWidgets.QWidget, name):
            if widget.objectName() == name and widget.isVisible():
                return widget
    return None


def wait_for(read, seconds, step=0.1):
    end = time.time() + seconds
    while True:
        value = read()
        if value or time.time() > end:
            return value
        time.sleep(step)


def read():
    table = find(TABLE)
    return ([[table.item(r, c).text() for c in range(4)] for r in range(table.rowCount())] if table else [],
            find(SUMMARY).text() if find(SUMMARY) else "")


def click_row(live, row):
    def centre():
        table = find(TABLE)
        table.scrollToItem(table.item(row, 0))
        view = table.viewport()
        point = view.mapTo(table, table.visualItemRect(table.item(row, 0)).center())
        return [point.x(), point.y()]
    live.ptr(action="click", widget=TABLE, point=L.on_gui(centre), wait_ms=500)


def scenario(live, lane):
    live.feature("PlateA", plate(14, 0, 0))
    live.feature("PlateB", plate(14, 6, 3, tilt=0.02))
    live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
    asm = live.gui(lambda d: d.findObjects("Assembly::AssemblyObject")[0].Name)
    for part in ("PlateA", "PlateB"):
        ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source=part, name="L" + part,
                            position=[live.mm(0), live.mm(0), live.mm(6 if part == "PlateB" else 0)])
        lane.check(ok, "inserted " + part, reply)
    live.esc_to_idle()
    live.select(asm)
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_AssemblyInterference")
    if not lane.check(wait_for(lambda: L.on_gui(lambda: find(CARD) is not None), 10), "the card opens"):
        return
    live.ptr(action="click", widget=CARD, item="Check", wait_ms=1500)
    wait_for(lambda: L.on_gui(read, timeout=120)[0], 180, 1.0)
    rows, text = L.on_gui(read, timeout=120)
    lane.check(len(rows) == 1 and rows[0][1] == "INTERFERES", "plates 4 mm deep in each other: INTERFERES", (rows, text))
    lane.check(text.startswith("1 interference(s)"), "the summary counts them", text)
    live.shot("row")
    click_row(live, 0)
    said = wait_for(lambda: "Checking" not in L.on_gui(read)[1] and L.on_gui(read)[1] != text, 90, 0.5)
    after = L.on_gui(read)[1]
    lane.check(said and ("could not be measured" in after if not rows[0][2] else after.startswith("Red:")),
               "a click on the row shows the volume or says that it is not known", after)
    live.ptr(action="click", widget=CARD, item="Close", wait_ms=800)
    lane.check(L.on_gui(lambda: find(CARD) is None), "Close closes the card")

    def failed_report(doc):
        from Gui import commands_assembly_mates as mates
        row = {"left": "LPlateA", "right": "LPlateB", "interferes": None, "common_volume_mm3": None,
               "contact_only": False, "below_threshold": False, "penetration_mm": None,
               "comparison_failed": "the kernel gave up"}
        report = {"pairs": [row], "interference_count": 0, "contact_count": 0, "failed_count": 1, "parts": 2,
                  "pairs_bbox_candidates": 1, "pairs_total": 1, "pairs_skipped_by_bbox": 0, "elapsed_ms": 1.0,
                  "misaligned_holes": 0}
        mates.interference_card(doc.getObject(asm), [], lambda _params, shown: shown(report))
    live.gui(failed_report)
    live.ptr(action="click", widget=CARD, item="Check", wait_ms=800)
    rows, text = L.on_gui(read)
    lane.check(rows == [["LPlateA / LPlateB", "comparison failed", "", "the kernel gave up"]],
               "a pair nobody could compare: comparison failed, with the reason", rows)
    lane.check("The comparison failed for 1 pair(s)." in text, "the summary says so", text)
    live.shot("failed")
    live.ptr(action="click", widget=CARD, item="Close", wait_ms=500)
    lane.check((live.undo() or 0) == undo0, "nothing entered the document", (undo0, live.undo()))
    live.esc_to_idle()


L.run(scenario, NAME, timeout=600)
