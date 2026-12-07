# Release Auditability and Trusted Time

FoamCAD release qualification treats timestamps, publication records, and
independent-build comparisons as evidence, not decoration. This document
defines the controls implemented by `foamcad.release.clock`,
`foamcad.release.transparency`, and `foamcad.release.artifact_diff`.

## Trusted clock qualification

A host clock is acceptable only when observations bind it to at least two
independent source groups. A source records its kind, authority, trust-anchor
digest, and independence group. An observation records local and authority
time, round-trip delay, uncertainty, synchronization state, and capture time.

The default policy rejects:

- absolute offset above two seconds;
- effective uncertainty above 500 milliseconds, including half the measured
  round trip;
- an unsynchronized leap indicator; and
- fewer than two independent time-source groups.

Clock results do not repair timestamps. They establish whether time-sensitive
records created during the observation window are eligible for qualification.
Production operators must capture clock evidence before signing, timestamping,
publishing, sealing an archive, or approving a time-bounded exception.

## Publication transparency

Every publication receipt can be appended to a candidate-scoped hash chain.
Each log entry binds:

- sequence number and previous-entry digest;
- candidate and artifact name;
- artifact digest and size;
- immutable publication-receipt digest; and
- trusted publication time.

The verifier rejects gaps, forks, time reversal, and publication of the same
case-folded artifact name twice for one candidate. A checkpoint binds the
complete ordered entry list and current head. At least two independent witness
organizations must attest the same checkpoint digest after it was created.

This log is an accountability control. It does not replace repository access
controls, Authenticode, RFC 3161 timestamps, or the immutable publication
receipt. Promotion consumes all of them.

## Independent-build artifact differences

Runtime-manifest comparison classifies every path as added, removed, changed,
or identical. Profile and source revision must match by default. Additions and
removals are never accepted by a changed-path allowlist. A narrowly specified
changed path can be accepted for a reviewed source of nondeterminism, while an
ignored path is omitted from comparison entirely.

Ignore rules should be exceptional. Generated timestamps belong in evidence
envelopes outside reproducible payloads. If a runtime file changes between
clean hosts, the release stays blocked until its source is understood and its
policy is reviewed.

## Operator sequence

1. Audit the packaged schemas and execution templates with
   `release_packaging.py resources`.
2. Capture trusted-clock observations on each release host.
3. Build and stage the same candidate on independent roots and hosts.
4. Compare runtime manifests and investigate every unapproved difference.
5. Sign and publish only byte-identical approved artifacts.
6. Append publication receipts to the transparency log.
7. Create a checkpoint and collect two independent witness records.
8. Bind the clock, diff, checkpoint, and witness evaluations into candidate
   assembly before promotion.

No example or template is evidence. Records become eligible only after actual
tools and operators capture observations for the frozen candidate revision.
