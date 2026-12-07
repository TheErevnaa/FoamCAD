# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify the publication gate and the §17 package contract against corpus/publish.

  PUB.VALIDATE_PACKAGE  -> a fully-named model is publishable; an under-named one
                           is blocked with a PARTITION.UNASSIGNED_FACE finding.
  PUB.PUBLISH_PACKAGE   -> a valid model writes a package; an invalid one is
                           refused and writes nothing.

Behavioural truth is fixed by construction (name all six box faces + the volume
-> publishable; leave faces unnamed -> blocked).

The rest of §17 is what is *in* the package, and each part is certified against a golden the fixture's own arithmetic fixes:

  PUB.GENERATE_EXACT (§17.1)        the STEP is re-imported and its volume
                                    compared with the primitive's closed form.
  PUB.GENERATE_TESSELLATION (§17.2) the STL is re-read and its volume computed
                                    by the divergence theorem. A box's faces are
                                    planar, so the deficit is zero; a cylinder's
                                    tessellation is inscribed, so the deficit is
                                    non-negative and bounded by 1.5*d/R -- a
                                    tolerance derived from the tessellation
                                    parameters, recorded in tolerance_basis.
  PUB.GENERATE_MANIFEST (§17.3)     the manifest lists exactly the regions the
                                    fixture named: counts, export names, member
                                    counts and areas are box arithmetic, and
                                    §17.3's field list is asserted as a field list.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/publish_corpus_check.py
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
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


def _fixture():
    doc = FoamApp.newDocument(f"pub_{_counter[0]}")
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
    doc.recompute()
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_naming(facade)
    register_publish(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"pub-{_counter[0]}", params=params))
    faces = [f"Block.Face{i}" for i in range(1, len(box.Shape.Faces) + 1)]
    return doc, run, faces


def _name_all(run, faces):
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
    run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])


def _validation(run):
    r = run("PUB.VALIDATE_PACKAGE")
    return next((a.payload for a in r.artifacts if a.kind == "package_validation"), None)


def sc_named_publishable(run, faces):
    _name_all(run, faces)
    rep = _validation(run)
    return {"publishable": bool(rep and rep["publishable"])}


def sc_undernamed_blocked(run, faces):
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])
    rep = _validation(run)
    blocking = rep["blocking"] if rep else []
    return {"publishable": bool(rep and rep["publishable"]),
            "blocking_has_unassigned": any(f["id"] == "PARTITION.UNASSIGNED_FACE" for f in blocking)}


def sc_publish_valid(run, faces):
    _name_all(run, faces)
    out = Path(tempfile.mkdtemp(prefix="foamcad_pub_"))
    r = run("PUB.PUBLISH_PACKAGE", output_dir=str(out))
    return {"published": r.status is LifecycleState.COMMITTED,
            "wrote_files": len(list(out.glob("*"))) > 0}


def sc_publish_invalid(run, faces):
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    out = Path(tempfile.mkdtemp(prefix="foamcad_pubx_"))
    r = run("PUB.PUBLISH_PACKAGE", output_dir=str(out))
    return {"published": r.status is LifecycleState.COMMITTED,
            "wrote_files": len(list(out.glob("*"))) > 0}


SCENARIOS = {
    "named_publishable": sc_named_publishable,
    "undernamed_blocked": sc_undernamed_blocked,
    "publish_valid": sc_publish_valid,
    "publish_invalid": sc_publish_invalid,
}


# ------------------------------------------------- §17 package contract
#
# These cases need a fixture the case file describes (a box or a cylinder, with
# a named partition of its faces), so they get their own builder rather than
# the fixed box above.


