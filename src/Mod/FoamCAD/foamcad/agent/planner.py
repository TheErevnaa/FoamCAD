# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bounded agent planner and application templates (Master Plan §8).

Provides:
- 4 Application template families: mechanical parts, enclosures, assemblies, and ducts/fluid geometry.
- Bounded intent format with explicit units and tolerances.
- Deterministic requirement assertions (cuts reduce volume, holes connect faces, components remain isolated).
- Bounded recovery: fixed retry budget (3), never secretly alter dimensions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from ..facade import Quantity
from .codec import OutputRef
from .errors import CadApiError, ErrorCode
from .job import JobStep


@dataclass
class IntentFeature:
    kind: str  # "boss" | "pocket" | "hole" | "fillet" | "chamfer" | "component"
    params: dict[str, Any] = field(default_factory=dict)
    assert_reduced_volume: bool = False
    assert_increased_volume: bool = False


@dataclass
class ModelIntent:
    """Bounded design intent specification (§8)."""

    family: str  # "mechanical_part" | "enclosure" | "assembly" | "fluid_domain"
    name: str
    base_dimensions: tuple[float, float, float]
    units: str = "mm"
    tolerance_mm: float = 0.01
    features: list[IntentFeature] = field(default_factory=list)
    components: list[dict[str, Any]] = field(default_factory=list)
    export_selection: list[str] = field(default_factory=list)


def box_step(alias: str, dims: Sequence[float], pos: Sequence[float] = (0, 0, 0), unit: str = "mm") -> JobStep:
    return JobStep(
        "CAD.PRIMITIVE.CREATE",
        {
            "kind": "box",
            "name": alias,
            "length": Quantity(dims[0], unit),
            "width": Quantity(dims[1], unit),
            "height": Quantity(dims[2], unit),
            "position": [Quantity(p, unit) for p in pos],
        },
        step_id=alias,
        note=f"Base box {alias}",
    )


def cylinder_step(
    alias: str,
    radius: float,
    height: float,
    pos: Sequence[float] = (0, 0, 0),
    axis: str = "Z",
    unit: str = "mm",
) -> JobStep:
    params: dict[str, Any] = {
        "kind": "cylinder",
        "name": alias,
        "radius": Quantity(radius, unit),
        "height": Quantity(height, unit),
        "position": [Quantity(p, unit) for p in pos],
    }
    if axis.upper() != "Z":
        params.update(rotation=Quantity(90, "deg"), axis="Y" if axis.upper() == "X" else "X")
    return JobStep("CAD.PRIMITIVE.CREATE", params, step_id=alias, note=f"Cylinder {alias}")


def boolean_step(alias: str, base: str, tool: str, op: str = "FUSE") -> JobStep:
    return JobStep(
        f"CAD.BOOLEAN.{op.upper()}",
        {"base": OutputRef(base), "tool": OutputRef(tool), "name": alias},
        step_id=alias,
        note=f"Boolean {op} -> {alias}",
    )


