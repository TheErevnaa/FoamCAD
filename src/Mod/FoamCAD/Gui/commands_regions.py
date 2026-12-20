# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI commands for the Named Regions workspace (Master Plan 5.4, 12.1-12.18).

Nine matrix rows declared `gui=required` and had no button. This is that
button, nine times:

    SEM.SURFACE.SPLIT      creates;modifies    review_required
    SEM.SURFACE.MERGE      modifies;deletes    review_required
    SEM.INTERFACE.CREATE   creates             review_required
    SEM.RENAME.EXPORT      none                review_required
    SEM.BULK_RENAME        none                review_required
    SEM.REMAP              modifies            review_required
    SEM.SUGGEST_NAMES      none                review_required
    SEM.RULE.EVALUATE      none                automation_safe
    SEM.SELECTION.SAVE     none                automation_safe

30 is the reason the family matters: naming "shall not be postponed until
export" and "shall be present from the beginning of the document model". A
naming operation reachable only from the CLI is a naming operation postponed.

Every command here is a wrapper in the sense 3.5 requires: it collects
parameters -- from the 3D selection, from a picker, from a dialog -- and hands
them to `invoke`, which is the one entry point into the Facade. Nothing in this
file classifies a face, proposes a name, scores a confidence, or decides
whether a mapping is safe. Those are the certified implementations behind
`foamcad.naming.handlers`, and a second opinion in the GUI would be free to
disagree with the one the corpus certified.

Two obligations run through the whole file and are easier to see stated than
inferred:

**12.16 blocks publication on unresolved review.** Five of these nine
operations can leave a region `pending_review` or `invalidated`, which raises
`SEMANTIC.UNRESOLVED_REVIEW` at BLOCKING severity -- and the user does not find
out until publication fails, possibly hours later. So each mutation calls
`report_review_state` afterwards, which names the regions that now block.

**Advisory output is not fact (3.10, 12.11).** `SEM.SUGGEST_NAMES` returns a
confidence and a reason per suggestion. The panel shows both on every row,
starts every accept box unchecked, and creates nothing until the user ticks one
-- and what it then creates is UNREVIEWED, because accepting a suggestion is an
authoring decision and 12.15's ACCEPTED_AUTOMATIC is a claim that a human
checked a *mapping*. Neither this file nor the panel may mint that claim.

Discovered by `Gui.commands.discover_family_commands`, which merges `COMMANDS`
below into the registered set.
"""

from __future__ import annotations

from types import SimpleNamespace

import FoamApp
import FoamGui
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error  # type: ignore[no-redef]
try:  # the Options dock hosts the forms that replaced the prompt chains (N9-18b)
    from .options_host import OptionField, show_options
    from . import surface_keys_params as kp  # BUG-2777: the operations' other keys (Advanced group)
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from options_host import OptionField, show_options  # type: ignore[no-redef]
    import surface_keys_params as kp  # type: ignore[no-redef]

# FoamCAD's import path varies -- `discover_family_commands` imports this module
# as `Gui.commands_regions` where the package is importable and as a bare
# top-level module where it is not, and only the first spelling supports the
# relative import.
try:  # pragma: no cover - depends on how FoamCAD put us on sys.path
    from .commands import (
        _FoamCADCommand,
        _selected_face_refs,
        invoke,
        preview,
        show_result_in_inspect,
    )
    from .family_async import call
except ImportError:  # pragma: no cover
    from commands import (  # type: ignore
        _FoamCADCommand,
        _selected_face_refs,
        invoke,
        preview,
        show_result_in_inspect,
    )
    from family_async import call  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _panels():
    """The sibling dialog module, however this package got imported."""
    try:  # pragma: no cover
        from . import panel_regions  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import panel_regions  # type: ignore[no-redef]  # noqa: PLC0415
    return panel_regions


def _show_check(title, result):  # pragma: no cover - requires a GUI session
    try:
        from .panel_checks import show_check  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from panel_checks import show_check  # type: ignore[no-redef]  # noqa: PLC0415
    return show_check(title, result)


def _region_list():
    """The Named Regions list module (`panel.py`), however this package got imported."""
    try:  # pragma: no cover
        from . import panel  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import panel  # type: ignore[no-redef]  # noqa: PLC0415
    return panel


def _selected_object_name():
    """The one selected object's internal name, or None.

    Internal name, never Label: labels are not unique and `_rule_target`
    resolves by `getObject`, so a Label would silently address a different
    object -- or none.
    """
    selection = FoamGui.Selection.getSelection()
    if len(selection) != 1:
        user_error(
            tr("[FoamCAD] select exactly one object first (%d selected)\n")
            % (len(selection),)
        )
        return None
    return selection[0].Name


def _artifact(result, kind):
    """The first artifact of *kind*, or None. Never assumes index 0.

    A handler may append more than one artifact and the order is its business,
    so reading `artifacts[0]` and hoping is how a panel ends up rendering a
    reconciliation report as though it were a suggestion list.
    """
    if result is None:
        return None
    for artifact in result.artifacts:
        if artifact.kind == kind:
            return artifact.payload
    return None


class _RegionCommand(_FoamCADCommand):
    """A command that mutates named regions.

    The only thing it adds to the base is the post-run 12.16 report. It is on
    the base class rather than in each `Activated` because the failure it
    guards against -- a region left unresolved, publication blocked, nobody
    told until the package build fails -- is identical for every operation in
    the family, and the one command that forgot it would be the one that
    caused the surprise.
    """

    def _after(self, result):  # pragma: no cover - requires a GUI session
        if result is None:
            return result
        if result.succeeded or result.needs_review:
            _panels().report_review_state(self.operation_id)
        return result


# ======================================================================
# 12.14  split and merge
# ======================================================================


class SplitRegion(_RegionCommand):
    """SEM.SURFACE.SPLIT: move some of a region's faces into a new region."""

    operation_id = "SEM.SURFACE.SPLIT"
    menu_text = "Split Region"
    tool_tip = (
        "Move the selected faces out of a named region into a new one "
        "(12.14). The source keeps its stable ID and its remaining faces; the "
        "new region gets a new ID, inherits the role, and lands unreviewed."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        # A6-05: the faces are a pick field, so the tool opens with nothing selected.
        refs = tuple(_selected_face_refs())
        panels = _panels()
        rows = panels.region_rows(kind="surfreg")
        if not rows:
            user_error(
                tr("[FoamCAD] Split Region: there are no named surface regions to "
                "split\n")
            )
            return
        labels = panels.unique_labels(rows)
        # The faces already say which region they leave when they all sit in one.
        owners = regions_of_faces(rows, refs)
        default = panels.CHOOSE_REGION
        if len(owners) == 1:
            default = labels[[row["sem_id"] for row in rows].index(owners[0])]
        fields = (
            OptionField(
                "members", "Faces to move out", "pick", refs, kinds=("Face",), limit=0,
                help="Pick the faces in the view.",
            ),
            OptionField(
                "source", "Move the faces out of", "choice", default,
                (panels.CHOOSE_REGION,) + tuple(labels),
                help="The region that loses the selected faces. It keeps its stable ID "
                "and its remaining faces.", remember=False,
            ),
            OptionField(
                "name", "Name of the new region", "text", "",
                help="12.14: the new region inherits the source's role and publish "
                "intent. If the faces now mean something else, reclassify it; it is "
                "unreviewed until you say otherwise.",
            ),
        )
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)
        state = SimpleNamespace(dock=None)

        def apply(values):
            members = [str(ref) for ref in values.get("members") or ()]
            if not members:
                return panels.refused(state.dock, "Split Region", "pick the faces to move out")
            if values["source"] == panels.CHOOSE_REGION:
                return panels.refused(
                    state.dock, "Split Region", "choose the region the faces move out of"
                )
            name = str(values["name"]).strip()
            if not name:
                return panels.refused(
                    state.dock, "Split Region", "give the new region a name"
                )
            sem_id = rows[labels.index(values["source"])]["sem_id"]
            # PLAN-019 W3: scheduled; the dock stays open until the result is applied.
            return call(
                invoke,
                self.operation_id,
                self._after,
                **kp.with_advanced(self.operation_id, {"region": sem_id, "members": members, "name": name},
                                   values, own),
            )

        state.dock = show_options(
            "SplitRegion", self.menu_text, fields, apply,
            instructions="Moves the picked faces into a new region. Enter "
            "splits as one undo step; Esc cancels.",
            prompt=tr("Name the new region, then Enter."),
        )
        panels.watch_edits(state.dock)


