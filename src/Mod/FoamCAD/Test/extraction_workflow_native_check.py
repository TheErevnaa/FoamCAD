# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native transaction evidence for the composed fluid extraction command."""
import sys
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source
from foamcad.cfd import register_all
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.semantic import RegionTable


def main():
    doc = FoamApp.newDocument("PreparedExtractionCheck")
    failures = []

    def check(ok, label):
        print("  [%s] %s" % ("PASS" if ok else "FAIL", label))
        if not ok:
            failures.append(label)

    try:
        facade = Facade(graph=RevisionGraph(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)

        wall = doc.addObject("Part::Feature", "HollowWall")
        wall.Shape = Part.makeBox(20, 20, 20).cut(
            Part.makeBox(10, 10, 10, FoamApp.Vector(5, 5, 5)))
        doc.recompute()

        def run(key, walls, cap=False, name=False, mode=ExecutionMode.EXECUTE,
                region_name=None):
            params = {"walls": walls, "cap_openings": cap, "name_caps": name}
            if region_name:
                params["region_name"] = region_name
            return facade.execute(Command(
                command_id="CFD.EXTRACT_PREPARED", actor=Actor.USER,
                source=Source.GUI, expected_revision=facade.head,
                idempotency_key=key, mode=mode,
                params=params,
            ))

        before = {obj.Name for obj in doc.Objects}
        head = facade.head
        proposal = run("hollow-preview", [wall.Name], mode=ExecutionMode.DRY_RUN)
        print("  preview:", proposal.status.value, proposal.message)
        check(proposal.status.value == "PLANNED", "whole extraction dry run planned")
        check({obj.Name for obj in doc.Objects} == before and facade.head == head,
              "preview restores geometry and revision")
        result = run("hollow-commit", [wall.Name])
        print("  commit:", result.status.value, result.message)
        check(result.succeeded or result.needs_review,
              "hollow cavity commits as one governed operation")
        check(len([entry for entry in facade.journal if entry.command_id ==
                   "CFD.EXTRACT_PREPARED" and entry.status in
                   ("COMMITTED", "REQUIRES_REVIEW")]) == 1,
              "one journal entry for committed pipeline")

        # A previously enclosed hollow solid with one missing *outer* face
        # retains its sealed inner shell. Closing that outer opening should
        # recover a solid whose inner cavity can be extracted.
        hollow = Part.makeBox(30, 30, 30).cut(
            Part.makeBox(10, 10, 10, FoamApp.Vector(10, 10, 10)))
        outside_faces = [face for face in hollow.Faces
                         if not (abs(face.CenterOfMass.z - 30) < 1e-7
                                 and abs(face.Area - 900) < 1e-7)]
        opened = doc.addObject("Part::Feature", "OpenHollow")
        opened.Shape = Part.Shell(outside_faces)
        doc.recompute()
        print("  fixture:", len(hollow.Faces), len(outside_faces),
              len(opened.Shape.Faces),
              sum(len(shell.getFreeEdges().Edges) for shell in opened.Shape.Shells))
        before = {obj.Name for obj in doc.Objects}
        head = facade.head
        prepared_preview = run("open-hollow-preview", [opened.Name], cap=True,
                               name=True, mode=ExecutionMode.DRY_RUN,
                               region_name="Prepared cavity fluid")
        print("  open hollow preview:", prepared_preview.status.value,
              prepared_preview.message)
        check(prepared_preview.status.value == "PLANNED",
              "valid cap/name/extract pipeline previews completely")
        check({obj.Name for obj in doc.Objects} == before and facade.head == head,
              "valid pipeline preview leaves names and geometry untouched")
        prepared = run("open-hollow-commit", [opened.Name], cap=True, name=True,
                       region_name="Prepared cavity fluid")
        print("  open hollow commit:", prepared.status.value, prepared.message)
        print("  findings:", [(finding.finding_id, finding.entity)
                               for finding in prepared.findings
                               if finding.severity.value == "blocking_error"])
        check(prepared.succeeded or prepared.needs_review,
              "valid cap/name/extract pipeline commits")
        cap_records = [item.payload for item in prepared.artifacts
                       if item.kind == "opening_caps"]
        named_records = [item.payload for item in prepared.artifacts
                         if item.kind == "semantic_region"
                         and item.payload.get("display_name", "").startswith("Opening Cap")]
        extracted_records = [item.payload for item in prepared.artifacts
                             if item.kind == "extracted_cavities"]
        check(len(cap_records) == 1 and cap_records[0]["complete"]
              and len(cap_records[0]["caps"]) == 1,
              "one planar cap has complete stable identity")
        member = cap_records[0]["caps"][0]["member"] if cap_records else ""
        check(len(named_records) == 1 and named_records[0]["members"] == [member],
              "cap name binds the backend-proven final cap member")
        cap_region = next((row for row in facade.named_regions()
                           if row["display_name"].startswith("Opening Cap")), None)
        check(cap_region is not None and cap_region["members"] == [member],
              "final semantic read model still binds the cap identity")
        check(len(extracted_records) == 1 and len(extracted_records[0]["cavities"]) == 1
              and abs(extracted_records[0]["cavities"][0]["volume_mm3"] - 1000) < 1e-6,
              "extracted volume is the enclosed 10 mm cube")
        created_names = {item.identifier for item in prepared.created}
        check({cap_records[0]["target"],
               extracted_records[0]["cavities"][0]["object"]} <= created_names,
              "cap wall and fluid volume share one result revision")
        check(len([entry for entry in facade.journal
                   if entry.command_id == "CFD.EXTRACT_PREPARED"
                   and entry.status in ("COMMITTED", "REQUIRES_REVIEW")]) == 2,
              "full cap/name/extract has one new journal entry")
        doc.undo()
        check({obj.Name for obj in doc.Objects} == before,
              "one native Undo removes cap and fluid together")
        doc.redo()
        check(created_names <= {obj.Name for obj in doc.Objects},
              "one native Redo restores cap and fluid together")

        shell = doc.addObject("Part::Feature", "OpenShell")
        shell.Shape = Part.Shell(list(Part.makeBox(12, 12, 12).Faces[:5]))
        doc.recompute()
        names = {obj.Name for obj in doc.Objects}
        head = facade.head
        refused = run("open-refusal", [shell.Name], cap=True, name=True)
        print("  open shell:", refused.status.value, refused.message)
        check(refused.status.value == "ROLLED_BACK", "failed full pipeline rolls back")
        check({obj.Name for obj in doc.Objects} == names and facade.head == head,
              "failed cap/name/extract leaves no cap, name, or fluid object")
    finally:
        FoamApp.closeDocument(doc.Name)
    print("PREPARED EXTRACTION: %d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
