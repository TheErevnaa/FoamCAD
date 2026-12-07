# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2025-2026 OficineRobotica -- view rig and light budget, modified for FoamCAD (PLAN-028 SR-1)
"""The scene lights of a document as the light gizmos and the light card see them.

One ``SceneDisplay`` per document holds the stored values of its FoamCADLight objects and the gizmo layer, which
is shared by every 3D view of the document and added at the end of each view's scene root. The Coin light nodes
themselves are built by ``rig`` (``lights``: plain lights before the model, shadow casters inside the shadow
group), within the one light budget ``fx.light_budget``; ``kept`` lists the lights that budget lets shine.

``sync`` reads the document again (after an operation, undo, redo, file open); ``live`` changes only the Coin
fields of one light while a gizmo or the light card is dragged -- nothing in the document changes until the drag
ends and commits one CAD.SCENE.LIGHT.SET.
"""

from __future__ import annotations

from types import SimpleNamespace

from foamcad.scene import fx
from foamcad.scene import model as m
from foamcad.scene import objects as so

GIZMOS_NAME = "FoamCADSceneGizmos"


def as_light(name: str, kind: str, values: dict, label: str = "") -> fx.Light:
    """The ``fx.Light`` the view draws for a light of `kind` with the property values `values` (plus ``on``).

    Pure: a drag shows values that are not stored yet, built the way ``rig`` builds a stored light."""
    props = {key: value for key, value in values.items() if key != "on"}
    return fx.read_light(SimpleNamespace(**{**props, "Name": name, "Label": label or name, "Kind": kind,
                                            "Visibility": bool(values.get("on", True))}))


def light_values(light) -> dict:
    """The light's property values (property names) plus ``on``."""
    values = so.read_properties(light, m.LIGHT_FIELDS)
    values["on"] = so.light_on(light)
    return values


class SceneDisplay:  # pragma: no cover - Coin / GUI
    """The GUI side of one document's scene lights: stored values, gizmos, live edits."""

    def __init__(self, doc_name: str):
        from . import gizmo

        self.doc_name = doc_name
        self.values: dict = {}  # light name -> property values the view shows when nothing is dragged
        self.kinds: dict = {}
        self.labels: dict = {}
        self.gizmos = gizmo.GizmoLayer(self)
        self.gizmos.root.setName(GIZMOS_NAME)

    # ----------------------------------------------------------------------------------------- document
    def document(self):
        import FoamApp

        return FoamApp.listDocuments().get(self.doc_name)

    @property
    def kept(self) -> list:
        """Names of the lights that are on and fit the light budget in every view (``rig`` decides)."""
        from . import rig

        left = set(rig.dropped_of(self.doc_name))
        return [name for name, values in self.values.items() if values.get("on", True) and name not in left]

    def sync(self) -> None:
        """Bring the stored values and the gizmos in line with the document's lights, in every view."""
        doc = self.document()
        if doc is None:
            return
        lights = so.lights_of(doc)
        self.values = {light.Name: light_values(light) for light in lights}
        self.kinds = {light.Name: str(light.Kind) for light in lights}
        self.labels = {light.Name: str(getattr(light, "Label", light.Name)) for light in lights}
        self.gizmos.sync(lights)
        for view in self.views():
            self.attach(view)

    # ----------------------------------------------------------------------------------------- live edits
    def live(self, light_name: str, values: dict) -> None:
        """Coin only: show `values` (property names, merged over the stored ones) on the light and its gizmo."""
        if light_name not in self.values:
            return
        from . import lights

        shown = {**self.values[light_name], **values}
        lights.write_live(as_light(light_name, self.kinds[light_name], shown, self.labels.get(light_name, "")))
        self.gizmos.show_values(light_name, shown)

    def show_stored(self, light_name: str) -> None:
        """Put the light and its gizmo back to the stored values (Esc during a drag)."""
        if light_name in self.values:
            self.live(light_name, self.values[light_name])

    # ----------------------------------------------------------------------------------------- views
    def views(self) -> list:
        import FoamGui

        try:
            gui_doc = FoamGui.getDocument(self.doc_name)
            return [v for v in gui_doc.mdiViewsOfType("Gui::View3DInventor") if hasattr(v, "getSceneGraph")]
        except Exception:  # noqa: BLE001 - closing
            return []

    def attach(self, view) -> None:
        """Gizmos at the end of the view's scene root (outside the shadow group: never shadowed, never darkened)."""
        root = view.getSceneGraph()
        if root.findChild(self.gizmos.root) < 0:
            root.addChild(self.gizmos.root)
        self.gizmos.hook(view)

    def detach(self) -> None:
        for view in self.views():
            try:
                root = view.getSceneGraph()
                index = root.findChild(self.gizmos.root)
                if index >= 0:
                    root.removeChild(index)
            except Exception:  # noqa: BLE001
                pass
        self.gizmos.release()
