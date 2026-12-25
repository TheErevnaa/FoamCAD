# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-19 / A3-20: typed points and default snaps in the Drafting tools (live GUI).

    python Distribution/gui_evidence.py --script Test/draft_coords_gui_check.py --json <out>

A3-19: with Draft_Wire running, typing `0,0` Enter, `@10,0` Enter, `@10<90` Enter in the focused point field
makes a wire through (0,0) (10,0) (10,10) on the top working plane; a malformed entry is refused with a reason
and adds no point. Whether the patch was installed by the product (not by this check) is recorded and checked.
A3-20: the profile's Draft snapModes is the r14 seed and the snapper's active snaps include Endpoint and Midpoint.
"""

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets
from job_wait import wait_idle

_failures = []


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if not condition:
        _failures.append(text)
    return condition


def wait(ms=250):
    QtTest.QTest.qWait(ms)


def field(toolbar):
    focus = toolbar.baseWidget.focusWidget() if getattr(toolbar, "baseWidget", None) else None
    if focus in (getattr(toolbar, "xValue", None), getattr(toolbar, "lengthValue", None)):
        return focus
    return toolbar.xValue


def type_point(toolbar, text):
    box = field(toolbar)
    box.setFocus()
    box.selectAll()
    QtTest.QTest.keyClicks(box, text)
    wait(100)
    QtTest.QTest.keyClick(box, QtCore.Qt.Key_Return)
    wait(400)


def main():
    record = {}
    doc = FoamApp.newDocument("A3DraftCoords")
    try:
        wait(2500)   # the ribbon imports DraftTools about a second after the first document (D-09)
        record["draft_loaded_by_ribbon"] = "Draft_Wire" in FoamGui.listCommands()
        if not record["draft_loaded_by_ribbon"]:
            import DraftTools  # noqa: F401
        import DraftGui  # noqa: F401 - the toolbar the Draft commands use
        import WorkingPlane
        from draftutils import params

        # A3-20
        record["snapModes"] = params.get_param("snapModes")
        check(record["snapModes"] == "101001110111000", "Draft snapModes is the r14 seed (%s)" % record["snapModes"])

        WorkingPlane.get_working_plane().set_to_top()
        FoamGui.runCommand("Draft_Wire", 0)
        wait(800)
        snaps = list(getattr(getattr(FoamGui, "Snapper", None), "active_snaps", []) or [])
        record["active_snaps"] = snaps
        check("Endpoint" in snaps and "Midpoint" in snaps, "the snapper has Endpoint and Midpoint on (%s)" % snaps)

        # A3-19
        toolbar = FoamGui.draftToolBar
        record["installed_by_product"] = bool(getattr(type(toolbar), "_foamcad_coordinate_entry", False))
        check(record["installed_by_product"], "the product installed typed points before Draft_Wire ran")
        if not record["installed_by_product"]:   # still exercise the entry, so the rest is evidence
            try:
                from Gui.commands_drafting import install_draft_helpers
                install_draft_helpers()
            except ImportError as exc:   # a build without A3-19
                check(False, "typed points exist in this build (%s)" % exc)
            FoamGui.Control.closeDialog()
            wait(300)
            try:
                toolbar.escape()
            except Exception:  # noqa: BLE001
                pass
            wait(300)
            FoamGui.runCommand("Draft_Wire", 0)
            wait(800)
        check(field(toolbar).property("foamcadCoordinateEntry") is True, "the point field takes whole points")
        before = {o.Name for o in doc.Objects}
        type_point(toolbar, "0,0")
        type_point(toolbar, "@10,0")
        nodes = len(getattr(toolbar.sourceCmd, "node", []) or [])
        type_point(toolbar, "@5")          # malformed (one number after @): refused, no point added
        type_point(toolbar, "@1<x")        # malformed angle: refused, no point added
        check(len(getattr(toolbar.sourceCmd, "node", []) or []) == nodes, "a malformed entry adds no point")
        type_point(toolbar, "@10<90")
        toolbar.finish()
        wait(300)      # Draft hands the finished wire on in a later turn, then DRAFT.DRAW runs on a worker
        wait_idle()
        wait(300)
        new = [o for o in doc.Objects if o.Name not in before]
        record["new"] = [(o.Name, [tuple(round(c, 6) for c in p) for p in getattr(o, "Points", [])]) for o in new]
        wires = [o for o in new if hasattr(o, "Points")]
        if check(len(wires) == 1, "one wire was made (%s)" % record["new"]):
            pts = [o.Placement.multVec(p) for o in wires for p in o.Points]
            want = [(0, 0, 0), (10, 0, 0), (10, 10, 0)]
            got = [(round(p.x, 6), round(p.y, 6), round(p.z, 6)) for p in pts]
            check(got == want, "the typed points are (0,0) @10,0 @10<90 -> %s" % got)
    finally:
        try:
            FoamGui.Control.closeDialog()
        except Exception:  # noqa: BLE001
            pass
        wait(300)
        FoamApp.closeDocument(doc.Name)
        wait(300)
    print("  record: %s" % record, flush=True)
    print("\n  %d checks failed" % len(_failures), flush=True)
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
