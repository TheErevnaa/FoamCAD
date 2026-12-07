# SPDX-License-Identifier: LGPL-2.1-or-later
"""N9-15 / C3-identity: durable references, cross-domain corpus (pure data, plain CPython).

Every case builds a synthetic model whose faces carry a hidden ground-truth name, edits it, and asks the
shared resolver (``DurableRef`` / ``ReferenceRegistry``) where the reference went.  A case is graded against
the truth:

  correct   RESOLVED to the true element
  blocked   AMBIGUOUS (candidates listed, truth among them when it still exists) or LOST when truth is gone
  silent    RESOLVED to anything but the truth        <- must be zero
  false_lost / missing_candidate are reported (not silent, but a worse experience)

Each case is run twice: straight, and after the registry went through JSON (save + reopen).  The reference is
used by three consumers (a mate, a drawing dimension, a CFD region) that must all receive the same answer.
"""

import json
import math
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.semantic.identity import (  # noqa: E402
    BlockedReference, DurableRef, EdgeSig, Outcome, ReferenceRegistry, assert_no_element_index, resolve_faces)
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402
from foamcad.semantic.region import GeometricSignature, SurfaceType  # noqa: E402

DOMAINS = (("mate", "Mate1"), ("dimension", "Dim1"), ("region", "Inlet"))
SUMMARY = Counter()
LOG = []


def plane(area, c, n, parent="Plate", edges=()):
    return GeometricSignature(SurfaceType.PLANE, area, tuple(map(float, c)), tuple(map(float, n)), None,
                              edge_count=len(edges), edge_lengths=tuple(edges), parent_body=parent)


def hole(r, h, c, parent="Plate"):
    return GeometricSignature(SurfaceType.CYLINDER, 2 * math.pi * r * h, tuple(map(float, c)), None, r,
                              edge_count=2, edge_lengths=(2 * math.pi * r,) * 2, parent_body=parent)


def plate(L, W, H, origin=(0, 0, 0), parent="Plate", holes=()):
    """{truth: signature}: six planar faces and one cylinder per (x, y, r) hole."""
    ox, oy, oz = origin
    f = {
        "x+": plane(W * H, (ox + L, oy + W / 2, oz + H / 2), (1, 0, 0), parent, (W, H, W, H)),
        "x-": plane(W * H, (ox, oy + W / 2, oz + H / 2), (-1, 0, 0), parent, (W, H, W, H)),
        "y+": plane(L * H, (ox + L / 2, oy + W, oz + H / 2), (0, 1, 0), parent, (L, H, L, H)),
        "y-": plane(L * H, (ox + L / 2, oy, oz + H / 2), (0, -1, 0), parent, (L, H, L, H)),
        "z+": plane(L * W, (ox + L / 2, oy + W / 2, oz + H), (0, 0, 1), parent, (L, W, L, W)),
        "z-": plane(L * W, (ox + L / 2, oy + W / 2, oz), (0, 0, -1), parent, (L, W, L, W)),
    }
    for i, (x, y, r) in enumerate(holes):
        f["hole%d" % i] = hole(r, H, (ox + x, oy + y, oz + H / 2), parent)
    return f


def keyed(model, shuffle=0, prefix="Face"):
    """Current element names for a model: a deterministic renumbering (a rotation of the order)."""
    names = list(model)
    shuffle %= max(len(names), 1)
    names = names[shuffle:] + names[:shuffle]
    return {"%s%d" % (prefix, i + 1): model[t] for i, t in enumerate(names)}, {t: "%s%d" % (prefix, i + 1) for i, t in enumerate(names)}


