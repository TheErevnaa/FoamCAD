# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify PARAM.REGENERATE and the §14.1 parameter bindings against corpus/param.

The Capability Assurance Matrix requires every V1 `certification_corpus` path to
exist AND be exercised. This check binds a parameter to a box dimension, sweeps
it, and confirms the rebuilt box volume tracks the closed-form value at each
design point (l/w/h with the swept dimension substituted). The golden is the
formula, not a reading of the operation.

The box volume is read straight from the document object after each regenerate:
a design point may land in review (reconciliation's call), which would leave the
head un-advanced for a follow-up governed measure. The geometry that was rebuilt
is what this class certifies.

§14.1 lists four places a parameter may come from, and a property is only one
of them. The binding subtrees certify the other three, on the same principle --
a binding is worth nothing unless moving the parameter moves the solid:

  corpus/param/bind_sketch      PARAM.BIND.SKETCH       a named sketch dimension
                                drives a padded rectangle: V = w * h * L.
  corpus/param/bind_spreadsheet PARAM.BIND.SPREADSHEET  an alias drives a box
                                dimension through an expression.
  corpus/param/bind_direct_edit PARAM.BIND.DIRECT_EDIT  a Direct Edit Stack
                                pull's Distance (ADR-RG1-001): pulling one
                                planar face out by d adds that face's own area
                                as a slab, V = l*w*h + (l*w)*d.

Each subtree also carries the refusal that makes acceptance mean something: a
constraint the sketch does not name, an alias the sheet does not carry, a
property the edit node does not have. All three are refused at *bind* time and
are certified as such -- a refusal that arrives at design point 1 of 200
arrives hours after the setup it was supposed to catch.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/param_corpus_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

INFO = "     ->"
_failures = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def _fixture(base):
    doc = FoamApp.newDocument(f"param_{_counter[0]}")
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = float(base["length"]), float(base["width"]), float(base["height"])
    doc.recompute()
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_param(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"param-{_counter[0]}", params=params))
    return doc, box, run


