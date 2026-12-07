# Production evidence acceptance

The closure campaign distinguishes evidence custody from evidence acceptance.
Custody proves which bytes were received and whether they changed. Acceptance
proves that those bytes satisfy the release criterion they claim to satisfy.
Neither layer executes a laboratory, signs a binary, or grants approval.

## Why this layer exists

JSON Schema validates structure but cannot decide most Master Plan release
claims. A syntactically valid soak report may cover ten minutes rather than
eight hours. A migration campaign may contain one passing cell rather than the
required thirty. An approval can be well-formed but issued by the wrong role.

The evidence contract catalog adds semantic, binding, freshness, provenance,
independence and aggregate requirements. The evaluator is fail-closed: an
unknown format, missing contract, missing candidate binding, stale artifact,
simulated environment or unmet threshold creates a blocker.

## Portable catalog

`Resources/evidence-contract-catalog.json` is the compiled Hardened-V1
contract. It contains:

- one artifact contract for every evidence format required by the campaign;
- one task proof contract for every campaign task;
- Gate A-I, stage, RC1-RC3 and complete Hardened-V1 aggregates;
- clean-host, clean-root, operator and environment independence requirements;
- a digest over the complete catalog.

The portable catalog is deterministic. Regenerate and verify it with:

```text
python Distribution/compile_evidence_contracts.py
python Distribution/compile_evidence_contracts.py --check
```

Any difference between the checked-in catalog and the compiler is a release
failure. A policy change changes the catalog digest and invalidates evaluations
bound to the prior policy.

## Contract layers

### Artifact contract

An artifact contract specifies:

- the exact artifact format and registered schema;
- accepted artifact version and release decision;
- candidate and source-revision bindings;
- maximum evidence age;
- clean-source and real-environment requirements;
- whether the producer must be external;
- semantic field predicates;
- required attachments, size ranges, media types and digests.

Field predicates include existence, equality, membership, numeric bounds,
collection bounds, emptiness, regular expressions and SHA-256 syntax. Wildcard
paths make repeated cells independently testable.

### Task proof contract

A task proof contract specifies which artifact contracts may prove a campaign
task. It also specifies receipt count, verified status, external-production
status, clean-source status, real-environment status, evidence window,
distinct producers, environments and hosts, and named authorities.

Passing an individual artifact does not pass a task when the task proof needs
multiple receipts or independence. This prevents one machine or one approver
from being counted several times under different filenames.

### Aggregate contract

Aggregate contracts translate task proofs into stage, gate and release-
candidate decisions. An aggregate reports passed, failed, missing and blocked
tasks. Binary release gates remain incomplete until every required proof is
present even when the completion percentage is high.

Gate D-G claims deliberately overlap other campaign tasks because the Master
Plan research gates and release workstreams share evidence. The overlap reuses
immutable proof; it does not duplicate or inflate completion.

## Frozen thresholds

The catalog enforces the closure requirements rather than merely documenting
them. Important examples include:

- at least 127 operations and 104 V1 operations in the synchronized matrix;
- zero V1 target assurance fields;
- at least 109 qualified corpus cases across fifteen classes;
- three clean deterministic corpus repetitions;
- at least 50 soak cycles and 28,800 seconds with an unchanged system under
  test;
- at least 104 required parity operations, zero target rows, zero contract
  divergence and three unattended cycles;
- the frozen 1,000-part interactive limit and all four assembly classes;
- six independent profile artifacts from three profiles and two hosts;
- 30 lifecycle cells, 27 recovery cells and 30 migration cells;
- ten operational rehearsals;
- six independent approval roles;
- three package-export journeys with no test doubles;
- nine passed gates and all three passed release candidates before promotion.

These requirements are acceptance minima. More evidence is allowed where a
task proof contract permits it, but extra passing rows never hide a failing or
missing mandatory row.

## Evaluation workflow

1. Compile or load the catalog matching the campaign policy digest.
2. Load the artifact through the registered schema inventory.
3. Bind the evaluation context to candidate, revision, policy and campaign.
4. Record producer, environment, host and, when applicable, authority.
5. Validate the artifact schema and semantic rules.
6. Inspect required attachments and verify their content digests.
7. Create a verified receipt only from a passing artifact evaluation.
8. Evaluate all receipts against the task proof contract.
9. Evaluate independence and aggregate contracts.
10. Attach the receipt to campaign state only after every preceding layer
    passes.

The command-line evaluator performs the non-mutating artifact portion:

```text
python Distribution/evidence_acceptance.py evaluate artifact.json \
  --candidate rc-one \
  --revision 0123456789abcdef0123456789abcdef01234567 \
  --producer qa-lab \
  --environment clean-win11-24h2 \
  --host lab-host-a \
  --clean-source \
  --real-environment \
  --external \
  --schemas Resources/schemas
```

Omit `--external` only for evidence that the contract permits FoamCAD's own
release tooling to produce. Omit neither `--clean-source` nor
`--real-environment` for production acceptance.

## Custody store

The contract store is separate from the campaign store. It contains:

- the immutable compiled catalog;
- digest-addressed artifact bytes;
- digest-addressed semantic evaluations;
- an atomic index;
- a hash-chained event journal;
- an exclusive lock with explicit stale-lock recovery.

Initialize and audit a store with:

```text
python Distribution/evidence_acceptance.py store-init --store closure-evidence
python Distribution/evidence_acceptance.py store-audit --store closure-evidence
```

Importing an artifact does not accept it. It records custody only. Store the
evaluation after the evaluator has produced it:

```text
python Distribution/evidence_acceptance.py store-import \
  --store closure-evidence \
  --artifact artifact.json \
  --artifact-format foamcad.source-baseline

python Distribution/evidence_acceptance.py store-evaluation \
  --store closure-evidence \
  --evaluation acceptance-result.json
```

The audit recomputes every artifact digest, every evaluation digest, the index
digest and the complete event chain. Missing, escaped, symlinked or changed
content fails the audit.

## External and manual boundaries

The compiler marks clean-machine builds, GUI sessions, installer compilation,
signing, Windows cells, fault injection, formal reviews, operational
rehearsals, approvals and package-export journeys as externally produced where the
campaign requires them. The evaluator cannot downgrade that requirement.

Manual tasks additionally name their authority. A QA approval submitted by a
release operator does not satisfy the QA contract, even when the JSON says
`approved: true`.

The package-export journeys remain last in the campaign dependency graph. Their
contracts require a validated export, an attested confidentiality review and
`test_doubles: false`. This repository can compile and audit those
requirements; it cannot truthfully generate their passing evidence without an
installed build executing them.

## Existing soak and repetitions

Completed soak and repetition campaigns are imported, not repeated merely to
exercise the control plane. Import still checks the frozen duration, cycle,
clean-source, system-under-test stability and determinism requirements. An old
or dirty report is rejected rather than grandfathered.

## Failure handling

A failed evaluation is evidence too and may remain in custody for diagnosis,
but it cannot become a passing receipt. Correct the environment or product,
produce a new immutable artifact, evaluate it under the same catalog and link
the superseding result through the campaign journal. Never overwrite an
existing artifact or evaluation.

When a policy, candidate, source revision, schema or catalog changes, invalidate
downstream campaign tasks and re-evaluate affected artifacts. Matching filenames
or human descriptions are not sufficient lineage.

## Promotion rule

The evaluator may report progress, but only the `hardened-v1` aggregate can
report complete production parity. That aggregate requires all 170 task proofs,
all independence rules, Gates A-I, RC1-RC3 and the promotion lock. Locally
generated control artifacts never substitute for external evidence or named
approval.
