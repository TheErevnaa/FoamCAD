# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify the selection operations against the corpus/select/* goldens.

WHAT THIS ADDS
--------------
The §12.8 predicate engine (`foamcad/semantic/rules.py`, 39 predicates with
boolean composition, previewable match counts and re-invocation diffing) was
unit-tested against hand-built `EntityInfo` records. Unit tests prove the
predicates are self-consistent; they cannot prove that a predicate selects the
faces construction arithmetic says it should on real OCCT geometry, because
they never touch a kernel. This check does exactly that, over four operations:

  * corpus/select/intent    -> DIRECT.SELECT        (§6.1 selection intents)
  * corpus/select/rule      -> DIRECT.SELECT.RULE   (§12.8 predicates)
  * corpus/select/evaluate  -> SEM.RULE.EVALUATE    (§12.8 preview, §6.1 reinvoke)
  * corpus/select/group     -> SEM.SELECTION.SAVE   (§12.7 named selections)

and, in a fifth section, the *extraction* those predicates read: which fields
`all_face_info` fills off a real shape, and which the route cannot supply at
all. §12.8's opening, free-edge and loop predicates were previously answered
from fabricated defaults, so certifying the predicate without certifying the
data it reads certified nothing.

Every golden is closed-form construction arithmetic authored by a pure-Python
script (corpus/select/authoring/author_cases.py) that never invokes a CAD
kernel, so a match certifies the operation rather than restating its output.

TWO RULES THIS CHECK KEEPS
--------------------------
**No face is named by index.** A case names the geometric property that makes a
face unique -- surface type, normal, area, radius, plane offset -- and
`_geometry_fixtures.resolve_one` asserts exactly one face has it. OCCT face
numbering is an artefact of the modelling history; a corpus that hard-coded it
would certify the numbering.

**Counts and areas are checked together.** A rule that matched the right number
of wrong faces would pass a count-only assertion. Matching the closed-form
total area as well pins which faces, because every fixture's face areas are
pairwise distinct by construction except where the arithmetic says otherwise.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/select_corpus_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for helpers

from _evidence import find_corpus  # noqa: E402
from _geometry_fixtures import FixtureBuilder, resolve_faces, resolve_one  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

INFO = "     ->"
_failures = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def _facade():
    doc = FoamApp.newDocument("select_corpus")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_cad(facade)
    register_direct(facade)
    register_naming(facade)
    return doc, graph, facade


def _runner(facade, graph):
    def run(command_id, **params):
        _counter[0] += 1
        return facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key=f"selectcorpus-{_counter[0]}",
                params=params,
            )
        )
    return run


def _cases(corpus, operation):
    """Case directories under *corpus* whose truth declares *operation*."""
    if corpus is None or not corpus.is_dir():
        return []
    found = []
    for path in sorted(corpus.iterdir()):
        truth_path = path / "expected" / "truth.json"
        if not truth_path.exists():
            continue
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        if truth.get("operation") == operation:
            found.append((path, truth))
    return found


def _close(actual, golden, tol_rel):
    if golden == 0:
        return abs(actual) <= 1e-9
    return abs(actual - golden) / abs(golden) <= tol_rel


def _rule_definition(predicate, name=""):
    """A serialized sec 12.8 rule as SelectionRuleDefinition.from_dict reads it."""
    return {"rule_id": None, "name": name, "description": "",
            "entity_kind": "face", "predicate": predicate}


