# Internal-flow corpus

**Authority:** Plan/artifacts/05-CERTIFICATION_CORPUS.md · **Work package:** WP-I1
**Consumed by:** RG4 (internal volume extraction) · **Operation:** `CFD.EXTRACT_INTERNAL`

12 cases. Regenerate with:

```
foamcadcmd corpus/cfd/internal/authoring/author_cases.py
foamcadcmd corpus/cfd/internal/validate_corpus.py
```

---

## 1. Why this exists before the extractor does

RG4's required evidence is "an internal-flow corpus with caps, cavities, and gaps". It is
**OPEN**, and `CFD.EXTRACT_INTERNAL` is unimplemented and deliberately unregistered
(ADR-FC6-001). The ordering is:

> **this corpus → RG4 → FC6's internal duct workflow**

Authoring now is not merely early. It is the only moment when the expectations *cannot*
have been fitted to an implementation, because there is no implementation. Golden values
recorded from a working extractor certify whatever that extractor does as correct by
definition — the exact inverse of §6.8's rule that narrative claims are not acceptance
criteria. Right now that contamination is impossible rather than merely avoided.

## 2. How the ground truth was derived

**By construction, backwards from how it will be solved.** Each case models the *fluid*
first, as a solid, then cuts it from a blank to produce the duct wall. The wall is what
ships in `input/`. The fluid volume, the cavity count, and every leak's position are known
because they were placed there.

The simple cases are additionally cross-checked against closed-form formulae — a pipe's
fluid is `pi r^2 L`, a sphere's is `4/3 pi r^3` — so the *authoring itself* is verified
rather than trusted. Those agree to ~1e-12.

`validate_corpus.py` re-derives everything from the **exported STEP**, not from the
authoring run's memory: it reloads each file and checks solid counts, wall volume, shell
counts (an enclosed void is an inner shell), and measures each declared gap between the two
halves. If STEP export drops a void or fattens a gap, the authoring script would never know.

## 3. Tolerances are measured, not chosen

Artifact 5 §7.3 forbids inventing thresholds. Each case's `tol_rel` is derived: the wall is
exported, read back, and the volume difference recorded as `tolerance_basis.step_roundtrip_rel`.
The tolerance is one decade above that, floored at 1e-9.

The first draft used a flat `1e-6` and the corpus's own validator rejected it. Measured
round-trip error is a property of the geometry class:

| Geometry | Round-trip | Derived tol |
|---|---:|---:|
| Primitives (pipe, cone, sphere, box) | exact / ~1e-15 | 1e-9 |
| Fused curved solids (elbow, connected chambers) | ~3e-9 | 1e-7 |
| Cylinder–cylinder intersection curves (blind pocket) | ~9e-7 | 1e-5 |
| Cylinder–cylinder intersection curves (tee) | ~1.6e-6 | 1e-4 |

A flat 1e-6 is seven decades looser than the noise on a straight pipe — it would wave
through an extractor wrong by a part in ten thousand — and **tighter than the noise on the
tee**, making that case unpassable however correct the extractor is. A case that can never
pass is worse than no case: it gets waived, and the waiver outlives the reason.

## 4. What the corpus covers

| Case | Cavities | Caps | Leak | Tests |
|---|---:|---:|---|---|
| `straight_pipe` | 1 | 2 | — | the archetype |
| `reducer` | 1 | 2 | — | caps of unequal diameter |
| `mitre_elbow` | 1 | 2 | — | a bend |
| `tee_junction` | 1 | 3 | — | three openings, one cavity — not three |
| `blind_pocket` | 1 | 2 | — | a dead end is **not** an opening |
| `sealed_void` | 1 | 0 | — | enclosed fluid; no caps may be invented |
| `two_disconnected_chambers` | 2 | 0 | — | RG4 §2: enumeration |
| `connected_chambers` | 1 | 0 | — | a throat does not split a cavity |
| `assembly_sealed_coincident` | 1 | 2 | — | **false-positive control** |
| `leak_pinhole` | 1 | 0 | 0.5 mm hole | RG4 §1: located |
| `leak_gap_at_joint` | 1 | 0 | 0.1 mm gap | the realistic leak |
| `leak_wide_gap` | 1 | 0 | 2 mm gap | the same defect, a decade up |

Three pairs exist to stop a one-sided answer scoring:

- `two_disconnected_chambers` / `connected_chambers` — an extractor that splits on narrow
  passages passes one; an extractor that merges everything passes the other. Both are
  needed or neither proves anything.
- `leak_gap_at_joint` / `leak_wide_gap` — a detector tuned to one tolerance passes exactly
  one.
- `assembly_sealed_coincident` / the leak cases — **nothing here proves leak detection
  works until something proves it stays quiet.** A detector that flags every two-part
  assembly is one whose warnings get skipped on the day it is right.

## 5. What this corpus does NOT cover — RG4 criterion 5

RG4 §5 requires certified assembly classes to be **explicitly bounded, with no universal
claim**. This corpus is evidence for the classes below and for nothing else. Passing it is
not a statement that arbitrary CAD extracts.

Not represented, and each would need cases before any claim covers it:

- **Imported vendor geometry.** Every case is FoamCAD-authored analytic geometry. Real
  STEP arrives with sliver faces, tolerance soup, and self-intersections that no authored
  case reproduces honestly.
- **Tessellated / mesh sources.** STL and OBJ have no exact surfaces.
- **Freeform and NURBS ducts.** Everything here is planar, cylindrical, conical or
  spherical.
- **Large assemblies.** The largest case is two solids. Multi-hundred-part assemblies are
  RG6's subject and behave differently at every step.
- **Multi-scale gaps.** Gaps here are 0.1 mm and 2 mm on ~100 mm parts. A 1 µm gap on a
  2 m part is a different numerical problem.
- **Non-manifold and self-touching geometry.** Every input here is a valid solid.
- **Moving or parameterised geometry.** Regeneration under parameter change is FC8/RG2.
- **Thin walls below kernel tolerance**, where "wall" and "gap" stop being distinguishable.

## 6. Licensing

Every file is FoamCAD-authored (artifact 5 §4) and ships with the source under the
distribution's licence (§21.3). No vendor CAD is present, so none is redistributed.
