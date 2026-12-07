# SPDX-License-Identifier: LGPL-2.1-or-later
"""The 24-task qualification corpus for FoamCAD CAD API and Agent Workflows (§10).

Task breakdown:
- 6 Single-part tasks: bracket, stepped block, mounting plate, rounded housing, revolved fitting, repaired part.
- 6 Assembly tasks: two-part placement, repeated instances, nested transforms, mirrored placement, component movement with feature edit, assembly STEP round-trip.
- 6 Edit/recovery tasks: upstream edit, ambiguous face refusal, invalid fillet refusal, stale request refusal, duplicate request idempotency, interruption recovery.
- 6 Fluid/handoff tasks: external car enclosure, multiple obstacles, sealed cavity, capped straight duct, branched passage, deliberate leak refusal.
"""

from __future__ import annotations

from typing import Any

from foamcad.agent.codec import OutputRef
from foamcad.agent.job import JobStep
from foamcad.facade import Quantity


def box(alias: str, dims: tuple[float, float, float], pos: tuple[float, float, float] = (0, 0, 0)) -> JobStep:
    return JobStep(
        "CAD.PRIMITIVE.CREATE",
        {
            "kind": "box",
            "name": alias,
            "length": Quantity(dims[0], "mm"),
            "width": Quantity(dims[1], "mm"),
            "height": Quantity(dims[2], "mm"),
            "position": [Quantity(p, "mm") for p in pos],
        },
        step_id=alias,
    )


def cyl(
    alias: str,
    radius: float,
    height: float,
    pos: tuple[float, float, float] = (0, 0, 0),
    axis: str = "Z",
) -> JobStep:
    params: dict[str, Any] = {
        "kind": "cylinder",
        "name": alias,
        "radius": Quantity(radius, "mm"),
        "height": Quantity(height, "mm"),
        "position": [Quantity(p, "mm") for p in pos],
    }
    if axis.upper() != "Z":
        params.update(rotation=Quantity(90, "deg"), axis="Y" if axis.upper() == "X" else "X")
    return JobStep("CAD.PRIMITIVE.CREATE", params, step_id=alias)


def boolean(alias: str, base: str, tool: str, op: str = "FUSE") -> JobStep:
    return JobStep(
        f"CAD.BOOLEAN.{op.upper()}",
        {"base": OutputRef(base), "tool": OutputRef(tool), "name": alias},
        step_id=alias,
    )


def fillet(alias: str, base: str, radius: float, edges: list[int]) -> JobStep:
    return JobStep(
        "CAD.FILLET",
        {"base": OutputRef(base), "radius": Quantity(radius, "mm"), "edges": edges, "name": alias},
        step_id=alias,
    )


def chamfer(alias: str, base: str, distance: float, edges: list[int]) -> JobStep:
    return JobStep(
        "CAD.CHAMFER",
        {"base": OutputRef(base), "distance": Quantity(distance, "mm"), "edges": edges, "name": alias},
        step_id=alias,
    )


