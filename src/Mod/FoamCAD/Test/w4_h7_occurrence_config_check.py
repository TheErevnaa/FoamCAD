# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-7 (BUG-1614): per-occurrence part configuration, headless facade route.

Oracle (closed forms, mm^3; declared in Plan/artifacts/plan015-W4-20261024/H-7/ORACLE.md before the run):
the bolt part is a PartDesign Body of two cylinders, shank radius d/2 and length L, head radius 5 and height 4:

    V(d, L) = pi*(d/2)^2*L + pi*5^2*4          M6 = V(6, 20)     M10 = V(10, 40)     M10b = V(10, 50)

Two configurations M6 / M10 carry their own part number and material. The part lives in its own saved document;
an assembly document links two occurrences of it (XLink). Route for every step: "headless facade"; the volumes are
read from the occurrences' own shapes. Judged by [PASS]/[FAIL] lines.

Run:  python Distribution/run_checks.py --filter w4_h7_occurrence
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.agent import persistence as agent_persist  # noqa: E402
from foamcad.cad import occurrence_config  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import load_from_document, save_to_document  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

failures: list[str] = []
counter = [0]
V = FoamApp.Vector


def check(condition, description):
    print(("  [PASS] " if condition else "  [FAIL] ") + description, flush=True)
    if not condition:
        failures.append(description)
    return bool(condition)


def mm(value):
    return Quantity(float(value), "mm")


def bolt_volume(d, length):
    return math.pi * (d / 2) ** 2 * length + math.pi * 25.0 * 4.0


def close(a, b, rel=1e-6):
    return abs(a - b) <= rel * max(1.0, abs(b))


class Session:
    """A facade over one document (the way the GUI keeps one per document)."""

    def __init__(self, doc, graph=None, journal=None, regions=None):
        self.doc = doc
        self.graph = graph or RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=regions or RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=journal or OperationJournal(),
                             document=doc)
        register_cad(self.facade)
        register_param(self.facade)

    def run(self, operation, quiet=False, **params):
        counter[0] += 1
        result = self.facade.execute(Command(operation, Actor.USER, Source.API, self.graph.head,
                                             f"h7-{counter[0]}", params))
        if not result.succeeded and not quiet:
            print(f"    -> {operation}: {result.status.value}: {result.message}")
        return result

    def save(self, path=None):
        save_to_document(self.doc, self.facade._regions)
        agent_persist.save_to_document(self.facade)
        if path:
            self.doc.saveAs(path)
        else:
            self.doc.save()


def payload(result, kind="assembly_operation"):
    return next((a.payload for a in result.artifacts if a.kind == kind), {})


