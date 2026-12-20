# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q15 qualification subset: relocated Pack-and-Go with repeated parts, external links and a missing file (IO-5, CR-18).

Plan III.7, Q15: "Relocated Pack-and-Go with repeated parts, external links and missing file variant ->
reopens with configuration/mate/BOM identity intact or precise missing-reference report".

Every case is built and judged through the facade on the native Assembly workbench:

  * a top assembly whose occurrences link parts in separate .FCStd files (PartA three times, PartB twice,
    PartC once through a second folder), with a grounded part, two Fixed mates and a saved display
    configuration;
  * DOC.PACK_AND_GO to a folder, which is then MOVED and the whole source tree DELETED; the top reopens from
    the moved folder with the same occurrence names and labels, repeated-part quantities, BOM rows (part
    number, revision, material), mates, DOF classification and display configuration, and a solve succeeds;
  * the sources are byte-identical afterwards, and every packed document differs from its source only in the
    XLink file attributes;
  * flatten with prefix/suffix, a name collision when flattening, dry run;
  * the missing-file variant: PartB deleted -> DOC.REFERENCES.QUERY names both occurrences with the expected
    path and last-known object name, DOC.PACK_AND_GO packs the rest and names the hole in the manifest (no
    crash), DOC.REFERENCES.LOCATE repairs one link by file and one by folder search, and after saving the
    BOM and mates are the original ones.

Judged by [PASS]/[FAIL] lines; FOAMCAD_Q15_OUT=<file> also writes the recorded numbers.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.cad.assembly_export import assembly_manifest  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list = []
_numbers: dict = {}
_XLINK_FILE = re.compile(r'(<XLink\w*\b[^>]*?\sfile=")[^"]*(")')


def check(ok, description, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", description, (" -- %s" % detail) if detail else ""))
    if not ok:
        _failures.append(description)
    return ok


class Session:
    def __init__(self, doc, tag):
        self.doc = doc
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=doc)
        register_all(self.facade)
        self.tag, self.n = tag, 0

    def run(self, op, ok=True, **params):
        self.n += 1
        result = self.facade.execute(Command(
            command_id=op, actor=Actor.USER, source=Source.API, expected_revision=self.graph.head,
            idempotency_key="q15-%s-%d" % (self.tag, self.n), params=params))
        if result.succeeded != ok:
            raise AssertionError("%s: expected success=%s, got %s: %s" % (op, ok, result.status.value, result.message))
        return result

    def payload(self, result, kind):
        return next(a.payload for a in result.artifacts if a.kind == kind)


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree_hashes(root):
    return {str(p): sha(p) for p in Path(root).rglob("*") if p.is_file()}


def make_part(path, name, label, dims, part_number, revision, material):
    doc = FoamApp.newDocument(label)
    box = doc.addObject("Part::Box", name)
    box.Length, box.Width, box.Height = dims
    doc.recompute()
    doc.saveAs(str(path))
    session = Session(doc, label)
    session.run("CAD.PART.METADATA.SET", objects=[name], part_number=part_number, revision=revision, material=material)
    doc.save()
    FoamApp.closeDocument(doc.Name)


def build_sources(root):
    src = Path(root) / "src"
    (src / "lib").mkdir(parents=True)
    (src / "proj" / "parts").mkdir(parents=True)
    make_part(src / "proj" / "parts" / "PartA.FCStd", "BoxA", "PartA", (10, 20, 30), "PN-A", "B", "Steel")
    make_part(src / "proj" / "parts" / "PartB.FCStd", "BoxB", "PartB", (8, 8, 40), "PN-B", "A", "Brass")
    make_part(src / "lib" / "PartC.FCStd", "BoxC", "PartC", (5, 5, 5), "PN-C", "C", "Nylon")
    top = FoamApp.newDocument("Top")
    top.saveAs(str(src / "proj" / "Top.FCStd"))
    docs = {}
    for label, rel in (("PartA", "proj/parts/PartA.FCStd"), ("PartB", "proj/parts/PartB.FCStd"),
                       ("PartC", "lib/PartC.FCStd")):
        docs[label] = FoamApp.openDocument(str(src / rel))
    session = Session(top, "build")
    asm = session.run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    plan = [("A_1", "PartA", "BoxA"), ("A_2", "PartA", "BoxA"), ("A_3", "PartA", "BoxA"),
            ("B_1", "PartB", "BoxB"), ("B_2", "PartB", "BoxB"), ("C_1", "PartC", "BoxC")]
    links = {}
    for number, (occurrence, document, obj) in enumerate(plan):
        made = session.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, source=obj, source_document=document, name=occurrence)
        link = top.getObject(made.created[0].identifier)
        link.Placement = FoamApp.Placement(FoamApp.Vector(60.0 * number, 0, 0), FoamApp.Rotation())
        links[occurrence] = link.Name
    session.run("CAD.ASSEMBLY.GROUND", assembly=asm, target=links["A_1"])
    session.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name="Mate_A1_B1", joint_type="Fixed",
                reference1=links["A_1"], reference2=links["B_1"], keep_position=True)
    session.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name="Mate_A2_C1", joint_type="Fixed",
                reference1=links["A_2"], reference2=links["C_1"], keep_position=True)
    session.run("CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="WithoutB", description="B hidden",
                visible=[links["A_1"], links["A_2"], links["A_3"], links["C_1"]], overwrite=True)
    top.recompute()
    top.save()
    close_all()
    return src, asm


