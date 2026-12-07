# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 B (systemic item 1): the one pick set every tool reads.

With picks on two or more bodies, tools used to act on the first (or the last) pick and say nothing
(BUG-3869 family). A tool now reads the selection through `PickSet`: it either acts on every pick, or
it refuses in plain words that name the picks it will not use (`not_used_text`). The same rule runs
whether the picks came before the tool (pre-selected) or after it (armed first, then Ctrl+click), since
both routes end in the command's own ``Activated``.

The pure half has no FoamCAD and no Qt (`Test/test_pick_set.py`); ``from_selection`` reads FoamGui's
selection entries (``.Object``, ``.SubElementNames``) and is the only runtime piece.
"""

from __future__ import annotations

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _kind(sub: str) -> str:
    leaf = str(sub or "").split(".")[-1]
    for kind in ("Face", "Edge", "Vertex"):
        if leaf.startswith(kind):
            return kind
    return "Body" if not leaf else "Other"


class PickSet:
    """The picks of one selection, in pick order, grouped by object.

    ``entries`` are ``(object_name, label, subs)``: ``subs`` empty for a whole-object pick.
    """

    def __init__(self, entries=()):
        self._order: list[str] = []
        self._labels: dict[str, str] = {}
        self._subs: dict[str, list[str]] = {}
        for name, label, subs in entries:
            name = str(name)
            if name not in self._subs:
                self._order.append(name)
                self._subs[name] = []
                self._labels[name] = str(label or name)
            for sub in subs or ():
                if sub and sub not in self._subs[name]:
                    self._subs[name].append(str(sub))

    @classmethod
    def from_selection(cls, selection_ex):
        """From FoamGui ``Selection.getSelectionEx()`` entries."""
        return cls((entry.Object.Name, getattr(entry.Object, "Label", entry.Object.Name),
                    tuple(str(sub) for sub in (entry.SubElementNames or ()))) for entry in selection_ex or ())

    # ---- reading ------------------------------------------------------------------------------------
    @property
    def objects(self) -> list[str]:
        return list(self._order)

    def label(self, name) -> str:
        return self._labels.get(name, name)

    def subs(self, name, kind=None) -> list[str]:
        return [sub for sub in self._subs.get(name, ()) if kind is None or _kind(sub) == kind]

    def is_whole(self, name) -> bool:
        return name in self._subs and not self._subs[name]

    def refs(self, name=None) -> list[str]:
        """``"Box.Face3"`` per picked sub-element, ``"Box"`` for a whole object; one object or all."""
        names = self._order if name is None else [name]
        return [n + ("." + sub if sub else "") for n in names for sub in (self._subs[n] or ("",))]

    def shown(self, refs) -> list[str]:
        """*refs* as the user reads them: the object's label, not its internal name."""
        out = []
        for ref in refs:
            name, dot, sub = str(ref).partition(".")
            out.append(self.label(name) + (dot + sub if dot else ""))
        return out

    def with_kind(self, kind) -> list[str]:
        """The objects that hold at least one pick of *kind* ("Face", "Edge", "Vertex"; "Body": whole picks)."""
        if kind == "Body":
            return [n for n in self._order if self.is_whole(n)]
        return [n for n in self._order if self.subs(n, kind)]

    def others(self, keep) -> list[str]:
        """The refs on objects other than *keep* (a name or a collection of names)."""
        keep = {keep} if isinstance(keep, str) else set(keep)
        return [ref for n in self._order if n not in keep for ref in self.refs(n)]


def not_used_text(tool, refs, reason, hint="") -> str:
    """The refusal of a tool that will not use *refs*: names them, says why, and what to do instead.

    ``"Linear Pattern: K02_cyl is not used; Linear Pattern acts on one body at a time. Pattern each body in
    turn."``
    """
    refs = list(refs)
    what = ", ".join(refs)
    verb = tr("is not used") if len(refs) == 1 else tr("are not used")
    text = tr("{tool}: {what} {verb}; {reason}.").format(tool=tr(tool), what=what, verb=verb, reason=tr(reason))
    return text + (" " + tr(hint).rstrip(".") + "." if hint else "")


#: The last refusal a pick-set check gave, for the open form that re-ran its command on a Ctrl+click
#: (options_host.extend): the form stays on its own target and shows this instead of a generic note.
_LAST_REFUSAL = [""]


def note_refusal(text) -> str:
    _LAST_REFUSAL[0] = str(text or "")
    return _LAST_REFUSAL[0]


def take_refusal() -> str:
    """The refusal noted since the last call, once; ``""`` when none was."""
    text, _LAST_REFUSAL[0] = _LAST_REFUSAL[0], ""
    return text
