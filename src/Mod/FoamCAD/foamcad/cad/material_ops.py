# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-D (BUG-3186): ``CAD.MATERIAL.SET``, the model effect of Std_SetMaterial (Structure menu, Material...).

The stock Material task panel writes the picked card into the ``ShapeMaterial`` property of every selected object that
has one (``DlgMaterialImp::onMaterialSelected``). The typed route does the same with a card named by its UUID or its
name (a name several cards share is refused with their UUIDs). Objects without ``ShapeMaterial`` are refused, as
the panel leaves them unchanged.
"""

from __future__ import annotations

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from .handlers import GeometryError, _object, _require


def _manager():
    try:
        import Materials  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - only without the Material module
        raise GeometryError("the Material module is missing from this installation") from exc
    return Materials.MaterialManager()


def _card(manager, wanted: str):
    """The material card *wanted* names: a UUID, else a unique name (case-insensitive)."""
    cards = manager.Materials
    if wanted in cards:
        return manager.getMaterial(wanted)
    key = wanted.strip().lower()
    hits = [m for m in cards.values() if (m.Name or "").lower() == key]
    if len(hits) == 1:
        return manager.getMaterial(hits[0].UUID)
    if hits:
        raise input_error(GeometryError(
            f"{len(hits)} material cards are named {wanted!r}; give the UUID of one: "
            + ", ".join(f"{m.UUID} ({m.LibraryName})" for m in hits)))
    near = sorted(m.Name for m in cards.values() if m.Name and key[:4] in m.Name.lower())[:12]
    raise input_error(GeometryError(f"no material card {wanted!r}"
                                    + (f"; similar: {', '.join(near)}" if near else "")))


def set_material(ctx: HandlerContext) -> None:
    """CAD.MATERIAL.SET: ``material`` (UUID or name) becomes the ``ShapeMaterial`` of every object in ``objects``."""
    raw = _require(ctx, "objects")
    names = [raw] if isinstance(raw, str) else list(raw or ())
    if not names:
        raise input_error(GeometryError("objects must name at least one object"))
    objects = []
    for name in names:
        obj = _object(ctx, str(name))
        if "ShapeMaterial" not in obj.PropertiesList:
            raise input_error(GeometryError(f"{obj.Name} ({obj.TypeId}) has no ShapeMaterial; the Material panel "
                                            "cannot set it either"))
        if obj not in objects:
            objects.append(obj)
    card = _card(_manager(), str(_require(ctx, "material")))
    previous = {}
    for obj in objects:
        previous[obj.Name] = obj.ShapeMaterial.Name
        obj.ShapeMaterial = card
        ctx.modified.append(EntityRef("object", obj.Name))
    ctx.artifacts.append(OperationArtifact(kind="material", payload={
        "material": card.Name, "uuid": card.UUID, "library": card.LibraryName,
        "objects": [o.Name for o in objects], "previous": previous,
        "density": card.PhysicalProperties.get("Density")}))


MATERIAL_HANDLERS = {"CAD.MATERIAL.SET": set_material}
