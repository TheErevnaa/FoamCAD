# SPDX-License-Identifier: LGPL-2.1-or-later
"""Keep features (BUG-1051): a fillet that leaves the named features of the solid whole.

A fillet cuts material from along its edges. Where the edge runs through or beside a boss, rib or pad that the
designer wants intact, the blend eats into it. ``keep_features`` names faces of the feature (1-based faces of the
base); the material the fillet would have removed inside the footprint of those faces is put back, so the feature
keeps its own faces and the fillet is applied everywhere else.

Without feature recognition the footprint is the bounding box of the named faces (`FOOTPRINT_MARGIN` mm of
clearance), which is what `restore_box` returns. The restored material is the removed volume (``shape - result``)
inside that box; it is fused to the blend and the seam removed.
"""

from __future__ import annotations

#: Clearance (mm) added around the named faces' bounding box.
FOOTPRINT_MARGIN = 1e-6
#: Removed volume (mm3) below which nothing was consumed.
CONSUMED_MM3 = 1e-9


def parse_faces(value, face_count: int) -> list[int]:
    """Sorted 1-based face indices from ints / 'FaceN' strings; ValueError names a bad one."""
    out = set()
    for item in value or ():
        text = str(item).strip()
        number = int(text[4:] if text.lower().startswith("face") else text)
        if not 1 <= number <= face_count:
            raise ValueError(f"keep_features: Face{number} is not a face of the solid (it has {face_count})")
        out.add(number)
    if not out:
        raise ValueError("keep_features: name at least one face of the feature to keep")
    return sorted(out)


def restore_box(shape, faces: list[int]):
    """(xmin, ymin, zmin, xmax, ymax, zmax) of the named faces, grown by the margin."""
    boxes = [shape.Faces[i - 1].BoundBox for i in faces]
    m = FOOTPRINT_MARGIN
    return (min(b.XMin for b in boxes) - m, min(b.YMin for b in boxes) - m, min(b.ZMin for b in boxes) - m,
            max(b.XMax for b in boxes) + m, max(b.YMax for b in boxes) + m, max(b.ZMax for b in boxes) + m)


def keep_features(shape, result, faces: list[int]):
    """(shape, info): `result` (the blend of `shape`) with the material it removed inside the footprint put back."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    x0, y0, z0, x1, y1, z1 = restore_box(shape, faces)
    box = Part.makeBox(x1 - x0, y1 - y0, z1 - z0, FoamApp.Vector(x0, y0, z0))
    removed = shape.cut(result)
    inside = removed.common(box) if not removed.isNull() and removed.Volume > CONSUMED_MM3 else None
    info = {"faces": list(faces), "restored_mm3": 0.0}
    if inside is None or inside.isNull() or inside.Volume <= CONSUMED_MM3:
        return result, info
    merged = result.fuse(inside).removeSplitter()
    if merged.isNull() or not merged.isValid() or len(merged.Solids) != 1:
        raise ValueError("keep_features: the kept material could not be joined back to the blend; pick the "
                         "feature's faces so that its footprint does not split the blend")
    info["restored_mm3"] = round(inside.Volume, 9)
    return merged, info
