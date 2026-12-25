# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parametric feature browser (Master Plan FC3, 5.1, WP-B6).

7.7 sets the requirement this serves:

    The simplified UI need not expose every internal FoamCAD feature node, but
    advanced users must be able to inspect the underlying history.

And 15.9 sets its shape:

    Clients must not need to traverse arbitrary FoamCAD internals to build
    their UI or agent context.

So the browser is a Facade *query*, not a Qt tree. It returns plain data; the
GUI renders it, the CLI prints it, and an agent reasons over it -- all from the
same read model. A tree widget that walked `doc.Objects` itself would be a
second implementation of this logic living in the GUI, which 3.5 forbids.

Read-only by construction: nothing here mutates, so it needs no Facade command
and no lifecycle.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..revision.persistence import UNDO_RECORD_OBJECT
from ..semantic.region import PublishIntent

#: FoamCAD property types that carry an editable dimension. A feature's
#: parameters are what make it parametric, and 7.7 wants them inspectable.
_EDITABLE_TYPES = {
    "App::PropertyLength",
    "App::PropertyDistance",
    "App::PropertyAngle",
    "App::PropertyFloat",
    "App::PropertyInteger",
    "App::PropertyIntegerConstraint",  # Part::Loft MaxDegree (ISSUE-31)
    "App::PropertyBool",
    "App::PropertyQuantity",
    "App::PropertyQuantityConstraint",  # PartDesign Fillet.Radius / Chamfer.Size (BUG-1803: Fix Feature offered no number)
    "App::PropertyArea",
    "App::PropertyVolume",
}

#: Properties that are noise in a feature browser.
_SKIP = {"Label", "Label2", "Visibility", "ExpressionEngine", "Proxy", "Shape"}

#: Constant blends keep their size inside the `Edges` (index, size, size)
#: list, which no scalar property exposes. The browser shows it under this
#: name and CAD.FEATURE.SET writes it back to every edge (TI-B-013).
BLEND_PARAMETERS = {"Part::Fillet": "Radius", "Part::Chamfer": "Size"}


def blend_side(obj, prop: str) -> int:
    """1 when `prop` is the first size of the Part fillet or chamfer `obj`, 2 for the second ("Size2"), 0 for neither."""
    name = BLEND_PARAMETERS.get(getattr(obj, "TypeId", ""))
    if not name or prop not in (name, name + "2"):
        return 0
    if prop == name:
        return 1
    return 0 if "OffsetFaceDistance" in getattr(obj, "PropertiesList", ()) else 2


def blend_sizes(obj) -> list:
    """[(parameter name, mm)] of a Part fillet or chamfer: one size, or two where they differ (PLAN-038 F-3-3)."""
    name = BLEND_PARAMETERS.get(getattr(obj, "TypeId", ""))
    edges = list(getattr(obj, "Edges", ()) or ()) if name else []
    if not edges:
        return []
    first, second = float(edges[0][1]), float(edges[0][2])
    return [(name, first)] + ([] if abs(first - second) <= 1e-9 * max(first, second) else [(name + "2", second)])


def _unit_of(user_string: str) -> str:
    """The unit part of a quantity's user string ("-2 mm" -> "mm")."""
    return re.sub(r"^[\s+\-0-9.,eE]+", "", user_string or "").strip()


@dataclass(frozen=True)
class Parameter:
    """One editable property of a feature (7.7, 14.1)."""

    name: str
    value: Any
    type_id: str
    unit: str = ""
    expression: str | None = None

    @property
    def is_driven(self) -> bool:
        """Bound to an expression, so editing the value directly will not hold."""
        return self.expression is not None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "value": self.value,
            "type_id": self.type_id,
            "unit": self.unit,
            "expression": self.expression,
            "is_driven": self.is_driven,
        }