def _package_fixture(truth):
    """Build the case's solid, name its partition, and return a runner.

    The naming is fixture construction, not the operation under test: Contract
    E.4 refuses to produce anything at all from an unnamed partition, so the
    generate operations have nothing to certify until the boundary is named.
    """
    _counter[0] += 1
    spec = truth["fixture"]
    doc = FoamApp.newDocument(f"pkg_{_counter[0]}")
    if spec["type"] == "cylinder":
        obj = doc.addObject("Part::Cylinder", "Tube")
        obj.Radius = float(spec["radius"])
        obj.Height = float(spec["height"])
    else:
        obj = doc.addObject("Part::Box", "Duct")
        obj.Length = float(spec["length"])
        obj.Width = float(spec["width"])
        obj.Height = float(spec["height"])
    doc.recompute()

    graph = RevisionGraph(root_actor="user")
    regions = RegionTable()
    facade = Facade(graph=graph, regions=regions,
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_naming(facade)
    register_publish(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"pkg-{_counter[0]}", params=params))

    named = True
    for region in truth["regions"]:
        members = [f"{obj.Name}.Face{i}" for i in region["face_indices"]]
        result = run("SEM.SURFACE.CREATE", name=region["display_name"],
                     role=region["role"], members=members)
        named = named and result.succeeded
    volume_name = truth.get("volume_region", {}).get("display_name", "Air")
    result = run("SEM.VOLUME.CREATE", name=volume_name, role="fluid_volume",
                 members=[obj.Name])
    named = named and result.succeeded
    return doc, obj, run, named


def _within(observed, golden, tol):
    if golden == 0:
        return abs(observed) <= tol
    return abs(observed - golden) / abs(golden) <= tol


def _stl_volume(path):
    """Volume and triangle count of an ASCII STL, by the divergence theorem.

    Read from the published file rather than the in-memory shape: the file is
    what FoamMesh receives, and a tessellation that is only correct before it
    is written is not a published tessellation. The sign of the sum depends on
    the global facet orientation, which the writer sets to `normal 0 0 0`, so
    the magnitude is what is meaningful.
    """
    total = 0.0
    triangles = 0
    corners = []
    with open(path, encoding="ascii") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped.startswith("vertex "):
                continue
            corners.append([float(v) for v in stripped.split()[1:4]])
            if len(corners) == 3:
                a, b, c = corners
                total += (
                    a[0] * (b[1] * c[2] - b[2] * c[1])
                    - a[1] * (b[0] * c[2] - b[2] * c[0])
                    + a[2] * (b[0] * c[1] - b[1] * c[0])
                ) / 6.0
                triangles += 1
                corners = []
    return abs(total), triangles


