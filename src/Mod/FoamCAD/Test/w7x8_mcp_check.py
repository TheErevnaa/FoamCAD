# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X8: the lane J MCP defects over a real MCP server (FoamCADCmd; run_checks.py --filter w7x8_mcp).

BUG-3452 (W7-R-J-001): DOC.SAVE_AS gave no reply within 120 s. The R/J sweep ran every op against one server
folder, so its ``--checkpoints`` folder held 32,000 checkpoints of earlier documents, and Save As copied and hashed
all of them beside the saved file. Here the server's checkpoint folder is seeded with other documents'
checkpoints; Save As must reply, copy only this document's checkpoints, and the bundle likewise.
BUG-3453 (W7-R-J-002): PUB.IFC_CLASSIFY with no parameters leaked "TypeError: undefined curve type" when the
document holds a sphere. BUG-3454 (W7-R-J-003): CAD.BIM.ELEMENT.SET / CAD.BIM.IFC_ELEMENTS refused "IfcWall".
P24-W7X8-001: CAD.ASSEMBLY.MATE.CREATE on "P1Link.Face2" and CAD.ASSEMBLY.MATEREF.APPLY with references set on
App::Part components failed with "cannot determine type of null shape".
P24-W7X8-003: DIRECT.REPLACE_FACE.NURBS on the lateral face of a closed loft leaked the kernel's
"Geom_BSplineSurface::InsertUKnots" (the periodic net, made non-periodic, kept unclamped ends).
"""
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as C  # noqa: E402

NAME = "w7x8_mcp_check"
FOREIGN = 300


def q(value, unit="mm"):
    return {"$type": "quantity", "value": value, "unit": unit}


def step(op, sid, **items):
    return {"command_id": op, "schema_version": 1, "params": {"$type": "mapping", "items": items}, "step_id": sid}


def main():
    lane = C.Lane(NAME)
    root = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="w7x8-"))
    work = root / NAME
    shutil.rmtree(work, ignore_errors=True)
    folder = work / "server"
    shared = folder / "checkpoints"
    shared.mkdir(parents=True)
    foreign = set()
    for k in range(FOREIGN):  # other documents' checkpoints in the server's folder
        identifier = str(uuid.uuid4())
        (shared / (identifier + ".foamcad")).write_bytes(b"other document %d" % k)
        (shared / (identifier + ".json")).write_text(json.dumps(
            {"id": identifier, "label": "other", "revision": "rev_OTHER%05d" % k, "sha256": "0" * 64}),
            encoding="utf-8")
        foreign.add(identifier)
    client = C.Client(folder, reply_timeout=120)
    n = [0]

    def run(steps):
        n[0] += 1
        rev = client.tool("workflow_state")[0]["revision"]
        put, err = client.tool("workflow_put", name="r%d" % n[0], steps=steps, expected_revision=rev)
        if err:
            return False, put, {}
        res, err = client.tool("workflow_run", name="r%d" % n[0], expected_revision=rev)
        last = (res.get("steps") or [{}])[-1] if isinstance(res, dict) else {}
        return (not err and bool(res.get("ok"))), res, last

    try:
        ok, res, _ = run([
            step("CAD.PRIMITIVE.CREATE", "b", kind="box", name="Box", length=q(30), width=q(20), height=q(10)),
            step("CAD.PRIMITIVE.CREATE", "s", kind="sphere", name="Sph", radius=q(8)),
            step("CAD.BIM.WALL", "w", start=[q(0), q(100), q(0)], end=[q(3000), q(100), q(0)], label="Wall")])
        lane.check(ok, "fixture: box, sphere and a BIM wall", str(res)[:300])
        wall = next((o["id"] for o in client.tool("document_inspect")[0].get("objects", [])
                     if o.get("label") == "Wall"), "Wall")

        # BUG-3453
        ok, res, last = run([step("PUB.IFC_CLASSIFY", "c")])
        lane.check(ok, "BUG-3453: PUB.IFC_CLASSIFY {} with a sphere in the document commits",
                   last.get("message") or str(res)[:300])
        lane.check("TypeError" not in json.dumps(res), "BUG-3453: no Python exception text in the reply",
                   last.get("message"))
        report = next((a.get("payload") for a in last.get("artifacts") or [] if a.get("kind") == "ifc_classify"), {})
        rows = {r.get("object"): r.get("class") for r in (report or {}).get("objects") or []}
        lane.check("Sph" in rows, "BUG-3453: the sphere is classified (a row in the report)", rows)
        ok, res, last = run([step("PUB.IFC_CLASSIFY", "c", objects=[123])])
        lane.check(not ok, "PUB.IFC_CLASSIFY with a bad objects value is refused with a code",
                   last.get("error_code") or str(res)[:200])

        # BUG-3454
        ok, res, last = run([step("CAD.BIM.ELEMENT.SET", "e", element=wall, ifc_type="IfcWall")])
        lane.check(ok, "BUG-3454: CAD.BIM.ELEMENT.SET takes ifc_type IfcWall", last.get("message") or str(res)[:300])
        ok, res, last = run([step("CAD.BIM.IFC_ELEMENTS", "e", elements=[{"object": wall, "ifc_type": "IfcWall"}])])
        lane.check(ok, "BUG-3454: CAD.BIM.IFC_ELEMENTS takes ifc_type IfcWall", last.get("message") or str(res)[:300])
        ok, res, last = run([step("CAD.BIM.ELEMENT.SET", "e", element=wall, ifc_type="IfcNoSuchThing")])
        lane.check(not ok and "accepts" in (last.get("message") or ""), "an unknown IFC class is refused naming why",
                   last.get("message") or str(res)[:300])

        # P24-W7X8-001
        ok, res, last = run([
            step("CAD.PRIMITIVE.CREATE", "mb1", kind="box", name="MB1", length=q(30), width=q(20), height=q(10),
                 position=[q(0), q(400), q(0)]),
            step("CAD.PRIMITIVE.CREATE", "mb2", kind="box", name="MB2", length=q(20), width=q(20), height=q(10),
                 position=[q(60), q(400), q(0)]),
            step("CAD.COMPONENT.CREATE", "c1", label="MPart1", name="MP1", objects=["MB1"]),
            step("CAD.COMPONENT.CREATE", "c2", label="MPart2", name="MP2", objects=["MB2"]),
            step("CAD.ASSEMBLY.CREATE", "a", name="MAsm"),
            step("CAD.ASSEMBLY.INSERT", "i1", assembly="MAsm", source="MP1", name="M1Link"),
            step("CAD.ASSEMBLY.INSERT", "i2", assembly="MAsm", source="MP2", name="M2Link")])
        lane.check(ok, "fixture: an assembly of two App::Part components", last.get("message") or str(res)[:300])
        ok, res, last = run([step("CAD.ASSEMBLY.MATE.CREATE", "m", assembly="MAsm", reference1="M1Link.Face2",
                                  reference2="M2Link.Face1", mate_type="Coincident")])
        lane.check(ok, "P24-W7X8-001: CAD.ASSEMBLY.MATE.CREATE on component faces (M1Link.Face2) commits",
                   last.get("message") or str(res)[:300])
        ok, res, last = run([step("CAD.ASSEMBLY.MATEREF.SET", "r1", part="MP1", element="Face2", name="seat"),
                             step("CAD.ASSEMBLY.MATEREF.SET", "r2", part="MP2", element="Face1", name="seat"),
                             step("CAD.ASSEMBLY.MATEREF.APPLY", "t", assembly="MAsm", target="M2Link")])
        lane.check(ok, "P24-W7X8-001: CAD.ASSEMBLY.MATEREF.APPLY with references on the components commits",
                   last.get("message") or str(res)[:300])
        lane.check("null shape" not in json.dumps(res), "P24-W7X8-001: no null-shape text in the reply",
                   last.get("message"))
        # P24-W7X8-003: same rims, bulged middle (the seam point stays on the rim's start)
        def ring(name, z, d=0.0):
            return step("CAD.CURVE.CREATE", name, kind="spline", name=name, closed=True,
                        points=[[q(0), q(0), q(z)], [q(20 + d), q(-0.6 * d), q(z)], [q(20 + d), q(10 + 0.6 * d), q(z)],
                                [q(-d), q(10 + 0.6 * d), q(z)]])
        ok, res, last = run([ring("R0", 0), ring("R1", 20), ring("Rm", 10, 0.5),
                             step("CAD.LOFT", "l1", sections=["R0", "R1"], solid=True, name="LoftS"),
                             step("CAD.LOFT", "l2", sections=["R0", "Rm", "R1"], solid=False, name="LoftR")])
        lane.check(ok, "fixture: a closed loft and a bulged loft on the same rims", last.get("message") or str(res)[:300])
        ok, res, last = run([step("DIRECT.REPLACE_FACE.NURBS", "rn", base="LoftS", face=1, replacement="LoftR",
                                  replacement_face=1, max_deviation=q(30))])
        lane.check(ok, "P24-W7X8-003: DIRECT.REPLACE_FACE.NURBS on a closed loft's face commits",
                   last.get("message") or str(res)[:300])
        lane.check("Geom_BSpline" not in json.dumps(res), "P24-W7X8-003: no raw kernel text in the reply",
                   last.get("message"))
        ok, res, last = run([step("DIRECT.REPLACE_FACE.NURBS", "rt", base="LoftS", face=1, replacement="LoftR",
                                  replacement_face=1, max_deviation=q(0.01))])
        lane.check(not ok and "certified deviation bound" in (last.get("message") or ""),
                   "P24-W7X8-003: a max_deviation under the certified bound is refused with the bound",
                   last.get("message") or str(res)[:300])

        # BUG-3452
        path = work / "saved.foamcad"
        before = {p.stem for p in shared.glob("*.foamcad")} - foreign  # this document's, before the Save As run
        started = time.monotonic()
        try:
            ok, res, last = run([step("DOC.SAVE_AS", "sa", path=str(path))])
            replied = True
        except AssertionError as exc:
            ok, res, last, replied = False, repr(exc), {}, False
        secs = time.monotonic() - started
        lane.check(replied and ok and path.is_file(), "BUG-3452: DOC.SAVE_AS replies and saves",
                   "%.1f s; %s" % (secs, last.get("message") or str(res)[:300]))
        beside = work / "saved.workflow" / "checkpoints"
        copied = {p.stem for p in beside.glob("*.foamcad")} if beside.is_dir() else set()
        lane.check(copied and not (copied & foreign),
                   "BUG-3452: Save As copies only this document's checkpoints beside the file",
                   "%d copied, %d of them other documents'" % (len(copied), len(copied & foreign)))
        lane.check(before and before <= copied, "BUG-3452: every earlier checkpoint of this document is copied",
                   "own before the save %d, copied %d" % (len(before), len(copied)))
        ok, res, last = run([step("DOC.SAVE_AS", "sa", path=str(path), overwrite=True)])
        lane.check(ok, "DOC.SAVE_AS overwrite=true on the same file replies", last.get("message") or str(res)[:200])
        bundle = work / "bundle"
        out, err = client.tool("workflow_export", directory=str(bundle))
        names = {p.stem for p in (bundle / "checkpoints").glob("*.foamcad")} if not err else set()
        lane.check(not err and names and not (names & foreign),
                   "BUG-3452: workflow_export carries only this document's checkpoints",
                   "%d files, %d other documents'; %s" % (len(names), len(names & foreign), str(out)[:200]))
    except BaseException as exc:  # noqa: BLE001 - a crash is a failed check, not a pass
        lane.check(False, "journey ran to its end", "%s: %s" % (type(exc).__name__, exc))
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass
    return lane.finish(work)


if main():
    raise SystemExit(1)
