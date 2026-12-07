# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q06 subset (plan III.7, CR-07): a master layout driving two parts.

Declared subset: a master document publishes a datum plane (Mid), a set of
sketch curves (Outline) and a length parameter (Span). Part A and part B (two
other documents) consume them. The check proves, through the facade:

  * the consumed copies match the master (plane height, curve bounds, span);
  * after the master changes and every document is saved, closed and reopened,
    UPDATE moves the automatic links, leaves the manual one stale and the
    frozen one untouched, and an explicit (and for frozen: forced) update applies it;
  * a source moved away: the consumer keeps its last good geometry and is
    flagged; REPAIR locate finds it by document uid, repoint follows it;
  * an interface that is withdrawn: flagged missing; REPAIR break keeps independent geometry;
  * a consume that would close a reference cycle (direct, self, and through
    two documents) is refused with the chain named, the model unchanged;
  * WHERE_USED answers in both directions; one Undo reverts a consume.

Judged by [PASS]/[FAIL] lines; [KNOWN-GAP] lines are declared limits.
Run:  foamcadcmd Test/q06_layout_check.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402,F401
import Spreadsheet  # noqa: E402,F401

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
_failures: list[str] = []


def check(condition, description):
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def _facade(doc):
    facade = Facade(document=doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
    register_cad(facade)
    return facade


def run(facade, op, **params):
    return facade.execute(Command(op, Actor.USER, Source.GUI, facade.head, uuid4().hex, params))


def payload(result, kind):
    for artifact in result.artifacts:
        if artifact.kind == kind:
            return artifact.payload
    return None


def refused_with(result, *needles):
    text = " ".join([str(getattr(result, "message", "")), str(getattr(result, "error", "")),
                     " ".join(str(w) for w in getattr(result, "warnings", ()) or ())] +
                    [str(d) for d in getattr(result, "diagnostics", ()) or ()])
    return (not result.succeeded) and all(n.lower() in text.lower() for n in needles), text


def mm(v):
    return Quantity(float(v), "mm")


def rectangle(sketch, w, h):
    for i in range(sketch.GeometryCount - 1, -1, -1):
        sketch.delGeometry(i)
    pts = [(0, 0), (w, 0), (w, h), (0, h)]
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        sketch.addGeometry(Part.LineSegment(FoamApp.Vector(a[0], a[1], 0), FoamApp.Vector(b[0], b[1], 0)), False)


def build_master(path):
    doc = FoamApp.newDocument("Master")
    doc.UndoMode = 1
    facade = _facade(doc)
    r = run(facade, "CAD.DATUM.CREATE", kind="plane", plane="XY", position=[mm(0), mm(0), mm(50)], name="MidPlane")
    check(r.succeeded, f"master datum plane at z=50 ({r.status.value})")
    sketch = doc.addObject("Sketcher::SketchObject", "Profile")
    rectangle(sketch, 40, 20)
    sheet = doc.addObject("Spreadsheet::Sheet", "Params")
    sheet.set("A1", "100 mm")
    sheet.setAlias("A1", "span")
    doc.recompute()
    return doc, facade


def main() -> int:
    print("=" * 72)
    print("FoamCAD Q06 master layout driving two parts (CR-07)")
    print("=" * 72)
    work = Path(tempfile.mkdtemp(prefix="foamcad_q06_"))
    master_path = str(work / "Master.FCStd")

    print("\n[1] The master publishes three interfaces")
    master, mf = build_master(master_path)
    r = run(mf, "CAD.LAYOUT.PUBLISH", name="Mid", kind="datum_plane", source="MidPlane")
    check(r.succeeded and payload(r, "layout_publish")["interface"] == "Mid", f"Mid published ({r.status.value})")
    r = run(mf, "CAD.LAYOUT.PUBLISH", name="Outline", kind="curve_set", source="Profile")
    check(r.succeeded, f"Outline published ({r.status.value})")
    r = run(mf, "CAD.LAYOUT.PUBLISH", name="Span", kind="parameter", source="Params.span")
    check(r.succeeded, f"Span published ({r.status.value})")
    before = len(master.Objects)
    r = run(mf, "CAD.LAYOUT.PUBLISH", name="Bad", kind="datum_plane", source="Profile")
    ok, text = refused_with(r, "not a datum plane")
    check(ok and len(master.Objects) == before, f"a sketch cannot be published as a datum plane: {text[:90]}")
    r = run(mf, "CAD.LAYOUT.PUBLISH", name="Mid", kind="datum_plane", source="MidPlane")
    ok, text = refused_with(r, "already published")
    check(ok, f"republishing a name needs replace=true: {text[:80]}")
    r = run(mf, "CAD.LAYOUT.PUBLISH", name="Mid", kind="datum_plane", source="MidPlane", replace=True)
    check(r.succeeded, "replace=true repoints an existing interface")
    master.saveAs(master_path)

    print("\n[2] Two parts in two documents consume from the one master")
    docs = {}
    for label, links in (("A", (("Mid", "automatic"), ("Outline", "manual"), ("Span", "frozen"))),
                         ("B", (("Mid", "automatic"), ("Outline", "automatic")))):
        d = FoamApp.newDocument("Part" + label)
        d.UndoMode = 1
        f = _facade(d)
        d.saveAs(str(work / f"Part{label}.FCStd"))
        for interface, mode in links:
            r = run(f, "CAD.LAYOUT.CONSUME", interface=interface, source=master_path, mode=mode)
            check(r.succeeded, f"part {label} consumes {interface} ({mode}) ({r.status.value})")
        docs[label] = (d, f)
    da, fa = docs["A"]
    db, fb = docs["B"]
    check(abs(da.getObject("Mid").Placement.Base.z - 50.0) < 1e-9 and abs(db.getObject("Mid").Placement.Base.z - 50.0) < 1e-9,
          "both parts hold the plane at z=50")
    check(abs(da.getObject("Outline").Shape.BoundBox.XLength - 40.0) < 1e-6
          and abs(db.getObject("Outline").Shape.BoundBox.YLength - 20.0) < 1e-6, "both parts hold the 40 x 20 outline")
    sheet = da.getObject("LayoutParameters")
    check(sheet is not None and abs(sheet.get(sheet.getCellFromAlias("Span")).Value - 100.0) < 1e-9,
          "part A holds Span = 100 mm in LayoutParameters")
    box = da.addObject("Part::Box", "Block")
    box.setExpression("Length", "LayoutParameters.Span")
    da.recompute()
    check(abs(box.Length.Value - 100.0) < 1e-9, "a feature in part A follows the spreadsheet alias (Length = 100)")
    for d in (da, db):
        d.save()

    print("\n[3] One Undo reverts a consume")
    dz = FoamApp.newDocument("PartU")
    dz.UndoMode = 1
    fz = _facade(dz)
    dz.saveAs(str(work / "PartU.FCStd"))
    count = len(dz.Objects)
    r = run(fz, "CAD.LAYOUT.CONSUME", interface="Mid", source=master_path, name="UMid")
    check(r.succeeded and dz.getObject("UMid") is not None, "consume created UMid")
    dz.undo()
    check(dz.getObject("UMid") is None and len(dz.Objects) == count, f"undo removed it ({len(dz.Objects)} objects, was {count})")
    FoamApp.closeDocument(dz.Name)

    print("\n[4] The master changes; everything is saved, closed and reopened")
    master.getObject("MidPlane").Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 70), FoamApp.Rotation())
    rectangle(master.getObject("Profile"), 60, 30)
    sheet_m = master.getObject("Params")
    sheet_m.set("A1", "120 mm")
    master.recompute()
    master.save()
    for d in (da, db, master):
        FoamApp.closeDocument(d.Name)
    da = FoamApp.openDocument(str(work / "PartA.FCStd"))
    db = FoamApp.openDocument(str(work / "PartB.FCStd"))
    da.UndoMode = db.UndoMode = 1
    fa, fb = _facade(da), _facade(db)
    check(abs(da.getObject("Mid").Placement.Base.z - 50.0) < 1e-9, "reopened part A still holds the old plane (z=50)")

    r = run(fa, "CAD.LAYOUT.WHERE_USED")
    rows = {x["link"]: x for x in payload(r, "layout_where_used")["consumes"]}
    check(rows["Mid"]["state"] == "stale" and rows["Span"]["state"] == "frozen" and rows["Outline"]["state"] == "stale",
          f"where-used flags A before updating: { {k: v['state'] for k, v in rows.items()} }")

    from foamcad.cad import layout as layout_ops
    stale_a, stale_b = layout_ops.stale_links(da), layout_ops.stale_links(db)
    check(stale_a == ["Mid"] and stale_b == ["Mid", "Outline"],
          f"BUG-701: on open only the automatic links are stale (A {stale_a}, B {stale_b}); the GUI refreshes them")
    check(abs(da.getObject("Mid").Placement.Base.z - 50.0) < 1e-9, "BUG-701: the read-only open check changed nothing")
    r = run(fa, "CAD.LAYOUT.UPDATE")
    rep = {x["link"]: x for x in payload(r, "layout_update")["report"]}
    check(r.succeeded and rep["Mid"]["applied"] and abs(da.getObject("Mid").Placement.Base.z - 70.0) < 1e-9,
          "A: the automatic plane moved to z=70")
    check(not rep["Outline"]["applied"] and rep["Outline"]["state"] == "stale"
          and abs(da.getObject("Outline").Shape.BoundBox.XLength - 40.0) < 1e-6, "A: the manual outline is stale and unchanged")
    check(not rep["Span"]["applied"] and rep["Span"]["state"] == "frozen"
          and abs(da.getObject("Block").Length.Value - 100.0) < 1e-9, "A: the frozen span did not propagate (Length still 100)")
    r = run(fa, "CAD.LAYOUT.UPDATE", names=["Outline"])
    check(r.succeeded and abs(da.getObject("Outline").Shape.BoundBox.XLength - 60.0) < 1e-6,
          "A: naming the manual outline updates it (60 wide)")
    r = run(fa, "CAD.LAYOUT.UPDATE", names=["Span"])
    check(abs(da.getObject("Block").Length.Value - 100.0) < 1e-9, "A: naming a frozen link is still not enough")
    r = run(fa, "CAD.LAYOUT.UPDATE", names=["Span"], force=True)
    check(r.succeeded and abs(da.getObject("Block").Length.Value - 120.0) < 1e-9,
          "A: force=true updates the frozen span (Length 120, the feature followed)")
    r = run(fa, "CAD.LAYOUT.UPDATE_MODE", mode="automatic", names=["Span"])
    check(r.succeeded, "A: the span is unfrozen (automatic)")

    master = FoamApp.openDocument(master_path)  # live master for B (read as an open document)
    r = run(fb, "CAD.LAYOUT.UPDATE")
    rep = {x["link"]: x for x in payload(r, "layout_update")["report"]}
    check(r.succeeded and rep["Mid"]["applied"] and rep["Outline"]["applied"], "B: both automatic links updated")
    check(abs(db.getObject("Mid").Placement.Base.z - 70.0) < 1e-9
          and abs(db.getObject("Outline").Shape.BoundBox.YLength - 30.0) < 1e-6, "B: plane at z=70 and outline 60 x 30")
    r = run(fb, "CAD.LAYOUT.UPDATE")
    rep = payload(r, "layout_update")["report"]
    check(all(not x["applied"] and x["state"] == "current" for x in rep), "B: a second update changes nothing")

    print("\n[5] Where-used from the master")
    mf = _facade(master)
    r = run(mf, "CAD.LAYOUT.WHERE_USED", search=[str(work)])
    pub = {x["interface"]: x for x in payload(r, "layout_where_used")["publishes"]}
    users = {(os.path.basename(u["document"]), u["local"]) for u in pub["Mid"]["used_by"]}
    check(users == {("PartA.FCStd", "Mid"), ("PartB.FCStd", "Mid")}, f"Mid is used by {sorted(users)}")
    a_outline = next(u for u in pub["Outline"]["used_by"] if u["document"].endswith("PartA.FCStd"))
    check(a_outline["mode"] == "manual", "the report carries each consumer's mode")
    for d in (da, db):
        d.save()

    print("\n[6] Cycles are refused with the chain named, model unchanged")
    r = run(fa, "CAD.LAYOUT.PUBLISH", name="AOut", kind="datum_plane", source="Mid")
    check(r.succeeded, "part A publishes its consumed plane as AOut")
    da.save()
    count, links = len(master.Objects), master.getObject("MasterLayout").FoamCADLayoutInterfaces
    r = run(mf, "CAD.LAYOUT.CONSUME", interface="AOut", source=str(work / "PartA.FCStd"), name="FromA")
    ok, text = refused_with(r, "cycle", "PartA.FCStd", "Master.FCStd")
    check(ok, f"master consuming from A (A consumes the master) is a cycle: {text[:150]}")
    check(len(master.Objects) == count and master.getObject("FromA") is None
          and master.getObject("LayoutReferences") is None, "the refused consume left the master unchanged")
    r = run(mf, "CAD.LAYOUT.CONSUME", interface="Mid", source=master_path, name="Self")
    ok, text = refused_with(r, "cycle")
    check(ok, f"a document cannot consume from itself: {text[:100]}")
    dc = FoamApp.newDocument("PartC")
    dc.UndoMode = 1
    dc.saveAs(str(work / "PartC.FCStd"))
    fc = _facade(dc)
    r = run(fc, "CAD.LAYOUT.CONSUME", interface="AOut", source=str(work / "PartA.FCStd"))
    check(r.succeeded, "part C consumes AOut from A (fine: a chain, not a cycle)")
    r = run(fc, "CAD.LAYOUT.PUBLISH", name="COut", kind="datum_plane", source="AOut")
    check(r.succeeded, "part C publishes it again as COut")
    dc.save()
    r = run(mf, "CAD.LAYOUT.CONSUME", interface="COut", source=str(work / "PartC.FCStd"), name="FromC")
    ok, text = refused_with(r, "cycle", "PartC.FCStd", "PartA.FCStd", "Master.FCStd")
    check(ok, f"the indirect cycle Master -> C -> A -> Master is refused with all three named: {text[:170]}")
    check(master.getObject("FromC") is None, "nothing was created for the indirect cycle")
    r = run(fa, "CAD.LAYOUT.REPAIR", name="Mid", action="repoint", source=str(work / "PartC.FCStd"), interface="COut")
    ok, text = refused_with(r, "cycle")
    check(ok, f"re-pointing A's link at C (which depends on A) is a cycle too: {text[:100]}")
    FoamApp.closeDocument(dc.Name)

    print("\n[7] The source moves: last good geometry kept, flagged, located, re-pointed")
    for d in (master, da, db):
        FoamApp.closeDocument(d.Name)
    moved = work / "layouts"
    moved.mkdir()
    shutil.move(master_path, str(moved / "Master_renamed.FCStd"))
    db = FoamApp.openDocument(str(work / "PartB.FCStd"))
    db.UndoMode = 1
    fb = _facade(db)
    r = run(fb, "CAD.LAYOUT.UPDATE")
    rep = {x["link"]: x for x in payload(r, "layout_update")["report"]}
    check(r.succeeded and rep["Mid"]["state"] == "missing" and not rep["Mid"]["applied"], "B: Mid is flagged missing")
    check(any("not found" in w for w in r.warnings), f"B: the update warns: {r.warnings[:1]}")
    check(abs(db.getObject("Mid").Placement.Base.z - 70.0) < 1e-9, "B: the last good plane (z=70) is kept")
    r = run(fb, "CAD.LAYOUT.REPAIR", name="Mid", action="locate", search=[str(moved)])
    found = payload(r, "layout_repair")
    check(found["source_found"] is False and found["candidates"]
          and found["candidates"][0]["path"].endswith("Master_renamed.FCStd") and found["candidates"][0]["uid_match"],
          f"locate finds the moved file by document uid: {found['candidates'][:1]}")
    before = db.getObject("LayoutReferences").FoamCADLayoutLinks
    r = run(fb, "CAD.LAYOUT.REPAIR", name="Mid", action="locate", search=[str(moved)])
    check(db.getObject("LayoutReferences").FoamCADLayoutLinks == before, "locate changes nothing")
    r = run(fb, "CAD.LAYOUT.REPAIR", name="Mid", action="repoint", interface="Span", source=str(moved / "Master_renamed.FCStd"))
    ok, text = refused_with(r, "parameter")
    check(ok, f"re-pointing a plane at a parameter interface is refused: {text[:90]}")
    r = run(fb, "CAD.LAYOUT.REPAIR", name="Mid", action="repoint", source=str(moved / "Master_renamed.FCStd"))
    check(r.succeeded and payload(r, "layout_repair")["state"] == "current", f"repoint follows the renamed master ({r.status.value})")
    r = run(fb, "CAD.LAYOUT.REPAIR", name="Outline", action="repoint")
    ok, text = refused_with(r, "pass source")
    check(ok, f"repoint with no source and no uid candidate in reach is refused with advice: {text[:90]}")
    r = run(fb, "CAD.LAYOUT.REPAIR", name="Outline", action="repoint", search=[str(moved)])
    check(r.succeeded and payload(r, "layout_repair")["source"].endswith("Master_renamed.FCStd"),
          "repoint picks the single document-uid match from the search folder")

    print("\n[8] An interface is withdrawn: flagged missing; break keeps independent geometry")
    master = FoamApp.openDocument(str(moved / "Master_renamed.FCStd"))
    mf = _facade(master)
    r = run(mf, "CAD.LAYOUT.UNPUBLISH", name="Outline")
    check(r.succeeded, "master withdraws Outline")
    master.save()
    r = run(fb, "CAD.LAYOUT.UPDATE")
    rep = {x["link"]: x for x in payload(r, "layout_update")["report"]}
    check(rep["Outline"]["state"] == "missing" and "no longer publishes" in rep["Outline"]["note"],
          f"B: Outline flagged missing: {rep['Outline']['note'][:80]}")
    r = run(fb, "CAD.LAYOUT.REPAIR", name="Outline", action="break")
    links = db.getObject("LayoutReferences").FoamCADLayoutLinks
    check(r.succeeded and db.getObject("Outline") is not None and '"Outline"' not in links.replace('"interface": "Outline"', ""),
          "break: the Outline geometry stays, the link is gone")
    r = run(fb, "CAD.LAYOUT.UPDATE")
    rep = {x["link"] for x in payload(r, "layout_update")["report"]}
    check(rep == {"Mid"}, f"after break the update only knows {sorted(rep)}")
    b_group = [o.Name for o in db.getObject("LayoutReferences").Group]
    check("Outline" not in b_group and "Mid" in b_group, f"the layout group lists only linked objects: {b_group}")

    print("\n[9] Save and reopen keeps the links")
    db.save()
    FoamApp.closeDocument(db.Name)
    db = FoamApp.openDocument(str(work / "PartB.FCStd"))
    fb = _facade(db)
    r = run(fb, "CAD.LAYOUT.WHERE_USED")
    rows = payload(r, "layout_where_used")["consumes"]
    check([x["link"] for x in rows] == ["Mid"] and rows[0]["state"] == "current", f"B reopened: {[(x['link'], x['state']) for x in rows]}")

    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)

    print("\n[KNOWN-GAP] AS-10 associative in-context editing is not provided: a consumer holds independent geometry refreshed on demand.")
    print("[LIMIT] Automatic links refresh on file open in the GUI (Gui/commands_layout.refresh_opened, shown by "
          "q06_layout_gui_check); a headless session has no open event and calls CAD.LAYOUT.UPDATE.")
    print("[KNOWN-GAP] Where-used scans open documents, the document's own folder and the given search folders only.")
    print("[KNOWN-GAP] A consumed value is a snapshot: sketches or features built on a consumed datum re-solve at update, with no solve-order guarantee across documents.")
    print("\n" + "=" * 72)
    print("RESULT: " + ("PASS" if not _failures else f"FAIL ({len(_failures)}): {_failures}"))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