def run(case, original, subject, edited, *, truth, expect, shuffle=1, extra_refs=()):
    """Grade one scenario twice (direct and through JSON).  ``truth``: key in ``edited`` or None (gone)."""
    live, names = keyed(edited, shuffle)
    want = names.get(truth) if truth else None
    for route in ("direct", "reopened"):
        reg = ReferenceRegistry()
        everything = list(original.values())
        ref = DurableRef.capture_face("Plate", original[subject], everything)
        reg.add(ref)
        for dom, who in DOMAINS:
            reg.bind(ref.ref_id, dom, who)
        for t in extra_refs:
            reg.bind(reg.add(DurableRef.capture_face("Plate", original[t], everything)), "region", "Other-" + t)
        if route == "reopened":
            text = reg.dumps()
            assert_no_element_index(text)
            reg = ReferenceRegistry.loads(text)
        events = []
        reg.subscribe(events.append)
        reg.reconcile(live)
        # the same answer to every consumer
        outs = {reg.outcome(ref.ref_id).to_dict()["target"], }
        cur = reg.outcome(ref.ref_id)
        if cur.outcome is Outcome.RESOLVED:
            grade = "correct" if cur.target == want else "silent"
        elif cur.outcome is Outcome.LOST:
            grade = "blocked" if want is None else "false_lost"
        else:
            grade = "blocked" if (want is None or want in [c.key for c in cur.candidates]) else "missing_candidate"
        SUMMARY[(grade, cur.outcome.value)] += 1
        SUMMARY["total"] += 1
        LOG.append({"case": case, "route": route, "outcome": cur.outcome.value, "change": cur.change.value,
                    "target": cur.target, "truth": want, "grade": grade,
                    "candidates": [c.key for c in cur.candidates]})
        assert grade != "silent", "SILENT WRONG ASSOCIATION in %s (%s): resolved to %s, truth %s" % (case, route, cur.target, want)
        assert cur.outcome.value in expect, "%s (%s): got %s/%s, expected %s" % (case, route, cur.outcome.value, cur.change.value, expect)
        # consumers: one event each, identical answers, blocking iff unresolved
        mine = [e for e in events if e.ref_id == ref.ref_id]
        if cur.change.value == "same" and route == "direct":
            assert not mine, "an unchanged reference must not raise events"
        elif cur.change.value != "same":
            assert len(mine) == 3 and len({(e.outcome.outcome, e.outcome.target) for e in mine}) == 1, case
            assert all(e.blocking == (not cur.usable) for e in mine)
        if not cur.usable:
            try:
                reg.target(ref.ref_id)
            except BlockedReference as exc:
                assert exc.outcome is cur
            else:
                raise AssertionError("%s: a blocked reference handed out a target" % case)
            assert [b[0] for b in reg.blocked()].count("mate") >= 1
        del outs


