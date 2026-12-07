# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2722: a loft that OpenCascade builds wrong from degenerate sections is never reported valid, whoever made it.

Only CAD.LOFT's plain path ran the section pre-check (cad/loft_precheck.py). Every other way to a loft is checked
here, over the MCP server as an outside client calls it:

- a document that already holds raw ``Part::Loft`` features (a section of no size; a section behind its neighbour),
  a boolean built on one, and PartDesign ``AdditiveLoft`` / ``SubtractiveLoft`` features with a section of no size:
  ``document_inspect`` reports them (and what is built on them) ``valid: false`` with ``degenerate_loft`` in
  ``failed_checks`` and a ``loft_fault`` naming the loft and the pre-check code; ``model_rebuild`` reports the result
  bodies built on them invalid; sound lofts stay valid;
- a parameter that shrinks a section of a sound raw loft to no size: ``model_rebuild`` and PARAM.REGENERATE refuse,
  and the document is left as it was;
- CAD.LOFT's other builders (``thin``, ``seams``) and CAD.BOUNDARY.BOSS over a section of no size: refused with
  LOFT_SECTION_DEGENERATE;
- an edit of a section of an existing loft that collapses it (CAD.SKETCH.GEOMETRY.REPLACE, CAD.FEATURE.SET,
  CAD.FEATURE.EDIT of a property or re-attaching a section): refused and the loft untouched, or with
  ``on_failure: mark`` kept as an error state that is not valid until the section is given its size back.

Run with FoamCADCmd (run_checks.py --filter bug2722). Judged by [PASS]/[FAIL] lines; writes its record to
BUG2722_EVIDENCE (a file path) when set.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import FoamApp
import Part

try:
    import foamcad  # noqa: F401 - the build's copy, when FoamCADCmd has it on the path
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

fails, records = [], []


def check(label, ok, detail=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, json.dumps(detail, default=str)[:500]), flush=True)
    records.append({"check": label, "pass": bool(ok), "detail": json.dumps(detail, default=str)[:3000]})
    ok or fails.append(label)
    return ok


def build_model(path):
    doc = FoamApp.newDocument("B2722")
    vec = FoamApp.Vector

    def rect(name, z, side):
        h = side / 2.0
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = Part.makePolygon([vec(-h, -h, z), vec(h, -h, z), vec(h, h, z), vec(-h, h, z), vec(-h, -h, z)])
        return obj

    def loft(name, sections):
        obj = doc.addObject("Part::Loft", name)
        obj.Sections, obj.Solid = sections, True
        return obj

    loft("Sound", [rect("a0", 0, 20), rect("a1", 30, 15), rect("a2", 60, 10)])
    zero = loft("ZeroMid", [rect("b0", 0, 20), rect("b1", 30, 1e-6), rect("b2", 60, 20)])
    loft("Behind", [rect("d0", 0, 20), rect("d1", 30, 15), rect("d2", 20, 10), rect("d3", 50, 10)])
    block = doc.addObject("Part::Box", "Block")
    block.Length, block.Width, block.Height = 40, 40, 60
    block.Placement.Base = vec(-20, -20, 0)
    cut = doc.addObject("Part::Cut", "CutOnZero")
    cut.Base, cut.Tool = block, zero

    # A sound raw loft whose middle section a parameter drives.
    circles = []
    for index, (radius, z) in enumerate(((10.0, 0.0), (8.0, 30.0), (6.0, 60.0))):
        circle = doc.addObject("Part::Circle", f"C{index}")
        circle.Radius = radius
        circle.Placement.Base = vec(100, 0, z)
        circles.append(circle)
    loft("Driven", circles)

    # PartDesign lofts over sketches; the middle section has no size.
    def sketch(body, name, z, side, at=0.0):
        sk = body.newObject("Sketcher::SketchObject", name)
        sk.Placement = FoamApp.Placement(vec(at, 100, z), FoamApp.Rotation())
        h = side / 2.0
        corners = [vec(-h, -h, 0), vec(h, -h, 0), vec(h, h, 0), vec(-h, h, 0)]
        for k in range(4):
            sk.addGeometry(Part.LineSegment(corners[k], corners[(k + 1) % 4]), False)
        return sk

    body = doc.addObject("PartDesign::Body", "BodyAdd")
    add = body.newObject("PartDesign::AdditiveLoft", "PDAdd")
    add.Profile = sketch(body, "pa0", 0, 20)
    add.Sections = [sketch(body, "pa1", 30, 1e-6), sketch(body, "pa2", 60, 20)]

    sound_body = doc.addObject("PartDesign::Body", "BodySound")
    sound = sound_body.newObject("PartDesign::AdditiveLoft", "PDSound")
    sound.Profile = sketch(sound_body, "ps0", 0, 20, 200)
    sound.Sections = [sketch(sound_body, "ps1", 30, 15, 200), sketch(sound_body, "ps2", 60, 10, 200)]

    sub_body = doc.addObject("PartDesign::Body", "BodySub")
    base = sub_body.newObject("PartDesign::AdditiveBox", "PDBase")
    base.Length, base.Width, base.Height = 40, 40, 60
    base.Placement.Base = vec(280, 80, 0)
    sub = sub_body.newObject("PartDesign::SubtractiveLoft", "PDSub")
    sub.Profile = sketch(sub_body, "pb0", 0, 20, 300)
    sub.Sections = [sketch(sub_body, "pb1", 30, 1e-6, 300), sketch(sub_body, "pb2", 60, 20, 300)]

    doc.recompute()
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)