def snapshot(top, asm_name, session):
    """Everything Q15 says must survive: occurrence identity, mates, BOM, DOF, configuration."""
    asm = top.getObject(asm_name)
    occurrences = sorted((o.Name, str(o.Label), str(o.LinkedObject.Label), str(o.LinkedObject.Document.Label))
                         for o in top.Objects if o.TypeId == "App::Link")
    joints = sorted((o.Name, str(o.JointType), o.Reference1[0].Name, o.Reference2[0].Name)
                    for o in top.Objects if hasattr(o, "JointType") and hasattr(o, "Reference1"))
    grounded = sorted(o.ObjectToGround.Name for o in top.Objects
                      if hasattr(o, "ObjectToGround") and o.ObjectToGround is not None)
    bom = [(r["source_label"], r["quantity"], r.get("part_number"), r.get("revision"), r.get("material"))
           for r in assembly_manifest(asm)["bom"]]
    dof = session.payload(session.run("CAD.ASSEMBLY.DOF", assembly=asm_name), "assembly_operation")
    configs = session.payload(session.run("CAD.ASSEMBLY.CONFIG.LIST", assembly=asm_name), "assembly_configurations")
    names = sorted(c["name"] for c in configs["configurations"])
    return {"occurrences": occurrences, "joints": joints, "grounded": grounded, "bom": bom,
            "dof": dof.get("dof"), "classification": dof.get("classification"), "configs": names}


def open_top(path, tag):
    doc = FoamApp.openDocument(str(path))
    return doc, Session(doc, tag)


def normalized_members(path):
    with zipfile.ZipFile(path) as z:
        return {i.filename: (_XLINK_FILE.sub(r"\1\2", z.read(i.filename).decode("utf-8"))
                             if i.filename == "Document.xml" else z.read(i.filename)) for i in z.infolist()}


