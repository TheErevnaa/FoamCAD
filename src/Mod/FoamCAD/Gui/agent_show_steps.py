# SPDX-License-Identifier: LGPL-2.1-or-later
"""What a person sees while a connected program works in the window.

- BUG-5243, *Follow the agent*: after each step the view brings in what the step made or changed when it is out of
  view or very small, and frames a first or far larger solid as it does for a person's command (`frame_new`). A
  person who has just moved the camera keeps it.
- BUG-5244, *Show steps made by a connected program*: a small card names the operation and its values one at a time,
  then what the step made is outlined. `foamcad.agent.show_steps` paces it on the client's thread.

The card is no tool panel: a panel starts a live preview, which holds the document. It takes no mouse events and
nothing here touches the document, so a person can click and orbit and undo has only the model's own steps.
"""
from __future__ import annotations

import contextlib
import os
import time
from typing import Any, Callable

try:
    from . import analysis_overlay as overlay
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import analysis_overlay as overlay  # type: ignore[no-redef]
    from i18n import tr  # type: ignore[no-redef]

PREFERENCES = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
SECONDS_KEY, SECONDS_DEFAULT = "ShowAgentStepsSeconds", 1.0
FOLLOW_KEY = "FollowAgent"
CARD_NAME, CHANNEL = "FoamCADAgentStepCard", "agent_step"

#: Seconds a camera the person moved is left alone.
MOVED_S = 30.0
#: In view: at least this share of the thing's box. Very small: its longer side under this share of the view's.
IN_VIEW, SMALL = 0.95, 0.04
#: A thing that stays very small with the whole model framed is shown alone, with this much room around it.
CLOSE_ROOM = 5.0
MARK_RGB, MARK_WIDTH, MARK_EDGES = (1.0, 0.55, 0.0), 4.0, 600


def hosted() -> bool:
    return bool(os.environ.get("EREVNAA_HOSTED", "").strip())


def _group():
    import FoamApp
    return FoamApp.ParamGet(PREFERENCES)


def seconds() -> float:
    from foamcad.agent.show_steps import MAX_SECONDS

    return min(max(float(_group().GetFloat(SECONDS_KEY, SECONDS_DEFAULT)), 0.0), MAX_SECONDS)


def follows() -> bool:
    return bool(_group().GetBool(FOLLOW_KEY, hosted()))


def settings(_document: Any, args: dict) -> dict:
    """The `show_steps` MCP tool: set what is given, answer both."""
    if "seconds" in args:
        _group().SetFloat(SECONDS_KEY, float(args["seconds"]))
    if "follow" in args:
        _group().SetBool(FOLLOW_KEY, bool(args["follow"]))
    return {"seconds": seconds(), "follow": follows()}


def label(text: str) -> str:
    """A parameter's name in words: ``taper_angle`` -> ``Taper angle``."""
    return tr(text.replace("_", " ").strip().capitalize())


def card_text(operation_id: str, values: list, more: int, index: int, total: int) -> tuple[str, str]:
    """The card's heading and its lines."""
    try:
        from .result_text import humanize
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from result_text import humanize  # type: ignore[no-redef]
    title = humanize(operation_id)
    if total > 1:
        title = tr("{title} (step {index} of {total})").format(title=title, index=index, total=total)
    lines = [f"{label(name)}: {text}" for name, text in values]
    if more:
        lines.append(tr("and {count} more").format(count=more))
    return title, "\n".join(lines)


_STYLE = """
QFrame#FoamCADAgentStepCard { background: rgba(%(panel)s, 235); border: 1px solid rgba(%(border)s, 255);
                              border-radius: 6px; }
QFrame#FoamCADAgentStepCard QLabel { background: transparent; border: none; color: %(text)s; }
QFrame#FoamCADAgentStepCard QLabel#title { color: %(value)s; font-weight: bold; }
"""