def _bind(predicate, faces, truth, target_name):
    """Resolve a case's `@...` placeholders into concrete references.

    A predicate that refers to another entity (`coplanar_with`, `tangent_to`)
    or to a body (`parent_body`) cannot be authored with a literal reference:
    the authoring script has no kernel and must not guess a face index. It
    writes a placeholder and a geometric selector, and the binding happens here
    against the geometry actually built.

    Returns (bound_predicate, note) or (None, reason) if a selector that was
    declared unique is not.
    """
    if not isinstance(predicate, dict):
        return predicate, ""

    bound = dict(predicate)

    if bound.get("reference") == "@seed":
        selector = truth.get("reference_selector")
        if selector is None:
            return None, "case declares @seed but carries no reference_selector"
        face = resolve_one(faces, selector)
        if face is None:
            return None, f"reference_selector {selector} did not match exactly one face"
        bound["reference"] = face.reference

    # `parent_body` names its operand `name`; `distance_from_body` names the
    # same thing `body`. Both are the target object's internal Name, which the
    # authoring script cannot know, so both take the placeholder.
    for key in ("name", "body"):
        if bound.get(key) == "@target":
            bound[key] = target_name

    if bound.get("references") == "@selected":
        selector = truth.get("reference_selector_all")
        if selector is None:
            return None, "case declares @selected but carries no reference_selector_all"
        matched = resolve_faces(faces, selector)
        if not matched:
            return None, f"reference_selector_all {selector} matched no face"
        bound["references"] = [f.reference for f in matched]

    for key in ("terms",):
        if key in bound:
            rebuilt = []
            for term in bound[key]:
                sub, reason = _bind(term, faces, truth, target_name)
                if sub is None:
                    return None, reason
                rebuilt.append(sub)
            bound[key] = rebuilt
    if "term" in bound:
        sub, reason = _bind(bound["term"], faces, truth, target_name)
        if sub is None:
            return None, reason
        bound["term"] = sub

    return bound, ""


def _predicate_kinds(predicate):
    """Every predicate wire name in a tree, including nested terms.

    Counting only the root would under-report: a case whose top level is `and`
    still exercises the leaves underneath it, and a coverage number that missed
    them would understate what the corpus reaches.
    """
    if not isinstance(predicate, dict):
        return set()
    kinds = {predicate.get("predicate")} - {None}
    for term in predicate.get("terms", ()):
        kinds |= _predicate_kinds(term)
    if "term" in predicate:
        kinds |= _predicate_kinds(predicate["term"])
    return kinds


# ------------------------------------------------------------- DIRECT.SELECT