@dataclass
class FeatureNode:
    """One node of the model tree (8.4)."""

    name: str
    label: str
    type_id: str
    parameters: list[Parameter] = field(default_factory=list)
    children: list[str] = field(default_factory=list)
    is_valid: bool = True
    is_touched: bool = False
    error: str = ""
    intent: str = PublishIntent.AUTHORING_GEOMETRY.value
    volume_mm3: float | None = None
    #: BUG-1654: the shape whose volume ``volume()`` reads on demand. Building the tree must not measure every solid:
    #: ``Shape.Solids`` + ``Shape.Volume`` took 16.5 s for the 230 objects of a real 19 MB model, on the GUI thread,
    #: for a tree the dock renders without ever showing a volume.
    _volume_shape: Any = field(default=None, repr=False, compare=False)
    #: PM-1/2/3: "ok", "error", "blocked", "suppress" or "rollback" (cad.history.state_of). An error
    #: state stores the failing reason and the upstream edit that caused it; blocked/suppress/rollback
    #: name the feature responsible in `state_root`.
    state: str = "ok"
    state_reason: str = ""
    state_cause: str = ""
    state_root: str = ""
    #: BUG-1074: folder path of a Body feature in the Feature Browser ("" = none), see cad.feature_folders.
    folder: str = ""

    def volume(self) -> float | None:
        """The solid volume in mm^3, measured the first time it is asked for (None when the node holds no solid)."""
        shape, self._volume_shape = self._volume_shape, None
        if shape is not None and self.volume_mm3 is None:
            if shape.Solids:
                self.volume_mm3 = round(shape.Volume, 9)
        return self.volume_mm3

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "type_id": self.type_id,
            "parameters": [p.to_dict() for p in self.parameters],
            "children": self.children,
            "is_valid": self.is_valid,
            "is_touched": self.is_touched,
            "error": self.error,
            "intent": self.intent,
            "volume_mm3": self.volume(),
            "state": self.state,
            "state_reason": self.state_reason,
            "state_cause": self.state_cause,
            "state_root": self.state_root,
            "folder": self.folder,
        }


@dataclass
class FeatureTree:
    """The document's feature history as plain data (5.1, 8.4)."""

    document: str
    nodes: list[FeatureNode] = field(default_factory=list)
    roots: list[str] = field(default_factory=list)
    #: The rollback bar as {"root", "position"}, or None when every feature computes (PM-1).
    bar: dict | None = None

    def __len__(self) -> int:
        return len(self.nodes)

    def get(self, name: str) -> FeatureNode | None:
        return next((n for n in self.nodes if n.name == name), None)

    @property
    def failed(self) -> list[FeatureNode]:
        """Features that did not recompute (7.7: failures are reported)."""
        return [n for n in self.nodes if not n.is_valid]

    @property
    def in_error(self) -> list[FeatureNode]:
        """Features in an error state, the located failures (PM-2)."""
        return [n for n in self.nodes if n.state == "error"]

    @property
    def suppressed(self) -> list[FeatureNode]:
        return [n for n in self.nodes if n.state == "suppress"]

    @property
    def touched(self) -> list[FeatureNode]:
        """Features awaiting recompute -- stale in the 3.11 sense."""
        return [n for n in self.nodes if n.is_touched]

    def to_dict(self) -> dict:
        return {
            "document": self.document,
            "roots": self.roots,
            "bar": self.bar,
            "nodes": [n.to_dict() for n in self.nodes],
        }


