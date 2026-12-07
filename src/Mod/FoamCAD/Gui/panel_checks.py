# SPDX-License-Identifier: LGPL-2.1-or-later
"""A6-06 (PLAN-021 3E): the named-region checks as an issue list.

Detect Overlap, Find Unassigned, Validate and Review Queue each return one artifact. `region_issues`
turns that artifact into rows of the shared issue list (`issue_list.py`): what is wrong, and the faces
it is about, so choosing a row selects and frames them. The pure half has no FoamCAD and no Qt
(`Test/test_region_issues.py`); `show_check` below the runtime divider puts the rows in one dock.
"""

from __future__ import annotations

try:
    from .issue_list import Issue
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from issue_list import Issue  # type: ignore[no-redef]

#: Validation severities (foamcad.semantic.validate.Severity values) -> issue-list levels.
_LEVEL = {"blocking_error": "error", "warning": "warning", "recommendation": "info", "information": "info"}

#: The artifact kind each check returns.
CHECK_KINDS = ("overlap_report", "unassigned_report", "validation_report", "review_queue", "reconciliation_report")

#: A6-09: Remap Names outcomes (foamcad.semantic.reconcile) -> level and the words of the row.
_REMAP = {"requires_review": ("warning", "sent to review; publication is blocked until it is resolved"),
          "invalidated": ("error", "could not be mapped"),
          "accepted_automatic": ("info", "mapped automatically")}


def _ref(ref) -> str:
    return str(ref).split("#", 1)[-1]


def entity_refs(entity, members_of) -> tuple[str, ...]:
    """The faces a finding is about: a region's members, or the entity itself when it is a face."""
    entity = str(entity or "")
    if entity in members_of:
        return tuple(_ref(member) for member in members_of[entity])
    return (_ref(entity),) if "." in entity else ()


def region_issues(kind: str, payload: dict, members_of: dict | None = None) -> list:
    """Issue rows for one check artifact; `members_of` maps a region id or name to its faces."""
    members_of = members_of or {}
    payload = payload or {}
    if kind == "overlap_report":
        return [Issue("%s is claimed by %s" % (_ref(ref), ", ".join(map(str, names))), "error", (_ref(ref),),
                      key=_ref(ref))
                for ref, names in sorted((payload.get("overlaps") or {}).items())]
    if kind == "unassigned_report":
        if not payload.get("checked", True):
            return [Issue("The faces were not checked: there is no solid to examine", "info")]
        return [Issue("%s belongs to no region" % _ref(ref), "error", (_ref(ref),), key=_ref(ref))
                for ref in payload.get("unassigned") or ()]
    if kind == "validation_report":
        rows = []
        for finding in payload.get("findings") or ():
            text = "%s: %s" % (finding.get("id", ""), finding.get("explanation", ""))
            if finding.get("suggested_action"):
                text += " -- %s" % finding["suggested_action"]
            rows.append(Issue(text, _LEVEL.get(str(finding.get("severity", "")), "info"),
                              entity_refs(finding.get("entity"), members_of), key=str(finding.get("id", ""))))
        return rows
    if kind == "review_queue":
        rows = []
        for entry in payload.get("entries") or ():
            name = entry.get("display_name") or entry.get("sem_id", "")
            text = "%s awaits review (%s)" % (name, entry.get("review_state", "pending"))
            if entry.get("critical"):
                text += "; publication is blocked until it is resolved"
            rows.append(Issue(text, "error" if entry.get("critical") else "warning",
                              entity_refs(entry.get("sem_id"), members_of), key=str(entry.get("sem_id", ""))))
        return rows
    if kind == "reconciliation_report":
        rows = []
        for outcome in payload.get("outcomes") or ():
            level, words = _REMAP.get(str(outcome.get("outcome", "")), ("info", str(outcome.get("outcome", ""))))
            shape = [flag for flag in ("split", "merged") if outcome.get(flag)]
            text = "%s %s (%s -> %s faces%s)" % (
                outcome.get("display_name") or outcome.get("sem_id", ""), words, outcome.get("members_before", "?"),
                outcome.get("members_after", "?"), ", " + ", ".join(shape) if shape else "")
            rows.append(Issue(text, level, entity_refs(outcome.get("sem_id"), members_of),
                              key=str(outcome.get("sem_id", ""))))
        return rows
    return []


# runtime ---------------------------------------------------------------------

_CHECKS = {}


def region_members():  # pragma: no cover - requires a GUI session
    """Region id and display name -> its faces, for the active document."""
    import FoamApp  # noqa: PLC0415

    try:
        from .commands import session
        from .panel import region_refs
    except ImportError:  # pragma: no cover - flat module path
        from commands import session  # type: ignore[no-redef]
        from panel import region_refs  # type: ignore[no-redef]

    members_of = {}
    document = FoamApp.ActiveDocument
    if document is not None:
        for row in session(document).named_regions():
            refs = region_refs(row)
            for key in (row.get("sem_id"), row.get("display_name")):
                if key:
                    members_of[str(key)] = refs
    return members_of


def show_check(title: str, result):  # pragma: no cover - requires a GUI session
    """Show a check's result as rows in the "FoamCADChecks" dock; returns the issue-list widget."""
    if result is None:
        return None
    try:
        from .issue_list import IssueListWidget
        from .panel import _dock
    except ImportError:  # pragma: no cover - flat module path
        from issue_list import IssueListWidget  # type: ignore[no-redef]
        from panel import _dock  # type: ignore[no-redef]

    members_of = region_members()
    issues = []
    for artifact in getattr(result, "artifacts", ()) or ():
        if artifact.kind in CHECK_KINDS:
            issues.extend(region_issues(artifact.kind, artifact.payload, members_of))
    if not issues and getattr(result, "succeeded", False):
        issues = [Issue("%s: nothing to report" % title, "info")]
    elif not issues:
        issues = [Issue(str(getattr(result, "message", "") or "%s did not run" % title), "error")]

    dock, body, is_new = _dock("FoamCADChecks", title)
    dock.setWindowTitle(title)
    view = _CHECKS.get("view")
    if is_new or view is None:
        from PySide import QtGui  # noqa: PLC0415

        layout = body.layout() or QtGui.QVBoxLayout(body)
        view = IssueListWidget(body, issues)
        layout.addWidget(view.widget)
        _CHECKS["view"] = view
    else:
        view.set_issues(issues)
    return view
