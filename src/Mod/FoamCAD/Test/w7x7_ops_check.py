# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless FoamCADCmd check for the PLAN-024 W7-X7 facade fixes.

Expected values are written out, not read back from the kernel:

- BUG-3318: a .brep file holding text is refused ("holds no readable geometry")
  and the document gains no object;
- BUG-3321: a .igs file holding text is refused with a reason that names the
  format ("could not be read as a IGES file" or "holds no readable geometry"),
  never a bare reader exception, and the document gains no object;
- a valid BREP (a 10 mm cube written by this check) still imports one body;
- BUG-3333: rolling back to a feature nothing is built from succeeds with a
  warning that says Roll Forward has nothing to do; rolling back to a feature
  a Cut is built from holds the Cut and gives no such warning;
- BUG-3319: a text file named .png is refused by CAD.REFERENCE.IMAGE with
  "is not a picture file" and the document is unchanged.

Run: FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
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

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad.history import register_history  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.prep.handlers import register_all as register_prep  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
WORK = Path(tempfile.mkdtemp(prefix="foamcad_w7x7_"))


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
          flush=True)


doc = FoamApp.newDocument("W7X7")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_all(facade)
register_prep(facade)
register_history(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def names():
    return sorted(o.Name for o in doc.Objects)


def junk(name):
    path = WORK / name
    path.write_text("this is not CAD data\n" * 20, encoding="utf-8")
    return str(path)


def check_imports():
    before = names()
    result = run("DOC.IMPORT.BREP", path=junk("junk.brep"))
    check("BUG-3318 text .brep refused with a reason",
          not result.succeeded and "holds no readable geometry" in result.message, result.message[:200])
    check("BUG-3318 nothing added", names() == before, str(names()))
    result = run("DOC.IMPORT.IGES", path=junk("junk.igs"))
    reasoned = ("could not be read as a IGES file" in result.message
                or "holds no readable geometry" in result.message)
    check("BUG-3321 text .igs refused with a reason naming the format",
          not result.succeeded and reasoned, result.message[:200])
    check("BUG-3321 nothing added", names() == before, str(names()))
    good = WORK / "cube.brep"
    Part.makeBox(10, 10, 10).exportBrep(str(good))
    result = run("DOC.IMPORT.BREP", path=str(good))
    added = [o for o in doc.Objects if o.Name not in before]
    volumes = [round(o.Shape.Volume, 6) for o in added if hasattr(o, "Shape") and not o.Shape.isNull()]
    check("a valid BREP still imports one 1000 mm3 body", result.succeeded and volumes == [1000.0],
          "%s %s" % (result.message[:120], volumes))
    for obj in added:
        doc.removeObject(obj.Name)
    doc.recompute()


def check_rollback():
    lone = doc.addObject("Part::Box", "Lone")
    base = doc.addObject("Part::Box", "Base")
    tool = doc.addObject("Part::Cylinder", "Tool")
    tool.Radius, tool.Height = 2, 20
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = base, tool
    doc.recompute()
    result = run("CAD.HISTORY.ROLLBACK", to=lone.Name)
    warned = any("nothing is built from" in w and "Roll Forward has nothing to do" in w for w in result.warnings)
    check("BUG-3333 rollback to a feature nothing uses warns", result.succeeded and warned,
          "%s %s" % (result.message[:120], result.warnings))
    run("CAD.HISTORY.ROLLBACK", roll_forward=True)
    result = run("CAD.HISTORY.ROLLBACK", to=base.Name)
    payload = next((a.payload for a in result.artifacts if a.kind == "rollback"), {})
    warned = any("nothing is built from" in w for w in result.warnings)
    check("BUG-3333 rollback to a used feature holds the Cut, no warning",
          result.succeeded and "Cut" in (payload.get("held") or []) and not warned,
          "%s held=%s warnings=%s" % (result.message[:120], payload.get("held"), result.warnings))
    result = run("CAD.HISTORY.ROLLBACK", roll_forward=True)
    check("roll forward restores the Cut", result.succeeded and cut.Shape.isValid() and cut.Shape.Volume > 0,
          result.message[:120])


def check_underlay():
    before = names()
    result = run("CAD.REFERENCE.IMAGE", file=junk("notes.png"))
    check("BUG-3319 text .png refused as not a picture",
          not result.succeeded and "is not a picture file" in result.message, result.message[:200])
    check("BUG-3319 nothing added", names() == before, str(names()))


for step in (check_imports, check_rollback, check_underlay):
    try:
        step()
    except Exception as exc:  # a crash is a failure, not a skip
        import traceback
        traceback.print_exc()
        check("%s ran" % step.__name__, False, repr(exc))

print("W7X7_OPS %d passed, %d failed" % (passed, failed), flush=True)
FoamApp.closeDocument(doc.Name)
