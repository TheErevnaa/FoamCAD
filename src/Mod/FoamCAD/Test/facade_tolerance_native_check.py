"""Headless native check for BUG-068, BUG-076 and BUG-058 (facade / CAD).

Run with build/release/bin/FoamCADCmd.exe on this file. Every check goes
through Facade.execute on a real document:

- BUG-068: CAD.ASSEMBLY.EXPLODE takes a bare factor=1.0; a bare fillet radius
  is still refused (Contract A.3) and the message names the 'ratio' form.
- BUG-076: with a root folder "Bodywork", assigning assembly links to
  "Bodywork" files them in a folder inside the assembly; a second assign finds
  it again, a path and an object name address one folder, a bare ambiguous
  label lists both candidates, and the requested name survives save/reopen.
- BUG-058: a COMMON whose result holds a sub-tolerance solid comes back without
  it (parametrically: still filtered after an operand edit), with evidence; a
  clean COMMON is untouched; CAD.INTERFERENCE reports a 0.001 mm overlap as
  contact under the default threshold and as interference with min_volume.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def session(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    counter = [0]

    def run(operation, **params):
        counter[0] += 1
        return facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API,
            expected_revision=graph.head,
            idempotency_key=f"tol-{doc.Name}-{counter[0]}", params=params))

    return run


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def mm(v):
    return Quantity(float(v), "mm")


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def bug068_076(path):
    doc = FoamApp.newDocument("Tol068076")
    reopened = None
    try:
        run = session(doc)
        for name in ("Base", "Arm"):
            run("CAD.PRIMITIVE.CREATE", kind="box", name=name,
                length=mm(20), width=mm(10), height=mm(5))
        asm = doc.getObject(run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier)
        links = [doc.getObject(c.identifier) for c in run(
            "CAD.ASSEMBLY.INSERT", assembly=asm.Name,
            sources=[{"object": "Base", "name": "L_Base"}, {"object": "Arm", "name": "L_Arm"}]).created]
        run("CAD.ASSEMBLY.PLACE", target=links[1].Name, position=[mm(30), mm(0), mm(0)])

        # --- BUG-068 -----------------------------------------------------------
        bare = run("CAD.ASSEMBLY.EXPLODE", assembly=asm.Name, name="Exploded", factor=1.0)
        check("BUG-068: EXPLODE factor=1.0 (bare float) succeeds: %s" % bare.message, bare.succeeded)
        ratio = run("CAD.ASSEMBLY.EXPLODE", assembly=asm.Name, name="Exploded2",
                    factor=Quantity(1.0, "ratio"))
        check("BUG-068: EXPLODE factor=Quantity(1.0, 'ratio') still succeeds", ratio.succeeded)
        fillet = run("CAD.FILLET", base="Base", radius=1.0)
        check("BUG-068: bare fillet radius=1.0 still refused, message names 'ratio': %s"
              % fillet.message,
              not fillet.succeeded and "Contract A.3" in fillet.message and "'ratio'" in fillet.message)

        # --- BUG-076 -----------------------------------------------------------
        root = doc.getObject(run("CAD.GROUP.ASSIGN", group="Bodywork", objects=["Base"]).created[0].identifier)
        check("BUG-076 fixture: root folder Bodywork holds Base",
              root.Label == "Bodywork" and root.getParentGeoFeatureGroup() is None)
        first = run("CAD.GROUP.ASSIGN", group="Bodywork", objects=[links[0].Name])
        check("BUG-076: assigning an assembly link to 'Bodywork' succeeds: %s" % first.message,
              first.succeeded)
        local = doc.getObject(first.created[0].identifier) if first.created else None
        check("BUG-076: it made a folder inside the assembly, not the root one (%s, %s)"
              % (getattr(local, "Name", None), getattr(local, "Label", None)),
              local is not None and local is not root and local.getParentGeoFeatureGroup() is asm
              and links[0] in local.Group and root.Group == [doc.getObject("Base")])
        check("BUG-076: the local folder keeps the requested name (FoamCADFolderName)",
              local is not None and getattr(local, "FoamCADFolderName", "") == "Bodywork")
        payload = artifact(first, "assembly_operation") or {}
        check("BUG-076: evidence carries the folder path (%s)" % payload.get("path"),
              payload.get("path") == "Asm/%s" % getattr(local, "Label", ""))
        second = run("CAD.GROUP.ASSIGN", group="Bodywork", objects=[links[1].Name])
        check("BUG-076: a second assign from the assembly reuses that folder",
              second.succeeded and second.created == [] and links[1] in local.Group)
        moved = run("CAD.GROUP.ASSIGN", group="Bodywork", objects=["Arm"])
        check("BUG-076: a root body assigned to 'Bodywork' goes to the root folder",
              moved.succeeded and doc.getObject("Arm") in root.Group)
        by_path = run("CAD.GROUP.ASSIGN", group="Asm/Bodywork", objects=[links[0].Name])
        by_name = run("CAD.GROUP.ASSIGN", group=root.Name, objects=["Base"])
        check("BUG-076: a path and an object name address one folder each",
              by_path.succeeded and by_path.created == [] and by_name.succeeded
              and by_name.created == [])
        ambiguous = run("CAD.GROUP.ASSIGN", group="Bodywork", label="Renamed")
        check("BUG-076: an ambiguous bare label is refused listing both candidates: %s"
              % ambiguous.message,
              not ambiguous.succeeded and "ambiguous" in ambiguous.message
              and root.Name in ambiguous.message and local.Name in ambiguous.message)

        local_name, link_name = local.Name, links[0].Name
        doc.saveAs(path)
        name = doc.Name
        FoamApp.closeDocument(name)
        doc = None
        reopened = FoamApp.openDocument(path)
        again = reopened.getObject(local_name)
        run2 = session(reopened)
        link3 = reopened.getObject(link_name)
        after = run2("CAD.GROUP.ASSIGN", group="Bodywork", objects=[link3.Name])
        check("BUG-076: after save/reopen the assembly folder is still found by its name",
              again is not None and after.succeeded and after.created == [])
    finally:
        for document in (doc, reopened):
            if document is not None:
                FoamApp.closeDocument(document.Name)


def bug058():
    doc = FoamApp.newDocument("Tol058")
    doc.UndoMode = 1
    try:
        run = session(doc)
        tiny = Part.makeBox(0.006, 0.006, 0.006, FoamApp.Vector(20, 0, 0))
        feature(doc, "Dirty", Part.makeCompound([Part.makeBox(10, 10, 10), tiny]))
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Keep", length=mm(30), width=mm(12),
            height=mm(12), position=[mm(-1), mm(-1), mm(-1)])
        result = run("CAD.BOOLEAN.COMMON", base="Dirty", tool="Keep", name="Trim")
        check("BUG-058: COMMON with a sliver operand succeeds: %s" % result.message, result.succeeded)
        trim = doc.getObject("Trim")
        raw = doc.getObject("Trim_Raw")
        evidence = artifact(result, "boolean_cleanup") or {}
        print("  boolean_cleanup:", evidence, flush=True)
        check("BUG-058: the raw boolean holds 2 solids, the named result 1",
              raw is not None and len(raw.Shape.Solids) == 2 and trim is not None
              and len(trim.Shape.Solids) == 1 and abs(trim.Shape.Volume - 1000.0) < 1e-6)
        check("BUG-058: evidence reports the removed sliver and the cut-off",
              evidence.get("removed") is True and evidence.get("slivers") == 1
              and evidence.get("raw") == "Trim_Raw" and evidence.get("cutoff_volume_mm3", 0) > 0)
        check("BUG-058: the result is reported first in created",
              result.created and result.created[0].identifier == "Trim")
        keep = doc.getObject("Keep")
        keep.Length = 35
        doc.recompute()
        check("BUG-058: after an operand edit the result is still filtered (parametric)",
              len(raw.Shape.Solids) == 2 and len(trim.Shape.Solids) == 1
              and "Invalid" not in trim.State)

        feature(doc, "A", Part.makeBox(10, 10, 10))
        feature(doc, "B", Part.makeBox(10, 10, 10, FoamApp.Vector(5, 0, 0)))
        clean = run("CAD.BOOLEAN.COMMON", base="A", tool="B", name="Plain")
        check("BUG-058: a clean COMMON is untouched (Part::Common, no clean-up evidence)",
              clean.succeeded and doc.getObject("Plain").TypeId == "Part::Common"
              and artifact(clean, "boolean_cleanup") is None and doc.getObject("Plain_Raw") is None)

        feature(doc, "P", Part.makeBox(10, 10, 10))
        feature(doc, "Q", Part.makeBox(10, 10, 10, FoamApp.Vector(9.999, 0, 0)))
        feature(doc, "R", Part.makeBox(10, 10, 10, FoamApp.Vector(5, 0, 0)))
        report = artifact(run("CAD.INTERFERENCE", targets=["P", "Q", "R"]), "interference_report")
        rows = {(r["left"], r["right"]): r for r in report["pairs"]}
        print("  P/Q:", rows[("P", "Q")], flush=True)
        check("BUG-058: a 0.001 mm overlap is contact, not interference, by default",
              rows[("P", "Q")]["interferes"] is False and rows[("P", "Q")]["contact_only"] is True
              and rows[("P", "Q")]["below_threshold"] is True)
        check("BUG-058: a 5 mm overlap still interferes",
              rows[("P", "R")]["interferes"] is True)
        check("BUG-058: report carries the tolerance and noise count",
              report["tolerance_mm"] == 0.01 and report["noise_count"] >= 1)
        strict = artifact(run("CAD.INTERFERENCE", targets=["P", "Q"],
                              min_volume=Quantity(0.01, "mm3")), "interference_report")
        check("BUG-058: min_volume=0.01 mm3 makes the same overlap interfere",
              strict["pairs"][0]["interferes"] is True and strict["min_volume_mm3"] == 0.01)
        tight = artifact(run("CAD.INTERFERENCE", targets=["P", "Q"], tolerance=mm(0.0001)),
                         "interference_report")
        check("BUG-058: a tighter tolerance lowers the threshold below the overlap",
              tight["pairs"][0]["interferes"] is True)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    path = os.path.join(tempfile.mkdtemp(prefix="foamcad-tol-"), "groups.FCStd")
    bug068_076(path)
    bug058()
    print("FACADE TOLERANCE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