def certify_intent(builder, run):
    """sec 6.1's selection intents, over fixtures whose face inventory is known."""
    corpus = find_corpus("select", "intent")
    cases = _cases(corpus, "DIRECT.SELECT")
    if not cases:
        print(f"{INFO} corpus/select/intent not found; skipping")
        return
    check(len(cases) >= 10,
          f"corpus/select/intent present with {len(cases)} case(s)")

    for case, truth in cases:
        name = case.name
        analytic = truth["analytic"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        try:
            target = builder.build(truth["fixture"])
        except Exception as exc:  # noqa: BLE001 - a fixture failure is this check's
            check(False, f"intent {name}: fixture built")
            print(f"{INFO} {exc}")
            continue

        faces = builder.faces(target)
        seed = resolve_one(faces, truth["seed"])
        if not check(seed is not None,
                     f"intent {name}: seed selector names exactly one face"):
            print(f"{INFO} selector {truth['seed']} matched "
                  f"{len(resolve_faces(faces, truth['seed']))} faces")
            continue

        result = run("DIRECT.SELECT", target=target, seed=seed.index,
                     intent=truth["intent"])
        if not check(result.succeeded, f"intent {name}: DIRECT.SELECT executed"):
            print(f"{INFO} {result.message}")
            continue

        payload = result.artifacts[0].payload
        check(payload["count"] == analytic["matched_faces"],
              f"intent {name}: {payload['count']} face(s) == closed-form "
              f"{analytic['matched_faces']} ({analytic['rule'].split(';')[0]})")
        check(_close(payload["total_area_mm2"], analytic["matched_area_mm2"], tol),
              f"intent {name}: A {payload['total_area_mm2']:.6f} == closed-form "
              f"{analytic['matched_area_mm2']:.6f} mm2")
        check(len(payload["faces"]) == payload["count"],
              f"intent {name}: the reported list and count agree")
        # §6.1: the selection engine is read-only. A selection that mutated the
        # model would make "preview" a lie.
        check(not result.created and not result.modified,
              f"intent {name}: selection is semantically inert")


# -------------------------------------------------------- DIRECT.SELECT.RULE


def certify_rule(builder, run):
    """sec 12.8's predicates, evaluated on real geometry through the direct path."""
    corpus = find_corpus("select", "rule")
    cases = _cases(corpus, "DIRECT.SELECT.RULE")
    if not cases:
        print(f"{INFO} corpus/select/rule not found; skipping")
        return
    check(len(cases) >= 20,
          f"corpus/select/rule present with {len(cases)} case(s)")

    predicates_seen = set()
    for case, truth in cases:
        name = case.name
        analytic = truth["analytic"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        try:
            target = builder.build(truth["fixture"])
        except Exception as exc:  # noqa: BLE001
            check(False, f"rule {name}: fixture built")
            print(f"{INFO} {exc}")
            continue

        faces = builder.faces(target)
        predicate, reason = _bind(truth["predicate"], faces, truth, target)
        if not check(predicate is not None, f"rule {name}: predicate bound"):
            print(f"{INFO} {reason}")
            continue
        predicates_seen.update(_predicate_kinds(truth["predicate"]))

        result = run("DIRECT.SELECT.RULE", target=target,
                     rule=_rule_definition(predicate, name=name))
        if not check(result.succeeded, f"rule {name}: DIRECT.SELECT.RULE executed"):
            print(f"{INFO} {result.message}")
            continue

        payload = result.artifacts[0].payload
        check(payload["count"] == analytic["matched_faces"],
              f"rule {name}: {payload['count']} face(s) == closed-form "
              f"{analytic['matched_faces']}")
        stats = payload["statistics"]
        check(_close(stats.get("total_area", 0.0), analytic["matched_area_mm2"], tol),
              f"rule {name}: A {stats.get('total_area', 0.0):.6f} == closed-form "
              f"{analytic['matched_area_mm2']:.6f} mm2")
        check(payload["evaluated"] == len(faces),
              f"rule {name}: evaluated {payload['evaluated']} == the fixture's "
              f"{len(faces)} faces")
        check(stats.get("count") == payload["count"],
              f"rule {name}: sec 12.8 statistics agree with the reported count")
        check(not result.created and not result.modified,
              f"rule {name}: rule evaluation is semantically inert")

    # §12.8 lists eighteen predicate families; report how many the corpus
    # actually reaches, so a shrinking corpus cannot quietly stop covering one.
    check(len(predicates_seen) >= 15,
          f"corpus/select/rule exercises {len(predicates_seen)} distinct "
          f"predicate kinds: {', '.join(sorted(predicates_seen))}")


# --------------------------------------------------------- SEM.RULE.EVALUATE


def certify_evaluate(builder, run):
    """sec 12.8 preview and sec 6.1 re-invocation, through the naming path."""
    corpus = find_corpus("select", "evaluate")
    cases = _cases(corpus, "SEM.RULE.EVALUATE")
    if not cases:
        print(f"{INFO} corpus/select/evaluate not found; skipping")
        return
    check(len(cases) >= 5,
          f"corpus/select/evaluate present with {len(cases)} case(s)")

    for case, truth in cases:
        name = case.name
        analytic = truth["analytic"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        try:
            target = builder.build(truth["fixture"])
        except Exception as exc:  # noqa: BLE001
            check(False, f"evaluate {name}: fixture built")
            print(f"{INFO} {exc}")
            continue

        faces = builder.faces(target)
        predicate, reason = _bind(truth["predicate"], faces, truth, target)
        if not check(predicate is not None, f"evaluate {name}: predicate bound"):
            print(f"{INFO} {reason}")
            continue
        rule = _rule_definition(predicate, name=name)

        params = {"target": target, "rule": rule}
        if truth.get("explain"):
            params["explain"] = True

        # §6.1 re-invocation: the "previous" match a case compares against is
        # itself construction-derived. "@expected" is the full closed-form
        # match (so the diff must be empty); "@first_only" is its first member
        # (so the diff must be exactly one addition).
        previous_spec = truth.get("previous")
        if previous_spec is not None:
            preview = run("SEM.RULE.EVALUATE", target=target, rule=rule)
            if not check(preview.succeeded,
                         f"evaluate {name}: baseline evaluation executed"):
                print(f"{INFO} {preview.message}")
                continue
            entities = list(preview.artifacts[0].payload["entities"])
            if previous_spec == "@expected":
                params["previous"] = entities
            elif previous_spec == "@first_only":
                params["previous"] = entities[:1]
            else:  # pragma: no cover - a case would have to invent a spec
                check(False, f"evaluate {name}: unknown previous spec {previous_spec!r}")
                continue

        result = run("SEM.RULE.EVALUATE", **params)
        if not check(result.succeeded, f"evaluate {name}: SEM.RULE.EVALUATE executed"):
            print(f"{INFO} {result.message}")
            continue

        payload = result.artifacts[0].payload
        check(payload["count"] == analytic["matched_faces"],
              f"evaluate {name}: {payload['count']} entit(ies) == closed-form "
              f"{analytic['matched_faces']}")
        check(payload["evaluated"] == truth["evaluated"],
              f"evaluate {name}: evaluated {payload['evaluated']} == closed-form "
              f"{truth['evaluated']}")
        stats = payload["statistics"]
        check(_close(stats.get("total_area", 0.0), analytic["matched_area_mm2"], tol),
              f"evaluate {name}: A {stats.get('total_area', 0.0):.6f} == closed-form "
              f"{analytic['matched_area_mm2']:.6f} mm2")

        if "min_area" in truth:
            check(_close(stats.get("min_area", 0.0), truth["min_area"], tol),
                  f"evaluate {name}: sec 6.1 statistics min_area "
                  f"{stats.get('min_area', 0.0):.6f} == closed-form {truth['min_area']:.6f}")
            check(_close(stats.get("max_area", 0.0), truth["max_area"], tol),
                  f"evaluate {name}: sec 6.1 statistics max_area "
                  f"{stats.get('max_area', 0.0):.6f} == closed-form {truth['max_area']:.6f}")

        if "diff" in truth:
            diff = payload.get("diff")
            golden = truth["diff"]
            if check(diff is not None, f"evaluate {name}: a diff was reported"):
                check(len(diff["added"]) == golden["added"]
                      and len(diff["removed"]) == golden["removed"]
                      and len(diff["retained"]) == golden["retained"],
                      f"evaluate {name}: sec 6.1 reinvoke diff +{len(diff['added'])} "
                      f"-{len(diff['removed'])} ={len(diff['retained'])} == closed-form "
                      f"+{golden['added']} -{golden['removed']} ={golden['retained']}")
                check(diff["stable"] is golden["stable"]
                      and diff["churn"] == golden["churn"],
                      f"evaluate {name}: churn {diff['churn']} == closed-form "
                      f"{golden['churn']} (stable={golden['stable']})")

        if "explain" in truth:
            explain = payload.get("explain")
            if check(explain is not None, f"evaluate {name}: an explanation was reported"):
                admits = {t["predicate"]: t["admits"] for t in explain["terms"]}
                for term in truth["explain"]:
                    check(admits.get(term["predicate"]) == term["admits"],
                          f"evaluate {name}: term {term['predicate']!r} admits "
                          f"{admits.get(term['predicate'])} == closed-form "
                          f"{term['admits']}")
                check(explain["count"] == analytic["matched_faces"],
                      f"evaluate {name}: the explanation's count agrees with the preview")

        # §6.1: "there must not be separate incompatible selection models."
        if truth.get("parity_with") == "DIRECT.SELECT.RULE":
            twin = run("DIRECT.SELECT.RULE", target=target, rule=rule)
            if check(twin.succeeded, f"evaluate {name}: the direct twin executed"):
                check(list(twin.artifacts[0].payload["faces"]) == list(payload["entities"]),
                      f"evaluate {name}: DIRECT.SELECT.RULE and SEM.RULE.EVALUATE "
                      f"return the identical reference list for one rule")

        check(not result.created and not result.modified,
              f"evaluate {name}: evaluation is semantically inert")


# -------------------------------------------------------- SEM.SELECTION.SAVE


def certify_group(builder, run):
    """sec 12.7's named-selection modes, over construction-derived membership."""
    corpus = find_corpus("select", "group")
    cases = _cases(corpus, "SEM.SELECTION.SAVE")
    if not cases:
        print(f"{INFO} corpus/select/group not found; skipping")
        return
    check(len(cases) >= 4,
          f"corpus/select/group present with {len(cases)} case(s)")

    for case, truth in cases:
        name = case.name
        try:
            target = builder.build(truth["fixture"])
        except Exception as exc:  # noqa: BLE001
            check(False, f"group {name}: fixture built")
            print(f"{INFO} {exc}")
            continue

        # Members are never a literal list in the corpus: they are whatever a
        # rule whose count is closed form resolved to, so the saved group's
        # size is provable rather than transcribed.
        members = None
        if "members_from" in truth:
            found = run("SEM.RULE.EVALUATE", target=target,
                        rule=_rule_definition(truth["members_from"]))
            if not check(found.succeeded, f"group {name}: membership rule evaluated"):
                print(f"{INFO} {found.message}")
                continue
            members = list(found.artifacts[0].payload["entities"])

        selection_name = f"sel_{name}"

        # §6.1 conversion: save it static first, then re-save it carrying a
        # rule. The mode must move and `replaced` must be reported.
        first_id = None
        if truth.get("convert_from") == "static":
            first = run("SEM.SELECTION.SAVE", name=selection_name, members=members)
            if not check(first.succeeded, f"group {name}: static group saved first"):
                print(f"{INFO} {first.message}")
                continue
            check(first.artifacts[0].payload["mode"] == "static",
                  f"group {name}: the group starts as a sec 12.7 static selection")
            first_id = str(first.artifacts[0].payload.get("selection_id") or "")

        params = {"name": selection_name}
        if truth["mode"] in ("static", "hybrid"):
            params["members"] = members
        if "rule_predicate" in truth:
            params["rule"] = _rule_definition(truth["rule_predicate"])

        result = run("SEM.SELECTION.SAVE", **params)
        if not check(result.succeeded, f"group {name}: SEM.SELECTION.SAVE executed"):
            print(f"{INFO} {result.message}")
            continue

        payload = result.artifacts[0].payload
        check(payload["mode"] == truth["mode"],
              f"group {name}: sec 12.7 mode {payload['mode']!r} == expected "
              f"{truth['mode']!r}")
        check(payload["member_count"] == truth["member_count"],
              f"group {name}: {payload['member_count']} member(s) == closed-form "
              f"{truth['member_count']}")

        if "replaced" in truth:
            check(payload["replaced"] is truth["replaced"],
                  f"group {name}: sec 6.1 conversion reports replaced="
                  f"{truth['replaced']}")

        if "resolves_to" in truth:
            # A rule-bearing group must still resolve to the closed-form count
            # when its rule is re-evaluated -- that is what makes it dynamic.
            again = run("SEM.RULE.EVALUATE", target=target,
                        rule=payload["rule"])
            if check(again.succeeded, f"group {name}: the saved rule re-evaluates"):
                resolved = again.artifacts[0].payload["count"]
                check(resolved == truth["resolves_to"],
                      f"group {name}: the saved rule resolves to {resolved} "
                      f"== closed-form {truth['resolves_to']}")

        if truth["mode"] in ("rule", "hybrid"):
            check(payload["rule"] is not None,
                  f"group {name}: a {truth['mode']} selection carries its rule")

        # §12.7 identity. A minted ULID cannot have a literal golden without
        # the golden becoming a transcription of the output, so the case states
        # the two invariants instead: the ID exists, and re-saving the same
        # group does not reissue it. Both are falsifiable -- the operation
        # shipped for a while reporting `selection_id: ""` for every group it
        # saved, which passed every count assertion above.
        identity = truth.get("identity")
        if identity:
            selection_id = str(payload.get("selection_id") or "")
            if identity.get("assigned"):
                check(bool(selection_id),
                      f"group {name}: sec 12.7 the saved group carries a "
                      f"selection_id ({selection_id or '<empty>'})")
            if identity.get("preserved_on_replace"):
                check(bool(first_id) and selection_id == first_id,
                      f"group {name}: sec 6.1 conversion keeps the identity it "
                      f"was minted with ({first_id or '<empty>'} -> "
                      f"{selection_id or '<empty>'}), so a pointer at the group "
                      f"survives the widening")


# ------------------------------------------------- what the extraction fills


def _fixture_named(fixture_id):
    """The fixture block a rule case declares, read from the corpus itself.

    Read rather than restated so the dimensions this section verifies against
    are provably the dimensions the goldens were derived from -- the same rule
    `_geometry_fixtures` states for the builders.
    """
    for _case, truth in _cases(find_corpus("select", "rule"), "DIRECT.SELECT.RULE"):
        if truth["fixture"]["id"] == fixture_id:
            return truth["fixture"]
    return None


def certify_extraction(builder, run):
    """The fields DIRECT.SELECT.RULE's face extraction populates (sec 6.1, 12.8).

    The cases above certify what the predicates *select*. This section
    certifies what they have to read to select it, because those are different
    claims and the second one failed silently for a long time: `loop_count`,
    `free_edge_count` and `is_opening` were never extracted at all and carried
    fabricated defaults (one loop, no free edges, not an opening), so a rule
    asking about any of them was answered from data nobody had measured.

    §6.1 forbids two selection models, so this reads exactly the extraction the
    handler reads -- `all_face_info` -- rather than a second copy of it.
    """
    from foamcad.direct.handlers import all_face_info  # noqa: PLC0415
    from foamcad.semantic.rules import (  # noqa: PLC0415
        FACE_EXTRACTION_FIELDS,
        unmatchable_predicates,
    )

    shell_fixture = _fixture_named("open_shell_40x30x20_no_top")
    if not check(shell_fixture is not None,
                 "corpus/select/rule declares the open-shell fixture"):
        return

    target = builder.build(shell_fixture)
    owner = builder.object(target)
    shape = owner.Shape
    base = shell_fixture["base"]

    # The fixture is what the cases say it is, checked from raw topology
    # before anything is certified against it. A box has six faces and twelve
    # edges; dropping one face keeps all twelve, because the four edges it
    # bounded are still used by the walls -- which is exactly why they are now
    # free, and the reason the goldens say four.
    check(not shape.isClosed(),
          "extraction: the open-shell fixture is genuinely open")
    check(len(shape.Faces) == 5,
          f"extraction: the fixture has {len(shape.Faces)} face(s) == 6 - 1")
    check(len(shape.Edges) == 12,
          f"extraction: the fixture has {len(shape.Edges)} edge(s) == a box's 12")

    faces = all_face_info(shape, owner)
    for name in ("loop_count", "free_edge_count", "is_opening", "bounds"):
        absent = [f.reference for f in faces if getattr(f, name) is None]
        check(not absent,
              f"extraction: every face carries a measured {name} "
              f"(absent on {absent})")

    check(all(f.object_name == target for f in faces),
          f"extraction: every face names its parent body {target!r} "
          f"(12.8: parent body or component)")
    # No assembly container in this document, so the component is empty. That
    # is a measured absence and not a gap: `parent_component` correctly matches
    # nothing here, and would match if the body were inside an App::Part.
    check(all(f.component == "" for f in faces),
          "extraction: no face claims a component, the fixture having no "
          "assembly container")

    # sec 12.8 "the entity's own bounding box": each face's box is the box of
    # the solid flattened onto that face, so their union is the whole box.
    lows = [min(f.bounds[i] for f in faces) for i in range(3)]
    highs = [max(f.bounds[i + 3] for f in faces) for i in range(3)]
    want_high = [float(base["length"]), float(base["width"]), float(base["height"])]
    check(lows == [0.0, 0.0, 0.0] and highs == want_high,
          f"extraction: the union of the face bounds is the fixture box "
          f"{lows} -> {highs} == [0, 0, 0] -> {want_high}")

    # sec 3.10: what this route cannot supply is named, not left to be
    # discovered as a rule that always reports zero.
    dead = unmatchable_predicates(FACE_EXTRACTION_FIELDS)
    expected = (
        "color", "created_by_feature", "created_by_operation",
        "has_tag", "label", "layer", "length_range",
    )
    check(tuple(dead) == expected,
          f"extraction: the predicates this route cannot feed are exactly "
          f"{list(expected)} (engine reports {list(dead)})")
    print(f"{INFO} those seven read import metadata (8.3), the revision "
          f"journal, or an edge length; none reaches a face record.")


def _section(label, fn, *args) -> None:
    """Run one certify section, converting an abort into a visible failure.

    A KeyError from corpus schema drift used to escape `main()`. Because
    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing the traceback, every later section silently stopped running while
    the runner still graded the check PASS on its partial [PASS] count.

    A section that cannot run is a failure of that section, and must not take
    the others down with it -- the same rule 10.3 states for batch defeaturing.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def main() -> int:
    print("=" * 72)
    print("FoamCAD selection corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    doc, graph, facade = _facade()
    run = _runner(facade, graph)
    builder = FixtureBuilder(run, Quantity, doc)

    _section("[1] Certify DIRECT.SELECT against corpus/select/intent",
             certify_intent, builder, run)
    _section("[2] Certify DIRECT.SELECT.RULE against corpus/select/rule",
             certify_rule, builder, run)
    _section("[3] Certify SEM.RULE.EVALUATE against corpus/select/evaluate",
             certify_evaluate, builder, run)
    _section("[4] Certify SEM.SELECTION.SAVE against corpus/select/group",
             certify_group, builder, run)
    _section("[5] Certify DIRECT.SELECT.RULE's face extraction",
             certify_extraction, builder, run)
    FoamApp.closeDocument(doc.Name)

    print("\n" + "=" * 72)
    if _failures:
        print(f"SELECT CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("SELECT CORPUS CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
