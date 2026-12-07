# SPDX-License-Identifier: LGPL-2.1-or-later
"""Direct Edit view provider and compatibility dimension arithmetic.

Interactive editing uses dimension_edit and manipulator. The legacy arithmetic
helpers remain importable for saved integrations; mouse motion never calls them
to mutate a document. GUI and MCP commits share the facade.
"""

from __future__ import annotations

import math

#: Snap increment for a drag, in millimetres. 7.2 requires that a user can
#: "enter an exact value while dragging"; snapping means the dragged value is
#: already exact at the increment, so the typed and dragged values agree at the
#: same precision rather than the drag producing 4.9999997.
DRAG_SNAP_MM = 0.1

#: Below this, a drag is treated as a click. Without it, a click that moves one
#: pixel silently changes a dimension.
DRAG_DEADZONE_MM = 0.05

#: The same two numbers for a rotational drag, in degrees. An angular drag
#: covers far more of its useful range in the same pointer travel than a linear
#: one, so it snaps coarser: 0.1 deg would make the readout jitter in the last
#: digit for the whole sweep.
DRAG_SNAP_DEG = 0.5
DRAG_DEADZONE_DEG = 0.25

#: What a drag on each Direct Edit Stack kind actually writes: the property
#: name and its unit, or None for a kind that has no draggable dimension
#: (R5 P5).
#:
#: This table is the whole of P5, and it exists because the handle used to be
#: hardcoded to `Distance` for every kind. Three kinds do not read `Distance`
#: at all -- `compute_pull_revolve` and `compute_pull_sweep` say so in their
#: own docstrings, and `compute_fill_face` does not even take the argument --
#: so on a Revolve, a Sweep or a Fill node the handle moved, the number
#: changed, and the model did not. 3.10 forbids opening a handle that does not
#: work; this is that rule applied per kind rather than per file.
#:
#: `Test/test_drag.py` asserts the keys are exactly `foamcad.direct.stack.KINDS`,
#: so a kind added to the stack without a row here is a test failure rather
#: than a silently dead handle.
DRAG_DIMENSION = {
    "pull_planar": ("Distance", "length"),
    # Distance is the offset kept short of the target face.
    "pull_up_to": ("Distance", "length"),
    "pull_cylindrical": ("Distance", "length"),
    "move_face": ("Distance", "length"),
    "move_face_along": ("Distance", "length"),  # BUG-3671: Distance along the node's Direction
    "offset_face": ("Distance", "length"),
    "pull_conical": ("Distance", "length"),
    "section_edit": ("Distance", "length"),
    # Distance offsets the tilted face along its new normal; Angle is a property.
    "rotate_face": ("Distance", "length"),
    # The angle is this row's editable dimension; `Distance` is unused.
    "pull_revolve": ("Angle", "angle"),
    # No draggable dimension: the path carries the sweep's, and a fill has
    # none. `setEdit` declines rather than offering a handle that writes a
    # property nothing reads.
    "pull_sweep": None,
    "fill_face": None,
    # Distance is the offset from the target plane, the new round radius and
    # the wall thickness respectively.
    "replace_face": ("Distance", "length"),
    "resize_round": ("Distance", "length"),
    "shell": ("Distance", "length"),
    # The motion is the Translation vector; there is no single dimension.
    "move_feature": None,
    # Several groups move by their own Offsets (CR-05); no single dimension.
    "move_features": None,
}

#: Snap and deadzone per unit, so `drag_delta` stays one function.
DRAG_STEPS = {
    "length": (DRAG_SNAP_MM, DRAG_DEADZONE_MM),
    "angle": (DRAG_SNAP_DEG, DRAG_DEADZONE_DEG),
}


def drag_dimension(kind: str):
    """The (property, unit) a drag on *kind* writes, or None.

    Unknown kinds return None deliberately: a kind this file has not learned
    about is a kind whose dimension is unknown, and guessing `Distance` is
    exactly the bug this table was added to fix.
    """
    return DRAG_DIMENSION.get(str(kind or ""))


def drag_delta(
    start: float,
    current: float,
    snap: float = DRAG_SNAP_MM,
    deadzone: float = DRAG_DEADZONE_MM,
) -> float:
    """Convert a pointer movement into a snapped delta.

    Pure arithmetic: no Coin3D, no view, no document. This is the entire
    numeric content of a drag, and it is testable without a GUI. The units are
    the caller's -- millimetres for a translate handle, degrees for a rotate
    one -- because the snap rule is the same rule either way.
    """
    raw = current - start
    if abs(raw) < deadzone:
        return 0.0
    if snap <= 0:
        return raw
    return round(raw / snap) * snap


