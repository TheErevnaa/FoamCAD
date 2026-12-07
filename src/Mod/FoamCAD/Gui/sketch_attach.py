# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3347: Attach (Sketcher_MapSketch) with a sketch and the faces, edges or vertices to attach it to selected.

The stock command treats every selected object as a support, the selected sketch included: it then asks for the
sketch to attach from a list of the *other* sketches (a modal list), or, when the selected sketch is the only one,
refuses with "Cannot attach sketch to itself!". Either way the sketch the user selected is never attached, and the
ribbon's own hint says "select a sketch first".

With exactly one sketch and at least one other reference selected, the ribbon runs ``CAD.SKETCH.ATTACH`` instead:
the sketch is attached to the other references in the mode the attacher suggests (what the stock dialog
pre-selects), one undo step, and the status bar names the result. A sketch alone is refused with what to add.
Any other selection (references only, several sketches) keeps the stock command.
"""

from __future__ import annotations

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

ACTION = "Sketcher_MapSketch"
SKETCH_TYPE = "Sketcher::SketchObject"


def attach_request(selection):
    """What Attach does with *selection*, a list of ``(object name, type id, sub-element names)`` (pure).

    Returns ``("attach", sketch, support)`` with ``support`` as ``Object`` / ``Object.Sub`` strings,
    ``("refuse", reason)``, or ``("stock",)``.
    """
    sketches = [name for name, type_id, subs in selection if type_id == SKETCH_TYPE and not subs]
    if len(sketches) != 1:
        return ("stock",)  # i18n-ok: a request kind, never shown
    sketch = sketches[0]
    support = []
    for name, _type_id, subs in selection:
        if name == sketch:
            continue
        support.extend(["%s.%s" % (name, sub) for sub in subs] if subs else [name])
    if not support:
        return ("refuse", tr(  # i18n-ok: the request kind is never shown; the reason is wrapped
            "Attach: select the face, edge or vertex to attach {sketch} to as well (Ctrl+click it)").format(
                sketch=sketch))
    return ("attach", sketch, support)  # i18n-ok: a request kind and object names, never shown


def attach_selected():  # pragma: no cover - GUI
    """Run Attach on the current selection when `attach_request` takes it; returns False for the stock command."""
    import FoamGui  # noqa: PLC0415

    from .statusbar import user_error, user_message  # noqa: PLC0415

    picked = [(s.ObjectName, s.Object.TypeId, tuple(n for n in s.SubElementNames if n))
              for s in FoamGui.Selection.getSelectionEx()]
    request = attach_request(picked)
    if request[0] == "stock":
        return False
    if request[0] == "refuse":
        user_error("[FoamCAD] %s\n" % request[1])
        return True
    _kind, sketch, support = request
    from .commands import invoke, when_done  # noqa: PLC0415

    def report(final):
        if final is not None and final.succeeded:
            import FoamApp  # noqa: PLC0415

            obj = FoamApp.ActiveDocument.getObject(sketch) if FoamApp.ActiveDocument is not None else None
            user_message(tr("[FoamCAD] Attach: {sketch} attached to {support} ({mode})\n").format(
                sketch=sketch, support=", ".join(support), mode=getattr(obj, "MapMode", "?")))
        else:
            user_error(tr("[FoamCAD] Attach: %s\n") % (getattr(final, "message", None) or tr("refused")))

    when_done(invoke("CAD.SKETCH.ATTACH", sketch=sketch, support=support), report)
    return True
