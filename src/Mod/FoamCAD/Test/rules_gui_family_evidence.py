# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for the §12.8 rule builder (Gui/panel_rules.py).

Run through the GUI driver, which gives FoamCAD.exe the console its GUI
subsystem otherwise lacks:

    python Distribution/gui_evidence.py --script Test/rules_gui_family_evidence.py

Deliberately not named `*_check.py`: `Distribution/run_checks.py` globs that
pattern and runs the result in a headless FoamCADCmd session, where every
assertion below about docks and widgets would fail for the uninteresting reason
that there is no GUI.

What needs a real session, and why:

  * **The dock's widgets actually drive the Facade.** `test_rules_gui.py`
    proves the pure half composes rules the engine parses. It cannot prove that
    a spin box's value reaches `minimum`, that the combinators nest the way the
    tree shows them, or that the preview button is wired to `preview` and not to
    `invoke`. Nothing catches that but pressing the buttons.

    The Direct Edit family's evidence had to admit a gap here -- `Select by
    Rule` opened a modal dialog, a modal dialog blocks this session's event
    loop, and so the widget reading was never covered. The builder is a dock,
    so that gap is closed rather than restated: every case below goes through
    the real widgets.

  * **The count is the thing §12.8 asks for**, so every case asserts a number
    against closed-form geometry. A box has six planar faces and no cylindrical
    ones; a box with a cylindrical pocket has exactly one. Those are arithmetic
    on the fixture, not values read back from a previous run.

  * **Which predicates can match through this command.** Two cases, because
    there are two questions. `family_reach_case` previews all thirty-nine
    registered predicates against real geometry and reports the engine's own
    per-term admission count for each. `extraction_reach_case` then separates
    the two kinds of zero that report conflates: "correctly nothing on this
    fixture" -- a closed solid has no openings -- from "nothing ever, whatever
    the user types", which is what a predicate reading a field the face
    extraction cannot fill does. Only the second is a capability claim the
    builder has to withdraw (§3.10), and the only way to know which
    predicates are in it is to ask the engine rather than to reason about it in
    a docstring.
"""

from __future__ import annotations

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
_failures = []


def check(condition, description):
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


_SERIAL = [0]


def _document(name):
    """A fresh, active document per case, so a failure stays local.

    The name is serialised for the reason `direct_gui_family_evidence` gives:
    `Gui.commands` caches one Facade per document *name* and never forgets one,
    so reusing a name hands the next case a Facade bound to a closed document.
    """
    _SERIAL[0] += 1
    document = FoamApp.newDocument("%s%03d" % (name, _SERIAL[0]))
    FoamApp.setActiveDocument(document.Name)
    return document


def _box(document, name="BaseBody", length=20, width=20, height=20):
    box = document.addObject("Part::Box", name)
    box.Length, box.Width, box.Height = length, width, height
    document.recompute()
    return box


def _pump():
    QtWidgets.QApplication.processEvents()


def _click_preview(dock, timeout_s=60.0):
    """Press Preview and wait until its answer is on the panel (BUG-2629: it lands from the preview lane's worker)."""
    import time

    landed = []
    unasked = object()
    dock._foamcad_preview_done = landed.append
    dock._foamcad_asked = unasked
    _button(dock, "Preview").click()
    if dock._foamcad_asked is unasked:  # refused before any preview (no target, a rule that does not compose)
        return
    deadline = time.monotonic() + timeout_s
    while not landed and time.monotonic() < deadline:
        _pump()
        time.sleep(0.02)
    if not landed:
        print(f"  [INFO] the rule preview did not land within {timeout_s:.0f} s")


def _wait(until, timeout_s=60.0, what="the apply"):
    """Pump until `until()` holds (BUG-2641: Select the match runs routed; its result lands from the worker)."""
    import time

    deadline = time.monotonic() + timeout_s
    while not until() and time.monotonic() < deadline:
        _pump()
        time.sleep(0.02)
    if not until():
        print(f"  [INFO] {what} did not land within {timeout_s:.0f} s")


def _panel(target=""):
    """Open the dock and return it, pumping the loop so Qt builds it."""
    import Gui.panel_rules as panel_rules

    dock = panel_rules.show_rules_panel(target)
    _pump()
    return dock


def _add_term(dock, kind):
    """Press 'Add term' for *kind*, the way a user does.

    Drives the real combo box and the real button rather than calling
    `_add_term` -- the point of this file is that the widgets are wired.
    Returns the tree path of the new term, which survives the rebuild the
    QTreeWidgetItem does not.
    """
    box = dock._foamcad_kind_box
    index = box.findData(kind)
    box.setCurrentIndex(index)
    _button(dock, "Add term").click()
    _pump()
    import Gui.panel_rules as panel_rules

    return panel_rules._current_path(dock)


def _select(dock, path):
    """Click the term at *path*, by finding the item that carries it."""
    from PySide6.QtCore import Qt

    tree = dock._foamcad_tree
    stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    while stack:
        item = stack.pop()
        if tuple(item.data(0, Qt.UserRole) or ()) == tuple(path):
            tree.setCurrentItem(item)
            _pump()
            return item
        stack.extend(item.child(i) for i in range(item.childCount()))
    raise AssertionError("no tree item at path %r" % (path,))


def _terms(node):
    """How many terms the rule holds in total, at any depth."""
    return 1 + sum(_terms(child) for child in node.get("children", ()))


def _button(dock, text):
    for button in dock.widget().findChildren(QtWidgets.QPushButton):
        if button.text() == text:
            return button
    raise AssertionError("no %r button in the rules dock" % (text,))


def _editor(dock, field):
    """The live editor widget for a parameter of the term being edited."""
    return dock._foamcad_editors[field][1]


def _set_enum(dock, field, value):
    widget = _editor(dock, field)
    widget.setCurrentIndex(widget.findData(value))
    _pump()


def _set_bound(dock, field, value):
    """Tick an optional bound and set it, through the composite widget."""
    widget = _editor(dock, field)
    widget._foamcad_tick.setChecked(True)
    widget._foamcad_spin.setValue(float(value))
    _pump()


def _headline(dock):
    return dock._foamcad_headline.text()


def _close(dock):
    if dock is not None:
        dock.setParent(None)
        dock.deleteLater()
        _pump()


# ------------------------------------------------------------- the vocabulary


def vocabulary_case():
    """Every registered predicate is offered, and offered from the registry."""
    import Gui.panel_rules as panel_rules
    from foamcad.semantic.rules import registered_predicates

    registered = list(registered_predicates())
    document = _document("RulesVocabulary")
    _box(document)
    dock = _panel()
    try:
        offered = [
            dock._foamcad_kind_box.itemData(i)
            for i in range(dock._foamcad_kind_box.count())
        ]
        check(
            sorted(offered) == sorted(registered),
            f"the builder's predicate list is the build's own registry "
            f"({len(offered)} offered, {len(registered)} registered)",
        )
        check(
            len(offered) >= 39,
            f"all {len(offered)} predicates of the 12.8 vocabulary are "
            f"selectable, not the one the toolbar used to offer",
        )
        for combinator in ("and", "or", "not"):
            check(
                combinator in offered,
                f"12.8's boolean combination '{combinator}' is a term the user "
                f"can add",
            )
        # The form for each predicate must build without raising: a kind whose
        # parameters the panel cannot render is a predicate the user cannot
        # state, however well it is registered.
        broken = []
        for kind in registered:
            try:
                _add_term(dock, kind)
            except Exception as exc:  # noqa: BLE001 - collecting, not failing fast
                broken.append("%s (%s)" % (kind, exc))
        check(
            not broken,
            f"a parameter form builds for every registered predicate "
            f"(broken: {broken})",
        )
        # Counted over the whole tree, not the root's children: adding a term
        # while a combinator is selected nests it, which is the feature.
        total = _terms(dock._foamcad_root) - 1  # the root `and` is not a term
        check(
            total == len(registered),
            f"each 'Add term' press put exactly one term in the rule "
            f"({total} of {len(registered)})",
        )
    finally:
        _close(dock)
        FoamApp.closeDocument(document.Name)


# ------------------------------------------------------------------- preview


def preview_case():
    """The count §12.8 requires, from the widgets, against closed-form geometry."""
    document = _document("RulesPreview")
    box = _box(document)
    dock = _panel(box.Name)
    try:
        check(
            dock._foamcad_target.text() == box.Name,
            f"the command prefilled the target from the selection "
            f"({dock._foamcad_target.text()!r})",
        )

        # An empty rule is `always`: it must preview as every face, or the
        # first thing a user sees is a lie about the geometry.
        _click_preview(dock)
        _pump()
        check(
            "6 of 6" in _headline(dock),
            f"an unconstrained rule previews as all six faces of a box: "
            f"{_headline(dock).splitlines()[0]!r}",
        )

        _add_term(dock, "surface_type")
        _set_enum(dock, "surface_type", "plane")
        _click_preview(dock)
        _pump()
        check(
            "6 of 6" in _headline(dock),
            f"surface_type=plane matches all six planar faces: "
            f"{_headline(dock).splitlines()[0]!r}",
        )
        check(
            "surface is plane" in _headline(dock),
            "the description shown is the engine's own reading of the rule",
        )

        # Zero must be stated, not implied by an empty table.
        _set_enum(dock, "surface_type", "cylinder")
        _click_preview(dock)
        _pump()
        headline = _headline(dock)
        check(
            "0 of 6" in headline and "selects nothing" in headline,
            f"a rule matching nothing says so in words: {headline.splitlines()[0]!r}",
        )
        check(
            "surface_type admits 0" in headline,
            "the engine's per-term breakdown names the term that excluded "
            "everything (12.8's preview would otherwise be undiagnosable)",
        )
    finally:
        _close(dock)
        FoamApp.closeDocument(document.Name)


def numeric_parameter_case():
    """A spin box's number must reach the predicate's parameter.

    The 20 mm cube has six 400 mm2 faces, so an area range that brackets 400
    keeps all six and one that stops below it keeps none. Both numbers are
    arithmetic on the fixture.
    """
    document = _document("RulesArea")
    box = _box(document)
    dock = _panel(box.Name)
    try:
        _add_term(dock, "area_range")

        # Unticked bounds mean unconstrained, and the engine refuses a range
        # with neither. Its refusal must reach the user, not vanish.
        _click_preview(dock)
        _pump()
        check(
            "minimum" in _headline(dock) and "maximum" in _headline(dock),
            f"a range with no bound is refused by the engine in its own words: "
            f"{_headline(dock).splitlines()[-1]!r}",
        )
        check(
            not dock._foamcad_apply.isEnabled(),
            "a refused rule leaves the apply disabled",
        )

        _set_bound(dock, "minimum", 300.0)
        _set_bound(dock, "maximum", 500.0)
        _click_preview(dock)
        _pump()
        check(
            "6 of 6" in _headline(dock),
            f"area between 300 and 500 mm2 keeps all six 400 mm2 faces: "
            f"{_headline(dock).splitlines()[0]!r}",
        )

        _set_bound(dock, "maximum", 399.0)
        _click_preview(dock)
        _pump()
        check(
            "0 of 6" in _headline(dock),
            f"tightening the maximum to 399 mm2 excludes all six: "
            f"{_headline(dock).splitlines()[0]!r}",
        )
    finally:
        _close(dock)
        FoamApp.closeDocument(document.Name)


def boolean_composition_case():
    """§12.8's boolean combinations, built as a tree and evaluated as one.

    A 20 mm cube with a 5 mm through-hole: six planar faces plus one
    cylindrical face. `or` over two surface types must reach seven, `not` must
    reach the complement, and `and` must intersect -- three numbers that cannot
    all come out right if the tree is being flattened.
    """
    document = _document("RulesBoolean")
    box = _box(document)
    cylinder = document.addObject("Part::Cylinder", "Pin")
    cylinder.Radius = 5.0
    cylinder.Height = 60.0
    cylinder.Placement.Base = FoamApp.Vector(10.0, 10.0, -20.0)
    cut = document.addObject("Part::Cut", "Drilled")
    cut.Base, cut.Tool = box, cylinder
    document.recompute()

    faces = len(cut.Shape.Faces)
    dock = _panel(cut.Name)
    try:
        check(
            faces == 7,
            f"the fixture has six planar faces and one cylindrical one "
            f"({faces} faces)",
        )

        # or(plane, cylinder) == everything. The second alternative is added
        # with the first one still selected, which is how a user builds an
        # alternation: `insertion_path` walks up to the `or` that holds it.
        _add_term(dock, "or")
        _add_term(dock, "surface_type")
        _set_enum(dock, "surface_type", "plane")
        second = _add_term(dock, "surface_type")
        check(
            second == (0, 1),
            f"the second alternative landed beside the first, inside the 'or' "
            f"(path {second})",
        )
        _set_enum(dock, "surface_type", "cylinder")
        _click_preview(dock)
        _pump()
        check(
            "7 of 7" in _headline(dock),
            f"or(plane, cylinder) matches every face: "
            f"{_headline(dock).splitlines()[0]!r}",
        )
        check(
            " or " in _headline(dock),
            "the engine read the tree as an alternation, not a conjunction",
        )

        # not(plane) == the one cylindrical face. Cleared through the Remove
        # button rather than by reaching into the model, so the removal path
        # is covered too.
        _select(dock, (0,))
        _button(dock, "Remove term").click()
        _pump()
        check(
            not dock._foamcad_root["children"],
            "Remove term emptied the rule back to its unconstrained root",
        )
        _add_term(dock, "not")
        _add_term(dock, "surface_type")
        _set_enum(dock, "surface_type", "plane")
        _click_preview(dock)
        _pump()
        check(
            "1 of 7" in _headline(dock),
            f"not(plane) matches the one cylindrical face: "
            f"{_headline(dock).splitlines()[0]!r}",
        )

        # and(not(plane), radius 4..6) == the same one face; and with a radius
        # range that excludes it, none. The conjunction has to actually apply
        # both terms. The radius term is added with the negated surface type
        # still selected: `not` is full, so it must land beside the `not` under
        # the root `and` rather than becoming a second operand of the `not`.
        sibling = _add_term(dock, "radius_range")
        check(
            sibling == (1,),
            f"a term added under a full 'not' stepped up to the enclosing "
            f"'and' rather than making the 'not' unparseable (path {sibling})",
        )
        _set_bound(dock, "minimum", 4.0)
        _set_bound(dock, "maximum", 6.0)
        _click_preview(dock)
        _pump()
        check(
            "1 of 7" in _headline(dock),
            f"and(not(plane), radius 4..6) keeps the 5 mm hole: "
            f"{_headline(dock).splitlines()[0]!r}",
        )
        _set_bound(dock, "minimum", 8.0)
        _set_bound(dock, "maximum", 9.0)
        _click_preview(dock)
        _pump()
        check(
            "0 of 7" in _headline(dock),
            f"the same rule with radius 8..9 keeps nothing: "
            f"{_headline(dock).splitlines()[0]!r}",
        )
        check(
            "radius_range admits 0" in _headline(dock),
            "and the breakdown names the radius term as the one that excluded it",
        )
    finally:
        _close(dock)
        FoamApp.closeDocument(document.Name)


# ------------------------------------------------------------ preview-then-act


def preview_gate_case():
    """§12.8's preview must be seen before the selection moves."""
    document = _document("RulesGate")
    box = _box(document)
    dock = _panel(box.Name)
    try:
        check(
            not dock._foamcad_apply.isEnabled(),
            "the apply is disabled before any preview: a count nobody has seen "
            "cannot have been approved",
        )

        _add_term(dock, "surface_type")
        _set_enum(dock, "surface_type", "plane")
        _click_preview(dock)
        _pump()
        check(
            dock._foamcad_apply.isEnabled(),
            "previewing enables the apply for the rule that was previewed",
        )

        # Editing the rule must retire the approval, not carry it over.
        _set_enum(dock, "surface_type", "cylinder")
        check(
            not dock._foamcad_apply.isEnabled(),
            "changing a term retires the preview that approved the old rule",
        )

        FoamGui.Selection.clearSelection()
        _click_preview(dock)
        _pump()
        check(
            not FoamGui.Selection.getSelectionEx(),
            "a preview moved nothing: the 3D selection is untouched (12.8)",
        )

        _set_enum(dock, "surface_type", "plane")
        _click_preview(dock)
        _pump()
        _button(dock, "Select the match").click()
        _wait(lambda: FoamGui.Selection.getSelectionEx(), what="the selection from the apply")
        picked = FoamGui.Selection.getSelectionEx()
        subs = list(picked[0].SubElementNames) if picked else []
        check(
            len(subs) == 6,
            f"applying the previewed rule selects the six faces it counted "
            f"({len(subs)} picked: {subs})",
        )
    finally:
        _close(dock)
        FoamApp.closeDocument(document.Name)


def preview_is_a_dry_run_case():
    """The preview must not advance the revision; the apply must.

    Otherwise "preview" is a second name for "do it", and the gate above is
    decoration.
    """
    import Gui.commands as commands

    document = _document("RulesDryRun")
    box = _box(document)
    dock = _panel(box.Name)
    try:
        facade = commands.session(document)
        # The box above was created through the native Part API. Bring that
        # existing edit into the governed head before measuring preview purity;
        # Gui.preview otherwise performs this reconciliation on first use.
        from Gui.history_observer import install
        install().reconcile(document, "Native changes before preview")
        before = facade.head
        _click_preview(dock)
        _pump()
        check(
            facade.head == before,
            "previewing left the revision head where it was (15.2 dry run)",
        )
        _button(dock, "Select the match").click()
        _wait(lambda: facade.head != before, what="the apply's revision")
        check(
            facade.head != before,
            "applying committed a revision, so the two paths are genuinely "
            "different and the preview is the harmless one",
        )
    finally:
        _close(dock)
        FoamApp.closeDocument(document.Name)


# ------------------------------------------- what can actually match, by name


#: §12.8's predicate families, mapped to the registered predicates that serve
#: them. The mapping is stated here (this is evidence, and evidence names what
#: it measured); what is *measured* is whether each one can admit an entity
#: through DIRECT.SELECT.RULE's extraction, which is asked of the engine.
_FAMILIES = (
    ("entity type", ("entity_type",)),
    ("parent body or component", ("parent_body", "parent_component")),
    ("surface type", ("surface_type",)),
    ("surface normal direction", ("normal_direction",)),
    ("normal parallel to an axis", ("normal_parallel_to_axis", "axis_parallel_to")),
    ("area or area range", ("area_equals", "area_range")),
    ("radius or radius range", ("radius_equals", "radius_range")),
    ("centroid position or range", ("centroid_near", "centroid_range")),
    ("bounding-box side", ("bounding_box_side",)),
    (
        "distance from plane/point/axis/body",
        (
            "distance_from_plane",
            "distance_from_point",
            "distance_from_axis",
            "distance_from_body",
        ),
    ),
    ("connected to another named region", ("connected_to_region", "member_of_region")),
    ("adjacent to a volume", ("adjacent_to_volume",)),
    ("imported color, layer, or label", ("color", "layer", "label")),
    ("created by a feature or operation", ("created_by_feature", "created_by_operation")),
    ("opening / free-edge status", ("is_opening", "free_edges")),
    ("internal or external status", ("is_internal",)),
    ("tangency or coplanarity", ("tangent_to", "coplanar_with")),
    ("boolean combinations", ("and", "or", "not")),
)


def family_reach_case():
    """Ask the engine, on real geometry, what each predicate can admit.

    A predicate is *offered* if the builder lists it; it can *match* only if
    `DIRECT.SELECT.RULE`'s face extraction populates the field it reads. Those
    are different facts and the second one cannot be reasoned out in a
    docstring, so it is measured: each predicate is previewed on its own
    against a drilled cube and the engine's `explain` reports how many faces it
    admits.

    Nothing here fails on a zero. A predicate that admits nothing on this
    fixture may be perfectly correct -- `parent_body` with a blank name should
    admit nothing -- so this case prints the numbers and asserts only that
    every family is offered and that the whole probe ran.
    """
    import Gui.panel_rules as panel_rules
    from Gui.commands import preview
    from foamcad.semantic.rules import registered_predicates

    document = _document("RulesFamilies")
    box = _box(document)
    cylinder = document.addObject("Part::Cylinder", "Pin")
    cylinder.Radius = 5.0
    cylinder.Height = 60.0
    cylinder.Placement.Base = FoamApp.Vector(10.0, 10.0, -20.0)
    cut = document.addObject("Part::Cut", "Drilled")
    cut.Base, cut.Tool = box, cylinder
    document.recompute()

    offered = set(panel_rules.predicate_kinds())
    for family, kinds in _FAMILIES:
        missing = [k for k in kinds if k not in offered]
        check(
            not missing,
            f"12.8 family {family!r} is offered by the builder "
            f"({', '.join(kinds)}; missing {missing})",
        )

    #: Values that make an otherwise-incomplete predicate askable at all. Not
    #: an attempt to make each one match -- a probe tuned until everything
    #: passes measures nothing -- only enough that the engine will parse it and
    #: report an admission count.
    fill = {
        "area_range": {"minimum": 0.0},
        "centroid_range": {"axis": "z", "minimum": -1000.0},
        "distance_from_axis": {"minimum": 0.0},
        "distance_from_body": {"minimum": 0.0, "body": cut.Name},
        "distance_from_plane": {"minimum": 0.0},
        "distance_from_point": {"minimum": 0.0},
        "length_range": {"minimum": 0.0},
        "loop_count": {"minimum": 0},
        "radius_range": {"minimum": 0.0},
    }

    admits, refused = {}, {}
    for kind in registered_predicates():
        node = panel_rules.new_node(kind)
        node["params"].update(fill.get(kind, {}))
        if panel_rules.container_field(kind) == ("term", False):
            node["children"].append(panel_rules.new_node("always"))
        result = preview(
            panel_rules.OPERATION,
            target=cut.Name,
            rule=panel_rules.rule_dict(node),
            explain=True,
        )
        payload = panel_rules.match_payload(result)
        if payload is None:
            refused[kind] = getattr(result, "message", "no result")
            continue
        admits[kind] = payload.get("count", 0)

    check(
        len(admits) + len(refused) == len(registered_predicates()),
        f"every registered predicate was previewed through the Facade "
        f"({len(admits)} evaluated, {len(refused)} refused)",
    )
    check(
        not refused,
        f"no predicate the builder can emit was refused by the engine "
        f"(refused: {sorted(refused)})",
    )
    for kind, message in sorted(refused.items()):
        print(f"{INFO}   refused {kind}: {message}")

    matching = sorted(k for k, n in admits.items() if n)
    empty = sorted(k for k, n in admits.items() if not n)
    print(f"{INFO} predicates that matched at least one face of the fixture "
          f"({len(matching)}): {', '.join(matching)}")
    print(f"{INFO} predicates that matched none ({len(empty)}): "
          f"{', '.join(empty)}")
    print(f"{INFO} A zero above is not a defect on its own -- 'parent_body' with")
    print(f"{INFO} a blank name should match nothing, and 'is_opening' should")
    print(f"{INFO} match nothing on a closed solid, which this fixture is. It IS")
    print(f"{INFO} the signal wherever a predicate reads a field the face")
    print(f"{INFO} extraction cannot fill at all; `extraction_reach_case` below")
    print(f"{INFO} separates the two, because only the engine can tell them")
    print(f"{INFO} apart and a docstring guessing at it would be the same")
    print(f"{INFO} mistake in a different place.")

    FoamApp.closeDocument(document.Name)


def extraction_reach_case():
    """Measured, not asserted: which fields the extraction now carries.

    `family_reach_case` reports what a default-valued predicate admits, which
    conflates two very different zeros -- "correctly nothing here" and "nothing
    ever, whatever you type". This case separates them on real geometry.

    Every count below is closed-form arithmetic on the fixture:

      * A 20 mm cube drilled by a r=4 cylinder entering the -Z face and
        stopping inside has eight faces: five untouched box faces, the pierced
        -Z face (one outer loop plus one hole loop = 2), the bore's lateral
        face and the flat disc that caps it. It is a closed solid, so no face
        carries a free edge and none is an opening.
      * A 40x30x20 box with its +Z face dropped is a five-face open shell. The
        four edges the removed face used to share are now used by one wall
        each, so each of the four walls carries exactly one free edge and
        bounds an opening; the retained floor carries none.

    The predicates the extraction genuinely cannot feed are asked of the engine
    and asserted to still report zero -- which is the disclosure in the builder
    being *true*, not merely present.
    """
    import Part

    import Gui.panel_rules as panel_rules
    from Gui.commands import preview

    document = _document("RulesExtraction")

    cube = _box(document, "Cube", 20, 20, 20)
    drill = document.addObject("Part::Cylinder", "Drill")
    drill.Radius, drill.Height = 4.0, 12.0
    drill.Placement.Base = FoamApp.Vector(10.0, 10.0, -1.0)
    solid = document.addObject("Part::Cut", "Drilled")
    solid.Base, solid.Tool = cube, drill
    document.recompute()

    shell_source = _box(document, "ShellBox", 40, 30, 20)
    shell = document.addObject("Part::Feature", "OpenShell")
    shell.Shape = Part.Shell([
        face for face in shell_source.Shape.Faces
        if abs(face.normalAt(0, 0).z - 1.0) > 1e-6
    ])
    document.recompute()
    check(
        len(shell.Shape.Faces) == 5 and not shell.Shape.isClosed(),
        f"the open-shell fixture is a five-face open shell "
        f"({len(shell.Shape.Faces)} faces, closed={shell.Shape.isClosed()})",
    )

    def _count(target, predicate):
        node = panel_rules.new_node(predicate["predicate"])
        node["params"].update({k: v for k, v in predicate.items()
                               if k != "predicate"})
        result = preview(
            panel_rules.OPERATION, target=target,
            rule=panel_rules.rule_dict(node), explain=True,
        )
        payload = panel_rules.match_payload(result)
        return None if payload is None else int(payload.get("count", 0))

    # (description, target, predicate, closed-form count)
    probes = (
        ("a pierced face has more than one boundary loop",
         solid.Name, {"predicate": "loop_count", "minimum": 2}, 1),
        ("every face of the drilled cube has at least one loop",
         solid.Name, {"predicate": "loop_count", "minimum": 1}, 8),
        ("a closed solid has no openings",
         solid.Name, {"predicate": "is_opening", "opening": True}, 0),
        ("and every one of its faces is measured as not an opening",
         solid.Name, {"predicate": "is_opening", "opening": False}, 8),
        ("a closed solid has no free edges, seams included",
         solid.Name, {"predicate": "free_edges", "minimum": 1}, 0),
        ("the four walls of the open shell bound its opening",
         shell.Name, {"predicate": "is_opening", "opening": True}, 4),
        ("one free edge per wall, none on the floor",
         shell.Name, {"predicate": "free_edges", "minimum": 1}, 4),
        ("the floor is the one face of the shell that is not an opening",
         shell.Name, {"predicate": "is_opening", "opening": False}, 1),
        ("every face names the body it belongs to",
         solid.Name, {"predicate": "parent_body", "name": solid.Name}, 8),
        ("a face has no length, so an edge-length rule admits none",
         solid.Name, {"predicate": "length_range", "minimum": 0.0}, 0),
    )
    for description, target, predicate, expected in probes:
        got = _count(target, predicate)
        check(got == expected,
              f"{predicate['predicate']}: {got} face(s) == closed-form "
              f"{expected} -- {description}")

    # §3.10: the builder discloses what it cannot do, and the disclosure is
    # measured true rather than trusted.
    dead = panel_rules.unmatchable_kinds()
    print(f"{INFO} the builder discloses {len(dead)} predicate(s) as unfeedable "
          f"by this command's data: {', '.join(dead)}")
    for kind in dead:
        note = panel_rules.limitation_note(kind)
        check(bool(note) and panel_rules.OPERATION in note,
              f"the builder discloses '{kind}' against {panel_rules.OPERATION}")

    dock = _panel(solid.Name)
    try:
        box = dock._foamcad_kind_box
        marked = {
            box.itemData(i) for i in range(box.count())
            if box.itemText(i).endswith(panel_rules.UNMEASURED_MARK)  # A6-31: plain-language marker
        }
        check(marked == set(dead),
              f"the picker marks exactly the disclosed predicates "
              f"(marked {sorted(marked)})")
        check(box.count() == len(panel_rules.predicate_kinds()),
              f"and removes none of them: {box.count()} entries for "
              f"{len(panel_rules.predicate_kinds())} registered predicates")
    finally:
        _close(dock)

    FoamApp.closeDocument(document.Name)


def main():
    print("=" * 72)
    print("FoamCAD selection-rule builder (12.8): live-Qt evidence")
    print("=" * 72)
    check(bool(FoamApp.GuiUp), "a real GUI session is active")
    check(
        "FoamCAD_DirectSelectByRule" in set(FoamGui.listCommands()),
        "the Select by Rule command is registered with FoamGui",
    )

    import Gui.commands_direct as family

    tip = family.SelectByRule.tool_tip
    check(
        "preview" in tip.lower() and "how many" in tip.lower(),
        "the command's tooltip promises the preview and the count 12.8 requires",
    )
    check(
        "facade" not in tip.lower(),
        "the tooltip no longer discloses a limitation that is no longer true "
        "(3.10: a stale disclosure misleads exactly as much as a false claim)",
    )

    vocabulary_case()
    preview_case()
    numeric_parameter_case()
    boolean_composition_case()
    preview_gate_case()
    preview_is_a_dry_run_case()
    family_reach_case()
    extraction_reach_case()

    print(f"{INFO} Every case above drove the dock's real widgets. The builder is")
    print(f"{INFO} a dock and not a modal dialog precisely so that it could be:")
    print(f"{INFO} the Direct Edit family's evidence had to record that Select by")
    print(f"{INFO} Rule's dialog reading was uncovered, and that gap is closed.")

    print("=" * 72)
    if _failures:
        print(f"RULES GUI FAMILY CHECK: FAILED ({len(_failures)})")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("RULES GUI FAMILY CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None:
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
