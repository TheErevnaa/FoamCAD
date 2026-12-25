# SPDX-License-Identifier: LGPL-2.1-or-later
"""Dialogs and panels for the Named Regions workspace (Master Plan 5.4, 12.10).

The interaction half of `commands_regions.py`. Everything here is rendering and
picking: which region, which faces, which revision, and -- for the destructive
operations -- whether the user has actually seen what they are about to lose.
No naming, no classification, no confidence arithmetic. 3.5 forbids a second
implementation of FoamCAD logic in the GUI, and a naming panel is the most
tempting place in the product to start one, because "just guess the role from
the normal" is exactly the sort of thing that looks local and is not.

Three obligations shape this file, and they are worth stating because none of
them is obvious from the widget code:

**12.16 gates publication on unresolved review.** A region left
`pending_review` or `invalidated` raises `SEMANTIC.UNRESOLVED_REVIEW` at
BLOCKING severity, and the user finds out at publish time -- long after the
command that caused it. So every dialog that can leave a region unresolved says
so before it runs, and `report_review_state` says so again afterwards, naming
the regions.

**12.11 makes suggestion advisory.** `SEM.SUGGEST_NAMES` returns confidence and
a reason, and the suggestions panel shows both, on every row, in words. Accept
boxes start unchecked and the accepted name is editable: 3.10's failure mode is
an advisory output presented as a settled fact, and a pre-ticked box is that
fact in checkbox form.

**A merge deletes.** It is made in the Regions list (A6-09): the regions are
Ctrl-selected in view, the right-clicked one survives, the merge is one undo
step, and a merge that retires a published export name says so as it lands.

Qt is imported lazily and defensively throughout, as in `panel.py`: these
modules must be importable in a GUI-less session, and a Qt failure must never
take the workbench down.
"""

from __future__ import annotations

import FoamApp
import FoamGui
try:  # status-bar feedback for refusals (TI-B-011)
    from .family_async import call
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]
    from statusbar import user_error  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
try:  # BUG-2459: a role code as drawn
    from .result_text import role_text
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from result_text import role_text  # type: ignore[no-redef]


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def _commands():
    """The sibling command module, however this package got imported.

    `discover_family_commands` imports us as `Gui.commands_regions` when the
    package is importable and as a bare top-level module when it is not, and
    the relative import only works in the first case.
    """
    try:
        from . import commands  # noqa: PLC0415
    except ImportError:  # pragma: no cover - depends on FoamCAD's sys.path
        import commands  # type: ignore[no-redef]  # noqa: PLC0415
    return commands


def _main_window():
    return FoamGui.getMainWindow()


def _exec(dialog):  # pragma: no cover - requires a GUI session
    """Run a modal; 0, as cancelled, when the document went meanwhile (BUG-5047). `exec_` is the Qt5-era spelling,
    `exec` the Qt6 one.

    FoamCAD's `PySide` shim has been both over the versions FoamCAD supports,
    and a dialog that fails to open on one of them takes a destructive-
    operation confirmation with it -- so this tries the current spelling first
    rather than assuming either.
    """
    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument
    runner = getattr(dialog, "exec", None) or getattr(dialog, "exec_")
    answer = runner()
    return 0 if answer and document_left(before) else answer


