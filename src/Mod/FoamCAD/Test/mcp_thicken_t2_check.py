"""CAD.SURFACE.THICKEN T2 through the real stdio MCP server (Plan/SURFACE-THICKEN-PARITY-PLAN-20261013, Lane B).

    python Distribution/run_checks.py --no-units --filter mcp_thicken_t2

Headless, like mcp_surface_ops_matrix_check (whose Family and fixtures it reuses). Defects covered:

- BUG-292  the operation resource publishes offset1 / offset2 / reverse, the one-of rules, a positive bound on
           thickness and tolerance, and a source pattern without edges or vertices;
- BUG-291  an invalid thicken is refused with a typed INVALID_INPUT at workflow_put (or, for what only the
           geometry can know, by an execution_step carrying an error_code) and changes nothing;
- BUG-295  CAD.FEATURE.SET edits Offset1, Offset2, Reverse and Tolerance and equals a fresh thicken;
- BUG-293  a document saved by a recipe step reopens without resurrecting that run: a new recipe can begin;
- T2       offsets over MCP give the same solids as the legacy thickness / side calls they replace.

Not covered: the live-GUI half of BUG-296 (an MCP call while the Thicken panel is open), which is in
surface_thicken_gui_check.
"""
import json
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import mcp_surface_ops_matrix_check as S  # purges foamcad and puts this tree's module first
from foamcad.agent.job import JobStep

B = S.B
OP = "CAD.SURFACE.THICKEN"
mm = S.mm

passed = failed = 0
records = []


def check(label, condition, detail=None):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    records.append({"check": label, "pass": bool(condition), "detail": detail})
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, "" if condition or detail is None else " -- %s" % detail),
          flush=True)


class DocServer(B.Server):
    """A stdio MCP server opened on an existing .FCStd (`--document`), as an agent restarting would."""

    def __init__(self, name, document):
        self.dir = B.OUT / name
        self.dir.mkdir()
        self.log = (self.dir / "server.log").open("w", encoding="utf-8")
        bootstrap = (f"import sys; sys.path.insert(0,{B.P.FOAMCAD_BIN!r}); import runpy,FoamApp; "
                     "[sys.modules.pop(n,None) for n in list(sys.modules) if n=='foamcad' or n.startswith('foamcad.')]; "
                     f"sys.path.insert(0,{str(B.P.MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        self.process = subprocess.Popen([B.P.python_interpreter(), "-c", bootstrap, "--checkpoints",
                                         str(self.dir / "checkpoints"), "--document", str(document)],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True)
        self.lines = queue.Queue()
        threading.Thread(target=lambda: [self.lines.put(line) for line in self.process.stdout], daemon=True).start()
        self.transcript = []
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "thicken T2 reopen", "version": "1"}})


def put_step(op, **params):
    return JobStep(op, params, step_id="s0").to_dict()


def resource_schema(server):
    reply = server.rpc("resources/read", {"uri": "foamcad://operations/" + OP})
    return json.loads(reply["result"]["contents"][0]["text"])


