# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q13 qualification: STEP nested/repeated assembly, names, colours, placement, mixed units (IO-3/4, CR-14).

Plan III.7, Q13: "STEP nested/repeated assembly with names, colours, placement and mixed source units
->  independent-consumer comparison of supported attributes plus geometry; limitations/loss report".

step_roundtrip_check is the Q13-lite. This check is the harder one:

  * FOUR source files in four declared units (mm, cm, m, inch), each imported through
    DOC.IMPORT.STEP and verified against hand-written volumes (unit conversion is the thing tested);
  * THREE nesting levels (Machine / Sub / Bracket-with-Pin), a sub-assembly used TWICE through links
    at general (non-axis-aligned) rotations, so six solids come from four source parts;
  * the exported STEP is judged against EXPECTATIONS COMPUTED HERE (placement composed by hand with
    plain Placement multiplication, volumes in closed form), not only against the document snapshot;
    the independent reader (Part.read + Part 21 text) must contain exactly that multiset of
    (volume, bbox) solids, and the XDE reader the same names and colours;
  * negative cases: unsupported attributes appear in the loss report and the result is never
    called lossless; a renamed product and a recoloured face are mismatches; a truncated file is
    refused by the readers rather than compared.

Stated limit, repeated from step_compare: both readers are OCCT. No non-OCCT STEP consumer is
installed, so "independent" means "independent of the writer's own document path", not of OCCT.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Placement, Rotation, Vector as V  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cad import step_compare  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.prep.handlers import set_file_colours, set_file_face_names  # noqa: E402
from foamcad.publish.handlers import EXCHANGE_UNITS, step_writer_converts  # noqa: E402
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list = []
_n = [0]


def check(name, ok, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, (" -- %s" % detail) if detail else ""))
    if not ok:
        _failures.append(name)


def session(label):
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
                                 idempotency_key="q13-%d" % _n[0], params=params))
    return doc, run


def write_in_unit(shape, path, unit):
    """*shape* is already in *unit*. OCCT 7 labels the numbers with the unit; OCCT 8 rescales them,
    so the shape is pre-scaled to keep the written numbers as given."""
    if step_writer_converts():
        shape = shape.copy()
        shape.scale(EXCHANGE_UNITS[unit])
    previous = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part/STEP").GetString("Unit", "")
    Part.setStaticValue("write.step.unit", unit)
    try:
        shape.exportStep(path)
    finally:
        Part.setStaticValue("write.step.unit", previous or "MM")


def report_of(result):
    return next(a.payload for a in result.artifacts if a.kind == "import_report")


def close(a, b, rel=1e-5, ab=1e-6):
    return abs(a - b) <= max(ab, rel * abs(b))