def certify_generate_exact(label, name, truth, run, out):
    """PUB.GENERATE_EXACT (§17.1): the B-rep survives the round trip."""
    import Part  # noqa: PLC0415

    expect = truth["expect"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    result = run("PUB.GENERATE_EXACT", output_dir=str(out))
    if not check(result.succeeded, f"{label}/{name}: exact geometry generated "
                                   f"({result.status.value})"):
        print(f"{INFO} {result.message}")
        return
    step = out / "geometry.step"
    if not check(step.exists() is expect["wrote_exact_geometry"],
                 f"{label}/{name}: geometry.step written"):
        return
    volume = Part.read(str(step)).Volume
    golden = expect["reimported_volume_mm3"]
    check(_within(volume, golden, tol),
          f"{label}/{name}: re-imported volume {volume:.6f} == closed form "
          f"{golden:.6f} (tol {tol:g} rel)")


def certify_generate_tessellation(label, name, truth, run, out):
    """PUB.GENERATE_TESSELLATION (§17.2): faceted, and within its own tolerance."""
    expect = truth["expect"]
    result = run("PUB.GENERATE_TESSELLATION", output_dir=str(out))
    if not check(result.succeeded, f"{label}/{name}: tessellation generated "
                                   f"({result.status.value})"):
        print(f"{INFO} {result.message}")
        return
    payload = next((a.payload for a in result.artifacts if a.kind == "tessellation"), {})
    check(payload.get("deviation_mm") == truth["deviation_mm"],
          f"{label}/{name}: the deviation the tolerance is derived from is the "
          f"one recorded ({payload.get('deviation_mm')} mm, §17.2)")

    stl = out / "geometry.stl"
    if not check(stl.exists(), f"{label}/{name}: geometry.stl written"):
        return
    volume, triangles = _stl_volume(stl)
    check(triangles >= expect["triangles_min"],
          f"{label}/{name}: {triangles} triangle(s) written "
          f"(>= {expect['triangles_min']} by construction)")
    check(triangles == payload.get("triangles"),
          f"{label}/{name}: the file carries the triangle count the operation "
          f"reported ({payload.get('triangles')})")

    if "mesh_volume_mm3" in expect:
        golden = expect["mesh_volume_mm3"]
        tol = expect["deficit_rel_max"]
        check(_within(volume, golden, tol),
              f"{label}/{name}: mesh volume {volume:.6f} == exact {golden:.6f} "
              f"(planar faces tessellate exactly; tol {tol:g} rel)")
        return

    exact = expect["exact_volume_mm3"]
    deficit = (exact - volume) / exact
    check(deficit >= expect["deficit_rel_min"],
          f"{label}/{name}: the tessellation is inscribed, not larger than the "
          f"solid (deficit {deficit:.3e} >= {expect['deficit_rel_min']:g})")
    check(deficit <= expect["deficit_rel_max"],
          f"{label}/{name}: and within the chordal bound derived from "
          f"deviation_mm ({deficit:.3e} <= {expect['deficit_rel_max']:.3e})")


def certify_generate_manifest(label, name, truth, run, out):
    """PUB.GENERATE_MANIFEST (§17.3): exactly the regions the fixture named."""
    expect = truth["expect"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    result = run("PUB.GENERATE_MANIFEST", output_dir=str(out))
    if not check(result.succeeded, f"{label}/{name}: manifest generated "
                                   f"({result.status.value})"):
        print(f"{INFO} {result.message}")
        return
    path = out / "manifest.json"
    if not check(path.exists(), f"{label}/{name}: manifest.json written"):
        return
    text = path.read_text(encoding="utf-8")
    manifest = json.loads(text)

    missing = [f for f in expect["required_fields_present"] if f not in manifest]
    check(not missing,
          f"{label}/{name}: every §17.3 manifest field is present "
          f"(missing: {missing})")

    surfaces = manifest["semantics"]["surfaces"]
    volumes = manifest["semantics"]["volumes"]
    check(len(surfaces) == expect["surface_count"],
          f"{label}/{name}: {len(surfaces)} surface(s), fixture named "
          f"{expect['surface_count']}")
    check(len(volumes) == expect["volume_count"],
          f"{label}/{name}: {len(volumes)} volume(s), fixture named "
          f"{expect['volume_count']}")
    check(sorted(s["export_name"] for s in surfaces) == expect["export_names"],
          f"{label}/{name}: the export names are the fixture's "
          f"({sorted(s['export_name'] for s in surfaces)})")
    check(sorted(v["export_name"] for v in volumes) == expect["volume_export_names"],
          f"{label}/{name}: and so are the volume export names")

    counts = {s["export_name"]: s["member_count"] for s in surfaces}
    check(counts == expect["member_counts"],
          f"{label}/{name}: each region carries the faces the fixture gave it "
          f"({counts})")
    body_counts = {v["export_name"]: v["body_count"] for v in volumes}
    check(body_counts == expect["volume_body_counts"],
          f"{label}/{name}: and the volume carries its body ({body_counts})")

    # §17.3's volume field, and the quantity FoamMesh reconciles a cell zone
    # against. Asserted by value because it was computed for the product's
    # whole history as the sum of the region members' *face-signature areas* --
    # a volume member is a whole solid and carries no face signature, so the
    # sum was over an empty dict and a 240000 mm^3 box published `"volume": 0`
    # beside a `body_count` of 1. body_count alone could not see that: it was
    # right the whole time.
    if "volume_mm3" in expect:
        observed_volumes = {v["export_name"]: v["volume"] for v in volumes}
        volumes_ok = True
        for export_name, golden in expect["volume_mm3"].items():
            got = observed_volumes.get(export_name)
            if got is None or not _within(got, golden, tol):
                volumes_ok = False
                check(False, f"{label}/{name}: volume region {export_name} "
                             f"publishes {got!r}, closed form {golden}")
        if volumes_ok:
            check(True, f"{label}/{name}: every volume region publishes the "
                        f"enclosed volume of its solids, not zero "
                        f"({observed_volumes})")

    areas_ok = True
    areas = {s["export_name"]: s["area"] for s in surfaces}
    for export_name, golden in expect["areas_mm2"].items():
        observed = areas.get(export_name)
        if observed is None or not _within(observed, golden, tol):
            areas_ok = False
            check(False, f"{label}/{name}: {export_name} area {observed} vs "
                         f"closed form {golden}")
    if areas_ok:
        check(True, f"{label}/{name}: every region's area is the sum of the box "
                    f"faces assigned to it ({len(areas)} region(s))")

    if expect.get("carries_no_face_token"):
        leaked = re.findall(r"\b(?:Face|Edge|Vertex)\d+\b", text)
        check(not leaked, f"{label}/{name}: no topological token reaches the "
                          f"manifest (§12.18) {sorted(set(leaked))}")


def certify_deviation_controls_mesh(label, name, truth, run, out):
    """§17.2: the deviation the package publishes must describe the mesh in it.

    `certify_generate_tessellation` asserts one mesh against the bound derived
    from one deviation. A mesh built at any *finer* deviation satisfies that
    bound too, so the case passed throughout the period when `deviation_mm`
    reached the manifest and never reached the mesher:
    `Shape.tessellate(t)` keeps an existing triangulation when it is already at
    least as fine as the request, so a cylinder answered 0.1, 1, 2 and 5 mm
    with the same 500 triangles and the same volume every time. A published
    number that does not describe the artifact is a false description of it,
    and no single-mesh bound can see that.

    This case compares. It asks for each authored deviation in turn -- finest
    first, the order that used to fail -- and certifies:

      * how many distinct meshes the requests may produce (one per deviation
        below the angular clamp; exactly one above it);
      * that the facet counts move the right way, in the ratio the derived
        angular criteria fix;
      * that the coarsest request answers with its own mesh whether or not a
        finer one was published into the same document first -- compared
        against the same request made alone, in a fresh fixture;
      * that every mesh is inscribed and inside its own chordal bound, which
        is what makes `deviation_is_upper_bound: true` true rather than
        convenient.
    """
    expect = truth["expect"]
    exact = expect["exact_volume_mm3"]
    observed = []

    for index, deviation in enumerate(truth["deviations_mm"]):
        target = out / f"deviation_{index}"
        result = run("PUB.GENERATE_TESSELLATION", output_dir=str(target),
                     deviation_mm=Quantity(deviation, "mm"))
        if not check(result.succeeded,
                     f"{label}/{name}: tessellation at {deviation} mm generated "
                     f"({result.status.value})"):
            print(f"{INFO} {result.message}")
            return
        payload = next(
            (a.payload for a in result.artifacts if a.kind == "tessellation"), {}
        )
        stl = target / "geometry.stl"
        if not check(stl.exists(),
                     f"{label}/{name}: geometry.stl written at {deviation} mm"):
            return
        volume, triangles = _stl_volume(stl)
        observed.append({"deviation": deviation, "triangles": triangles,
                         "volume": volume})

        check(payload.get("deviation_mm") == deviation,
              f"{label}/{name}: the deviation asked for is the one recorded "
              f"({payload.get('deviation_mm')} mm, §17.2)")
        golden_angular = expect["angular_deflection_rad_by_deviation"][str(deviation)]
        check(abs(payload.get("angular_deflection_rad", -1) - golden_angular) < 1e-12,
              f"{label}/{name}: and the derived angular criterion is recorded "
              f"with it ({payload.get('angular_deflection_rad')} rad == "
              f"{golden_angular})")
        check(payload.get("deviation_is_upper_bound") is True,
              f"{label}/{name}: the deviation is published as a bound, not as "
              f"an achieved chordal error")
        check(triangles == payload.get("triangles"),
              f"{label}/{name}: the file at {deviation} mm carries the triangle "
              f"count the operation reported ({payload.get('triangles')})")

    counts = [o["triangles"] for o in observed]
    check(len(set(counts)) == expect["distinct_triangle_counts"],
          f"{label}/{name}: {len(set(counts))} distinct mesh(es) from "
          f"{len(counts)} deviation(s), expected "
          f"{expect['distinct_triangle_counts']} {counts}")

    ascending = sorted(observed, key=lambda o: o["deviation"])
    if expect["triangles_decrease_with_deviation"]:
        check(all(a["triangles"] > b["triangles"]
                  for a, b in zip(ascending, ascending[1:])),
              f"{label}/{name}: a coarser deviation produces strictly fewer "
              f"triangles ({[o['triangles'] for o in ascending]})")
    else:
        check(len(set(counts)) == 1,
              f"{label}/{name}: above the angular clamp both deviations "
              f"produce the one mesh ({counts})")

    if "triangle_ratio" in expect:
        ratio = ascending[0]["triangles"] / ascending[-1]["triangles"]
        check(_within(ratio, expect["triangle_ratio"],
                      expect["triangle_ratio_tol_rel"]),
              f"{label}/{name}: the facet counts are in the inverse ratio of "
              f"the derived angular criteria ({ratio:.4f} == "
              f"{expect['triangle_ratio']:.4f}, tol "
              f"{expect['triangle_ratio_tol_rel']:g} rel)")

    for entry in observed:
        deficit = (exact - entry["volume"]) / exact
        bound = expect["deficit_rel_max_by_deviation"][str(entry["deviation"])]
        check(deficit >= expect["deficit_rel_min"],
              f"{label}/{name}: the {entry['deviation']} mm mesh is inscribed, "
              f"not larger than the solid (deficit {deficit:.3e})")
        check(deficit <= bound,
              f"{label}/{name}: and inside its own chordal bound "
              f"({deficit:.3e} <= {bound:.3e})")

    if expect["volume_converges_with_finer_deviation"]:
        check(all(a["volume"] > b["volume"]
                  for a, b in zip(ascending, ascending[1:])),
              f"{label}/{name}: a finer deviation puts the mesh volume "
              f"strictly closer to the solid "
              f"({[round(o['volume'], 4) for o in ascending]})")
    else:
        check(len({round(o["volume"], 6) for o in observed}) == 1,
              f"{label}/{name}: one mesh, so one volume "
              f"({[round(o['volume'], 4) for o in observed]})")

    if not expect.get("coarsest_alone_matches"):
        return

    # The defect proper: history must not decide the answer. The coarsest
    # request was just made into a document that had already been tessellated
    # finer; make it again into a document that has not, and require the same
    # mesh. Before the fix the first of those returned the finer mesh while its
    # manifest recorded the coarser deviation.
    coarsest = ascending[-1]
    doc, _obj, alone_run, named = _package_fixture(truth)
    try:
        if not check(named, f"{label}/{name}: the fresh fixture's partition is named"):
            return
        alone_out = Path(tempfile.mkdtemp(prefix="foamcad_alone_"))
        result = alone_run("PUB.GENERATE_TESSELLATION", output_dir=str(alone_out),
                           deviation_mm=Quantity(coarsest["deviation"], "mm"))
        if not check(result.succeeded,
                     f"{label}/{name}: the same deviation alone generated "
                     f"({result.status.value})"):
            print(f"{INFO} {result.message}")
            return
        _volume, alone_triangles = _stl_volume(alone_out / "geometry.stl")
        check(alone_triangles == coarsest["triangles"],
              f"{label}/{name}: {coarsest['deviation']} mm produces the same "
              f"mesh whether or not a finer deviation was published first "
              f"({coarsest['triangles']} == {alone_triangles}); no cached "
              f"triangulation leaks between requests")
    finally:
        FoamApp.closeDocument(doc.Name)


PACKAGE_SCENARIOS = {
    "generate_exact": certify_generate_exact,
    "generate_tessellation": certify_generate_tessellation,
    "deviation_controls_mesh": certify_deviation_controls_mesh,
    "generate_manifest": certify_generate_manifest,
}


def _cases(corpus):
    """(directory, truth) for every authored case under *corpus*."""
    out = []
    for path in sorted(corpus.iterdir()):
        truth = path / "expected" / "truth.json"
        if truth.exists():
            out.append((path, json.loads(truth.read_text(encoding="utf-8"))))
    return out


def _select(cases, required, label):
    """Split cases into the ones this check can execute and the ones it cannot.

    A case is executable when its truth.json carries every field the check
    reads. Cases that do not are reported by name rather than skipped in
    silence: a corpus case nobody executes is exactly what the Capability
    Assurance Matrix's "exist AND be exercised" rule exists to catch.
    """
    mine, foreign = [], []
    for path, truth in cases:
        (mine if all(key in truth for key in required) else foreign).append((path, truth))
    for path, truth in foreign:
        print(f"{INFO} {label}/{path.name}: truth.json does not carry "
              f"{sorted(set(required) - set(truth))}; not executed by this check")
    return mine


def certify_package(subpath, label):
    """The §17.1-17.3 generate operations, from cases in corpus/publish."""
    corpus = find_corpus(*subpath)
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = [(p, t) for p, t in _cases(corpus) if t.get("scenario") in PACKAGE_SCENARIOS]
    cases = _select(cases, ("regions", "fixture", "expect", "tolerance_basis"), label)
    check(len(cases) >= 3, f"{len(cases)} package-content case(s) present")
    for case, truth in cases:
        doc, _obj, run, named = _package_fixture(truth)
        try:
            if not check(named, f"{label}/{case.name}: the fixture's partition is named"):
                continue
            out = Path(tempfile.mkdtemp(prefix="foamcad_pkg_"))
            PACKAGE_SCENARIOS[truth["scenario"]](label, case.name, truth, run, out)
        finally:
            FoamApp.closeDocument(doc.Name)


def certify_validate():
    """The scenario-driven cases in corpus/publish that run on a shared fixture."""
    corpus = find_corpus("publish")
    if corpus is None:
        print(f"{INFO} corpus/publish not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 3, f"corpus/publish present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        if truth["scenario"] in PACKAGE_SCENARIOS and "regions" in truth:
            continue  # section [2]: they need the case's own fixture
        fn = SCENARIOS.get(truth["scenario"])
        if not check(fn is not None, f"publish/{case.name}: scenario {truth['scenario']} known"):
            continue
        doc, run, faces = _fixture()
        try:
            observed = fn(run, faces)
        finally:
            FoamApp.closeDocument(doc.Name)
        for key, want in truth["expect"].items():
            got = observed.get(key)
            check(got == want, f"publish/{case.name}: {key} == {want!r} (got {got!r})")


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
    print("FoamCAD publish corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    _section("[1] Certify PUB.VALIDATE_PACKAGE / PUBLISH_PACKAGE against corpus/publish",
             certify_validate)
    _section("[2] Certify PUB.GENERATE_{EXACT,TESSELLATION,MANIFEST} against corpus/publish",
             certify_package, ("publish",), "publish")

    print("\n" + "=" * 72)
    if _failures:
        print(f"PUBLISH CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("PUBLISH CORPUS CHECK: ALL CHECKS PASSED")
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
