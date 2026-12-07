# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-022 R3: `model_rebuild` over the MCP server, headless, as an outside client calls it.

A 10-feature model (Plate, Boss, Fuse1, Hole, Cut1, Slot, Cut2, Rib, Fuse2 and a separate Pin) with three
parameters, all set up over MCP (workflow_put + workflow_run of PARAM.REGISTER / PARAM.BIND.PROPERTY). Measured:

- BEFORE: one parameter change to validity + STL through the tools that existed (workflow_put of PARAM.REGENERATE
  and DOC.EXPORT.STL, workflow_run with checkpoints on, document_inspect); workflow_run now reports `timing`.
- AFTER: the same change through `model_rebuild` (one call, no checkpoint); under 5 s, and the features that do not
  depend on the parameter are not in the measured `recomputed` list.
- Batch: a failed variant (a zero-length slot) does not stop the batch, and the document is left as it started
  (document_inspect equal to the start); `leave_at` leaves it at a variant.

Run with FoamCADCmd (run_checks.py --filter plan022_model_rebuild). Judged by [PASS]/[FAIL] lines.
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import FoamApp

try:
    import foamcad  # noqa: F401 - the build's copy, when FoamCADCmd has it on the path
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

EVIDENCE = os.environ.get("FOAMCAD_PLAN022_P2_EVIDENCE", "")
fails, records = [], []


def check(label, ok, detail=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, str(detail)[:400]), flush=True)
    records.append({"check": label, "pass": bool(ok), "detail": str(detail)[:2000]})
    ok or fails.append(label)
    return ok


def build_model(path):
    doc = FoamApp.newDocument("P022R3")
    vec = FoamApp.Vector

    def box(name, size, at):
        obj = doc.addObject("Part::Box", name)
        obj.Length, obj.Width, obj.Height = size
        obj.Placement.Base = vec(*at)
        return obj

    def cylinder(name, radius, height, at):
        obj = doc.addObject("Part::Cylinder", name)
        obj.Radius, obj.Height = radius, height
        obj.Placement.Base = vec(*at)
        return obj

    def boolean(kind, name, base, tool):
        obj = doc.addObject(kind, name)
        obj.Base, obj.Tool = base, tool
        return obj

    plate = box("Plate", (100, 60, 10), (0, 0, 0))
    fuse1 = boolean("Part::Fuse", "Fuse1", plate, cylinder("Boss", 10, 20, (30, 30, 10)))
    cut1 = boolean("Part::Cut", "Cut1", fuse1, cylinder("Hole", 4, 40, (30, 30, -5)))
    cut2 = boolean("Part::Cut", "Cut2", cut1, box("Slot", (20, 8, 20), (65, 26, -5)))
    boolean("Part::Fuse", "Fuse2", cut2, box("Rib", (5, 40, 15), (85, 10, 10)))
    cylinder("Pin", 3, 30, (150, 0, 0))
    doc.recompute()
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)


FEATURES = ["Plate", "Boss", "Fuse1", "Hole", "Cut1", "Slot", "Cut2", "Rib", "Fuse2", "Pin"]
AFFECTED_BY_HOLE = {"Hole", "Cut1", "Cut2", "Fuse2"}


def fingerprint(inspect):
    """Per object: validity, volume, box and error state -- what a half-built document would change."""
    return {o["id"]: (o.get("valid"), round(o.get("volume_mm3") or 0.0, 6), json.dumps((o.get("geometry") or {})
            .get("bbox"), sort_keys=True), tuple(o.get("state") or ())) for o in inspect["objects"]
            if o.get("type", "").startswith("Part::")}


