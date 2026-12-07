# SPDX-License-Identifier: LGPL-2.1-or-later
"""The one way to make a Solid from a shell (BUG-345).

``Part.Solid(shape)`` on a shape that holds no shell ("No shells or compsolids found in shape") throws a raw C++
exception that is not converted to a Python one: ``except Exception`` never sees it, it unwinds through the
interpreter's frames and corrupts them (heap corruption 0xC0000374, "unknown opcode", access violation on undo).
A sewn result is such a shape whenever the sewn faces share no edge: ``Part.Shell([disc, disc]).sewShape()`` is a
Compound with no shell.  ``solid_from_shell`` checks first, so a bad input is a catchable ``NoShellError``.

Pass the shape straight from ``.Shells[i]`` where it is known to be one (no check is needed there); use this
helper everywhere else.  ``Test/test_safe_solid.py`` fails on a ``Part.Solid(...)`` call that does neither.
"""

from __future__ import annotations


class NoShellError(ValueError):
    """The shape given to `solid_from_shell` holds no shell, so no solid can be made from it."""


def has_shell(shape) -> bool:
    """Whether `shape` is a shell or holds one (what `Part.Solid` needs to find)."""
    try:
        return not shape.isNull() and (shape.ShapeType in ("Shell", "Solid", "CompSolid") or bool(shape.Shells))
    except Exception:  # noqa: BLE001 - a shape the kernel cannot even inspect holds no usable shell
        return False


def solid_from_shell(shape):
    """`Part.Solid(shape)`, refused with `NoShellError` when `shape` holds no shell."""
    import Part  # noqa: PLC0415

    if not has_shell(shape):
        kind = "a null shape" if shape is None or shape.isNull() else f"a {shape.ShapeType} with no shell"
        raise NoShellError(f"no solid can be made: the shape is {kind} (the faces share no edge, "
                           f"or sewing left them open)")
    return Part.Solid(shape)


class InvalidResultError(ValueError):
    """A kernel result failed validation; ``failed`` names the faces and edges that did (e.g. ``Face3``)."""

    def __init__(self, message: str, failed=()):
        super().__init__(message)
        self.failed = list(failed)


#: At most this many failing faces/edges are named in a message (the full list stays in ``failed``).
NAMED = 6


def failed_subshapes(shape, limit: int = 40) -> list:
    """Names of the faces and edges of `shape` that are not valid on their own, to point the user at them.

    Bounded by `limit` so a badly broken shape cannot make the diagnosis itself slow.
    """
    names = []
    for kind, items in (("Face", shape.Faces), ("Edge", shape.Edges)):
        for index, sub in enumerate(items, 1):
            if len(names) >= limit:
                return names
            try:
                ok = sub.isValid()
            except Exception:  # noqa: BLE001 - a sub-shape the kernel cannot check is failed
                ok = False
            if not ok:
                names.append(f"{kind}{index}")
    return names


def validate_result(shape, what: str, *, solids=None, min_solids: int = 0, require_valid: bool = True, trusted=(),
                    frame=None):
    """`shape` when it is a usable kernel result, else `InvalidResultError` saying why.

    Checks, in order: not null; not empty; at least `min_solids` solids (exactly `solids` when given);
    valid; not inside out (a solid with negative volume is the complement, BUG-093).  The failing faces
    and edges are named when the shape is invalid.  Never returns a result that failed a check.
    ``require_valid=False`` checks the structure only (null, counts), for callers whose repair path
    inspects an invalid result itself (the boolean handlers' shape-fix and operand-fuse ladders).
    ``trusted``: operands proven valid; faces copied from them are not checked again (BUG-2185).
    ``frame``: the Placement of the body the result was computed from; validity is judged with it taken off
    (BUG-2497, `tolerance_health.valid_in_own_frame`; None: the result's own Placement).
    """
    if shape is None or shape.isNull():
        raise InvalidResultError(f"{what}: the kernel returned no shape")
    count = len(shape.Solids)
    if solids is not None and count != solids:
        raise InvalidResultError(f"{what}: {count} solid{'s' if count != 1 else ''} where {solids} "
                                 f"{'was' if solids == 1 else 'were'} expected")
    if count < min_solids:
        raise InvalidResultError(f"{what}: the result has no solids"
                                 if count == 0 else f"{what}: {count} solids, at least {min_solids} needed")
    if not require_valid:
        return shape
    from .tolerance_health import valid_in_own_frame  # noqa: PLC0415

    if not valid_in_own_frame(shape, trusted, frame=frame):
        failed = failed_subshapes(shape)
        where = f" (failed: {', '.join(failed[:NAMED])}{', ...' if len(failed) > NAMED else ''})" if failed else ""
        raise InvalidResultError(f"{what}: the result is not a valid shape{where}", failed)
    solids = shape.Solids
    if len(solids) == 1 and len(shape.Faces) == len(solids[0].Faces):
        from .handlers import _signed_volume  # noqa: PLC0415 - BUG-2185: its caller reads this Volume again

        inside_out = _signed_volume(shape) < 0.0
    else:
        inside_out = any(solid.Volume < 0.0 for solid in solids)
    if inside_out:
        raise InvalidResultError(f"{what}: the result is inside out (negative volume)")
    return shape