def build_part(folder):
    doc = FoamApp.newDocument("H7Bolt")
    doc.UndoMode = 1
    part = Session(doc)
    body = doc.addObject("PartDesign::Body", "Bolt")
    shank = body.newObject("PartDesign::AdditiveCylinder", "Shank")
    shank.Radius, shank.Height = 3.0, 20.0
    head = body.newObject("PartDesign::AdditiveCylinder", "Head")
    head.Radius, head.Height = 5.0, 4.0
    head.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 0, 0), 180))
    doc.recompute()
    for name, value in (("Shank d", 6), ("Length", 20)):
        part.run("PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.1))
    part.run("PARAM.REGISTER", name="Shank r", formula="shank_d / 2")
    for pid, obj, prop in (("shank_r", "Shank", "Radius"), ("length", "Shank", "Height")):
        part.run("PARAM.BIND.PROPERTY", parameter=pid, object=obj, property=prop)
    part.run("PARAM.REGENERATE", values={})
    part.run("PARAM.CONFIG.ADD", name="M6", values={"shank_d": mm(6), "length": mm(20)},
             properties={"part_number": "BLT-M6", "material": "Steel", "description": "Bolt M6"})
    part.run("PARAM.CONFIG.ADD", name="M10", values={"shank_d": mm(10), "length": mm(40)},
             properties={"part_number": "BLT-M10", "material": "Stainless", "description": "Bolt M10"})
    part.run("PARAM.CONFIG.ACTIVATE", name="M6")
    path = str(folder / "bolt.FCStd")
    part.save(path)
    return part, body, path


def build_assembly(folder, part_doc):
    doc = FoamApp.newDocument("H7Asm")
    doc.UndoMode = 1
    asm = Session(doc)
    path = str(folder / "asm.FCStd")
    doc.saveAs(path)  # a cross-document link needs both documents saved
    asm.run("CAD.ASSEMBLY.CREATE", name="Asm")
    for name, x in (("B1", 0), ("B2", 30)):
        result = asm.run("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Bolt", source_document=part_doc.Name,
                         name=name, position=[mm(x), mm(0), mm(0)])
        if not result.succeeded:
            raise RuntimeError("insert failed")
    asm.save()
    return asm, path


def links(doc):
    return {o.Name: o for o in doc.Objects if o.TypeId == "App::Link"}


def volumes(doc):
    return {name: round(link.Shape.Volume, 6) for name, link in links(doc).items()}


def main() -> int:
    folder = Path(tempfile.mkdtemp(prefix="h7-occcfg-"))
    part, body, part_path = build_part(folder)
    doc_part = part.doc
    check(close(body.Shape.Volume, bolt_volume(6, 20)) and
          occurrence_config.configurations_of(body)["active"] == "M6",
          "setup: the part is in M6 (%.4f mm3), M10 is defined but not active" % body.Shape.Volume)
    asm, asm_path = build_assembly(folder, doc_part)
    doc = asm.doc
    vols = volumes(doc)
    check(len(vols) == 2 and all(close(v, bolt_volume(6, 20)) for v in vols.values()),
          "both occurrences start as the part's active M6: %s" % vols)

    # ---- A. pin M10 on B2 only
    result = asm.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly="Asm", targets=["B2"], configuration="M10")
    check(result.succeeded, "A1 CAD.ASSEMBLY.OCCURRENCE.CONFIGURE B2 -> M10 commits (%s)" % result.message[:140])
    vols = volumes(doc)
    check(close(vols["B1"], bolt_volume(6, 20)) and close(vols["B2"], bolt_volume(10, 40)),
          "A2 B1 stays M6 %.4f, B2 shows M10 %.4f (closed forms %.4f / %.4f)"
          % (vols["B1"], vols["B2"], bolt_volume(6, 20), bolt_volume(10, 40)))
    check(close(body.Shape.Volume, bolt_volume(6, 20)) and
          occurrence_config.configurations_of(body)["active"] == "M6",
          "A3 the part document itself is untouched: still M6 (%.4f), active configuration M6" % body.Shape.Volume)
    variants = [o for o in doc.Objects if occurrence_config.is_variant(o)]
    check(len(variants) == 1 and variants[0].FoamCADPartNumber == "BLT-M10" and variants[0].FoamCADMaterial == "Stainless"
          and doc.getObject("B2").FoamCADConfiguration == "M10",
          "A4 one hidden variant carries M10's BOM identity (%s)" % [(v.Name, v.FoamCADPartNumber) for v in variants])

    # BOM identity per occurrence
    from foamcad.cad.assembly_export import assembly_manifest
    bom = assembly_manifest(doc.getObject("Asm"))["bom"]
    rows = {(r["part_number"], r["material"]): r["quantity"] for r in bom}
    check(len(bom) == 2 and rows.get(("BLT-M10", "Stainless")) == 1,
          "A5 the BOM has two rows, B2's with part number BLT-M10 / Stainless x1: %s" % [
              (r["source_label"], r["part_number"], r["quantity"]) for r in bom])
    check(all(r["source_document"] for r in bom), "A6 BOM rows name their source document")

    # undo / redo is one step
    asm.doc.undo()
    vols = volumes(doc)
    check(all(close(v, bolt_volume(6, 20)) for v in vols.values()) and not [o for o in doc.Objects if occurrence_config.is_variant(o)],
          "A7 one undo returns B2 to M6 and removes the variant: %s" % vols)
    asm.doc.redo()
    doc.recompute()  # the GUI's redo recomputes the document; a console document does not
    vols = volumes(doc)
    check(close(vols["B2"], bolt_volume(10, 40)) and close(vols["B1"], bolt_volume(6, 20)),
          "A8 redo brings M10 back on B2: %s" % vols)

    # ---- B. refusals name the reason
    bad = asm.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", quiet=True, assembly="Asm", targets=["B1"], configuration="M99")
    check(not bad.succeeded and "M99" in bad.message and "M6" in bad.message,
          "B1 an undefined configuration is refused naming the defined ones: %s" % bad.message[:160])
    check(close(volumes(doc)["B1"], bolt_volume(6, 20)), "B2 the refusal changed nothing")
    missing = asm.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", quiet=True, assembly="Asm", targets=["B1"])
    check(not missing.succeeded and "configuration" in missing.message, "B3 no configuration given is refused: %s" % missing.message[:120])

    # ---- C. a second occurrence in the same configuration shares the variant
    asm.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly="Asm", targets=["B1"], configuration="M10")
    vols = volumes(doc)
    check(all(close(v, bolt_volume(10, 40)) for v in vols.values()) and
          len([o for o in doc.Objects if occurrence_config.is_variant(o)]) == 1,
          "C1 both in M10 share one variant: %s" % vols)
    asm.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly="Asm", targets=["B1"], configuration="M6")
    vols = volumes(doc)
    check(close(vols["B1"], bolt_volume(6, 20)) and close(vols["B2"], bolt_volume(10, 40)),
          "C2 B1 pinned to M6 explicitly, B2 M10: %s" % vols)

    # ---- D. save, close both documents, reopen: each occurrence keeps its own geometry and identity
    asm.save()
    part.save()
    FoamApp.closeDocument(doc.Name)
    FoamApp.closeDocument(doc_part.Name)
    reopened = FoamApp.openDocument(asm_path)
    reopened.recompute()
    vols = volumes(reopened)
    check(close(vols["B1"], bolt_volume(6, 20)) and close(vols["B2"], bolt_volume(10, 40)),
          "D1 after save + reopen B1 is M6 and B2 is M10: %s" % vols)
    pins = {n: occurrence_config.configuration_of(o) for n, o in links(reopened).items()}
    check(pins == {"B1": "M6", "B2": "M10"}, "D2 the pinned configurations survive reopen: %s" % pins)
    bom = assembly_manifest(reopened.getObject("Asm"))["bom"]
    check(sorted(r["part_number"] for r in bom) == ["BLT-M10", "BLT-M6"],
          "D3 BOM identity after reopen: %s" % sorted(r["part_number"] for r in bom))
    variant = next(o for o in reopened.Objects if occurrence_config.is_variant(o))
    check(variant.FoamCADConfigSource is not None and variant.FoamCADConfigSource.Name == "Bolt",
          "D4 the variant still links back to the part object (%s)" % (variant.FoamCADConfigSource,))

    # ---- E. the part changes: the pinned occurrence is a snapshot until refreshed
    asm2 = Session(reopened, *agent_persist.load_from_document(reopened)[:2], regions=load_from_document(reopened))
    part_doc = variant.FoamCADConfigSource.Document
    pgraph, pjournal = agent_persist.load_from_document(part_doc)
    part2 = Session(part_doc, pgraph, pjournal, regions=load_from_document(part_doc))
    part2.run("PARAM.CONFIG.UPDATE", name="M10", values={"length": mm(50)})
    part2.save()
    stale = volumes(reopened)
    check(close(stale["B2"], bolt_volume(10, 40)), "E1 before Update from part B2 still shows the snapshot M10")
    refreshed = asm2.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly="Asm", targets=["B2"], configuration="M10",
                         refresh=True)
    vols = volumes(reopened)
    check(refreshed.succeeded and close(vols["B2"], bolt_volume(10, 50)) and close(vols["B1"], bolt_volume(6, 20)),
          "E2 Update from part re-evaluates M10 -> %.4f (closed form %.4f), B1 unchanged" % (vols["B2"], bolt_volume(10, 50)))

    # ---- F. return to the part, variants are cleaned up
    back = asm2.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly="Asm", targets=["B1", "B2"], configuration="")
    vols = volumes(reopened)
    check(back.succeeded and not [o for o in reopened.Objects if occurrence_config.is_variant(o)]
          and all(close(v, bolt_volume(6, 20)) for v in vols.values())
          and all(occurrence_config.configuration_of(o) == "" for o in links(reopened).values()),
          "F1 configuration '' returns both to the part's active M6 and removes unused variants: %s" % vols)

    # ---- G. a part with no configurations
    box = reopened.addObject("Part::Box", "Plain")
    reopened.recompute()
    asm2.run("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Plain", name="P1", position=[mm(0), mm(40), mm(0)])
    none = asm2.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", quiet=True, assembly="Asm", targets=["P1"], configuration="M6")
    check(not none.succeeded and "no configuration" in none.message.lower(),
          "G1 a part without configurations is refused: %s" % none.message[:140])

    print("\nSUMMARY: %d failure(s)" % len(failures), flush=True)
    for f in failures:
        print("  - " + f)
    return 1 if failures else 0


code = main()
if code:
    sys.exit(code)
