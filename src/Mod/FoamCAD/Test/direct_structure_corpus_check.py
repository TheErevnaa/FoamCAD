# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify the structural direct-edit operations against corpus/direct/* goldens.

The Capability Assurance Matrix requires every V1 `certification_corpus` path to
exist AND be exercised. `direct_corpus_check.py` covers the pull/combine/move-
face/offset-face/select/stack/replace classes; this check covers the five V1
direct-edit rows that had a corpus path but no corpus evidence:

  * DIRECT.SELECT.RULE     -> corpus/direct/select/rule
  * DIRECT.MOVE.COMPONENT  -> corpus/direct/move/component
  * DIRECT.SPLIT.FACE      -> corpus/direct/combine   (top level)
  * DIRECT.IMPRINT         -> corpus/direct/combine   (top level)
  * DIRECT.SHELL           -> corpus/direct/offset/shell

and the two post-V1 structural rows:

  * DIRECT.STACK.REORDER   -> corpus/direct/stack/reorder
  * DIRECT.SECTION_EDIT    -> corpus/direct/section

Every golden is closed-form and construction-derived (authored in
corpus/direct/*/authoring by pure-Python scripts that never invoke a CAD
kernel), so a match certifies the operation rather than recording its output.

WHY THE SUBFAMILY DIRECTORIES
-----------------------------
`Test/direct_corpus_check.py` iterates *every* top-level case directory of
corpus/direct/{select,move,offset} and executes each one as, respectively, a
DIRECT.SELECT, a DIRECT.MOVE.FACE-or-BODY, and a DIRECT.OFFSET.FACE case --
without filtering on the truth.json "operation" key. A case for a different
operation placed at those top levels would be run as the wrong operation and
would crash or fail that check. The three families therefore keep their new
operations in subfamily directories (`select/rule/`, `move/component/`,
`offset/shell/`), which that iteration never descends into.

corpus/direct/combine is the exception: every consumer of the combine family
already filters by the truth.json "operation" key (direct_corpus_check selects
DIRECT.COMBINE.{MERGE,SUBTRACT,INTERSECT} for one pass and DIRECT.SPLIT.BODY for
another), so DIRECT.SPLIT.FACE and DIRECT.IMPRINT cases sit at the top level and
are simply ignored by those passes. This check filters by "operation" in every
family, including the subfamilies, so it stays correct either way.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/direct_structure_corpus_check.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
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
    doc = FoamApp.newDocument("direct_structure_corpus")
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
    return doc, graph, facade


def run(facade, graph, command_id, **params):
    _counter[0] += 1
    return facade.execute(
        Command(
            command_id=command_id,
            actor=Actor.USER,
            source=Source.GUI,
            expected_revision=graph.head,
            idempotency_key=f"directstruct-{_counter[0]}",
            params=params,
        )
    )


def _q(v):
    return Quantity(v, "mm")


def _name(prefix, case_name):
    """A FoamCAD-legal object name derived from a case name."""
    return f"{prefix}_{re.sub(r'[^0-9A-Za-z_]', '_', case_name)}"[:40]


def _box_params(p):
    kw = dict(kind="box", length=_q(p["length"]), width=_q(p["width"]), height=_q(p["height"]))
    if "position" in p:
        kw["position"] = tuple(_q(c) for c in p["position"])
    return kw


def _measure(facade, graph, ident):
    result = run(facade, graph, "CAD.MEASURE", target=ident)
    if not result.succeeded or not result.artifacts:
        return None
    return result.artifacts[0].payload


def _plus_z_face_index(doc, ident):
    """1-based index of the face whose outward normal is +Z (never a guess)."""
    shape = doc.getObject(ident).Shape
    for i, face in enumerate(shape.Faces, start=1):
        try:
            n = face.normalAt(0, 0)
        except Exception:  # noqa: BLE001
            continue
        if abs(n.z - 1) < 1e-6 and abs(n.x) < 1e-6 and abs(n.y) < 1e-6:
            return i
    return None


def _cases(corpus, operation):
    """Case directories under *corpus* whose truth declares *operation*.

    Each family here now speaks one schema, so every case an operation claims
    is a case this check can run. There used to be a `requires` filter that
    named the keys a section needed and reported the cases missing them as
    uncertified, because these families carried two authoring generations whose
    schemas differed. It went with the second generation: one authoring script
    per family now emits every case, so a missing key is a bug rather than a
    dialect, and reading it should fail loudly instead of quietly dropping the
    case. `_section` still turns any such abort into a visible failure of that
    section alone.
    """
    if corpus is None or not corpus.is_dir():
        return []
    found = []
    for path in sorted(corpus.iterdir()):
        truth_path = path / "expected" / "truth.json"
        if not truth_path.exists():
            continue
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        if truth.get("operation") != operation:
            continue
        found.append((path, truth))
    return found


def _close(actual, golden, tol_rel):
    if golden == 0:
        return abs(actual) <= 1e-9
    return abs(actual - golden) / abs(golden) <= tol_rel


def _vectors_close(actual, golden, tol_abs):
    if actual is None or len(actual) != len(golden):
        return False
    return all(abs(a - g) <= tol_abs for a, g in zip(actual, golden))


# ------------------------------------------------------- DIRECT.SELECT.RULE


def _rule_params(rule):
    """Build the facade params for a rule.

    `min_area`/`max_area` go through `to_scalar`, which requires a
    *dimensionless* Quantity -- the value is an mm^2 magnitude by convention and
    a `mm^2` unit is rejected. `min_radius`/`max_radius` are lengths.
    """
    params = {}
    for key in ("surface_type",):
        if rule.get(key) is not None:
            params[key] = str(rule[key])
    for key in ("min_area", "max_area"):
        if rule.get(key) is not None:
            params[key] = Quantity(float(rule[key]), "")
    for key in ("min_radius", "max_radius"):
        if rule.get(key) is not None:
            params[key] = _q(float(rule[key]))
    if rule.get("internal") is not None:
        params["internal"] = bool(rule["internal"])
    return params


def certify_select_rule(facade, graph, doc):
    corpus = find_corpus("direct", "select")
    corpus = (corpus / "rule") if corpus is not None else None
    cases = _cases(corpus, "DIRECT.SELECT.RULE")
    if not cases:
        print(f"{INFO} corpus/direct/select/rule not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/select/rule present with {len(cases)} case(s)")

    for case, truth in cases:
        golden_n = truth["analytic"]["matched_faces"]
        golden_area = truth["analytic"]["matched_area_mm2"]
        tol = float((truth.get("tolerance_basis") or {}).get("derived_tol_rel", 1e-9))

        box = run(facade, graph, "CAD.PRIMITIVE.CREATE",
                  name=_name("SR", case.name), **_box_params(truth["base"]))
        if not check(box.succeeded, f"select.rule {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier
        shape = doc.getObject(box_id).Shape
        before = (len(shape.Faces), round(shape.Volume, 9))
        check(before[0] == truth["expect"]["total_faces"],
              f"select.rule {case.name}: base has {before[0]} faces == {truth['expect']['total_faces']}")

        result = run(facade, graph, "DIRECT.SELECT.RULE",
                     target=box_id, **_rule_params(truth["rule"]))
        if not check(result.succeeded and result.artifacts,
                     f"select.rule {case.name}: DIRECT.SELECT.RULE executed"):
            print(f"{INFO} {result.message}")
            continue

        payload = result.artifacts[0].payload
        faces = payload.get("faces", [])
        check(payload.get("count") == len(faces) == golden_n,
              f"select.rule {case.name}: matched {len(faces)} face(s) == closed-form {golden_n}")

        # The rule is the geometric predicate; the area of whatever it returned
        # must equal the closed-form area of the set the predicate describes.
        try:
            area = sum(shape.Faces[int(ref[4:]) - 1].Area for ref in faces)
        except (ValueError, IndexError):
            check(False, f"select.rule {case.name}: returned an unresolvable face reference")
            continue
        check(_close(area, golden_area, tol),
              f"select.rule {case.name}: matched area {area:.6f} vs closed-form "
              f"{golden_area:.6f} (mm^2)")

        # 12.8: a rule is previewable -- evaluating it must not change the model.
        after_shape = doc.getObject(box_id).Shape
        after = (len(after_shape.Faces), round(after_shape.Volume, 9))
        check(after == before and not result.created,
              f"select.rule {case.name}: semantically inert (model unchanged, nothing created)")


# ---------------------------------------------------- DIRECT.MOVE.COMPONENT


def certify_move_component(facade, graph, doc):
    corpus = find_corpus("direct", "move")
    corpus = (corpus / "component") if corpus is not None else None
    cases = _cases(corpus, "DIRECT.MOVE.COMPONENT")
    if not cases:
        print(f"{INFO} corpus/direct/move/component not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/move/component present with {len(cases)} case(s)")

    for case, truth in cases:
        analytic = truth["analytic"]
        tol = float((truth.get("tolerance_basis") or {}).get("derived_tol_rel", 1e-9))
        tol_abs = float((truth.get("tolerance_basis") or {}).get(
            "derived_tol_abs_mm",
            (truth.get("tolerance_basis") or {}).get("derived_tol_abs", 1e-9),
        ))

        box = run(facade, graph, "CAD.PRIMITIVE.CREATE",
                  name=_name("MC", case.name), **_box_params(truth["base"]))
        if not check(box.succeeded, f"move.component {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier

        # BUG-264 NEW-9: a move keeps the component's name; name is refused.
        result = run(facade, graph, "DIRECT.MOVE.COMPONENT", target=box_id,
                     position=tuple(_q(c) for c in truth["position"]))
        if not check(result.succeeded, f"move.component {case.name}: DIRECT.MOVE.COMPONENT executed"):
            print(f"{INFO} {result.message}")
            continue

        # Placement is a live property (7.3), so the component is modified in
        # place rather than replaced; measure the component itself.
        check(not result.created and any(m.identifier == box_id for m in result.modified),
              f"move.component {case.name}: modified in place, no new object")

        props = _measure(facade, graph, box_id)
        if not check(props is not None, f"move.component {case.name}: measured"):
            continue

        check(_close(props["volume_mm3"], analytic["volume_mm3"], tol),
              f"move.component {case.name}: V {props['volume_mm3']:.6f} vs invariant "
              f"{analytic['volume_mm3']:.6f}")
        check(_close(props["area_mm2"], analytic["area_mm2"], tol),
              f"move.component {case.name}: A {props['area_mm2']:.6f} vs invariant "
              f"{analytic['area_mm2']:.6f}")
        bb = props["bounding_box_mm"]
        check(_vectors_close(bb["min"], analytic["bbox_min_mm"], tol_abs),
              f"move.component {case.name}: bbox min {bb['min']} == commanded position "
              f"{analytic['bbox_min_mm']}")
        check(_vectors_close(bb["max"], analytic["bbox_max_mm"], tol_abs),
              f"move.component {case.name}: bbox max {bb['max']} == position + extents "
              f"{analytic['bbox_max_mm']}")
        check(_vectors_close(props.get("center_of_mass_mm"), analytic["centroid_mm"], tol_abs),
              f"move.component {case.name}: centroid {props.get('center_of_mass_mm')} == "
              f"position + half extents {analytic['centroid_mm']}")
        check(props["solids"] == truth["expect"]["solids"] and props["is_valid"],
              f"move.component {case.name}: one valid solid")


# -------------------------------------------------------- DIRECT.SPLIT.FACE


def certify_split_face(facade, graph, doc):
    corpus = find_corpus("direct", "combine")
    cases = _cases(corpus, "DIRECT.SPLIT.FACE")
    if not cases:
        print(f"{INFO} no DIRECT.SPLIT.FACE cases in corpus/direct/combine; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/combine has {len(cases)} split-face case(s)")

    for case, truth in cases:
        base = truth["base"]
        analytic = truth["analytic"]
        tol = float((truth.get("tolerance_basis") or {}).get("derived_tol_rel", 1e-9))

        b = run(facade, graph, "CAD.PRIMITIVE.CREATE",
                name=_name("SFB", case.name), **_box_params(base))
        if not check(b.succeeded, f"split.face {case.name}: base box created"):
            continue
        base_id = b.created[0].identifier
        faces_before = len(doc.getObject(base_id).Shape.Faces)
        check(faces_before == analytic["faces_before"],
              f"split.face {case.name}: base has {faces_before} faces == {analytic['faces_before']}")

        # The tool is a plane normal to +Z at z = cut_z, extended well beyond
        # the base in x and y so it behaves as a half-space boundary.
        margin = float(max(base["length"], base["width"])) + 10.0
        plane = doc.addObject("Part::Feature", _name("SFT", case.name))
        plane.Shape = Part.makePlane(
            float(base["length"]) + 2 * margin,
            float(base["width"]) + 2 * margin,
            FoamApp.Vector(-margin, -margin, float(truth["cut_z"])),
        )
        doc.recompute()

        r = run(facade, graph, "DIRECT.SPLIT.FACE", base=base_id, tool=plane.Name,
                name=_name("SFR", case.name))
        if not check(r.succeeded, f"split.face {case.name}: DIRECT.SPLIT.FACE executed"):
            print(f"{INFO} {r.message}")
            continue

        payload = r.artifacts[0].payload if r.artifacts else {}
        check(payload.get("faces_before") == analytic["faces_before"]
              and payload.get("faces_after") == analytic["faces_after"],
              f"split.face {case.name}: {payload.get('faces_before')} -> "
              f"{payload.get('faces_after')} faces == closed-form "
              f"{analytic['faces_before']} -> {analytic['faces_after']}")

        props = _measure(facade, graph, r.created[0].identifier)
        if not check(props is not None, f"split.face {case.name}: measured"):
            continue
        check(props["faces"] == analytic["faces_after"],
              f"split.face {case.name}: result carries {props['faces']} faces == "
              f"{analytic['faces_after']} (4 lateral splits + 1 section)")
        check(props["solids"] == analytic["solids"],
              f"split.face {case.name}: {props['solids']} piece(s) == {analytic['solids']}")
        check(_close(props["volume_mm3"], analytic["total_volume_mm3"], tol),
              f"split.face {case.name}: total V {props['volume_mm3']:.6f} vs conserved "
              f"{analytic['total_volume_mm3']:.6f}")
        check(_close(props["area_mm2"], analytic["total_area_mm2"], tol),
              f"split.face {case.name}: A {props['area_mm2']:.6f} vs closed-form "
              f"{analytic['total_area_mm2']:.6f} (section face bounds both pieces)")

        shape = doc.getObject(r.created[0].identifier).Shape
        pieces = sorted(round(s.Volume, 9) for s in shape.Solids)
        golden_pieces = sorted(analytic["piece_volumes_mm3"])
        check(len(pieces) == len(golden_pieces)
              and all(_close(a, g, tol) for a, g in zip(pieces, golden_pieces)),
              f"split.face {case.name}: piece volumes {pieces} vs closed-form {golden_pieces}")


# ------------------------------------------------------------ DIRECT.IMPRINT


def certify_imprint(facade, graph, doc):
    corpus = find_corpus("direct", "combine")
    cases = _cases(corpus, "DIRECT.IMPRINT")
    if not cases:
        print(f"{INFO} no DIRECT.IMPRINT cases in corpus/direct/combine; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/combine has {len(cases)} imprint case(s)")

    for case, truth in cases:
        operands = truth["operands"]
        analytic = truth["analytic"]
        tol = float((truth.get("tolerance_basis") or {}).get("derived_tol_rel", 1e-9))

        base = run(facade, graph, "CAD.PRIMITIVE.CREATE",
                   name=_name("IMB", case.name), **_box_params(operands["base"]))
        tool = run(facade, graph, "CAD.PRIMITIVE.CREATE",
                   name=_name("IMT", case.name), **_box_params(operands["tool"]))
        if not check(base.succeeded and tool.succeeded, f"imprint {case.name}: operands created"):
            continue
        base_id = base.created[0].identifier

        r = run(facade, graph, "DIRECT.IMPRINT", base=base_id,
                tool=tool.created[0].identifier, name=_name("IMR", case.name))
        if not check(r.succeeded, f"imprint {case.name}: DIRECT.IMPRINT executed"):
            print(f"{INFO} {r.message}")
            continue

        payload = r.artifacts[0].payload if r.artifacts else {}
        check(_close(payload.get("volume_before_mm3", 0.0), analytic["base_volume_mm3"], tol),
              f"imprint {case.name}: base V before {payload.get('volume_before_mm3')} == "
              f"{analytic['base_volume_mm3']}")
        check(int(payload.get("edges_after", 0)) > int(payload.get("edges_before", 0)),
              f"imprint {case.name}: edges imprinted "
              f"({payload.get('edges_before')} -> {payload.get('edges_after')})")

        props = _measure(facade, graph, r.created[0].identifier)
        if not check(props is not None, f"imprint {case.name}: measured"):
            continue
        check(props["solids"] == analytic["solids"],
              f"imprint {case.name}: {props['solids']} fragment(s) == predicted "
              f"{analytic['solids']}")
        check(_close(props["volume_mm3"], analytic["total_volume_mm3"], tol),
              f"imprint {case.name}: total V {props['volume_mm3']:.6f} vs "
              f"inclusion-exclusion Vb+Vt-Vint {analytic['total_volume_mm3']:.6f}")
        check(props["is_valid"], f"imprint {case.name}: result is a valid shape")

        shape = doc.getObject(r.created[0].identifier).Shape
        frags = sorted(round(s.Volume, 9) for s in shape.Solids)
        golden_frags = sorted(analytic["fragment_volumes_mm3"])
        check(len(frags) == len(golden_frags)
              and all(_close(a, g, tol) for a, g in zip(frags, golden_frags)),
              f"imprint {case.name}: fragment volumes {frags} vs closed-form {golden_frags}")


# -------------------------------------------------------------- DIRECT.SHELL


def certify_shell(facade, graph, doc):
    corpus = find_corpus("direct", "offset")
    corpus = (corpus / "shell") if corpus is not None else None
    cases = _cases(corpus, "DIRECT.SHELL")
    if not cases:
        print(f"{INFO} corpus/direct/offset/shell not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/offset/shell present with {len(cases)} case(s)")

    for case, truth in cases:
        analytic = truth["analytic"]
        tol = float((truth.get("tolerance_basis") or {}).get("derived_tol_rel", 1e-9))

        box = run(facade, graph, "CAD.PRIMITIVE.CREATE",
                  name=_name("SH", case.name), **_box_params(truth["base"]))
        if not check(box.succeeded, f"shell {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier

        if truth["open_face_selection"] != "plus_z":
            check(False, f"shell {case.name}: unknown open_face_selection")
            continue
        top = _plus_z_face_index(doc, box_id)
        if not check(top is not None, f"shell {case.name}: located +Z face by its normal"):
            continue

        r = run(facade, graph, "DIRECT.SHELL", base=box_id, faces=[top],
                thickness=_q(truth["thickness"]), inward=bool(truth.get("inward", True)),
                name=_name("SHR", case.name))
        if not check(r.succeeded, f"shell {case.name}: DIRECT.SHELL executed"):
            print(f"{INFO} {r.message}")
            continue

        props = _measure(facade, graph, r.created[0].identifier)
        if not check(props is not None, f"shell {case.name}: measured"):
            continue
        check(_close(props["volume_mm3"], analytic["volume_mm3"], tol),
              f"shell {case.name}: V {props['volume_mm3']:.6f} vs closed-form "
              f"l*w*h - (l-2t)*(w-2t)*(h-t) = {analytic['volume_mm3']:.6f}")
        check(_close(props["area_mm2"], analytic["area_mm2"], tol),
              f"shell {case.name}: A {props['area_mm2']:.6f} vs closed-form "
              f"outer+inner+rim = {analytic['area_mm2']:.6f}")
        check(props["faces"] == analytic["faces"],
              f"shell {case.name}: {props['faces']} faces == closed-form "
              f"{analytic['faces']} (5 outer + 5 inner + 1 rim)")
        check(props["solids"] == truth["expect"]["solids"] and props["is_valid"]
              and props["is_closed"],
              f"shell {case.name}: one valid closed solid")


# -------------------------------------------------------- DIRECT.STACK.REORDER


_FACE_PREDICATES = {
    "plus_z": ("Z", "max"),
    "minus_z": ("Z", "min"),
    "plus_x": ("X", "max"),
    "minus_x": ("X", "min"),
}


def _face_by_predicate(doc, ident, predicate):
    """1-based index of the planar face the case's predicate names.

    Never a stored index: a guessed index certifies the numbering the case
    happened to be authored against, not the operation. `new_plus_z` is the
    same predicate as `plus_z` -- the topmost face -- evaluated against
    whatever the stack has produced so far, which is precisely how a dependent
    edit comes to name a face its predecessor created.
    """
    if predicate == "new_plus_z":
        predicate = "plus_z"
    if predicate not in _FACE_PREDICATES:
        return None
    axis, end = _FACE_PREDICATES[predicate]
    shape = doc.getObject(ident).Shape
    box = shape.BoundBox
    value = {
        ("X", "min"): box.XMin, ("X", "max"): box.XMax,
        ("Z", "min"): box.ZMin, ("Z", "max"): box.ZMax,
    }[(axis, end)]
    for i, face in enumerate(shape.Faces, start=1):
        if type(face.Surface).__name__ != "Plane":
            continue
        fb = face.BoundBox
        lo, hi = {"X": (fb.XMin, fb.XMax), "Z": (fb.ZMin, fb.ZMax)}[axis]
        if abs(lo - value) < 1e-7 and abs(hi - value) < 1e-7:
            return i
    return None


def certify_stack_reorder(facade, graph, doc):
    """DIRECT.STACK.REORDER against corpus/direct/stack/reorder.

    Artifact 1 gives this row four words of limitation -- "Safe only when
    independent" -- so half the corpus is refusals, and the refusals are the
    half that matters. Reordering two *dependent* edits produces a different
    body while reporting that a list moved, which is 3.8's silent geometry
    modification; the operation must detect that and decline.

    Each case therefore asserts three things, in this order:

      1. the stacked body matches its own closed form *before* the reorder, so
         a refusal cannot be credited to a stack that was never built;
      2. the command's outcome matches what the case predicts -- permitted or
         refused, and a refusal must be a refusal, not a quiet success;
      3. the body afterwards still matches that closed form. A permitted
         reorder conserves material by definition (3.8), and a refused one must
         leave the model exactly as it found it (3.11) -- the same assertion,
         which is why both kinds of case check it.
    """
    corpus = find_corpus("direct", "stack")
    corpus = (corpus / "reorder") if corpus is not None else None
    cases = _cases(corpus, "DIRECT.STACK.REORDER")
    if not cases:
        print(f"{INFO} corpus/direct/stack/reorder not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/stack/reorder present with {len(cases)} case(s)")
    check(any(t["expect"]["reorder_permitted"] for _c, t in cases)
          and any(not t["expect"]["reorder_permitted"] for _c, t in cases),
          "corpus/direct/stack/reorder carries both a permitted and a refused case")

    for case, truth in cases:
        analytic = truth["analytic"]
        tol = float(truth["tolerance_basis"]["derived_tol_rel"])
        permitted = bool(truth["expect"]["reorder_permitted"])
        golden = analytic["volume_mm3"]

        box = run(facade, graph, "CAD.PRIMITIVE.CREATE",
                  name=_name("RB", case.name), **_box_params(truth["base"]))
        if not check(box.succeeded, f"reorder {case.name}: base box created"):
            continue

        current = box.created[0].identifier
        nodes = []
        for role in ("lower", "upper"):
            spec = truth[role]
            face = _face_by_predicate(doc, current, spec["face_selection"])
            if not check(face is not None,
                         f"reorder {case.name}: located the {role} edit's "
                         f"{spec['face_selection']} face by predicate"):
                break
            pull = run(facade, graph, "DIRECT.PULL.PLANAR", base=current, faces=[face],
                       distance=_q(spec["distance"]), name=_name("R" + role[0].upper(), case.name))
            if not check(pull.succeeded, f"reorder {case.name}: {role} pull executed"):
                print(f"{INFO} {pull.message}")
                break
            current = pull.created[0].identifier
            nodes.append(current)
        if len(nodes) != 2:
            continue
        lower_id, upper_id = nodes

        # 1. The stack really is the stack the case describes.
        before = round(doc.getObject(upper_id).Shape.Volume, 9)
        check(_close(before, analytic["stacked_volume_mm3"], tol),
              f"reorder {case.name}: stacked V {before:.6f} vs closed-form "
              f"{analytic['stacked_volume_mm3']:.6f}")

        result = run(facade, graph, "DIRECT.STACK.REORDER", target=upper_id,
                     direction=truth["move"]["direction"])

        # 2. The outcome the case predicts, and only that outcome.
        if permitted:
            if not check(result.succeeded,
                         f"reorder {case.name}: DIRECT.STACK.REORDER permitted "
                         f"an independent pair"):
                print(f"{INFO} {result.message}")
                continue
            payload = result.artifacts[0].payload if result.artifacts else {}
            check(payload.get("now_on_top") == lower_id,
                  f"reorder {case.name}: {lower_id} is now on top "
                  f"(was {upper_id})")
            check(abs(float(payload.get("material_delta_mm3", 1.0))) <= 1e-6,
                  f"reorder {case.name}: record reports material delta "
                  f"{payload.get('material_delta_mm3')} == 0 (3.8)")
            measured_id = lower_id
        else:
            check(not result.succeeded,
                  f"reorder {case.name}: DIRECT.STACK.REORDER refused a "
                  f"dependent pair ({truth['reason']})")
            # D21 (BUG-3662): a Pull of the face the last Pull made, with nothing in between, folds into that
            # Pull (one node, summed distance), so a re-stacked pair is one edit and has nothing to swap past.
            folded = doc.getObject(lower_id) is None
            if folded:
                print(f"{INFO} {case.name}: D21 folded the two pulls into one node ({result.message})")
            check(folded or "refused" in (result.message or "").lower(),
                  f"reorder {case.name}: the refusal says so in words")
            measured_id = upper_id

        # 3. Either way the body is the body it was. Read the shape directly:
        #    a refusal rolls the revision back, and what must be verified is
        #    that the *geometry* came back with it.
        after = round(doc.getObject(measured_id).Shape.Volume, 9)
        check(_close(after, golden, tol),
              f"reorder {case.name}: V after {after:.6f} vs closed-form "
              f"{golden:.6f} ({'reordered' if permitted else 'unchanged'})")
        check(len(doc.getObject(measured_id).Shape.Solids) == truth["expect"]["solids"]
              and doc.getObject(measured_id).Shape.isValid(),
              f"reorder {case.name}: one valid solid")


# --------------------------------------------------------- DIRECT.SECTION_EDIT


def certify_section_edit(facade, graph, doc):
    """DIRECT.SECTION_EDIT against corpus/direct/section.

    Artifact 1 records this row as "Inherently interactive". That is true of
    the *interaction*; it is not true of the geometry the interaction finally
    commands, which is a half-space cut at a stated plane and is as
    deterministic as any other edit. This section certifies that geometry. The
    dragging stays with the GUI and stays uncertified, which is why
    `Gui/panel.py` now discloses that split rather than claiming there is no
    committed capability at all.

    Note the status: this row is `automation_safety=human_review_required`, so
    a successful invocation lands in REQUIRES_REVIEW rather than COMMITTED.
    That is the row working as declared, not a failure, and the check says so
    explicitly rather than treating `succeeded` as the only success.
    """
    corpus = find_corpus("direct", "section")
    cases = _cases(corpus, "DIRECT.SECTION_EDIT")
    if not cases:
        print(f"{INFO} corpus/direct/section not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/section present with {len(cases)} case(s)")
    check(any(not t["expect"]["section_permitted"] for _c, t in cases),
          "corpus/direct/section carries a refusal case (a plane that does not "
          "cut the body)")

    for case, truth in cases:
        analytic = truth["analytic"]
        tol = float(truth["tolerance_basis"]["derived_tol_rel"])
        permitted = bool(truth["expect"]["section_permitted"])

        box = run(facade, graph, "CAD.PRIMITIVE.CREATE",
                  name=_name("SEB", case.name), **_box_params(truth["base"]))
        if not check(box.succeeded, f"section {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier

        result = run(facade, graph, "DIRECT.SECTION_EDIT", base=box_id,
                     axis=truth["axis"], offset=_q(truth["offset"]),
                     keep_positive=bool(truth["keep_positive"]),
                     name=_name("SER", case.name))

        if not permitted:
            check(not result.succeeded and not result.created,
                  f"section {case.name}: refused a plane outside the body "
                  f"({truth['axis']} = {truth['offset']} mm)")
            check(not result.needs_review,
                  f"section {case.name}: a refusal is a refusal, not a review")
            unchanged = round(doc.getObject(box_id).Shape.Volume, 9)
            check(_close(unchanged, analytic["volume_mm3"], tol),
                  f"section {case.name}: the body is untouched, V {unchanged:.6f} "
                  f"== {analytic['volume_mm3']:.6f}")
            continue

        # human_review_required: the work commits, the revision enters review.
        check(result.needs_review and bool(result.created),
              f"section {case.name}: executed and entered review, as "
              f"automation_safety=human_review_required declares")
        if not result.created:
            print(f"{INFO} {result.message}")
            continue

        payload = next(
            (a.payload for a in result.artifacts if a.kind == "direct_edit"), None
        )
        if check(payload is not None, f"section {case.name}: carries a direct_edit record"):
            removed = analytic["removed_volume_mm3"]
            check(_close(-float(payload["material_delta_mm3"]), removed, tol),
                  f"section {case.name}: record reports {payload['material_delta_mm3']} "
                  f"mm^3 removed == closed-form -{removed}")

        props = _measure(facade, graph, result.created[0].identifier)
        if not check(props is not None, f"section {case.name}: measured"):
            continue
        check(_close(props["volume_mm3"], analytic["volume_mm3"], tol),
              f"section {case.name}: V {props['volume_mm3']:.6f} vs closed-form "
              f"edge product {analytic['volume_mm3']:.6f}")
        # Sharper than the volume: an axis-aligned section of a box is a box.
        # A cut that welded the tool on, or failed to merge the new face with
        # its neighbours, would keep the volume and lose the face count.
        check(props["faces"] == analytic["faces"],
              f"section {case.name}: {props['faces']} faces == {analytic['faces']} "
              f"(the section of a box is a box)")
        check(props["solids"] == truth["expect"]["solids"] and props["is_valid"]
              and props["is_closed"],
              f"section {case.name}: one valid closed solid")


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
    print("FoamCAD structural direct-edit corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    doc, graph, facade = _facade()
    _section("[1] Certify DIRECT.SELECT.RULE against corpus/direct/select/rule", certify_select_rule, facade, graph, doc)
    _section("[2] Certify DIRECT.MOVE.COMPONENT against corpus/direct/move/component", certify_move_component, facade, graph, doc)
    _section("[3] Certify DIRECT.SPLIT.FACE against corpus/direct/combine", certify_split_face, facade, graph, doc)
    _section("[4] Certify DIRECT.IMPRINT against corpus/direct/combine", certify_imprint, facade, graph, doc)
    _section("[5] Certify DIRECT.SHELL against corpus/direct/offset/shell", certify_shell, facade, graph, doc)
    _section("[6] Certify DIRECT.STACK.REORDER against corpus/direct/stack/reorder", certify_stack_reorder, facade, graph, doc)
    _section("[7] Certify DIRECT.SECTION_EDIT against corpus/direct/section", certify_section_edit, facade, graph, doc)
    FoamApp.closeDocument(doc.Name)

    print("\n" + "=" * 72)
    if _failures:
        print(f"DIRECT STRUCTURE CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("DIRECT STRUCTURE CORPUS CHECK: ALL CHECKS PASSED")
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