def certify_variant(subpath=("param", "variant")):
    corpus = find_corpus(*subpath)
    label = "/".join(subpath)
    if corpus is None:
        print(f"{INFO} corpus/{label} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/{label} present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        base = truth["base"]
        slug = truth["param"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        doc, box, run = _fixture(base)
        try:
            reg = run("PARAM.REGISTER", name=truth["register_name"], value=Quantity(float(base[truth["property"].lower()]), "mm"))
            if not check(reg.succeeded, f"variant {case.name}: parameter registered"):
                continue
            bind = run("PARAM.BIND.PROPERTY", parameter=slug, object="Block", property=truth["property"])
            if not check(bind.succeeded, f"variant {case.name}: bound to Block.{truth['property']}"):
                print(f"{INFO} {bind.message}")
                continue
            all_ok = True
            for point in truth["sweep"]:
                run("PARAM.REGENERATE", values={slug: Quantity(float(point["value"]), "mm")})
                vol = box.Shape.Volume
                golden = point["volume_mm3"]
                rel = abs(vol - golden) / golden if golden else abs(vol)
                if not (rel <= tol):
                    all_ok = False
                    check(False, f"variant {case.name}: {slug}={point['value']} -> V {vol:.3f} vs {golden:.3f} (rel {rel:.2e})")
            if all_ok:
                check(True, f"variant {case.name}: all {len(truth['sweep'])} design points match closed-form volume")
        finally:
            FoamApp.closeDocument(doc.Name)


def _art(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def _param_fixture():
    doc, box, run = _fixture({"length": 100, "width": 60, "height": 40})
    return doc, box, run


def sc_register_metres(box, run):
    r = run("PARAM.REGISTER", name="Block width", value=Quantity(0.06, "m"))
    p = _art(r, "parameter")
    return {"stored_value_mm": p["value"] if p else None,
            "dimension": p["dimension"] if p else None}


def sc_register_bind(box, run):
    run("PARAM.REGISTER", name="Block length", value=Quantity(100.0, "mm"))
    r = run("PARAM.BIND.PROPERTY", parameter="block_length", object="Block", property="Length")
    return {"bound": r.succeeded}


def sc_bind_and_set(box, run):
    run("PARAM.REGISTER", name="Block length", value=Quantity(100.0, "mm"))
    run("PARAM.BIND.PROPERTY", parameter="block_length", object="Block", property="Length")
    # SET stores the value in the registry; REGENERATE applies it to the bound
    # geometry. Together they move the box to the new length.
    run("PARAM.SET", parameter="block_length", value=Quantity(150.0, "mm"))
    run("PARAM.REGENERATE", values={"block_length": Quantity(150.0, "mm")})
    return {"length_after": round(box.Length.Value, 6)}


def sc_snapshot(box, run):
    run("PARAM.REGISTER", name="Block length", value=Quantity(100.0, "mm"))
    run("PARAM.BIND.PROPERTY", parameter="block_length", object="Block", property="Length")
    snap = _art(run("PARAM.COMPARE"), "geometry_snapshot")
    return {"has_block": bool(snap and "Block" in snap.get("objects", {}))}


def sc_contract(box, run):
    import tempfile  # noqa: PLC0415
    run("PARAM.REGISTER", name="Block length", value=Quantity(100.0, "mm"))
    run("PARAM.REGISTER", name="Block width", value=Quantity(60.0, "mm"))
    run("PARAM.REGISTER", name="Aspect", formula="block_length / block_width")
    run("PARAM.BIND.PROPERTY", parameter="block_length", object="Block", property="Length")
    run("PARAM.BIND.PROPERTY", parameter="block_width", object="Block", property="Width")
    out = tempfile.mkdtemp(prefix="foamcad_paramc_")
    c = _art(run("PARAM.STUDY_CONTRACT", output_dir=out), "study_contract")
    return {"parameter_count": len(c["parameters"]) if c else -1}


SCENARIOS = {
    "register_metres": sc_register_metres,
    "register_bind": sc_register_bind,
    "bind_and_set": sc_bind_and_set,
    "snapshot": sc_snapshot,
    "contract": sc_contract,
}


def certify_scenarios(subpath, label):
    corpus = find_corpus(*subpath)
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 1, f"corpus/{'/'.join(subpath)} present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        fn = SCENARIOS.get(truth["scenario"])
        if not check(fn is not None, f"{label}/{case.name}: scenario {truth['scenario']} known"):
            continue
        doc, box, run = _param_fixture()
        try:
            observed = fn(box, run)
        finally:
            FoamApp.closeDocument(doc.Name)
        for key, want in truth["expect"].items():
            got = observed.get(key)
            check(got == want, f"{label}/{case.name}: {key} == {want!r} (got {got!r})")


# ------------------------------------------------------ §14.1 bindings
#
# One fixture per binding kind. The fixtures are *built*, not operated: the
# operation under certification is the binding and the regeneration that
# follows it, so the geometry it drives has to exist first and has to be
# something whose volume is arithmetic on its own dimensions.


def _binding_facade(doc, *, direct=False):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_param(facade)
    if direct:
        register_direct(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"bind-{_counter[0]}", params=params))
    return run


def _sketch_pad_fixture(fixture):
    """A fully-constrained rectangle with two NAMED datums, padded into a box.

    Named, not indexed, because that is the only thing PARAM.BIND.SKETCH will
    accept -- a constraint's index moves the moment a line is added above it.
    """
    import Part  # noqa: PLC0415
    import Sketcher  # noqa: PLC0415

    _counter[0] += 1
    doc = FoamApp.newDocument(f"bindsk_{_counter[0]}")
    sketch = doc.addObject("Sketcher::SketchObject", "Profile")
    width, height = float(fixture["width"]), float(fixture["height"])
    corners = [FoamApp.Vector(0, 0, 0), FoamApp.Vector(width, 0, 0),
               FoamApp.Vector(width, height, 0), FoamApp.Vector(0, height, 0)]
    for i in range(4):
        sketch.addGeometry(Part.LineSegment(corners[i], corners[(i + 1) % 4]), False)
    for i in range(4):
        sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    sketch.addConstraint(Sketcher.Constraint("Horizontal", 0))
    sketch.addConstraint(Sketcher.Constraint("Horizontal", 2))
    sketch.addConstraint(Sketcher.Constraint("Vertical", 1))
    sketch.addConstraint(Sketcher.Constraint("Vertical", 3))
    sketch.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
    sketch.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, width))
    sketch.renameConstraint(sketch.ConstraintCount - 1, "profile_width")
    sketch.addConstraint(Sketcher.Constraint("DistanceY", 1, 1, 1, 2, height))
    sketch.renameConstraint(sketch.ConstraintCount - 1, "profile_height")
    doc.recompute()

    pad = doc.addObject("Part::Extrusion", "Pad")
    pad.Base = sketch
    pad.DirMode = "Normal"
    pad.LengthFwd = float(fixture["pad_length"])
    pad.Solid = True
    doc.recompute()
    return doc, pad, _binding_facade(doc), sketch.Name, "constraint"


