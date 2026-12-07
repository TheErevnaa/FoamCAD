# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-16: keep drawing dimensions honest after every document recompute.

A document observer re-checks each tracked ``DrawViewDimension`` (see ``handlers.refresh_document``) once a
recompute has finished: an edge that vanished flags its dimension ``dangling``; an edge that moved to a new
index re-binds to it.  Nothing here touches the model. An edge that split, merged or became ambiguous is flagged "review" with candidates, not re-bound.  The observer is installed lazily (first drawing op or the GUI command module, never at import), once per session, only
where FoamCAD exists, and a failure is reported on the console and never raised into the recompute.
"""

from __future__ import annotations

_STATE = {"observer": None, "busy": False}


class _DrawingObserver:
    def slotRecomputedDocument(self, doc):  # noqa: N802 - FoamCAD's callback name
        if _STATE["busy"]:
            return
        # NF-032: a change set being applied is a worker's finished result; its dimensions were refreshed there, and
        # the master re-checks them once in the post-apply hook (Gui/drawing_ready.py), not on every recompute.
        if getattr(doc, "ApplyingChangeSet", False):
            return
        _STATE["busy"] = True
        try:
            from . import handlers  # noqa: PLC0415

            if handlers.has_tracked(doc.Objects):
                handlers.refresh_document(doc)
        except Exception as exc:  # noqa: BLE001 - never break a recompute
            try:
                import FoamApp  # noqa: PLC0415

                FoamApp.Console.PrintWarning("[FoamCAD] drawing refresh failed: %s\n" % exc)
            except ImportError:
                pass
        finally:
            _STATE["busy"] = False


#: Where the live observer is remembered: on the FoamCAD module, so a second copy of this file (the source tree
#: imported beside the build copy, BUG-661) finds it, takes it down and registers itself instead of joining it.
_SLOT = "_foamcad_drawing_observer"


def active():
    """The registered observer (of whichever copy of this module installed it), or None."""
    try:
        import FoamApp  # noqa: PLC0415
    except ImportError:
        return None
    return getattr(FoamApp, _SLOT, None)


def uninstall():
    """Take the registered observer down (idempotent)."""
    try:
        import FoamApp  # noqa: PLC0415
    except ImportError:
        return
    current = getattr(FoamApp, _SLOT, None)
    if current is not None:
        try:
            FoamApp.removeDocumentObserver(current)
        except Exception:  # noqa: BLE001 - already gone
            pass
        setattr(FoamApp, _SLOT, None)
    _STATE["observer"] = None


def install():
    """Register this copy's observer (idempotent); replaces another copy's; False outside FoamCAD."""
    try:
        import FoamApp  # noqa: PLC0415
    except ImportError:
        return False
    current = getattr(FoamApp, _SLOT, None)
    if current is not None and current is _STATE["observer"]:
        return True
    if current is not None:  # another copy of this module owns it: replace, never double up
        try:
            FoamApp.removeDocumentObserver(current)
        except Exception:  # noqa: BLE001 - already gone
            pass
    _STATE["observer"] = _DrawingObserver()
    FoamApp.addDocumentObserver(_STATE["observer"])
    setattr(FoamApp, _SLOT, _STATE["observer"])
    return True