def _parameters(obj) -> list[Parameter]:
    from .replay_feature import whole_only  # noqa: PLC0415
    from .solid_edit import limit_body  # noqa: PLC0415

    parameters: list[Parameter] = []
    engine = dict(getattr(obj, "ExpressionEngine", ()) or ())

    for prop in obj.PropertiesList:
        if prop in _SKIP:
            continue
        try:
            type_id = obj.getTypeIdOfProperty(prop)
        except Exception:  # noqa: BLE001 - property introspection is best-effort
            continue
        if type_id not in _EDITABLE_TYPES:
            continue
        if type_id == "App::PropertyInteger" and whole_only(obj, prop):
            type_id = "App::PropertyFloat"  # a factor stored as a whole number takes a fraction (PLAN-038 F-3-5)

        try:
            raw = getattr(obj, prop)
        except Exception:  # noqa: BLE001
            continue

        unit = ""
        value = raw
        # Quantity-like properties expose .Value and .UserString; plain floats
        # and bools do not.
        if hasattr(raw, "Value"):
            value = raw.Value
            unit = _unit_of(getattr(raw, "UserString", ""))

        parameters.append(
            Parameter(
                name=prop,
                value=value,
                type_id=type_id,
                unit=unit,
                expression=engine.get(prop),
            )
        )

    for name, size in blend_sizes(obj):
        parameters.append(Parameter(name=name, value=size, type_id="App::PropertyLength", unit="mm"))
    if limit_body(obj) is not None:
        parameters.append(Parameter(name="UpToOffset", value=float(obj.FoamUpToOffset),
                                    type_id="App::PropertyDistance", unit="mm"))
        parameters.append(Parameter(name="FollowBody", value=True, type_id="App::PropertyBool"))
    return parameters


def build(document) -> FeatureTree:
    """Read a document's feature tree.

    `document` is untyped because this must stay importable without FoamCAD.
    Nothing here mutates: 15.9 read models are side-effect free.
    """
    from . import history  # noqa: PLC0415 - history imports the handlers
    from .camera_ops import STORE_OBJECT  # noqa: PLC0415 - BUG-3070: the camera store, imports the handlers
    from .material_names import STORE_OBJECT as MATERIAL_STORE  # noqa: PLC0415 - PLAN-034 R4b: the domain fluid
    from ..scene.model import is_scene_object  # noqa: PLC0415

    tree = FeatureTree(document=document.Name)
    tree.bar = history.bar(document)
    child_names: set[str] = set()

    for obj in document.Objects:
        if (obj.Name in (UNDO_RECORD_OBJECT, STORE_OBJECT, MATERIAL_STORE) or is_scene_object(obj)
                or hasattr(obj, "BoundInput")):  # F-21-1: the stand-in for an input held in another part
            # Hidden carriers of region names / named cameras on the undo stack, and the display scene
            # (PLAN-028: settings, lights, grid), not features.
            continue
        shape = getattr(obj, "Shape", None)
        state = getattr(obj, "State", []) or []

        node = FeatureNode(
            name=obj.Name,
            label=obj.Label,
            type_id=obj.TypeId,
            parameters=_parameters(obj),
            is_valid="Invalid" not in state and "Error" not in state,
            is_touched="Touched" in state,
        )

        if not node.is_valid:
            node.error = ", ".join(state)

        if "FoamCADFeatureFolder" in getattr(obj, "PropertiesList", ()):
            node.folder = str(obj.FoamCADFeatureFolder or "")

        held = history.state_of(obj)
        if held["kind"] != "ok":
            # A held feature does not compute: its FoamCAD state is stale, its hold record is the truth.
            node.state, node.state_reason = held["kind"], held["reason"]
            node.state_cause, node.state_root = held["cause"], held["root"]
            node.is_valid = held["kind"] not in ("error", "blocked")
            node.is_touched = False
            node.error = held["reason"] if not node.is_valid else ""

        if shape is not None and not shape.isNull():
            node._volume_shape = shape  # measured by node.volume(), when a reader wants it (BUG-1654)

        # OutList is FoamCAD's own dependency edge, so the tree matches the
        # recompute graph rather than a shape we invent.
        # (a held feature's links are stored in its hold record, so ask history for them).
        for dependency in history.inputs_of(obj):
            shown = getattr(document.getObject(dependency), "BoundInput", None)
            dependency = shown.Name if shown is not None else dependency
            node.children.append(dependency)
            child_names.add(dependency)

        tree.nodes.append(node)

    tree.roots = [n.name for n in tree.nodes if n.name not in child_names]
    return tree
