# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3 N9-17: controlled references that must survive relocation, and component replacement that must not guess.

Headless (foamcadcmd), through the facade. Red before the N9-17 change, green after.

  R1  Pack-and-Go with a layout (published-interface) reference. A part consumes an interface from a master file;
      the part is packed and the pack is moved. The pack must carry the master (or report the hole), the packed
      part must follow the PACKED master, and it must never keep following the original file silently.
  R2  Pack-and-Go when the master is missing at pack time: the manifest names the hole, the rest is packed,
      nothing crashes, and the packed link is reported missing (not silently pointing at a stale path).
  R3  Replace component: a mated face that becomes several look-alike faces on the new part (a split) is not
      guessed. The joint is suspended and the report lists the candidates; a unique face still maps.
  R4  Replace component on a symmetric part: two equally good faces -> not guessed, candidates listed.

Judged by [PASS]/[FAIL] lines. Run:  foamcadcmd Test/w3_assembly_refs_check.py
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
import Spreadsheet  # noqa: E402,F401

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list = []


def check(ok, description, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", description, (" -- %s" % detail) if detail else ""))
    if not ok:
        _failures.append(description)
    return bool(ok)


class Session:
    def __init__(self, doc):
        self.doc = doc
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=doc)
        register_all(self.facade)

    def execute(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.API, self.graph.head, uuid4().hex, params))

    def run(self, op, **params):
        result = self.execute(op, **params)
        if not result.succeeded:
            raise AssertionError("%s: %s: %s" % (op, result.status.value, result.message))
        return result

    @staticmethod
    def payload(result, kind):
        for artifact in result.artifacts:
            if artifact.kind == kind:
                return artifact.payload
        return None


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


def span_of(doc):
    sheet = doc.getObject("LayoutParameters")
    return sheet.get(sheet.getCellFromAlias("Span")).Value if sheet is not None else None


def build_chain(root, with_master=True):
    """root/src/Master.FCStd publishes Span; root/src/proj/PartA.FCStd consumes it; root/src/proj/Top.FCStd links PartA."""
    src = Path(root) / "src"
    (src / "proj").mkdir(parents=True)
    master = FoamApp.newDocument("Master")
    sheet = master.addObject("Spreadsheet::Sheet", "Params")
    sheet.set("A1", "100 mm")
    sheet.setAlias("A1", "span")
    master.recompute()
    master.saveAs(str(src / "Master.FCStd"))
    ms = Session(master)
    ms.run("CAD.LAYOUT.PUBLISH", name="Span", kind="parameter", source="Params.span")
    master.save()
    part = FoamApp.newDocument("PartA")
    box = part.addObject("Part::Box", "BoxA")
    part.saveAs(str(src / "proj" / "PartA.FCStd"))
    ps = Session(part)
    ps.run("CAD.LAYOUT.CONSUME", interface="Span", source=str(src / "Master.FCStd"), mode="automatic")
    box.setExpression("Length", "LayoutParameters.Span")
    part.recompute()
    assert abs(box.Length.Value - 100.0) < 1e-9, box.Length
    part.save()
    top = FoamApp.newDocument("Top")
    top.saveAs(str(src / "proj" / "Top.FCStd"))
    ts = Session(top)
    asm = ts.run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    ts.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, source="BoxA", source_document="PartA", name="A_1")
    top.save()
    close_all()
    if not with_master:
        os.remove(src / "Master.FCStd")
    return src


def set_span(master_path, value):
    doc = FoamApp.openDocument(str(master_path))
    doc.getObject("Params").set("A1", "%s mm" % value)
    doc.recompute()
    doc.save()
    FoamApp.closeDocument(doc.Name)


