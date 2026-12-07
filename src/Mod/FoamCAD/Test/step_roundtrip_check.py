# SPDX-License-Identifier: LGPL-2.1-or-later
"""G1 STEP geometry + occurrence/name/colour round trip (IO-3, IO-4, CR-14, Q13-lite).

Headless, through the facade. A small nested, repeated assembly with names,
colours and mixed units is built from two STEP files written in metres and
inches (DOC.IMPORT.STEP, which keeps the file structure by default), exported
with DOC.EXPORT-path writer `write_xcaf`, and compared against two re-reads by
`foamcad.cad.step_compare` (XDE and the independent Part.read + file-text
reader). Then:

  * the exported file is re-imported through DOC.IMPORT.STEP and the names,
    colours and face names are found on the new objects (export -> reimport);
  * `structure=False` still gives the flat import;
  * a layer, per-edge colours, an App::Link colour override and an App::Link
    label are written to the file and read back (BUG-440, BUG-441): the
    round trip is lossless, and each is a mismatch when the source differs
    from the file;
  * the import result marks the group/link containers it lists in `created`
    (BUG-445);
  * the independent reader counts faces and solids from the file's own
    entities (BUG-442);
  * DOC.EXPORT.STEP can verify its own file (verify_roundtrip, BUG-443);
  * a declared-unsupported attribute is a loss, not a failure; a renamed
    product and a recoloured face in the file are mismatches.

Run:  python Distribution/run_checks.py --filter step_roundtrip
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Placement, Rotation, Vector as V  # noqa: E402

from foamcad.cad import step_compare  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.prep.handlers import (  # noqa: E402
    _plain_edge_colour, set_file_colours, set_file_edge_colours, set_file_face_names)
from foamcad.publish.handlers import EXCHANGE_UNITS, step_writer_converts  # noqa: E402
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def session(label: str):
    doc = FoamApp.newDocument(label)
    graph = RevisionGraph(root_actor="user")
    f = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
               journal=OperationJournal(), document=doc)
    for register in (register_cad, register_prep, register_naming, register_publish):
        register(f)

    def run(command_id, **params):
        _n[0] += 1
        return f.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                 expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
                                 idempotency_key=f"steprt-{_n[0]}", params=params))

    return doc, run


def report_of(result) -> dict:
    return next(a.payload for a in result.artifacts if a.kind == "import_report")


def write_in_unit(shape, path: str, unit: str) -> None:
    """Write *shape*, whose numbers are already in *unit*, so the file declares that unit.
    OCCT 7's write unit only labels the numbers; OCCT 8's rescales them, so the shape is
    pre-scaled to keep the written numbers as given."""
    if step_writer_converts():
        shape = shape.copy()
        shape.scale(EXCHANGE_UNITS[unit])
    previous = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part/STEP").GetString("Unit", "")
    Part.setStaticValue("write.step.unit", unit)
    try:
        shape.exportStep(path)
    finally:
        Part.setStaticValue("write.step.unit", previous or "MM")


def child(group, label):
    return next(o for o in group.Group if o.Label == label)


def main() -> int:
    out = tempfile.mkdtemp(prefix="foamcad_step_rt_")

    # ---- mixed-unit source files: a plate in metres, a bolt in inches ------
    plate_path, bolt_path = os.path.join(out, "plate_m.step"), os.path.join(out, "bolt_in.step")
    write_in_unit(Part.makeBox(0.1, 0.05, 0.005), plate_path, "M")
    write_in_unit(Part.makeCylinder(3 / 25.4, 20 / 25.4), bolt_path, "INCH")
    check("plate file declares metres", step_compare.step_length_unit(plate_path) == "m",
          str(step_compare.step_length_unit(plate_path)))
    check("bolt file declares inches", step_compare.step_length_unit(bolt_path) == "inch",
          str(step_compare.step_length_unit(bolt_path)))

    doc, run = session("steprt")
    r_plate = run("DOC.IMPORT.STEP", path=plate_path)
    r_bolt = run("DOC.IMPORT.STEP", path=bolt_path)
    check("both imports succeeded", r_plate.succeeded and r_bolt.succeeded)
    rp, rb = report_of(r_plate), report_of(r_bolt)
    check("IO-4: STEP keeps the structure by default (import_mode)",
          rp.get("import_mode") == "structure" and rb.get("import_mode") == "structure",
          f"{rp.get('import_mode')}, {rb.get('import_mode')}")
    check("import reports each file's unit", (rp.get("file_unit"), rb.get("file_unit")) == ("m", "inch"),
          f"{rp.get('file_unit')}, {rb.get('file_unit')}")
    warned = " ".join(getattr(r_plate, "warnings", []) or []) + " ".join(getattr(r_bolt, "warnings", []) or [])
    check("a non-mm file is announced as converted", "converted it to millimetres" in warned, warned[:120])

    plate = doc.getObject(rp["objects"][0])
    bolt = doc.getObject(rb["objects"][0])
    check("units are converted: plate is 100x50x5 mm, bolt is r3 h20 mm",
          abs(plate.Shape.Volume - 25000.0) < 1e-6 and abs(bolt.Shape.Volume - 3.141592653589793 * 9 * 20) < 1e-6,
          f"{plate.Shape.Volume:.6f}, {bolt.Shape.Volume:.6f}")
    plate.Label, bolt.Label = "Plate", "Bolt"

    # ---- a nested, repeated assembly with names and colours ----------------
    machine = doc.addObject("App::Part", "Machine")
    machine.Label = "Machine"
    fastener = doc.addObject("App::Part", "Fastener")
    fastener.Label = "Fastener"
    fastener.Placement = Placement(V(20, 10, 5), Rotation(V(0, 0, 1), 30))
    machine.addObject(plate)
    machine.addObject(fastener)
    fastener.addObject(bolt)
    for index, (x, y) in enumerate(((60, 10), (80, 30)), 1):
        link = doc.addObject("App::Link", f"Fastener{index + 1}")
        link.LinkedObject = fastener
        link.Label = "Left clamp" if index == 1 else f"Fastener{index + 1}"
        link.Placement = Placement(V(x, y, 5), Rotation(V(0, 0, 1), 90 * index))
        machine.addObject(link)
    set_file_colours(plate, [(1.0, 0.0, 0.0, 1.0)] * len(plate.Shape.Faces))
    faces = len(bolt.Shape.Faces)
    set_file_colours(bolt, [(0.0, 0.0, 1.0, 1.0)] + [(0.0, 1.0, 0.0, 1.0)] * (faces - 1))
    set_file_face_names(bolt, ["shank"] + [""] * (faces - 1))
    # BUG-440 / BUG-441: a layer, one coloured edge and one coloured repeat.
    bolt.addProperty("App::PropertyString", "Layer", "Import", "Layer in the imported file")
    bolt.Layer = "Pins"
    plain = _plain_edge_colour()
    set_file_edge_colours(bolt, [(1.0, 0.0, 0.0, 1.0)] + [plain] * (len(bolt.Shape.Edges) - 1))
    clamp = next(o for o in machine.Group if o.Label == "Left clamp")
    doc.recompute()

    # ---- export, then compare against both readers ---------------------------
    target = os.path.join(out, "machine.step")
    result = step_compare.compare_roundtrip([machine], target)
    xde, indep = result["xde"], result["independent"]
    for label, rep in (("XDE", xde), ("independent", indep)):
        check(f"{label} reader: no mismatches", rep["ok"], str(rep["mismatches"][:3]))
        kinds = {loss["attribute"] for loss in rep["losses"]}
        check(f"{label} reader: lossless (layer, edge colours and link label included)",
              rep["lossless"] and not kinds, str(rep["losses"][:3]))
    check("XDE reader matched all four occurrences (Plate, Bolt, two linked Bolts)",
          xde["matched"] == 4, f"matched {xde['matched']}")
    check("independent reader matched all four solids", indep["matched"] == 4, f"matched {indep['matched']}")
    text = step_compare.parse_step_text(Path(target).read_text("latin-1"))
    check("file units are mm", text["units"] == "mm", str(text["units"]))
    check("file holds the product names", {"Machine", "Fastener", "Plate", "Bolt"} <= set(text["products"]),
          str(text["products"]))
    check("file keeps the repeat as assembly usages, not four copies of the bolt",
          text["assembly_usages"] == 5 and text["products"].count("Bolt") == 1,
          f"{text['assembly_usages']} usages, {text['products'].count('Bolt')} Bolt products")
    check("BUG-440: the file carries the layer and the edge colour",
          text["layers"] == ["Pins"] and text["curve_style_count"] >= 1,
          f"layers {text['layers']}, curve styles {text['curve_style_count']}")
    check("BUG-441: the file carries the link's own label as the usage name",
          "Left clamp" in [name for name, _p in text["assembly"]["children"]["Machine"]],
          str(text["assembly"]["children"]["Machine"]))
    source = step_compare.source_snapshot([machine])
    check("BUG-442: faces and solids counted from the file's entities equal the source's distinct ones",
          (text["face_count"], text["solid_count"]) == (source["distinct_faces"], source["distinct_solids"]),
          f"file {text['face_count']}/{text['solid_count']}, source "
          f"{source['distinct_faces']}/{source['distinct_solids']}")
    check("source snapshot sees four occurrences with their paths",
          sorted(o["path"] for o in source["occurrences"]) ==
          ["Machine/Fastener/Bolt", "Machine/Fastener3/Bolt", "Machine/Left clamp/Bolt", "Machine/Plate"],
          str(sorted(o["path"] for o in source["occurrences"])))

    # ---- export -> reimport through the facade keeps names, colours, structure
    doc2, run2 = session("steprt_back")
    r_back = run2("DOC.IMPORT.STEP", path=target)
    check("reimport succeeded in structure mode", r_back.succeeded and report_of(r_back).get("import_mode") == "structure")
    back = report_of(r_back)
    labels = {o.Label for o in doc2.Objects}
    check("reimport keeps the product names", {"Machine", "Fastener", "Plate", "Bolt"} <= labels, str(sorted(labels)))
    links = [o for o in doc2.Objects if o.isDerivedFrom("App::Link")]
    check("reimport turns the repeated assembly into links", len(links) == 2, f"{len(links)} links")
    check("BUG-441: the reimported links keep their labels",
          sorted(o.Label for o in links) == ["Fastener3", "Left clamp"], str(sorted(o.Label for o in links)))
    check("BUG-445: the import result names its group/link containers, apart from its bodies",
          set(back.get("containers", [])) == {o.Name for o in doc2.Objects
                                              if o.isDerivedFrom("App::Part") or o.isDerivedFrom("App::Link")}
          and not set(back.get("containers", [])) & set(back["objects"]),
          f"containers {back.get('containers')}, objects {back['objects']}")
    volume = lambda refs: sum(Part.getShape(doc2.getObject(r.identifier)).Volume  # noqa: E731
                              for r in refs)
    leaves = [r for r in r_back.created if r.identifier not in back.get("containers", [])]
    check("BUG-445: skipping the containers sums each solid once; summing `created` as is counts twice",
          abs(volume(leaves) - sum(doc2.getObject(n).Shape.Volume for n in back["objects"])) < 1e-6
          and volume(r_back.created) > volume(leaves) + 1.0,
          f"leaves {volume(leaves):.1f}, created {volume(r_back.created):.1f}")
    plate2 = next(o for o in doc2.Objects if o.Label == "Plate" and o.isDerivedFrom("Part::Feature"))
    bolt2 = next(o for o in doc2.Objects if o.Label == "Bolt" and o.isDerivedFrom("Part::Feature"))
    q = lambda cols: [[round(c[i] * 255) for i in range(3)] for c in cols]  # noqa: E731
    check("reimport keeps the plate's red faces", q(plate2.FileColours) == [[255, 0, 0]] * len(plate2.Shape.Faces))
    check("reimport keeps the bolt's per-face colours",
          q(bolt2.FileColours) == q(bolt.FileColours), f"{q(bolt2.FileColours)[:3]}")
    check("reimport keeps the bolt's face name",
          "FileFaceNames" in bolt2.PropertiesList and list(bolt2.FileFaceNames) == list(bolt.FileFaceNames),
          str(list(getattr(bolt2, "FileFaceNames", []))))
    check("reimport places the nested bolt as in the source",
          abs((bolt2.getGlobalPlacement().Base - bolt.getGlobalPlacement().Base).Length) < 1e-5,
          f"{bolt2.getGlobalPlacement().Base} vs {bolt.getGlobalPlacement().Base}")
    check("reimported volume is the source volume",
          abs(plate2.Shape.Volume - 25000.0) < 1e-6 and abs(bolt2.Shape.Volume - bolt.Shape.Volume) < 1e-6)
    again = step_compare.compare_roundtrip([next(o for o in doc2.RootObjects if o.Label == "Machine")],
                                           os.path.join(out, "machine2.step"))
    check("second generation (export of the reimport) is also lossless", again["lossless"],
          str(again["xde"]["mismatches"][:2] + again["independent"]["mismatches"][:2]))

    # ---- flat is still selectable -------------------------------------------
    doc3, run3 = session("steprt_flat")
    r_flat = run3("DOC.IMPORT.STEP", path=target, structure=False)
    flat = report_of(r_flat)
    check("structure=False is the flat import",
          flat.get("import_mode") == "flat" and not any(o.isDerivedFrom("App::Part") for o in doc3.Objects),
          f"mode {flat.get('import_mode')}, {len(flat['objects'])} objects")

    # ---- negative: a source that differs from the written file is a mismatch --
    def kinds_of(report):
        return sorted({m["attribute"] for m in report["xde"]["mismatches"] + report["independent"]["mismatches"]})

    bolt.Layer = "Other"
    layer_bad = step_compare.compare_roundtrip([machine], target, write=False)
    check("a layer that is not in the file is a mismatch (not a declared loss)",
          "layer" in kinds_of(layer_bad) and not layer_bad["ok"], str(kinds_of(layer_bad)))
    bolt.Layer = "Pins"
    bolt.FileEdgeColours = [(0.0, 1.0, 1.0, 1.0)] + [plain] * (len(bolt.Shape.Edges) - 1)
    edge_bad = step_compare.compare_roundtrip([machine], target, write=False)
    check("an edge colour that differs from the file is a mismatch",
          "edge_colours" in kinds_of(edge_bad), str(kinds_of(edge_bad)))
    set_file_edge_colours(bolt, [(1.0, 0.0, 0.0, 1.0)] + [plain] * (len(bolt.Shape.Edges) - 1))
    clamp.addProperty("App::PropertyColorList", "FileColours", "Import", "instance colour")
    clamp.FileColours = [(0.0, 1.0, 1.0, 1.0)]
    colour_bad = step_compare.compare_roundtrip([machine], target, write=False)
    colour_losses = {l["attribute"] for r in ("xde", "independent") for l in colour_bad[r]["losses"]}
    check("a link colour override that differs from the file is a colours mismatch, not a loss (BUG-441)",
          "colours" in kinds_of(colour_bad) and "instance_colour" not in colour_losses,
          str((kinds_of(colour_bad), sorted(colour_losses))))
    clamp.FileColours = []
    clamp.Label = "Right clamp"
    label_bad = step_compare.compare_roundtrip([machine], target, write=False)
    check("a link label that differs from the file is a mismatch",
          "instance_name" in kinds_of(label_bad), str(kinds_of(label_bad)))
    clamp.Label = "Left clamp"
    clean = step_compare.compare_roundtrip([machine], target, write=False)
    check("restoring the source makes the same file lossless again", clean["lossless"], str(kinds_of(clean)))
    independent = step_compare.read_independent(target)
    wrong = step_compare.compare_independent(
        step_compare.source_snapshot([machine]), {**independent, "face_count": independent["face_count"] - 1})
    check("BUG-442: a face missing from the file's entities is a topology mismatch",
          [m["attribute"] for m in wrong["mismatches"]] == ["topology"], str(wrong["mismatches"][:2]))
    unsupported = step_compare.compare_snapshots(
        {**step_compare.source_snapshot([machine]),
         "occurrences": [dict(o, unsupported=["material"]) for o in step_compare.source_snapshot([machine])["occurrences"]]},
        step_compare.read_xde(target))
    check("a declared-unsupported attribute (material) is a loss and not a failure",
          unsupported["ok"] and not unsupported["lossless"]
          and {l["attribute"] for l in unsupported["losses"]} == {"material"},
          str(unsupported["losses"][:2]))

    # ---- DOC.EXPORT.STEP verifies its own file (BUG-443) ----------------------
    doc4, run4 = session("steprt_verify")
    r_plate4 = run4("DOC.IMPORT.STEP", path=target)
    verified = run4("DOC.EXPORT.STEP", path=os.path.join(out, "verified.step"), verify_roundtrip=True)
    receipt = next((a.payload for a in verified.artifacts if a.kind == "export"), {})
    check("DOC.EXPORT.STEP verify_roundtrip succeeded", verified.succeeded and r_plate4.succeeded,
          str(getattr(verified, "message", "")))
    roundtrip = receipt.get("roundtrip") or {}
    check("the export receipt carries the round-trip verdict and its readers",
          roundtrip.get("ok") is True and roundtrip.get("lossless") is True
          and roundtrip.get("xde_matched", 0) >= 4 and roundtrip.get("independent_matched", 0) >= 4,
          str(roundtrip))
    plain_export = run4("DOC.EXPORT.STEP", path=os.path.join(out, "unverified.step"))
    check("without verify_roundtrip the receipt has no round-trip block (no extra cost)",
          "roundtrip" not in next((a.payload for a in plain_export.artifacts if a.kind == "export"), {"roundtrip": 1}))

    # ---- negative: a damaged file is a mismatch -----------------------------
    damaged = Path(target).read_text("latin-1")
    damaged = damaged.replace("PRODUCT('Plate'", "PRODUCT('Platx'", 1)
    damaged_path = os.path.join(out, "damaged.step")
    Path(damaged_path).write_text(damaged, "latin-1")
    bad = step_compare.compare_roundtrip([machine], damaged_path, write=False)
    check("a renamed product in the file is a mismatch",
          not bad["ok"] and any(m["attribute"] == "name" for m in bad["independent"]["mismatches"] + bad["xde"]["mismatches"]),
          str([m["attribute"] for m in bad["independent"]["mismatches"] + bad["xde"]["mismatches"]]))
    recoloured = Path(target).read_text("latin-1")
    if "DRAUGHTING_PRE_DEFINED_COLOUR('red')" in recoloured:
        Path(os.path.join(out, "recoloured.step")).write_text(
            recoloured.replace("DRAUGHTING_PRE_DEFINED_COLOUR('red')",
                               "DRAUGHTING_PRE_DEFINED_COLOUR('green')"), "latin-1")
        bad = step_compare.compare_roundtrip([machine], os.path.join(out, "recoloured.step"), write=False)
        check("a recoloured face in the file is a colour mismatch",
              any(m["attribute"] == "colours" for m in bad["xde"]["mismatches"]),
              str([m["attribute"] for m in bad["xde"]["mismatches"]]))
    else:
        check("the file carries the plate's red as a colour entity", False, "no red colour in the file")

    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


def _run() -> int:
    try:
        return main()
    except Exception:  # a traceback in the record, not a bare message
        import traceback  # noqa: PLC0415

        traceback.print_exc()
        print("  [FAIL] check raised")
        return 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(_run())