def main():
    work = Path(tempfile.mkdtemp(prefix="b2722-"))
    build_model(work / "model.FCStd")
    sys.argv = ["mcp_entry.py", "--document", str(work / "model.FCStd"), "--checkpoints", str(work / "cp")]
    from foamcad.agent import mcp
    from foamcad.agent.codec import OutputRef, encode
    from foamcad.facade import Quantity

    server = mcp.Server(mcp._service_from_arguments())
    ident = [0]

    def call(tool, **arguments):
        ident[0] += 1
        reply = json.loads(json.dumps(server.dispatch({"jsonrpc": "2.0", "id": ident[0], "method": "tools/call",
                                                       "params": {"name": tool, "arguments": arguments}}),
                                      default=str))
        result = reply.get("result", {})
        return (not result.get("isError") and "error" not in reply), result.get("structuredContent", reply)

    def revision():
        return call("workflow_state")[1]["revision"]

    def step(command_id, step_id, **params):
        return {"command_id": command_id, "schema_version": 1, "step_id": step_id, "params": encode(params)}

    def run(name, steps):
        rev = revision()
        ok, put = call("workflow_put", name=name, steps=steps, expected_revision=rev)
        if not ok:
            return False, put
        return call("workflow_run", name=name, expected_revision=revision())

    def objects():
        return {o["id"]: o for o in call("document_inspect")[1]["objects"]}

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    server.dispatch({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "b2722", "version": "1"}}})

    def brief(entry):
        return {k: entry.get(k) for k in ("valid", "failed_checks", "loft_fault", "state", "invalid_since",
                                          "volume_mm3")}

    def wrong(entry, code, loft):
        """Reported not valid, for the loft's own reason (or because its recompute failed)."""
        if entry.get("valid") is not False and "recompute_failed" not in (entry.get("failed_checks") or ()):
            return False
        if "recompute_failed" in (entry.get("failed_checks") or ()):
            return True
        fault = entry.get("loft_fault") or {}
        return ("degenerate_loft" in entry["failed_checks"] and fault.get("code") == code
                and fault.get("loft") == loft and (entry.get("geometry") or {}).get("valid") is False)

    # ---------------------------------------------------------------- lofts the document already holds
    seen = objects()
    check("fixture: the raw lofts OCC built are solids (the wrong-valid case, not a recompute failure)",
          all(seen[n].get("solids") == 1 and not seen[n].get("state") for n in ("Sound", "ZeroMid", "Behind",
                                                                                 "Driven")),
          {n: brief(seen[n]) for n in ("Sound", "ZeroMid", "Behind", "Driven")})
    check("document_inspect: sound raw lofts are valid with no failed check",
          all(seen[n].get("valid") is True and seen[n].get("failed_checks") == [] and "loft_fault" not in seen[n]
              for n in ("Sound", "Driven")), {n: brief(seen[n]) for n in ("Sound", "Driven")})
    check("document_inspect: raw Part::Loft over a section of no size is invalid (degenerate_loft, "
          "LOFT_SECTION_DEGENERATE)", wrong(seen["ZeroMid"], "LOFT_SECTION_DEGENERATE", "ZeroMid"),
          brief(seen["ZeroMid"]))
    check("document_inspect: raw Part::Loft with a section behind its neighbour is invalid (LOFT_STATION_SPACING)",
          wrong(seen["Behind"], "LOFT_STATION_SPACING", "Behind"), brief(seen["Behind"]))
    check("document_inspect: a boolean built on the wrong loft is invalid, since that loft",
          wrong(seen["CutOnZero"], "LOFT_SECTION_DEGENERATE", "ZeroMid")
          and seen["CutOnZero"].get("invalid_since") == "ZeroMid", brief(seen["CutOnZero"]))
    check("document_inspect: the untouched box under that boolean stays valid",
          seen["Block"].get("valid") is True and seen["Block"].get("failed_checks") == [], brief(seen["Block"]))
    check("document_inspect: PartDesign AdditiveLoft over a section of no size is not valid",
          wrong(seen["PDAdd"], "LOFT_SECTION_DEGENERATE", "PDAdd"), brief(seen["PDAdd"]))
    check("document_inspect: its Body is not valid either",
          wrong(seen["BodyAdd"], "LOFT_SECTION_DEGENERATE", "PDAdd"), brief(seen["BodyAdd"]))
    check("document_inspect: PartDesign SubtractiveLoft over a section of no size is not valid",
          wrong(seen["PDSub"], "LOFT_SECTION_DEGENERATE", "PDSub"), brief(seen["PDSub"]))
    check("document_inspect: a sound PartDesign AdditiveLoft and its Body are valid",
          all(seen[n].get("valid") is True and seen[n].get("failed_checks") == [] for n in ("PDSound", "BodySound")),
          {n: brief(seen[n]) for n in ("PDSound", "BodySound")})

    # ---------------------------------------------------------------- a parameter that collapses a section
    ok, setup = run("setup", [
        step("PARAM.REGISTER", "reg", name="mid radius", value=mm(8.0), maximum=mm(50.0)),
        step("PARAM.BIND.PROPERTY", "bind", parameter="mid_radius", object="C1", property="Radius")])
    check("the middle section's radius is a parameter", ok and setup.get("ok"), setup if not (ok and setup.get("ok"))
          else "")
    ok, built = call("model_rebuild", values={"mid_radius": 7.0}, expected_revision=revision(),
                     export={"format": "stl", "path": str(work / "out.stl"), "objects": ["Sound", "Driven"]})
    check("model_rebuild: a sound change of the section builds, valid", ok and built.get("valid") is True
          and all(o.get("valid") for o in built.get("per_object", [])), built)
    ok, whole = call("model_rebuild", values={"mid_radius": 7.5}, expected_revision=revision())
    per = {o["name"]: o for o in whole.get("per_object", [])}
    check("model_rebuild: result bodies that are, or are built on, a wrong loft are per_object valid=false",
          ok and whole.get("valid") is False and all(n in per and per[n].get("valid") is False
                                                     and per[n].get("loft_fault", {}).get("loft") == loft
                                                     for n, loft in (("Behind", "Behind"), ("CutOnZero", "ZeroMid"))),
          {n: {k: per.get(n, {}).get(k) for k in ("valid", "error", "loft_fault")} for n in ("Behind", "CutOnZero")})
    check("model_rebuild: the sound lofts are per_object valid=true",
          all(per.get(n, {}).get("valid") is True for n in ("Sound", "Driven")),
          {n: per.get(n, {}).get("valid") for n in ("Sound", "Driven")})

    start_rev, before = revision(), objects()["Driven"]
    ok, shrunk = call("model_rebuild", values={"mid_radius": 1e-6}, expected_revision=start_rev,
                      export={"format": "stl", "path": str(work / "bad.stl"), "objects": ["Driven"]})
    check("model_rebuild: shrinking the section to no size is not valid, names the loft and exports nothing",
          shrunk.get("valid") is False and (shrunk.get("error") or {}).get("object") == "Driven"
          and (shrunk.get("error") or {}).get("domain_code") == "LOFT_SECTION_DEGENERATE"
          and not os.path.isfile(work / "bad.stl"), shrunk)
    after = objects()["Driven"]
    check("model_rebuild: the refused change left the loft and the revision as they were",
          revision() == start_rev and after.get("volume_mm3") == before.get("volume_mm3")
          and after.get("valid") is True, {"before": brief(before), "after": brief(after)})
    ok, regen = run("regen", [step("PARAM.REGENERATE", "regen", values={"mid_radius": mm(1e-6)})])
    error = regen.get("error") or {}
    check("PARAM.REGENERATE: the same change is refused as LOFT_SECTION_DEGENERATE on the loft",
          regen.get("ok") is False and error.get("code") == "LOFT_SECTION_DEGENERATE"
          and error.get("object") == "Driven", error or regen)
    check("PARAM.REGENERATE: the loft is still the sound one",
          objects()["Driven"].get("volume_mm3") == before.get("volume_mm3"), brief(objects()["Driven"]))

    # ---------------------------------------------------------------- facade builders other than plain CAD.LOFT
    def rect(name, z, side, at=400.0):
        h = side / 2.0
        points = [(at - h, -h), (at + h, -h), (at + h, h), (at - h, h)]
        out = [step("CAD.SKETCH.CREATE", name, name=name, station={"axis": "Z", "offset": mm(z)})]
        for i in range(4):
            a, b = points[i], points[(i + 1) % 4]
            out.append(step("CAD.SKETCH.GEOMETRY.CREATE", f"{name}_l{i}", sketch=OutputRef(name), geometry="line",
                            start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])]))
        return out

    def refused(result, code):
        error = result.get("error") or {}
        return result.get("ok") is False and error.get("code") == code

    ok, sections = run("sections", rect("TA", 0, 20) + rect("TB", 30, 1e-6) + rect("TC", 60, 20)
                       + rect("GA", 0, 20, 500) + rect("GB", 30, 15, 500) + rect("GC", 60, 10, 500))
    check("section sketches for the facade paths", ok and sections.get("ok"), sections.get("error"))
    names = set(objects())
    for label, extra in (("thin", {"thin": mm(1.0)}),
                         ("seams", {"seams": ["TA.Vertex1", "TB.Vertex1", "TC.Vertex1"]})):
        ok, result = run(f"loft_{label}", [step("CAD.LOFT", "loft", name=f"L{label}", sections=["TA", "TB", "TC"],
                                                **extra)])
        check(f"CAD.LOFT {label}: a section of no size is refused as LOFT_SECTION_DEGENERATE",
              refused(result, "LOFT_SECTION_DEGENERATE"), result.get("error") or result)
    ok, result = run("boss", [step("CAD.BOUNDARY.BOSS", "boss", name="Boss", sections=["TA", "TB", "TC"])])
    check("CAD.BOUNDARY.BOSS sections: a section of no size is refused as LOFT_SECTION_DEGENERATE",
          refused(result, "LOFT_SECTION_DEGENERATE"), result.get("error") or result)
    check("the refused builders left no object behind", set(objects()) == names, sorted(set(objects()) - names))

    # ---------------------------------------------------------------- an edit that collapses a section of a loft
    ok, good = run("good", [step("CAD.LOFT", "loft", name="Good", sections=["GA", "GB", "GC"])])
    check("a sound CAD.LOFT builds", ok and good.get("ok"), good.get("error"))
    sound = objects().get("Good", {})
    check("document_inspect: the CAD.LOFT loft is valid", sound.get("valid") is True
          and sound.get("failed_checks") == [], brief(sound))
    tiny = [(500 - 5e-7, -5e-7), (500 + 5e-7, -5e-7), (500 + 5e-7, 5e-7), (500 - 5e-7, 5e-7)]
    items = [dict(geometry="line", start=[mm(tiny[i][0]), mm(tiny[i][1])],
                  end=[mm(tiny[(i + 1) % 4][0]), mm(tiny[(i + 1) % 4][1])]) for i in range(4)]
    rev = revision()
    ok, edit = run("collapse", [step("CAD.SKETCH.GEOMETRY.REPLACE", "replace", sketch="GB", geometry=[0, 1, 2, 3],
                                     items=items)])
    check("CAD.SKETCH.GEOMETRY.REPLACE collapsing a section of a loft is refused as LOFT_SECTION_DEGENERATE",
          refused(edit, "LOFT_SECTION_DEGENERATE"), edit.get("error") or edit)
    still = objects().get("Good", {})
    check("the refused edit left the loft as it was (same volume, valid)",
          still.get("volume_mm3") == sound.get("volume_mm3") and still.get("valid") is True, brief(still))

    # ---------------------------------------------------------------- property and history edits of a section
    driven = objects()["Driven"]
    ok, result = run("set", [step("CAD.FEATURE.SET", "set", object="C1", property="Radius", value=mm(1e-6))])
    check("CAD.FEATURE.SET shrinking a section of a raw loft to no size is refused as LOFT_SECTION_DEGENERATE",
          refused(result, "LOFT_SECTION_DEGENERATE") and (result.get("error") or {}).get("object") == "Driven",
          result.get("error") or result)
    ok, result = run("edit_refuse", [step("CAD.FEATURE.EDIT", "edit", object="C1", property="Radius",
                                          value=mm(1e-6), on_failure="refuse")])
    check("CAD.FEATURE.EDIT on_failure=refuse: the same edit is refused, naming the loft and the section",
          result.get("ok") is False and "Driven" in str((result.get("error") or {}).get("message"))
          and "no size" in str((result.get("error") or {}).get("message")), result.get("error") or result)
    ok, result = run("reattach", [step("CAD.FEATURE.EDIT", "edit", object="Good", reattach_property="Sections",
                                       reattach_replace="GB", reattach_to="TB", on_failure="refuse")])
    check("CAD.FEATURE.EDIT re-attaching a loft section to one of no size is refused",
          result.get("ok") is False and "no size" in str((result.get("error") or {}).get("message")),
          result.get("error") or result)
    now = objects()
    check("the refused edits left both lofts as they were (same volume, valid)",
          all(now[n].get("volume_mm3") == was.get("volume_mm3") and now[n].get("valid") is True
              for n, was in (("Driven", driven), ("Good", sound))), {n: brief(now[n]) for n in ("Driven", "Good")})
    ok, result = run("edit_mark", [step("CAD.FEATURE.EDIT", "edit", object="C1", property="Radius", value=mm(1e-6))])
    marked = objects()["Driven"]
    check("CAD.FEATURE.EDIT on_failure=mark: the edit is kept and the loft is an error state, not valid",
          result.get("ok") is True and (marked.get("feature_state") or {}).get("kind") == "error"
          and (marked.get("valid") is not True or marked.get("failed_checks")),
          {**brief(marked), "feature_state": marked.get("feature_state")})
    ok, result = run("edit_repair", [step("CAD.FEATURE.EDIT", "edit", object="C1", property="Radius", value=mm(7.5)),
                                     step("CAD.FEATURE.EDIT", "retry", object="Driven")])
    repaired = objects()["Driven"]
    check("CAD.FEATURE.EDIT giving the section its size back, then retrying the loft, repairs it (valid again)",
          result.get("ok") is True and repaired.get("valid") is True and repaired.get("failed_checks") == []
          and not repaired.get("feature_state") and repaired.get("volume_mm3") == driven.get("volume_mm3"),
          {**brief(repaired), "feature_state": repaired.get("feature_state")})

    if os.environ.get("BUG2722_EVIDENCE"):
        Path(os.environ["BUG2722_EVIDENCE"]).write_text(json.dumps({"fails": fails, "checks": records}, indent=1))
    print("bug2722_loft_validity: %d pass, %d fail" % (len(records) - len(fails), len(fails)), flush=True)
    if fails:
        raise SystemExit(1)


main()