class MergeRegions(_RegionCommand):
    """SEM.SURFACE.MERGE: fold regions into one. This deletes.

    The matrix row's artifact is `modifies;deletes`, and the deletion is the
    part that needs the GUI's care: the source regions are gone, their semantic
    IDs retired, their export names no longer resolvable by anything
    downstream. The handler already refuses a role-conflicting merge (20.4) and
    already moves every member rather than dropping the ones the destination
    happened not to want -- an earlier defect. What is left for the GUI is the
    part a handler cannot do: make sure the user saw the list before agreeing
    to it.
    """

    operation_id = "SEM.SURFACE.MERGE"
    menu_text = "Merge Regions"
    tool_tip = (
        "Fold one or more named regions into another (12.14). The sources are "
        "DELETED: their faces move, their IDs are retired, and their export "
        "names cease to exist. Roles must agree."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        # A6-09: the merge is made in the Regions list (Ctrl+click the regions, right-click the one to keep),
        # where every region is in view; the three-dialog chain is gone. One undo step undoes it.
        _region_list().start_region_action("merge")


# ======================================================================
# 12.6  interfaces
# ======================================================================


def regions_of_faces(rows, refs):
    """The surface regions the picked faces belong to, in pick order.

    A face in no region, or in several (ambiguous), names no side and is
    skipped; the caller decides what a result of other than two regions means.
    """
    found = []
    for ref in refs:
        # Region members are document-qualified ("Doc#Object.FaceN").
        owners = [row["sem_id"] for row in rows
                  if any(str(member).split("#", 1)[-1] == ref
                         for member in row.get("members", ()))]
        if len(owners) == 1 and owners[0] not in found:
            found.append(owners[0])
    return found


class CreateInterface(_RegionCommand):
    """SEM.INTERFACE.CREATE: pair two sides."""

    #: Window title of the pickers and the naming dialog (BUG-351).
    title = "Create Interface"

    operation_id = "SEM.INTERFACE.CREATE"
    menu_text = "Create Interface"
    tool_tip = (
        "Pair two named surface regions as the two sides of an interface "
        "(12.6). The sides must be distinct, non-empty, and must not share a "
        "face; the parent volumes are recorded as the expectation 12.16 later "
        "checks against."
    )

    #: The pair kinds `InterfacePair` documents. Exactly those three, because
    #: 12.16's plausibility gate reads `pair.kind` back and a kind invented
    #: here would be a pairing nothing downstream knows how to check.
    #: (The FoamMesh kinds -- cyclic, mapped ... -- are set in the Pairs panel.)
    KINDS = ("interface", "periodic", "coupled")

    def Activated(self):  # pragma: no cover - requires a GUI session
        panels = _panels()
        rows = panels.region_rows(kind="surfreg")
        if len(rows) < 2:
            user_error(
                tr("[FoamCAD] Create Interface: an interface pairs two named "
                "surface regions (%d in this document)\n") % (len(rows),)
            )
            return

        # BUG-351: faces picked in the viewport name the sides when they fall
        # in two regions; anything else is chosen in the form.
        picked = regions_of_faces(rows, _selected_face_refs())
        labels = panels.unique_labels(rows)
        ids = [row["sem_id"] for row in rows]
        side_a = labels[ids.index(picked[0])] if len(picked) == 2 else panels.CHOOSE_REGION
        side_b = labels[ids.index(picked[1])] if len(picked) == 2 else panels.CHOOSE_REGION
        choices = (panels.CHOOSE_REGION,) + tuple(labels)
        fields = [
            OptionField(
                "side_a", "Side A", "choice", side_a, choices,
                help="First side. Its name becomes interface_<A>_to_<B> (12.6).", remember=False,
            ),
            OptionField(
                "side_b", "Side B", "choice", side_b, choices,
                help="Second side. It must be a different region and must not share "
                "a face with side A: a face that is its own interface partner is not "
                "a pair.", remember=False,
            ),
        ]
        if len(self.KINDS) > 1:
            fields.append(
                OptionField(
                    "kind", "Pair kind", "choice", self.KINDS[0], tuple(self.KINDS),
                    help="Periodic and coupled pairs are area-checked for geometric "
                    "plausibility at publication (12.16).",
                )
            )
        fields.append(OptionField("name", "Name of the interface region", "text", ""))
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)
        state = SimpleNamespace(dock=None, transform=None, sides=None)

        def apply(values):
            if panels.CHOOSE_REGION in (values["side_a"], values["side_b"]):
                return panels.refused(
                    state.dock, self.title, "choose both sides of the interface"
                )
            if values["side_a"] == values["side_b"]:
                return panels.refused(
                    state.dock, self.title,
                    "the sides must be two different regions; a region cannot be its "
                    "own interface partner",
                )
            name = str(values["name"]).strip()
            if not name:
                return panels.refused(
                    state.dock, self.title, "give the interface region a name"
                )
            sent = {"side_a": ids[labels.index(values["side_a"])], "side_b": ids[labels.index(values["side_b"])],
                    "name": name, "kind": str(values.get("kind", self.KINDS[0]))}
            # F13: the transform Find Partner measured goes with the pair it found (the same two sides only).
            if state.transform and state.sides == (sent["side_a"], sent["side_b"]):
                sent["transform"] = state.transform
            return call(invoke, self.operation_id, self._after,
                        **kp.with_advanced(self.operation_id, sent, values, own))

        state.dock = show_options(
            "CreateInterface", self.title, tuple(fields), apply,
            instructions="Pairs two named surface regions as the sides of an "
            "interface. Enter creates it as one undo step; Esc cancels.",
            prompt=tr("Choose the two sides, then Enter."),
            header=(lambda body: find_partner_header(body, state, rows, labels, ids, self.KINDS))
            if len(self.KINDS) > 1 else None,
        )
        if state.dock is not None:
            # D-B033-2: the Side A / Side B boxes are what the pair is made of; a face selection (Find Partner selects
            # the seed and its partner) is no new target, so Enter and Done make the pair, not "Still targeting".
            state.dock._foamcad_own_target = True
        panels.watch_edits(state.dock)


