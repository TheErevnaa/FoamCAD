# Operational readiness qualification

A technically correct artifact is not production-ready unless the organization
can support, verify, roll back, and investigate it. Operational readiness is an
external RC3 gate because repositories cannot prove that contacts are staffed,
retention works, or an incident path was actually exercised.

## Required rehearsals

`Distribution/operational_readiness.py` requires ten current rehearsals:

1. support intake and severity routing;
2. security and reliability incident escalation;
3. release rollback artifact and procedure;
4. signing-certificate revocation response;
5. evidence archive retention and retrieval;
6. published download and signature verification;
7. dependency vulnerability response;
8. certified scope and known-limitations review;
9. operational metadata backup and restore; and
10. named release-owner/on-call handoff.

Each rehearsal has a named owner, UTC test and expiry timestamps, an immutable
runbook reference, an immutable result attachment, an observed outcome, and a
pass/fail result. Files are bound by SHA-256 and must be relative to the input
record. Absolute paths, traversal, symlinks, missing files, and digest mismatch
are rejected.

The readiness input also binds to both the released artifact and sealed
evidence-archive digests. A rebuilt artifact or resealed archive requires a new
assessment and, where scope changed, new rehearsals or explicit impact review.

## Rehearsal quality

A paperwork review is not a rehearsal. Support intake should submit a synthetic
case through the real intake path and observe routing. Incident escalation
should contact the real duty path without disclosing secrets or alarming users.
Rollback should retrieve and verify the retained prior artifact in a disposable
environment. Publication verification should download through the actual user
endpoint and verify signatures using published instructions.

Revocation exercises must not revoke a production certificate. Use the
documented tabletop or test-certificate procedure and record the observed
decision/notification path. Backup/restore must use non-production operational
metadata in an isolated target and verify restored content by digest.

## Expiry and ownership

Evidence expires because teams, credentials, infrastructure, and contact paths
change. Choose expiry according to organizational policy; the assessor only
requires a timezone-aware future expiry after the rehearsal timestamp. Owners
must be identifiable people or governed duty roles, not blank strings or an
unmonitored team label.

An expired rehearsal reopens the release row. Extending a timestamp without a
new exercise is not acceptable. If a runbook changes materially, capture the
changed file in the release input manifest and apply invalidation policy.

## Input and assessment

Create an input conforming to
`Resources/schemas/operational-readiness-input.schema.json`, place runbooks and
attachments beside it, then run:

```powershell
python Distribution/operational_readiness.py `
  --input operational-readiness-input.json `
  --artifact-sha256 $artifactSha `
  --evidence-archive-sha256 $archiveManifestSha `
  --output operational-readiness.json
```

Archive the input, referenced runbooks, rehearsal attachments, and assessment.
The release candidate consumes the assessment only when its status is `pass`.
Formal release approval remains separate and must bind to the same artifact and
evidence scope.

## Privacy and security

Operational evidence can contain staff names, internal endpoints, incident
details, and infrastructure identifiers. Keep it in access-controlled release
retention, not in the shipped package. Redact credentials and customer content
at source; do not rely on later log scrubbing. The confidentiality audit covers
the runtime/source candidate, while retention access policy governs this
external operational record.

## Minimum attachment content

Rehearsal attachments should identify the candidate, UTC interval, exercised
step, expected outcome, observed outcome, and operator. They should also record
the immutable identifiers used during the exercise: artifact digest, archive
manifest digest, ticket/case identifier where applicable, and the runbook
digest. Screenshots alone are insufficient when the underlying log or receipt
can be exported in a machine-readable form.

For support and incident drills, retain acknowledgement and routing timestamps
without retaining message bodies that contain personal or sensitive content.
For rollback and publication drills, retain downloaded byte digests, signature
verification output, and the isolated environment identity. For retention and
backup drills, retain retrieval/restore receipts plus an independent digest
comparison of restored data.

If a rehearsal deliberately stops before a destructive final action, its
runbook must identify that boundary and the safe surrogate used. The observed
record must not claim the unexecuted action passed. QA and the responsible
operational owner decide whether that surrogate satisfies policy; the assessor
only verifies the resulting, digest-bound attestation.

## Failure handling

A failed rehearsal creates a release finding with the operational owner. After
the process or runbook is corrected, repeat the complete rehearsal and retain
both attempts. Do not edit the original result in place. The successful repeat
must reference the finding and demonstrate the failed step as well as its
downstream path, because a narrow retest may miss state left by the first
attempt.

Availability of a fallback contact does not turn an unreachable primary route
into a pass unless the documented procedure explicitly requires and measures
that fallback. Likewise, possession of an older rollback package is not enough:
the exact retained bytes must verify and install or restore successfully in the
declared supported environment.
