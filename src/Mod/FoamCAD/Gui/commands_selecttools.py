# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-2): edge loop / ring and select-similar (by size or colour).

All four commands change the selection and nothing else -- no document edit, no
undo step -- so they sit beside P8's triple click rather than behind a Facade
operation. The topology and matching rules are `selection_tools` (pure and
unit-tested); this module reads the selection, opens the options panel and
puts the answer back into `Gui.Selection`.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from .statusbar import user_error, user_message
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_message  # type: ignore[no-redef]
try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr, trn  # type: ignore[no-redef]


class _SelectionResult:
    """What an options panel needs of a finished callback (`succeeded`, `status`, `message`)."""

    succeeded = True
    needs_review = False
    artifacts = ()
    status = "COMMITTED"

    def __init__(self, message, ok=True):
        self.message = message
        self.succeeded = ok
        self.status = "COMMITTED" if ok else "REFUSED"


class _SelectionCommand(_FoamCADCommand):
    menu_text = ""
    tool_tip = ""
    icon_key = "select"
    operation_id = ""

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None


def _entries_with(prefix):
    return [entry for entry in FoamGui.Selection.getSelectionEx()
            if any(n.startswith(prefix) for n in (entry.SubElementNames or ()))]


class _EdgeExpand(_SelectionCommand):
    ring = False
    icon_key = "seledgeloop"

    def Activated(self):  # noqa: N802 - FoamCAD API
        entries = _entries_with("Edge")
        if not entries:
            user_error(tr("[FoamCAD] %s: pick an edge first (a face picked with it chooses "
                       "which of its faces the loop follows)\n") % tr(self.menu_text))
            return
        from .gestures import select_edge_loop
        from .options_host import command_selection

        with command_selection():  # BUG-2596: an open tool keeps this selection
            done = select_edge_loop(entries[0], ring=self.ring)
        chosen = [n for e in FoamGui.Selection.getSelectionEx() for n in (e.SubElementNames or ())]
        user_message(tr("[FoamCAD] %s: %d edges selected\n") % (tr(self.menu_text), len(chosen)))
        return done


class SelectEdgeLoop(_EdgeExpand):
    menu_text = "Select Edge Loop"
    tool_tip = ("Select the loop of edges the picked edge belongs to (double-click an edge does the "
                "same); pick a face with the edge to choose which face's loop")


class SelectEdgeRing(_EdgeExpand):
    menu_text = "Select Edge Ring"
    tool_tip = "Select the parallel edges reached across four-sided faces from the picked edge"
    ring = True
    icon_key = "seledgering"


def _seeds():
    """``(object, kind, [1-based numbers])`` of the first selected object's faces or edges."""
    for kind, prefix in (("Face", "Face"), ("Edge", "Edge")):
        for entry in _entries_with(prefix):
            numbers = [int(n[len(prefix):]) for n in entry.SubElementNames if n.startswith(prefix)]
            return entry.Object, kind, numbers
    return None, "", []


def visible_solids(doc):
    found = []
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        view = getattr(obj, "ViewObject", None)
        if shape is None or shape.isNull() or not shape.Faces:
            continue
        if view is not None and not getattr(view, "Visibility", True):
            continue
        if getattr(obj, "TypeId", "").startswith(("Sketcher::", "Part::Part2D")):
            continue
        found.append(obj)
    return found


#: BUG-2560: how long a panel slice measures before it lets the event loop run; one pavilion face Area alone takes
#: up to 460 ms, so a slice stays under the GUI block bar (500 ms) only if it starts the last face early
_SLICE_S = 0.02


def _deleted(obj):
    """BUG-4478: True once *obj* (or its document) was deleted: its wrapper then raises ReferenceError. BUG-5119: a
    deleted object that an undo step still holds has no name instead."""
    try:
        obj.Document.Name
        return obj.Name is None
    except ReferenceError:
        return True


def _measure_iter(obj, criterion):
    """``(number, value)`` of *obj*'s measure, one face or edge at a time (Colour is one cheap read)."""
    from . import selection_tools as tools

    if criterion == "Area":
        return _each(obj.Shape, "Faces", "Area")
    if criterion == "Length":
        return _each(obj.Shape, "Edges", "Length")
    return iter(tools.measures(obj, criterion).items())


def _each(shape, kind, measure):
    """``(number, value)`` of *shape*'s faces or edges, listed and measured as the caller iterates (on the
    measuring thread, BUG-4476)."""
    for number, element in enumerate(getattr(shape, kind), 1):
        yield number, getattr(element, measure)