def _spreadsheet_fixture(fixture):
    """A box whose driven dimension is an expression on a spreadsheet alias."""
    _counter[0] += 1
    doc = FoamApp.newDocument(f"bindss_{_counter[0]}")
    sheet = doc.addObject("Spreadsheet::Sheet", "Params")
    driven = str(fixture["driven_property"])
    seed = float(fixture[driven.lower()])
    sheet.set("B1", repr(seed))
    sheet.setAlias("B1", str(fixture["alias"]))
    doc.recompute()

    box = doc.addObject("Part::Box", "Plate")
    box.Length = float(fixture["length"])
    box.Width = float(fixture["width"])
    box.Height = float(fixture["height"])
    box.setExpression(driven, f"{sheet.Name}.{fixture['alias']}")
    doc.recompute()
    return doc, box, _binding_facade(doc), sheet.Name, "alias"


def _direct_edit_fixture(fixture):
    """A Direct Edit Stack pull above a plain box (ADR-RG1-001).

    The stack node is an ordinary document object carrying a `Distance`, which
    is exactly why §14.4's binding is implementable at all.
    """
    _counter[0] += 1
    doc = FoamApp.newDocument(f"bindde_{_counter[0]}")
    box = doc.addObject("Part::Box", "Blank")
    box.Length = float(fixture["length"])
    box.Width = float(fixture["width"])
    box.Height = float(fixture["height"])
    doc.recompute()
    run = _binding_facade(doc, direct=True)

    top = max(range(1, len(box.Shape.Faces) + 1),
              key=lambda i: box.Shape.Faces[i - 1].CenterOfMass.z)
    result = run("DIRECT.PULL.PLANAR", base=box.Name, faces=[top],
                 distance=Quantity(float(fixture["authored_distance"]), "mm"),
                 name="Pulled")
    if not result.created:
        return doc, None, run, None, "property"
    node = doc.getObject(result.created[0].identifier)
    return doc, node, run, node.Name, "property"


_BINDING_FIXTURES = {
    "sketch": _sketch_pad_fixture,
    "spreadsheet": _spreadsheet_fixture,
    "direct_edit": _direct_edit_fixture,
}

_BINDING_OPERATION = {
    "sketch": "PARAM.BIND.SKETCH",
    "spreadsheet": "PARAM.BIND.SPREADSHEET",
    "direct_edit": "PARAM.BIND.DIRECT_EDIT",
}


def _seed_value(truth):
    """The value the parameter is registered at: what the fixture was built at."""
    fixture = truth["fixture"]
    kind = truth["binding"]
    if kind == "direct_edit":
        return float(fixture["authored_distance"])
    if kind == "spreadsheet":
        return float(fixture[str(fixture["driven_property"]).lower()])
    return float(fixture["height"] if truth["target"] == "profile_height"
                 else fixture["width"])


def _within(observed, golden, tol):
    if golden == 0:
        return abs(observed) <= tol
    return abs(observed - golden) / abs(golden) <= tol


