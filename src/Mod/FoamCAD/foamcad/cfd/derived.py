# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-25-5: a midsurface and a refinement box say which bodies they were made from.

Both are plain shapes: no link says what they belong to. Each carries a hidden record of its bodies and of how these
looked. `follow` makes them of the result that replaced a body (facade/succession.py); `stale` names those that no
longer match. An object from before the record says nothing about its bodies and is left alone.
"""

from __future__ import annotations

import json

RECORD = "FoamCADMadeOf"
_OUTPUT_NO_RECOMPUTE = 8 | 16  # App::Prop_Output | Prop_NoRecompute


def looks(shape) -> list:
    """What tells a changed body from the same one. Not the bounding box: it moves with the display mesh."""
    centre = shape.CenterOfGravity
    return [round(value, 5) for value in (shape.Volume, shape.Area, centre.x, centre.y, centre.z)]


def remember(obj, kind: str, sources, cap=None) -> None:
    if RECORD not in obj.PropertiesList:
        obj.addProperty("App::PropertyString", RECORD, "FoamCAD", "The bodies this was made from", _OUTPUT_NO_RECOMPUTE)
        obj.setEditorMode(RECORD, 2)
    setattr(obj, RECORD, json.dumps({"kind": kind, "cap": cap, "of": [s.Name for s in sources],
                                     "looks": [looks(s.Shape) for s in sources]}))


def read(obj) -> dict:
    return json.loads(getattr(obj, RECORD, "") or "{}")


def follow(ctx, source, result) -> list:
    """Make what was made from `source` of `result`. The objects that could; the others stay and are `stale`."""
    from ..cad.handlers import objects_tagged  # noqa: PLC0415

    made = []
    for obj in objects_tagged(ctx.document, (RECORD,)):
        record = read(obj)
        if source.Name not in record.get("of", ()) or obj is result or obj in result.OutListRecursive:
            continue
        sources = [result if name == source.Name else ctx.document.getObject(name) for name in record["of"]]
        if None in sources or not _rebuild(ctx, obj, record, sources):
            ctx.warnings.append(f"{obj.Label} could not be rebuilt with {result.Label} and still shows "
                                f"{source.Label}. Make it again")
            continue
        remember(obj, record["kind"], sources, record.get("cap"))
        made.append(obj)
    return made


def _rebuild(ctx, obj, record, sources) -> bool:
    if record["kind"] == "refinement":
        from .handlers import _bounds_of, refinement_expressions  # noqa: PLC0415

        refinement_expressions(obj, _bounds_of(ctx, sources), getattr(obj, "FlowDirection", None))
        obj.recompute()
        return obj.isValid()
    from .cuts import midsurface_pairs  # noqa: PLC0415

    pairs, _strips = midsurface_pairs(sources[0].Shape, record.get("cap"))
    patches = [face for pair in pairs for face in pair["faces"]]
    if len(patches) != len(obj.Shape.Faces):
        return False  # its named region counts the patches: another set of them is another midsurface
    import Part  # noqa: PLC0415

    from ..semantic.region import TopologicalEntityRef  # noqa: PLC0415

    obj.Shape = Part.Compound(patches)
    for number in range(1, len(patches) + 1):  # the same patches, longer or moved: its named region keeps them
        ref = str(TopologicalEntityRef(obj.Name, f"Face{number}", ctx.document.Name))
        ctx.lineage[ref] = [ref]
    return True


def stale(document) -> list[dict]:
    """Midsurfaces, refinement boxes and booleans that are older than their bodies, as `stale_derived_objects` says it."""
    from ..facade.result_names import BODY_LABEL, replaced  # noqa: PLC0415
    from ..facade.succession import BOOLEANS  # noqa: PLC0415

    out = []
    for obj in list(getattr(document, "Objects", ()) or ()):
        record = read(obj)
        if record:
            of = [document.getObject(name) for name in record["of"]]
            gone = [name for name, body in zip(record["of"], of) if body is None]
            changed = [body.Label for body, then in zip(of, record["looks"]) if body is not None
                       and (replaced(body) or _changed(body, then))]
            if gone or changed:
                because = (f"its body {', '.join(gone)} is gone" if gone else
                           f"{', '.join(changed)} changed after it was made")
                out.append({"object": obj.Name, "kind": record["kind"], "because": because,
                            "action": f"make {obj.Label} again"})
        elif getattr(obj, "TypeId", "") in BOOLEANS:
            for body in (getattr(held, "BoundInput", None) or held for held in obj.OutList):  # F-21-1: a stand-in
                names = list(getattr(body, BODY_LABEL, None) or ())[1:]
                now = document.getObject(names[0]) if len(names) == 1 else None
                if now is not None and now is not obj and obj not in now.OutListRecursive and now not in obj.OutListRecursive:
                    out.append({"object": obj.Name, "kind": "boolean", "action": f"make {obj.Label} again",
                                "because": f"it is made with {body.Name}, which {now.Label} replaced"})
                    break
    return out


def _changed(body, then) -> bool:
    now = looks(body.Shape)
    return any(abs(a - b) > 1e-4 * max(1.0, abs(b) * 1e-4) for a, b in zip(now, then))
