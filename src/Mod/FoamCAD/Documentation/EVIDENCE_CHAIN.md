# Evidence Chain and Invalidation

## Record structure

Each immutable record contains format, version, evidence ID, creation time,
provenance, payload, and canonical record-body digest. The index contains path,
byte digest, format/version, and provenance identity.

## Canonical form

Canonical JSON uses UTF-8, sorted keys, compact separators, finite numbers,
and stable list representation. Tuple/list differences in memory do not create
false parity divergence. NaN and infinity are refused.

## Verification

Verification checks:

- index format/version;
- index record-list digest;
- reference schema;
- safe relative paths;
- record existence;
- record byte digest;
- record-body digest;
- evidence ID and format/version agreement;
- provenance identity;
- single provenance across campaign;
- clean/promotable provenance when required;
- untracked JSON.

## Invalidation graph

Evidence nodes capture the digest of every dependency at collection time. If a
dependency’s current content digest differs, the node is directly stale. Any
dependent of a stale node is transitively stale. Missing nodes and cycles are
errors.

Typical chain:

```text
source + matrix + corpus
  -> profile builds
  -> copied-build tests
  -> parity/performance/corpus campaigns
  -> staged runtime
  -> SBOM/confidentiality/signatures
  -> lifecycle/recovery/integration campaigns
  -> candidate report
  -> approvals
  -> evidence seal
  -> archive manifest
```

Changing an upstream item requires new dependent evidence. Approvals for the
old candidate digest do not carry forward.

## Seal

The evidence seal requires a clean, complete, single-provenance store. It
commits to index bytes, ordered record IDs/digests, provenance identity, and
campaign ID. A dirty store cannot be sealed.

## Archive

The archive manifest inventories every file except itself, rejects case-fold
collisions, and stores a content root over ordered path/digest pairs. Offline
verification rejects changed, missing, and untracked files.

## Corrections

Do not edit an immutable record. Add a superseding record with a new evidence
ID, update dependency inputs, rebuild the candidate report, recollect
approvals, and create a new seal/archive.
