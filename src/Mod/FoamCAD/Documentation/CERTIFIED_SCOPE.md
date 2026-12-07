# Certified Scope and Honest Limitations

## Classification

Every capability belongs to one programme class:

- V1 certified;
- post-V1;
- research;
- inherited upstream.

Availability is not certification. A FoamCAD command that happens to be
reachable is not a FoamCAD-certified workflow unless the capability matrix and
corpus say so.

## V1

V1 rows require:

- typed Facade command where mutation is involved;
- declared GUI/headless availability;
- automation-safety classification;
- preview/review behavior;
- known limitation and fallback;
- certification-corpus path;
- passing expected geometry/semantic evidence;
- no incorrect critical remap;
- deterministic record;
- documentation matching behavior.

## Research

Research operations remain visibly marked and cannot publish as certified
without their research gate. NURBS Replace Face left research when
ADR-RG7-001 closed RG7: it is `post_v1`, certified only for untrimmed one-wire
faces of exactly convertible types with matching weights, and every result
carries a certified upper bound on its deviation. Outside those classes it is
refused; the fallback is the native Surface workbench.

## Direct Edit Fill

Analytic through-bores and dedicated cylindrical bosses have bounded certified
fixtures. Ambiguous absorbed splitters are refused rather than producing a
plausible topology increase. Variable blend-chain detection remains limited;
per-face fill is the fallback.

## Large assemblies

The frozen Hardened-V1 interactive envelope is at most 1,000 parts. Larger
assemblies are Worker/batch-only. This is an adopted revised limit, not a claim
that 5,000-part interactive viewport targets pass. Extending the interactive
envelope is post-V1 unless Gate I evidence changes the supported limit.

## Section Edit

Section Edit is post-V1. Section view and analysis may remain available as
declared, but editing through section is not a Hardened-V1 blocker while its
scope label remains truthful.

## Observer strategy

The conservative observer/reconciliation strategy is accepted: uncertainty
routes semantics to review or blocks publication. It may ask more often than
an optimistic mapper. It must not silently accept an ambiguous critical map.

## Package export

Gate H is "package export validated". The package-export journeys in
`PACKAGE_EXPORT_QUALIFICATION.md` must pass in the GUI and worker contexts. A
test double is identified as such and cannot satisfy the requirement.

## Release qualification

Passing local runtime and unit tests does not imply production-ready. Clean
profile reproducibility, signed distribution, lifecycle/recovery matrices,
eight-hour/50-cycle soak, SBOM/licensing, documentation rehearsals, real
package-export journeys, and independent approvals are separate binary gates.

## Fallback rule

When an operation exceeds certified scope, FoamCAD must:

1. refuse safely;
2. explain the limitation;
3. identify the declared fallback;
4. avoid publishing an uncertified result as certified;
5. retain diagnostics without exposing confidential data.
