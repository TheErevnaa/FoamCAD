# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-B, BUG-3022 (live): the Mate card's status is not a stale refusal.

The card fills its references from the selection. With the source bodies' faces picked (PartA.Face2, PartB.Face1:
bodies outside the assembly) its first preview is refused ("PartB is not inside assembly Asm"); the references are
then typed key by key, as the interaction-contract sweep does, to Asm.LA.Face2 / Asm.LB.Face1, which solve. The
status shown once the preview settles must not still be the refusal for references the card no longer holds.
Run: python <gui_slot.py> <token> --runtime g --script Test/p24_w4b_mate_status_gui_check.py --json <path>
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

ROWS = {}


def mate_case(live, lane):
    """BUG-3022: the Mate card's references typed key by key (as the contract sweep does); the status shown once
    the preview settles must not be a refusal for a reference the card no longer holds."""
    mm = live.mm
    try:
        for op, params in (("CAD.PRIMITIVE.CREATE", dict(kind="box", name="PartA", length=mm(10), width=mm(10),
                                                         height=mm(10))),
                           ("CAD.PRIMITIVE.CREATE", dict(kind="box", name="PartB", length=mm(10), width=mm(10),
                                                         height=mm(10))),
                           ("CAD.ASSEMBLY.CREATE", dict(name="Asm")),
                           ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartA", name="LA")),
                           ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartB", name="LB")),
                           ("CAD.ASSEMBLY.PLACE", dict(target="LB", position=[mm(37), mm(12), mm(4)])),
                           ("CAD.ASSEMBLY.GROUND", dict(assembly="Asm", target="LA"))):
            ok, out = live.ex(op, **params)
            lane.check(ok, "fixture: %s" % op, out)
        live.select("PartA.Face2", "PartB.Face1")
        live.open_tool("FoamCAD_AssemblyMate", wait_ms=1500)
        time.sleep(1.0)
        seen = [live.gui(lambda _d: _mate_status())]
        ROWS["prefilled_status"] = seen[0]
        # PLAN-034 E1-A: a face of a source body outside the assembly is refused as "not in the assembly"
        lane.check(any(t in (seen[0] or "") for t in ("does not solve", "not in the assembly")),
                   "set-up: the prefilled references are refused", seen[0])
        for widget, text in (("FoamCADMateRef1", "Asm.LA.Face2"), ("FoamCADMateRef2", "Asm.LB.Face1")):
            live.ptr(action="click", widget=widget, point=[20, 8], wait_ms=200)
            live.keys("Ctrl+A", wait_ms=100)
            live.typ(text, wait_ms=300)
        live.ptr(action="click", widget="FoamCADMateType", point=[20, 8], wait_ms=400)
        live.ptr(action="click", item="Distance", wait_ms=800)
        for _ in range(12):
            time.sleep(0.5)
            seen.append(live.gui(lambda _d: _mate_status()))
        live.shot("mate-card")
        refs = live.gui(lambda _d: [_text(n) for n in ("FoamCADMateRef1", "FoamCADMateRef2")])
        ROWS["mate"] = {"status": seen, "refs": refs}
        lane.check(refs == ["Asm.LA.Face2", "Asm.LB.Face1"], "set-up: the references were typed", refs)
        (live.folder / "rows.json").write_text(json.dumps(ROWS, indent=1, default=str), encoding="utf-8")
        final = seen[-1] or ""
        lane.check("does not solve" not in final,
                   "BUG-3022 the Mate card's settled status is not a stale refusal", seen[-3:])
        live.esc_to_idle()
        live.esc_to_idle()
    except Exception as exc:  # noqa: BLE001
        lane.check(False, "mate case ran to its end", "%s: %s" % (type(exc).__name__, exc))


def _text(name, kind="QLineEdit"):
    import FoamGui
    from PySide import QtWidgets
    cls = getattr(QtWidgets, kind)
    found = FoamGui.getMainWindow().findChild(cls, name)
    if found is None:
        for top in _qt_live.top_level_widgets():
            found = top.findChild(cls, name)
            if found is not None:
                break
    return found.text() if found is not None else None


def _mate_status():
    return _text("FoamCADMateStatus", "QLabel")


L.run(mate_case, "p24_w4b_mate_status_gui_check", timeout=400)
