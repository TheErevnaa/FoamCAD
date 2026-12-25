# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC3 check: the Model workspace is a usable CAD environment.

Master Plan FC3 exit criteria:

    1. Users can create representative parts from scratch.
    2. Existing FoamCAD models retain editing capability.
    3. FoamCAD does not require the CFD workflow to perform general CAD work.

Criterion 3 is the one worth stating plainly, because it is a product claim
rather than a technical one. 3.4 makes Model and Prepare equal journeys, and
2.2 says FoamCAD "should not force users into a CFD workflow when they only
want to model or modify a component". This check therefore builds a real part
without creating a single semantic region, and asserts that nothing blocked it.

Run:  foamcadcmd Test/fc3_model_workspace_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    ExecutionMode,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
from foamcad.revision import OperationJournal, RevisionGraph, SoftwareStamp  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []
_counter = [0]


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def run(facade, graph, command_id, source=Source.GUI, actor=Actor.USER, **params):
    """Issue a command through the Facade, the way a toolbar button would."""
    _counter[0] += 1
    return facade.execute(
        Command(
            command_id=command_id,
            actor=actor,
            source=source,
            expected_revision=graph.head,
            idempotency_key=f"fc3-{_counter[0]}",
            params=params,
        )
    )


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="foamcad_fc3_"))
    print("=" * 72)
    print("FoamCAD FC3 Model workspace check")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    doc = FoamApp.newDocument("fc3")
    doc_name = doc.Name

    graph = RevisionGraph(
        root_actor="user",
        software=SoftwareStamp(
            foamcad="0.1.0", core=".".join(FoamApp.Version()[0:3]), occt="bundled"
        ),
    )
    regions = RegionTable()
    journal = OperationJournal()
    facade = Facade(
        graph=graph,
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=journal,
        document=doc,
    )

    # ------------------------------------------------- handler registration
    print("\n[1] Model workspace operations are registered")

    registered = register_all(facade)
    check(len(registered) >= 23, f"{len(registered)} CAD operations bound to the Facade")

    # FC3 completion: the workspace must run everything it advertises.
    registry = CapabilityRegistry.from_csv()
    v1_cad = {
        c.operation_id
        for c in registry.family("cad_modelling")
        if c.release_class.value == "V1"
    }
    uncovered = sorted(v1_cad - set(registered))
    check(not uncovered, f"every V1 CAD operation has a handler (uncovered: {uncovered})")
    check("CAD.PAD" in registered, "CAD.PAD available")
    check("CAD.MEASURE" in registered, "CAD.MEASURE available")

    # --------------------------------------- criterion 1: part from scratch
    print("\n[2] Create a representative part from scratch (exit criterion 1)")

    # A bracket: padded rectangular plate, a boss, a bore through it, rounded.
    result = run(
        facade, graph, "CAD.SKETCH.CONSTRAIN",
        name="Profile", plane="XY",
        width=Quantity(80.0, "mm"), height=Quantity(60.0, "mm"),
    )
    check(result.succeeded, f"constrained rectangular profile: {result.status.value}")
    if not result.succeeded:
        print(f"{INFO} {result.message}")
        return report()
    profile = result.created[0].identifier

    result = run(
        facade, graph, "CAD.PAD",
        name="Plate", profile=profile, length=Quantity(10.0, "mm"),
    )
    check(result.succeeded, f"pad the profile into a solid: {result.status.value}")
    plate = result.created[0].identifier if result.succeeded else None

    # Imperial input, to prove units are honoured rather than assumed (5.1).
    result = run(
        facade, graph, "CAD.PRIMITIVE.CREATE",
        kind="cylinder", name="Boss",
        radius=Quantity(0.5, "in"), height=Quantity(1.0, "in"),
    )
    check(result.succeeded, "create a boss with imperial dimensions")
    boss = result.created[0].identifier if result.succeeded else None

    boss_obj = doc.getObject(boss) if boss else None
    check(
        boss_obj is not None and abs(boss_obj.Radius.Value - 12.7) < 1e-9,
        f"0.5 in converted to {boss_obj.Radius.Value if boss_obj else '?'} mm exactly (5.1)",
    )

    result = run(facade, graph, "CAD.BOOLEAN.FUSE", name="Bracket", base=plate, tool=boss)
    check(result.succeeded, f"fuse plate and boss: {result.status.value}")
    bracket = result.created[0].identifier if result.succeeded else None

    result = run(
        facade, graph, "CAD.PRIMITIVE.CREATE",
        kind="cylinder", name="Bore",
        radius=Quantity(4.0, "mm"), height=Quantity(60.0, "mm"),
    )
    bore = result.created[0].identifier if result.succeeded else None

    result = run(facade, graph, "CAD.BOOLEAN.CUT", name="Bored", base=bracket, tool=bore)
    check(result.succeeded, f"cut the bore: {result.status.value}")
    bored = result.created[0].identifier if result.succeeded else None

    result = run(facade, graph, "CAD.MEASURE", target=bored)
    if not check(result.succeeded, f"measure the finished part (6.7): {result.status.value}"):
        print(f"{INFO} target={bored!r} message={result.message}")
    if result.artifacts:
        props = result.artifacts[0].payload
        print(f"{INFO} volume={props['volume_mm3']:.1f} mm^3, "
              f"faces={props['faces']}, solids={props['solids']}")
        check(props["is_valid"], "the part is a valid solid")
        check(props["solids"] == 1, f"the part is one solid ({props['solids']})")

    # ------------------------------------- the rest of the V1 feature set
    print("\n[2b] The full V1 feature set (6.4, 6.5, 6.6)")

    result = run(facade, graph, "CAD.HOLE", name="Drilled", base=bored,
                 diameter=Quantity(6.0, "mm"), position=(Quantity(30, "mm"), Quantity(0, "mm"), Quantity(0, "mm")))
    check(result.succeeded, f"hole through the part: {result.status.value}")
    drilled = result.created[0].identifier if result.succeeded else bored

    result = run(facade, graph, "CAD.SHELL", name="Hollow", base=plate,
                 thickness=Quantity(1.5, "mm"), faces=[6])
    check(result.succeeded, f"shell a solid with an open face: {result.status.value}")

    # BUG-090: shelling with nothing opened makes a closed hollow skin.
    result = run(facade, graph, "CAD.SHELL", name="Closed", base=plate,
                 thickness=Quantity(1.0, "mm"))
    check(result.succeeded, f"shell with no open face makes a closed skin: {result.status.value}")

    result = run(facade, graph, "CAD.PRIMITIVE.CREATE", kind="box", name="Rib",
                 length=Quantity(5, "mm"), width=Quantity(5, "mm"), height=Quantity(5, "mm"))
    rib = result.created[0].identifier

    result = run(facade, graph, "CAD.PATTERN.LINEAR", name="Ribs", base=rib,
                 count=Quantity(4, "count"), spacing=Quantity(12, "mm"), axis="X")
    check(result.succeeded, f"linear pattern: {result.status.value}")
    # IA-A-05: the pattern is live -- its count is an editable parameter.
    ribs = facade.document.getObject(result.created[0].identifier) if result.succeeded else None
    check(
        ribs is not None and getattr(ribs, "NumberX", None) == 4,
        "the linear pattern is live: its count is an editable parameter (IA-A-05)",
    )

    result = run(facade, graph, "CAD.PRIMITIVE.CREATE", kind="cylinder", name="Spoke",
                 radius=Quantity(2, "mm"), height=Quantity(10, "mm"),
                 position=(Quantity(20, "mm"), Quantity(0, "mm"), Quantity(0, "mm")))
    spoke = result.created[0].identifier
    result = run(facade, graph, "CAD.PATTERN.CIRCULAR", name="Spokes", base=spoke,
                 count=Quantity(6, "count"), angle=Quantity(360, "deg"), axis="Z")
    check(result.succeeded, f"circular pattern: {result.status.value}")

    result = run(facade, graph, "CAD.PRIMITIVE.CREATE", kind="box", name="Wing",
                 length=Quantity(8, "mm"), width=Quantity(8, "mm"), height=Quantity(8, "mm"),
                 position=(Quantity(40, "mm"), Quantity(0, "mm"), Quantity(0, "mm")))
    wing = result.created[0].identifier
    result = run(facade, graph, "CAD.MIRROR", name="Mirrored", base=wing, plane="YZ")
    check(result.succeeded, f"mirror: {result.status.value}")

    result = run(facade, graph, "CAD.ASSEMBLY.PLACE", target=wing,
                 position=(Quantity(45, "mm"), Quantity(0, "mm"), Quantity(0, "mm")),
                 rotation=Quantity(30, "deg"), axis="Z")
    check(result.succeeded, f"place a component (6.6): {result.status.value}")

    # Sweep and loft need their own profiles.
    result = run(facade, graph, "CAD.SKETCH.CONSTRAIN", name="PathProfile", plane="XY",
                 width=Quantity(40, "mm"), height=Quantity(30, "mm"))
    path = result.created[0].identifier
    # A sweep profile must sit at the path's start point; the rectangle spans
    # +/-20 x +/-15, so its first corner is (-20, -15, 0).
    result = run(facade, graph, "CAD.SKETCH.CONSTRAIN", name="SweepProfile", plane="YZ",
                 position=(Quantity(-20, "mm"), Quantity(-15, "mm"), Quantity(0, "mm")),
                 width=Quantity(4, "mm"), height=Quantity(4, "mm"))
    sweep_profile = result.created[0].identifier
    result = run(facade, graph, "CAD.SWEEP", name="Swept", profile=sweep_profile, path=path)
    check(result.succeeded, f"sweep along a path: {result.status.value}")

    result = run(facade, graph, "CAD.SKETCH.CONSTRAIN", name="LoftA", plane="XY",
                 width=Quantity(20, "mm"), height=Quantity(20, "mm"))
    loft_a = result.created[0].identifier
    result = run(facade, graph, "CAD.SKETCH.CONSTRAIN", name="LoftB", plane="XY",
                 offset=Quantity(30, "mm"), width=Quantity(10, "mm"), height=Quantity(10, "mm"))
    loft_b = result.created[0].identifier
    result = run(facade, graph, "CAD.LOFT", name="Lofted", sections=[loft_a, loft_b])
    check(result.succeeded, f"loft between sections: {result.status.value}")

    result = run(facade, graph, "CAD.SURFACE.FILL", name="Cap", boundary=loft_a)
    check(result.succeeded, f"fill a closed boundary (6.5): {result.status.value}")

    # LoftB lies at z=30 and the plate spans z=0..10: the pocket must reach
    # down into the plate. A 3 mm pocket removed nothing and is now refused
    # (TI-F-011), which is correct.
    result = run(facade, graph, "CAD.POCKET", name="Slot", base=plate, profile=loft_b,
                 depth=Quantity(25, "mm"))
    check(result.succeeded, f"pocket a profile into a solid: {result.status.value}")

    # ------------------------------------------ parametric feature browser
    print("\n[2c] Parametric feature browser (7.7, WP-B6)")

    tree = facade.feature_tree()
    check(len(tree) > 15, f"feature tree exposes {len(tree)} nodes")
    check(bool(tree.roots), f"{len(tree.roots)} root features identified")
    check(
        not tree.failed,
        f"no failed features in the tree ({[n.name for n in tree.failed]})",
    )

    boss_node = tree.get("Boss")
    check(boss_node is not None, "the browser finds a feature by name")
    if boss_node:
        radius = next((p for p in boss_node.parameters if p.name == "Radius"), None)
        check(radius is not None, "the browser exposes editable parameters (7.7)")
        check(
            radius is not None and abs(radius.value - 12.7) < 1e-9,
            f"the parameter carries its real value ({radius.value if radius else '?'} mm)",
        )

    # ------------------------------------------- governance still in force
    print("\n[3] CAD operations remain governed (3.5)")

    check(graph.head != graph.root, "the head advanced through the Facade")
    check(len(journal) >= 20, f"{len(journal)} operations journalled (21.1)")
    check(not journal.has_ungoverned_mutations, "every mutation went through the Facade")

    result = run(
        facade, graph, "CAD.PRIMITIVE.CREATE",
        kind="box", length=10.0, width=Quantity(10.0, "mm"), height=Quantity(10.0, "mm"),
    )
    check(
        result.status is LifecycleState.FAILED and "bare number" in result.message,
        "a unit-bare dimension is rejected (Contract A.3)",
    )

    head_before = graph.head
    result = run(facade, graph, "CAD.PAD", profile="NoSuchSketch", length=Quantity(5.0, "mm"))
    check(  # PLAN-038: a name that does not exist is refused before anything starts
        result.status in (LifecycleState.FAILED, LifecycleState.ROLLED_BACK),
        f"an operation on a missing object is refused: {result.status.value}",
    )
    check(graph.head == head_before, "the previous revision is intact after failure")

    # ---------------------------- criterion 3: no CFD workflow required
    print("\n[4] General CAD needs no CFD workflow (exit criterion 3)")

    check(
        len(regions.regions) == 0,
        f"the whole part was built with zero semantic regions ({len(regions.regions)})",
    )
    check(
        all(e.command_id.startswith(("CAD.", "OBSERVER.")) for e in journal),
        "no CFD or naming operation was required",
    )

    # 2.2: modelling must not be gated on the CFD path. The evidence is that a
    # complete part exists and validation was never asked for a fluid volume.
    bored_obj = doc.getObject(bored)
    check(
        bored_obj is not None and bored_obj.Shape.isValid(),
        "a complete, valid part exists without any CFD preparation",
    )

    # --------------------- criterion 2: existing FoamCAD models stay editable
    print("\n[5] Existing FoamCAD models retain editing capability (exit criterion 2)")

    legacy_path = workdir / "legacy.FCStd"
    legacy = FoamApp.newDocument("legacy")
    legacy_box = legacy.addObject("Part::Box", "LegacyBox")
    legacy_box.Length, legacy_box.Width, legacy_box.Height = 30.0, 40.0, 50.0
    legacy.recompute()
    legacy.saveAs(str(legacy_path))
    legacy_name = legacy.Name
    FoamApp.closeDocument(legacy_name)
    check(legacy_path.exists(), "a stock FoamCAD document was created")

    reopened = FoamApp.openDocument(str(legacy_path))
    check(reopened.getObject("LegacyBox") is not None, "stock document reopens in FoamCAD")

    legacy_graph = RevisionGraph(root_actor="user")
    legacy_facade = Facade(
        graph=legacy_graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=reopened,
    )
    register_all(legacy_facade)

    result = run(
        legacy_facade, legacy_graph, "CAD.PRIMITIVE.CREATE",
        kind="cylinder", name="AddedPin",
        radius=Quantity(5.0, "mm"), height=Quantity(60.0, "mm"),
    )
    check(result.succeeded, "a new feature can be added to the legacy model")

    result = run(
        legacy_facade, legacy_graph, "CAD.BOOLEAN.CUT",
        base="LegacyBox", tool=result.created[0].identifier,
    )
    check(result.succeeded, "the legacy model can be edited through the Facade")

    edited = reopened.getObject(result.created[0].identifier)
    check(
        edited is not None and edited.Shape.isValid(),
        "the edited legacy model is valid",
    )
    check(
        edited.Shape.Volume < 30.0 * 40.0 * 50.0,
        f"the edit changed the geometry: {edited.Shape.Volume:.1f} mm^3 "
        f"< {30.0 * 40.0 * 50.0:.0f} mm^3",
    )

    reopened.save()
    FoamApp.closeDocument(reopened.Name)
    again = FoamApp.openDocument(str(legacy_path))
    check(again.getObject("LegacyBox") is not None, "the edited model saves and reopens")
    FoamApp.closeDocument(again.Name)
    FoamApp.closeDocument(doc_name)

    return report()


def report() -> int:
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC3 MODEL WORKSPACE CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1

    print("FC3 MODEL WORKSPACE CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    print("\nFC3 exit criteria:")
    print("  1. Create representative parts from scratch ............ met")
    print("  2. Existing FoamCAD models retain editing capability ... met")
    print("  3. General CAD needs no CFD workflow ................... met")
    print("\nFC3 is NOT complete. Delivered: Model workspace operations through")
    print("the Facade, units, measurement, datums. Outstanding: Pocket, Sweep,")
    print("Loft, Hole, Shell, patterns, Mirror, Surface, Assembly (WP-B4/B5),")
    print("simplified task panels and the parametric feature browser (WP-B6).")
    return 0


# foamcadcmd runs a script as a module named after the file, not "__main__".

# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