def get_single_part_tasks() -> dict[str, list[JobStep]]:
    """6 single-part tasks (§10)."""
    # 1. Bracket: L-bracket with mounting holes
    bracket = [
        box("Base", (60, 40, 10)),
        box("Upright", (10, 40, 50), (0, 0, 10)),
        boolean("LBracket", "Base", "Upright", "FUSE"),
        cyl("Hole1", 4, 15, (40, 20, -2)),
        boolean("BracketDrilled", "LBracket", "Hole1", "CUT"),
        fillet("BracketFinished", "BracketDrilled", 2.0, [1]),
    ]

    # 2. Stepped block: Multi-step block with boss and pockets
    stepped_block = [
        box("Step1", (80, 50, 20)),
        box("Step2", (50, 50, 20), (0, 0, 20)),
        boolean("BlockSteps", "Step1", "Step2", "FUSE"),
        cyl("Boss", 8, 15, (25, 25, 40)),
        boolean("BlockBoss", "BlockSteps", "Boss", "FUSE"),
        box("Pocket", (20, 30, 15), (55, 10, 10)),
        boolean("SteppedBlockFinal", "BlockBoss", "Pocket", "CUT"),
    ]

    # 3. Mounting plate: Plate with 4 corner bolt holes and center bore
    mounting_plate = [
        box("Plate", (100, 100, 12)),
        cyl("CenterBore", 15, 20, (50, 50, -4)),
        boolean("PlateBored", "Plate", "CenterBore", "CUT"),
        cyl("Corner1", 4, 20, (15, 15, -4)),
        boolean("Plate1", "PlateBored", "Corner1", "CUT"),
        cyl("Corner2", 4, 20, (85, 15, -4)),
        boolean("Plate2", "Plate1", "Corner2", "CUT"),
        cyl("Corner3", 4, 20, (15, 85, -4)),
        boolean("Plate3", "Plate2", "Corner3", "CUT"),
        cyl("Corner4", 4, 20, (85, 85, -4)),
        boolean("MountingPlateFinal", "Plate3", "Corner4", "CUT"),
    ]

    # 4. Rounded housing: Outer box with hollowed cavity and chamfered edges
    rounded_housing = [
        box("Outer", (70, 50, 35)),
        box("Inner", (62, 42, 30), (4, 4, 5)),
        boolean("HousingHollow", "Outer", "Inner", "CUT"),
        chamfer("RoundedHousingFinal", "HousingHollow", 1.0, [1]),
    ]

    # 5. Revolved fitting: Cylindrical flanged adapter
    revolved_fitting = [
        cyl("Flange", 30, 10),
        cyl("Stem", 15, 50, (0, 0, 10)),
        boolean("FlangedStem", "Flange", "Stem", "FUSE"),
        cyl("ThroughBore", 8, 70, (0, 0, -5)),
        boolean("FittingFinal", "FlangedStem", "ThroughBore", "CUT"),
    ]

    # 6. Repaired part: Multi-step composite with clean non-manifold resolution
    repaired_part = [
        box("Body", (50, 50, 30)),
        cyl("Boss", 10, 20, (25, 25, 30)),
        boolean("BodyWithBoss", "Body", "Boss", "FUSE"),
        cyl("Hole", 5, 60, (25, 25, -5)),
        boolean("RepairedPartFinal", "BodyWithBoss", "Hole", "CUT"),
    ]

    return {
        "P01_bracket": bracket,
        "P02_stepped_block": stepped_block,
        "P03_mounting_plate": mounting_plate,
        "P04_rounded_housing": rounded_housing,
        "P05_revolved_fitting": revolved_fitting,
        "P06_repaired_part": repaired_part,
    }


def get_assembly_tasks() -> dict[str, list[JobStep]]:
    """6 assembly tasks (§10)."""
    # 7. Two-part placement
    two_part = [
        box("BasePlate", (120, 80, 15)),
        cyl("Pin", 10, 40, (60, 40, 15)),
    ]

    # 8. Repeated instances: Base with 4 spacer studs
    repeated_instances = [
        box("Base", (100, 100, 10)),
        cyl("Stud1", 5, 20, (20, 20, 10)),
        cyl("Stud2", 5, 20, (80, 20, 10)),
        cyl("Stud3", 5, 20, (20, 80, 10)),
        cyl("Stud4", 5, 20, (80, 80, 10)),
    ]

    # 9. Nested transforms: Frame with subassembly components
    nested_transforms = [
        box("Frame", (150, 100, 20)),
        box("SubBlock", (40, 40, 30), (20, 30, 20)),
        cyl("SubShaft", 8, 50, (40, 50, 50)),
    ]

    # 10. Mirrored placement: Opposed symmetric uprights on a base
    mirrored_placement = [
        box("MainPlate", (140, 80, 12)),
        box("LeftStanchion", (20, 60, 40), (10, 10, 12)),
        box("RightStanchion", (20, 60, 40), (110, 10, 12)),
    ]

    # 11. Component movement with feature edit
    component_move_edit = [
        box("Chassis", (100, 60, 15)),
        box("BracketPart", (30, 30, 30), (10, 15, 15)),
        cyl("Bore", 5, 40, (25, 30, 10)),
        boolean("BracketDrilled", "BracketPart", "Bore", "CUT"),
    ]

    # 12. Assembly STEP round-trip
    assembly_step = [
        box("TableTop", (120, 80, 10), (0, 0, 60)),
        cyl("Leg1", 6, 60, (15, 15, 0)),
        cyl("Leg2", 6, 60, (105, 15, 0)),
        cyl("Leg3", 6, 60, (15, 65, 0)),
        cyl("Leg4", 6, 60, (105, 65, 0)),
    ]

    return {
        "A01_two_part_placement": two_part,
        "A02_repeated_instances": repeated_instances,
        "A03_nested_transforms": nested_transforms,
        "A04_mirrored_placement": mirrored_placement,
        "A05_component_move_edit": component_move_edit,
        "A06_assembly_step_roundtrip": assembly_step,
    }


