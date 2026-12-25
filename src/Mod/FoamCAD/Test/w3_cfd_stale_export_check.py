# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3 N9-18b: a stale CFD dependency blocks export, and says which item and what to do.

An extracted fluid is a copy of the cavity its walls enclose.  When a wall changes and the fluid cannot
follow (the facade reports "out-of-date fluid volume" and leaves the old copy), or a wall is edited
outside the facade, the fluid no longer fills the cavity.  Exporting then ships a domain that overlaps
the new walls.  Pass = every PUB.* operation that runs the publication gate refuses, the refusal names
the stale object and the next action, and nothing is written; after the dependency is fixed the same
export succeeds.  Headless (FoamCADCmd); run through Distribution/run_checks.py --filter w3_cfd_stale.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all as register_cad  # noqa: E402
from foamcad.cad.history import register_history  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cfd.handlers import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)[:300]) if detail else ""),
          flush=True)




def build():
    """Block -> Shell (open at the top) -> extracted Fluid; the fluid's faces and the fluid itself are the published regions."""
    doc = FoamApp.newDocument("W3Stale%s" % uuid4().hex[:6])
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 20, 20, 20
    doc.recompute()
    facade = Facade(document=doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
    register_cad(facade)
    register_history(facade)
    register_cfd(facade)
    register_naming(facade)
    register_publish(facade)

    def run(op, **params):
        return facade.execute(Command(op, Actor.USER, Source.GUI, facade.head, uuid4().hex, params))

    top = next(i for i, f in enumerate(box.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20) < 1e-6)
    r = run("CAD.SHELL", base="Block", faces=[top], thickness=Quantity(2, "mm"), name="Shell")
    assert r.succeeded, r.message
    rim = next(i for i, f in enumerate(doc.Shell.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20) < 1e-6)
    r = run("CFD.EXTRACT_INTERNAL", walls=["Shell"], openings=["Shell.Face%d" % rim], name="Fluid")
    assert r.succeeded, r.message
    fluid = next(o for o in doc.Objects if o.Name.startswith("Fluid"))
    n = len(fluid.Shape.Faces)
    r = run("SEM.SURFACE.CREATE", name="Housing wall", role="wall",
            members=["Shell.Face%d" % i for i in range(1, len(doc.Shell.Shape.Faces) + 1)])
    assert r.succeeded, r.message
    r = run("SEM.SURFACE.CREATE", name="Fluid boundary", role="wall",
            members=["%s.Face%d" % (fluid.Name, i) for i in range(1, n + 1)])
    assert r.succeeded, r.message
    r = run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=[fluid.Name])
    assert r.succeeded, r.message
    return doc, run, fluid


def validation(run):
    result = run("PUB.VALIDATE_PACKAGE", require_fluid_volume=True)
    payload = next((a.payload for a in result.artifacts if a.kind == "package_validation"), None)
    return result, payload


def stale_rows(payload):
    return [b for b in (payload or {}).get("blocking", []) if "STALE" in b["id"]]


def main():
    out = Path(tempfile.mkdtemp(prefix="w3_cfd_stale_"))

    print("\nCONTROL: a fresh model is publishable")
    doc, run, fluid = build()
    _, payload = validation(run)
    check("fresh fluid: validation ran and is publishable", payload is not None and payload["publishable"],
          (payload or {}).get("blocking"))
    check("fresh fluid: no stale finding", not stale_rows(payload))

    print("\nA. a wall edited outside the facade leaves the fluid stale")
    block = doc.Block
    block.Length = 30  # a native dimension edit, not through the facade: the shell follows, the fluid copy cannot
    doc.recompute()
    check("the wall really changed (precondition)", abs(doc.Shell.Shape.Volume - 0) > 0 and doc.Shell.Shape.BoundBox.XLength > 29)
    _, payload = validation(run)
    rows = stale_rows(payload)
    check("stale fluid: not publishable", payload is not None and not payload["publishable"], payload and payload["publishable"])
    check("stale fluid: a stale finding names the fluid object",
          any(fluid.Name in r["why"] or fluid.Name == r["entity"] for r in rows), rows)
    check("stale fluid: the finding names the next action",
          any("CFD.EXTRACT_INTERNAL" in r["why"] or "Extract" in r["why"] for r in rows), rows)
    check("stale fluid: the finding is in the Domain category",
          any(r["category"] == "domain" for r in rows), rows)
    for op in ("PUB.PUBLISH_PACKAGE", "PUB.GENERATE_EXACT", "PUB.GENERATE_MANIFEST", "PUB.GENERATE_TESSELLATION"):
        folder = out / op.replace(".", "_")
        result = run(op, output_dir=str(folder))
        written = [p.name for p in folder.glob("*")] if folder.exists() else []
        check("%s is refused" % op, not result.succeeded, result.message)
        check("%s refusal names %s" % (op, fluid.Name), fluid.Name in (result.message or ""), result.message)
        check("%s wrote nothing" % op, not written, written)

    print("\nB. the same export succeeds once the dependency is current again")
    block.Length = 20
    doc.recompute()
    _, payload = validation(run)
    check("restored wall: publishable again", payload is not None and payload["publishable"],
          (payload or {}).get("blocking"))
    folder = out / "after_fix"
    result = run("PUB.PUBLISH_PACKAGE", output_dir=str(folder))
    check("restored wall: package published", result.succeeded and (folder / "manifest.json").exists(), result.message)

    print("\nC. a facade edit whose re-extraction fails leaves the fluid stale and blocks export")
    doc, run, fluid = build()
    result = run("CAD.FEATURE.SUPPRESS", object="Shell", suppressed=True)  # no wall left: nothing encloses the fluid
    warned = any("out-of-date" in w for w in (result.warnings or ()))
    check("facade reports the fluid out of date (precondition)", warned, result.warnings)
    _, payload = validation(run)
    rows = stale_rows(payload)
    check("failed refresh: not publishable and names the fluid",
          payload is not None and not payload["publishable"] and any(fluid.Name in r["why"] for r in rows), rows)
    folder = out / "failed_refresh"
    result = run("PUB.PUBLISH_PACKAGE", output_dir=str(folder))
    check("failed refresh: PUBLISH_PACKAGE refused and nothing written",
          not result.succeeded and not (folder / "manifest.json").exists(), result.message)

    print("\nD. a successful re-extraction is not stale")
    doc, run, fluid = build()
    result = run("CAD.FEATURE.SET", object="Shell", property="Value", value=Quantity(-3, "mm"))
    check("thickness edit re-extracts (precondition)", any("re-extracted" in w for w in result.warnings), result.warnings)
    _, payload = validation(run)
    check("followed fluid: no stale finding", not stale_rows(payload), stale_rows(payload))

    print("\n%d passed, %d failed" % (passed, failed))
    if failed:
        raise SystemExit(1)
    print("ALL PASS")


main()