def delta_for(unit: str, start: float, current: float) -> float:
    """`drag_delta` with the steps that unit is snapped at."""
    snap, deadzone = DRAG_STEPS.get(str(unit or ""), (DRAG_SNAP_MM, DRAG_DEADZONE_MM))
    return drag_delta(start, current, snap, deadzone)


def rotation_angle_deg(quaternion) -> float:
    """Signed rotation about +Z, in degrees, from a Coin quaternion (x,y,z,w).

    A rotate-disc dragger turns about its own local Z, so the quaternion it
    reports is (0, 0, sin(t/2), cos(t/2)) and `2*atan2(z, w)` recovers `t`.
    `atan2` lands in (-pi, pi], so doubling it lands in (-2pi, 2pi] and a turn
    just short of a full revolution reads as +350 rather than -10; the wrap
    below is what makes the handle report the short way round, which is the
    direction the user dragged. Pure, so the angular half of a drag is
    testable at exactly the same standard as the linear half.
    """
    components = list(quaternion)
    z = float(components[2])
    w = float(components[3])
    degrees = math.degrees(2.0 * math.atan2(z, w))
    return (degrees + 180.0) % 360.0 - 180.0


def read_dimension(obj, name: str) -> float:
    """Read a dimension property as a plain float.

    `App::PropertyAngle` and `App::PropertyDistance` both hand back a quantity
    rather than a number, and `start + delta` on a quantity is not the value
    the property editor shows.
    """
    value = getattr(obj, name, 0.0)
    return float(getattr(value, "Value", value))


def apply_drag(obj, start_value: float, delta: float, name: str = "Distance") -> float:
    """Apply a drag to a Direct Edit node. Returns the new value.

    The only mutation a drag performs. It writes one dimension property and
    nothing else -- which is why a dragged edit and a typed edit cannot
    diverge: they are the same property, read by the same `execute()`.

    Note what this does NOT do: it does not compute geometry, touch the shape,
    or bypass the Facade's lifecycle. The recompute that follows is FoamCAD's,
    exactly as it is when the user types in the property editor.
    """
    new_value = start_value + delta
    setattr(obj, name, new_value)
    return new_value


class ViewProviderDirectEdit:
    """View provider for a Direct Edit Stack node.

    Gives the node an icon, keeps its base visible in the tree as a child
    (7.7: the history must be inspectable), and hosts the drag.
    """

    #: The live Coin handle, or None when not in edit mode. A class attribute
    #: so `unsetEdit` and `__setstate__` can rely on it existing on a provider
    #: restored from a saved document, which never ran `__init__`.
    _dragger = None
    _dragger_group = None
    _dragger_root = None
    _start_distance = 0.0
    _drag_property = "Distance"
    _drag_unit = "length"
    _ghost = None

    def __init__(self, view_object):
        from foamcad.cad.appearance_style import set_view_proxy

        set_view_proxy(view_object, self)  # BUG-3550/3575/3770: a coloured Pull result stays coloured

    def attach(self, view_object):
        self.ViewObject = view_object
        self.Object = view_object.Object

    def claimChildren(self):
        """Show the base as a child of the edit.

        This is what makes the stack legible in the tree: an edited body reads
        as "Pull -> the thing it was applied to", which is 3.9's lineage made
        visible rather than merely recorded.
        """
        base = getattr(getattr(self, "Object", None), "Base", None)   # BUG-2350: not attached yet
        return [base] if base is not None else []

    def getIcon(self):
        return ":/icons/Part_Extrude.svg"

    def setEdit(self, view_object, mode=0):
        """Route native Edit to a transient, facade-backed dimension session."""
        if drag_dimension(getattr(view_object.Object, 'EditKind', '')) is None:
            return False
        # Reset native edit mode before entering the shared options session.
        from .options_host import _qt
        import FoamApp
        import FoamGui
        QtCore, _, _ = _qt()
        obj = view_object.Object
        document = obj.Document
        def show():
            if FoamApp.ActiveDocument is not document:
                return
            gui = FoamGui.activeDocument()
            if gui is not None:
                gui.resetEdit()
            self.doubleClicked(view_object)
        QtCore.QTimer.singleShot(0, show)
        return True

    def doubleClicked(self, view_object):
        dimension = drag_dimension(getattr(view_object.Object, 'EditKind', ''))
        if dimension is None:
            return False
        from .dimension_edit import open_dimension
        open_dimension(view_object.Object, dimension[0])
        return True

    def unsetEdit(self, view_object, mode=0):
        # Native edit is reset before the transient options session opens.
        return True

    def onDelete(self, view_object, subelements):
        """Restore the base's visibility when its edit is deleted.

        Without this, deleting a Pull leaves an invisible base and an
        apparently empty document.
        """
        base = getattr(self.Object, "Base", None)
        if base is not None:
            base.Visibility = True
        return True

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        return None
