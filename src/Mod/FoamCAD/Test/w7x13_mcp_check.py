# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X13: MCP / semantic residue over a real MCP server (FoamCADCmd; run_checks.py --filter w7x13_mcp).

BUG-3462: a surface region on a body that is also linked into an assembly became unmapped at the next
reconciliation, because ``dispatch._consumes`` counted the App::Link as consuming its source, so the source left
the top-level set (signatures, partition checks, STEP export, visibility, delete operands).
BUG-3419: ``execution_resume`` with no durable execution answered INTERNAL_FAILURE with a raw "No such file".
BUG-3420: the CAD.REFERENCE.IMAGE example recipe named a missing /images/blueprint.png.
BUG-3424: ``query`` refusals had no top-level ``code``.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as C  # noqa: E402

NAME = "w7x13_mcp_check"


def q(value, unit="mm"):
    return {"$type": "quantity", "value": value, "unit": unit}


def step(op, sid, **items):
    return {"command_id": op, "schema_version": 1, "params": {"$type": "mapping", "items": items}, "step_id": sid}


def main():
    lane = C.Lane(NAME)
    root = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="w7x13-"))
    work = root / NAME
    shutil.rmtree(work, ignore_errors=True)
    client = C.Client(work / "server", reply_timeout=120)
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

    def objects():
        return {o["id"]: o for o in client.tool("document_inspect")[0].get("objects", [])}

    def region(members, sid):
        ok, res, last = run([step("SEM.SURFACE.CREATE", sid, name=sid, members=members, role="inlet")])
        sem = next((a["payload"]["sem_id"] for a in last.get("artifacts") or []
                    if isinstance(a.get("payload"), dict) and a["payload"].get("sem_id")), None)
        return ok and sem, last

    try:
        # BUG-3419 first: a fresh server folder has no durable execution
        value, err = client.tool("execution_resume")
        lane.check(err and value.get("code") == "MISSING_REFERENCE" and "execution_begin" in value.get("message", ""),
                   "BUG-3419: execution_resume with no execution is MISSING_REFERENCE, not INTERNAL_FAILURE",
                   json.dumps(value)[:300])
        lane.check("Errno" not in json.dumps(value), "BUG-3419: no raw OS error text", value.get("message"))

        # BUG-3424
        value, err = client.tool("query", query_id="QUERY.NO_SUCH_THING")
        lane.check(value.get("status") == "REFUSED" and value.get("code") == "UNSUPPORTED_OPERATION",
                   "BUG-3424: an unknown query is refused with a top-level code", json.dumps(value)[:300])
        value, err = client.tool("query", query_id="QUERY.GEOMETRY_PROPERTIES", params={"target": "NoSuchBody"})
        lane.check(value.get("status") == "REFUSED" and value.get("code") == "MISSING_REFERENCE",
                   "BUG-3424: a query about a missing object is refused with code MISSING_REFERENCE",
                   "%s %s" % (value.get("code"), (value.get("refusal") or {}).get("message")))
        value, err = client.tool("query", query_id="QUERY.GEOMETRY_PROPERTIES", params={"target": ""})
        lane.check(value.get("status") == "REFUSED" and value.get("code") == "INVALID_INPUT",
                   "BUG-3424: a query with a bad parameter is refused with code INVALID_INPUT",
                   "%s %s" % (value.get("code"), (value.get("refusal") or {}).get("message")))

        # BUG-3420
        recipes = client.tool("workflow_examples")[0].get("recipes", {})
        image = recipes.get("Op CAD.REFERENCE.IMAGE") or []
        picture = ((image[-1].get("params") or {}).get("items") or {}).get("file") if image else None
        lane.check(picture and Path(picture).is_file(), "BUG-3420: the reference-image recipe names a file that "
                   "exists", picture)
        ok, res, last = run(image)
        lane.check(ok, "BUG-3420: the reference-image example recipe runs", last.get("message") or str(res)[:300])

        # BUG-3462
        ok, res, last = run([
            step("CAD.PRIMITIVE.CREATE", "b", kind="box", name="Box", length=q(10), width=q(10), height=q(10)),
            step("CAD.ASSEMBLY.CREATE", "a", name="Asm"),
            # M7 OD-10: Insert now grounds the first part; this journey is about the link, not grounding
            step("CAD.ASSEMBLY.INSERT", "i", assembly="Asm", source="Box", fix_first=False)])
        link = next((c.split(":", 1)[-1] for c in last.get("created") or [] if "Link" in c), None) or "BoxLink"
        lane.check(ok, "BUG-3462 fixture: Box inserted into assembly Asm", "link %s; %s" % (link, str(res)[:200]))
        lane.check("Box" in objects() and link in objects(), "BUG-3462: Box and its occurrence are both top level",
                   sorted(objects()))
        on_source, last = region(["Box.Face1"], "Inlet")
        lane.check(on_source, "BUG-3462: a region on Box.Face1 is created", last.get("message"))
        on_link, last = region(["%s.Face2" % link], "Outlet")
        lane.check(on_link, "BUG-3462: a region on the occurrence's face is created", last.get("message"))
        for sem, what in ((on_source, "Box.Face1"), (on_link, "the occurrence's face")):
            ok, res, last = run([step("SEM.SURFACE.CLASSIFY", "c", region=sem, role="outlet")])
            text = json.dumps(last)
            lane.check(ok and last.get("status") == "COMMITTED" and "could not be mapped" not in text,
                       "BUG-3462: the region on %s stays mapped through the next reconciliation" % what,
                       "%s: %s" % (last.get("status"), last.get("message")))
        ok, res, last = run([step("SEM.FIND_UNASSIGNED", "u")])
        text = json.dumps(last.get("artifacts"))
        lane.check(ok and "#Box.Face" in text and "#%s.Face" % link in text,
                   "BUG-3462: the partition check (SEM.FIND_UNASSIGNED) counts the source and the occurrence",
                   text[:300])
        out = work / "step"
        value, err = client.tool("geometry_export_step", directory=str(out))
        sidecar = json.loads((out / "model.step.json").read_text(encoding="utf-8")) if not err else {}
        bodies = [b.get("id") for b in sidecar.get("bodies") or []]
        lane.check(not err and "Box" in bodies and link in bodies,
                   "BUG-3462: STEP export of every top-level solid includes Box and its occurrence", bodies)
        # BUG-4708 (PLAN-034): Insert hides a source no assembly holds, so Box is hidden here. What BUG-3462
        # protects is that the occurrence does not count as consuming its source: showing the occurrence changes
        # nothing on Box, as Insert left it and after the user shows Box again.
        before = objects().get("Box", {}).get("visible")
        ok, res, last = run([step("CAD.VISIBILITY.SET", "v", objects=[link], visible=True)])
        lane.check(ok and objects().get("Box", {}).get("visible") == before,
                   "BUG-3462: showing the occurrence does not change its source's visibility",
                   "%s Box visible=%s, before %s" % (last.get("message"), objects().get("Box", {}).get("visible"),
                                                    before))
        shown, res, _last = run([step("CAD.VISIBILITY.SET", "vs", objects=["Box"], visible=True)])
        ok, res, last = run([step("CAD.VISIBILITY.SET", "v2", objects=[link], visible=True)])
        lane.check(shown and ok and objects().get("Box", {}).get("visible") is True,
                   "BUG-3462: a source the user shows stays visible when its occurrence is shown",
                   "%s Box visible=%s" % (last.get("message"), objects().get("Box", {}).get("visible")))
        ok, res, last = run([step("CAD.DELETE", "d", objects=[link], operands=True)])
        lane.check(ok and "Box" in objects() and link not in objects(),
                   "BUG-3462: deleting the occurrence with operands=true keeps its source",
                   "%s; objects %s" % (last.get("message"), sorted(objects())))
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
