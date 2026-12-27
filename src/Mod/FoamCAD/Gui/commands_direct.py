# SPDX-License-Identifier: LGPL-2.1-or-later
"""Direct Edit GUI commands for the DIRECT.* rows the curated set never carried.

Fourteen rows of the capability matrix declare `gui=required` for the Direct
Edit workspace and had no GUI command at all. A matrix row promising a button
that does not exist is 3.10's problem stated the other way round -- the product
understating nothing, but the *declaration* overstating what a user can reach --
and this module closes it for the direct_edit family.

Same rule as `commands.py`, restated because this is a new file and the
temptation is new with it: **a command here collects a selection, names
parameters, and calls `invoke`.** There is no geometry in this file and there
must never be. Every button lands on a committed Facade command (3.5), which is
the only implementation of the edit it performs.

Two consequences of that rule are worth naming, because both look like
duplication until you look at the operation ID:

  * `Merge` / `Subtract` / `Intersect` are not the Model workspace's Fuse / Cut /
    Intersect wearing 7.5's vocabulary. They invoke `DIRECT.COMBINE.*`, which
    are their own matrix rows with their own certification corpus
    (`corpus/direct/combine`) and their own journal entries. The handler behind
    them delegates to the boolean -- that is `foamcad.direct.handlers._delegate`'s
    job, behind the Facade, where 3.5 wants it -- but what gets *recorded* is the
    direct-edit operation the user actually asked for.
  * `Shell Body` is `DIRECT.SHELL`, not `CAD.SHELL`, for the same reason.

Availability and disclosure are inherited from `_FoamCADCommand`, never
reimplemented: it reads the capability registry, so a row that loses its
certification stops offering its button without anyone editing this file.
"""

from __future__ import annotations

import FoamApp
import FoamGui
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_warning  # type: ignore[no-redef]

from foamcad.facade import Quantity

# FoamCAD's import path for this package varies -- `discover_family_commands`
# tries `Gui.<module>` first and falls back to the bare module name, and the
# sibling has to be reachable either way.
try:
    from Gui.commands import (
        _arm_tool,
        _FaceCommand,
        _FoamCADCommand,
        _SelectionCommand,
        _selected_faces,
        _pick_set,
        batch_steps,
        invoke,
        one_body_reason,
        refuse_unused,
        scheduled,
        preview,
    )
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import (  # type: ignore[no-redef]
        _arm_tool,
        _FaceCommand,
        _FoamCADCommand,
        _SelectionCommand,
        _selected_faces,
        _pick_set,
        batch_steps,
        invoke,
        one_body_reason,
        refuse_unused,
        scheduled,
        preview,
    )
try:  # BUG-2459: display text follows the interface language
    from .i18n import inline, kernel_words, tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import inline, kernel_words, tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]


# ------------------------------------------------------------------ helpers


def _selected_edges():
    """Edge indices the user has picked, as 1-based ints.

    The face counterpart lives in `commands.py`; edges have no equivalent there
    because no curated command needed them. `DIRECT.PULL.EDGE_ROUND` does, and
    for a reason that matters: the handler it reaches rounds *every* edge of the
    body when none are named, which is not what "pull this edge to a round"
    means and would be a large silent change to the model (3.8).
    """
    selection = FoamGui.Selection.getSelectionEx()
    if not selection:
        return None, []

    first = selection[0]
    indices = [
        int(name[4:]) for name in first.SubElementNames if name.startswith("Edge")
    ]
    return first.Object, indices


def _qt():
    """FoamCAD's Qt shim, or None.

    Imported lazily and defensively, exactly as `panel.py` does: a command
    module must stay importable in a session where Qt is unavailable, and the
    commands that need no dialog must keep working there.
    """
    try:
        from PySide import QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

        return QtGui
    except Exception:  # noqa: BLE001 - absence is a legitimate answer
        return None


_AXES = ("X", "Y", "Z")


def _ask_placement(title, target):  # pragma: no cover - requires a GUI session
    """Collect an absolute placement for *target*, or None if cancelled.

    A modal form rather than a hardcoded default, and that is a deliberate
    departure from the "sensible default, refine it afterwards" idiom the
    dimensional commands use. A default distance for a Pull is a starting point
    the user nudges; a default *position* is a body teleported somewhere nobody
    asked for. `CAD.ASSEMBLY.PLACE` -- which is what `DIRECT.MOVE.BODY` runs --
    sets the placement absolutely, so the honest thing is to show where the body
    is now and let the user say where it should be.

    The dialog computes nothing. It reads widgets and hands numbers to the
    Facade; `foamcad.cad.units` converts them and `assembly_place` applies them.
    """
    QtGui = _qt()
    if QtGui is None:
        user_error(
            tr("[FoamCAD] %s: Qt is unavailable, so the placement cannot be "
            "entered. Use the Facade directly (DIRECT.MOVE.BODY takes "
            "position=[x, y, z] and an optional rotation).\n") % title
        )
        return None

    dialog = QtGui.QDialog(FoamGui.getMainWindow())
    dialog.setWindowTitle(title)
    layout = QtGui.QVBoxLayout(dialog)
    form = QtGui.QFormLayout()

    placement = target.Placement
    spins = {}
    for axis, current in zip(_AXES, (placement.Base.x, placement.Base.y, placement.Base.z)):
        spin = number_spin_box(dialog)
        # Four decimals and a wide range: 6.3 asks for exact entry, and a spin
        # box that clamps or rounds is not exact.
        spin.setDecimals(4)
        spin.setRange(-1.0e6, 1.0e6)
        spin.setSuffix(" mm")
        spin.setValue(float(current))
        form.addRow(tr("Position %s") % axis, spin)
        spins[axis] = spin

    angle = number_spin_box(dialog)
    angle.setDecimals(3)
    angle.setRange(-360.0, 360.0)
    angle.setSuffix(" deg")
    angle.setValue(0.0)
    form.addRow(tr("Rotation"), angle)

    axis_box = QtGui.QComboBox(dialog)
    axis_box.addItems(list(_AXES))
    axis_box.setCurrentIndex(2)
    form.addRow(tr("About axis"), axis_box)
    layout.addLayout(form)

    # The rotation replaces the body's current orientation rather than adding to
    # it, because that is what `assembly_place` does with `rotation`. Saying so
    # is cheaper than a user discovering it (3.8).
    note = QtGui.QLabel(
        tr("The position is absolute, not a displacement. A non-zero rotation "
        "replaces the body's current orientation about the chosen axis."),
        dialog,
    )
    note.setWordWrap(True)
    layout.addWidget(note)

    buttons = QtGui.QHBoxLayout()
    move = QtGui.QPushButton(tr("Move"), dialog)
    cancel = QtGui.QPushButton(tr("Cancel"), dialog)
    move.clicked.connect(dialog.accept)
    cancel.clicked.connect(dialog.reject)
    buttons.addWidget(move)
    buttons.addWidget(cancel)
    layout.addLayout(buttons)

    # `exec` in Qt6, `exec_` in the Qt5-era binding. FoamCAD's shim has carried
    # both at different times and a command must not depend on which.
    run = getattr(dialog, "exec", None) or dialog.exec_
    if not run():
        return None

    params = {
        "position": [Quantity(float(spins[a].value()), "mm") for a in _AXES],
    }
    if abs(angle.value()) > 0.0:
        params["rotation"] = Quantity(float(angle.value()), "deg")
        params["axis"] = axis_box.currentText()
    return params


# ------------------------------------------------- shared face-tool options
#
# PLAN-024 lane 3-A (BUG-2762, BUG-2759, the key ledger): the facade keys every face edit of the Direct tab takes
# besides its own values. Grow selection + Seed face are the facade's `intent` and `seed` (the picked faces as they
# are, or one picked face grown into its tangent chain, coplanar set, ...); Name is `name`; Keep relations and
# Relations to keep are `maintain_relations` and `relations`. Defaults are left out of the request, as the facade
# applies the same defaults.

#: "Grow selection" label -> facade `intent`; None sends the picked faces as they are.
GROW_SELECTION = {
    "Picked faces": None, "Tangent chain": "tangent_chain", "Coplanar": "coplanar", "Same radius": "same_radius",
    "Connected": "connected", "Parallel normal": "parallel_normal", "Opposite normal": "opposite_normal",
    "Same area": "same_area", "All holes": "all_holes", "Internal": "internal", "External": "external",
    "Chamfer chain": "chamfer_chain",  # BUG-4275: chamfer faces of the seed's width joined end to end
}


def grow_fields(faces, choices=tuple(GROW_SELECTION), default="Picked faces", group="Advanced"):
    """The Grow selection (`intent`) and Seed face (`seed`) fields for the picked *faces* (1-based numbers)."""
    from .options_host import OptionField

    seeds = tuple("Face%d" % int(face) for face in faces) or ("",)
    return (
        OptionField("intent", "Grow selection", "choice", default, tuple(choices), group=group, remember=False,
                    help="Picked faces: only the faces picked. Otherwise the seed face grows into its tangent "
                    "chain, its coplanar faces, the faces of the same radius, its chamfer chain (chamfer faces "
                    "of its width joined end to end), ..., and the tool edits those."),
        OptionField("seed", "Seed face", "choice", seeds[0], seeds, group=group, remember=False,
                    help="The picked face the selection grows from"),
    )


def grow_params(values, faces) -> dict:
    """``{"faces": faces}``, or ``{"seed": n, "intent": code}`` when Grow selection is set."""
    code = GROW_SELECTION.get(str(values.get("intent") or "Picked faces"))
    if code is None:
        return {"faces": list(faces)}
    seed = str(values.get("seed") or "")
    if not (seed.startswith("Face") and seed[4:].isdigit()):
        raise ValueError(tr("pick the seed face the selection grows from"))
    return {"seed": int(seed[4:]), "intent": code}


def name_field(group="Advanced", noun=""):
    from .options_host import OptionField

    return OptionField("name", "Name", "text", "", group=group, remember=False,
                       help=tr("Internal name of the new %s; empty takes the default name")
                       % (noun or tr("feature")))


#: BUG-3671: Move Face's direction choice for the axis of a round face beside the picks ("Face7 axis").
_MOVE_AXIS_SUFFIX = " axis"  # i18n-ok: a choice label read back by move_direction_param


