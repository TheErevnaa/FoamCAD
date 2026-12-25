# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared vocabulary of the task panels (PLAN-015 N9-11, layout in Plan/artifacts/plan015-W2-20261022/N9-11a/LAYOUT.md).

Pure data and pure functions, no FoamCAD or Qt import, so the unit tests and every panel module can use it:

  * the shared states a modelling panel offers the same way everywhere: units, sign/direction,
    symmetric, end condition, and the result (add / cut / new body);
  * ``audit_field`` tells whether one ``OptionField`` spells a shared state the canonical way;
  * the preview states (pending / ready / approximate / stale / invalid) with a text word and a stock
    icon name each, so a state is never carried by colour alone;
  * ``DocumentScoped`` keeps remembered panel state per document, so an object name typed or picked in
    one document is never offered to another.

Nothing here decides geometry. A panel renders these words and routes values to the facade.
"""

from __future__ import annotations

from dataclasses import dataclass

try:
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

LENGTH_UNITS = ("mm", "cm", "m", "in", "ft")
ANGLE_UNITS = ("deg", "rad")

# ------------------------------------------------------------------ shared states


@dataclass(frozen=True)
class SharedState:
    key: str
    name: str  # the canonical OptionField name
    label: str  # the canonical label
    kind: str
    aliases: tuple[str, ...] = ()  # other field names that mean the same thing
    help: str = ""
    meanings: tuple[str, ...] = ()  # other accepted labels, each naming a distinct meaning of the state


REVERSE = SharedState(
    "reverse", "reversed", "Reverse direction", "bool", ("reverse", "reversed"),
    "Run the other way along the same axis. The sign of a distance is not used for this.")
SYMMETRIC = SharedState(
    "symmetric", "symmetric", "Both sides (symmetric)", "bool", ("symmetric", "both"),
    "Split the distance evenly to both sides of the profile or face.",
    # D27 (BUG-3808): the label says which distance the box holds. Pad/Pocket split a total distance;
    # Pull applies the distance to each side.
    ("Symmetric (total distance)", "Both sides (distance each way)"))

#: Words every end-condition choice uses. A tool offers the subset it supports, in this order.
END_CONDITIONS = ("Dimension", "Through All", "Up To First", "Up To Last", "Up To Face",
                  "Up To Vertex", "Up To Body", "Symmetric", "Two Sides")
END_CONDITION = SharedState(
    "end_condition", "end_condition", "End", "choice", ("end_condition",),
    "How far the feature runs.")

#: What a feature does to the model. ``label`` is the canonical word; ``aliases`` are the words tools
#: use today, so a check can drive them all through one meaning.
RESULT_ADD, RESULT_CUT, RESULT_NEW = "add", "cut", "new_body"
RESULT_LABELS = {RESULT_ADD: "Add to body", RESULT_CUT: "Cut from body", RESULT_NEW: "New body"}
_RESULT_WORDS = {
    "add": RESULT_ADD, "add to body": RESULT_ADD, "join": RESULT_ADD, "merge": RESULT_ADD, "boss": RESULT_ADD,
    "fuse": RESULT_ADD,
    "cut": RESULT_CUT, "cut from body": RESULT_CUT, "subtract": RESULT_CUT,
    "new body": RESULT_NEW, "new solid": RESULT_NEW, "new component": RESULT_NEW, "base": RESULT_NEW,
    "new": RESULT_NEW,
}
RESULT_FIELD_NAMES = ("operation", "result", "result_policy")


def result_meaning(value) -> str | None:
    """The shared meaning of a tool's Result/Operation choice, or None for a tool-specific word
    ("Modify", "Intersect", "Copy face", ...) that has no single add/cut/new meaning."""
    return _RESULT_WORDS.get(str(value).strip().lower())


SHARED_BY_ALIAS = {alias: state for state in (REVERSE, SYMMETRIC, END_CONDITION) for alias in state.aliases}


def audit_field(name: str, label: str, kind: str) -> list[str]:
    """What is non-canonical about one field's label or kind, as short phrases (empty when it conforms).

    A field is judged when its name is one of a shared state's names. The name itself is the facade
    parameter and is not judged; the user-visible label and the control kind are.
    """
    state = SHARED_BY_ALIAS.get(name)
    if state is None:
        return []
    out = []
    if kind != state.kind:
        out.append("kind %r should be %r" % (kind, state.kind))  # i18n-ok: contract audit, test-only
    if label != state.label and label not in state.meanings:
        out.append("label %r should be %r" % (label, state.label))  # i18n-ok: contract audit, test-only
    return out


def audit_end_choices(choices) -> list[str]:
    """Words of an end-condition list that the shared vocabulary does not have, or lists out of order."""
    extra = [c for c in choices if c not in END_CONDITIONS]
    order = [c for c in END_CONDITIONS if c in choices]
    seen = [c for c in choices if c in END_CONDITIONS]
    out = ["unknown end condition %r" % c for c in extra]  # i18n-ok: contract audit, test-only
    if seen != order:
        out.append("end conditions out of the shared order")  # i18n-ok: contract audit, test-only
    return out


# ------------------------------------------------------------------ units


def unit_choices(kind: str) -> tuple[str, ...]:
    """The unit selector a field of this kind shows; () for kinds that carry no unit."""
    return {"length": LENGTH_UNITS, "angle": ANGLE_UNITS}.get(kind, ())


# ------------------------------------------------------------------ preview states


@dataclass(frozen=True)
class PreviewState:
    key: str
    word: str  # always shown, first in the status line
    icon: str  # stock Qt standard-pixmap name (QStyle.SP_*): no new assets
    commit: bool  # whether Done may commit in this state
    tip: str


PREVIEW_STATES = {
    "pending": PreviewState("pending", "Preview pending", "SP_BrowserReload", False,
                            "A preview is being computed; Done waits for it."),
    "ready": PreviewState("ready", "Preview ready", "SP_DialogApplyButton", True,
                          "The preview matches the values shown."),
    "approximate": PreviewState("approximate", "Preview approximate", "SP_MessageBoxInformation", True,
                                "The preview is a faster approximation; the committed result is exact."),
    "stale": PreviewState("stale", "Preview out of date", "SP_BrowserStop", False,
                          "The values or the target changed after this preview; it is being replaced."),
    "invalid": PreviewState("invalid", "Preview failed", "SP_MessageBoxWarning", False,
                            "These values cannot be applied; the reason is next to the control."),
}


def preview_state_for(status: str, *, warnings=(), stale=False, approximate=False) -> str:
    """The shared preview state for a facade lifecycle status word (``result.status.value``)."""
    if stale:
        return "stale"
    status = str(status or "").upper()
    if status in ("RUNNING", "REQUESTED", "VALIDATED", "RECOMPUTING", "VALIDATING"):
        return "pending"
    if status in ("PLANNED", "PREVIEWED", "COMMITTED", "REQUIRES_REVIEW"):
        return "approximate" if approximate else "ready"
    if status == "CANCELLED":
        return "stale"
    return "invalid"  # FAILED, ROLLED_BACK, PREVIEW_SKIPPED_BY_POLICY, anything unknown: never committable


def preview_line(state: str, detail: str = "") -> str:
    """The status text for a preview state: the state word first, then the detail.

    The word carries the state, the icon and tooltip repeat it, and colour may be added on top.
    """
    info = PREVIEW_STATES[state]
    detail = str(detail or "").strip()
    return tr(info.word) + (": " + detail if detail else "")


def can_commit(state: str) -> bool:
    return PREVIEW_STATES[state].commit


# ------------------------------------------------------------------ remembered settings


class DocumentScoped:
    """Remembered state that belongs to one document.

    Values are stored under the document's identity (``Uid`` when it has one, else ``Name``), so
    the object names, ids and picks a panel remembers for document A are not seen when document B
    is active, even if B has an object of the same name. ``forget`` is for a closed document.
    """

    def __init__(self):
        self._by_doc: dict[str, dict] = {}

    @staticmethod
    def key(document) -> str | None:
        if document is None:
            return None
        return str(getattr(document, "Uid", None) or getattr(document, "Name", "") or "") or None

    def get(self, document, name, default=None):
        key = self.key(document)
        return default if key is None else self._by_doc.get(key, {}).get(name, default)

    def set(self, document, name, value):
        key = self.key(document)
        if key is not None:
            self._by_doc.setdefault(key, {})[name] = value

    def forget(self, document):
        self._by_doc.pop(self.key(document) or "", None)

    def documents(self) -> list[str]:
        return sorted(self._by_doc)