def find_partner_header(body, state, rows, labels, ids, kinds):  # pragma: no cover - requires a GUI session
    """F13: "Find Partner" -- pick one face of side A; the face matching it by a translation or rotation
    (``DIRECT.SELECT`` intent ``transform_match``) is selected, both sides are filled in and the found transform
    goes with the pair. The selection decides nothing: the person still reviews and presses Enter."""
    from PySide import QtWidgets  # noqa: PLC0415

    try:
        from . import foammesh_model as fm  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import foammesh_model as fm  # type: ignore[no-redef]  # noqa: PLC0415
    from foamcad.direct.selection import SelectionIntent  # noqa: PLC0415

    button = QtWidgets.QPushButton(tr("Find Partner"), body)
    button.setObjectName("FoamCADCreateInterfaceFindPartner")
    tip = tr("Pick one face of side A, then Find Partner: the face that matches it by a translation or "
             "rotation is selected, both sides are filled in and the transform goes with the pair")
    if fm.TRANSFORM_MATCH not in {intent.value for intent in SelectionIntent}:
        button.setEnabled(False)
        button.setToolTip("%s\n%s" % (tip, tr("Unavailable: {why}").format(why=tr(
            "the transform-match selection is not available in this build yet"))))
        return button
    button.setToolTip(tip)

    def say(text):
        status = getattr(state.dock, "_foamcad_status", None)
        if status is not None:
            status.setText(text)

    def found(seed_ref, result):
        payload = None
        for artifact in getattr(result, "artifacts", None) or ():
            if getattr(artifact, "kind", "") == "selection":
                payload = artifact.payload
        partners = fm.partner_faces(payload)
        side_a, side_b = fm.partner_sides(rows, seed_ref, partners)
        if side_a is None:
            say(tr(side_b) if side_b else fm.result_message(result))
            return
        doc = FoamApp.ActiveDocument
        FoamGui.Selection.clearSelection()
        for ref in [seed_ref] + partners:
            name, sub = fm.split_member(ref)
            obj = doc.getObject(name) if doc is not None and name else None
            if obj is not None:
                FoamGui.Selection.addSelection(obj, sub)
        widgets = getattr(state.dock, "_foamcad_fields", {}) or {}
        for key, sem in (("side_a", side_a), ("side_b", side_b)):
            if key in widgets:
                widgets[key][0].setCurrentText(labels[ids.index(sem)])
        state.transform = (payload or {}).get("transform") or None
        state.sides = (side_a, side_b)
        if "kind" in widgets:
            combo = widgets["kind"][0]
            combo.setCurrentText(fm.kind_for_transform(state.transform, combo.currentText(), kinds))
        say(tr("Partner found: {a} and {b}; transform {t}. Review, then press Enter.").format(
            a=labels[ids.index(side_a)], b=labels[ids.index(side_b)],
            t=fm.transform_text(state.transform) if state.transform else tr("none found")))  # M7 D-B033-3

    def find():
        refs = _selected_face_refs()
        name, seed = fm.seed_of(refs[0]) if len(refs) == 1 else (None, None)
        if name is None:
            say(tr("Select one face of side A first."))
            return
        call(invoke, fm.SELECT, lambda result: found(refs[0], result),
             target=name, seed=seed, intent=fm.TRANSFORM_MATCH)

    button.clicked.connect(find)
    return button