class MeasureCache:
    """BUG-2560: every body's measure once per panel, gathered in slices so no GUI turn blocks.

    A face Area is a surface integral: the pavilion's 2172 faces took 2.1 s, and the panel measured them on
    every preview. `gather` advances the measures for at most *budget_s* and says whether they are complete.
    BUG-4476: one face's Area alone held the GUI 0.4-0.8 s (Select by Size, armed to panel 0.88 s on the
    pavilion), more than any slice; Area and Length are now measured on a thread (Area releases the GIL,
    BUG-4131) and a slice only waits for it.
    """

    _THREADED = ("Area", "Length")

    def __init__(self):
        self.done, self._open, self._threads = {}, {}, {}

    def _measure(self, key, obj, criterion):
        """Starts measuring *obj* on a thread; its values fill ``self._open[key]`` (`failed` set on a failure)."""
        import threading

        values, failed = {}, []
        try:
            items = _measure_iter(obj, criterion)  # the shape is read here, on the GUI thread
        except Exception:  # noqa: BLE001 - a body without usable topology has no matches
            items = iter(())
            failed.append(True)

        def run():
            try:
                for number, value in items:
                    values[number] = value
            except Exception:  # noqa: BLE001 - a body without usable topology has no matches
                failed.append(True)

        thread = threading.Thread(target=run, name="FoamCAD-measure", daemon=True)
        self._open[key], self._threads[key] = (values, None), (thread, failed)
        thread.start()
        return thread, failed

    def gather(self, objs, criterion, budget_s=None):
        import time

        deadline = None if budget_s is None else time.perf_counter() + budget_s
        for obj in objs:
            if _deleted(obj):  # BUG-4478: a body deleted meanwhile (or its closed document) has nothing to measure
                continue
            key = (obj.Document.Name, obj.Name, criterion)
            if key in self.done:
                continue
            if criterion in self._THREADED:
                thread, failed = self._threads.get(key) or self._measure(key, obj, criterion)
                thread.join(None if deadline is None else max(0.0, deadline - time.perf_counter()))
                if thread.is_alive():
                    return False
                values = self._open.pop(key)[0]
                self._threads.pop(key, None)
                self.done[key] = None if failed else values
                continue
            values, it = self._open.setdefault(key, ({}, None))
            try:
                it = it or _measure_iter(obj, criterion)
                for number, value in it:
                    values[number] = value
                    if deadline is not None and time.perf_counter() > deadline:
                        self._open[key] = (values, it)
                        return False
            except Exception:  # noqa: BLE001 - a body without usable topology has no matches
                values = None
            self._open.pop(key, None)
            self.done[key] = values
        return True

    def measure(self, obj, criterion):
        if _deleted(obj):
            return None
        return self.done.get((obj.Document.Name, obj.Name, criterion))

    def progress(self):
        return sum(len(v) for v, _ in self._open.values()) + sum(len(v or ()) for v in self.done.values())


def find_matches(doc, seed_obj, kind, numbers, criterion, tolerance, scope, cache=None):
    """``{object: [numbers]}`` of everything matching the seeds (measures from *cache*, gathered in full)."""
    from . import selection_tools as tools

    cache = cache or MeasureCache()
    targets = [seed_obj] if scope == "This body" else visible_solids(doc)
    if seed_obj not in targets:
        targets = [seed_obj] + targets
    cache.gather(targets, criterion)
    measure = cache.measure(seed_obj, criterion) or {}
    seeds = [measure[n] for n in numbers if n in measure]
    found = {}
    for obj in targets:
        own = cache.measure(obj, criterion)
        if not own:
            continue
        hits = tools.matching(own, seeds, criterion, tolerance)
        if hits:
            found[obj] = hits
    return found