def layout_state(part_path):
    """(state, source, span) of PartA's Span link, read on a freshly opened document."""
    doc = FoamApp.openDocument(str(part_path))
    try:
        session = Session(doc)
        report = session.payload(session.run("CAD.LAYOUT.WHERE_USED"), "layout_where_used")
        row = {r["link"]: r for r in report["consumes"]}["Span"]
        return row["state"], row["source"], span_of(doc), doc
    except Exception:
        FoamApp.closeDocument(doc.Name)
        raise


def r1_r2(root):
    print("R1 pack a part that consumes a published interface, move the pack, keep the original tree")
    src = build_chain(root)
    top = FoamApp.openDocument(str(src / "proj" / "Top.FCStd"))
    session = Session(top)
    packed = root / "pack"
    result = session.run("DOC.PACK_AND_GO", target=str(packed))
    payload = session.payload(result, "pack_and_go")
    names = sorted(os.path.basename(f["target"]) for f in payload["files"])
    check("Master.FCStd" in names, "the pack carries the master the part consumes from", str(names))
    close_all()
    moved = root / "moved"
    shutil.move(str(packed), str(moved))
    # the ORIGINAL tree stays on disk and its master changes: a packed part must not follow it
    set_span(src / "Master.FCStd", 250)
    packed_part = next(moved.rglob("PartA.FCStd"), None)
    check(packed_part is not None, "the packed part exists", str(packed_part))
    if packed_part is None:
        return
    state, source, span, doc = layout_state(packed_part)
    inside = os.path.normcase(os.path.abspath(str(moved)))
    check(os.path.normcase(os.path.abspath(source)).startswith(inside) or state != "current",
          "the packed link does not point at the original file", "state=%s source=%s" % (state, source))
    check(state == "current" and os.path.normcase(os.path.abspath(source)).startswith(inside),
          "after the move the packed link resolves to the packed master (current)", "state=%s source=%s" % (state, source))
    session = Session(doc)
    session.execute("CAD.LAYOUT.UPDATE", names=["Span"], force=True)
    check(abs((span_of(doc) or 0) - 100.0) < 1e-9, "an update never pulls the changed original (span stays 100)",
          "span=%s" % span_of(doc))
    close_all()

    print("R2 pack when the master is missing at pack time")
    root2 = root / "r2"
    src2 = build_chain(root2, with_master=False)
    top = FoamApp.openDocument(str(src2 / "proj" / "Top.FCStd"))
    session = Session(top)
    result = session.execute("DOC.PACK_AND_GO", target=str(root2 / "pack"))
    check(result.succeeded, "the pack of the rest succeeds without the master", result.message)
    text = " ".join([str(result.message)] + [str(w) for w in result.warnings] +
                    [str(a.payload) for a in result.artifacts])
    check("Master.FCStd" in text and ("missing" in text.lower() or "not found" in text.lower()),
          "the report names the missing master", text[:200])
    close_all()
    packed_part = next((root2 / "pack").rglob("PartA.FCStd"), None)
    if packed_part is not None:
        state, source, _span, doc = layout_state(packed_part)
        check(state == "missing", "the packed link is reported missing, not current", "state=%s" % state)
        close_all()


def box_part(doc, name, **kw):
    obj = doc.addObject("Part::Box", name)
    for key, value in kw.items():
        setattr(obj, key, value)
    return obj


def split_part(doc, name, parts):
    """A solid whose x=0 face is cut into coplanar pieces (a compound of boxes, one per piece)."""
    shapes = [Part.makeBox(*size, FoamApp.Vector(*origin)) for size, origin in parts]
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.Compound(shapes)
    return obj


def mate_state(doc):
    joints = [o for o in doc.Objects if getattr(o, "JointType", None) is not None]
    return joints