def _ask_choice(title, prompt, labels, current=0):  # pragma: no cover - GUI
    """Pick one of *labels* in a small modal. Returns its index, or None if cancelled.

    A combo box in a QDialog with object names a check can find and drive.
    """
    _, QtGui = _qt()
    dialog = QtGui.QDialog(_main_window())
    dialog.setWindowTitle(title)
    dialog.setObjectName("FoamCADRegionChoice")
    layout = QtGui.QVBoxLayout(dialog)
    label = QtGui.QLabel(prompt, dialog)
    label.setWordWrap(True)
    layout.addWidget(label)
    combo = QtGui.QComboBox(dialog)
    combo.setObjectName("FoamCADRegionChoiceCombo")
    combo.addItems(list(labels))
    combo.setCurrentIndex(max(0, min(int(current), len(labels) - 1)))
    layout.addWidget(combo)
    buttons = QtGui.QDialogButtonBox(
        QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel, dialog
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if _exec(dialog) != QtGui.QDialog.Accepted:
        return None
    return combo.currentIndex()


def _ask_text(title, prompt, default=""):  # pragma: no cover - GUI
    """One line of text in a small modal. Returns the string, or None if cancelled."""
    _, QtGui = _qt()
    dialog = QtGui.QDialog(_main_window())
    dialog.setWindowTitle(title)
    dialog.setObjectName("FoamCADRegionText")
    layout = QtGui.QVBoxLayout(dialog)
    label = QtGui.QLabel(prompt, dialog)
    label.setWordWrap(True)
    layout.addWidget(label)
    edit = QtGui.QLineEdit(dialog)
    edit.setObjectName("FoamCADRegionTextEdit")
    edit.setText(str(default))
    layout.addWidget(edit)
    buttons = QtGui.QDialogButtonBox(
        QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel, dialog
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if _exec(dialog) != QtGui.QDialog.Accepted:
        return None
    return str(edit.text())


# ======================================================================
# Read models
# ======================================================================
#
# Every list a dialog offers comes from the Facade, never from the region
# table directly. `named_regions()` is the same read model the Named Regions
# panel renders, so the two cannot disagree about what a region is (3.5).


def region_rows(kind=None, published_only=False):
    """`Facade.named_regions()`, optionally narrowed to one region kind.

    Returns [] when there is no document rather than raising: a dialog opened
    with nothing loaded should say "no regions", not traceback.
    """
    document = FoamApp.ActiveDocument
    if document is None:
        return []
    rows = _commands().session(document).named_regions()
    if kind is not None:
        rows = [row for row in rows if row["kind"] == kind]
    if published_only:
        rows = [row for row in rows if row["published"]]
    return rows


#: Review states 12.16 blocks publication on. Named once so the dialogs, the
#: post-run report, and the merge confirmation cannot drift apart on which
#: states are the blocking ones.
BLOCKING_REVIEW_STATES = ("pending_review", "invalidated")


def describe_region(row):
    """One line identifying a region in a picker.

    Review state and member count are in the label rather than a detail pane
    because a picker is where the wrong region gets chosen, and "0 members" or
    "pending_review" is exactly the thing that would have stopped it.
    """
    marks = []
    if row["critical"]:
        marks.append(tr("critical"))
    if row["locked"]:
        marks.append(tr("locked"))
    if row["published"]:
        marks.append(tr("published"))
    suffix = ("  [%s]" % ", ".join(marks)) if marks else ""
    return tr("%s  (%s, %s, %d member(s), %s)%s") % (
        row["display_name"],
        row["export_name"],
        role_text(row["role"]),
        row["member_count"],
        row["review_state"],
        suffix,
    )


# ======================================================================
# Pickers
# ======================================================================


def pick_region(title, prompt, rows=None, kind=None):  # pragma: no cover - GUI
    """Choose one region. Returns its sem_id, or None if cancelled.

    Addressed by sem_id, never by display name: 12.2 makes the ID the identity
    and the name a label, and a picker keyed on the label would send a command
    to a different region the moment two regions shared a name.
    """
    rows = region_rows(kind=kind) if rows is None else rows
    if not rows:
        user_error(
            tr("[FoamCAD] %s: there are no named regions to choose from\n") % title
        )
        return None
    labels = [describe_region(row) for row in rows]
    index = _ask_choice(title, prompt, labels)
    if index is None:
        return None
    return rows[index]["sem_id"]


# ======================================================================
# The interface-pair picker (12.6)
# ======================================================================
#
# `SEM.BULK_RENAME`'s `interface_pairs` operation takes
# `pairs=[{region_a, region_b, side_a, side_b}, ...]`, and this dock offered no
# way to build one, so the operation was filtered out of Bulk Rename with the
# reason stated. This is the picker that closes it.
#
# 12.6 is the whole design brief and it is short: "an interface must be an
# explicit object, not merely two similarly named faces", with Side A and Side
# B as separate fields carrying separate parent volumes. Two consequences run
# through everything below. The sides are *two*, so a region cannot be both --
# side B is picked from a list that excludes side A, the same rule Create
# Interface already applies. And the sides are *not interchangeable*, so each
# carries its own role word, and giving both the same word describes no
# interface at all.
#
# What this file does NOT do is decide whether a pairing is legitimate. The
# assembled list goes to `SEM.BULK_RENAME` as a 15.2 dry run first, and what
# comes back -- the proposed names, and every pair the engine refused with its
# reason -- is what the confirmation shows. 3.5: the rule about what an
# interface is lives in `semantic/bulk.generate_interface_names`, where the CLI
# and FoamAgent meet it too, and a copy here would be free to disagree with it.

INTERFACE_PAIR_PREAMBLE = (
    "An interface is an explicit object with two distinct sides (12.6), not "
    "two similarly named faces. Pick the two surface regions, then give each "
    "side its role word -- 'rotor' and 'stator' produce interface_rotor_to_"
    "stator on side A and interface_stator_to_rotor on side B.\n\n"
    "The sides are not interchangeable and a region cannot be its own "
    "partner: side B is chosen from the regions that are not side A, and the "
    "two role words must differ. This rewrites EXPORT names, which is the name "
    "downstream tools consume (12.3)."
)


def describe_interface_pair(pair, by_id=None):
    """One assembled pair, in words. Pure text -- unit-testable.

    Named by role word *and* by region, in the order the sides were given.
    A list showing only 'rotor -> stator' hides the thing that actually goes
    wrong here, which is the right words attached to the wrong two regions.
    """
    by_id = by_id or {}

    def _name(sem_id):
        row = by_id.get(sem_id)
        return row["display_name"] if row else str(sem_id)

    return tr("%s (side A: %s)  <->  %s (side B: %s)") % (
        _name(pair["region_a"]),
        pair["side_a"],
        _name(pair["region_b"]),
        pair["side_b"],
    )


def pick_interface_pair(rows):  # pragma: no cover - requires a GUI session
    """Build one `{region_a, region_b, side_a, side_b}`, or None if cancelled.

    Side B is picked from `rows` minus side A. That is interaction, not a rule
    the GUI is deciding: a self-pair is refused by
    `semantic/bulk.generate_interface_names` for every caller, and this only
    keeps a user from spending four dialogs on an answer that is already known
    to be no.

    The role words are seeded from each region's export name and are editable.
    A seed is not a proposal -- what the names become is the template's
    business (12.12) and is shown by the dry run before anything applies.
    """

    id_a = pick_region(
        tr("Interface pairs -- side A"),
        tr("Side A. Its name becomes interface_<A>_to_<B> (12.6):"),
        rows=rows,
    )
    if id_a is None:
        return None
    remaining = [row for row in rows if row["sem_id"] != id_a]
    if not remaining:
        user_error(
            tr("[FoamCAD] Interface pairs: side B must be a different region, and "
            "this document has only one named surface region\n")
        )
        return None
    id_b = pick_region(
        tr("Interface pairs -- side B"),
        tr("Side B. It must be a different region: 12.6's two sides are two "
        "regions with two parent volumes, so a region cannot be its own "
        "interface partner."),
        rows=remaining,
    )
    if id_b is None:
        return None

    by_id = {row["sem_id"]: row for row in rows}
    sides = {}
    for key, sem_id, which in (
        ("side_a", id_a, "A"),
        ("side_b", id_b, "B"),
    ):
        word = _ask_text(
            tr("Interface pairs -- role word for side %s") % (which,),
            tr("Role word for side %s (%s). The two sides must differ -- one word "
            "used for both describes no interface (12.6):")
            % (which, by_id[sem_id]["display_name"]),
            by_id[sem_id]["export_name"],
        )
        if word is None:
            return None
        sides[key] = str(word).strip()

    return {
        "region_a": id_a,
        "region_b": id_b,
        "side_a": sides["side_a"],
        "side_b": sides["side_b"],
    }


def pick_interface_pairs(rows=None):  # pragma: no cover - requires a GUI session
    """Assemble the `pairs=` list `interface_pairs` takes. May be empty.

    A dialog around a growing list rather than one modal per pair, because a
    rotor/stator model has one pair and a stacked heat exchanger has nine, and
    a user who has entered eight should be able to see them before committing
    the ninth. Nothing is validated here; OK returns what was assembled and the
    caller previews it.
    """
    QtCore, QtGui = _qt()
    rows = region_rows(kind="surfreg") if rows is None else rows
    if len(rows) < 2:
        user_error(
            tr("[FoamCAD] Interface pairs: an interface pairs two named surface "
            "regions (%d in this document)\n") % (len(rows),)
        )
        return []

    by_id = {row["sem_id"]: row for row in rows}
    pairs = []

    dialog = QtGui.QDialog(_main_window())
    dialog.setWindowTitle(tr("Interface pairs (12.6)"))
    layout = QtGui.QVBoxLayout(dialog)
    preamble = QtGui.QLabel(tr(INTERFACE_PAIR_PREAMBLE), dialog)
    preamble.setWordWrap(True)
    layout.addWidget(preamble)

    listing = QtGui.QListWidget(dialog)
    layout.addWidget(listing)

    buttons = QtGui.QDialogButtonBox(
        QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel, dialog
    )
    ok = buttons.button(QtGui.QDialogButtonBox.Ok)
    ok.setText(tr("Preview the names"))
    # Nothing to preview until a pair exists. An OK that produced an empty
    # batch would run a command that renames nothing and report success.
    ok.setEnabled(False)

    def _add():
        pair = pick_interface_pair(rows)
        if pair is None:
            return
        pairs.append(pair)
        item = QtGui.QListWidgetItem(describe_interface_pair(pair, by_id), listing)
        item.setData(QtCore.Qt.UserRole, len(pairs) - 1)
        ok.setEnabled(True)

    def _remove():
        row = listing.currentRow()
        if row < 0:
            return
        pairs.pop(row)
        listing.takeItem(row)
        ok.setEnabled(bool(pairs))

    controls = QtGui.QHBoxLayout()
    for label, slot in (("Add a pair...", _add), ("Remove selected", _remove)):
        button = QtGui.QPushButton(tr(label), dialog)
        button.clicked.connect(slot)
        controls.addWidget(button)
    layout.addLayout(controls)

    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    if _exec(dialog) != QtGui.QDialog.Accepted:
        return []
    return list(pairs)


def interface_plan_summary(payload, warnings=()):
    """Render the `interface_pairs` plan a dry run produced. Pure text.

    Split out from the dialog so the wording is under test, like
    `merge_summary`. It reports the engine's proposals verbatim and its
    refusals verbatim; it forms no opinion of its own about either.
    """
    plans = (payload or {}).get("plans") or []
    plan = plans[0] if plans else {}
    refusals = list(plan.get("warnings", ())) + [
        text for text in warnings if text not in plan.get("warnings", ())
    ]
    changed = [p for p in plan.get("proposals", ()) if p.get("status") == "changed"]

    lines = [
        tr("%d name(s) would change; %d pair statement(s) refused.")
        % (len(changed), len(refusals)),
        "",
    ]
    for proposal in changed:
        lines.append(
            "  %s  %s -> %s   (%s)"
            % (
                proposal.get("key", "?"),
                proposal.get("field", "?"),
                proposal.get("to", "?"),
                proposal.get("reason", ""),
            )
        )
    if refusals:
        # 12.6's refusals, in the engine's own words. A pair the engine will
        # not name is not a warning to scroll past: nothing about it is
        # applied, so a user who reads "3 renamed" and stops has an interface
        # they believe exists and does not.
        lines += ["", tr("REFUSED -- these pair statements name nothing (12.6):")]
        lines += ["  - %s" % text for text in refusals]
    return "\n".join(lines)


def confirm_interface_pairs(payload, warnings=()):  # pragma: no cover - GUI
    """Show the dry run and require a Yes. Refuses outright on any refusal.

    Strict on purpose. `generate_interface_names` skips a pair it cannot name
    and carries on, which is right for a batch engine -- but applying the good
    half of a set of interface statements leaves the model with interfaces the
    user believes are paired and are not, and 12.16 reports that at
    publication, hours later. So a batch containing a refusal is sent back to
    be fixed rather than partly applied.
    """
    _, QtGui = _qt()
    plans = (payload or {}).get("plans") or []
    plan = plans[0] if plans else {}
    detail = interface_plan_summary(payload, warnings)
    refusals = list(plan.get("warnings", ())) or list(warnings)
    changed = [p for p in plan.get("proposals", ()) if p.get("status") == "changed"]

    if refusals or not changed:
        box = QtGui.QMessageBox(_main_window())
        box.setWindowTitle(tr("Interface pairs -- nothing applied"))
        box.setIcon(QtGui.QMessageBox.Warning)
        box.setText(
            tr("Nothing was applied: %d pair statement(s) name nothing (12.6). "
            "Fix them and preview again.") % (len(refusals),)
            if refusals
            else tr("Nothing was applied: this batch would rename nothing.")
        )
        box.setInformativeText(detail)
        box.setStandardButtons(QtGui.QMessageBox.Ok)
        _exec(box)
        return False

    return confirm(
        tr("Interface pairs -- this rewrites export names"),
        tr("Apply %d generated name(s)? Export names are what downstream "
        "tools consume (12.3).") % (len(changed),),
        detail,
    )


def revision_rows():
    """The session's revisions, newest first, from the operation journal.

    The journal is the public record of what this session did (21.1), and it is
    the only honest answer to "which revision do you want to remap from": it
    names the command that produced each one, so a user can pick "before the
    pocket" rather than decoding an opaque ID.
    """
    document = FoamApp.ActiveDocument
    if document is None:
        return []
    facade = _commands().session(document)
    seen = {}
    for entry in facade.journal:
        seen[str(entry.revision)] = entry.command_id
    rows = [
        {"revision": revision, "command_id": command_id}
        for revision, command_id in seen.items()
    ]
    rows.reverse()
    return rows


def confirm(title, question, detail=""):  # pragma: no cover - GUI session
    """A Yes/No modal that defaults to No."""
    _, QtGui = _qt()
    box = QtGui.QMessageBox(_main_window())
    box.setWindowTitle(title)
    box.setIcon(QtGui.QMessageBox.Warning)
    box.setText(question)
    if detail:
        box.setInformativeText(detail)
    box.setStandardButtons(QtGui.QMessageBox.Yes | QtGui.QMessageBox.No)
    box.setDefaultButton(QtGui.QMessageBox.No)
    return _exec(box) == QtGui.QMessageBox.Yes


# ======================================================================
# Destructive-operation confirmations
# ======================================================================


def merge_summary(into_row, source_rows):
    """What a merge will destroy, in words. Pure text -- unit-testable.

    Split out from the dialog so the wording is under test. The thing this
    protects against is specific and has happened: a merge that quietly
    discarded a child's membership. The handler no longer does that, but the
    operation still *deletes* regions by design (matrix artifact
    `modifies;deletes`), and a user who did not read which ones is one click
    from losing an export name that something downstream refers to.
    """
    lines = [
        "Merging into %r (%s, %s)."
        % (into_row["display_name"], into_row["export_name"], into_row["role"]),
        "",
        "These %d region(s) will be DELETED. Their faces move into %r; their "
        "semantic IDs are retired and their export names cease to exist:"
        % (len(source_rows), into_row["display_name"]),
    ]
    published = []
    for row in source_rows:
        flags = []
        if row["published"]:
            flags.append("PUBLISHED")
            published.append(row["display_name"])
        if row["critical"]:
            flags.append("critical")
        if row["locked"]:
            flags.append("locked")
        lines.append(
            "  - %s  export %r  %d face(s)%s"
            % (
                row["display_name"],
                row["export_name"],
                row["member_count"],
                ("  [%s]" % ", ".join(flags)) if flags else "",
            )
        )
    if published:
        # 12.3's warning, applied to the case where the name does not merely
        # change but disappears. A downstream mesh mapping or solver case
        # keyed on one of these names refers to nothing after this.
        lines += [
            "",
            "%d of them are published: anything downstream consuming %s "
            "refers to a name that will no longer exist (12.3)."
            % (len(published), ", ".join(repr(name) for name in published)),
        ]
    lines += [
        "",
        "This cannot be undone by merging back: the retired IDs are not "
        "reissued (12.2). Split the faces out again and they get new IDs.",
    ]
    return "\n".join(lines)


REMAP_PREAMBLE = (
    "Reconciliation re-runs 12.13's mapping ladder against the current "
    "geometry and applies 12.15's acceptance policy.\n\n"
    "It is conservative by policy and there is no override: high-confidence, "
    "unique, invariant-valid mappings are accepted; everything else is sent "
    "to review or invalidated. 12.16 then BLOCKS publication until a human "
    "resolves each one -- the operation can therefore leave the model "
    "unpublishable, which is the intended behaviour and not a failure.\n\n"
    "The safety objective is zero incorrect automatic remaps (12.15, 20.5), "
    "not maximum automation."
)


def remap_headline(payload):
    """One line of counts from a `reconciliation_report`.

    `ReconciliationReport.summary()` is a dict of counts, not a sentence -- so
    it is rendered here rather than displayed as-is. The distinction is not
    cosmetic: this string is the text of the modal, and putting a raw dict in
    front of a user is how a report stops being read.
    """
    counts = payload.get("summary") or {}
    if not isinstance(counts, dict):  # pragma: no cover - defensive
        return str(counts)
    return "%d accepted automatically, %d sent to review, %d invalidated" % (
        counts.get("accepted", 0),
        counts.get("requires_review", 0),
        counts.get("invalidated", 0),
    )


def remap_summary(payload):
    """Render a `reconciliation_report` artifact. Pure text -- unit-testable."""
    outcomes = payload.get("outcomes", [])
    buckets = {}
    for outcome in outcomes:
        buckets.setdefault(outcome["outcome"], []).append(outcome)

    lines = [
        "%s -> %s"
        % (payload.get("from_revision", "?"), payload.get("to_revision", "?")),
        remap_headline(payload),
        "",
    ]
    for name, heading in (
        ("accepted_automatic", "Accepted automatically"),
        ("requires_review", "Sent to review -- 12.16 BLOCKS publication"),
        ("invalidated", "Invalidated -- could not be mapped at all"),
    ):
        rows = buckets.get(name, [])
        lines.append("%s: %d" % (heading, len(rows)))
        for row in rows:
            lines.append(
                "  - %s  %d -> %d member(s)%s%s"
                % (
                    row["display_name"],
                    row["members_before"],
                    row["members_after"],
                    "  split" if row.get("split") else "",
                    "  merged" if row.get("merged") else "",
                )
            )
    if payload.get("blocks_publication"):
        lines += [
            "",
            "Publication is blocked until every region above is resolved. "
            "Open the Review Queue, or the Named Regions panel, and accept or "
            "reject each mapping (SEM.REVIEW.RESOLVE, 12.15).",
        ]
    return "\n".join(lines)


# ======================================================================
# Review-state reporting
# ======================================================================


def unresolved_rows():
    """Regions 12.16 would currently block publication on."""
    return [
        row
        for row in region_rows()
        if row["published"] and row["review_state"] in BLOCKING_REVIEW_STATES
    ]


def report_review_state(operation_id):
    """After a mutation, say what is now unresolved (12.16).

    Console rather than a dialog: this runs after every semantic mutation in
    the family, and a modal on each would train the user to dismiss modals.
    Remap's outcome goes to the issue list (A6-09), which stays open.
    """
    rows = unresolved_rows()
    if not rows:
        return rows
    FoamApp.Console.PrintWarning(
        "[FoamCAD] %s: %d published region(s) now block publication on an "
        "unresolved review (SEMANTIC.UNRESOLVED_REVIEW, 12.16)\n"
        % (operation_id, len(rows))
    )
    for row in rows:
        FoamApp.Console.PrintWarning(
            "[FoamCAD]   %s (%s) -- %s\n"
            % (row["display_name"], role_text(row["role"]), row["review_state"])
        )
    return rows


# ======================================================================
# The name-suggestion review panel (12.11)
# ======================================================================

#: 12.11: "Automatic naming is advisory. The UI must show the reason and
#: confidence." Both are columns, not a tooltip. `Accept` is last because it is
#: the column the user should reach only after reading the four before it.
_SUGGESTION_COLUMNS = (
    "Face",
    "Suggested name",
    "Export name",
    "Role",
    "Confidence",
    "Band",
    "Why",
    "Accept",
)

_SUGGESTIONS = [None]  # the singleton dock, kept alive against Python GC

_ADVISORY_NOTICE = (
    "Advisory only (12.11). Nothing below has been applied and nothing will "
    "be applied unless you tick it. A suggestion is a guess with a confidence "
    "attached, not a decision -- accepting one creates a region through "
    "SEM.SURFACE.CREATE, and that region lands unreviewed."
)


def _bind_to_document(dock, name):  # pragma: no cover - requires a GUI session
    """D-B034-10: an advisory dock belongs to the document it was made for. Dismiss deletes it, and it closes
    when another document comes to the front or its document closes."""
    QtCore, _ = _qt()
    doc = FoamApp.ActiveDocument
    dock._foamcad_doc = doc.Name if doc is not None else ""
    dock.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)

    def follow(open_dock):
        active = FoamApp.ActiveDocument
        if active is None or active.Name != getattr(open_dock, "_foamcad_doc", ""):
            open_dock.close()

    try:
        from .panel import follow_document  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from panel import follow_document  # type: ignore[no-redef]  # noqa: PLC0415
    follow_document(name, follow)


def show_suggestions_panel(payload):  # pragma: no cover - requires a GUI session
    """Render a `name_suggestions` artifact for review.

    The panel applies nothing on its own. Each accepted row goes out through
    `SEM.SURFACE.CREATE` -- the committed command -- with the name the user
    left in the editable cell. 12.11 has no "apply" parameter on
    SEM.SUGGEST_NAMES precisely so that a UI cannot turn a suggestion into a
    rename behind a confirmation dialog, and routing acceptance through the
    creation command instead of some private path is what keeps that true here.
    """
    QtCore, QtGui = _qt()

    window = _main_window()
    existing = (
        window.findChild(QtGui.QDockWidget, "FoamCADNameSuggestions")
        if window is not None
        else None
    )
    if existing is not None:
        existing.close()
        existing.deleteLater()

    dock = QtGui.QDockWidget(tr("FoamCAD Name Suggestions (advisory)"), window)
    dock.setObjectName("FoamCADNameSuggestions")
    body = QtGui.QWidget(dock)
    layout = QtGui.QVBoxLayout(body)

    notice = QtGui.QLabel(tr(_ADVISORY_NOTICE), body)
    notice.setWordWrap(True)
    layout.addWidget(notice)

    suggestions = list(payload.get("suggestions", []))
    table = QtGui.QTableWidget(len(suggestions), len(_SUGGESTION_COLUMNS), body)
    table.setHorizontalHeaderLabels([tr(c) for c in _SUGGESTION_COLUMNS])
    table.verticalHeader().setVisible(False)
    for index, suggestion in enumerate(suggestions):
        values = (
            suggestion["entity"],
            suggestion["display_name"],
            suggestion["export_name"],
            role_text(suggestion["role"]),
            "%.0f%%" % (100.0 * float(suggestion["confidence"])),
            suggestion["confidence_category"],
            "%s (%s)" % (suggestion["reason"], suggestion["source"]),
        )
        for column, value in enumerate(values):
            item = QtGui.QTableWidgetItem(str(value))
            if column != 1:
                # Only the proposed name is editable. Everything else is what
                # the advisor reported, and a UI that let the user retype the
                # confidence would be manufacturing evidence.
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
            if column == 0:
                item.setData(QtCore.Qt.UserRole, suggestion)
            table.setItem(index, column, item)
        accept = QtGui.QTableWidgetItem("")
        accept.setFlags(
            (accept.flags() | QtCore.Qt.ItemIsUserCheckable) & ~QtCore.Qt.ItemIsEditable
        )
        accept.setCheckState(QtCore.Qt.Unchecked)  # 12.11: never pre-accepted
        table.setItem(index, len(_SUGGESTION_COLUMNS) - 1, accept)
    table.resizeColumnsToContents()
    cap_long_columns(table, (_SUGGESTION_COLUMNS.index("Why"),))
    layout.addWidget(table)

    status = QtGui.QLabel(
        tr("%d suggestion(s) over %d face(s) evaluated on %s. None applied.")
        % (
            payload.get("count", len(suggestions)),
            payload.get("evaluated", 0),
            payload.get("target", "?") or "?",
        ),
        body,
    )
    status.setWordWrap(True)
    layout.addWidget(status)

    buttons = QtGui.QHBoxLayout()
    for label, slot in (
        ("Accept ticked as new regions...", lambda: _accept_suggestions(dock)),
        ("Dismiss", lambda: dock.close()),
    ):
        button = QtGui.QPushButton(tr(label), body)
        button.clicked.connect(slot)
        buttons.addWidget(button)
    layout.addLayout(buttons)

    dock.setWidget(body)
    dock._foamcad_table = table
    dock._foamcad_status = status
    dock._foamcad_target = payload.get("target") or ""
    if window is not None:
        from .dock_style import add_right_dock  # noqa: PLC0415

        add_right_dock(window, dock)
    _bind_to_document(dock, "FoamCADNameSuggestions")
    _SUGGESTIONS[0] = dock
    return dock


#: D-B034-3: the widest a free-text column opens at, in px; its full text is the cell's tooltip.
LONG_COLUMN_WIDTH = 160


def cap_long_columns(table, columns, width=LONG_COLUMN_WIDTH):  # pragma: no cover - requires a GUI session
    """D-B034-3: a reason column sized to its text pushed the Accept/Create tick column off the right of the
    dock; it opens at *width* at most (still resizable) and each cell keeps its whole text as a tooltip."""
    for column in columns:
        if table.columnWidth(column) > width:
            table.setColumnWidth(column, width)
        for row in range(table.rowCount()):
            item = table.item(row, column)
            if item is not None:
                item.setToolTip(item.text())


def qualified_member(entity, target) -> str:
    """'Box.Face3' for the advisor's bare 'Face3' on *target*; an already qualified reference unchanged.

    SEM.SUGGEST_NAMES and SEM.AUTO_GROUP report faces as 'FaceN' of their target, while a region member
    must name its object: a bare 'Face3' is read as an object called Face3 and refused (BUG-1901)."""
    entity = str(entity)
    return entity if "." in entity or not target else "%s.%s" % (target, entity)


def suggestion_entries(todo, target="") -> list:
    """A6-32: SEM.SURFACE.CREATE.BATCH entries for the ticked suggestions, (name, suggestion) pairs.

    The provenance travels with each region: a region created from a 0.45-confidence guess and one a
    user typed by hand are not the same claim, and only the description survives to say which.
    """
    return [{"name": name, "role": suggestion["role"], "members": [qualified_member(suggestion["entity"], target)],
             "description": "accepted from an advisory suggestion (%s, confidence %.2f, %s)"
             % (suggestion["source"], float(suggestion["confidence"]), suggestion["reason"])}
            for name, suggestion in todo]


def _accept_suggestions(dock):  # pragma: no cover - requires a GUI session
    """Create a region per ticked row as ONE SEM.SURFACE.CREATE.BATCH: one journal entry, one undo step
    (A6-32). The batch is all-or-nothing, so a refused entry creates nothing and the refusal names it."""
    QtCore, QtGui = _qt()
    table = dock._foamcad_table
    invoke = _commands().invoke

    # Collected up front: the table must not be read again after the command is submitted.
    boxes, todo = [], []
    for index in range(table.rowCount()):
        box = table.item(index, len(_SUGGESTION_COLUMNS) - 1)
        if box is None or box.checkState() != QtCore.Qt.Checked:
            continue
        suggestion = table.item(index, 0).data(QtCore.Qt.UserRole)
        name = table.item(index, 1).text().strip()
        if not name:
            user_error(
                tr("[FoamCAD] row %d has no name; skipped\n") % (index + 1,)
            )
            continue
        boxes.append(box)
        todo.append((name, suggestion))
    if not todo:
        return _summarize_accepted(dock, 0)

    def done(result):
        if result is None or not (result.succeeded or result.needs_review):
            reason = kernel_words(getattr(result, "message", "")) or getattr(result, "status", "") or tr("no result")
            dock._foamcad_status.setText(tr("Nothing created: %s") % reason)
            return
        for box in boxes:
            box.setCheckState(QtCore.Qt.Unchecked)
            box.setFlags(box.flags() & ~QtCore.Qt.ItemIsUserCheckable)
            box.setText(tr("created"))
        _summarize_accepted(dock, len(boxes))

    return call(invoke, "SEM.SURFACE.CREATE.BATCH", done,
                regions=suggestion_entries(todo, getattr(dock, "_foamcad_target", "")))


#: A6-32: Suggest Groups shows its candidates the way Suggest Names does; only the name is editable.
_GROUP_COLUMNS = ("Region name", "Faces", "Signal", "Confidence", "Band", "Why", "Create")

_GROUP_SUGGESTIONS = [None]  # the singleton dock, kept alive against Python GC


def group_default_name(group, index) -> str:
    """The editable starting name for a proposed group: its signal and row number ('coplanar 2')."""
    return "%s %d" % (str(group.get("signal") or "group").replace("_", " "), index + 1)


def group_entries(todo, target="") -> list:
    """A6-32: SEM.SURFACE.CREATE.BATCH entries for the ticked groups, (name, group) pairs.

    One region per group with all its faces; the role stays the creation default (wall) and the
    description keeps the provenance, as accepted names do."""
    return [{"name": name, "members": [qualified_member(member, target) for member in group["members"]],
             "description": "accepted from a suggested group (%s, confidence %.2f, %s)"
             % (group["signal"], float(group["confidence"]), group["reason"])}
            for name, group in todo]


def show_group_suggestions_panel(payload):  # pragma: no cover - requires a GUI session
    """Render a `group_candidates` artifact with a Create tick per group (A6-32).

    Nothing is created until the user ticks a group and presses Create; the ticked groups then go out
    as ONE SEM.SURFACE.CREATE.BATCH (one undo step), the committed creation command, and land
    unreviewed. Selecting a row selects that group's faces in the 3D view."""
    QtCore, QtGui = _qt()

    window = _main_window()
    existing = window.findChild(QtGui.QDockWidget, "FoamCADGroupSuggestions") if window is not None else None
    if existing is not None:
        existing.close()
        existing.deleteLater()

    dock = QtGui.QDockWidget(tr("FoamCAD Suggested Groups (advisory)"), window)
    dock.setObjectName("FoamCADGroupSuggestions")
    body = QtGui.QWidget(dock)
    layout = QtGui.QVBoxLayout(body)
    notice = QtGui.QLabel(tr(_ADVISORY_NOTICE).replace(tr("unless you tick it"),
                                                   tr("unless you tick it and press Create")),
                          body)
    notice.setWordWrap(True)
    layout.addWidget(notice)

    groups = list(payload.get("groups", []))
    target = payload.get("target") or ""
    table = QtGui.QTableWidget(len(groups), len(_GROUP_COLUMNS), body)
    table.setHorizontalHeaderLabels([tr(c) for c in _GROUP_COLUMNS])
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
    for index, group in enumerate(groups):
        values = (group_default_name(group, index), ", ".join(group["members"]), group["signal"],
                  "%.0f%%" % (100.0 * float(group["confidence"])), group["confidence_category"], group["reason"])
        for column, value in enumerate(values):
            item = QtGui.QTableWidgetItem(str(value))
            if column != 0:
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
            else:
                item.setData(QtCore.Qt.UserRole, group)
            table.setItem(index, column, item)
        create = QtGui.QTableWidgetItem("")
        create.setFlags((create.flags() | QtCore.Qt.ItemIsUserCheckable) & ~QtCore.Qt.ItemIsEditable)
        create.setCheckState(QtCore.Qt.Unchecked)  # 12.11: never pre-accepted
        table.setItem(index, len(_GROUP_COLUMNS) - 1, create)
    table.resizeColumnsToContents()
    cap_long_columns(table, (_GROUP_COLUMNS.index("Faces"), _GROUP_COLUMNS.index("Why")))
    layout.addWidget(table)

    def show_row(row, *_rest):
        item = table.item(row, 0) if row >= 0 else None
        doc = FoamApp.ActiveDocument
        if item is None or doc is None or not target:
            return
        FoamGui.Selection.clearSelection()
        for member in item.data(QtCore.Qt.UserRole)["members"]:
            FoamGui.Selection.addSelection(doc.Name, target, str(member))

    table.currentCellChanged.connect(show_row)

    status = QtGui.QLabel(tr("%d group(s) proposed over %d face(s) of %s. None applied.")
                          % (payload.get("count", len(groups)), payload.get("evaluated", 0), target or "?"), body)
    status.setWordWrap(True)
    layout.addWidget(status)

    buttons = QtGui.QHBoxLayout()
    for label, slot in (("Create ticked as new regions", lambda: _accept_groups(dock)),
                        ("Dismiss", lambda: dock.close())):
        button = QtGui.QPushButton(tr(label), body)
        button.clicked.connect(slot)
        buttons.addWidget(button)
    layout.addLayout(buttons)

    dock.setWidget(body)
    dock._foamcad_table = table
    dock._foamcad_status = status
    dock._foamcad_target = target
    if window is not None:
        from .dock_style import add_right_dock  # noqa: PLC0415

        add_right_dock(window, dock)
    _bind_to_document(dock, "FoamCADGroupSuggestions")
    _GROUP_SUGGESTIONS[0] = dock
    return dock


def _accept_groups(dock):  # pragma: no cover - requires a GUI session
    """Create one region per ticked group as ONE SEM.SURFACE.CREATE.BATCH (all or nothing, one undo step)."""
    QtCore, _ = _qt()
    table = dock._foamcad_table
    invoke = _commands().invoke
    boxes, todo = [], []
    for index in range(table.rowCount()):
        box = table.item(index, len(_GROUP_COLUMNS) - 1)
        if box is None or box.checkState() != QtCore.Qt.Checked:
            continue
        name = table.item(index, 0).text().strip()
        if not name:
            user_error(tr("[FoamCAD] group row %d has no name; skipped\n") % (index + 1,))
            continue
        boxes.append(box)
        todo.append((name, table.item(index, 0).data(QtCore.Qt.UserRole)))
    if not todo:
        return _summarize_accepted(dock, 0)

    def done(result):
        if result is None or not (result.succeeded or result.needs_review):
            reason = kernel_words(getattr(result, "message", "")) or getattr(result, "status", "") or tr("no result")
            dock._foamcad_status.setText(tr("Nothing created: %s") % reason)
            return
        for box in boxes:
            box.setCheckState(QtCore.Qt.Unchecked)
            box.setFlags(box.flags() & ~QtCore.Qt.ItemIsUserCheckable)
            box.setText(tr("created"))
        _summarize_accepted(dock, len(boxes))

    return call(invoke, "SEM.SURFACE.CREATE.BATCH", done, regions=group_entries(todo, dock._foamcad_target))


def _summarize_accepted(dock, accepted):  # pragma: no cover - requires a GUI session
    dock._foamcad_status.setText(
        tr("%d suggestion(s) accepted and created as regions. They are UNREVIEWED "
        "-- nothing here reviews them on your behalf (12.15). Review critical "
        "regions in the Named Regions panel before publishing.") % (accepted,)
        if accepted
        else tr("Nothing ticked; nothing applied.")
    )
    if accepted:
        # A tick is an authoring decision, not a review decision. 12.15's
        # ACCEPTED_AUTOMATIC is not reachable from a GUI checkbox, and the
        # migration code refuses to invent review acceptance for the same
        # reason: a reviewed region is a claim that a human checked it.
        FoamApp.Console.PrintWarning(
            "[FoamCAD] %d region(s) created from suggestions are unreviewed; "
            "a suggestion accepted is not a mapping reviewed (12.15)\n"
            % (accepted,)
        )
        report_review_state("SEM.SUGGEST_NAMES")
    return accepted


# ======================================================================
# The selection-rule dialog (12.8)
# ======================================================================


def predicate_template(kind):
    """A starting JSON body for *kind*, from the predicate's own fields.

    Read off the registered dataclass rather than written out here, so the
    dialog cannot offer a parameter the certified predicate does not have --
    or, worse, keep offering one after it was removed. Required fields carry a
    placeholder, never null: `ask_rule` drops nulls (TD-L6-005).
    """
    from foamcad.semantic.rules import predicate_template as template  # noqa: PLC0415

    return template(kind)


def _rules_panel():
    """The sibling rule-builder module (its field editors are reused here)."""
    try:  # pragma: no cover - depends on how FoamCAD put us on sys.path
        from . import panel_rules  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import panel_rules  # type: ignore[no-redef]  # noqa: PLC0415
    return panel_rules


def simple_rule_kinds():
    """Predicate kinds the one-term dialog offers: the registered ones that hold no sub-terms.

    The boolean combinators (`and`, `or`, `not`) need a tree, which is the Rules
    panel's job; offering them here would mean a text box again.
    """
    builder = _rules_panel()
    return tuple(k for k in builder.predicate_kinds() if builder.container_field(k) is None)


def ask_rule(title):  # pragma: no cover - requires a GUI session
    """Build a 12.8 rule dict from a structured form. Returns the dict, or None.

    A predicate drop-down plus one typed editor per parameter (check box, number
    box, vector boxes, enum drop-down), all read off the predicate's own fields by
    `panel_rules`. The GUI parses nothing and evaluates nothing: it collects the
    parameters and hands them to `SEM.RULE.EVALUATE`, the only implementation of
    what a rule means. An optional bound left unticked is omitted (unconstrained).
    """
    QtCore, QtGui = _qt()
    builder = _rules_panel()
    kinds = list(simple_rule_kinds())
    if not kinds:
        user_error(tr("[FoamCAD] %s: no selection predicates are registered\n") % (title,))
        return None

    dialog = QtGui.QDialog(_main_window())
    dialog.setObjectName("FoamCADRuleDialog")
    dialog.setWindowTitle(title)
    outer = QtGui.QVBoxLayout(dialog)
    head = QtGui.QFormLayout()
    kind_box = QtGui.QComboBox(dialog)
    kind_box.setObjectName("FoamCADRuleKind")
    kind_box.addItems(kinds)
    head.addRow(tr("Predicate (12.8):"), kind_box)
    outer.addLayout(head)
    note = QtGui.QLabel("", dialog)
    note.setObjectName("FoamCADRuleNote")
    note.setWordWrap(True)
    outer.addWidget(note)
    host = QtGui.QWidget(dialog)
    form = QtGui.QFormLayout(host)
    outer.addWidget(host)
    outer.addWidget(
        QtGui.QLabel(tr("To combine several terms (and / or / not) use the Rules panel."), dialog)
    )
    buttons = QtGui.QHBoxLayout()
    ok = QtGui.QPushButton(tr("OK"), dialog)
    ok.setObjectName("FoamCADRuleOk")
    ok.setDefault(True)
    cancel = QtGui.QPushButton(tr("Cancel"), dialog)
    cancel.setObjectName("FoamCADRuleCancel")
    buttons.addStretch(1)
    buttons.addWidget(ok)
    buttons.addWidget(cancel)
    outer.addLayout(buttons)
    ok.clicked.connect(dialog.accept)
    cancel.clicked.connect(dialog.reject)

    editors = {}

    def rebuild(*_args):
        while form.count():
            item = form.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        editors.clear()
        kind = str(kind_box.currentText())
        node = builder.new_node(kind)
        note.setText(builder.limitation_note(kind))
        for name, declared, _default in builder.field_specs(kind):
            style = builder.widget_kind(declared)
            widget = builder._editor(host, style, declared, node["params"].get(name))
            if widget is None:
                continue
            widget.setObjectName("FoamCADRuleParam_%s" % name)
            for child in widget.findChildren(QtGui.QWidget):
                if not child.objectName():
                    child.setObjectName("FoamCADRuleParam_%s_part" % name)
            form.addRow(name if style != "unknown" else tr("%s (%s, as text)") % (name, declared), widget)
            editors[name] = (style, widget)

    kind_box.currentIndexChanged.connect(rebuild)
    rebuild()
    if not _exec(dialog):
        return None
    kind = str(kind_box.currentText())
    node = builder.new_node(kind)
    for name, (style, widget) in editors.items():
        node["params"][name] = builder._editor_value(style, widget)
    predicate = builder.node_to_dict(node)
    return {"predicate": predicate, "entity_kind": "face", "name": kind}


def rule_summary(payload):
    """Render a `rule_match` artifact. Pure text -- unit-testable."""
    lines = [
        payload.get("description", ""),
        "",
        "%d of %d entity(ies) on %s match."
        % (
            payload.get("count", 0),
            payload.get("evaluated", 0),
            payload.get("target", "?") or "?",
        ),
    ]
    references = payload.get("entities", [])
    if references:
        shown = references[:20]
        lines.append("  " + ", ".join(shown))
        if len(references) > len(shown):
            lines.append("  ... and %d more" % (len(references) - len(shown),))
    statistics = payload.get("statistics", {})
    if statistics:
        lines.append(
            "  "
            + ", ".join("%s=%s" % (key, statistics[key]) for key in sorted(statistics))
        )
    lines.append(tr(
        "Nothing was named or selected: 12.8 asks a rule to be previewable, "
        "and this is the preview."
    ))
    return "\n".join(lines)


# ======================================================================
# Options-dock forms (PLAN-015 N9-18b)
# ======================================================================
#
# Split Region, Create Interface, Bulk Rename and Save Selection used to ask
# their questions as a chain of one-field prompt dialogs: each answer hid the one
# before it, a typo in the third prompt cost the first two, and nothing could
# be corrected without starting over. They are Options-dock forms now, like
# every other tool: all the inputs are on screen at once, Enter commits one
# undo step, Esc cancels, and a refusal is explained beside the form while the
# form stays open with the values intact.

#: The placeholder entry of a region combo: a region is never picked silently.
CHOOSE_REGION = "(choose a region)"


def unique_labels(rows):
    """`describe_region` labels, made unique so a combo index names exactly one region.

    Two regions with the same name, export name, role, count and state would
    otherwise be indistinguishable in a picker; the stable ID is appended
    to the ones that collide.
    """
    labels = [describe_region(row) for row in rows]
    return [
        label if labels.count(label) == 1 else "%s  <%s>" % (label, row["sem_id"])
        for label, row in zip(labels, rows)
    ]


def refused(dock, title, message):
    """Explain a refusal beside the form and leave the form open.

    Returns a result that is neither succeeded nor needing review, which is
    what keeps the Options dock (and the values typed into it) on screen.
    """
    from types import SimpleNamespace  # noqa: PLC0415

    user_error("[FoamCAD] %s: %s\n" % (title, message))
    if dock is not None and hasattr(dock, "_foamcad_set_invalid"):
        dock._foamcad_set_invalid(message)
    return SimpleNamespace(
        status="REJECTED", succeeded=False, needs_review=False, message=message, artifacts=()
    )


def watch_edits(dock):  # pragma: no cover - requires a GUI session
    """Clear a shown refusal as soon as any field is edited."""
    if dock is None:
        return

    def cleared(*_):
        dock._foamcad_clear_invalid()
        dock._foamcad_status.setText("")

    for entry in dock._foamcad_fields.values():
        widget = entry[0]
        for signal in ("textChanged", "currentIndexChanged", "toggled", "valueChanged"):
            connect = getattr(getattr(widget, signal, None), "connect", None)
            if connect is not None:
                connect(cleared)
    # A header checklist (RegionChecklist) is not a form field: ticking a region is an edit too. Without this a
    # refusal for "nothing ticked" kept Done blocked after the user ticked (BUG-1760, B-D's commit_gate invalid).
    _core, gui = _qt()
    for listing in dock.findChildren(gui.QListWidget):
        listing.itemChanged.connect(cleared)


class RegionChecklist:  # pragma: no cover - requires a GUI session
    """A check box per region, nothing ticked when it opens, as a form header.

    The caller acts on everything ticked, and a pre-ticked list is how forty
    regions get renamed unseen.
    """

    def __init__(self, body, rows, prompt, note="", object_name="FoamCADRegionChecklist"):
        QtCore, QtGui = _qt()
        self.rows = rows
        self.widget = QtGui.QWidget(body)
        layout = QtGui.QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        self.prompt = QtGui.QLabel(prompt, self.widget)
        self.prompt.setWordWrap(True)
        layout.addWidget(self.prompt)
        self.note = QtGui.QLabel(note, self.widget)
        self.note.setObjectName(object_name + "Note")
        self.note.setWordWrap(True)
        self.note.setVisible(bool(note))
        layout.addWidget(self.note)
        self.listing = QtGui.QListWidget(self.widget)
        self.listing.setObjectName(object_name)
        self.listing.setMinimumHeight(140)
        for row in rows:
            item = QtGui.QListWidgetItem(describe_region(row), self.listing)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Unchecked)
            item.setData(QtCore.Qt.UserRole, row["sem_id"])
        layout.addWidget(self.listing)
        self.empty = QtGui.QLabel(
            "" if rows else tr("There are no named regions in this document."), self.widget
        )
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)

    def checked(self):
        QtCore, _ = _qt()
        return [
            self.listing.item(index).data(QtCore.Qt.UserRole)
            for index in range(self.listing.count())
            if self.listing.item(index).checkState() == QtCore.Qt.Checked
        ]