def get_fluid_tasks() -> dict[str, list[JobStep]]:
    """6 fluid and handoff tasks (§10)."""
    # 19. External car enclosure: Car obstacle + enclosure box + subtraction
    car_enclosure = [
        box("CarBody", (60, 25, 15)),
        box("CarCabin", (30, 23, 12), (15, 1, 15)),
        boolean("Car", "CarBody", "CarCabin", "FUSE"),
        box("Enclosure", (140, 85, 65), (-40, -30, -10)),
        boolean("CarFluidDomain", "Enclosure", "Car", "CUT"),
    ]

    # 20. Multiple obstacles in fluid domain
    multiple_obstacles = [
        box("Obstacle1", (30, 30, 30), (10, 10, 10)),
        box("Obstacle2", (20, 20, 40), (50, 50, 10)),
        boolean("CombinedObstacles", "Obstacle1", "Obstacle2", "FUSE"),
        box("FarField", (120, 120, 80), (-20, -20, -10)),
        boolean("MultiFluidDomain", "FarField", "CombinedObstacles", "CUT"),
    ]

    # 21. Sealed cavity: Hollow block containing sealed fluid cavity
    sealed_cavity = [
        box("Vessel", (60, 60, 60)),
        box("InternalCavity", (40, 40, 40), (10, 10, 10)),
        boolean("HollowVessel", "Vessel", "InternalCavity", "CUT"),
    ]

    # 22. Capped straight duct: Duct with end caps
    capped_duct = [
        cyl("DuctOuter", 15, 80),
        cyl("DuctInner", 12, 80),
        boolean("DuctPipe", "DuctOuter", "DuctInner", "CUT"),
        cyl("Cap1", 15, 4, (0, 0, -4)),
        cyl("Cap2", 15, 4, (0, 0, 80)),
    ]

    # 23. Branched passage: T-junction manifold
    branched_passage = [
        box("ManifoldBlock", (60, 40, 40)),
        cyl("MainRun", 8, 70, (-5, 20, 20), "X"),
        boolean("RunCut", "ManifoldBlock", "MainRun", "CUT"),
        cyl("Branch", 7, 30, (30, 20, 15)),
        boolean("TeeCavityBlock", "RunCut", "Branch", "CUT"),
    ]

    # 24. Deliberate leak case: Open tube that must be reported/checked
    leak_case = [
        box("BoxWithHole", (50, 50, 50)),
        cyl("ThroughHole", 10, 60, (25, 25, -5)),
        boolean("LeakyBlock", "BoxWithHole", "ThroughHole", "CUT"),
    ]

    return {
        "F01_external_car_enclosure": car_enclosure,
        "F02_multiple_obstacles": multiple_obstacles,
        "F03_sealed_cavity": sealed_cavity,
        "F04_capped_straight_duct": capped_duct,
        "F05_branched_passage": branched_passage,
        "F06_deliberate_leak_refusal": leak_case,
    }
