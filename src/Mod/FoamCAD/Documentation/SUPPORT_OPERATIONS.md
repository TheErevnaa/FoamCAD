# Support and Operational Rehearsals

## Purpose

Release qualification includes the ability to operate and support the shipped
product. Written procedures are not enough; ten rehearsals must be executed
against final artifacts by identified operators on identified hosts.

## Required rehearsals

1. Clean install and first launch.
2. Upgrade preserving projects.
3. Rollback application version.
4. Recover forced-termination autosave.
5. Repair corrupted installation.
6. Uninstall preserving user data and reinstall.
7. Collect confidentiality-safe diagnostics.
8. Contain a worker failure and retry.
9. Resolve an invalid downstream mapping.
10. Fulfil a corresponding-source request.

## Result contract

Each result records:

- rehearsal ID;
- operator identity;
- host identity;
- final-artifact digest;
- exact assertion set and Boolean outcomes;
- elapsed duration;
- notes and finding references.

Assertions must exactly match the rehearsal definition. Extra assertions do
not compensate for a missing required assertion. Missing operator, host, or
evidence digest invalidates the result.

## Diagnostic collection

Collect:

- FoamCAD and core versions;
- source/build revision;
- profile and operating mode;
- platform and locale;
- capability-matrix digest;
- sanitized recent logs;
- job result and event sequence;
- finding IDs;
- affected package/revision IDs;
- reproducible steps.

Do not collect project geometry, customer names, credentials, private keys,
arbitrary environment variables, or complete home-directory paths by default.

## Escalation levels

| Level | Example | Response |
|---|---|---|
| S1 | data loss, wrong published boundary, security incident | stop release/use, preserve evidence, page authorities |
| S2 | repeatable crash, migration failure, installer rollback failure | quarantine artifact, engineering incident |
| S3 | feature failure with safe fallback | document workaround, triage next patch |
| S4 | documentation or cosmetic issue | backlog with evidence |

Semantic correctness failures are S1/S2 even when the application does not
crash.

## Clean-install tutorial validation

An operator unfamiliar with the implementation follows the published tutorial
using only shipped artifacts. Record ambiguities, missing prerequisites,
incorrect screenshots, paths, menu labels, and unsupported claims. Update the
tutorial, rebuild documentation evidence, and repeat.

## Worker incident

For a crash or timeout:

1. confirm controller remains alive;
2. confirm process family terminated;
3. retain bounded logs and full log digests;
4. quarantine workspace;
5. confirm no output was promoted;
6. record resource telemetry availability;
7. retry in a new workspace only when policy permits;
8. compare input and executable digests;
9. escalate repeated deterministic failure.

## Mapping rejection

Never edit a downstream response to force acceptance. Preserve the rejected
mapping, finding, source package, and product environment. Resolve the source
semantic issue or product mapping issue on a new revision, republish, and
retain the controlled-update chain.

## Source request rehearsal

Starting only from installer/ZIP identity, locate the corresponding source and
verify exact revision, patches, build instructions, profile settings, lockfiles,
and notices. The result fails if it relies on a developer’s unrecorded local
checkout.

## Campaign completion

All ten definitions and results must be present, unique, assertion-complete,
and passing. The support authority approves support-facing rehearsals;
release, QA, security, product, and licensing authorities own their respective
specialist rehearsals.