class Corpus(unittest.TestCase):
    ORIG = plate(100, 40, 10, holes=[(20, 20, 4), (50, 20, 4), (80, 20, 4)])

    # ---- unambiguous: the reference is preserved
    def test_unchanged_and_renumbered(self):
        for s in range(0, 6):
            run("unchanged/renumber%d" % s, self.ORIG, "x+", self.ORIG, truth="x+", expect={"resolved"}, shuffle=s)

    def test_whole_part_translated(self):
        moved = plate(100, 40, 10, origin=(7, -3, 25), holes=[(20, 20, 4), (50, 20, 4), (80, 20, 4)])
        for subject in ("x+", "z+", "hole0", "hole1", "hole2"):
            run("translated/" + subject, self.ORIG, subject, moved, truth=subject, expect={"resolved"})

    def test_replaced_by_same_geometry_under_a_new_name(self):
        new = plate(100, 40, 10, parent="Plate_v2", holes=[(20, 20, 4), (50, 20, 4), (80, 20, 4)])
        for subject in ("x+", "hole1"):
            run("replaced-identical/" + subject, self.ORIG, subject, new, truth=subject, expect={"resolved"})

    def test_reimported_loses_names_and_order(self):
        reimp = plate(100, 40, 10, parent="Imported", holes=[(20, 20, 4), (50, 20, 4), (80, 20, 4)])
        for s in (2, 5, 7):
            run("reimport/x+/%d" % s, self.ORIG, "x+", reimp, truth="x+", expect={"resolved"}, shuffle=s)
            run("reimport/hole1/%d" % s, self.ORIG, "hole1", reimp, truth="hole1", expect={"resolved"}, shuffle=s)

    # ---- changed: blocked with candidates, never reassigned
    def test_split_by_a_slot(self):
        base = plate(100, 40, 10)
        top = base.pop("z+")
        base["z+a"] = plane(40 * 40, (20, 20, 10), (0, 0, 1), edges=(40, 40, 40, 40))
        base["z+b"] = plane(40 * 40, (80, 20, 10), (0, 0, 1), edges=(40, 40, 40, 40))
        orig = plate(100, 40, 10)
        run("split", orig, "z+", base, truth=None, expect={"ambiguous"})
        del top

    def test_split_candidates_are_listed(self):
        orig = plate(100, 40, 10)
        edited = plate(100, 40, 10)
        edited.pop("z+")
        edited["a"] = plane(1600, (20, 20, 10), (0, 0, 1))
        edited["b"] = plane(1600, (80, 20, 10), (0, 0, 1))
        live, _ = keyed(edited)
        reg = ReferenceRegistry()
        ref = DurableRef.capture_face("Plate", orig["z+"], list(orig.values()))
        reg.bind(reg.add(ref), "mate", "M")
        reg.reconcile(live)
        out = reg.outcome(ref.ref_id)
        self.assertEqual(out.outcome, Outcome.AMBIGUOUS)
        self.assertEqual(len(out.candidates), 2)
        self.assertEqual(out.change.value, "split")
        with self.assertRaises(BlockedReference):
            out.require_target()

    def test_removed(self):
        edited = plate(100, 40, 10)
        edited.pop("x+")
        run("removed/x+", self.ORIG, "x+", edited, truth=None, expect={"lost", "ambiguous"})
        edited = plate(100, 40, 10, holes=[(20, 20, 4), (80, 20, 4)])
        run("removed/hole1", self.ORIG, "hole1", edited, truth=None, expect={"lost", "ambiguous"})

    def test_resized_face_is_reshaped_not_silently_followed(self):
        edited = plate(100, 40, 10, holes=[(20, 20, 4), (50, 20, 4), (80, 20, 4)])
        edited["x+"] = plane(40 * 8, (100, 20, 5), (1, 0, 0))   # same plane, smaller face
        run("reshaped/x+", self.ORIG, "x+", edited, truth="x+", expect={"ambiguous", "lost"})

    def test_replaced_by_different_geometry(self):
        edited = plate(120, 50, 12, parent="Plate_v2")
        for subject in ("x+", "z+", "y-"):
            run("replaced-different/" + subject, self.ORIG, subject, edited, truth=None, expect={"lost", "ambiguous"})

    # ---- symmetric and repeated
    def test_symmetric_twin_is_never_taken_for_the_original(self):
        edited = plate(100, 40, 10, holes=[(20, 20, 4), (50, 20, 4), (80, 20, 4)])
        edited.pop("x+")
        run("symmetric/x+ removed, x- remains", self.ORIG, "x+", edited, truth=None, expect={"lost", "ambiguous"})
        edited = plate(100, 40, 10, holes=[(20, 20, 4), (50, 20, 4), (80, 20, 4)])
        edited.pop("y-")
        run("symmetric/y- removed, y+ remains", self.ORIG, "y-", edited, truth=None, expect={"lost", "ambiguous"})

    def test_repeated_feature_removed_is_not_followed_to_a_sibling(self):
        for gone in (0, 1, 2):
            kept = [h for i, h in enumerate([(20, 20, 4), (50, 20, 4), (80, 20, 4)]) if i != gone]
            run("repeat/hole%d removed" % gone, self.ORIG, "hole%d" % gone, plate(100, 40, 10, holes=kept),
                truth=None, expect={"lost", "ambiguous"})

    def test_two_instance_pattern_one_removed_never_follows_the_survivor(self):
        # the dangerous case: exactly one look-alike survives, so a shape-only resolver calls it "moved"
        two = plate(100, 40, 10, holes=[(20, 20, 4), (80, 20, 4)])
        for gone, keep in ((0, (80, 20, 4)), (1, (20, 20, 4))):
            run("repeat2/hole%d removed" % gone, two, "hole%d" % gone, plate(100, 40, 10, holes=[keep]),
                truth=None, expect={"lost", "ambiguous"})
            run("repeat2/hole%d removed, part also moved" % gone, two, "hole%d" % gone,
                plate(100, 40, 10, origin=(9, 4, 0), holes=[keep]), truth=None, expect={"lost", "ambiguous"})
        sym = plate(100, 40, 10, holes=[(30, 20, 4), (70, 20, 4)])     # mirror-symmetric pair
        run("symmetric pair/left removed", sym, "hole0", plate(100, 40, 10, holes=[(70, 20, 4)]), truth=None,
            expect={"lost", "ambiguous"})

    def test_repeated_feature_pattern_translated_keeps_the_reference(self):
        moved = plate(100, 40, 10, origin=(11, 5, 0), holes=[(20, 20, 4), (50, 20, 4), (80, 20, 4)])
        for i in range(3):
            run("repeat/pattern translated hole%d" % i, self.ORIG, "hole%d" % i, moved, truth="hole%d" % i,
                expect={"resolved"})

    def test_repeated_feature_pattern_changed_is_blocked(self):
        # the pattern gained a member / changed pitch: it cannot be said which instance was meant
        grown = plate(100, 40, 10, origin=(5, 0, 0), holes=[(20, 20, 4), (40, 20, 4), (60, 20, 4), (80, 20, 4)])
        for i in range(3):
            run("repeat/pattern grew hole%d" % i, self.ORIG, "hole%d" % i, grown, truth=None, expect={"ambiguous", "lost"})

    def test_two_different_references_cannot_share_one_element(self):
        orig = plate(100, 40, 10, holes=[(20, 20, 4), (80, 20, 4)])
        a = DurableRef.capture_face("Plate", orig["hole0"], list(orig.values()))
        b = DurableRef.capture_face("Plate", orig["hole1"], list(orig.values()))
        merged = {"Face1": orig["hole0"]}   # one hole survives; both references would otherwise want it
        out = resolve_faces([a, b], merged)
        self.assertNotEqual([o.target for o in out].count("Face1"), 2)
        self.assertEqual([o.outcome for o in out].count(Outcome.RESOLVED) <= 1, True)

    # ---- the contract itself
    def test_no_element_index_is_ever_serialised(self):
        reg = ReferenceRegistry()
        for k, s in self.ORIG.items():
            reg.bind(reg.add(DurableRef.capture_face("Plate", s, list(self.ORIG.values()))), "region", k)
        reg.reconcile(keyed(self.ORIG)[0])
        text = reg.dumps()
        self.assertNotRegex(text, r"\b(Face|Edge|Vertex)\d+\b")
        with self.assertRaises(ValueError):
            assert_no_element_index({"member": "Box.Face3"})
        self.assertEqual(SemanticId.parse(reg.get(next(iter(reg._refs))).ref_id).kind, IdKind.REFERENCE)

    def test_rebind_only_accepts_a_listed_candidate(self):
        orig = plate(100, 40, 10)
        edited = plate(100, 40, 10)
        edited.pop("z+")
        edited["a"] = plane(1600, (20, 20, 10), (0, 0, 1))
        edited["b"] = plane(1600, (80, 20, 10), (0, 0, 1))
        live, names = keyed(edited)
        reg = ReferenceRegistry()
        ref = DurableRef.capture_face("Plate", orig["z+"], list(orig.values()))
        reg.bind(reg.add(ref), "mate", "M")
        reg.reconcile(live)
        with self.assertRaises(ValueError):
            reg.rebind(ref.ref_id, names["x+"], live)          # not a candidate of this reference
        reg.rebind(ref.ref_id, names["a"], live)
        reg.reconcile(live)
        self.assertEqual(reg.target(ref.ref_id), names["a"])

    def test_event_fires_once_per_change_and_not_again(self):
        reg = ReferenceRegistry()
        ref = DurableRef.capture_face("Plate", self.ORIG["x+"], list(self.ORIG.values()))
        reg.bind(reg.add(ref), "mate", "M")
        got = []
        reg.subscribe(got.append, domain="mate")
        live, _ = keyed(self.ORIG)
        self.assertEqual(reg.reconcile(live), [])
        gone = dict(live)
        gone = {k: v for k, v in gone.items() if v is not self.ORIG["x+"]}
        self.assertEqual(len(reg.reconcile(gone)), 1)
        self.assertEqual(reg.reconcile(gone), [])
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].blocking)
        self.assertEqual(len(reg.reconcile(live)), 1)           # it came back: dependents are told
        self.assertFalse(got[-1].blocking)

    def test_edge_reference_pattern(self):
        def line(p0, p1):
            return EdgeSig("Line", tuple((a + b) / 2 for a, b in zip(p0, p1)), math.dist(p0, p1), None, p0, p1)
        sq = {"e1": line((0, 0, 0), (10, 0, 0)), "e2": line((0, 10, 0), (10, 10, 0))}   # parallel look-alikes
        ref = DurableRef.capture_edge("Plate", sq["e1"], list(sq.values()))
        reg = ReferenceRegistry()
        reg.bind(reg.add(ref), "dimension", "D")
        reg.reconcile(live_edges={"Edge4": sq["e2"]})        # e1 removed, e2 remains -> must not be followed
        self.assertFalse(reg.outcome(ref.ref_id).usable, reg.outcome(ref.ref_id).to_dict())
        solo = DurableRef.capture_edge("Plate", sq["e1"], [sq["e1"]])
        reg2 = ReferenceRegistry()
        reg2.bind(reg2.add(solo), "dimension", "D")
        reg2.reconcile(live_edges={"Edge9": line((0, 0, 30), (10, 0, 30))})   # a unique edge translated
        self.assertTrue(reg2.outcome(solo.ref_id).usable)
        back = DurableRef.from_dict(json.loads(json.dumps(solo.to_dict())))
        self.assertEqual(back, solo)


def tearDownModule():
    print("\nN9-15 corpus: %d case-runs" % SUMMARY["total"])
    for k, v in sorted((k, v) for k, v in SUMMARY.items() if k != "total"):
        print("  %-28s %d" % ("/".join(k), v))
    out = Path("N:/FoamCAD/Plan/artifacts/plan015-W3-20261023/N9-15/corpus-unit.json")
    try:
        out.write_text(json.dumps({"summary": {"/".join(k) if isinstance(k, tuple) else k: v for k, v in SUMMARY.items()},
                                   "cases": LOG}, indent=1), encoding="utf-8")
    except OSError:
        pass


if __name__ == "__main__":
    unittest.main()