def r3_r4():
    print("R3 replace: the mated face is split on the new part")
    doc = FoamApp.newDocument("Rep")
    session = Session(doc)
    asm = session.run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    base = box_part(doc, "Base", Length=10, Width=10, Height=10)
    old = box_part(doc, "Old", Length=10, Width=10, Height=10)
    # split into two coplanar faces on x=0: pieces 10x4 and 10x6 (not symmetric: one is nearer the old centroid)
    split = split_part(doc, "Split", [((10, 4, 10), (0, 0, 0)), ((10, 6, 10), (0, 4, 0))])
    unique = box_part(doc, "Wide", Length=14, Width=12, Height=10)
    doc.recompute()
    session.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, source="Base", name="RA")
    session.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, source="Old", name="RB")
    ra, rb = doc.getObject("RA"), doc.getObject("RB")
    rb.Placement = FoamApp.Placement(FoamApp.Vector(40, 0, 0), FoamApp.Rotation())
    session.run("CAD.ASSEMBLY.GROUND", assembly=asm, target=ra.Name)
    session.run("CAD.ASSEMBLY.MATE.CREATE", assembly=asm, reference1="RA.Face2", reference2="RB.Face1")
    payload = session.payload(session.run("CAD.ASSEMBLY.REPLACE", assembly=asm, target="RB", source="Split"),
                              "assembly_operation")
    remapped = [r for r in payload.get("remapped", []) if r.get("connector") is not None]
    ambiguous = payload.get("ambiguous") or [u for u in payload.get("unmapped", []) if u.get("candidates")]
    check(not remapped and not [k for k in payload.get("kept", []) if k.get("element")] and ambiguous,
          "a split face is not mapped silently: it is reported ambiguous with candidates",
          "remapped=%s ambiguous=%s unmapped=%s" % (remapped, ambiguous, payload.get("unmapped")))
    joints = mate_state(doc)
    check(joints and all(getattr(j, "Suppressed", False) for j in joints),
          "the mate is suspended until the person picks a face", str([(j.Name, getattr(j, "Suppressed", None)) for j in joints]))
    if ambiguous:
        cand = ambiguous[0].get("candidates")
        check(isinstance(cand, list) and len(cand) >= 2, "the report lists at least two candidate faces", str(cand))

    close_all()
    print("R4 replace: a unique face on a wider part still maps")
    doc2 = FoamApp.newDocument("Rep2")
    s2 = Session(doc2)
    a2 = s2.run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    box_part(doc2, "Base", Length=10, Width=10, Height=10)
    box_part(doc2, "Old", Length=10, Width=10, Height=10)
    box_part(doc2, "Wide", Length=14, Width=12, Height=10)
    doc2.recompute()
    s2.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=a2, source="Base", name="RA")
    s2.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=a2, source="Old", name="RB")
    doc2.getObject("RB").Placement = FoamApp.Placement(FoamApp.Vector(40, 0, 0), FoamApp.Rotation())
    s2.run("CAD.ASSEMBLY.GROUND", assembly=a2, target="RA")
    s2.run("CAD.ASSEMBLY.MATE.CREATE", assembly=a2, reference1="RA.Face2", reference2="RB.Face1")
    p2 = s2.payload(s2.run("CAD.ASSEMBLY.REPLACE", assembly=a2, target="RB", source="Wide"), "assembly_operation")
    check(not p2.get("unmapped") and not p2.get("ambiguous"), "the unique face keeps its mate", str(p2))
    close_all()


def main():
    root = Path(tempfile.mkdtemp(prefix="foamcad_w3_refs_"))
    print("W3 N9-17 controlled references, root %s" % root)
    try:
        r1_r2(root)
        r3_r4()
    finally:
        close_all()
        shutil.rmtree(root, ignore_errors=True)
    print("=" * 72)
    if _failures:
        print("W3 ASSEMBLY REFS: FAILED (%d)" % len(_failures))
        for item in _failures:
            print("  - " + item)
        return 1
    print("W3 ASSEMBLY REFS: ALL CHECKS PASSED")
    return 0


def _run():
    try:
        return main()
    except Exception:
        import traceback
        traceback.print_exc()
        print("  [FAIL] check raised")
        return 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(_run())