class StepView:
    """One session's card and outline. Safe from any thread: *call* runs a function on the GUI thread."""

    def __init__(self, document: Callable[[], Any], call: Callable[[Callable[[], Any]], Any]) -> None:
        self._document, self._call = document, call
        self._card: Any = None
        self._name = ""

    seconds = staticmethod(seconds)

    def card(self, *what: Any) -> bool:
        return self._call(lambda: self._show_card(*what))

    def mark(self, names: list[str], _seconds: float) -> bool:
        return self._call(lambda: self._mark(names))

    def clear(self) -> bool:
        return self._call(self._clear)

    # ---- on the GUI thread

    def _viewport(self) -> Any:
        """The GL viewport of the document's 3D view when a person can see it, else None."""
        import FoamGui

        gui = FoamGui.getDocument(self._document().Name)
        view = gui.activeView() if gui is not None else None
        if view is None or not hasattr(view, "graphicsView"):
            return None
        viewport = view.graphicsView().viewport()
        return viewport if viewport.isVisible() and not viewport.window().isMinimized() else None

    def _show_card(self, operation_id: str, values: list, more: int, index: int, total: int) -> bool:
        from PySide import QtCore, QtWidgets

        from .canvas_theme import themed

        viewport = self._viewport()
        if viewport is None:
            return False
        card = self._card
        try:
            stale = card is None or card.parent() is not viewport
        except RuntimeError:  # its view was closed
            stale = True
        if stale:
            card = self._card = QtWidgets.QFrame(viewport)
            card.setObjectName(CARD_NAME)
            card.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
            card.setFocusPolicy(QtCore.Qt.NoFocus)
            layout = QtWidgets.QVBoxLayout(card)
            layout.setContentsMargins(14, 10, 14, 10)
            for name in ("title", "values"):
                text = QtWidgets.QLabel(card)
                text.setObjectName(name)
                text.setTextFormat(QtCore.Qt.PlainText)
                layout.addWidget(text)
        card.setStyleSheet(themed(_STYLE))
        title, lines = card_text(operation_id, values, more, index, total)
        card.findChild(QtWidgets.QLabel, "title").setText(title)
        body = card.findChild(QtWidgets.QLabel, "values")
        body.setText(lines)
        body.setVisible(bool(lines))
        card.adjustSize()
        card.move(max((viewport.width() - card.width()) // 2, 0), 16)
        card.show()
        card.raise_()
        return True

    def _mark(self, names: list[str]) -> bool:
        if self._viewport() is None:
            return False
        from foamcad.cad.partdesign import world_shape

        document = self._document()
        points, counts = [], []
        for obj in shown_objects(document, names):
            for edge in world_shape(obj).Edges[:MARK_EDGES]:
                try:
                    line = edge.discretize(Number=2 if edge.Curve.TypeId == "Part::GeomLine" else 24)
                except Exception:  # noqa: BLE001 - a degenerate edge has no line to draw
                    continue
                points.extend(line)
                counts.append(len(line))
        if points:
            import FoamGui

            self._name = document.Name
            drawing = overlay.start(document.Name, CHANNEL)
            drawing._lines(FoamGui.getDocument(document.Name).activeView().getSceneGraph(), points, counts,
                           MARK_RGB, MARK_WIDTH)
        return True

    def _clear(self) -> bool:
        if self._name:
            overlay.clear(self._name, CHANNEL)
            self._name = ""
        card, self._card = self._card, None
        if card is not None:
            try:
                card.hide()
                card.deleteLater()
            except RuntimeError:  # its view was closed
                pass
        return True


def shown_objects(document: Any, names: list[str]) -> list:
    """The objects of *names* a person sees in the 3D view: visible, with geometry, no datum."""
    from .native_calls import AID_TYPES

    found = []
    for name in dict.fromkeys(names):
        obj = document.getObject(name)
        view = getattr(obj, "ViewObject", None)
        shape = getattr(obj, "Shape", None)
        if (view is None or shape is None or shape.isNull() or getattr(obj, "TypeId", "") in AID_TYPES
                or not view.isVisible() or not shape.BoundBox.isValid()):
            continue
        found.append(obj)
    return found


def extent_share(pixels: list, size: tuple) -> float:
    """The longer side of the screen rectangle around *pixels*, as a share of the view's shorter side."""
    xs, ys = [p[0] for p in pixels], [p[1] for p in pixels]
    return max(max(xs) - min(xs), max(ys) - min(ys)) / max(min(size), 1)


def grown(bounds: tuple, factor: float) -> tuple:
    """*bounds* = (xmin .. zmax) made a cube *factor* times as wide as its longest side, about the same centre."""
    half = max(bounds[i + 3] - bounds[i] for i in range(3)) * factor / 2.0
    middle = [(bounds[i] + bounds[i + 3]) / 2.0 for i in range(3)]
    return (*(m - half for m in middle), *(m + half for m in middle))


class Follow:
    """The camera of one session's document after an agent's steps (GUI thread)."""

    def __init__(self, document: Callable[[], Any], host: Any = None, clock: Callable[[], float] = time.monotonic):
        self._document, self._host, self._clock = document, host, clock
        self._pose: Any = None
        self._moved_at: float | None = None

    def host(self) -> Any:
        if self._host is None:
            from .native_calls import _QtHost

            self._host = _QtHost()
        return self._host

    def remember(self) -> None:
        """The camera as it is now is the agent's own."""
        self._pose = self._now()

    @contextlib.contextmanager
    def agent_view(self):
        """Around a view_* tool: a view the agent chose is not the person's camera; one it only read may be."""
        self.person_moved()
        before = self._pose
        try:
            yield
        finally:
            self.remember()
            if self._pose != before:
                self._moved_at = None

    def _now(self) -> Any:
        document = self._document()
        host = self.host()
        view = host.active_view(document.Name) if host.has_document(document.Name) else None
        return camera_pose(view)

    def person_moved(self) -> bool:
        """The person moved the camera less than `MOVED_S` seconds ago (seen from one step to the next)."""
        pose = self._now()
        if self._pose is not None and pose is not None and pose != self._pose:
            self._moved_at = self._clock()
        self._pose = pose
        return self._moved_at is not None and self._clock() - self._moved_at < MOVED_S

    def landed(self, created: list[str], modified: list[str]) -> None:
        from .native_calls import frame_new

        if self.person_moved():
            return
        document, host = self._document(), self.host()
        if created:
            frame_new(document, set(created), host)
        if follows():
            host.when_drawn(lambda: self._bring([*created, *modified]))
        host.when_drawn(self.remember)

    def _bring(self, names: list[str]) -> None:
        from .agent_session import _apply_camera
        from .native_calls import _drawn_box, framing, grid_points

        document, host = self._document(), self.host()
        view = host.active_view(document.Name) if host.has_document(document.Name) else None
        boxes = [_drawn_box(obj.ViewObject) or obj.Shape.BoundBox for obj in shown_objects(document, names)]
        if not boxes or view is None or not hasattr(view, "getPointOnViewport"):
            return
        bounds = (min(b.XMin for b in boxes), min(b.YMin for b in boxes), min(b.ZMin for b in boxes),
                  max(b.XMax for b in boxes), max(b.YMax for b in boxes), max(b.ZMax for b in boxes))
        size = tuple(view.getSize())

        def small() -> bool:
            import FoamApp
            return extent_share([tuple(view.getPointOnViewport(FoamApp.Vector(*p))) for p in grid_points(bounds)],
                                size) < SMALL

        seen = framing(view, bounds)
        if seen is None or (seen["shown"] >= IN_VIEW and not small()):
            return
        aspect = size[0] / max(size[1], 1)
        _apply_camera(view, document, {"view": "current", "fit": True}, aspect)
        if small():
            _apply_camera(view, document, {"view": "current", "fit_bounds": grown(bounds, CLOSE_ROOM)}, aspect)


def camera_pose(view: Any) -> tuple | None:
    """Where the camera is and how far it is zoomed, to compare two moments; None for a view without a camera."""
    if view is None or not hasattr(view, "getCameraNode"):
        return None
    camera = view.getCameraNode()
    zoom = camera.height.getValue() if hasattr(camera, "height") else 0.0
    return tuple(float(f"{v:.5g}") for v in (*camera.position.getValue(), *camera.orientation.getValue().getValue(),
                                             zoom))