def main():
    out = tempfile.mkdtemp(prefix="q13_")

    # ---- four source parts in four units; expected size in mm is written by hand --------------------
    # (name, unit label for OCCT, expected unit string from the reader, shape in that unit, volume mm^3)
    parts = [
        ("Base", "MM", "mm", Part.makeBox(120, 60, 8), 120 * 60 * 8.0),
        ("Rail", "CM", "cm", Part.makeBox(10, 2, 1), 100 * 20 * 10.0),
        ("Spacer", "M", "m", Part.makeCylinder(0.008, 0.012), math.pi * 8 ** 2 * 12),
        ("Pin", "INCH", "inch", Part.makeCylinder(0.125, 1.0), math.pi * (0.125 * 25.4) ** 2 * 25.4),
    ]
    paths, reports = {}, {}
    doc, run = session("q13_src")
    objs = {}
    for name, label, unit, shape, vol in parts:
        path = os.path.join(out, name.lower() + ".step")
        write_in_unit(shape, path, label)
        paths[name] = path
        check("%s file declares %s" % (name, unit), step_compare.step_length_unit(path) == unit,
              str(step_compare.step_length_unit(path)))
        r = run("DOC.IMPORT.STEP", path=path)
        check("%s imports" % name, r.succeeded, r.message[:120])
        rep = report_of(r)
        obj = doc.getObject(rep["objects"][0])
        obj.Label = name
        objs[name] = obj
        check("%s converted to mm: volume %.4f" % (name, vol), close(obj.Shape.Volume, vol, 1e-9, 1e-6),
              "got %.6f" % obj.Shape.Volume)
        reports[name] = rep
    check("import reports each file's own unit",
          [reports[p[0]].get("file_unit") for p in parts] == [p[2] for p in parts],
          str([reports[p[0]].get("file_unit") for p in parts]))

    # ---- assembly: Machine / Sub x2 (links) / Bracket with Pin; rotations are general ----------------
    machine = doc.addObject("App::Part", "Machine"); machine.Label = "Machine"
    sub = doc.addObject("App::Part", "Sub"); sub.Label = "Sub"
    bracket = doc.addObject("App::Part", "Bracket"); bracket.Label = "Bracket"
    pl_sub = Placement(V(10, 5, 8), Rotation(V(0, 0, 1), 25))
    pl_bracket = Placement(V(30, 0, 0), Rotation(V(1, 1, 0), 40))
    pl_pin = Placement(V(4, 4, 2), Rotation(V(0, 1, 0), -15))
    pl_spacer = Placement(V(70, 20, 8), Rotation())
    pl_rail = Placement(V(5, 50, 8), Rotation(V(0, 0, 1), 90))
    sub.Placement, bracket.Placement = pl_sub, pl_bracket
    objs["Pin"].Placement = pl_pin
    objs["Spacer"].Placement = pl_spacer
    objs["Rail"].Placement = pl_rail
    machine.addObject(objs["Base"]); machine.addObject(sub)
    sub.addObject(objs["Rail"]); sub.addObject(objs["Spacer"]); sub.addObject(bracket)
    bracket.addObject(objs["Pin"])
    # the whole Sub again, at a second general placement, through a link
    link_pl = Placement(V(-20, 30, 40), Rotation(V(1, 2, 3), 70))
    link = doc.addObject("App::Link", "SubB"); link.LinkedObject = sub; link.Label = "SubB"; link.Placement = link_pl
    machine.addObject(link)
    set_file_colours(objs["Base"], [(0.8, 0.1, 0.1, 1.0)] * len(objs["Base"].Shape.Faces))
    nf = len(objs["Pin"].Shape.Faces)
    set_file_colours(objs["Pin"], [(0.0, 0.0, 1.0, 1.0)] + [(0.0, 0.6, 0.0, 1.0)] * (nf - 1))
    set_file_face_names(objs["Pin"], ["pin_end"] + [""] * (nf - 1))
    doc.recompute()

    # ---- expectations computed by hand, never read from a reader ----------------------------------------
    def world_bbox(part, placement_chain):
        shape = part.Shape.copy()
        shape.Placement = FoamApp.Placement()
        total = FoamApp.Placement()
        for p in placement_chain:
            total = total.multiply(p)
        shape.Placement = total
        b = shape.BoundBox
        return shape.Volume, (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)

    # An App::Link with LinkTransform=False (the default) REPLACES the linked part's own placement with the
    # link's placement; the part's children keep theirs. That is FoamCAD's documented link semantics and
    # is the model written down here, independent of any reader.
    expected = []
    for sub_pl in (pl_sub, link_pl):
        expected.append(world_bbox(objs["Rail"], [sub_pl, pl_rail]))
        expected.append(world_bbox(objs["Spacer"], [sub_pl, pl_spacer]))
        expected.append(world_bbox(objs["Pin"], [sub_pl, pl_bracket, pl_pin]))
    expected.append(world_bbox(objs["Base"], [FoamApp.Placement()]))

    check("hand-built expectation has 7 solids (Base + 2 x (Rail, Spacer, Pin))", len(expected) == 7, str(len(expected)))

    target = os.path.join(out, "machine.step")
    result = step_compare.compare_roundtrip([machine], target)
    xde, indep = result["xde"], result["independent"]
    for label, rep in (("XDE reader", xde), ("independent reader", indep)):
        check("%s: no mismatches against the document snapshot" % label, rep["ok"], str(rep["mismatches"][:3]))
        kinds = {l["attribute"] for l in rep["losses"]}
        check("%s: only declared losses (link labels)" % label, kinds <= {"instance_name"}, str(rep["losses"][:3]))
    check("XDE reader matched all 7 occurrences", xde["matched"] == 7, "matched %s" % xde["matched"])
    check("independent reader matched all 7 solids", indep["matched"] == 7, "matched %s" % indep["matched"])

    # the independent reader against the HAND expectation
    rd = step_compare.read_independent(target)
    got = sorted((round(s["volume"], 3), tuple(round(v, 3) for v in s["bbox"])) for s in rd["solids"])
    want = sorted((round(v, 3), tuple(round(c, 3) for c in b)) for v, b in expected)
    tol_ok = len(got) == len(want) and all(
        close(g[0], w[0], 1e-5, 1e-3) and all(abs(a - b) <= 1e-3 for a, b in zip(g[1], w[1]))
        for g, w in zip(got, want))
    check("independent reader holds exactly the hand-computed (volume, world bbox) multiset", tol_ok,
          "got %d solids vs %d expected; first mismatch %s" % (
              len(got), len(want),
              next(((g, w) for g, w in zip(got, want) if not (close(g[0], w[0], 1e-5, 1e-3)
                    and all(abs(a - b) <= 1e-3 for a, b in zip(g[1], w[1])))), "none")))
    text = step_compare.parse_step_text(Path(target).read_text("latin-1"))
    check("file length unit is mm", text["units"] == "mm", str(text["units"]))
    check("file carries the product names",
          {"Machine", "Sub", "Bracket", "Base", "Rail", "Spacer", "Pin"} <= set(text["products"]), str(text["products"]))
    check("repeats are assembly usages, not copies (one Pin, one Rail, one Spacer product)",
          all(text["products"].count(n) == 1 for n in ("Pin", "Rail", "Spacer")), str(text["products"]))
    check("nesting is in the file (>= 5 assembly usages: Machine>Base, Machine>Sub, Machine>Sub', Sub>Bracket...)",
          text["assembly_usages"] >= 5, str(text["assembly_usages"]))

    # ---- reimport through the facade ------------------------------------------------------------------
    doc2, run2 = session("q13_back")
    r = run2("DOC.IMPORT.STEP", path=target)
    check("reimport succeeds in structure mode", r.succeeded and report_of(r).get("import_mode") == "structure", r.message[:120])
    labels = {o.Label for o in doc2.Objects}
    check("reimport keeps names", {"Machine", "Sub", "Bracket", "Base", "Rail", "Spacer", "Pin"} <= labels, str(sorted(labels)))
    pins = [o for o in doc2.Objects if o.Label == "Pin" and o.isDerivedFrom("Part::Feature")]
    check("reimport: the repeated Pin is one shape instanced by links", len(pins) == 1 and
          len([o for o in doc2.Objects if o.isDerivedFrom("App::Link")]) >= 1,
          "%d Pin shapes, %d links" % (len(pins), len([o for o in doc2.Objects if o.isDerivedFrom("App::Link")])))
    if pins:
        q = lambda cols: [[round(c[i] * 255) for i in range(3)] for c in cols]  # noqa: E731
        check("reimport keeps the Pin's per-face colours", q(pins[0].FileColours) == q(objs["Pin"].FileColours))
        check("reimport keeps the Pin's face name", "FileFaceNames" in pins[0].PropertiesList
              and list(pins[0].FileFaceNames) == list(objs["Pin"].FileFaceNames))
    again = step_compare.compare_roundtrip([next(o for o in doc2.RootObjects if o.Label == "Machine")],
                                           os.path.join(out, "machine2.step"))
    check("second generation (export of the reimport) is lossless on the supported subset", again["ok"],
          str((again["xde"]["mismatches"] + again["independent"]["mismatches"])[:2]))

    # ---- negative cases ---------------------------------------------------------------------------------
    objs["Pin"].addProperty("App::PropertyString", "Layer", "Import", "Layer")
    objs["Pin"].Layer = "Pins"
    objs["Pin"].addProperty("App::PropertyColorList", "FileEdgeColours", "Import", "edge colours")
    objs["Pin"].FileEdgeColours = [(1.0, 0.0, 0.0, 1.0)] * len(objs["Pin"].Shape.Edges)
    link.addProperty("App::PropertyColorList", "FileColours", "Import", "instance colour")
    link.FileColours = [(1.0, 1.0, 0.0, 1.0)]
    neg = step_compare.compare_roundtrip([machine], os.path.join(out, "lossy.step"))
    kinds = {l["attribute"] for l in neg["xde"]["losses"] + neg["independent"]["losses"]}
    check("BUG-440/441: a layer, edge colours and a link colour override are carried (no loss)",
          kinds == set(), str(sorted(kinds)))
    check("carried attributes leave the result ok and lossless", neg["ok"] and neg["lossless"],
          str((neg["ok"], neg["lossless"])))

    text_src = Path(target).read_text("latin-1")
    bad_path = os.path.join(out, "renamed.step")
    Path(bad_path).write_text(text_src.replace("PRODUCT('Rail'", "PRODUCT('Raxl'", 1), "latin-1")
    bad = step_compare.compare_roundtrip([machine], bad_path, write=False)
    attrs = [m["attribute"] for m in bad["xde"]["mismatches"] + bad["independent"]["mismatches"]]
    check("a renamed product is a mismatch", not bad["ok"] and "name" in attrs, str(attrs))

    if "DRAUGHTING_PRE_DEFINED_COLOUR('red')" in text_src or "COLOUR_RGB" in text_src:
        import re
        recol = re.sub(r"COLOUR_RGB\('',[0-9.eE+-]+,[0-9.eE+-]+,[0-9.eE+-]+\)", "COLOUR_RGB('',0.,1.,0.)", text_src, count=1)
        recol_path = os.path.join(out, "recoloured.step")
        Path(recol_path).write_text(recol, "latin-1")
        bad = step_compare.compare_roundtrip([machine], recol_path, write=False)
        check("a recoloured face is a colour mismatch", any(m["attribute"] == "colours" for m in bad["xde"]["mismatches"]),
              str([m["attribute"] for m in bad["xde"]["mismatches"]]))
    else:
        check("the file carries colour entities to tamper with", False, "no COLOUR_RGB in the file")

    trunc_path = os.path.join(out, "truncated.step")
    Path(trunc_path).write_text(text_src[: len(text_src) // 2], "latin-1")
    try:
        res = step_compare.compare_roundtrip([machine], trunc_path, write=False)
        refused = not res["ok"]
        detail = "compared as ok=%s" % res["ok"]
    except Exception as exc:  # a reader refusing the file is the expected outcome
        refused, detail = True, "reader refused: %s" % type(exc).__name__
    check("a truncated file is refused or fails the comparison, never passes", refused, detail)

    print("\n%s: %d failure(s)" % ("FAIL" if _failures else "PASS", len(_failures)))
    return 1 if _failures else 0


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