class SelectSimilar(_SelectionCommand):
    """Select faces of the same area (or colour) or edges of the same length as the picked ones."""

    criterion = "Area"
    icon_key = "selsize"

    def Activated(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        obj, kind, numbers = _seeds()
        if obj is None:
            user_error(tr("[FoamCAD] %s: pick a face (or an edge) as the seed first\n") % tr(self.menu_text))
            return
        from PySide import QtWidgets

        from . import selection_tools as tools
        from .options_host import OptionField, show_options

        choices = tools.CRITERIA_FACE if kind == "Face" else tools.CRITERIA_EDGE
        default = self.criterion if self.criterion in choices else choices[0]
        fields = (
            OptionField("match", "Match by", "choice", default, choices,
                        help="Area or colour of the picked faces; length of the picked edges"),
            OptionField("tolerance", "Tolerance (%)", "number", 5.0, minimum=0.0, maximum=100.0,
                        help="How far from the picked value still counts (area and length); "
                             "colour matches to one 8-bit step"),
            OptionField("scope", "Look in", "choice", "This body", ("This body", "All visible bodies"),
                        help="Search the picked body only, or every visible body"),
        )
        label = []

        def header(parent):
            widget = QtWidgets.QLabel("", parent)
            widget.setObjectName("FoamCADSimilarCount")
            widget.setWordWrap(True)
            label.append(widget)
            return widget

        cache = MeasureCache()
        latest = [None]

        def targets(values):
            return [obj] if values["scope"] == "This body" else [obj] + [o for o in visible_solids(doc) if o is not obj]

        def count_text(values):
            found = find_matches(doc, obj, kind, numbers, values["match"], values["tolerance"],
                                 values["scope"], cache)
            total = sum(len(v) for v in found.values())
            matches = (trn("%d face", "%d faces", total) if kind == "Face"
                       else trn("%d edge", "%d edges", total)) % total
            return found, tr("{matches} match in {bodies}").format(
                matches=matches, bodies=trn("%d body", "%d bodies", len(found)) % len(found))

        def show(text):
            try:
                if label:
                    label[0].setText(text)
                return True
            except RuntimeError:  # the panel closed and took the label with it
                return False

        def panel_open():
            try:
                if label:
                    label[0].objectName()
                return True
            except RuntimeError:  # the panel closed and took the label with it
                return False

        def tick():
            """Measure for one slice, then come back after the event loop has had its turn."""
            values = latest[0]
            if values is None:
                return
            if _deleted(obj) or not panel_open():
                latest[0] = None  # BUG-4478: the seed's body or document is gone, or the panel closed: stop
                return
            if cache.gather(targets(values), values["match"], _SLICE_S):
                latest[0] = None
                show(count_text(values)[1])
                return
            if show(tr("Measuring: {count} done").format(count=cache.progress())):
                from PySide import QtCore
                QtCore.QTimer.singleShot(0, tick)

        def preview(values):
            values = dict(values)
            if cache.gather(targets(values), values["match"], _SLICE_S):
                _found, text = count_text(values)
                show(text)
                return _SelectionResult(text)
            pending = latest[0] is not None
            latest[0] = values
            text = tr("Measuring: {count} done").format(count=cache.progress())
            show(text)
            if not pending:
                from PySide import QtCore
                QtCore.QTimer.singleShot(0, tick)
            return _SelectionResult(text)

        def apply(values):
            from PySide import QtCore

            values = dict(values)
            latest[0] = None  # the preview slices stop; Done gathers what is left on its own

            def select(found, text):
                def reselect():
                    # BUG-2560: one batched change; a separate add per face (2172 on the pavilion) made every
                    # observer and the highlight re-run 2172 times in one GUI turn (5 s)
                    from .options_host import command_selection
                    from .statusbar import select_refs

                    with command_selection():  # BUG-2596: an open tool keeps this selection
                        FoamGui.Selection.clearSelection()
                        select_refs([(hit.Document.Name, hit.Name, "%s%d" % (kind, number))
                                     for hit, hits in found.items() for number in hits])
                # The panel clears the selection as it closes; select once it has.
                QtCore.QTimer.singleShot(0, reselect)
                user_message("[FoamCAD] %s: %s\n" % (tr(self.menu_text), text))

            def finish():
                """BUG-2560: Done before the measures were complete selects once they are, slice by slice."""
                if _deleted(obj):  # BUG-4478: the seed's body or document went away meanwhile
                    return
                if not cache.gather(targets(values), values["match"], _SLICE_S):
                    QtCore.QTimer.singleShot(0, finish)
                    return
                found, text = count_text(values)
                if found:
                    select(found, text)
                else:
                    user_error("[FoamCAD] %s: %s\n" % (
                        tr(self.menu_text), tr("No match: nothing else is within the tolerance")))

            if not cache.gather(targets(values), values["match"], _SLICE_S):
                QtCore.QTimer.singleShot(0, finish)
                return _SelectionResult(tr("Selecting the matches as they are measured"))
            found, text = count_text(values)
            if not found:
                return _SelectionResult("No match: nothing else is within the tolerance", ok=False)
            select(found, text)
            return _SelectionResult(text)

        show_options(
            "Select Similar", self.menu_text, fields, apply, preview=preview, header=header,
            instructions=(tr("Pick a face or edge, choose what to match and how closely, then Done "
                          "selects every match. Esc leaves the selection as it was.")),
                          prompt=tr("Pick a face or edge, choose what to match, then Done."))
        preview(dict(match=default, tolerance=5.0, scope="This body"))


class SelectBySize(SelectSimilar):
    menu_text = "Select by Size"
    tool_tip = "Select every face of similar area (or edge of similar length) to the picked ones"
    criterion = "Area"
    icon_key = "selsize"


class SelectByColour(SelectSimilar):
    menu_text = "Select by Colour"
    tool_tip = "Select every face that shows the same colour as the picked face"
    criterion = "Colour"
    icon_key = "selcolour"


COMMANDS = {
    "FoamCAD_SelectEdgeLoop": SelectEdgeLoop,
    "FoamCAD_SelectEdgeRing": SelectEdgeRing,
    "FoamCAD_SelectBySize": SelectBySize,
    "FoamCAD_SelectByColour": SelectByColour,
}