def main():
    work = Path(tempfile.mkdtemp(prefix="p022r3-"))
    build_model(work / "model.FCStd")
    sys.argv = ["mcp_entry.py", "--document", str(work / "model.FCStd"), "--checkpoints", str(work / "cp")]
    from foamcad.agent import mcp
    from foamcad.agent.codec import encode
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

    server.dispatch({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "p022r3", "version": "1"}}})
    tools = server.dispatch({"jsonrpc": "2.0", "id": -1, "method": "tools/list"})["result"]["tools"]
    row = next((t for t in tools if t["name"] == "model_rebuild"), None)
    check("tools/list has model_rebuild with expected_revision required", row is not None
          and row["inputSchema"]["required"] == ["expected_revision"], row and row["inputSchema"]["required"])

    setup = []
    for name, obj, prop, value in (("hole radius", "Hole", "Radius", 4.0), ("slot length", "Slot", "Length", 20.0),
                                   ("rib height", "Rib", "Height", 15.0)):
        key = name.replace(" ", "_")
        setup += [step("PARAM.REGISTER", "reg_" + key, name=name, value=Quantity(value, "mm"),
                       maximum=Quantity(50.0, "mm")),
                  step("PARAM.BIND.PROPERTY", "bind_" + key, parameter=key, object=obj, property=prop)]
    rev = revision()
    ok, put = call("workflow_put", name="setup", steps=setup, expected_revision=rev)
    ok2, run = call("workflow_run", name="setup", expected_revision=rev)
    check("parameters registered and bound over MCP", ok and ok2 and run.get("ok"), run if not (ok2 and run.get("ok"))
          else "")

    # ---------------------------------------------------------------- workflow_run timing (R3 item 5)
    steps = run.get("steps") or [{}]
    check("workflow_run reports timing per step (seconds, facade phases, checkpoint_s)",
          all({"seconds", "checkpoint_s"} <= set(s.get("timing", {})) for s in steps)
          and "handler_s" in steps[0].get("timing", {}), steps[0].get("timing"))
    check("workflow_run reports run totals (total_s, steps_s, checkpoint_s, call_s)",
          {"total_s", "steps_s", "checkpoint_s", "final_checkpoint_s", "record_s", "call_s"} <= set(run.get("timing", {})),
          run.get("timing"))

    start = call("document_inspect")[1]
    start_print = fingerprint(start)
    check("the fixture has 10 features", sorted(start_print) == sorted(FEATURES), sorted(start_print))

    # ---------------------------------------------------------------- BEFORE: the tools that existed
    stl_before = str(work / "before.stl")
    began = time.perf_counter()
    rev = revision()
    ok, _ = call("workflow_put", name="cycle", expected_revision=rev, steps=[
        step("PARAM.REGENERATE", "regen", values={"hole_radius": Quantity(5.0, "mm")}),
        step("DOC.EXPORT.STL", "stl", path=stl_before, overwrite=True)])
    ok2, cycle = call("workflow_run", name="cycle", expected_revision=rev)
    ok3, after_cycle = call("document_inspect")
    before_s = time.perf_counter() - began
    check("BEFORE: workflow_put + workflow_run (checkpoints on) + document_inspect built and exported",
          ok and ok2 and ok3 and cycle.get("ok") and os.path.isfile(stl_before), cycle.get("timing"))
    print(f"     BEFORE one-parameter cycle: {before_s:.3f} s (run timing {cycle.get('timing')})", flush=True)

    # ---------------------------------------------------------------- AFTER: model_rebuild
    cps = len(list((work / "cp").glob("*.json")))
    stl_after = str(work / "after.stl")
    rev = revision()
    began = time.perf_counter()
    ok, built = call("model_rebuild", values={"hole_radius": 6.0}, expected_revision=rev,
                     export={"format": "stl", "path": stl_after})
    after_s = time.perf_counter() - began
    print(f"     AFTER model_rebuild: {after_s:.3f} s (timing {built.get('timing')})", flush=True)
    check("AFTER: model_rebuild returns valid with per_object, an STL and a new revision",
          ok and built.get("valid") is True and built.get("export_paths", {}).get("stl") == stl_after
          and os.path.isfile(stl_after) and built.get("revision") not in ("", rev), built)
    check("AFTER: one parameter to validity + STL in under 5 s headless", ok and after_s < 5.0, f"{after_s:.3f} s")
    names = set(built.get("recomputed") or ())
    check("recomputed is what depends on hole_radius (measured)", names == AFFECTED_BY_HOLE, sorted(names))
    check("an unaffected feature is not recomputed (Plate, Boss, Fuse1, Slot, Rib, Pin)",
          not names & (set(FEATURES) - AFFECTED_BY_HOLE), sorted(names & (set(FEATURES) - AFFECTED_BY_HOLE)))
    per = {o["name"]: o for o in built.get("per_object", [])}
    check("per_object covers the result bodies with valid, closed, volume, bbox",
          set(per) == {"Fuse2", "Pin"} and all({"valid", "closed", "volume", "bbox"} <= set(o) for o in per.values()),
          per)
    check("timing has set_s, recompute_s, inspect_s, export_s",
          {"set_s", "recompute_s", "inspect_s", "export_s"} <= set(built.get("timing", {})), built.get("timing"))
    check("the revision returned is the document head", built.get("revision") == revision(), built.get("revision"))
    check("no checkpoint is written by default", len(list((work / "cp").glob("*.json"))) == cps,
          len(list((work / "cp").glob("*.json"))) - cps)
    ok, unchanged = call("model_rebuild", values={"rib_height": 15.0}, expected_revision=revision())
    check("an unchanged value recomputes nothing", ok and unchanged.get("recomputed") == [], unchanged.get("recomputed"))

    ok, stale = call("model_rebuild", values={"hole_radius": 5.0}, expected_revision=rev)
    check("a stale expected_revision is refused with STALE_REVISION", not ok and stale.get("code") == "STALE_REVISION",
          stale)
    ok, bad = call("model_rebuild", values={"no_such": 1.0}, expected_revision=revision())
    check("an unknown parameter is refused with INVALID_INPUT", not ok and bad.get("code") == "INVALID_INPUT", bad)

    # ---------------------------------------------------------------- batch: a failed variant
    start_rev = revision()
    start_print = fingerprint(call("document_inspect")[1])
    ok, alone = call("model_rebuild", variants=[{"values": {"slot_length": 0.0}}], expected_revision=start_rev)
    block = (alone.get("variants") or [{}])[0]
    check("a variant that does not rebuild reports valid=false, the failing feature and an error code",
          ok and block.get("valid") is False and "Slot" in [f["name"] for f in block.get("failed_features", [])]
          and block.get("error", {}).get("code"), block)
    check("a failed variant leaves no half-built document (inspect equals the start, same revision)",
          fingerprint(call("document_inspect")[1]) == start_print and revision() == start_rev, revision())

    began = time.perf_counter()
    ok, batch = call("model_rebuild", expected_revision=start_rev, export={"format": "both", "path": str(work / "v")},
                     variants=[{"values": {"hole_radius": 5.0}}, {"values": {"slot_length": 0.0}},
                               {"values": {"rib_height": 20.0}}])
    batch_s = time.perf_counter() - began
    blocks = batch.get("variants") or []
    check("the batch goes on after a failed variant (3 blocks: valid, failed, valid)",
          ok and [b.get("valid") for b in blocks] == [True, False, True], [b.get("valid") for b in blocks])
    check("each variant block carries revision, per_object, recomputed, export_paths and timing",
          all({"revision", "per_object", "recomputed", "export_paths", "timing", "failed_features"} <= set(b)
              for b in blocks), [sorted(b) for b in blocks])
    check("the failed variant exported nothing; the built ones exported STL and STEP",
          blocks and not blocks[1].get("export_paths") and all(os.path.isfile(p) for b in (blocks[0], blocks[2])
                                                                 for p in b.get("export_paths", {}).values())
          and set(blocks[0].get("export_paths", {})) == {"stl", "step"}, [b.get("export_paths") for b in blocks])
    check("without leave_at the document is restored to the start (inspect equals the start)",
          batch.get("left_at") == "start" and fingerprint(call("document_inspect")[1]) == start_print,
          {k: batch.get(k) for k in ("left_at", "restore", "revision")})
    print(f"     batch of 3 variants (STL + STEP each): {batch_s:.3f} s", flush=True)

    ok, kept = call("model_rebuild", expected_revision=revision(), leave_at=0,
                    variants=[{"values": {"hole_radius": 7.0}}, {"values": {"rib_height": 25.0}}])
    volume = {o["id"]: o.get("volume_mm3") for o in call("document_inspect")[1]["objects"]}["Fuse2"]
    want = {o["name"]: o["volume"] for o in (kept.get("variants") or [{}])[0].get("per_object", [])}.get("Fuse2")
    check("leave_at=0 leaves the document at variant 0", ok and kept.get("left_at") == 0 and want is not None
          and abs(volume - want) < 1e-6, (volume, want, kept.get("left_at")))
    ok, cp = call("model_rebuild", values={"hole_radius": 4.0}, expected_revision=revision(), checkpoint=True)
    check("checkpoint=true writes one checkpoint", ok and os.path.isfile((cp.get("checkpoint") or {}).get("path", "")),
          cp.get("checkpoint"))

    summary = {"before_s": round(before_s, 4), "after_s": round(after_s, 4), "batch3_s": round(batch_s, 4),
               "before_run_timing": cycle.get("timing"), "after_timing": built.get("timing"),
               "recomputed": built.get("recomputed")}
    print("TIMINGS " + json.dumps(summary), flush=True)
    if EVIDENCE:
        Path(EVIDENCE).mkdir(parents=True, exist_ok=True)
        (Path(EVIDENCE) / "plan022_model_rebuild_check.json").write_text(json.dumps(
            {"passed": len(records) - len(fails), "failed": len(fails), "timings": summary, "checks": records,
             "example_response": built}, indent=1, default=str), encoding="utf-8")
    print("plan022_model_rebuild: %d passed, %d fail" % (len(records) - len(fails), len(fails)), flush=True)
    return 1 if fails else 0


# FoamCADCmd runs this file as a module named after it, not __main__.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    code = main()
    if code:
        raise SystemExit(code)
