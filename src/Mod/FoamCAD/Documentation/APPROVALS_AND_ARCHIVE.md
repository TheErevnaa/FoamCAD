# Approvals and Final Archive

## Release subject

All approvals bind to one subject digest. The subject is the canonical release
candidate record, which in turn binds source provenance, build artifacts,
qualification reports, findings, policy, and evidence index. An approval over a
filename, mutable directory, branch name, or human-readable version is invalid.

If any bound input changes, a new candidate digest is produced. Existing
approvals remain historical records but cannot satisfy the new candidate.

## Required authorities

Hardened V1 requires independent decisions from architecture, QA, release,
security, licensing, and product authorities. Authority policy identifies the
permitted identities, minimum count, forbidden conflicting roles, and expiry.
Identity records are maintained outside the candidate by organizational owners.

An approval is valid only when:

1. its authority exists in the frozen release policy;
2. its approver is permitted for that authority;
3. the identity record is present and current;
4. no forbidden role conflicts with the approval;
5. its decision is pass;
6. its subject digest exactly matches the candidate;
7. its timestamp is inside the allowed validity period; and
8. the signed record verifies under the approved trust configuration.

The same identity cannot be the sole authority for every independent role.
Implementers may explain findings and demonstrate remediations, but the final
independent authority cannot be manufactured by the implementation team.

## Approval record

Record authority, subject SHA-256, decision, approver identity, approval time,
and a short note. Store detached signature material alongside the canonical
record when the organizational signature system requires it. Notes never weaken
the decision: a pass with a blocking qualification is not a pass.

Reject unknown fields during import. Reject uppercase or malformed digests,
non-positive times, unknown decisions, missing identities, and approvals for a
different subject. Do not normalize an almost-valid record into validity.

## Findings

Every finding has a stable identifier, severity, requirement, detailed impact,
and blocking state. Closure evidence references the remediation revision and
the exact verification that demonstrated closure. Findings are append-only:
closing a finding adds a transition rather than removing the original report.

Waivers are exceptional records with owner, rationale, scope, expiry, and
approving authority. A waiver cannot apply outside its declared artifact or
requirement, cannot waive policy itself, and cannot survive its expiry. Hardened
V1 does not silently convert open blockers into accepted risk.

## Evidence invalidation

Evidence nodes capture the digest of every dependency at evaluation time. A
direct digest change invalidates the consumer. Staleness then propagates to all
transitive consumers even if their files did not change. This prevents an old
passing report from being attached to a rebuilt installer or revised policy.

The final invalidation snapshot must contain no invalid nodes. Missing nodes,
cycles, duplicate identifiers, or dependency-key mismatches are data errors and
block release evaluation.

## Archive assembly

Assemble the final archive in a new controlled directory. Copy artifacts from
content-addressed storage and verify each digest after the copy. Do not assemble
in a working build tree. The archive includes:

- signed installer and relocatable ZIP;
- detached signature and timestamp observations;
- native and Python SBOMs;
- licenses, notices, and corresponding-source offer/material;
- source baseline and build-profile attestations;
- unit, GUI, headless, integration, performance, soak, and matrix reports;
- security, confidentiality, extension, and licensing reviews;
- documentation audit and operational rehearsal results;
- findings ledger and closure evidence;
- six-authority approval ledger;
- release policy and schema inventory; and
- evidence index plus dependency invalidation snapshot.

Exclude credentials, signing keys, access tokens, user documents, transient
build caches, machine secrets, and unrestricted authoring extensions.

## Deterministic manifest

Paths are normalized relative POSIX paths and sorted bytewise. Case-folded path
collisions are rejected because the archive must verify safely on Windows.
Every file entry records path, SHA-256, byte size, and media type. The content
root binds ordered path/digest pairs. The manifest digest binds all manifest
fields except the digest fields themselves.

The sealer refuses to overwrite an existing manifest. Create a new archive when
contents change. This preserves the distinction between the reviewed archive
and a later mutation.

## Offline verification

Copy the sealed archive to an isolated verification host using the intended
distribution medium. The verifier must work without the build tree, source
checkout, network, developer environment, or preexisting FoamCAD installation.

Verification performs these checks:

1. parse canonical JSON without permissive extensions;
2. validate the manifest against its shipped schema;
3. recalculate the manifest digest;
4. reject unsafe, duplicate, and case-colliding paths;
5. require every declared file;
6. verify every declared size and SHA-256;
7. recalculate the ordered content root;
8. reject every untracked archive file;
9. verify signatures and timestamp chains against frozen trust roots; and
10. produce a separate verification report bound to the manifest digest.

An offline verifier never repairs the archive. Any mismatch is a failure and a
new archive must be assembled and approved.

## Seal and retention

After successful offline verification, store the archive in write-once or
equivalently governed storage. Apply organizational retention, access control,
replication, and disaster-recovery policy. Record storage object identifiers and
post-upload digests without rewriting the archive.

Retain the failed release candidates and invalidated approvals required for
audit. Retention does not mean promotion: only the one sealed candidate with a
passing approval ledger and Gates A through I may be described as released.

## Truthful status

Local generation of an archive manifest proves only that the implementation can
inventory and verify files. It does not prove signatures, external product
journeys, clean-host matrices, soak duration, or independent approval. Those
conditions remain incomplete until their real evidence is imported, validated,
and bound to the same candidate subject.
