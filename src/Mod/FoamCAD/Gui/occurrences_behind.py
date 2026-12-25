# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-6-17: a file whose components show their part as it was before a later step says so when it opens.

Nothing in the file is changed: Replace Component brings a component up to date. An application observer; as in
``drawing_ready``, a document is looked at when it is first activated after it was read.
"""

from __future__ import annotations

try:
    from .i18n import tr
    from .statusbar import notify
except ImportError:  # FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    from statusbar import notify  # type: ignore[no-redef]


def notice(document) -> str:
    """The sentence for the user, or "" when every component is up to date."""
    from foamcad.cad.instances import behind  # noqa: PLC0415

    rows = [f"{link.Label} ({result.Label})" for link, result in behind(document)]
    if not rows:
        return ""
    more = tr(" and {count} more").format(count=len(rows) - 3) if len(rows) > 3 else ""
    return tr("These components show their part as it was before a later step: {names}. "
              "Replace Component brings them up to date.").format(names=", ".join(rows[:3]) + more)


class Observer:
    def __init__(self):
        self._created = set()

    def slotCreatedDocument(self, doc):  # noqa: N802 - observer API
        self._created.add(doc.Name)

    def slotDeletedDocument(self, doc):  # noqa: N802 - observer API
        self._created.discard(doc.Name)

    def slotActivateDocument(self, doc):  # noqa: N802 - observer API
        if doc.Name in self._created and not doc.Restoring and not doc.ApplyingChangeSet and doc.Objects:
            self._created.discard(doc.Name)
            text = notice(doc)
            if text:
                notify(text, "warning")


def install():
    import FoamApp  # noqa: PLC0415

    if hasattr(FoamApp, "addDocumentObserver"):  # a test's stand-in has none
        FoamApp.addDocumentObserver(Observer())
