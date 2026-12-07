# SPDX-License-Identifier: LGPL-2.1-or-later
"""FT-14 region-pick Intersect: keep chosen regions of two overlapping solids.

Two overlapping solids split into three regions -- the overlap, what only the first holds, what only the
second holds. ``regions=`` on ``CAD.BOOLEAN.COMMON`` / ``DIRECT.COMBINE.INTERSECT`` keeps any subset; each kept
region is its own stock boolean feature (Part::Common, Part::Cut base-tool, Part::Cut tool-base), so every
result stays parametric and follows its operands. The volumes of all three regions are reported so a
picker can show them before the user chooses.
"""

from __future__ import annotations

from ..facade.envelope import OperationArtifact
from .handlers import GeometryError, HandlerContext, _boolean_of

REGIONS = ("overlap", "first_only", "second_only")
_TYPE = {"overlap": "Part::Common", "first_only": "Part::Cut", "second_only": "Part::Cut"}


def region_volumes(base, tool) -> dict:
    a, b = base.Shape, tool.Shape
    return {"overlap": a.common(b).Volume, "first_only": a.cut(b).Volume, "second_only": b.cut(a).Volume}


def run(ctx: HandlerContext, base, tool, regions, gap, name: str, refine) -> None:
    op = ctx.command.command_id
    if not isinstance(regions, (list, tuple)) or not regions:
        raise GeometryError(f"{op}: regions must be a non-empty list of {', '.join(REGIONS)}")
    chosen = []
    for item in regions:
        key = str(item).lower()
        if key not in REGIONS:
            raise GeometryError(f"{op}: region {item!r} is not one of {', '.join(REGIONS)}")
        if key not in chosen:
            chosen.append(key)
    try:
        volumes = region_volumes(base, tool)
    except Exception as exc:  # noqa: BLE001 - N9-06b: a kernel failure names the operands, the model is untouched
        raise GeometryError(f"{op}: the regions of {base.Name} and {tool.Name} could not be computed "
                            f"({type(exc).__name__}: {exc}); check both solids with Check Geometry") from exc
    empty = [k for k in chosen if volumes[k] <= 1e-6]
    if empty:
        raise GeometryError(
            f"{op}: {base.Name} and {tool.Name} have no {', '.join(empty)} region "
            f"(volumes mm3: " + ", ".join(f"{k} {v:.3f}" for k, v in volumes.items()) + ")")
    for key in chosen:
        label = name if len(chosen) == 1 else f"{name}_{key}"
        operands = (tool, base) if key == "second_only" else (base, tool)
        _boolean_of(ctx, _TYPE[key], operands[0], [operands[1]], gap, label, refine)
    ctx.artifacts.append(OperationArtifact(kind="intersect_regions", payload={
        "kept": chosen, "volumes_mm3": {k: round(v, 9) for k, v in volumes.items()}}))
