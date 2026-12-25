# SPDX-License-Identifier: LGPL-2.1-or-later
"""The MCP server reads UTF-8, whatever the code page of the machine (F-15-1); suppressing a step (F-15-6).

A client may send letters beyond ASCII as they are or as escapes; both mean the same. The answer of the launcher script
(Launch-FoamCAD-MCP.ps1 -Resolve) keeps such letters too. A step that a later step names by its object is not removed.
F-15-2: document_save of the headless server stays right on a file of its own.
Run: Distribution/run_checks.py --filter p38_mcp_text_check
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Server, check, finish, is_main, watchdog  # noqa: E402

import FoamApp  # noqa: E402


def quantity(value):
    return {"$type": "quantity", "value": value, "unit": "mm"}


def box(name, step="box"):
    return {"command_id": "CAD.PRIMITIVE.CREATE", "schema_version": 1, "step_id": step, "params": {
        "$type": "mapping", "items": {"kind": "box", "name": name, **{k: quantity(10) for k in ("length", "width", "height")}}}}


def head(server):
    return server.tool("workflow_state").get("revision")


def letters():
    """F-15-1 names and paths beyond ASCII"""
    for label, raw in (("control: escapes", False), ("F-15-1 UTF-8", True)):
        root = Path(tempfile.mkdtemp())
        server = Server(raw=raw)
        try:
            server.tool("workflow_put", name="Wände", steps=[box("Körper")], expected_revision=head(server))
            recipes = list(server.tool("workflow_state").get("recipes", {}))
            check(label + ": the recipe's name", recipes == ["Wände"], recipes)
            server.tool("workflow_run", name="Wände", expected_revision=head(server))
            names = [o.get("label") for o in server.tool("document_inspect").get("objects", [])]
            check(label + ": the body's name", names == ["Körper"], names)
            for name in ("plain", "Gehäuse", "Árbol", "Łódź"):
                answer = server.tool("document_save", path=str(root / (name + ".foamcad")))
                check("%s: saved as %s" % (label, name), (root / (name + ".foamcad")).is_file(),
                      (answer.get("FAILED"), sorted(p.name for p in root.iterdir())))
            (root / "Prüfung").mkdir()
            server.tool("geometry_export_step", directory=str(root / "Prüfung"))
            check(label + ": exported into the folder named", any((root / "Prüfung").iterdir()), sorted(p.name for p in root.iterdir()))
            answer = server.line(b'{"jsonrpc":"2.0","id":77,"method":"tools/call","params":{"name":"workflow_checkpoint",'
                                 b'"arguments":{"label":"W\xe4nde"}}}')
            check(label + ": a line that is not UTF-8 is a parse error" if raw else "F-15-1 a line that is not UTF-8 is a parse error",
                  (answer.get("error") or {}).get("code") == -32700, str(answer)[:120])
            check("control: the server serves on after it", "revision" in server.tool("workflow_state"))
        finally:
            server.end()


def launcher():
    """F-15-1 the launcher's answer, written the way Launch-FoamCAD-MCP.ps1 writes it"""
    root = Path(FoamApp.getHomePath())
    script = next(p for p in (root / "Launch-FoamCAD-MCP.ps1", root.parents[1] / "Launch-FoamCAD-MCP.ps1",
                              Path(__file__).resolve().parents[4] / "Launch-FoamCAD-MCP.ps1") if p.is_file())
    lines = script.read_text(encoding="utf-8-sig").splitlines()
    write = next(line.strip() for line in lines if "ConvertTo-Json" in line and "$foamArguments" in line)
    spec = importlib.util.spec_from_file_location("p38_entry", root / "Mod" / "FoamCAD" / "Host" / "mcp_entry.py")
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    for word in ("plain", "Gehäuse", "Prüfung", "Łódź"):
        fake = Path(tempfile.mkdtemp()) / "fake.ps1"
        chars = ",".join("[char]%d" % ord(c) for c in word)
        fake.write_text("param([switch]$Gui,[switch]$Resolve)\n$foamArguments = @('entry', '--unavailable', (-join @(%s)))\n%s\nexit 0\n"
                        % (chars, write), encoding="ascii")
        try:
            got = entry.run_launcher(str(fake)).get("--unavailable")
        except Exception as exc:  # noqa: BLE001 - the fault itself
            got = "%s: %s" % (type(exc).__name__, exc)
        check(("control: " if word == "plain" else "F-15-1 ") + "launcher answers " + word, got == word, got)


def suppress():
    """F-15-6 a step that a later step names, in a recipe that has not run yet"""
    fillet = {"command_id": "CAD.FILLET", "schema_version": 1, "step_id": "round", "params": {
        "$type": "mapping", "items": {"base": "Plate", "edges": [1], "radius": quantity(1)}}}
    server = Server(raw=False)
    try:
        answer = server.tool("workflow_put", name="part", steps=[box("Plate", "plate"), box("Loose", "loose"), fillet],
                             expected_revision=head(server))
        check("control: the recipe is taken", "FAILED" not in answer, answer.get("FAILED"))
        answer = server.tool("workflow_suppress", name="part", step_id="plate", expected_revision=head(server))
        steps = [s["step_id"] for s in server.tool("workflow_state")["recipes"]["part"]["steps"]]
        check("F-15-6 the step whose body a later step names is not removed", "FAILED" in answer and "plate" in steps, steps)
        check("F-15-6 the refusal names the later step", "round" in str(answer.get("FAILED")), answer.get("FAILED"))
        if "plate" in steps:
            answer = server.tool("workflow_suppress", name="part", step_id="loose", expected_revision=head(server))
            check("control: a step nobody names is removed", "FAILED" not in answer, answer.get("FAILED"))
            answer = server.tool("workflow_run", name="part", expected_revision=head(server))
            check("control: the recipe runs", "FAILED" not in answer, answer.get("FAILED"))
    finally:
        server.end()


if is_main(__name__):
    watchdog(170)
    raise SystemExit(finish(letters, launcher, suppress))