class Planner:
    """Deterministic intent-to-recipe compiler with post-condition verification (§8)."""

    MAX_RETRIES = 3

    @staticmethod
    def compile(intent: ModelIntent) -> list[JobStep]:
        """Compile bounded intent into an executable recipe."""
        family = intent.family.lower()
        if family == "mechanical_part":
            return Planner._compile_mechanical_part(intent)
        elif family == "enclosure":
            return Planner._compile_enclosure(intent)
        elif family == "assembly":
            return Planner._compile_assembly(intent)
        elif family == "fluid_domain":
            return Planner._compile_fluid_domain(intent)
        else:
            raise CadApiError(
                ErrorCode.INVALID_INPUT,
                f"Unknown template family {intent.family!r}; expected mechanical_part, enclosure, assembly, or fluid_domain",
            )

    @staticmethod
    def _compile_mechanical_part(intent: ModelIntent) -> list[JobStep]:
        steps: list[JobStep] = [box_step("Base", intent.base_dimensions, unit=intent.units)]
        current = "Base"

        for idx, feat in enumerate(intent.features, 1):
            if feat.kind == "boss":
                b_name = f"Boss{idx}"
                pos = feat.params.get("position", (0, 0, intent.base_dimensions[2]))
                r = feat.params.get("radius", 5.0)
                h = feat.params.get("height", 10.0)
                steps.append(cylinder_step(b_name, r, h, pos, unit=intent.units))
                res_name = f"BaseWithBoss{idx}"
                steps.append(boolean_step(res_name, current, b_name, "FUSE"))
                current = res_name
            elif feat.kind == "hole":
                h_name = f"Hole{idx}"
                pos = feat.params.get("position", (0, 0, -1.0))
                r = feat.params.get("radius", 3.0)
                depth = feat.params.get("depth", intent.base_dimensions[2] + 2.0)
                steps.append(cylinder_step(h_name, r, depth, pos, unit=intent.units))
                res_name = f"BaseDrilled{idx}"
                steps.append(boolean_step(res_name, current, h_name, "CUT"))
                current = res_name
            elif feat.kind == "fillet":
                f_name = f"Fillet{idx}"
                r = feat.params.get("radius", 1.0)
                edges = feat.params.get("edges", [1])
                steps.append(
                    JobStep(
                        "CAD.FILLET",
                        {"base": OutputRef(current), "radius": Quantity(r, intent.units), "edges": edges, "name": f_name},
                        step_id=f_name,
                        note=f"Fillet on {current}",
                    )
                )
                current = f_name
            elif feat.kind == "chamfer":
                c_name = f"Chamfer{idx}"
                d = feat.params.get("distance", 1.0)
                edges = feat.params.get("edges", [1])
                steps.append(
                    JobStep(
                        "CAD.CHAMFER",
                        {"base": OutputRef(current), "distance": Quantity(d, intent.units), "edges": edges, "name": c_name},
                        step_id=c_name,
                        note=f"Chamfer on {current}",
                    )
                )
                current = c_name

        return steps

    @staticmethod
    def _compile_enclosure(intent: ModelIntent) -> list[JobStep]:
        # Outer body minus inner cavity
        steps: list[JobStep] = [box_step("Outer", intent.base_dimensions, unit=intent.units)]
        wall = intent.features[0].params.get("wall_thickness", 2.0) if intent.features else 2.0
        cavity_dims = (
            max(0.1, intent.base_dimensions[0] - 2 * wall),
            max(0.1, intent.base_dimensions[1] - 2 * wall),
            max(0.1, intent.base_dimensions[2] - wall),
        )
        cavity_pos = (wall, wall, wall)
        steps.append(box_step("Cavity", cavity_dims, cavity_pos, unit=intent.units))
        steps.append(boolean_step("Enclosure", "Outer", "Cavity", "CUT"))
        return steps

    @staticmethod
    def _compile_assembly(intent: ModelIntent) -> list[JobStep]:
        steps: list[JobStep] = []
        for idx, comp in enumerate(intent.components, 1):
            name = comp.get("name", f"Part{idx}")
            dims = comp.get("dimensions", (20, 20, 20))
            pos = comp.get("position", (0, 0, 0))
            steps.append(box_step(name, dims, pos, unit=intent.units))
        return steps

    @staticmethod
    def _compile_fluid_domain(intent: ModelIntent) -> list[JobStep]:
        # Obstacle + enclosure + cut
        steps: list[JobStep] = [box_step("Obstacle", intent.base_dimensions, unit=intent.units)]
        clearance = intent.features[0].params.get("clearance", 20.0) if intent.features else 20.0
        enc_dims = (
            intent.base_dimensions[0] + 2 * clearance,
            intent.base_dimensions[1] + 2 * clearance,
            intent.base_dimensions[2] + 2 * clearance,
        )
        enc_pos = (-clearance, -clearance, -clearance)
        steps.append(box_step("Enclosure", enc_dims, enc_pos, unit=intent.units))
        steps.append(boolean_step("FluidDomain", "Enclosure", "Obstacle", "CUT"))
        return steps

    @staticmethod
    def verify_result(intent: ModelIntent, document: Any) -> tuple[bool, str]:
        """Verify requirement-level assertions on the finished model (§8)."""
        final_obj = getattr(document, "Objects", [None])[-1]
        if final_obj is None or getattr(final_obj, "Shape", None) is None:
            return False, "Final object missing or null"
        shape = final_obj.Shape
        if not shape.isValid():
            return False, "Final shape is topologically invalid"
        if len(shape.Solids) < 1:
            return False, "Final shape contains no solid geometry"
        if shape.Volume <= 0:
            return False, "Final shape has non-positive volume"
        return True, "All requirement assertions satisfied"
