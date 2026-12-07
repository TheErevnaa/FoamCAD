# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check (wave E, BUG-277): {document, object} references are resolved centrally.

The MCP schema publishes object keys as a name or a {document, object} reference. Before BUG-277 only
the assembly DUPLICATE / COPY.INDEPENDENT / INSERT handlers understood the dict form; every other op
refused it at validation. The Facade now turns a reference to its own document into the name before
validation, refuses one to another document with INVALID_INPUT, and splits a reference on a key that
has a `<key>_document` companion (INSERT `source`).

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def session(name):
    doc = FoamApp.newDocument("%s%s" % (name, uuid4().hex[:6]))
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def run(facade, operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def main():
    doc, facade = session("QRef")
    doc.addObject("Part::Feature", "Box").Shape = Part.makeBox(20, 20, 20)
    doc.addObject("Part::Feature", "Cyl").Shape = Part.makeCylinder(4, 40, FoamApp.Vector(10, 10, -10))
    doc.recompute()
    parts = FoamApp.newDocument("QParts%s" % uuid4().hex[:6])
    parts.addObject("Part::Feature", "Bolt").Shape = Part.makeCylinder(2, 10)
    parts.recompute()

    r = run(facade, "CAD.APPEARANCE.SET", objects={"document": doc.Name, "object": "Box"}, color="#FF0000")
    check("APPEARANCE.SET takes a {document, object} reference to its own document", r.succeeded,
          (r.message or "")[:200])

    r = run(facade, "CAD.APPEARANCE.SET", objects=[{"object": "Cyl"}], color="#00FF00")
    check("a reference without a document means this document", r.succeeded, (r.message or "")[:200])

    r = run(facade, "CAD.BOOLEAN.CUT", base={"document": doc.Name, "object": "Box"},
            tool={"document": doc.Name, "object": "Cyl"})
    cut = next((o for o in doc.Objects if o.TypeId == "Part::Cut"), None)
    check("BOOLEAN.CUT resolves qualified base and tool", r.succeeded and cut is not None
          and cut.Base.Name == "Box" and cut.Tool.Name == "Cyl", (r.message or "")[:200])

    doc.addObject("Part::Feature", "Box2").Shape = Part.makeBox(10, 10, 10, FoamApp.Vector(100, 0, 0))
    doc.addObject("Part::Feature", "Cyl2").Shape = Part.makeCylinder(3, 20, FoamApp.Vector(105, 5, 0))
    doc.recompute()
    r = run(facade, "CAD.BATCH", steps=[{"id": "fuse", "operation": "CAD.BOOLEAN.FUSE",
                                         "params": {"base": {"document": doc.Name, "object": "Box2"},
                                                    "tools": [{"object": "Cyl2"}]}}])
    check("a CAD.BATCH step resolves its qualified references too", r.succeeded, (r.message or "")[:200])

    r = run(facade, "CAD.APPEARANCE.SET", objects={"document": parts.Name, "object": "Bolt"}, color="#0000FF")
    check("a reference to another document is refused as INVALID_INPUT naming that document",
          not r.succeeded and r.error_code == "INVALID_INPUT" and parts.Name in (r.message or ""),
          "%s: %s" % (r.error_code, (r.message or "")[:200]))

    r = run(facade, "CAD.ASSEMBLY.CREATE")
    assembly = next((o for o in doc.Objects if o.TypeId == "Assembly::AssemblyObject"), None)
    check("assembly created for the INSERT case", r.succeeded and assembly is not None, (r.message or "")[:200])
    if assembly is not None:
        work = Path(tempfile.mkdtemp(prefix="foamcad_qref_"))  # native cross-document links need saved documents
        parts.saveAs(str(work / "parts.FCStd"))
        doc.saveAs(str(work / "asm.FCStd"))
        before = {o.Name for o in doc.Objects}
        r = run(facade, "CAD.ASSEMBLY.INSERT", assembly=assembly.Name,
                source={"document": parts.Name, "object": "Bolt"})
        links = [doc.getObject(n) for n in {o.Name for o in doc.Objects} - before]
        linked = [o for o in links if o is not None and getattr(o, "LinkedObject", None) is not None
                  and o.LinkedObject.Name == "Bolt" and o.LinkedObject.Document.Name == parts.Name]
        check("ASSEMBLY.INSERT splits a cross-document source into source + source_document",
              r.succeeded and bool(linked), (r.message or "")[:200])

    for d in (doc, parts):
        FoamApp.closeDocument(d.Name)
    print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
    if failed or not passed:
        raise SystemExit(1)


main()
