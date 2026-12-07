# SPDX-License-Identifier: LGPL-2.1-or-later
"""Related-selection suggestions: the expansions a pick makes available (R5 P10).

§6.1's power selection has been in the engine since GP7 --
`foamcad/direct/selection.py` defines eleven intents and `DIRECT.SELECT`
evaluates any of them read-only, returning the matching faces and their count.
Four of those eleven reached the GUI, as menu entries the user had to know to
go looking for. The other seven were reachable only by passing `intent=` to the
Facade.

P10 is the inversion: instead of the user naming an expansion and finding out
what it matches, the pick offers what it matches. Click a face, and the tab
says "22 faces with the same radius" -- because it asked.

Three rules shape this file.

**Nothing here decides what an intent means.** Every count and every face list
comes from `DIRECT.SELECT`, the same operation the ribbon's Tangent Chain runs.
A panel that grew its own idea of "coplanar" would be a second selection engine,
free to disagree with the certified one about which faces the user just got.

**A suggestion that expands to nothing is not offered.** An intent matching one
face is matching the seed and nothing else, and a row saying "1 face" that
selects what is already selected is a control that does nothing -- §3.10. The
rows are filtered on the count the engine reported, so the tab is empty when
the pick genuinely has no relatives, rather than listing ten dead buttons.

**The intent list is read against the engine, not typed.** `LABELS` below is
keyed by `SelectionIntent`'s own values and `Test/test_suggest.py` asserts the
correspondence in both directions, so an intent added to the engine fails a
test instead of quietly never being offered -- which is exactly how seven of
them stayed out of reach in the first place.

The pure half -- which intents exist, how a count becomes a phrase, and which
rows survive -- is above the runtime divider and imports nothing from the
application.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr, trn  # type: ignore[no-redef]


DOCK_NAME = "FoamCADSuggest"

#: The intent that is not a suggestion: `single` is the pick itself.
SEED_INTENT = "single"

#: intent -> (button label, what the count counts). The nouns are written to
#: read as a sentence after a number: "22 faces with the same radius".
LABELS = {
    "tangent_chain": ("Tangent Chain", "faces continuing tangentially"),
    "coplanar": ("Coplanar", "faces in the same plane"),
    "same_radius": ("Same Radius", "faces with the same radius"),
    "connected": ("Connected", "faces sharing an edge"),
    "parallel_normal": ("Parallel", "faces pointing the same way"),
    "opposite_normal": ("Opposite", "faces pointing the other way"),
    "same_area": ("Same Area", "faces of the same area"),
    "all_holes": ("Holes", "openings through the solid"),
    "internal": ("Internal", "faces on the inside"),
    "external": ("External", "faces on the outside"),
    "chamfer_chain": ("Chamfer Chain", "chamfer faces joined end to end"),  # BUG-4275
    "transform_match": ("Transform Match", "faces the seed lands on when moved"),  # FoamMesh F13
    "same_type_and_size": ("Same Shape", "faces of the same type and size"),  # FoamMesh F13
}

#: Below this a row would select what is already selected.
MINIMUM_MATCH = 2


def intents() -> tuple:
    """Every intent worth offering, in the order the tab lists them."""
    return tuple(LABELS)


def phrase(intent, count) -> str:
    """"22 faces with the same radius", or "" for an intent nobody labelled."""
    if str(intent or "") not in LABELS:
        return ""
    return "%d %s" % (int(count), tr(LABELS[str(intent or "")][1]))  # i18n-ok: count and phrase


def label(intent) -> str:
    return tr(LABELS[str(intent or "")][0]) if str(intent or "") in LABELS else ""


def offered(counts) -> tuple:
    """The rows to show, as `(intent, count, phrase)`, in `LABELS` order.

    *counts* maps intent to what the engine reported; an intent missing from it
    is one whose evaluation failed or was never run, and is dropped rather than
    shown as zero -- "0 faces" and "we could not ask" are different statements
    and the tab must not make one look like the other.
    """
    rows = []
    for intent in intents():
        count = counts.get(intent) if counts else None
        if count is None or int(count) < MINIMUM_MATCH:
            continue
        rows.append((intent, int(count), phrase(intent, count)))
    return tuple(rows)


def summary(rows, seed="") -> str:
    """The line above the rows. States the seed, because the rows are about it."""
    if not rows:
        return tr("No related faces for this pick.")
    where = tr(" of %s") % seed if seed else ""
    return trn("%d way to expand this pick%s:", "%d ways to expand this pick%s:", len(rows)) % (
        len(rows), where)


# ---------------------------------------------------------------- runtime
#
# Below the divider everything needs a live GUI session and a document.


def _qt():  # pragma: no cover - requires a GUI session
    try:
        from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover - older FoamCAD shim
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtGui, QtWidgets


def _invoke():  # pragma: no cover - requires a GUI session
    try:
        from .commands import invoke  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands import invoke  # type: ignore[no-redef]  # noqa: PLC0415
    return invoke


def _seed():  # pragma: no cover - requires a GUI session
    """The single face the suggestions are about, or `(None, 0)`.

    Suggestions are for one seed. Two selected faces have two sets of
    relatives and no single answer, so the tab says so rather than picking one
    of them and looking authoritative about it.
    """
    import FoamGui  # noqa: PLC0415

    entries = FoamGui.Selection.getSelectionEx()
    if len(entries) != 1:
        return None, 0
    names = list(getattr(entries[0], "SubElementNames", ()) or ())
    if len(names) != 1 or not names[0].startswith("Face"):
        return None, 0
    digits = names[0][4:]
    if not digits.isdigit():
        return None, 0
    return entries[0].Object, int(digits)


def counts_for(obj, seed_index, then):  # pragma: no cover - requires a GUI session
    """Ask `DIRECT.SELECT` what each intent matches, then `then(counts)`. Read-only throughout.

    One call per intent, each of which the handler documents as read-only. An
    intent that raises is left out of the mapping rather than recorded as zero
    -- `offered` treats the two differently on purpose. 2D.2: the calls run one
    after another, each started from the previous one's `then`, so the GUI
    thread never waits for a worker.
    """
    invoke = _invoke()
    counts = {}
    left = list(intents())

    def ask():
        if not left:
            then(counts)
            return
        intent = left.pop(0)

        def got(result):
            if result and result.artifacts:
                counts[intent] = int(result.artifacts[0].payload.get("count", 0))
            ask()

        try:
            invoke("DIRECT.SELECT", target=obj.Name, seed=seed_index, intent=intent, then=got)
        except Exception:  # noqa: BLE001 - an intent that cannot answer is not a row
            ask()

    ask()


def apply_intent(obj, seed_index, intent):  # pragma: no cover - requires a GUI session
    """Reflect an expansion into the 3D selection.

    Runs the same operation the count came from, so what the user gets is what
    the row promised. `_reflect_selection` is reused from `commands.py` rather
    than reimplemented -- one way to put a selection result on screen.
    """
    from .commands import _reflect_selection  # noqa: PLC0415

    return _invoke()(
        "DIRECT.SELECT", target=obj.Name, seed=seed_index, intent=intent,
        then=lambda result: _reflect_selection(obj, result),   # 2D.2: once its worker ends
    )


def install_suggestions():  # pragma: no cover - requires a GUI session
    """Put the Suggestions dock up and keep it following the selection."""
    import FoamGui  # noqa: PLC0415

    QtCore, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    if dock is None:
        dock = QtWidgets.QDockWidget(tr("Suggestions"), window)
        dock.setObjectName(DOCK_NAME)
        body = QtWidgets.QWidget(dock)
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(6, 6, 6, 6)
        heading = QtWidgets.QLabel(tr("Select a face to see related selections."), body)
        heading.setWordWrap(True)
        heading.setObjectName("FoamCADSuggestSummary")
        layout.addWidget(heading)
        rows = QtWidgets.QVBoxLayout()
        layout.addLayout(rows)
        layout.addStretch(1)
        dock.setWidget(body)
        dock._foamcad_summary = heading
        dock._foamcad_rows = rows
        window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
        existing = [
            other for other in window.findChildren(QtWidgets.QDockWidget)
            if other is not dock
            and other.objectName() in ("FoamCADInspect", "FoamCADSelectionRules")
        ]
        if existing:
            window.tabifyDockWidget(existing[0], dock)
        # Suggestions are available on demand; a fresh, empty panel must not
        # claim viewport width. Existing instances retain the user's choice.
        dock.hide()

    _observe(dock)
    refresh_suggestions(dock)
    dock._foamcad_refresh = lambda: refresh_suggestions(dock)
    return dock


_OBSERVER = [None]


def _observe(dock):  # pragma: no cover - requires a GUI session
    import FoamGui  # noqa: PLC0415

    if _OBSERVER[0] is not None:
        return _OBSERVER[0]

    class SuggestObserver:
        def addSelection(self, *_args):  # noqa: N802 - FoamCAD API
            refresh_suggestions(dock)

        def removeSelection(self, *_args):  # noqa: N802 - FoamCAD API
            refresh_suggestions(dock)

        def clearSelection(self, *_args):  # noqa: N802 - FoamCAD API
            refresh_suggestions(dock)

        def setSelection(self, *_args):  # noqa: N802 - FoamCAD API
            refresh_suggestions(dock)

    observer = SuggestObserver()
    FoamGui.Selection.addObserver(observer)
    _OBSERVER[0] = observer
    return observer


def refresh_suggestions(dock):  # pragma: no cover - requires a GUI session
    """Rebuild the rows for the current pick.

    Returns early while the dock is hidden. Each refresh evaluates ten intents
    against the model, and spending that on a panel nobody is looking at would
    make every click on a large part slower for no visible reason.
    """
    if dock is None or not dock.isVisible():  # BUG-3163: before the Qt import, it runs once per native add
        return None
    _, _, QtWidgets = _qt()
    rows_layout = getattr(dock, "_foamcad_rows", None)
    heading = getattr(dock, "_foamcad_summary", None)
    if rows_layout is None or heading is None:
        return None
    while rows_layout.count():
        item = rows_layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()

    obj, seed_index = _seed()
    if obj is None:
        heading.setText(tr("Select a single face to see related selections."))
        return ()

    token = dock._foamcad_suggest_token = object()

    def counted(counts):   # 2D.2: once every intent answered; a newer pick drops this one
        if getattr(dock, "_foamcad_suggest_token", None) is not token:
            return
        rows = offered(counts)
        heading.setText(summary(rows, "Face%d" % seed_index))
        for intent, _count, text in rows:
            button = QtWidgets.QPushButton("%s — %s" % (label(intent), text), dock)
            button.setToolTip(tr("Select these and replace the current selection"))
            button.clicked.connect(
                lambda _checked=False, name=intent: apply_intent(obj, seed_index, name)
            )
            rows_layout.addWidget(button)

    heading.setText(tr("Counting related selections…"))
    counts_for(obj, seed_index, counted)
    return None


__all__ = [
    "DOCK_NAME", "LABELS", "MINIMUM_MATCH", "SEED_INTENT", "apply_intent",
    "counts_for", "install_suggestions", "intents", "label", "offered",
    "phrase", "refresh_suggestions", "summary",
]