def main():
    root = Path(tempfile.mkdtemp(prefix="foamcad_q15_"))
    print("Q15 relocated Pack-and-Go, root %s" % root)
    src, asm = build_sources(root)
    shutil.copytree(src, root / "src2")  # a second copy for the missing-file variant
    src_hashes = tree_hashes(src)

    # ---------------------------------------------------------------- 1. baseline and pack
    print("1. baseline, pack, relocate, delete the sources")
    top, session = open_top(src / "proj" / "Top.FCStd", "base")
    before = snapshot(top, asm, session)
    _numbers["occurrences"] = len(before["occurrences"])
    check(len(before["occurrences"]) == 6, "baseline has 6 occurrences in separate files", str(before["occurrences"]))
    check(sorted(b[:2] for b in before["bom"]) == [("BoxA", 3), ("BoxB", 2), ("BoxC", 1)],
          "baseline BOM counts the repeated parts", str(before["bom"]))
    check(len(before["joints"]) == 2 and before["grounded"] == [("A_1")], "baseline has 2 mates and a grounded part",
          "%s %s" % (before["joints"], before["grounded"]))
    check(before["configs"] == ["WithoutB"], "baseline has the saved display configuration", str(before["configs"]))
    refs = session.payload(session.run("DOC.REFERENCES.QUERY", include_resolved=True), "document_references")
    check(refs["count"] == 6 and refs["unresolved"] == 0, "all 6 external links of the source resolve", str(refs["unresolved"]))

    plan = session.payload(session.run("DOC.PACK_AND_GO", target=str(root / "plan"), dry_run=True), "pack_and_go")
    check(not (root / "plan").exists() and plan["summary"]["copied"] == 4,
          "dry run writes nothing and plans 4 files (top + 3 parts)", json.dumps(plan["summary"]))

    packed_dir = root / "pack"
    result = session.run("DOC.PACK_AND_GO", target=str(packed_dir))
    manifest = session.payload(result, "pack_and_go")
    s = manifest["summary"]
    _numbers["pack_summary"] = s
    check(s["copied"] == 4 and s["missing"] == 0 and s["links_rewritten"] == 0,
          "pack copied top + 3 documents once each (PartA is linked three times); the layout is kept so no link text changes", json.dumps(s))
    check(sum(1 for f in manifest["files"] if f["source"].endswith("PartA.FCStd")) == 1, "the repeated part is copied once")
    check(tree_hashes(src) == src_hashes, "the source files are byte-identical after packing")
    on_disk = json.loads((packed_dir / "pack_and_go_manifest.json").read_text(encoding="utf-8"))
    check(on_disk["summary"] == s and len(on_disk["files"]) == 4, "the manifest json is written and matches the result")
    differs = []
    for f in manifest["files"]:
        if normalized_members(f["source"]) != normalized_members(f["target"]):
            differs.append(f["target"])
    check(not differs, "each packed document differs from its source only in XLink file attributes", str(differs))
    check(not check_missing(packed_dir / "proj" / "Top.FCStd"), "the packed copy has no missing reference")
    close_all()

    moved = root / "moved" / "deeper" / "still" / "pack_here"
    moved.parent.mkdir(parents=True)
    shutil.move(str(packed_dir), str(moved))
    shutil.rmtree(src)
    check(not src.exists() and not packed_dir.exists(), "sources deleted and the pack moved to another folder")

    top2, session2 = open_top(moved / "proj" / "Top.FCStd", "moved")
    after = snapshot(top2, asm, session2)
    for key in ("occurrences", "joints", "grounded", "bom", "dof", "classification", "configs"):
        check(before[key] == after[key], "relocated reopen keeps %s" % key,
              "" if before[key] == after[key] else "%s != %s" % (before[key], after[key]))
    check(not [o for o in top2.Objects if o.TypeId == "App::Link" and o.LinkedObject is None],
          "no occurrence is unresolved after the move")
    solved = session2.run("CAD.ASSEMBLY.SOLVE", assembly=asm)
    check(solved.succeeded, "the relocated assembly solves")
    refs2 = session2.payload(session2.run("DOC.REFERENCES.QUERY"), "document_references")
    check(refs2["unresolved"] == 0, "the relocated top reports no unresolved reference")
    close_all()

    # ---------------------------------------------------------------- 2. flatten, affixes, collision
    print("2. flatten with prefix/suffix and a collision")
    flat_src = root / "flat"
    (flat_src / "x").mkdir(parents=True)
    (flat_src / "y").mkdir(parents=True)
    shutil.copy(moved / "proj" / "parts" / "PartA.FCStd", flat_src / "x" / "Same.FCStd")
    shutil.copy(moved / "proj" / "parts" / "PartB.FCStd", flat_src / "y" / "Same.FCStd")
    ftop = FoamApp.newDocument("FlatTop")
    ftop.saveAs(str(flat_src / "FlatTop.FCStd"))
    fa = FoamApp.openDocument(str(flat_src / "x" / "Same.FCStd"))
    fb = FoamApp.openDocument(str(flat_src / "y" / "Same.FCStd"))
    fs = Session(ftop, "flat")
    fasm = fs.run("CAD.ASSEMBLY.CREATE", name="FlatAsm").created[0].identifier
    fs.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=fasm, source="BoxA", source_document=fa.Name, name="FromX")
    fs.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=fasm, source="BoxB", source_document=fb.Name, name="FromY")
    ftop.save()
    fm = fs.payload(fs.run("DOC.PACK_AND_GO", target=str(root / "flatpack"), flatten=True, prefix="job_", suffix="_r2"),
                    "pack_and_go")
    names = sorted(p.name for p in (root / "flatpack").iterdir() if p.suffix == ".FCStd")
    check(names == ["job_FlatTop_r2.FCStd", "job_Same_r2.FCStd", "job_Same_r2_2.FCStd"],
          "flatten + prefix/suffix + collision numbering", str(names))
    check(fm["summary"]["renamed"] == 3, "all three files are reported renamed", json.dumps(fm["summary"]))
    close_all()
    moved_flat = root / "elsewhere_flat"
    shutil.move(str(root / "flatpack"), str(moved_flat))
    ft2, fs2 = open_top(moved_flat / "job_FlatTop_r2.FCStd", "flat2")
    links = {o.Name: (o.LinkedObject.Name, o.LinkedObject.Document.Label) for o in ft2.Objects if o.TypeId == "App::Link"}
    check(links == {"FromX": ("BoxA", "job_Same_r2"), "FromY": ("BoxB", "job_Same_r2_2")},
          "the flattened, renamed, moved pack reopens with each link on the right part (a document label follows its file name)", str(links))
    close_all()

    # ---------------------------------------------------------------- 3. missing-file variant
    print("3. missing file: report, partial pack, locate")
    src2 = root / "src2"
    lost = src2 / "proj" / "parts" / "PartB.FCStd"
    lost.unlink()
    mtop, ms = open_top(src2 / "proj" / "Top.FCStd", "miss")
    open_names = [d.Label for d in FoamApp.listDocuments().values()]
    check("PartB" not in open_names, "the document opens without the lost file", str(open_names))
    q = ms.payload(ms.run("DOC.REFERENCES.QUERY"), "document_references")
    rows = sorted((r["owner"], r["name"], r["reason"], os.path.basename(r["expected_path"])) for r in q["references"])
    check(rows == [("B_1", "BoxB", "file_missing", "PartB.FCStd"), ("B_2", "BoxB", "file_missing", "PartB.FCStd")],
          "the query names both occurrences, the last-known object and the expected file", str(rows))
    check(all(os.path.normcase(r["expected_path"]) == os.path.normcase(str(lost)) for r in q["references"]),
          "the expected path is the full path of the lost file")
    mp = ms.payload(ms.run("DOC.PACK_AND_GO", target=str(root / "pack_missing")), "pack_and_go")
    check(mp["summary"]["copied"] == 3 and mp["summary"]["missing"] == 1,
          "the pack completes: 3 files copied, 1 missing", json.dumps(mp["summary"]))
    hole = mp["missing"][0]
    check(hole["source"].endswith("PartB.FCStd")
          and sorted(r["owner"] for r in hole["referenced_by"]) == ["B_1", "B_2"],
          "the manifest names the missing file and both occurrences that referenced it", json.dumps(hole)[:300])
    check((root / "pack_missing" / "proj" / "parts" / "PartA.FCStd").exists()
          and (root / "pack_missing" / "lib" / "PartC.FCStd").exists(), "the files that exist were packed")
    again = ms.run("DOC.PACK_AND_GO", ok=False, target=str(root / "pack_missing"))
    check("overwrite" in again.message, "packing into a used folder is refused with an actionable message", again.message[:120])
    over = ms.run("DOC.PACK_AND_GO", ok=False, target=str(src2 / "proj"), flatten=True, overwrite=True)
    check("overwrite the source" in over.message and (src2 / "proj" / "Top.FCStd").exists(),
          "a target that would overwrite a source is refused", over.message[:140])
    close_all()

    # the packed copy reports the same hole; drop the file into the folder it names and it is whole again
    pm, pms = open_top(root / "pack_missing" / "proj" / "Top.FCStd", "pm")
    pq = pms.payload(pms.run("DOC.REFERENCES.QUERY"), "document_references")
    check(sorted(r["owner"] for r in pq["references"]) == ["B_1", "B_2"],
          "the packed copy reports the same two unresolved links")
    close_all()

    # locate: one link by file, the other by folder search
    mtop, ms = open_top(src2 / "proj" / "Top.FCStd", "locate")
    replacement_dir = root / "found_it" / "somewhere"
    replacement_dir.mkdir(parents=True)
    shutil.copy(moved / "proj" / "parts" / "PartB.FCStd", replacement_dir / "PartB.FCStd")
    one = ms.payload(ms.run("DOC.REFERENCES.LOCATE", object="B_1", path=str(replacement_dir / "PartB.FCStd")),
                     "document_references_located")
    check([c["owner"] for c in one["changed"]] == ["B_1"], "Locate re-points the chosen link by file", json.dumps(one)[:200])
    q1 = ms.payload(ms.run("DOC.REFERENCES.QUERY"), "document_references")
    check([r["owner"] for r in q1["references"]] == ["B_2"], "one unresolved link is left", str(q1["references"]))
    allfound = ms.payload(ms.run("DOC.REFERENCES.LOCATE", path=str(root / "found_it")), "document_references_located")
    check([c["owner"] for c in allfound["changed"]] == ["B_2"], "Locate Folder finds the other by its file name",
          json.dumps(allfound)[:200])
    nothing = ms.run("DOC.REFERENCES.LOCATE", ok=False, path=str(root / "found_it"))
    check("no unresolved" in nothing.message, "locate with nothing to repair is refused", nothing.message[:100])
    mtop.save()
    healed = snapshot(mtop, asm, ms)
    for key in ("occurrences", "joints", "grounded", "bom", "dof", "classification", "configs"):
        check(before[key] == healed[key], "after Locate + save the document has its original %s" % key,
              "" if before[key] == healed[key] else "%s != %s" % (before[key], healed[key]))
    check(not ms.payload(ms.run("DOC.REFERENCES.QUERY"), "document_references")["references"],
          "the saved, repaired document has no unresolved reference")
    close_all()
    undo_doc, us = open_top(src2 / "proj" / "Top.FCStd", "reopen")
    check(not us.payload(us.run("DOC.REFERENCES.QUERY"), "document_references")["references"],
          "the repair survives a reopen from disk")
    close_all()

    # ---------------------------------------------------------------- 3b. part configurations (BUG-720)
    print("3b. part configurations travel with the pack and are verified")
    from foamcad.cad.pack_and_go import scan_configurations
    from foamcad.facade import Quantity
    from foamcad.param import register_all as register_param

    cfg_root = root / "cfg"
    cfg_root.mkdir()
    cfg_doc = FoamApp.newDocument("CfgPart")
    cfg_box = cfg_doc.addObject("Part::Box", "Blk")
    cfg_doc.recompute()
    cfg_doc.saveAs(str(cfg_root / "CfgPart.FCStd"))
    cfg = Session(cfg_doc, "cfg")
    register_param(cfg.facade)
    cfg.run("PARAM.REGISTER", name="Length", value=Quantity(10.0, "mm"), minimum=Quantity(1.0, "mm"))
    cfg.run("PARAM.CONFIG.ADD", name="Short", values={"length": Quantity(10.0, "mm")})
    cfg.run("PARAM.CONFIG.ADD", name="Long", values={"length": Quantity(30.0, "mm")})
    from foamcad.revision.persistence import save_to_document as save_metadata
    save_metadata(cfg_doc, cfg.facade._regions)  # the metadata property is what the GUI writes on save
    cfg_doc.save()
    plan_cfg = cfg.payload(cfg.run("DOC.PACK_AND_GO", target=str(root / "cfgplan"), dry_run=True), "pack_and_go")
    check(plan_cfg["summary"]["configurations"] == 2 and plan_cfg["summary"]["configuration_problems"] == 0,
          "the plan counts the 2 configurations and no problem", json.dumps(plan_cfg["summary"]))
    packed_cfg = cfg.payload(cfg.run("DOC.PACK_AND_GO", target=str(root / "cfgpack")), "pack_and_go")
    entry = packed_cfg["files"][0]
    check(entry.get("configurations_verified") is True and packed_cfg["summary"]["configurations"] == 2,
          "the copy is verified to carry both configurations", json.dumps(packed_cfg["summary"]))
    copy_scan = scan_configurations(entry["target"], ["Blk"])
    check([c["name"] for c in copy_scan["configurations"]] == ["Short", "Long"]
          and copy_scan["configurations"][1]["values"] == 1 and not copy_scan["problems"],
          "the packed document holds Short and Long, each setting Length", str(copy_scan["configurations"]))
    close_all()

    # ---------------------------------------------------------------- 4. declared gaps
    print("4. declared gaps")
    print("  [LIMIT] configurations are verified per document (count and content), not per configuration "
          "rebuild: the pack does not activate each configuration in the copy")
    print("  [KNOWN-GAP] only XLink references are followed: images, STEP/DXF files, drawing templates and "
          "spreadsheet links outside App::Link are neither collected nor reported")
    print("  [KNOWN-GAP] the pack copies the saved files; unsaved edits in the open document are not included "
          "(the operation warns)")

    out = os.environ.get("FOAMCAD_Q15_OUT")
    if out:
        out = Path(out)
        if out.is_dir():  # run_checks passes its output folder
            out = out / "q15_numbers.json"
        out.write_text(json.dumps(_numbers, indent=2, default=str), encoding="utf-8")
    shutil.rmtree(root, ignore_errors=True)
    print("=" * 72)
    if _failures:
        print("Q15 CHECK: FAILED (%d)" % len(_failures))
        for f in _failures:
            print("  - " + f)
        return 1
    print("Q15 CHECK: ALL CHECKS PASSED")
    return 0


def check_missing(path):
    from foamcad.cad import pack_and_go
    return pack_and_go.missing_references(path)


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
