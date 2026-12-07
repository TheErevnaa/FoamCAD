# Artifact Schemas and Frozen Policy

## Contract boundary

Release artifacts cross process, host, product, and organizational boundaries.
Each supported JSON artifact therefore has a versioned Draft 2020-12 schema.
The schema is part of the shipped qualification tooling and is itself included
in the evidence inventory.

Schemas define structure. Python domain models enforce semantic invariants that
JSON Schema cannot express conveniently, including exact matrix Cartesian
coverage, dependency acyclicity, digest recomputation, separation of duties,
path containment, monotonic state transitions, and candidate provenance.

Both layers are mandatory. Schema validity alone never makes evidence valid.

## Registry rules

The registry is closed. Each schema has a unique stable name, filename, schema
identifier, artifact format, and supported version. Unknown artifact formats and
versions are rejected. Adding a schema file without registering it fails the
schema-directory audit; registering a missing or unreadable schema also fails.

The runtime performs mandatory envelope checks without optional dependencies.
CI additionally runs a Draft 2020-12 validator. If the validator is unavailable,
the result is incomplete and the absence is reported; validation is not assumed.

## Evolution

Backward-compatible clarification does not change the meaning of accepted
records. Any structural or semantic change that can alter acceptance requires a
new artifact version. Readers support only versions explicitly declared in the
registry and do not guess migrations.

Migration tooling reads a known old version, validates it, creates a new record,
and preserves the original. It emits a transformation report with input digest,
output digest, tool version, warnings, and verification results.

## Frozen release policy

The release policy records minimum soak cycles and duration, corpus repetition
count, required profiles, Gates A through I, independent authorities, supported
Windows releases, lifecycle privilege configurations, security threshold, and
fail-closed switches for dirty source, test doubles, and untracked evidence.

The policy is frozen before candidate qualification. Its canonical digest is a
dependency of all reports whose acceptance it controls.

## Anti-weakening comparison

A candidate policy revision must increment its version. It may raise numerical
minimums, add supported test coverage, add authorities, tighten security, or
enable additional rejection rules. It may not:

- reduce soak cycles, duration, or corpus repetitions;
- remove Standard, Full, or Worker profiles;
- remove a gate, authority, supported platform, or privilege cell;
- raise the severity at which security findings begin to fail;
- allow dirty-source promotion;
- allow external-integration test doubles; or
- allow untracked evidence in a sealed archive.

An intentional scope change is made through governance before qualification,
not by weakening a candidate policy during burn-down. The old and new policies,
rationale, approvals, and invalidated evidence remain in the audit trail.

## Consumer requirements

Consumers parse UTF-8 JSON, reject duplicate keys where their parser exposes
them, reject non-finite numbers, validate schemas, then construct strict domain
objects. Paths are relative, have no empty, dot, parent, drive, or absolute
segments, and are resolved under an explicitly controlled root.

Digests are exactly 64 lowercase hexadecimal SHA-256 characters. Identifiers are
bounded stable tokens. Timestamps are positive UTC nanoseconds unless a schema
explicitly declares another representation. Unknown enum values and unknown
security-critical fields are errors.

## Producer requirements

Producers write atomically through a sibling temporary file, flush content,
replace the destination, and retain immutable prior records where required.
Canonical digests use UTF-8, sorted object keys, compact separators, explicit
JSON values, and no NaN or infinity.

Producers must not embed credentials, host secrets, unrestricted absolute source
paths, or personal data. Bounded logs retain hashes of complete streams and
declare truncation.

## Review checklist

Before accepting a new artifact contract, review:

1. stable format and version discrimination;
2. closed object properties at security boundaries;
3. required fields and useful size bounds;
4. path and identifier constraints;
5. digest and timestamp representation;
6. enumeration completeness;
7. canonicalization and digest scope;
8. semantic invariants enforced in domain code;
9. malformed, missing, duplicate, and boundary tests;
10. version migration and old-reader behavior;
11. confidentiality of every field; and
12. build, install, SBOM, documentation, and archive inclusion.

## Qualification evidence

The schema audit inventories each registered file with size and SHA-256. Tests
load every schema, verify Draft 2020-12 declarations, require unique identifiers,
check registry format constants, exercise recognized and unknown envelopes, and
test representative valid and invalid artifacts.

A passing local schema audit establishes contract integrity at that revision. It
does not establish that external environments emitted valid records; imported
records must still be validated and bound to the release candidate.
