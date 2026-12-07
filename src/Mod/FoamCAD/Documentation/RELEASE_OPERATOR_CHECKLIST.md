# Hardened-V1 Release Operator Checklist

This checklist is an execution aid. Checking a box is not evidence; each item
must point to the structured, candidate-bound record named by the relevant
policy or schema.

## Freeze and clean inputs

- [ ] Record the full source revision and prove the source tree is clean.
- [ ] Seal the source archive and verify its SHA-256 from a second root.
- [ ] Freeze Standard, Full, and Worker profile definitions.
- [ ] Audit packaged schemas and templates with the resources command.
- [ ] Bind the release policy, capability matrix, and scope catalog.
- [ ] Reject evidence created for a different revision or candidate.
- [ ] Record trusted-clock observations from two independent source groups.
- [ ] Confirm all build hosts use synchronized clocks within policy.

## Toolchain and clean builds

- [ ] Replace every toolchain-template placeholder with a reviewed pin.
- [ ] Capture tool executable, signature, publisher, and version-output bytes.
- [ ] Qualify the toolchain on two independent hosts and images.
- [ ] Execute each profile from two independent clean roots and hosts.
- [ ] Keep build networking disabled after sealed inputs are present.
- [ ] Scrub all environment variables outside the explicit allowlist.
- [ ] Verify expected artifact inventories and direct command exit records.
- [ ] Compare artifacts byte-for-byte and disposition every difference.
- [ ] Preserve bounded stdout and stderr captures with full-stream digests.

## Runtime and integration

- [ ] Execute paired GUI and headless qualification for common journeys.
- [ ] Execute the Worker profile without GUI modules or interactive extensions.
- [ ] Exercise all 11 downstream journeys in versioned real environments.
- [ ] Verify environment and product-family contract digests.
- [ ] Run the large-assembly viewport campaign at the frozen 1,000-part limit.
- [ ] Run the complete corpus three times from clean source.
- [ ] Investigate and close every contract or artifact nondeterminism finding.
- [ ] Complete the eight-hour and 50-cycle soak with resource measurements.
- [ ] Qualify Standard, Full, and Worker in an offline environment.

## Distribution

- [ ] Stage each runtime from an explicit file plan without symbolic links.
- [ ] Verify manifest paths, sizes, digests, case uniqueness, and content root.
- [ ] Reproduce the relocatable ZIP bytes on independent hosts.
- [ ] Inspect every EXE, DLL, and PYD for native dependency closure.
- [ ] Confirm architecture consistency and approved system dependencies.
- [ ] Generate NSIS source from the verified runtime manifest.
- [ ] Compile identical unsigned installer bytes on two independent hosts.
- [ ] Verify install, launch, upgrade, rollback, and uninstall ownership probes.
- [ ] Exercise spaced, Unicode, long, and moved runtime paths.
- [ ] Confirm uninstall preserves user documents and profile data.

## Supply chain and signing

- [ ] Generate the native and interpreted dependency SBOM.
- [ ] Audit every runtime component license and notice disposition.
- [ ] Seal corresponding-source archives, patches, and build instructions.
- [ ] Compare source-material inventory bidirectionally with the SBOM.
- [ ] Complete security, confidentiality, licensing, supply-chain, extension,
      operations, release-management, and product reviews.
- [ ] Close all critical and high findings or record approved exceptions.
- [ ] Sign only artifacts that passed unsigned reproducibility comparison.
- [ ] Verify Authenticode chains, RFC 3161 timestamps, and revocation policy.
- [ ] Retain offline trust-root and verification observations.

## Lifecycle and operations

- [ ] Complete every required migration matrix cell on clean Windows hosts.
- [ ] Complete every required crash and recovery matrix cell.
- [ ] Run clean install and upgrade rehearsals.
- [ ] Run rollback, uninstall, and crash-recovery rehearsals.
- [ ] Run Worker failure and signing-outage rehearsals.
- [ ] Run artifact-recall and support-escalation rehearsals.
- [ ] Run archive-restore rehearsal from an independent replica.
- [ ] Validate tutorials and support procedures against final artifacts.
- [ ] Verify support bundles redact paths, identities, secrets, and geometry.
- [ ] Assign retention classes, replication counts, and legal-hold behavior.

## Publication and final assembly

- [ ] Assemble the artifact lineage graph from real candidate records.
- [ ] Verify every internal artifact has exactly one derivation producer.
- [ ] Verify all retained nodes contribute to a published artifact.
- [ ] Publish immutable artifacts and capture byte-bound receipts.
- [ ] Append receipts to the publication transparency chain.
- [ ] Create a checkpoint and obtain two independent witness organizations.
- [ ] Recompute the final evidence catalog after all inputs are immutable.
- [ ] Obtain all six required independent approvals.
- [ ] Complete Gates A through I from structured evidence.
- [ ] Confirm the release-candidate evaluator reports every condition met.
- [ ] Seal and sign the final archive and verify it from a second location.
- [ ] Obtain hand-off acknowledgements from every mandatory recipient role.

## Stop conditions

Stop promotion immediately if any of the following occurs:

- source provenance becomes dirty or ambiguous;
- candidate, revision, profile, environment, or artifact digests disagree;
- a schema, template, policy, or evidence input is missing or unregistered;
- a clean-build command escapes its root or invokes a shell;
- an unapproved native dependency, extension, permission, or tool is observed;
- signatures, timestamps, revocation, notices, or source material fail review;
- lifecycle, recovery, repetition, soak, or rehearsal coverage is incomplete;
- a critical or high finding remains unresolved without valid exception;
- an approval is stale, conflicted, duplicated, or not independent;
- publication or archive bytes differ from the approved candidate.

When stopped, preserve the failed observation, open a finding, invalidate all
dependent evidence, and create a new candidate only after remediation. Never
edit a sealed result to make it pass.