def move_direction_choices(edges, round_axes) -> dict:
    """{choice label: world unit vector or None}: Normal (None), X/Y/Z, picked straight edges, round-face axes."""
    choices = {"Normal": None, "X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
    for name, vector in edges:
        choices[name] = vector
    for name, vector in round_axes:
        choices[name + _MOVE_AXIS_SUFFIX] = vector
    return choices


def move_direction_param(label: str):
    """DIRECT.MOVE.FACE `direction` for a choice label: None for Normal, FaceN for "FaceN axis", else the label."""
    if not label or label == "Normal":
        return None
    return label[:-len(_MOVE_AXIS_SUFFIX)] if label.endswith(_MOVE_AXIS_SUFFIX) else label


def relation_fields(group="Advanced", keep_group=None):
    """Keep relations (`maintain_relations`) and Relations to keep (`relations`), BUG-2762. ``keep_group``: the
    group of the Keep relations switch alone (BUG-4224: Pull shows it with its main options, "")."""
    from .options_host import OptionField

    return (
        OptionField("maintain_relations", "Keep relations", "bool", True,
                    group=group if keep_group is None else keep_group, remember=False,
                    help="Keep the design intent the faces carry (coaxial and concentric holes, bolt circles, "
                    "equal radii, mirrored pairs, tangent neighbours): related faces follow the edit. Untick to "
                    "edit only the faces picked."),
        OptionField("relations", "Relations to keep", "text", "", group=group, remember=False,
                    help="Ids of the inferred relations to keep, separated by spaces (as Move with Relations and "
                    "the result list them, e.g. coaxial:3,5); empty keeps every relation the model infers. The "
                    "others are released."),
    )


def relation_ids(text) -> list:
    """The relation ids typed in Relations to keep (an id holds commas, so spaces or ';' separate them)."""
    return [part for part in str(text or "").replace(";", " ").split() if part]


def direct_extras(values) -> dict:
    """`name`, `maintain_relations` and `relations` of the form, defaults left out."""
    out = {}
    name = str(values.get("name") or "").strip()
    if name:
        out["name"] = name
    if "maintain_relations" in values and not values["maintain_relations"]:
        if relation_ids(values.get("relations")):
            raise ValueError(tr("Relations to keep: tick Keep relations, or empty the box"))
        out["maintain_relations"] = False
    elif relation_ids(values.get("relations")):
        out["relations"] = relation_ids(values.get("relations"))
    return out


def face_params(base, faces, values, *keys) -> dict:
    """BUG-3418: a face edit's request: *base*, the faces (or seed + intent), the form's *keys*, and the shared
    name / relations options (defaults left out)."""
    out = {"base": base, **grow_params(values, faces)}
    for key in keys:
        out[key] = values[key]
    out.update(direct_extras(values))
    return out


def refuse_extras(values, where):
    """ValueError when a shared option is set on a path (*where*) that does not take it: never dropped silently."""
    used = []
    if GROW_SELECTION.get(str(values.get("intent") or "Picked faces")) is not None:
        used.append(tr("Grow selection"))
    extras = direct_extras(values)
    if "name" in extras:
        used.append(tr("Name"))
    if "maintain_relations" in extras or "relations" in extras:
        used.append(tr("Keep relations"))
    if second_side(values) is not None:
        used.append(tr("Second side length"))
    if used:
        raise ValueError(tr("%s: not taken by %s; set it back to its default") % (", ".join(used), where))


def second_side_field():
    """AFU (BUG-3195): DIRECT.PULL.SKETCH_REGION's `length2`, the second side of a two-sided pull of a sketch region."""
    from .options_host import OptionField

    return OptionField("length2", "Second side length", "length", 0.0, minimum=0.0, group="Advanced", remember=False,
                       help="Pull the region this far to the other side of the sketch as well (a two-sided pad, "
                       "Result Modify); 0 pulls one side only")


def second_side(values):
    """The Second side length of the form, or None when it is 0 (one side)."""
    length2 = values.get("length2")
    if length2 is None or abs(float(getattr(length2, "value", length2))) <= 1e-12:
        return None
    return length2


def sketch_region_params(values, base) -> dict:
    """The Pull form of a sketch region (Distance, Result, options, Draft, Name, Second side length) ->
    DIRECT.PULL.SKETCH_REGION parameters. ``values`` are already through ``pull_flipped`` with the Result token.

    A Second side length makes it a two-sided pad (`end_condition='two_sides'`, `length2`), which the facade
    builds as CAD.PAD does: Result must be Modify (the pad joins the sketch's body), and Both sides, Through all
    and Wall thickness are refused with the reason rather than dropped. A negative distance is `reversed`."""
    from .commands import _pull_option_params

    extra = _pull_option_params(values)
    draft = values.get("draft")
    taper = draft if draft is not None and abs(float(getattr(draft, "value", draft))) > 1e-12 else None
    length2 = second_side(values)
    if length2 is None:
        payload = {"base": base, "distance": values["distance"]}
        payload.update({key: values[key] for key in ("result_policy", "target_body", "component_name")})
        payload.update(extra)
        if taper is not None:
            payload["taper"] = taper
        payload.update(_named(values))
        return payload
    clashes = [tr(label) for key, label in (("symmetric", "Both sides"), ("through_all", "Through all"),
                                            ("thickness", "Wall thickness")) if key in extra]
    if values.get("result_policy") != "modify":
        clashes.append(tr("a Result other than Modify"))
    if clashes:
        raise ValueError(tr("Second side length makes a two-sided pad and does not combine with %s: clear it, or set "
                            "Second side length to 0") % ", ".join(clashes))
    distance = values["distance"]
    number = float(getattr(distance, "value", distance))
    if abs(number) <= 1e-12:
        raise ValueError(tr("Second side length: set the Distance of the first side too"))
    payload = {"base": base, "end_condition": "two_sides",
               "distance": Quantity(abs(number), distance.unit) if hasattr(distance, "unit") else abs(number),
               "length2": length2}
    if number < 0:
        payload["reversed"] = True
    if "direction" in extra:
        payload["direction"] = extra["direction"]
    if taper is not None:
        payload["taper"] = taper
    payload.update(_named(values))
    return payload


# ------------------------------------------------------------------ combine
#
# 7.5's Combine tool. Two bodies in selection order: the one that survives as
# the result's base first, the tool second. The operands are kept as children of
# the result and hidden, not deleted -- 3.9's "auditable document features
# rather than irreversibly replacing the model" -- and the tooltips say so,
# because a user who expects the tool body back needs to know where it went.


class _NBodyCommand(_SelectionCommand):
    """A Combine entry point: the base body, then one tool body (Intersect) or one or more (Merge, Subtract).

    PLAN-016 4.2.1. Three or more bodies are offered for Merge and Subtract only. Intersect of
    three or more is absent: a chain of two-body intersections did not match the single boolean
    on every measured fixture (Test/multisel_native_check.py), and OCCT has no single N-way common.
    """

    required_selection = 2
    selection_hint = "the base body, then the tool body"
    #: How many bodies this entry point takes at most; None means any number of tools.
    most_bodies = None

    def _selected(self):
        if self.most_bodies is None:
            from . import commands as _commands  # the selection the base class reads (and tests patch)

            count = len(_commands.FoamGui.Selection.getSelection())
            if count > 2:
                self.required_selection = count  # three or more bodies: the base check passes any count
                try:
                    return super()._selected()
                finally:
                    del self.required_selection
        return super()._selected()


class _TwoBodyCommand(_SelectionCommand):
    """Preview a two-body edit and commit only after an explicit Done."""

    required_selection = 2
    selection_hint = "the base body, then the tool body"

    #: Split Body without a cutter separates a multi-solid body into one body per solid (DIRECT.SPLIT.BODY).
    tool_optional = False
    #: What the cutter may be, as the facade's ``tool`` takes it: a body, a sheet or a datum plane object.
    cutter_help = "The body, sheet or datum plane that cuts it, picked in the view"

    def _picked_objects(self):  # pragma: no cover - requires a GUI session
        return FoamGui.Selection.getSelection()

    def Activated(self):  # pragma: no cover - requires a GUI session
        # A2-06 / A2-02: the body and the cutter are pick boxes, filled from the selection in pick order and
        # re-pickable while the tool is open; one picked body opens the form with the cutter box to fill.
        selection = self._picked_objects()
        if not selection:
            if _arm_tool(self):
                return
            user_error(tr("[FoamCAD] %s: select %s\n") % (tr(self.menu_text), tr(self.selection_hint)))
            return
        from .options_host import show_options

        names = [obj.Name for obj in selection]
        if len(names) > 2:
            # PLAN-027 B (BUG-3952): a third pick silently became the cutter face; the tool takes one body and
            # one cutter, so the rest are refused by name
            picks = _pick_set()
            refuse_unused(self.menu_text, picks, picks.others(names[:2]),
                          tr("%s takes one body, then one cutter") % tr(self.menu_text),
                          "Run it on each body in turn")
            return
        # 3-A: a face picked on the cutter fills Cutter face (tool_face)
        picked = FoamGui.Selection.getSelectionEx() if len(names) > 1 and hasattr(FoamGui, "Selection") else ()
        # BUG-4318: a pick on a component whose part is in another file resolves to that file's feature ("Chamfer"
        # for BodyLink); the boxes name the component of this document, as the commit does (component_base)
        shown = component_names(names, FoamApp.ActiveDocument, FoamGui.Selection.getSelectionEx("", 0)) \
            if hasattr(FoamGui, "Selection") else names
        face = next(("%s.%s" % (shown[1], sub) for entry in picked
                     if entry.Object.Name == names[1]
                     for sub in entry.SubElementNames if str(sub).startswith("Face")), "")
        show_options(
            "Split", self.menu_text, two_body_fields(self, shown, tool_face=face),
            lambda values: invoke(self.operation_id, **two_body_request(self, values)),
            preview=lambda values: preview(self.operation_id, **two_body_request(self, values)),
            instructions=(
                tr("Pick the body, then the cutter. %sPreview shows every resulting piece; Done commits one undo "
                "step.") % (tr("Leave the cutter empty to separate the body's solids. ") if self.tool_optional else "")
            ),
            prompt=(tr("Pick the body, then the cutter; no cutter separates its solids.") if self.tool_optional
                    else tr("Pick the body, then the cutter.")),
        )


#: Split Body's Keep choice (label -> DIRECT.SPLIT.BODY `keep`); 2A: first = away from the cutter's normal.
SPLIT_KEEP = {"Both pieces": "both", "Side away from the cutter normal": "first",
              "Side of the cutter normal": "second"}


def declared_split_keys(operation):
    """The A2-06 cutter options the facade declares for ``operation`` (2A: tool_face, extend, keep).

    The panel offers only declared keys, so no control is shown before the kernel takes it."""
    from foamcad.facade.param_spec import SPEC  # noqa: PLC0415

    return {key for key in ("tool_face", "extend", "keep", "name") if key in SPEC.get(operation, {})}


def component_names(names, document, entries) -> list:
    """BUG-4318: each picked object *names*, named as *document* shows it: a feature inside another file's part
    ("Chamfer") becomes its component ("BodyLink"); `entries` is the unresolved selection (``getSelectionEx("", 0)``)."""
    try:
        from .open_part import component_name  # noqa: PLC0415
    except ImportError:  # FoamCAD's flat module path
        from open_part import component_name  # type: ignore[no-redef]  # noqa: PLC0415
    return [component_name(name, document, entries) or name for name in names]


def two_body_fields(command, names=(), declared=None, tool_face=""):
    """The pick boxes and cutter options of Split Body / Split Face / Imprint (A2-06), seeded in pick order."""
    from .options_host import OptionField

    names = list(names)
    declared = declared_split_keys(command.operation_id) if declared is None else set(declared)
    kinds = ("Body", "Face") if "tool_face" in declared else ("Body",)
    fields = (
        OptionField("base", "Body", "pick", names[0] if names else "", kinds=("Body",), limit=1,
                    help=tr("The body to %s") % inline(command.menu_text)),
        OptionField("tool", "Cutter (optional)" if command.tool_optional else "Cutter", "pick",
                    names[1] if len(names) > 1 else "", kinds=kinds, limit=1,
                    help=tr(command.cutter_help)
                    + (tr(", or a face whose surface cuts") if "tool_face" in declared else "")
                    + (tr(". Empty: one body per solid") if command.tool_optional else "")),
    )
    if "extend" in declared:
        fields += (OptionField("extend", "Extend cutter", "bool", False,
                               help="Extend the cutter through the whole body"),)
    if "tool_face" in declared:  # 3-A (BUG-2759): its own box, as well as a face picked in the Cutter box
        fields += (OptionField("tool_face", "Cutter face (optional)", "pick", tool_face, kinds=("Face",), limit=1,
                               help="Cut with this one face of the cutter only (its surface); empty: the whole "
                               "cutter", takes_unarmed_pick=False),)
    if "keep" in declared:
        fields += (OptionField("keep", "Keep", "choice", "Both pieces", tuple(SPLIT_KEEP),
                               help="Which pieces of the split to keep", remember=False),)
    if "name" in declared:
        fields += (name_field(noun=tr("result")),)
    return fields


def two_body_request(command, values, declared=None):
    """The facade parameters of the boxes; ValueError names the missing pick (shown in the panel)."""
    declared = declared_split_keys(command.operation_id) if declared is None else set(declared)
    base = str(values.get("base") or "").partition(".")[0]
    tool, _, sub = str(values.get("tool") or "").partition(".")
    face_tool, _, face = str(values.get("tool_face") or "").strip().partition(".")
    if face_tool and "tool_face" in declared:  # the Cutter face box names its object and face
        if tool and face_tool != tool:
            raise ValueError(tr("the cutter face must be a face of the cutter %s") % tool)
        if not (face.startswith("Face") and face[4:].isdigit()):
            raise ValueError(tr("Cutter face must be a face (Object.FaceN)"))
        tool, sub = face_tool, face
    if not base:
        raise ValueError(tr("pick the body to %s") % inline(command.menu_text))
    if not tool and not command.tool_optional:
        raise ValueError(tr("pick the cutter"))
    if tool == base:
        raise ValueError(tr("the cutter must be another object than the body"))
    name = str(values.get("name") or "").strip() if "name" in declared else ""
    if not tool:
        return {"base": base, **({"name": name} if name else {})}
    payload = {"base": base, "tool": tool}
    if sub.startswith("Face") and "tool_face" in declared:
        payload["tool_face"] = sub
    if values.get("extend") and "extend" in declared:
        payload["extend"] = True
    keep = SPLIT_KEEP.get(values.get("keep"), "both")
    if keep != "both" and "keep" in declared:
        payload["keep"] = keep
    if name:
        payload["name"] = name
    return payload


#: Combine's operation choice -> (facade operation, PartDesign Boolean type).
_COMBINE_OPERATIONS = {
    "Merge": ("DIRECT.COMBINE.MERGE", "fuse"),
    "Subtract": ("DIRECT.COMBINE.SUBTRACT", "cut"),
    "Intersect": ("DIRECT.COMBINE.INTERSECT", "common"),
}

#: The operations that take three or more bodies (PLAN-016 4.2.1). Merge is one multi-tool fuse; Subtract is a
#: chain of two-body cuts in one CAD.BATCH, measured equal to one cut over all tools on every fixture.
#: Intersect is left out on purpose: its chain differed from the single boolean on the small-lens fixture.
MULTI_COMBINE_OPERATIONS = ("Merge", "Subtract")


def all_in_bodies(objects) -> bool:
    """D24 (BUG-3726): "Merge as PartDesign Body" starts ticked only when EVERY pick is a PartDesign Body or inside
    one; a mixed pick (a Body and a plain solid) defaults to plain Combine, which wraps nothing in a new Body."""
    def in_body(obj):
        parent = obj.getParentGeoFeatureGroup()
        return obj.TypeId == "PartDesign::Body" or (parent is not None and parent.TypeId == "PartDesign::Body")
    return bool(objects) and all(in_body(obj) for obj in objects)


#: BUG-4587 (PLAN-030 2): a body a Subtract consumed is hidden under its result, out of reach of a view pick; the
#: Structure tree still picks it, and a second cut by it keeps both results parametric on that one body.
REUSED_CUTTER_HINT = ("A body already used as a cutter is hidden under its result: expand the result in the "
                      "Structure tree and click the body there to use it again; every result made with it "
                      "follows its edits")


def combine_fields(preset, refine_default, in_body, tool_names=(), base=None, tool=None):
    """Combine's panel: Operation (opened on *preset*), then the old Fuse options.

    STALE-TOOLS row 36: Fuse / Cut / Intersect left the ribbon, so their
    Refine, Merge gap, Swap operands and PartDesign-body fields live here.

    With *tool_names* beyond the first (three or more bodies selected) the panel offers Merge and
    Subtract only, lists every tool body, and drops Swap operands and the Intersect regions.
    With *base* and *tool* (two bodies) the panel shows them in Base body / Tool body pick boxes (BUG-3573).
    """
    from .options_host import OptionField

    if len(tool_names) > 1:
        return (
            OptionField("operation", "Operation", "choice", preset, MULTI_COMBINE_OPERATIONS),
            # A2-02: the tool bodies are a whole-body pick box; click a listed body to leave it out.
            OptionField("tools", "Tool bodies", "pick", tuple(tool_names), kinds=("Body",),
                        help="The bodies merged into, or subtracted from, the base body, in order. "
                             "Click a listed body to leave it out, or pick another to add it. "
                             + REUSED_CUTTER_HINT),
            OptionField("refine", "Refine result", "bool", bool(refine_default),
                        help="Merge coplanar faces left by the boolean"),
            OptionField("merge_gap", "Merge gap", "length", 0.0, minimum=0.0,
                        help="Treat faces closer than this as touching, so no thin "
                             "sliver stays attached to the result (0 = off)"),
            OptionField("body_merge", "Merge as PartDesign Body", "bool", bool(in_body),
                        help="Combine into the first Body with a PartDesign Boolean; "
                             "the other Bodies stay editable and hidden"),
            OptionField("suggest_walls", "Name walls from tool bodies", "bool", False),
            name_field(noun=tr("result")),  # BUG-3418
        )
    # BUG-3573: which body is base and which is tool was only implied by the selection order.
    picks = () if base is None or tool is None else (
        OptionField("base", "Base body", "pick", base, kinds=("Body",), limit=1,
                    help="The body kept: Subtract removes the tool body from it. Pick another body to replace it"),
        OptionField("tool", "Tool body", "pick", tool, kinds=("Body",), limit=1,
                    help="The body merged into, subtracted from, or intersected with the base body. "
                         "Pick another body to replace it. " + REUSED_CUTTER_HINT),
    )
    return (
        OptionField("operation", "Operation", "choice", preset, tuple(_COMBINE_OPERATIONS)),
        *picks,
        OptionField("refine", "Refine result", "bool", bool(refine_default),
                    help="Merge coplanar faces left by the boolean"),
        # ISSUE-40: 0 is the stock boolean; a gap closes attached slivers.
        OptionField("merge_gap", "Merge gap", "length", 0.0, minimum=0.0,
                    help="Treat faces closer than this as touching, so no thin "
                         "sliver stays attached to the result (0 = off)"),
        # BUG-4313: ticking it exchanges what the Base body / Tool body boxes show; never carried to the next
        # use, where it would stand ticked over boxes in pick order.
        OptionField("swap", "Swap operands", "bool", False, remember=False,
                    help="Use the tool body as the base, and the base as the tool "
                         "(matters for Subtract; Merge and Intersect are symmetric)"),
        # IA-A-04: merging Bodies is a PartDesign Boolean inside the first Body.
        OptionField("body_merge", "Merge as PartDesign Body", "bool", bool(in_body),
                    help="Combine into the first Body with a PartDesign Boolean; "
                         "the other Body stays editable and hidden"),
        OptionField("suggest_walls", "Name walls from tool bodies", "bool", False),
        # FT-14: the three regions of two overlapping bodies, each kept or dropped (Intersect only).
        OptionField("keep_overlap", "Keep overlap", "bool", True, group="Intersect regions",
                    help="The material both bodies share"),
        OptionField("keep_first", "Keep first only", "bool", False, group="Intersect regions",
                    help="The material only the base body holds"),
        OptionField("keep_second", "Keep second only", "bool", False, group="Intersect regions",
                    help="The material only the tool body holds"),
        name_field(noun=tr("result")),  # BUG-3418
    )


def _with_name(params, values):
    """BUG-3418: the panel's Name on a combine request; blank keeps the op's default name."""
    name = str(values.get("name", "") or "").strip()
    if name:
        params["name"] = name
    return params


def _field_error(name, text):
    """A1-13 / A2-30: a refusal about one field, shown beside it (2B ``options_host.FieldError``)."""
    try:
        from .options_host import FieldError  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        from options_host import FieldError  # type: ignore
    return FieldError(name, text)


def parse_tool_names(text, base, known):
    """The tool-body names of the Combine panel's list (a pick tuple or typed text), checked against *known*."""
    items = text if isinstance(text, (list, tuple)) else str(text).replace(";", ",").split(",")
    wanted = [str(item).strip() for item in items if str(item).strip()]
    if not wanted:
        raise _field_error("tools", tr("Tool bodies: name at least one body to combine with {base}").format(base=base))
    names = []
    for item in wanted:
        name = known.get(item)
        if name is None:
            raise _field_error("tools", tr("Tool bodies: {item!r} is not an object in this document").format(item=item))
        if name == base:
            raise _field_error("tools",
                               tr("Tool bodies: {item} is the base body; it cannot also be a tool").format(item=item))
        if name not in names:
            names.append(name)
    return names


def combine_requests(values, base, tools):
    """``[(operation_id, params), ...]`` for one Combine panel state over a base and one or more tools; pure.

    One tool is ``combine_request``. Several tools: Merge is one multi-tool operation; Subtract is a
    chain of two-body cuts (base minus tool 1, that result minus tool 2 ...), run as one CAD.BATCH;
    "Merge as PartDesign Body" takes the whole list in one CAD.BODY.MERGE. Intersect of several is
    refused (see MULTI_COMBINE_OPERATIONS).
    """
    tools = list(tools)
    if len(tools) == 1:
        return [combine_request(values, base, tools[0])]
    chosen = values["operation"]
    if chosen not in MULTI_COMBINE_OPERATIONS:
        raise ValueError(tr("%s of three or more bodies is not available; combine two at a time") % chosen)
    operation, kind = _COMBINE_OPERATIONS[chosen]
    if values.get("body_merge"):
        return [("CAD.BODY.MERGE", _with_name({"base": base, "tools": tools, "type": kind}, values))]
    refine = bool(values.get("refine", True))
    gap = values.get("merge_gap")
    extra = {"merge_gap": gap} if float(getattr(gap, "value", gap) or 0.0) > 0.0 else {}
    if kind == "fuse":
        return [(operation, _with_name(dict({"base": base, "tool": tools[0], "tools": tools, "refine": refine},
                                            **extra), values))]
    from foamcad.agent.codec import OutputRef  # noqa: PLC0415 - the facade's step reference

    chain, previous = [], base
    for number, tool in enumerate(tools, 1):
        chain.append((operation, dict({"base": previous, "tool": tool, "refine": refine}, **extra)))
        previous = OutputRef("s%d" % number)
    _with_name(chain[-1][1], values)  # the name is the final result's
    return chain


def _combine_pick(values, key, default):
    """The body a Combine pick box names (``"Body"`` or ``"Body.Face3"``), else *default*; refused when emptied."""
    if key not in values:
        return default
    name = str(values.get(key) or "").strip().split(".")[0]
    if not name:
        label = {"base": tr("Base body"), "tool": tr("Tool body")}[key]
        raise _field_error(key, tr("{label}: pick a body").format(label=label))
    return name


def combine_request(values, base, tool):
    """``(operation_id, params)`` for one Combine panel state; pure."""
    operation, kind = _COMBINE_OPERATIONS[values["operation"]]
    base, tool = _combine_pick(values, "base", base), _combine_pick(values, "tool", tool)  # BUG-3573
    if base == tool:
        raise _field_error("tool", tr("Tool body: {name} is the base body; pick another body").format(name=tool))
    # BUG-4313: with the Base body / Tool body boxes the tick has already exchanged them; the boxes are the order.
    swap = bool(values.get("swap")) and not {"base", "tool"} <= set(values)
    if swap:
        base, tool = tool, base
    if values.get("body_merge"):
        return "CAD.BODY.MERGE", _with_name({"base": base, "tools": [tool], "type": kind}, values)
    params = _with_name({"base": base, "tool": tool, "refine": bool(values.get("refine", True))}, values)
    gap = values.get("merge_gap")
    if float(getattr(gap, "value", gap) or 0.0) > 0.0:
        params["merge_gap"] = gap
    if kind == "common":
        swapped = {"first_only": "second_only", "second_only": "first_only"} if swap else {}
        regions = [swapped.get(name, name) for key, name in (
            ("keep_overlap", "overlap"), ("keep_first", "first_only"), ("keep_second", "second_only"))
            if values.get(key, key == "keep_overlap")]
        if regions != ["overlap"]:
            params["regions"] = regions
    return operation, params


#: BUG-3606/3676: a plain click in the tree replaces the selection; the panel says how to add the tool body.
COMBINE_ORDER_HINT = ("Selection order is base body, then tool body. Ctrl+click adds a body, in the view or the "
                      "Structure tree; a plain click replaces the pick.")
#: BUG-3605: a union of hollow bodies keeps each wall across the other's bore, as in SolidWorks and SpaceClaim.
COMBINE_HOLLOW_HINT = ("Merge is a union: hollow bodies keep their walls where they overlap. To open the bores "
                       "of a manifold, Subtract the bore bodies afterwards.")


def combine_instructions(base, tool_names):
    """The Combine panel's instructions for a base and its tool bodies; pure."""
    if len(tool_names) > 1:
        head = (tr("Base: %s. Tools: %s. Merge or Subtract the tools in one undo step; preview is "
                "available for two bodies.") % (base, ", ".join(tool_names)))
    else:
        head = tr(COMBINE_ORDER_HINT)  # BUG-3606/3676 (B3) with BUG-3605's hollow-body note (D5)
    return "%s %s" % (head, tr(COMBINE_HOLLOW_HINT))


def combine_prompt(base, tool_names):
    """The Combine panel's one visible line (PLAN-034 E0); ``combine_instructions`` is its hover text."""
    if len(tool_names) > 1:
        return tr("Choose Merge or Subtract for the tools on {base}.").format(base=base)
    return tr("Pick the base body, then the tool body.")


def swap_flips_boxes(dock):
    """BUG-4313: ticking (or clearing) Swap operands exchanges the Base body and Tool body boxes, so the panel
    shows the order the operation runs in; the swap used to happen only in the request, under unchanged boxes."""
    fields = getattr(dock, "_foamcad_fields", {})
    if not {"swap", "base", "tool"} <= set(fields):
        return
    base, tool = fields["base"][0], fields["tool"][0]

    def flip(*_):
        text = base.text()
        base.setText(tool.text())
        tool.setText(text)

    fields["swap"][0].toggled.connect(flip)


def _activate_combine(command):  # pragma: no cover - requires a GUI session
    """Open the one Combine panel, preset to *command*'s operation."""
    selection = command._selected()
    if not selection:
        return
    from .options_host import show_options

    base, tool = selection[0].Name, selection[1].Name
    tool_names = [obj.Name for obj in selection[1:]]
    many = len(tool_names) > 1
    refine = FoamApp.ParamGet(
        "User parameter:BaseApp/Preferences/Mod/Part/Boolean"
    ).GetBool("RefineModel", True)
    in_body = all_in_bodies(selection)  # D24 (BUG-3726)
    fields = combine_fields(command.preset, refine, in_body, tool_names if many else (),
                            *(() if many else (base, tool)))

    def requests(values):
        if many:
            known = {}
            for obj in FoamApp.ActiveDocument.Objects:
                known.setdefault(obj.Label, obj.Name)
            known.update({obj.Name: obj.Name for obj in FoamApp.ActiveDocument.Objects})
            return combine_requests(values, base, parse_tool_names(values["tools"], base, known))
        return [combine_request(values, base, tool)]

    def run(values, dispatcher):
        items = requests(values)
        if dispatcher is invoke and values.get("suggest_walls"):
            # 2D.2: the combine runs in a worker; the suggestions are asked for, and shown, when it ends.
            def suggested(suggestions):
                from .commands import show_result_in_inspect

                show_result_in_inspect(
                    "Combine wall-name suggestions", suggestions,
                    "Advisory only; accept names deliberately in Named Regions.",
                )

            doc = FoamApp.ActiveDocument

            def combined(result):
                if (result is not None and result.succeeded and result.created
                        and doc is FoamApp.ActiveDocument):   # F-17-1: `invoke` takes the active one
                    invoke("SEM.SUGGEST_NAMES", then=suggested, target=result.created[-1].identifier, limit=50)

            dispatcher = lambda operation, **params: invoke(operation, then=combined, **params)  # noqa: E731
        if len(items) == 1:
            operation, params = items[0]
            result = dispatcher(operation, **params)
        else:
            result = dispatcher("CAD.BATCH", steps=batch_steps(items))
        return result

    dock = show_options(
        "Combine", "Combine", fields,
        lambda values: run(values, invoke),
        preview=None if many else (lambda values: run(values, preview)),
        instructions=combine_instructions(base, tool_names),
        prompt=combine_prompt(base, tool_names),
    )
    # BUG-2569: the panel for three or more bodies has no Intersect, so it builds no region switches to show.
    if dock is not None and not many:
        swap_flips_boxes(dock)  # BUG-4313
        operation_box = dock._foamcad_fields["operation"][0]

        def show_regions(*_):
            # The region switches are Intersect's; Merge and Subtract have one result.
            for name in ("keep_overlap", "keep_first", "keep_second"):
                dock._foamcad_show_field(name, operation_box.currentText() == "Intersect")

        operation_box.currentIndexChanged.connect(show_regions)
        show_regions()


class CombineMerge(_NBodyCommand):
    operation_id = "DIRECT.COMBINE.MERGE"
    menu_text = "Combine"
    tool_tip = "Combine two bodies: merge, subtract or intersect"
    #: The panel's Operation when this command opens it.
    preset = "Merge"

    def Activated(self):  # pragma: no cover - requires a GUI session
        _activate_combine(self)


class CombineSubtract(_NBodyCommand):
    operation_id = "DIRECT.COMBINE.SUBTRACT"
    menu_text = "Subtract"
    tool_tip = (
        "Remove the second selected body from the first. Order matters: select "
        "the body to keep, then the body to remove. Both are consumed into the "
        "result and hidden; neither is deleted. With three or more bodies selected, "
        "every body after the first is removed from it."
    )
    preset = "Subtract"

    def Activated(self):  # pragma: no cover - requires a GUI session
        _activate_combine(self)


class CombineIntersect(_NBodyCommand):
    operation_id = "DIRECT.COMBINE.INTERSECT"
    menu_text = "Intersect"
    tool_tip = (
        "Keep only the material the two selected bodies share. Everything "
        "outside the overlap is removed from the result."
    )
    preset = "Intersect"
    most_bodies = 2

    def Activated(self):  # pragma: no cover - requires a GUI session
        _activate_combine(self)


class SplitBody(_TwoBodyCommand):
    operation_id = "DIRECT.SPLIT.BODY"
    selection_hint = "the body to split, then the tool body"
    menu_text = "Split Body"
    tool_optional = True  # A2-06: no cutter separates a multi-solid body (facade default)
    tool_tip = (
        "Divide the first selected body with the second. Every resulting "
        "region is returned; none is chosen for you. The tool must pass right "
        "through the body or the split is refused."
    )


class SplitFace(_TwoBodyCommand):
    operation_id = "DIRECT.SPLIT.FACE"
    selection_hint = "the body to split, then the tool body"
    menu_text = "Split Face"
    tool_tip = (
        "Imprint the second selected body's intersection onto the first as new "
        "face boundaries. A split face divides the faces a named region is "
        "built from, so the region's membership may need reviewing (12.14)."
    )


class Imprint(_TwoBodyCommand):
    operation_id = "DIRECT.IMPRINT"
    selection_hint = "the body to imprint, then the tool body"
    menu_text = "Imprint"
    tool_tip = (
        "Imprint the second selected body's intersection edges onto the first. "
        "Adds edges only: if the operation would move material it is refused, "
        "and if the bodies do not intersect it says so."
    )


# --------------------------------------------------------------------- move


_NO_UP_TO = "(none)"


def shown_names(document, skip, attribute):
    """BUG-3563: names of *document*'s objects with *attribute* that are shown, without *skip*: a fuse's inputs,
    helper curves and origin axes are hidden, and Move's Reference and Up to lists do not offer them."""
    return tuple(o.Name for o in document.Objects if o is not skip and hasattr(o, attribute)
                 and getattr(getattr(o, "ViewObject", None), "Visibility", True))


def _pivot_points(obj, subelements):  # pragma: no cover - requires a GUI session
    """Pivot name -> target-local point, for the Move pivot choice (TI-A-24)."""
    points = {"Origin": FoamApp.Vector()}
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return points
    inverse = obj.Placement.inverse()  # Shape is in the parent frame
    from foamcad.cad.pick_anchor import shape_box  # noqa: PLC0415 - BUG-2349: remembered per shape
    box = shape_box(shape)
    points["Centre"] = inverse.multVec(box.Center)
    points["Bottom centre"] = inverse.multVec(FoamApp.Vector(box.Center.x, box.Center.y, box.ZMin))
    for name in subelements:
        try:
            element = shape.getElement(name)
        except Exception:  # noqa: BLE001 - a stale name is simply not offered
            continue
        point = element.Point if name.startswith("Vertex") else element.CenterOfMass
        points["Selected " + name] = inverse.multVec(point)
    return points


class _PlacementCommand(_SelectionCommand):
    """A direct operation that repositions one selected object.

    Selection: the first object moves. A sub-element picked on it offers a
    pivot; an element or object picked second is the Up to target.
    """

    required_selection = None

    def Activated(self):  # pragma: no cover - requires a GUI session
        from .commands import reference_choices, selected_datum
        if selected_datum() is not None:  # a datum is edited, not placed
            return FoamGui.runCommand("FoamCAD_EditDatum")
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options
        obj = selection[0]
        if not hasattr(obj, "Placement"):  # BUG-5138: a Mirror or pattern group has no place of its own to move
            user_warning(tr("[FoamCAD] Move: {name} is a group; pick one of its bodies.\n").format(name=obj.Label))
            return
        entries = FoamGui.Selection.getSelectionEx()
        # PLAN-027 B (BUG-3780): a second body picked whole is not an Up to target (the body jumped onto it on
        # a bare Enter, and a third was ignored); Move places one body, so the others are refused by name.
        picks = _pick_set()
        whole = [name for name in picks.with_kind("Body") if name != obj.Name]
        if whole:
            refuse_unused(self.menu_text, picks, whole, one_body_reason(self.menu_text),
                          "Move each body in turn; to use another body as the Up to target, pick a vertex, edge "
                          "or face of it")
            return
        own_subs = [str(n) for e in entries if e.Object is obj for n in e.SubElementNames]
        picked_up_to = [e.Object.Name + ("." + str(n) if n else "")
                        for e in entries if e.Object is not obj
                        for n in (e.SubElementNames or ("",))]
        pivots = _pivot_points(obj, own_subs)
        up_to_choices = (_NO_UP_TO, *picked_up_to, *(
            name for name in shown_names(obj.Document, obj, "Shape") if name not in picked_up_to))
        position = obj.Placement.Base
        # D1 (BUG-3560): the copy box stays above the fold
        fields = (OptionField('copy', 'Move a copy (keep original)', 'bool', False, remember=False),)
        # BUG-3684: these place the pivot; they are not a distance to move by
        fields += tuple(OptionField('position_' + key.lower(), tr('Position') + ' ' + key, default=value,
                                    help='Where the pivot goes in the chosen frame, not a distance to move by')
                       for key, value in zip(_AXES, (position.x, position.y, position.z)))
        fields += (OptionField('rotation', 'Rotate by', 'angle', 0),
                   OptionField('axis', 'About axis', 'choice', 'Z', _AXES, remember=False))
        # Frame and pivot are DIRECT.MOVE.BODY's too: both run assembly_place.
        fields += (OptionField('frame', 'Frame', 'choice', 'Local',
                               ('Local', 'World', 'Reference'), remember=False),
                   OptionField('reference', 'Reference object', 'choice', '', reference_choices(obj),
                               help='Object origin and axes used by Reference frame', remember=False))
        fields += tuple(OptionField('anchor_' + key.lower(), tr('Anchor offset') + ' ' + key,
                                    default=0, help='Target-local pivot offset from its origin')
                        for key in _AXES)
        # TI-A-24: pivot pick, copy, and up-to.
        fields += (
            OptionField('pivot', 'Pivot', 'choice',
                        next((n for n in pivots if n.startswith('Selected')), 'Origin'),
                        tuple(pivots),
                        help='Point the move and rotation act on; fills Anchor offset', remember=False),
            OptionField('count', 'Copies', 'int', 1, minimum=1, maximum=1000, group='Advanced',
                        help='Each copy is one further step of the same move'),
            OptionField('up_to', 'Up to', 'choice',
                        picked_up_to[0] if picked_up_to else _NO_UP_TO, up_to_choices,
                        group='Advanced',
                        help='Translate until the pivot reaches this vertex, edge/face centre or object centre',
                        remember=False),
            OptionField('up_to_axis', 'Up to along', 'choice', 'Free', ('Free', 'X', 'Y', 'Z'),
                        group='Advanced', help='Free, or only along one world axis', remember=False),
            # 3-A (key ledger): relative_rotation; ticked turns the current orientation, as before
            OptionField('relative_rotation', 'Rotate from current orientation', 'bool', True, group='Advanced',
                        remember=False,
                        help='Ticked: Rotate by turns the current orientation about the axis. Unticked: it sets '
                        'the absolute orientation in the frame'),
        )

        def run(values, dispatcher):
            params = {'position': [values['position_' + key.lower()] for key in _AXES]}
            if values['rotation'].value or not values.get('relative_rotation', True):
                params.update(rotation=values['rotation'], axis=values['axis'],
                              relative_rotation=bool(values.get('relative_rotation', True)))
            if 'frame' in values:
                params['frame'] = values['frame']
                if values['frame'] == 'Reference':
                    params['reference'] = values['reference']
                params['anchor'] = [values['anchor_' + key.lower()] for key in _AXES]
            if values['copy']:
                params.update(copy=True, count=values['count'])
            if values['up_to'] != _NO_UP_TO:
                name, _, sub = values['up_to'].partition('.')
                params.update(up_to=name, up_to_sub=sub, up_to_axis=values['up_to_axis'])
            return dispatcher(self.operation_id, base=obj.Name, **params)
        dock = show_options('Move', self.menu_text, fields,
                            lambda values: run(values, invoke),
                            preview=lambda values: run(values, preview),
                            instructions=(
                                tr('Pick a Pivot (or a vertex/face with the body) and a frame; '
                                'XYZ places that pivot in the chosen frame. Tick Move a copy, or hold Ctrl '
                                'as you start dragging, to keep the original; Advanced has copy count and Up to. '
                                'Drag an axis or enter exact values, then Done.')
                            ),
                            prompt=tr("Drag an axis or type exact values to place the body."))
        if dock is not None:
            _bind_pivot(dock, obj, pivots)


def _bind_pivot(dock, obj, pivots):  # pragma: no cover - requires a GUI session
    """Keep Position = where the pivot is now whenever the pivot or frame changes.

    Without this a new anchor offset or frame reads the old Position as the
    pivot's target and the body jumps; the pivot would only be usable after
    working out its coordinates by hand.
    """
    fields = dock._foamcad_fields
    anchors = [fields['anchor_' + key.lower()][0] for key in _AXES]
    sync_position = bind_frame(dock, obj)

    def apply_pivot(*_):
        point = pivots.get(fields['pivot'][0].currentText())
        if point is None:
            return
        for widget in anchors:
            widget.blockSignals(True)
        for widget, value in zip(anchors, (point.x, point.y, point.z)):
            widget.setValue(value)
        for widget in anchors:
            widget.blockSignals(False)
        sync_position()

    fields['pivot'][0].currentIndexChanged.connect(apply_pivot)
    # BUG-4210: Reset put Position and the anchor offsets back to the values read before the pivot was applied (the
    # body's origin, or where it stood before an earlier commit of this open tool), so they no longer named where
    # the pivot is and the next typed value moved the body by the difference as well
    dock._foamcad_after_reset = apply_pivot
    count = fields['count'][0]
    fields['copy'][0].toggled.connect(count.setEnabled)
    count.setEnabled(False)
    apply_pivot()


def move_base(target, obj, component) -> str:
    """BUG-4094: the object Move Face's Body / Component target moves. A face picked on a component resolves to the
    part's own feature ('PolarPattern001' of the part's file), so Component names the component the pick passed
    through (`open_part.picked_component`), not that feature."""
    if target != "Component":
        return picked_base(obj, component)
    if component is None:
        raise ValueError(tr("Target Component: the picked face is not on an assembly component; pick a face of a "
                            "component, or choose Target Body"))
    return component.Name


def picked_base(obj, component) -> str:
    """BUG-4118: the `base` of a face edit picked on a component whose part is in another file. `obj` is then the
    part's feature ('Hole' of the hinge's file), a name the assembly does not have, and by Done the selection that
    `invoke` maps it back with is gone ("No object named 'Hole'"). Send the component: the facade refuses it by name
    and says to use Open Part."""
    if component is not None and getattr(obj, "Document", None) is not getattr(component, "Document", None):
        return component.Name
    return obj.Name


def bind_frame(dock, obj):
    """Keep Position = where the anchor is now in the chosen frame whenever Frame, Reference object or an Anchor
    offset changes; returns the resync. Move Body (`_bind_pivot`) and Move Face's Target = Body (BUG-3987: it
    sent the body's Placement.Base whatever the frame, so Frame = Reference and Done moved the body).

    `obj` may be a callable returning the object (BUG-4094: Move Face moves the face's component or its body)."""
    from foamcad.cad.reference_frames import anchor_in_frame, frame_placement, world_placement
    target = obj if callable(obj) else (lambda: obj)
    fields = dock._foamcad_fields
    anchors = [fields['anchor_' + key.lower()][0] for key in _AXES]
    positions = [fields['position_' + key.lower()][0] for key in _AXES]
    last_anchor = [None]

    def anchor_edited():
        # BUG-3560: Tab through the offsets ends their editing too; only a changed offset moves the pivot, else
        # the typed Position was put back where the pivot is.
        if tuple(w.value() for w in anchors) != last_anchor[0]:
            sync_position()

    def sync_position(*_):
        last_anchor[0] = tuple(w.value() for w in anchors)
        obj = target()
        frame = fields['frame'][0].currentText()
        reference = obj.Document.getObject(fields['reference'][0].currentText() or '')
        try:
            pose = frame_placement(obj, frame, reference, FoamApp.Placement,
                                   FoamApp.Vector, FoamApp.Rotation)
        except ValueError:
            return  # Reference frame without a reference yet
        anchor = FoamApp.Vector(*(w.value() for w in anchors))
        point = anchor_in_frame(world_placement(obj), pose, anchor)
        for widget, value in zip(positions, (point.x, point.y, point.z)):
            widget.setValue(value)

    last_anchor[0] = tuple(w.value() for w in anchors)  # a Tab through untouched offsets keeps a typed Position
    for widget in anchors:
        widget.editingFinished.connect(anchor_edited)
    fields['frame'][0].currentIndexChanged.connect(sync_position)
    fields['reference'][0].currentIndexChanged.connect(sync_position)
    return sync_position


class MoveBody(_PlacementCommand):
    operation_id = "DIRECT.MOVE.BODY"
    menu_text = "Move Body"
    tool_tip = (
        "Position the selected body. The shape is untouched -- only its "
        "placement changes -- and the placement stays editable afterwards."
    )


class MoveComponent(_PlacementCommand):
    operation_id = "DIRECT.MOVE.COMPONENT"
    menu_text = "Move Component"
    tool_tip = (
        "Position the selected assembly component. The shape is untouched; "
        "only its placement changes."
    )


# --------------------------------------------------------------------- pull


class PullSketchRegion(_SelectionCommand):
    operation_id = "DIRECT.PULL.SKETCH_REGION"
    menu_text = "Pull Sketch Region"
    tool_tip = (
        "Pull the selected closed sketch region into a solid. An open profile "
        "makes a surface."
    )

    #: 7.2's "enter an exact value while dragging" is the dragger's job; this is
    #: the starting length, matching the Model workspace's Pad.
    default_length = Quantity(10.0, "mm")

    def Activated(self):  # pragma: no cover - requires a GUI session
        selection = self._selected()
        if selection:
            from .commands import Pull
            return Pull().Activated()


class PullEdgeRound(_FoamCADCommand):
    operation_id = "DIRECT.PULL.EDGE_ROUND"
    menu_text = "Round Edge"
    tool_tip = (
        "Round the selected edges. Select edges, not the whole body: rounding "
        "every edge of a part is a much larger change than this button offers, "
        "so with nothing picked it refuses rather than guessing."
    )

    default_radius = Quantity(1.0, "mm")

    def Activated(self):  # pragma: no cover - requires a GUI session
        obj, edges = _selected_edges()
        if obj is None:
            if _arm_tool(self):  # P2: arm and wait for an edge pick
                return
            user_error(
                tr("[FoamCAD] %s: select one or more edges\n") % tr(self.menu_text)
            )
            return
        if not edges:
            # The handler's fallback is "every edge", which is a defensible
            # default for a Facade call and a terrible one for a toolbar button.
            user_error(
                tr("[FoamCAD] %s: select edges, not the whole object. Rounding "
                "every edge is available through CAD.FILLET.\n") % tr(self.menu_text)
            )
            return
        from .commands import Pull
        return Pull().Activated()


_ADD_CUT = ("Add", "Cut")


def conical_params(values: dict) -> dict:
    """Options dock values -> DIRECT.PULL.CONICAL params. Cut is a negative distance."""
    distance = values["distance"]
    if values.get("operation") == "Cut":
        distance = Quantity(-abs(distance.value), distance.unit) if hasattr(
            distance, "unit") else -abs(float(distance))
    return {"distance": distance, "taper": values["taper"], **_named(values)}


def _named(values) -> dict:
    """AFU (T071/T072): the Name field as the facade's `name`; empty takes the op's default name."""
    name = str(values.get("name") or "").strip()
    return {"name": name} if name else {}


def revolve_params(values: dict) -> dict:
    """Options dock values -> DIRECT.PULL.REVOLVE params.

    Reverse is a negative angle, the op's own spelling; Add is the default and
    is not sent, so a plain revolve's payload is unchanged.
    """
    angle = values["angle"]
    if values.get("direction") == "Reverse":
        angle = Quantity(-angle.value, angle.unit) if hasattr(angle, "unit") else -float(angle)
    params = {"angle": angle, "axis": values["axis"]}
    if values.get("symmetric"):
        params["symmetric"] = True
    if values.get("operation") == "Cut":
        params["cut"] = True
    params.update(_named(values))
    return params


def sweep_params(values: dict) -> dict:
    """Options dock values -> DIRECT.PULL.SWEEP params."""
    params = {"frenet": bool(values.get("frenet", False))}
    if values.get("operation") == "Cut":
        params["cut"] = True
    params.update(_named(values))
    return params


def _straight_face_edges(shape, faces) -> list:
    """EdgeN names of the straight edges bounding the picked faces, in order.

    The natural revolve axis is an edge of the profile itself; offering those
    first gives a default that is valid wherever the face sits (P2 #17).
    """
    names = []
    for index in faces:
        face = shape.Faces[int(index) - 1]
        for edge in face.Edges:
            if type(edge.Curve).__name__ != "Line":
                continue
            for number, candidate in enumerate(shape.Edges, 1):
                if candidate.isSame(edge):
                    name = "Edge%d" % number
                    if name not in names:
                        names.append(name)
                    break
    return names


class PullConical(_FaceCommand):
    operation_id = "DIRECT.PULL.CONICAL"
    menu_text = "Conical Pull"
    tool_tip = "Pull planar faces through an exact distance and draft angle"
    icon_key = "pullconical"

    def Activated(self):  # pragma: no cover - requires a GUI session
        obj, faces = self._require_faces()
        if obj is None:
            return
        from .options_host import OptionField, show_options

        fields = (
            OptionField("distance", "Distance", default=5.0, minimum=0.0001),
            OptionField("operation", "Operation", "choice", "Add", _ADD_CUT,
                        help="Add a tapered boss, or Cut a tapered pocket"),
            OptionField("taper", "Taper", "angle", 2.0, minimum=-89.0, maximum=89.0),
        ) + grow_fields(faces) + (name_field(),)  # AFU (T071): intent, seed and name

        def params(values):
            return {"base": obj.Name, **grow_params(values, faces), **conical_params(values)}

        show_options(
            "Pull", self.menu_text, fields,
            lambda values: scheduled(invoke, self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            prompt=tr("Type the distance and taper angle."),
        )


class PullRevolve(_FaceCommand):
    operation_id = "DIRECT.PULL.REVOLVE"
    menu_text = "Revolve Pull"
    tool_tip = ("Pull planar faces by revolving them about a straight edge of the "
                "face, or a principal axis through the origin")
    icon_key = "pullrevolve"

    def Activated(self):  # pragma: no cover - requires a GUI session
        obj, faces = self._require_faces()
        if obj is None:
            return
        from .options_host import OptionField, show_options

        edges = _straight_face_edges(obj.Shape, faces)
        axes = tuple(edges) + ("X", "Y", "Z")
        fields = (
            OptionField("angle", "Angle", "angle", 360.0, minimum=0.001, maximum=360.0),
            OptionField("axis", "Axis", "choice", axes[0], axes,
                        help="EdgeN is a straight edge of the picked face (any location); "
                        "X, Y and Z pass through the origin", remember=False),
            OptionField("direction", "Direction", "choice", "Forward", ("Forward", "Reverse"), remember=False),
            OptionField("symmetric", "Symmetric (both sides)", "bool", False),
            OptionField("operation", "Operation", "choice", "Add", _ADD_CUT),
        ) + grow_fields(faces) + (name_field(),)  # AFU (T072): intent, seed and name

        def params(values):
            return {"base": obj.Name, **grow_params(values, faces), **revolve_params(values)}

        show_options(
            "Pull", self.menu_text, fields,
            lambda values: scheduled(invoke, self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            prompt=tr("Choose the axis, then type the angle."),
        )


class PullSweep(_FaceCommand):
    operation_id = "DIRECT.PULL.SWEEP"
    menu_text = "Sweep Pull"
    tool_tip = "Pull the picked faces along the second selected path"
    icon_key = "pullsweep"

    other_picks = None  # the path: the second selected object, read below

    def Activated(self):  # pragma: no cover - requires a GUI session
        obj, faces = self._require_faces()
        selection = FoamGui.Selection.getSelection()
        if obj is None:
            return
        if len(selection) < 2:
            user_error(tr("[FoamCAD] Sweep Pull: select the edited body, then a path\n"))
            return
        path = selection[1].Name
        from .options_host import OptionField, show_options

        fields = (
            OptionField("frenet", "Frenet frame", "bool", False),
            OptionField("operation", "Operation", "choice", "Add", _ADD_CUT),
        ) + grow_fields(faces) + (name_field(),)  # BUG-4789: intent, seed and name, as Revolve Pull

        def params(values):
            return {"base": obj.Name, **grow_params(values, faces), "path": path, **sweep_params(values)}

        show_options(
            "Pull", self.menu_text, fields,
            lambda values: scheduled(invoke, self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            prompt=tr("Choose Add or Cut; the faces follow the picked path."),
        )


# --------------------------------------------------------------------- fill


class FillLoopPatch(_SelectionCommand):
    operation_id = "DIRECT.FILL.LOOP_PATCH"
    menu_text = "Patch Loop"
    tool_tip = (
        "Build a patch across the selected closed edge loop. Continuity with "
        "the surrounding surfaces is not guaranteed on complex loops; the "
        "operation reports when it cannot fill one."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        # 3-A (key ledger): a panel with every DIRECT.FILL.LOOP_PATCH key; Done (Enter) patches, as before.
        selection = self._selected()
        if not selection:
            return
        from .options_host import show_options

        base = selection[0].Name
        dock = show_options(
            "Fill", self.menu_text, loop_patch_fields(),
            lambda values: scheduled(invoke, self.operation_id, **loop_patch_params(base, values)),
            preview=lambda values: preview(self.operation_id, **loop_patch_params(base, values)),
            instructions=(tr("Legacy patches the free-edge loop of the picked object (or its wire). Filling builds a "
                          "Surface::Filling through the Boundary edges, guides and points; Constrained patches 3 or "
                          "4 boundary edges. A setting at 0 keeps the filling default.")),
            auto_apply=True,
            prompt=tr("Choose the method, then pick the boundary edges."),
        )
        if dock is not None:  # AFU (BUG-3191): only the fields the chosen Method reads are shown
            method = dock._foamcad_fields["method"][0]

            def show_method_fields(*_):
                shown = loop_method_fields(method.currentText())
                for key in LOOP_METHOD_KEYS:
                    dock._foamcad_show_field(key, key in shown)

            method.currentIndexChanged.connect(show_method_fields)
            show_method_fields()


#: Patch Loop's Method choice -> DIRECT.FILL.LOOP_PATCH `method`.
LOOP_METHODS = {"Free-edge loop": "legacy", "Filling": "filling", "Constrained (3-4 edges)": "constrained"}
#: Surface::Filling settings of Patch Loop: (key, label, kind, default sent when left at it); 0 = the default.
LOOP_SETTINGS = (
    ("degree", "Degree", "int", 3), ("iterations", "Iterations", "int", 0),
    ("max_degree", "Max degree", "int", 0), ("max_segments", "Max segments", "int", 0),
    ("points_on_curve", "Points on curve", "int", 0), ("tolerance_2d", "Tolerance 2D", "number", 0.0),
    ("tolerance_3d", "Tolerance 3D", "length", 0.0), ("tolerance_g1", "Tolerance G1", "angle", 0.0),
    ("tolerance_g2", "Tolerance G2", "number", 0.0),
)


#: AFU (BUG-3191): the Patch Loop fields each Method reads; the facade refuses the others (cad/filling.py `KEYS`,
#: `CONSTRAINED_KEYS`), so the panel shows only these and sends only these.
LOOP_METHOD_KEYS = (("wire", "boundaries", "guides", "points") + tuple(row[0] for row in LOOP_SETTINGS)
                    + ("anisotropy",))
_LOOP_METHOD_FIELDS = {
    "legacy": ("wire",),
    "filling": LOOP_METHOD_KEYS[1:],
    "constrained": ("boundaries", "max_degree", "max_segments", "tolerance_3d", "tolerance_g1"),
}


def loop_method_fields(method) -> tuple:
    """The Patch Loop fields Method *method* (its label) reads, besides Method and Name."""
    return _LOOP_METHOD_FIELDS[LOOP_METHODS.get(method, "legacy")]


def loop_patch_fields():
    """Patch Loop's fields: every DIRECT.FILL.LOOP_PATCH key but base/boundary (the picked object) and frame."""
    from .options_host import OptionField

    fields = (
        OptionField("method", "Method", "choice", "Free-edge loop", tuple(LOOP_METHODS),
                    help="Free-edge loop: the object's open loop (or one of its wires). Filling: a surface through "
                    "the boundary edges, guides and points. Constrained: one patch over 3 or 4 boundary edges."),
        OptionField("wire", "Wire number", "int", 0, minimum=0, maximum=1000,
                    help="0-based wire of the picked object to fill, when it has no faces"),
        OptionField("boundaries", "Boundary edges", "pick", (), kinds=("Edge",),
                    help="Pick the closed loop of edges to fill (Filling, Constrained)"),
        OptionField("guides", "Guide edges", "pick", (), kinds=("Edge",), group="Advanced",
                    help="Free edges the filling must pass through"),
        OptionField("points", "Points", "pick", (), kinds=("Vertex",), group="Advanced",
                    help="Vertices the filling must pass through"),
    )
    for key, label, kind, default in LOOP_SETTINGS:
        fields += (OptionField(key, label, kind, default, minimum=1 if key == "degree" else 0,
                               maximum=1000 if kind == "int" else 1.0e6, group="Advanced",
                               help=tr("Surface::Filling %s") % inline(label)
                               + ("" if default else tr("; 0: default"))),)
    fields += (OptionField("anisotropy", "Anisotropy", "bool", False, group="Advanced",
                           help="Surface::Filling anisotropy flag"),
               name_field())
    return fields


def loop_patch_params(base, values) -> dict:
    """Patch Loop form values -> DIRECT.FILL.LOOP_PATCH parameters (settings left at their default are not sent)."""
    params = {"base": base}
    method = LOOP_METHODS.get(values.get("method"), "legacy")
    if method != "legacy":
        params["method"] = method
    read = _LOOP_METHOD_FIELDS[method]  # BUG-3191: a field the method hides is not sent
    if "wire" in read and int(values.get("wire") or 0):
        params["wire"] = int(values["wire"])
    for key in ("boundaries", "guides", "points"):
        refs = [str(ref) for ref in (values.get(key) or ()) if str(ref).strip()]
        if refs and key in read:
            params[key] = refs
    for key, _label, kind, default in LOOP_SETTINGS:
        value = values.get(key)
        number = float(getattr(value, "value", value) or 0)
        if value is not None and abs(number - default) > 1e-12 and key in read:
            params[key] = int(number) if kind == "int" else value if kind in ("length", "angle") else number
    if values.get("anisotropy") and "anisotropy" in read:
        params["anisotropy"] = True
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    return params


# ------------------------------------------------------- replace and shell


class ReplaceFace(_FaceCommand):
    operation_id = "DIRECT.REPLACE_FACE.ANALYTIC"
    menu_text = "Replace Face"
    tool_tip = (
        "Move the selected faces to a parallel position: planes by the offset, "
        "cylinders by changing their radius; or move a planar face onto the "
        "plane of a target face picked last. Cones, spheres, tori and NURBS "
        "faces are refused here; replace a NURBS face with Replace NURBS."
    )
    other_picks = 1  # PLAN-027 B: the target face; a further pick on another body is refused by name

    def Activated(self):  # pragma: no cover - requires a GUI session
        obj, faces = self._require_faces()
        if obj is None:
            return
        from .options_host import OptionField, show_options

        # IA-A-09: a second picked face (the last one, or one on another
        # object) is the target whose plane the others move onto.
        others = ["%s.%s" % (e.Object.Name, n) for e in FoamGui.Selection.getSelectionEx()
                  if e.Object is not obj for n in e.SubElementNames if n.startswith("Face")]
        target_ref = others[0] if others else "%s.Face%d" % (obj.Name, faces[-1]) if len(faces) > 1 else ""
        fields = (
            OptionField("mode", "Replace with", "choice",
                        "Target face" if target_ref else "Offset", ("Offset", "Target face"),
                        help="Offset moves the faces parallel; Target face moves them onto "
                        "another planar face's plane (the last face picked).", remember=False),
            OptionField("target_ref", "Target face", "pick", target_ref, kinds=("Face",), limit=1,
                        help="The planar face whose plane the faces move onto"),
            OptionField("offset", "Offset", default=0.0 if target_ref else 5.0),
        ) + grow_fields(faces) + (name_field(),) + relation_fields()  # 3-A: BUG-2762 and the key ledger

        def params(values):
            if values["mode"] != "Target face":
                # BUG-4878: the Target face box is hidden now; what it still holds is not used
                return {"base": obj.Name, **grow_params(values, faces), "offset": values["offset"],
                        **direct_extras(values)}
            name, number = replace_target(values["target_ref"])
            source = [f for f in faces if not (name == obj.Name and f == number)]
            return {"base": obj.Name, **grow_params(values, source), "target": name,
                    "target_face": number, "offset": values["offset"], **direct_extras(values)}

        dock = show_options(
            "Pull", "Replace Face", fields,
            lambda values: scheduled(invoke, self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            prompt=tr("Type an offset, or pick the target face."),
        )
        if dock is not None:
            from .options_host import _raw, _set_raw

            mode = dock._foamcad_fields["mode"][0]
            offset = next(f for f in fields if f.name == "offset")

            def follow_mode(*_, opening=False):
                onto = mode.currentText() == "Target face"
                dock._foamcad_show_field("target_ref", onto)
                value, unit = _raw(offset, dock._foamcad_fields["offset"])
                moved = replace_offset(onto, value)
                if moved is not None:
                    box = dock._foamcad_fields["offset"][0]
                    # at opening the value is the form's own default, not the user's edit (the box has focus)
                    held = box.blockSignals(True) if opening else None
                    try:
                        _set_raw(offset, dock._foamcad_fields["offset"], (moved, unit))
                    finally:
                        if opening:
                            box.blockSignals(held)

            mode.currentIndexChanged.connect(follow_mode)
            # BUG-4072: a form re-opened by Keep tool open gets its kept mode before this hook exists; the Offset
            # default follows the mode it opens in (0 onto a target face), as a mode change does
            follow_mode(opening=True)


def replace_target(ref):
    """BUG-3897: the Replace Face target "Obj.FaceN" -> (Obj, N); anything else is refused at the Target face box."""
    name, _, face = str(ref or "").strip().partition(".")
    if not (face.startswith("Face") and face[4:].isdigit()):
        raise _field_error("target_ref", tr("pick the planar face the faces move onto"))
    return name, int(face[4:])


def replace_offset(onto, value):
    """BUG-3897: the Offset a Replace Face mode change leaves, or None to keep a typed one. Onto a target face the
    untouched Offset is 0, not the 5 mm an Offset starts at; back to Offset an untouched 0 is 5 mm again."""
    return (0.0 if onto else 5.0) if value == (5.0 if onto else 0.0) else None


def nurbs_replace_params(base, face, values) -> dict:
    """Replace NURBS form values -> DIRECT.REPLACE_FACE.NURBS parameters.

    A max deviation of 0 means no limit; the result then reports its certified
    bound as a warning instead of being refused against one.
    """
    name, _, ref = str(values["replacement_ref"]).strip().partition(".")
    if not (name and ref.startswith("Face") and ref[4:].isdigit()):
        raise ValueError(tr("Replacement face must be Object.FaceN"))
    params = {
        "base": base, "face": int(face), "replacement": name,
        "replacement_face": int(ref[4:]),
        "boundary_tolerance": _length_mm(values["boundary_tolerance"]),
    }
    deviation = _length_mm(values["max_deviation"])
    if deviation.value > 0:
        params["max_deviation"] = deviation
    name = str(values.get("name") or "").strip()  # 3-A (key ledger): name and samples, defaults left out
    if name:
        params["name"] = name
    samples = int(values.get("samples") or NURBS_SAMPLES)
    if samples != NURBS_SAMPLES:
        params["samples"] = samples
    return params


#: DIRECT.REPLACE_FACE.NURBS's default grid of deviation samples per parameter direction.
NURBS_SAMPLES = 12


def _length_mm(value) -> Quantity:
    """An option-field length (a Quantity, or a bare number meaning mm) as a mm Quantity."""
    from foamcad.cad.units import to_mm

    if not hasattr(value, "unit"):
        return Quantity(float(value), "mm")
    return Quantity(to_mm(value), "mm")


class ReplaceFaceNurbs(_FaceCommand):
    operation_id = "DIRECT.REPLACE_FACE.NURBS"
    menu_text = "Replace NURBS"
    tool_tip = (
        "Replace the selected free-form face with a face of another object "
        "(typically a network patch) picked second. The result reports a "
        "certified upper bound on how far the new face departs from the old; "
        "trimmed faces, faces with holes and mismatched weights are refused."
    )
    other_picks = 1  # PLAN-027 B: the replacement face

    def Activated(self):  # pragma: no cover - requires a GUI session
        obj, faces = self._require_faces()
        if obj is None:
            return
        if len(faces) != 1:
            user_error(tr("[FoamCAD] %s: select exactly one face to replace\n") % tr(self.menu_text))
            return
        from .options_host import OptionField, show_options

        others = ["%s.%s" % (e.Object.Name, n) for e in FoamGui.Selection.getSelectionEx()
                  if e.Object is not obj for n in e.SubElementNames if n.startswith("Face")]
        fields = (
            OptionField("replacement_ref", "Replacement face", "pick",
                        others[0] if others else "", kinds=("Face",), limit=1,
                        help="The face that takes the selected face's place"),
            OptionField("boundary_tolerance", "Boundary tolerance", default=0.001,
                        minimum=0.0, help="How far the replacement's edges may sit from "
                        "the opening they fill"),
            OptionField("max_deviation", "Max deviation", default=0.0, minimum=0.0,
                        help="Refuse when the certified deviation bound exceeds this; "
                        "0 applies no limit and reports the bound"),
            OptionField("samples", "Deviation samples", "int", NURBS_SAMPLES, minimum=2, maximum=200,
                        group="Advanced", help="Grid points per parameter direction for the measured deviation"),
            name_field(),
        )
        show_options(
            "Replace", self.menu_text, fields,
            lambda values: scheduled(invoke, self.operation_id,
                                  **nurbs_replace_params(obj.Name, faces[0], values)),
            preview=lambda values: preview(self.operation_id,
                                           **nurbs_replace_params(obj.Name, faces[0], values)),
            prompt=tr("Pick the replacement face."),
        )


def shell_thickness_default(shape) -> float:
    """2 mm, shrunk to fit a small part (half its shortest edge), as Thickness does."""
    from .commands import shortest_edge
    from .options_host import scaled_default

    return scaled_default(2.0, shortest_edge(shape), 0.5)


class ShellBody(_FaceCommand):
    operation_id = "DIRECT.SHELL"
    menu_text = "Shell Faces"
    tool_tip = (
        "Hollow the selected body, opening the picked faces. The faces are the "
        "openings, so at least one must be selected; shelling fails where the "
        "wall thickness exceeds the local curvature."
    )

    default_thickness = Quantity(2.0, "mm")

    def Activated(self):  # pragma: no cover - requires a GUI session
        from .options_host import OptionField, show_options

        many = self._many_bodies()
        if many is not None:  # BUG-3963: faces on several bodies: every body is shelled, one undo step
            if many:
                least = min(shell_thickness_default(o.Shape) for o, _faces in many)
                self._open_many(many, "Pull", OptionField("thickness", "Thickness", default=least,
                                                          minimum=min(0.0001, least)),
                                lambda o, faces, values: (self.operation_id, dict(base=o.Name, faces=faces,
                                                                                  **values)))
            return
        obj, faces = self._require_faces()
        if obj is None:
            return

        thickness = shell_thickness_default(obj.Shape)
        fields = (OptionField("thickness", "Thickness", default=thickness,
                              minimum=min(0.0001, thickness)),)
        show_options(
            "Pull", "Shell Faces", fields,
            lambda values: invoke(self.operation_id, base=obj.Name, faces=faces, **values),
            preview=lambda values: preview(self.operation_id, base=obj.Name, faces=faces, **values),
            prompt=tr("Type the wall thickness; the picked faces are opened."),
        )


def _neutral_face_default(shape, faces):
    """A planar face square to every drafted face, bottom-most first (TI-B-008).

    The first unselected face of a box is often the drafted face's opposite
    side, which is parallel to it and cannot be a neutral plane.
    """
    normals = []
    for index in faces:
        try:
            normals.append(shape.Faces[int(index) - 1].normalAt(0, 0))
        except Exception:  # noqa: BLE001 - a stale index keeps the fallback
            pass
    # BUG-3843: "bottom" is the body's own: on a tilted body a side face can sit lowest in the world, and the
    # draft then turned about it (a different solid than the same draft aligned).
    placement = getattr(shape, "Placement", None)
    to_local = placement.inverse() if placement is not None else None
    best = None
    for index, face in enumerate(shape.Faces, 1):
        if index in faces or face.Surface.TypeId != "Part::GeomPlane":
            continue
        normal = face.normalAt(0, 0)
        skew = round(max((abs(normal.dot(other)) for other in normals), default=0.0), 6)
        if best is not None and skew > best[0][0]:
            continue  # BUG-2578: centre and area only where the skew can win (231 ms on the pavilion's faces)
        height = (to_local.multVec(face.CenterOfMass) if to_local is not None else face.CenterOfMass).z
        key = (skew, round(height, 6), -face.Area)
        if best is None or key < best[0]:
            best = (key, index)
    return best[1] if best else 1


def draft_face_number(ref, base, what):
    """A2-05: the 1-based face index of a picked "Obj.FaceN" on ``base``; ValueError names the box."""
    if isinstance(ref, int):
        return ref
    obj, _, sub = str(ref or "").strip().partition(".")
    if not obj:
        raise ValueError(tr("%s: pick a face of %s") % (what, base))
    if obj != base or not sub.startswith("Face") or not sub[4:].isdigit():
        raise ValueError(tr("%s: pick a face of %s (got %s)") % (what, base, ref))
    return int(sub[4:])


def _draft_params(values, base=None) -> dict:
    """Panel values -> CAD.DRAFT params: the parting-line options only travel in parting-line mode.

    A2-05: with ``base`` the drafted faces and the neutral face come from their pick boxes ("Obj.FaceN"), and
    the pull direction from its direction box (a unit vector; the planar neutral face's normal wins in
    neutral mode, so it is always sent)."""
    params = dict(values)
    if base is not None:
        picked = params.pop("faces", ())
        picked = (picked,) if isinstance(picked, str) and picked else tuple(picked or ())
        if not picked:
            raise ValueError(tr("Faces to draft: pick the faces to taper"))
        params["faces"] = [draft_face_number(ref, base, tr("Faces to draft")) for ref in picked]
        params["neutral_face"] = draft_face_number(params.get("neutral_face"), base, tr("Neutral face"))
        if params["neutral_face"] in params["faces"]:
            raise ValueError(tr("Neutral face: Face%d is also a face to draft") % params["neutral_face"])
    pull = params.pop("pull", None)
    if pull is not None:
        params["pull_direction"] = [float(c) for c in pull]
    if params.get("draft_mode") == "parting_line":
        params.setdefault("pull_direction", "Z")
    else:
        params.pop("parting_height", None)
        params.pop("draft_mode", None)
    if params.get("propagation") == "none":
        params.pop("propagation")
    if not str(params.get("name", "") or "").strip():
        params.pop("name", None)  # BUG-3418: blank keeps the default name
    return params


class Draft(_FaceCommand):
    operation_id = "CAD.DRAFT"
    menu_text = "Draft"
    tool_tip = "Taper the selected faces about an explicitly named neutral face"
    icon_key = "draftangle"

    def Activated(self):  # pragma: no cover - requires a GUI session
        obj, faces = self._require_faces()
        if obj is None:
            return
        if not getattr(obj.Shape, "Solids", None):  # BUG-3931: a surface body is refused at once, by what it is
            from .commands import not_a_solid_text  # noqa: PLC0415
            user_error("[FoamCAD] %s\n" % not_a_solid_text("Draft", obj, tr("Draft tapers the faces of a solid")))
            return
        from .options_host import OptionField, show_options, target_frame

        neutral_default = _neutral_face_default(obj.Shape, faces)
        base = obj.Name
        # A2-05: the drafted faces, the neutral face and the pull are picked in the view, re-pickable while open.
        fields = (
            OptionField("faces", "Faces to draft", "pick", tuple("%s.Face%d" % (base, i) for i in faces),
                        kinds=("Face",), help="The faces to taper; pick more or clear them in the view"),
            OptionField("angle", "Draft angle", "angle", 2.0, minimum=0.001, maximum=89.999),
            OptionField("neutral_face", "Neutral face", "pick", "%s.Face%d" % (base, neutral_default),
                        kinds=("Face",), limit=1, help="The face whose section keeps its designed size"),
            OptionField("pull", "Pull direction", "direction", "+Z",
                        help="Mould-release direction: an axis, or pick an edge or face. Used by parting-line "
                             "mode and by a curved neutral face; a planar neutral face sets its own",
                        pick_frame=target_frame((base,))),  # BUG-2487 item 3: CAD.DRAFT reads it in base's frame
            OptionField("outward", "Open outward", "bool", False,
                        help="Tilt the faces outward (wider away from the neutral face); off narrows them, the mould-release case."),
            OptionField("propagation", "Face propagation", "choice", "none", choices=("none", "tangent", "all"),
                        help="tangent adds faces tangent-continuous with the picked ones; all adds every face square to the pull.",
                        group="More"),
            OptionField("draft_mode", "Draft mode", "choice", "neutral", choices=("neutral", "parting_line"),
                        help="parting_line tapers the faces above and below a parting plane away from it (mould halves).",
                        group="More"),
            OptionField("parting_height", "Parting height", "length", float(obj.Shape.BoundBox.Center.z),
                        help="Parting-line mode: height of the parting plane along the pull direction.",
                        group="More", axis="Z"),
            name_field(group="More", noun=tr("draft feature")),  # BUG-3418
        )
        show_options(
            "Draft", "Draft", fields,
            lambda values: invoke(self.operation_id, base=base, **_draft_params(values, base)),
            preview=lambda values: preview(self.operation_id, base=base, **_draft_params(values, base)),
            instructions=tr("Neutral face defaults to {face}, square to the drafted faces; pick another "
                            "face in the view to change it. Its section keeps its designed size.").format(
                                face=f"Face{neutral_default}"),  # i18n-ok: an element name
            prompt=tr("Type the draft angle; pick another neutral face to change it."),
        )


# ------------------------------------------------------------------- select
#
# 7.1's selection rules. Read-only and previewable, which is what makes a
# toolbar button reasonable for something this open-ended: 12.8 requires a rule
# to report how many entities it matches before anything is done with them, so
# pressing this changes nothing and answers a question.
#
# This used to be a `QInputDialog` offering a surface type, and its tooltip said
# so -- the other predicate families were "reachable through the Facade's rule=
# parameter", which for a CAD user means not reachable. `Gui/panel_rules.py`
# now exposes the whole registered vocabulary, so the disclosure that used to be
# honest has become stale, and 3.10 makes a stale disclosure the same problem as
# a false claim: both leave the user with a wrong belief about what the product
# does. The tooltip below states what the panel now does, and nothing more.


class SelectByRule(_FoamCADCommand):
    operation_id = "DIRECT.SELECT.RULE"
    menu_text = "Select by Rule"
    tool_tip = (
        "Build a 12.8 selection rule from the predicates this build registers, "
        "combine them with and/or/not, preview the match and see how many "
        "entities it matches before anything acts on them. Changes no "
        "geometry. A rule's match can move when the topology changes."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        # A dock rather than a modal dialog, and that is not a layout
        # preference. A rule is written by previewing it, reading the count,
        # adjusting a term and previewing again; a modal dialog would have to
        # own that loop, and it would block the 3D view the user is checking
        # the match against. It also means the panel is drivable by the live-Qt
        # evidence script, which a modal dialog is not.
        try:
            from .panel_rules import show_rules_panel  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat import path
            from panel_rules import show_rules_panel  # type: ignore[no-redef]

        # Prefill from the selection when it is unambiguous. More than one
        # object selected is not an error here -- the panel has a target field
        # and a 'From selection' button -- so it opens without guessing which
        # body was meant.
        selection = FoamGui.Selection.getSelection()
        target = selection[0].Name if len(selection) == 1 else ""

        if show_rules_panel(target) is None:
            user_error(
                tr("[FoamCAD] %s: no main window, so the rule builder cannot be "
                "opened. DIRECT.SELECT.RULE takes rule= directly.\n")
                % tr(self.menu_text)
            )


_RELATION_MODES = ("Move hole/boss", "Resize bolt circle", "Change radius")


def relation_request(obj_name, face, mode, values, enabled):
    """(operation id, facade params) for one edit of the relations dock (CR-05)."""
    keep = {"maintain_relations": True, "relations": list(enabled), **_named(values)}  # AFU (T075): name
    if mode == _RELATION_MODES[0]:
        return "DIRECT.MOVE.FACE", dict(
            base=obj_name, faces=[face], feature=True,
            translation=[values["move_x"], values["move_y"], values["move_z"]], **keep)
    if mode == _RELATION_MODES[1]:
        return "DIRECT.MOVE.FACE", dict(
            base=obj_name, faces=[face], feature=True,
            pitch_diameter=values["pitch_diameter"], **keep)
    return "DIRECT.PULL.CYLINDRICAL", dict(
        base=obj_name, faces=[face], distance=values["radius_change"], **keep)


class EditWithRelations(_FaceCommand):
    """Move / resize / change radius of a hole or boss, keeping its inferred relations."""

    operation_id = "DIRECT.MOVE.FACE"
    menu_text = "Move with Relations"
    tool_tip = ("Move a hole or boss, resize its bolt circle, or change its radius while "
                "keeping the relations inferred from the model (coaxial, concentric, bolt "
                "circle, equal radius). Untick a relation to release it.")
    icon_key = "moverelations"

    def Activated(self):  # pragma: no cover - requires a GUI session
        obj, faces = self._require_faces()
        if obj is None:
            return
        from foamcad.direct import relations as rel

        from .options_host import OptionField, show_options
        from . import relations_view as view

        from foamcad.direct.handlers import several_solids_text, whole_body_wall, whole_body_wall_text

        solids = len(obj.Shape.Solids)
        if solids > 1:  # BUG-4325: refused at Enter as "requires exactly one solid base"; said here, at the pick
            user_error("[FoamCAD] %s: %s\n" % (tr(self.menu_text), several_solids_text(
                "Face%d" % faces[0], obj.Label, solids)))
            return
        if whole_body_wall(obj.Shape, faces[0]):  # BUG-4273: said at the pick, not as a Fill refusal at Enter
            user_error("[FoamCAD] %s: %s\n" % (tr(self.menu_text), whole_body_wall_text(
                "Face%d" % faces[0], obj.Label)))
            return
        model = rel.model_of_shape(obj.Shape)
        cyl = model.cyl(faces[0])
        if model.skipped or cyl is None:
            user_error(tr("[FoamCAD] %s: pick the cylindrical wall of a hole or boss%s\n") % (
                tr(self.menu_text), tr(" (relations skipped: %s)") % model.skipped if model.skipped else ""))
            return
        pattern = model.pattern_of(cyl.id)
        modes = _RELATION_MODES if pattern is not None else (_RELATION_MODES[0], _RELATION_MODES[2])
        rows, hidden = view.relation_rows(model, cyl.faces)
        default = rel.default_enabled(model)
        holder = {}

        def enabled():
            read = holder.get("read")
            return read() if read else list(default)

        def edit_plan(values):
            mode = values["mode"]
            return rel.plan_edit(
                model, dict(zip(_RELATION_MODES, ("move", "resize", "radius")))[mode],
                cyl.id, enabled=enabled(),
                vector=tuple(float(_length_mm(values[k]).value) for k in ("move_x", "move_y", "move_z")),
                pitch_diameter=float(_length_mm(values["pitch_diameter"]).value),
                radius_delta=float(_length_mm(values["radius_change"]).value))

        def refresh(values):
            """Highlight what will move and say why it cannot, if it cannot."""
            from .options_host import report_status

            def say(text, invalid=False):
                # C2-host: the shared host owns the status line and blocks Done on a refusal
                dock = holder.get("dock")
                if dock is not None:
                    report_status(dock, text, invalid)
                else:
                    holder["box"]._foamcad_status.setText(text)

            try:
                plan = edit_plan(values)
            except ValueError as exc:
                view.clear_highlight()
                say(kernel_words(exc), invalid=True)
                return None
            moved = view.moving_faces(model, plan)
            view.show_highlight(obj, moved)
            text = tr("%d walls move together.") % len(plan.cylinders)
            if plan.conflicts:
                text += tr(" Cannot keep: {conflicts}").format(conflicts="; ".join(plan.conflicts))
            say(text, invalid=bool(plan.conflicts))
            return plan

        def request(values):
            return relation_request(obj.Name, faces[0], values["mode"], values, enabled())

        def run(values, dispatcher):
            plan = refresh(values)
            if plan is None:
                return None
            operation, params = request(values)
            if "translation" in params and not any(
                    float(_length_mm(v).value) for v in params["translation"]):
                from foamcad.facade import CommandResult, LifecycleState
                return CommandResult(LifecycleState.PLANNED, operation,
                                     message=tr("Nothing moved yet - no change"))
            return dispatcher(operation, **params)

        fields = (
            OptionField("mode", "Edit", "choice", modes[0], modes,
                        help="Move the picked hole or boss, resize its bolt circle, or change its radius"),
            OptionField("move_x", "Move X", default=0.0),
            OptionField("move_y", "Move Y", default=0.0),
            OptionField("move_z", "Move Z", default=0.0),
            OptionField("pitch_diameter", "Pitch diameter",
                        default=float(pattern.pitch_diameter) if pattern else 1.0, minimum=0.0001,
                        help="Diameter of the circle through the centres of the bolt holes"),
            OptionField("radius_change", "Radius change", default=0.0,
                        help="Change of the wall radius (positive grows a boss, shrinks a hole's material)"),
            name_field(),  # AFU (T075): DIRECT.MOVE.FACE / DIRECT.PULL.CYLINDRICAL `name`
        )

        def header(body):
            box, read = view.build_checklist(body, rows, hidden, default, lambda: on_toggle())
            holder["box"], holder["read"] = box, read
            return box

        def on_toggle():
            dock = holder.get("dock")
            if dock is not None:
                dock._foamcad_request_preview()

        def apply(values):
            result = run(values, invoke)
            view.clear_highlight()
            return result

        dock = show_options(
            "Move", self.menu_text, fields, apply,
            preview=lambda values: run(values, preview),
            instructions=(tr("Tick the relations to keep; the orange faces move together. "
                          "An edit that would break a ticked relation is refused.")),
            header=header,
            prompt=tr("Tick the relations to keep; the orange faces move together."),
        )
        holder["dock"] = dock
        if dock is None:
            return
        mode_widget = dock._foamcad_fields["mode"][0]

        def show_mode(*_):
            mode = mode_widget.currentText()
            for key in ("move_x", "move_y", "move_z"):
                dock._foamcad_show_field(key, mode == _RELATION_MODES[0])
            dock._foamcad_show_field("pitch_diameter", mode == _RELATION_MODES[1])
            dock._foamcad_show_field("radius_change", mode == _RELATION_MODES[2])
            dock._foamcad_request_preview()

        mode_widget.currentIndexChanged.connect(show_mode)
        dock.destroyed.connect(lambda *_: view.clear_highlight())
        show_mode()


#: GUI command name -> class, merged into the curated set by
#: `commands.discover_family_commands`. Names are FoamCAD-prefixed for the same
#: reason the curated ones are: native FoamCAD commands stay registered and
#: reachable (3.3), so ours must not collide with them.
COMMANDS: dict[str, type] = {
    "FoamCAD_DirectSelectByRule": SelectByRule,
    "FoamCAD_DirectPullSketchRegion": PullSketchRegion,
    "FoamCAD_DirectPullEdgeRound": PullEdgeRound,
    "FoamCAD_DirectPullConical": PullConical,
    "FoamCAD_DirectPullRevolve": PullRevolve,
    "FoamCAD_DirectPullSweep": PullSweep,
    "FoamCAD_DirectMoveBody": MoveBody,
    "FoamCAD_DirectMoveComponent": MoveComponent,
    "FoamCAD_DirectFillLoopPatch": FillLoopPatch,
    "FoamCAD_DirectReplaceFace": ReplaceFace,
    "FoamCAD_DirectReplaceFaceNurbs": ReplaceFaceNurbs,
    "FoamCAD_DirectShell": ShellBody,
    "FoamCAD_Draft": Draft,
    "FoamCAD_DirectCombineMerge": CombineMerge,
    "FoamCAD_DirectCombineSubtract": CombineSubtract,
    "FoamCAD_DirectCombineIntersect": CombineIntersect,
    "FoamCAD_DirectSplitBody": SplitBody,
    "FoamCAD_DirectSplitFace": SplitFace,
    "FoamCAD_DirectImprint": Imprint,
    "FoamCAD_DirectEditRelations": EditWithRelations,
}


#: These commands in the order 7 introduces the tools they belong to: select,
#: pull, move, fill, combine, then the supporting replace/shell pair of 7.6.
#: `commands.DIRECT_TOOLBAR` carries the curated direct commands; this is the
#: rest of the same workspace, kept in one tuple so the Direct Edit workbench
#: can append it without knowing which file a command came from.
TOOLBAR = (
    "FoamCAD_DirectSelectByRule",
    "FoamCAD_DirectPullSketchRegion",
    "FoamCAD_DirectPullEdgeRound",
    "FoamCAD_DirectPullConical",
    "FoamCAD_DirectPullRevolve",
    "FoamCAD_DirectPullSweep",
    "FoamCAD_DirectMoveBody",
    "FoamCAD_DirectMoveComponent",
    "FoamCAD_DirectFillLoopPatch",
    "FoamCAD_DirectCombineMerge",
    "FoamCAD_DirectCombineSubtract",
    "FoamCAD_DirectCombineIntersect",
    "FoamCAD_DirectSplitBody",
    "FoamCAD_DirectSplitFace",
    "FoamCAD_DirectImprint",
    "FoamCAD_DirectReplaceFace",
    "FoamCAD_DirectReplaceFaceNurbs",
    "FoamCAD_DirectShell",
    "FoamCAD_Draft",
    "FoamCAD_DirectEditRelations",
)
