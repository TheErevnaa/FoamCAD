# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared by the PLAN-038 lane 25 checks: a document with a facade, and a client of its own for one MCP server."""
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import FoamApp
import Part

from foamcad.agent.discovery import register_families
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Actor, Command, Facade, Source
from foamcad.facade.envelope import Quantity
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.semantic import RegionTable

V = FoamApp.Vector
counts = {"PASS": 0, "FAIL": 0}
failed = []


def watchdog(limit):
    def end():
        time.sleep(limit)
        print("[FAIL] ended by itself after %d s" % limit, flush=True)
        os._exit(9)
    threading.Thread(target=end, daemon=True).start()


def check(label, ok, detail=""):
    counts["PASS" if ok else "FAIL"] += 1
    text = "[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok or detail == "" else ": %s" % (detail,))
    if not ok:
        failed.append(text)
    # a line of its own: OCCT prints its progress without a line end
    print("\n" + text.encode("ascii", "backslashreplace").decode(), flush=True)
    return ok


def close_all():
    for name in list(FoamApp.listDocuments()):
        try:
            FoamApp.closeDocument(name)
        except Exception:  # noqa: BLE001 - a linked document may be gone with its owner
            pass


def finish(*parts):
    for part in parts:
        print("== " + (part.__doc__ or part.__name__).strip().splitlines()[0], flush=True)
        try:
            part()
        except Exception:  # noqa: BLE001 - one broken part must not hide the others
            check(part.__name__ + " ran to its end", False, traceback.format_exc()[-900:])
        close_all()
    print("\n" + "\n".join(failed).encode("ascii", "backslashreplace").decode())  # again: the runner keeps the end only
    print("%d passed, %d failed" % (counts["PASS"], counts["FAIL"]), flush=True)
    return 1 if counts["FAIL"] else 0


def is_main(name):
    """FoamCADCmd runs a script as a module named after the file, not as __main__; run_checks.py puts it in argv[0]."""
    return name == "__main__" or any(a.replace("\\", "/").rsplit("/", 1)[-1] == name + ".py" for a in sys.argv)


def mm(value):
    return Quantity(float(value), "mm")


class Model:
    count = 0

    def __init__(self, name="P38", document=None):
        self.doc = document or FoamApp.newDocument(name)
        self.doc.UndoMode = 1
        self.graph, self.table = RevisionGraph(root_actor="user"), RegionTable()
        self.facade = Facade(graph=self.graph, regions=self.table, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)

    def run(self, command, **params):
        Model.count += 1
        result = self.facade.execute(Command(
            command_id=command, actor=Actor.USER, source=Source.GUI, expected_revision=self.graph.head,
            idempotency_key="l25-%d" % Model.count, params=params))
        self.doc.recompute()
        return result

    def must(self, command, **params):
        result = self.run(command, **params)
        if not result.succeeded:
            raise RuntimeError("%s: %s" % (command, result.message))
        return result

    def feature(self, name, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        self.doc.recompute()
        return obj

    def faces(self, name, wanted=lambda centre, face: True):
        return ["%s.Face%d" % (name, i) for i, f in enumerate(self.doc.getObject(name).Shape.Faces, 1)
                if wanted(f.CenterOfMass, f)]

    def region(self, export_name):
        return str(self.table.find_by_export_name(export_name).sem_id)

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def ends(obj, z):
    """The numbers of the plane faces of `obj` square to z at height `z`."""
    return [i for i, f in enumerate(obj.Shape.Faces, 1)
            if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.z - z) < 1e-6 and f.BoundBox.ZLength < 1e-6]


def name_rest(model, body, name="rest"):
    """One wall region of all faces of `body` that no region names yet."""
    result = model.run("SEM.SURFACE.CREATE", name=name, role="wall", remainder_of=[body])
    if not result.succeeded and "no " not in str(result.message).lower():
        raise RuntimeError(str(result.message))


def payloads(result):
    return json.dumps([a.payload for a in result.artifacts], default=str)


def handoff(model):
    """The hand-over written now: (result, its handoff.json or {})."""
    folder = Path(tempfile.mkdtemp())
    result = model.run("PUB.FOAMMESH_SECTION", output_dir=str(folder))
    found = list(folder.rglob("handoff.json"))
    return result, json.loads(found[0].read_text(encoding="utf-8")) if found else {}


def holds(path):
    """The names of the part objects in a model file; what went wrong when it is not a model."""
    from foamcad.publish.foammesh_container import open_document_zip
    try:
        with open_document_zip(str(path)) as z:
            text = z.read("Document.xml").decode("utf-8")
    except Exception as exc:  # noqa: BLE001
        return "not a model: " + type(exc).__name__
    return sorted(set(re.findall(r'<Object type="Part::[^"]*" name="([^"]*)"', text)))


class Server:
    """One MCP server process; `raw` sends UTF-8 as it is, else ASCII escapes. `pump` runs while an answer is awaited."""

    def __init__(self, *args, raw=True, pump=None, **env):
        home = FoamApp.getHomePath()
        python = os.path.join(home, "bin", "python.exe")
        environment = {k: v for k, v in os.environ.items()
                       if k not in ("PYTHONIOENCODING", "PYTHONUTF8") and (k != "PYTHONHOME" or not os.path.exists(python))}
        environment.update(PYTHONPATH=os.path.join(home, "bin"),
                           PATH=os.path.join(home, "bin") + os.pathsep + environment["PATH"], **env)
        self.raw, self.pump, self.number, self.answers = raw, pump, 0, queue.Queue()
        self.errors = open(os.path.join(tempfile.mkdtemp(), "stderr.log"), "wb")
        self.process = subprocess.Popen(
            [python if os.path.exists(python) else "python.exe", os.path.join(home, "Mod", "FoamCAD", "Host", "mcp_entry.py"), *args],
            env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errors)
        threading.Thread(target=lambda: [self.answers.put(x) for x in iter(self.process.stdout.readline, b"")],
                         daemon=True).start()
        self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "check", "version": "1"}})

    def line(self, data, limit=90):
        self.process.stdin.write(data + b"\n")
        self.process.stdin.flush()
        end = time.time() + limit
        while time.time() < end:
            if self.pump:
                self.pump()
            try:
                return json.loads(self.answers.get(timeout=0.03))
            except queue.Empty:
                if self.process.poll() is not None:
                    return {"error": {"message": "the server ended, code %s" % self.process.returncode}}
        return {"error": {"message": "no answer in %s s" % limit}}

    def ask(self, method, params):
        self.number += 1
        return self.line(json.dumps({"jsonrpc": "2.0", "id": self.number, "method": method, "params": params},
                                    ensure_ascii=not self.raw).encode("utf-8"))

    def tool(self, name, /, **args):
        """The structured answer; a refusal as {"FAILED": text, "code": code}."""
        answer = self.ask("tools/call", {"name": name, "arguments": args})
        if "result" not in answer:
            return {"FAILED": str(answer.get("error")), "code": None}
        value = answer["result"].get("structuredContent") or {}
        if answer["result"].get("isError"):
            code = value.get("code") or (value.get("errors") or [{}])[0].get("code")
            return {"FAILED": str(value.get("message") or value), "code": code}
        return value

    def end(self):
        self.process.stdin.close()
        self.process.wait(timeout=60)
        self.errors.close()