class CreatePeriodicInterface(CreateInterface):
    title = "Create Periodic Pair"
    menu_text = "Create Periodic Pair"
    tool_tip = "Pair two named surfaces as an explicitly periodic interface"
    KINDS = ("periodic",)
    icon_key = "periodic"


# ======================================================================
# 12.3, 12.12  naming
# ======================================================================


class RenameExport(_RegionCommand):
    """SEM.RENAME.EXPORT: change the downstream identifier.

    Not cosmetic, and the dialog says so before the edit rather than the
    console saying so after. 12.3 requires a warning when the old name has
    already been published, because something downstream is referring to it.
    The handler emits that warning; showing it only afterwards would be showing
    it after the decision.
    """

    operation_id = "SEM.RENAME.EXPORT"
    menu_text = "Rename Export Name"
    tool_tip = (
        "Change a region's downstream export name (12.3). This is the name "
        "downstream tools consume -- renaming a published one breaks "
        "anything keyed on it. The display name and the stable ID are "
        "untouched."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        # A6-09: typed in place in the region's Export cell; the handler's published-name warning follows it.
        _region_list().start_region_action("rename_export")


def bulk_operation_labels() -> dict:
    """M7 D-B034-8: the Operation list of Bulk Rename showed the engine's names (apply_template,
    by_disconnected_component, ...); each is drawn as a readable name and still sent as the engine's."""
    return {
        "apply_template": tr("Apply a template"),
        "by_disconnected_component": tr("Number each disconnected component"),
        "copy_imported_names": tr("Copy imported names"),
        "find_replace": tr("Find and replace"),
        "from_component_and_role": tr("Name from component and role"),
        "from_volume_and_surface_role": tr("Name from volume and surface role"),
        "generate_export_names": tr("Generate export names"),
        "interface_pairs": tr("Name interface pairs"),
        "lower_snake_case": tr("Make lower_snake_case"),
        "number_sequentially": tr("Number sequentially"),
        "prefix_suffix": tr("Add a prefix or suffix"),
    }


class BulkRename(_RegionCommand):
    """SEM.BULK_RENAME: 12.12's named operations over a chosen set of regions.

    The operation list comes from `foamcad.semantic.bulk.BULK_OPERATIONS`, not
    from a literal here: a GUI that offered an operation the engine had dropped
    would fail at invoke time, and one that failed to offer a new one would
    quietly hide it.

    Two of the operations (`generate_export_names`, `interface_pairs`) touch
    export names, which is the 12.3 decision this dialog calls out separately.
    A bulk edit is precisely where fifty downstream references get re-pointed
    without anyone noticing.

    `interface_pairs` takes a shape no combo box can collect --
    `pairs=[{region_a, region_b, side_a, side_b}, ...]` -- and was filtered out
    of this dialog with the reason stated, rather than offered and left to fail.
    It now has a picker (`panel_regions.pick_interface_pairs`) and a 15.2 dry
    run in front of it, so it takes the branch below instead of the generic
    parameter prompts.
    """

    operation_id = "SEM.BULK_RENAME"
    menu_text = "Bulk Rename"
    tool_tip = (
        "Apply one of 12.12's naming operations to several regions at once. "
        "The full plan -- including anything skipped -- is reported; a locked "
        "region refuses the whole batch rather than sitting it out."
    )

    #: Operations that rewrite export names, and so carry 12.3's consequence.
    _EXPORT_TOUCHING = ("generate_export_names", "interface_pairs")

    #: Operations this dialog cannot drive, and why. Empty, and that is a
    #: statement rather than an oversight: every operation
    #: `foamcad.semantic.bulk` publishes is offered here. It is kept because
    #: 3.10's rule cuts both ways -- an operation this dialog cannot supply the
    #: parameters for must be named with its reason rather than silently
    #: absent, and the next such operation should land here instead of
    #: disappearing from the combo. `interface_pairs` was the one entry; it now
    #: has `panel_regions.pick_interface_pairs` and is offered.
    _NOT_DRIVEN: dict[str, str] = {}

    #: find_replace match modes -> (regex, ignore_case).
    _MATCH_MODES = {
        "Plain text": (False, False),
        "Plain text, ignore case": (False, True),
        "Regular expression": (True, False),
        "Regular expression, ignore case": (True, True),
    }

    #: Extra parameters each operation needs, as (param, prompt, default).
    #: Only the operations that cannot run on their inputs alone appear here.
    _PARAMS = {
        "prefix_suffix": (
            ("prefix", "Prefix to add:", ""),
            ("suffix", "Suffix to add:", ""),
        ),
        "find_replace": (
            ("find", "Find:", ""),
            ("replace", "Replace with:", ""),
        ),
        "number_sequentially": (
            ("template", "Template:", "{name}_{index:02}"),
        ),
        "by_disconnected_component": (
            ("template", "Template:", "{name}_{index:02}"),
        ),
        "apply_template": (("template", "Template:", "{role}_{component}"),),
    }

    #: Which parameter rows each operation shows. `interface_pairs` has none: it
    #: picks its pairs in the modal pair picker and shows a dry run first.
    _FIELDS_FOR = {
        "prefix_suffix": ("prefix", "suffix"),
        "find_replace": ("find", "replace", "match"),
        "number_sequentially": ("template", "group_by", "start", "step"),
        "by_disconnected_component": ("template",),
        "apply_template": ("template",),
        "copy_imported_names": ("overwrite",),
        "generate_export_names": ("overwrite",),
    }

    #: The "(one sequence)" entry of the group_by combo.
    _ONE_SEQUENCE = "(one sequence)"

    def Activated(self):  # pragma: no cover - requires a GUI session
        from foamcad.semantic.bulk import BULK_OPERATIONS, _SUBJECT_FIELDS  # noqa: PLC0415

        panels = _panels()
        try:
            from .options_host import CHOICE_SHOWN  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from options_host import CHOICE_SHOWN  # type: ignore[no-redef]  # noqa: PLC0415
        # M7 D-B034-8: the list draws readable names, in their order; the value sent stays the engine's name
        CHOICE_SHOWN.update(bulk_operation_labels())
        operations = sorted(set(BULK_OPERATIONS) - set(self._NOT_DRIVEN), key=lambda name: CHOICE_SHOWN.get(name, name))
        for name, reason in sorted(self._NOT_DRIVEN.items()):
            FoamApp.Console.PrintMessage(
                "[FoamCAD] Bulk Rename does not offer %r here: %s\n" % (name, reason)
            )
        rows = panels.region_rows()
        if not rows:
            user_error(tr("[FoamCAD] Bulk Rename: there are no named regions to rename\n"))
            return

        prompts = {}
        defaults = {}
        for params in self._PARAMS.values():
            for key, prompt, default in params:
                prompts[key] = prompt.rstrip(":")
                defaults.setdefault(key, default)
        template_defaults = {
            operation: dict((key, default) for key, _p, default in params)["template"]
            for operation, params in self._PARAMS.items()
            if any(key == "template" for key, _p, _d in params)
        }
        fields = (
            OptionField(
                "operation", "Operation", "choice", operations[0], tuple(operations),
                help="12.12's named naming operations. The full plan, including "
                "anything skipped, is reported; a locked region refuses the whole batch.",
            ),
            OptionField("prefix", prompts["prefix"], "text", defaults["prefix"]),
            OptionField("suffix", prompts["suffix"], "text", defaults["suffix"]),
            OptionField("find", prompts["find"], "text", defaults["find"]),
            OptionField("replace", prompts["replace"], "text", defaults["replace"]),
            OptionField(
                "match", "Match", "choice", next(iter(self._MATCH_MODES)),
                tuple(self._MATCH_MODES),
            ),
            OptionField(
                "template", prompts["template"], "text", template_defaults[operations[0]]
                if operations[0] in template_defaults else defaults["template"],
            ),
            OptionField(
                "group_by", "Restart the numbering for each value of", "choice",
                self._ONE_SEQUENCE, (self._ONE_SEQUENCE,) + tuple(sorted(_SUBJECT_FIELDS)),
            ),
        )
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)  # BUG-2777: start, step, overwrite
        extra = tuple(field.name for field in fields[len(own):])
        state = SimpleNamespace(dock=None, checklist=None)

        def note_for(operation):
            return (
                tr("Nothing is ticked. This operation rewrites EXPORT names, which is the "
                "name downstream tools consume (12.3).")
                if operation in self._EXPORT_TOUCHING
                else tr("Nothing is ticked. Display names only: export names are out of "
                "reach on this path, by design (12.3).")
            )

        def header(body):
            state.checklist = panels.RegionChecklist(
                body, rows, "Apply the operation to which regions?",
                note_for(operations[0]), object_name="FoamCADBulkRenameRegions",
            )
            return state.checklist.widget

        def apply(values):
            operation = values["operation"]
            if operation == "interface_pairs":
                return self._interface_pairs()
            sem_ids = state.checklist.checked()
            if not sem_ids:
                return panels.refused(
                    state.dock, "Bulk Rename", "tick at least one region to rename"
                )
            params = {}
            for key, _prompt, _default in self._PARAMS.get(operation, ()):
                params[key] = str(values[key])
            if operation == "find_replace":
                regex, ignore_case = self._MATCH_MODES[str(values["match"])]
                if regex:
                    params["regex"] = True
                if ignore_case:
                    params["ignore_case"] = True
            if operation == "number_sequentially" and values["group_by"] != self._ONE_SEQUENCE:
                params["group_by"] = str(values["group_by"])
            shown = self._FIELDS_FOR.get(operation, ())
            params.update((key, value) for key, value in kp.params(self.operation_id, values, own).items()
                          if key in shown)  # a hidden row of another operation is not sent
            def done(result):
                self._after(result)
                self._echo_renames(result)

            return call(
                invoke,
                self.operation_id,
                done,
                regions=list(sem_ids),
                operation=operation,
                **params,
            )

        state.dock = show_options(
            "BulkRename", self.menu_text, fields, apply, header=header,
            instructions="Tick the regions, choose the operation and fill the rows it "
            "shows. Enter applies as one undo step; Esc cancels.",
            prompt=tr("Tick the regions, choose the operation, then Enter."),
        )
        dock = state.dock
        if dock is None:
            return

        def operation_changed(*_):
            operation = dock._foamcad_fields["operation"][0].currentText()
            shown = set(self._FIELDS_FOR.get(operation, ()))
            for name in ("prefix", "suffix", "find", "replace", "match", "template", "group_by") + extra:
                dock._foamcad_show_field(name, name in shown)
            if operation in template_defaults:
                template = dock._foamcad_fields["template"][0]
                if template.text() in set(template_defaults.values()):
                    template.setText(template_defaults[operation])
            state.checklist.widget.setVisible(operation != "interface_pairs")
            state.checklist.note.setText(note_for(operation))
            state.checklist.note.setVisible(operation != "interface_pairs")

        dock._foamcad_fields["operation"][0].currentIndexChanged.connect(operation_changed)
        operation_changed()
        panels.watch_edits(dock)

    def _interface_pairs(self):  # pragma: no cover - requires a GUI session
        """12.6's paired naming: picked, previewed, then applied or refused.

        Three things separate it from every other branch of this dialog.

        **The regions are not picked separately.** `regions=` is derived from
        the pairs, because the handler refuses a plan that renames a region the
        command was not given -- and asking the user to tick the same regions a
        second time is an invitation to get the two lists out of step.

        **It previews.** SEM.BULK_RENAME declares `preview=required`, and this
        is the operation that needs it most: the names are generated from a
        template rather than typed, so asking is the only way to find out what
        an interface will actually be called (15.2, 3.8).

        **It refuses rather than partly applies.** The engine skips a pair it
        cannot name -- an unnamed side, one role word on both sides, a region
        offered as its own partner -- and carries on with the rest, which is
        right for a batch engine and wrong here: the half that applied leaves
        the user believing every interface in the model is paired. 12.16 would
        tell them otherwise at publication, hours later.
        """
        panels = _panels()
        pairs = panels.pick_interface_pairs()
        if not pairs:
            return

        # De-duplicated: one region may be side A of one statement and side B
        # of another, and `regions=` is a set of subjects, not a list of roles.
        regions = sorted(
            {pair[key] for pair in pairs for key in ("region_a", "region_b")}
        )
        arguments = {
            "regions": regions,
            "operation": "interface_pairs",
            "pairs": pairs,
        }

        plan = preview(self.operation_id, **arguments)
        payload = _artifact(plan, "bulk_rename")
        if payload is None:
            user_error(
                tr("[FoamCAD] Bulk Rename: the interface_pairs dry run produced no "
                "plan -- %s\n") % (getattr(plan, "message", "no active document"),)
            )
            return
        if not panels.confirm_interface_pairs(
            payload, getattr(plan, "warnings", ()) or ()
        ):
            return

        return call(
            invoke, self.operation_id, lambda result: self._echo_renames(self._after(result)), **arguments
        )

    def _echo_renames(self, result):  # pragma: no cover - requires a GUI session
        """12.12's plan, echoed in full.

        "Renamed 37" leaves the user to find the two that were skipped by eye.
        """
        payload = _artifact(result, "bulk_rename")
        if not payload:
            return result
        for entry in payload.get("renamed", []):
            FoamApp.Console.PrintMessage(
                "[FoamCAD]   %s %s: %s -> %s  (%s)\n"
                % (
                    entry.get("sem_id", "?"),
                    entry.get("field", "?"),
                    entry.get("from", "?"),
                    entry.get("to", "?"),
                    entry.get("reason", ""),
                )
            )
        FoamApp.Console.PrintMessage(
            "[FoamCAD] %d renamed, %d unchanged\n"
            % (len(payload.get("renamed", [])), payload.get("unchanged", 0))
        )
        return result