def patterns(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "pattern":
                yield value
            else:
                yield from patterns(value)
    elif isinstance(node, list):
        for item in node:
            yield from patterns(item)


def schema_case():
    server = B.Server("schema")
    try:
        body = resource_schema(server)
        declared = body["parameters"]
        schema = declared["input_schema"]
        props = schema["properties"]
        check("schema: the T2 keys and the wave-2 keys (result, target, walls, wall_direction, face_offsets) "
              "are published",
              set(props) == {"name", "source", "thickness", "side", "offset1", "offset2", "reverse", "tolerance",
                             "result", "target", "walls", "wall_direction", "face_offsets", "replace"},
              sorted(props))
        check("schema: reverse is a boolean, offsets are quantities",
              props.get("reverse", {}).get("type") == "boolean"
              and all(props.get(k, {}).get("type") == "object" for k in ("offset1", "offset2")))
        check("schema: only source is unconditionally required", schema.get("required") == ["source"],
              schema.get("required"))
        check("schema: the one-of rules are published (allOf and conditional text)",
              bool(schema.get("allOf")) and bool(declared.get("conditional")),
              {"allOf": bool(schema.get("allOf")), "conditional": declared.get("conditional")})
        bounds = [props.get(k, {}).get("properties", {}).get("value", {}).get("exclusiveMinimum")
                  for k in ("thickness", "tolerance")]
        check("schema: thickness and tolerance are positive (exclusiveMinimum 0)", bounds == [0, 0], bounds)
        signed = [props.get(k, {}).get("properties", {}).get("value", {}) for k in ("offset1", "offset2")]
        check("schema: offset1 and offset2 are signed", all("exclusiveMinimum" not in v and "minimum" not in v
                                                            for v in signed) and len(signed) == 2, signed)
        found = list(patterns(props.get("source", {})))
        check("schema: source admits faces and objects, not edges or vertices",
              bool(found) and all(not any(re.match(p, ref) for p in found) for ref in ("Src.Edge1", "Src.Vertex1"))
              and any(re.match(p, "Src.Face1") for p in found), found)
        check("schema: the descriptions name First Offset and Second Offset",
              "first offset" in json.dumps(body).lower() and "second offset" in json.dumps(body).lower(), None)
    finally:
        server.close()


def refusals_case():
    f = S.Family("refusals", S.patch("Patch", 0, 60))
    try:
        server = f.server

        def untouched(before, label):
            after = server.snapshot()
            check(f"refusals: {label}: revision, history and objects unchanged", after == before,
                  {"before": before[:2], "after": after[:2]})

        bad = [
            ("an unknown key", dict(source="Patch", offset1=mm(1), offset3=mm(1))),
            ("a zero thickness", dict(source="Patch", thickness=mm(0))),
            ("a negative thickness", dict(source="Patch", thickness=mm(-2))),
            ("a zero tolerance", dict(source="Patch", offset1=mm(1), tolerance=mm(0))),
            ("thickness together with offset1", dict(source="Patch", thickness=mm(1), offset1=mm(1))),
            ("neither thickness nor offset1", dict(source="Patch")),
            ("side with offset1", dict(source="Patch", offset1=mm(1), side="reverse")),
            ("offset2 with thickness", dict(source="Patch", thickness=mm(1), offset2=mm(1))),
            ("reverse with thickness", dict(source="Patch", thickness=mm(1), reverse=True)),
            ("an edge as the source", dict(source="Patch.Edge1", thickness=mm(1))),
            ("a mistyped reverse", dict(source="Patch", offset1=mm(1), reverse="yes")),
        ]
        for label, params in bad:
            before = server.snapshot()
            revision = server.tool("workflow_state")["revision"]
            text = server.refused("workflow_put", name="Bad", steps=[put_step(OP, **params)], expected_revision=revision)
            check(f"refusals: {label} is refused at workflow_put with INVALID_INPUT",
                  text is not None and "INVALID_INPUT" in text, text)
            untouched(before, label)
            check(f"refusals: {label} left no recipe behind",
                  "Bad" not in server.tool("workflow_state").get("recipes", {}), None)

        # What only the geometry can decide may be refused at the step instead, but with a typed code.
        late = [("offset1 + offset2 not above zero", dict(source="Patch", offset1=mm(1), offset2=mm(-1))),
                ("offset1 + offset2 not above the tolerance", dict(source="Patch", offset1=mm(0.005), offset2=mm(0.004))),
                ("a source that is not a surface of the document", dict(source="NoSuchObject", offset1=mm(1)))]
        for index, (label, params) in enumerate(late):
            before = server.snapshot()
            revision = before[0]
            name = f"Late{index}"
            text = server.refused("workflow_put", name=name, steps=[put_step(OP, **params)], expected_revision=revision)
            if text is not None:
                check(f"refusals: {label} is refused at workflow_put with INVALID_INPUT", "INVALID_INPUT" in text, text)
                untouched(before, label)
                continue
            server.tool("execution_begin", name=name, expected_revision=revision)
            # PLAN-024 BUG-2819: a failed step sets isError; outcome() returns it and checks isError matches
            receipt = server.outcome("execution_step", request_id=f"late-{index}", expected_revision=revision)
            step = (receipt.get("result", {}).get("steps") or [{}])[0]
            check(f"refusals: {label} fails its step with a typed error_code",
                  receipt.get("status") == "failed" and bool(step.get("error_code")), json.dumps(step)[:300])
            after = server.snapshot()
            check(f"refusals: {label}: revision and objects unchanged", after[0] == before[0] and after[2] == before[2])
    finally:
        f.close()


def volume_of(server, name):
    return server.snapshot()[2].get(name, (None, None, None))[1]


def valid_of(server, name):
    return server.snapshot()[2].get(name, (None, None, False))[2]


def offsets_case():
    f = S.Family("offsets", S.patch("Patch", 0, 60))
    try:
        server = f.server
        f.positive("THICKEN legacy normal t=4", OP, name="LegNormal", source="Patch", thickness=mm(4), side="normal")
        f.positive("THICKEN offsets (4, 0)", OP, name="NewNormal", source="Patch", offset1=mm(4))
        f.positive("THICKEN legacy reverse t=3", OP, name="LegReverse", source="Patch", thickness=mm(3), side="reverse")
        f.positive("THICKEN offsets (3, 0) reversed", OP, name="NewReverse", source="Patch", offset1=mm(3), reverse=True)
        f.positive("THICKEN legacy symmetric t=4", OP, name="LegSym", source="Patch", thickness=mm(4), side="symmetric")
        f.positive("THICKEN offsets (2, 2)", OP, name="NewSym", source="Patch", offset1=mm(2), offset2=mm(2))
        f.positive("THICKEN offsets (3, 1)", OP, name="Slab", source="Patch", offset1=mm(3), offset2=mm(1))
        f.positive("THICKEN offsets (2, -0.5)", OP, name="Detached", source="Patch", offset1=mm(2), offset2=mm(-0.5))
        for legacy, new in (("LegNormal", "NewNormal"), ("LegReverse", "NewReverse"), ("LegSym", "NewSym")):
            a, b = volume_of(server, legacy), volume_of(server, new)
            check(f"offsets: {new} has the volume of {legacy}", a and b and abs(a - b) <= 1e-9 * a, (a, b))
        slab, detached = volume_of(server, "Slab"), volume_of(server, "Detached")
        check("offsets: the detached slab (2, -0.5) is about 1.5 mm thick, the slab (3, 1) about 4 mm",
              slab and detached and 0.35 < detached / slab < 0.4, (slab, detached))
        f.negative("offset1 + offset2 at the tolerance", "offset", OP, name="Bad", source="Patch",
                   offset1=mm(0.01), offset2=mm(0.0))
    finally:
        f.close()


def feature_set_case():
    f = S.Family("feature_set", S.patch("Patch", 0, 60))
    try:
        server = f.server
        f.positive("THICKEN offsets (3, 0)", OP, name="Slab", source="Patch", offset1=mm(3))

        def set_(prop, value):
            receipt = f.run([("CAD.FEATURE.SET", dict(object="Slab", property=prop, value=value))])[-1]
            ok = f.committed(receipt)
            check(f"feature_set: CAD.FEATURE.SET Slab.{prop} commits", ok, f.text(receipt)[:300])
            return ok

        set_("Offset1", mm(5))
        set_("Offset2", mm(2))
        f.positive("a fresh THICKEN (5, 2)", OP, name="Fresh52", source="Patch", offset1=mm(5), offset2=mm(2))
        a, b = volume_of(server, "Slab"), volume_of(server, "Fresh52")
        check("feature_set: Slab (Offset1 5, Offset2 2) equals a fresh thicken (5, 2)", a and b and abs(a - b) <= 1e-9 * a, (a, b))
        set_("Reverse", True)
        f.positive("a fresh THICKEN (5, 2) reversed", OP, name="Fresh52R", source="Patch", offset1=mm(5),
                   offset2=mm(2), reverse=True)
        a, b = volume_of(server, "Slab"), volume_of(server, "Fresh52R")
        check("feature_set: Slab with Reverse equals a fresh reversed thicken", a and b and abs(a - b) <= 1e-9 * a, (a, b))
        set_("Tolerance", mm(0.05))
        check("feature_set: the edited feature stays valid", valid_of(server, "Slab"), None)
        before = server.snapshot()
        receipt = f.run([("CAD.FEATURE.SET", dict(object="Slab", property="Offset1", value=mm(-9)))])[-1]
        after = server.snapshot()
        check("feature_set: an edit that breaks offset1 + offset2 > tolerance is refused, the model unchanged",
              receipt.get("status") == "failed" and after[0] == before[0] and after[2] == before[2], f.text(receipt)[:300])
    finally:
        f.close()


def reopen_case():
    directory = Path(tempfile.mkdtemp(prefix="thk-reopen-"))
    path = directory / "saved_by_recipe.FCStd"
    f = S.Family("reopen_a", S.patch("Patch", 0, 60))
    try:
        steps = [(OP, dict(name="Slab", source="Patch", offset1=mm(2), offset2=mm(1))),
                 ("DOC.SAVE_AS", dict(path=str(path)))]
        receipts = f.run(steps)
        check("reopen: a recipe that thickens and then saves commits both steps",
              all(f.committed(r) for r in receipts) and path.exists(), [f.text(r)[:200] for r in receipts])
    finally:
        f.close()
    server = DocServer("reopen_b", path)
    try:
        objects = server.snapshot()[2]
        check("reopen: the saved document comes back with the thicken", valid_of(server, "Slab"), sorted(objects))
        status = server.tool("execution_status")
        state = status.get("status") if isinstance(status, dict) else None
        check("reopen: the finished recipe run is not resurrected as 'ready' or 'paused'",
              state not in ("ready", "paused"), json.dumps(status)[:300])
        revision = server.tool("workflow_state")["revision"]
        box = B.box("AfterReopen", 10, 10, 10)
        server.tool("workflow_put", name="again", steps=[JobStep("CAD.PRIMITIVE.CREATE", box, step_id="b").to_dict()],
                    expected_revision=revision)
        refused = server.refused("execution_begin", name="again", expected_revision=revision)
        check("reopen: a new execution can begin without cancelling a stale one", refused is None, refused)
        if refused is None:
            receipt = server.tool("execution_step", request_id="after-reopen", expected_revision=revision)
            check("reopen: and its step commits", receipt.get("status") != "failed", json.dumps(receipt)[:300])
    finally:
        server.close()


CASES = (schema_case, refusals_case, offsets_case, feature_set_case, reopen_case)


def main(output):
    B.OUT = output
    output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    for case in CASES:
        try:
            case()
        except Exception as exc:  # a crashed case is a failure, not a skip
            check(f"{case.__name__} ran to the end", False, repr(exc))
    total_pass, total_fail = passed + S.passed, failed + S.failed
    summary = {"passed": total_pass, "failed": total_fail, "seconds": round(time.perf_counter() - started, 1),
               "checks": records + S.records}
    (output / "results.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print("MCP THICKEN T2: %d pass, %d fail" % (total_pass, total_fail), flush=True)
    return total_fail == 0 and total_pass > 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    from _native import check_output_root  # BUG-3289
    sys.exit(0 if main(check_output_root() / "mcp-thicken-t2") else 1)