def _certify_binding_case(label, name, truth):
    kind = truth["binding"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    doc, solid, run, target_object, keyword = _BINDING_FIXTURES[kind](truth["fixture"])
    try:
        if not check(solid is not None, f"{label}/{name}: fixture built"):
            return
        as_built = truth.get("authored_volume_mm3", truth["base_volume_mm3"])
        volume = solid.Shape.Volume
        check(_within(volume, as_built, tol),
              f"{label}/{name}: fixture volume {volume:.6f} == closed form "
              f"{as_built:.6f}")

        reg = run("PARAM.REGISTER", name=truth["register_name"],
                  value=Quantity(_seed_value(truth), "mm"))
        if not check(reg.succeeded, f"{label}/{name}: parameter registered"):
            print(f"{INFO} {reg.message}")
            return

        bind = run(_BINDING_OPERATION[kind], parameter=truth["param"],
                   object=target_object, **{keyword: truth["target"]})
        expect = truth["expect"]

        if expect.get("bound") is False:
            # One refusal shape for all three binding kinds (§14.1). It used to
            # be two: the direct-edit binding committed and only failed at the
            # first PARAM.REGENERATE, which is the failure the bind-time check
            # exists to prevent. Certifying the *timing*, not only the outcome,
            # is what keeps that from coming back.
            check(expect.get("refused_at") == "bind",
                  f"{label}/{name}: the golden requires the refusal at bind "
                  f"time (refused_at={expect.get('refused_at')!r})")
            check(bind.status is not LifecycleState.COMMITTED,
                  f"{label}/{name}: binding to {truth['target']!r} is refused "
                  f"at bind time ({bind.status.value})")
            check(bool(bind.message) and truth["target"] in bind.message,
                  f"{label}/{name}: and the refusal names the target it could "
                  f"not find")
            if expect.get("geometry_unchanged"):
                check(_within(solid.Shape.Volume, as_built, tol),
                      f"{label}/{name}: and the geometry is untouched "
                      f"({solid.Shape.Volume:.6f})")
                # A refused bind must leave the parameter *unbound*, not
                # half-bound. Asking for a design point afterwards is how that
                # is told apart from a bind that recorded itself anyway: a
                # half-bound parameter would drive an unverified target here.
                run("PARAM.REGENERATE",
                    values={truth["param"]: Quantity(_seed_value(truth) + 4.0, "mm")})
                check(_within(solid.Shape.Volume, as_built, tol),
                      f"{label}/{name}: and a design point requested afterwards "
                      f"still moves nothing ({solid.Shape.Volume:.6f})")
            return

        if not check(bind.succeeded,
                     f"{label}/{name}: bound to {target_object}.{truth['target']}"):
            print(f"{INFO} {bind.message}")
            return
        if expect.get("warns_not_recovered_intent"):
            check(any("not recovered CAD intent" in w for w in bind.warnings),
                  f"{label}/{name}: §14.4's warning is attached "
                  f"({len(bind.warnings)} warning(s))")

        all_ok = True
        for point in truth["sweep"]:
            run("PARAM.REGENERATE",
                values={truth["param"]: Quantity(float(point["value"]), "mm")})
            observed = solid.Shape.Volume
            golden = point["volume_mm3"]
            if not _within(observed, golden, tol):
                all_ok = False
                check(False, f"{label}/{name}: {truth['param']}={point['value']} "
                             f"-> V {observed:.6f} vs {golden:.6f}")
        if all_ok:
            check(True, f"{label}/{name}: all {len(truth['sweep'])} design points "
                        f"match the closed-form volume")
    finally:
        FoamApp.closeDocument(doc.Name)


def certify_bindings(subpath, label):
    corpus = find_corpus(*subpath)
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = []
    for path in sorted(corpus.iterdir()):
        source = path / "expected" / "truth.json"
        if not source.exists():
            continue
        truth = json.loads(source.read_text(encoding="utf-8"))
        # A case is executable when its truth.json carries every field this
        # check reads. One that does not is named rather than skipped in
        # silence: an unexercised corpus case is what "exist AND be exercised"
        # exists to catch.
        missing = [k for k in ("binding", "fixture", "expect", "target",
                               "param", "register_name", "tolerance_basis")
                   if k not in truth]
        if missing:
            print(f"{INFO} {label}/{path.name}: truth.json does not carry "
                  f"{missing}; not executed by this check")
            continue
        cases.append((path, truth))
    check(len(cases) >= 2, f"corpus/{'/'.join(subpath)} present with {len(cases)} case(s)")
    for case, truth in cases:
        if not check(truth["binding"] in _BINDING_FIXTURES,
                     f"{label}/{case.name}: binding {truth['binding']} known"):
            continue
        _certify_binding_case(label, case.name, truth)


def _section(label, fn, *args) -> None:
    """Run one certify section, converting an abort into a visible failure.

    A KeyError from corpus schema drift used to escape `main()`. Because
    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing the traceback, every later section silently stopped running while
    the runner still graded the check PASS on its partial [PASS] count.

    A section that cannot run is a failure of that section, and must not take
    the others down with it -- the same rule 10.3 states for batch defeaturing.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def main() -> int:
    print("=" * 72)
    print("FoamCAD parametric corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)
    _section("[1] Certify PARAM.REGENERATE against corpus/param/variant",
             certify_variant, ("param", "variant"))
    _section("[1b] Certify PARAM.REGENERATE against corpus/param/topology",
             certify_variant, ("param", "topology"))
    # corpus/param (register/bind/set) has its cases directly under the dir; the
    # compare/contract cases live in subdirectories.
    _section("[param] corpus/param", certify_scenarios, ("param",), "param")
    _section("[param/compare] corpus/param/compare",
             certify_scenarios, ("param", "compare"), "param/compare")
    _section("[param/contract] corpus/param/contract",
             certify_scenarios, ("param", "contract"), "param/contract")

    _section("[2] Certify PARAM.BIND.SKETCH against corpus/param/bind_sketch",
             certify_bindings, ("param", "bind_sketch"), "param/bind_sketch")
    _section("[3] Certify PARAM.BIND.SPREADSHEET against corpus/param/bind_spreadsheet",
             certify_bindings, ("param", "bind_spreadsheet"), "param/bind_spreadsheet")
    _section("[4] Certify PARAM.BIND.DIRECT_EDIT against corpus/param/bind_direct_edit",
             certify_bindings, ("param", "bind_direct_edit"), "param/bind_direct_edit")

    print("\n" + "=" * 72)
    if _failures:
        print(f"PARAM CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("PARAM CORPUS CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