# ======================================================================
# 12.13-12.15  remapping
# ======================================================================


class RemapNames(_RegionCommand):
    """SEM.REMAP: re-run the 12.13 ladder against the current geometry.

    The operation 20.5's zero-incorrect-automatic-remaps target is largely
    about, so the GUI's whole job here is to not make it casual. Three things
    follow from that.

    The signatures it reconciles against come from
    `foamcad.facade.dispatch.document_signatures` -- the one shared
    implementation both reconciliation and naming already use. Computing them
    here would give the GUI its own idea of what a face looks like, and a
    region stored under one description and looked up under another is
    invalidated by the next command.

    `force` is never sent. The handler refuses it outright, and the GUI does
    not offer it: a button that skipped 12.15's invariant conjunction would
    make the safety target unmeasurable.

    The report is an issue list that stays open (A6-09): a remap that sent nine
    regions to review and printed it to the report view is a remap the user
    learns about when publication fails.
    """

    operation_id = "SEM.REMAP"
    menu_text = "Remap Names"
    tool_tip = (
        "Reconcile every named region from an earlier revision against the "
        "current geometry (12.13-12.15). Conservative by policy: anything not "
        "uniquely and invariant-validly mapped goes to review, and 12.16 then "
        "blocks publication until a human resolves it."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        # A6-09: one form (revision + the policy text), Enter runs it, and the outcome lands in the
        # issue list where each row frames its region -- no pick/confirm/report modal chain.
        document = FoamApp.ActiveDocument
        if document is None:
            user_error(tr("[FoamCAD] no active document\n"))
            return
        panels = _panels()
        rows = panels.revision_rows()
        if not rows:
            user_error(tr("[FoamCAD] Remap Names: this session has no recorded revisions to remap from\n"))
            return
        labels = tuple("%s  (%s)" % (row["revision"], row["command_id"]) for row in rows)
        revisions = dict(zip(labels, (row["revision"] for row in rows)))
        fields = (
            OptionField("from_revision", "Reconcile from", "choice", labels[0], labels,
                        help="The revision whose regions are mapped onto the current geometry; the command "
                             "that produced each one is shown.", remember=False),
        )

        def apply(values):
            # BUG-2628: SEM.REMAP reads the current face signatures itself, in the worker
            return call(invoke, self.operation_id, done, from_revision=revisions[values["from_revision"]])

        def done(result):
            result = self._after(result)
            if _artifact(result, "reconciliation_report") is not None:
                _show_check(tr("Remap Names"), result)

        show_options("Remap Names", self.menu_text, fields, apply, instructions=panels.REMAP_PREAMBLE,
                     prompt=tr("Choose the earlier revision, then Done."))


# ======================================================================
# 12.11  advisory suggestion
# ======================================================================


class SuggestNames(_FoamCADCommand):
    """SEM.SUGGEST_NAMES: propose names, apply none.

    Not a `_RegionCommand`: the operation mutates nothing, so there is no new
    review state to report. What it produces is a proposal, and the panel it
    opens is the 12.11 requirement that "the UI must show the reason and
    confidence" made literal -- both are columns, every accept box starts
    unchecked, and acceptance goes out through SEM.SURFACE.CREATE rather than
    through any path this file owns.
    """

    operation_id = "SEM.SUGGEST_NAMES"
    menu_text = "Suggest Names"
    tool_tip = (
        "Propose names for the selected object's faces (12.11). ADVISORY: "
        "every suggestion carries a confidence and a reason, nothing is "
        "applied, and accepting one is a separate, deliberate act that "
        "creates an unreviewed region."
    )

    #: Flow direction choices for the inlet/outlet suggestions -> direction vector.
    FLOW_DIRECTIONS = {
        "None (no inlet/outlet suggestions)": None,
        "+X": [1.0, 0.0, 0.0], "-X": [-1.0, 0.0, 0.0],
        "+Y": [0.0, 1.0, 0.0], "-Y": [0.0, -1.0, 0.0],
        "+Z": [0.0, 0.0, 1.0], "-Z": [0.0, 0.0, -1.0],
    }

    def Activated(self):  # pragma: no cover - requires a GUI session
        target = _selected_object_name()
        if target is None:
            return
        # A6-09: the flow direction is a form field, not a prompt before the tool.
        fields = (
            OptionField("flow_direction", "Flow direction", "choice", next(iter(self.FLOW_DIRECTIONS)),
                        tuple(self.FLOW_DIRECTIONS),
                        help="Suggests inlets and outlets along it; None suggests the other names only.",
                        remember=False),
        )

        def params(values):
            direction = self.FLOW_DIRECTIONS[values["flow_direction"]]
            return {"flow_direction": direction} if direction is not None else {}

        def done(result):
            payload = _artifact(result, "name_suggestions")
            if payload is None:
                return
            if not payload.get("suggestions"):
                # "No suggestions" is a real read-only answer, so keep it on the
                # same persistent result surface as every other GP3 result.  The
                # explicit summary distinguishes a valid empty answer from a
                # panel that failed to populate.
                show_result_in_inspect(
                    "Suggest Names",
                    result,
                    "No suggestion met reportable confidence over %d face(s) on %s; name them yourself."
                    % (payload.get("evaluated", 0), target),
                )
                return
            _panels().show_suggestions_panel(payload)

        show_options(
            "Suggest Names", self.menu_text, fields,
            lambda values: call(invoke, self.operation_id, done, target=target, limit=50, **params(values)),
            instructions="Proposes names for the faces of %s; nothing is applied until you accept one." % target,
            prompt=tr("Set the options, then Done lists the suggestions."),
        )


class AutoGroup(_FoamCADCommand):
    """Show advisory grouping candidates in a review table; the user ticks the ones to create (A6-32).

    SEM.AUTO_GROUP itself applies nothing. Creating a ticked group is a separate, deliberate act through
    SEM.SURFACE.CREATE.BATCH (one undo step), and the regions land unreviewed.
    """

    operation_id = "SEM.AUTO_GROUP"
    menu_text = "Suggest Groups"
    tool_tip = (
        "Propose face groups with reasons and confidence. Advisory: nothing is "
        "created until you tick a group and press Create; created regions are unreviewed."
    )
    icon_key = "autogroup"

    def Activated(self):  # pragma: no cover - requires a GUI session
        target = _selected_object_name()
        if target is None:
            return

        def done(result):
            payload = _artifact(result, "group_candidates")
            if payload is None:
                return
            if payload.get("groups"):
                _panels().show_group_suggestions_panel(payload)  # A6-32: tick and Create
                return
            try:
                from .panel_query import show_inspect_payload
            except ImportError:  # pragma: no cover - flat import path
                from panel_query import show_inspect_payload
            show_inspect_payload(
                "Suggested groups (advisory)",
                payload,
                "No group met reportable confidence over %d face(s); name them yourself."
                % payload.get("evaluated", 0),
            )

        call(invoke, self.operation_id, done, target=target, limit=20)


# ======================================================================
# 12.7, 12.8  rules and saved selections
# ======================================================================


class EvaluateRule(_FoamCADCommand):
    """SEM.RULE.EVALUATE: preview a selection rule. Read-only."""

    operation_id = "SEM.RULE.EVALUATE"
    menu_text = "Evaluate Rule"
    tool_tip = (
        "Preview a 12.8 selection rule against the selected object and report "
        "how many entities it matches. Nothing is named and no membership "
        "moves -- a rule is a naming instrument, and this is looking before "
        "naming."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        target = _selected_object_name()
        if target is None:
            return
        panels = _panels()
        rule = panels.ask_rule("Evaluate Rule")
        if rule is None:
            return

        def done(result):
            payload = _artifact(result, "rule_match")
            if payload is None:
                return
            show_result_in_inspect(
                "Evaluate Rule",
                result,
                panels.rule_summary(payload),
            )

        call(invoke, self.operation_id, done, rule=rule, target=target, explain=True)


class SaveSelection(_FoamCADCommand):
    """SEM.SELECTION.SAVE: persist the current selection under a name (12.7)."""

    operation_id = "SEM.SELECTION.SAVE"
    menu_text = "Save Selection"
    tool_tip = (
        "Save the selected faces as a named selection group (12.7). Re-saving "
        "under an existing name keeps that group's stable ID, so anything "
        "pointing at it keeps pointing at it."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        refs = _selected_face_refs()
        if not refs:
            user_error(
                tr("[FoamCAD] Save Selection: select one or more faces first\n")
            )
            return
        panels = _panels()
        fields = (
            OptionField(
                "name", "Name of the group", "text", "",
                help="Re-saving under an existing name keeps that group's stable ID, "
                "so anything pointing at it keeps pointing at it.",
            ),
        )
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(self.operation_id, own)  # BUG-2777: description
        state = SimpleNamespace(dock=None)

        def apply(values):
            name = str(values["name"]).strip()
            if not name:
                return panels.refused(
                    state.dock, "Save Selection", "give the group a name"
                )

            def done(result):
                payload = _artifact(result, "named_selection")
                if payload:
                    FoamApp.Console.PrintMessage(
                        "[FoamCAD] saved %r as a %s selection (%s) with %d member(s)\n"
                        % (
                            payload["name"],
                            payload["mode"],
                            payload["selection_id"],
                            payload["member_count"],
                        )
                    )

            return call(invoke, self.operation_id, done,
                        **kp.with_advanced(self.operation_id, {"name": name, "members": refs}, values, own))

        state.dock = show_options(
            "SaveSelection", self.menu_text, fields, apply,
            instructions="Saves the %d selected face(s) as a named group. Enter saves "
            "as one undo step; Esc cancels." % (len(refs),),
            prompt=tr("Name the group, then Enter."),
        )
        panels.watch_edits(state.dock)


#: GUI command name -> class, merged into the registered set by
#: `Gui.commands.discover_family_commands`. Names are FoamCAD-prefixed and
#: distinct from the curated set, which that function checks and reports.
COMMANDS: dict[str, type] = {
    "FoamCAD_SplitRegion": SplitRegion,
    "FoamCAD_MergeRegions": MergeRegions,
    "FoamCAD_CreateInterface": CreateInterface,
    "FoamCAD_CreatePeriodicInterface": CreatePeriodicInterface,
    "FoamCAD_RenameExport": RenameExport,
    "FoamCAD_BulkRename": BulkRename,
    "FoamCAD_RemapNames": RemapNames,
    "FoamCAD_SuggestNames": SuggestNames,
    "FoamCAD_AutoGroup": AutoGroup,
    "FoamCAD_EvaluateRule": EvaluateRule,
    "FoamCAD_SaveSelection": SaveSelection,
}


#: The Named Regions workspace's semantic tools (5.4), appended to
#: `commands.REGIONS_TOOLBAR` by `InitGui.FoamCADNamedRegions`.
#:
#: Ordered as a user meets them: shape the partition (split, merge, pair),
#: then name it (export, bulk, suggest), then the selection machinery that
#: feeds both. Remap sits between the two because it is the operation that
#: runs when the geometry underneath the names has moved.
REGIONS_SEMANTIC_TOOLBAR = (
    "FoamCAD_SplitRegion",
    "FoamCAD_MergeRegions",
    "FoamCAD_CreateInterface",
    "FoamCAD_CreatePeriodicInterface",
    "FoamCAD_RenameExport",
    "FoamCAD_BulkRename",
    "FoamCAD_RemapNames",
    "FoamCAD_SuggestNames",
    "FoamCAD_AutoGroup",
    "FoamCAD_EvaluateRule",
    "FoamCAD_SaveSelection",
)
