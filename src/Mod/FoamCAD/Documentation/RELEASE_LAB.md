# FoamCAD release laboratory

The step-by-step human execution order is maintained in
`RELEASE_LAB_OPERATOR_CHECKLIST.md`. The lab report is machine evidence; the
checklist is the operator control that prevents skipping external matrices,
destructive recovery, invalidation review, or archive verification.

The release laboratory is the evidence boundary between a passing developer
build and a promotable FoamCAD release. It implements the locally automatable
parts of closure-plan Phases 5–7 while refusing to manufacture results that
must come from clean machines, installed builds, certificate infrastructure,
or named authorities.

## Principles

Every result is bound to artifact bytes with SHA-256. Every external result is
bound to the matrix that requested it. Paths are rooted and symbolic links are
rejected where they could change evidence meaning. Output directories are new
or explicitly resumed. Unknown fields, missing cases, duplicate identifiers,
test doubles, dirty provenance, and ambiguous decisions fail closed.

The tools distinguish five ideas that are often accidentally conflated:

1. Implementation exists.
2. A local automated check passes.
3. A release artifact was built cleanly and reproducibly.
4. An external environment accepted that exact artifact.
5. A named authority approved the digest-bound evidence.

Only the fifth state, with every required gate satisfied, permits promotion.

## Workspace layout

A release-lab run writes a new directory containing documentation audit,
Windows and migration matrices, returned matrix assessments, optional profile,
corpus, integration and approval assessments, a release-candidate record, and a
top-level lab record. The source evidence remains immutable at its original
location; the lab stores its path, format, status, size, and digest.

Do not place private signing keys, access tokens, customer geometry, VM secrets,
or proprietary downstream packages in this directory. Store only evidence
approved for the release record.

## Input identity

Record one source revision and one Plan revision. They must be equal for final
promotion. The release version must match profile, package, installer, Windows,
migration, signing, and documentation evidence. The installer SHA-256 used to
generate Windows jobs must be the digest executed by every VM result.

A path or version string is never sufficient identity. The laboratory binds:

- FoamCADCmd and profile artifact bytes;
- the staged bundle manifest;
- portable ZIP and installer bytes;
- external product executable identities;
- every returned attachment;
- every authority scope file;
- matrix and policy digests.

## RC1 — Functional candidate

RC1 requires the complete installed-build regression, live GUI evidence,
documentation audit, and an assembled release qualification. The regression
must cover all discovered runtime checks and the unit suite. GUI evidence must
come from a real Qt event loop. Documentation must accurately describe V1,
inherited, post-V1, research, GUI, and headless scope.

RC1 does not waive RC2 or RC3. Functional success on a dirty developer build is
useful engineering evidence but is not a release candidate.

## RC2 — Certification candidate

RC2 requires the complete certification corpus three times against identical
FoamCADCmd bytes and source revision. Check names, pass/fail observations, unit
counts, and required corpus-class checks must be stable. Any inconsistent
observation is reported as flakiness.

RC2 also requires the package-export journeys (Gate H, see
`PACKAGE_EXPORT_QUALIFICATION.md`). Both GUI and worker contexts must execute,
and both a written and a refused export must appear.

Mocks, schema-only validation, imports, and test consumers remain diagnostics.
They cannot satisfy Gate H.

## RC3 — Release candidate

RC3 requires independently reproduced Standard, Full, and Worker profiles;
relocatable staged package qualification; compiled installer; clean-Windows
matrix; migration matrix; Authenticode and RFC 3161 verification; release-
duration soak; and named approvals.

The release candidate assembler lists every missing input and every status
mismatch. It never treats a planned matrix, structural installer audit,
ready-to-sign plan, local three-run soak floor, or unsigned approval record as
the final evidence required by RC3.

## Operating sequence

1. Commit and tag the intended source and Plan revisions.
2. Build Standard, Full, and Worker twice in independent roots.
3. Attest both profile matrices.
4. Stage the Standard and Full runtime closures.
5. Qualify the stage and create reproducible portable ZIPs.
6. Compile the installer from the verified stage.
7. Sign native files and installer; verify timestamp and trust.
8. Generate Windows and migration matrices for the exact installer.
9. Dispatch matrix cells to clean, disposable environments.
10. Run the corpus campaign three times.
11. Run the release-duration soak.
12. Run the package-export journeys.
13. Audit final documentation and capability labels.
14. Obtain digest-bound independent approvals.
15. Assemble RC1, RC2, RC3, the qualification, and evidence chain.
16. Promote only if `release_ready` is true and no investigation remains open.

## Failure handling

Do not overwrite a failing run. Preserve the output and create a new run for a
corrected artifact. Link the incident, corrective revision, and rerun through
the release record. A passing rerun does not erase an earlier crash, incorrect
mapping, lifecycle inconsistency, signature failure, or approval rejection.

If a matrix result is malformed, ask the owning environment to rerun the exact
cell. Editing returned evidence locally invalidates operator and environment
accountability. If an attachment is missing or its digest differs, treat the
cell as failed.

## External authority boundary

The repository validates approval structure and may invoke an approved detached
signature verifier. It does not decide who is authorized, provision identities,
or replace organizational security and legal review. Organizational-attestation
methods require verification evidence from the owning trust system.

Security and licensing authorities must be independent from the release
authority. The same person cannot fill multiple required roles within one
approval set. Approval expiry, unresolved blocking findings, scope mutation,
identity reuse, or signature failure blocks promotion.

## Auditability

Retain policies, matrices, source results, command records, attachments,
assessments, evidence-chain roots, and approval signatures. Use organization-
controlled immutable storage. The repository’s hashes detect mutation but do
not themselves provide access control, durable retention, trusted identity, or
an external timestamp.

## Current interpretation

Having these tools implemented means the release process is executable and
fail-closed. It does not mean the currently dirty build has clean profiles, a
compiled signed installer, VM coverage, downstream-product acceptance, or
authority approval. Those rows remain open until real evidence is supplied.
