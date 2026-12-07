# Release-lab operator checklist

This checklist is the human run order for the automated release-lab controls.
It is intentionally fail-closed: an unavailable machine, approver, certificate,
or product fixture leaves a row open. It does not turn absence into a waiver.

## 1. Freeze the candidate

- [ ] Select the candidate revision and record the matching Plan revision.
- [ ] Verify the source worktree and all submodules are clean.
- [ ] Verify dependency locks and the upstream baseline are present.
- [ ] Capture the first release-input manifest.
- [ ] Record UTC time, operator, build host identity, compiler, SDK, and toolchain.
- [ ] Confirm the candidate version is consistent in runtime, installer, package,
      documentation, and provenance.

Stop if source and Plan revisions differ or any production build reports dirty
provenance. Developer evidence may diagnose a failure but cannot be promoted.

## 2. Reproduce profiles

- [ ] Build Standard, Full, and Worker in clean, separate roots.
- [ ] Install each profile into a new stage outside its build tree.
- [ ] Verify the Worker stage contains neither GUI entry points nor GUI modules.
- [ ] Repeat all three builds on the independent host.
- [ ] Compare installed inventories and binary digests.
- [ ] Run package qualification, native SBOM, license, security,
      confidentiality, and extension qualification on the exact stages.
- [ ] Move a copy of each stage and execute relocated smoke journeys.

Any stage mutation after qualification invalidates its package-derived evidence.

## 3. Execute functional evidence

- [ ] Run the complete headless suite from the copied build tree.
- [ ] Run the live GUI workflow suite with screenshot/session evidence.
- [ ] Execute the corpus campaign at least three times against the same binary.
- [ ] Confirm all repetitions have identical revision, binary, check set, and
      unit count, and each carries clean provenance.
- [ ] Run the eight-hour/50-cycle release soak, not the preflight policy.
- [ ] Inspect resource peaks, timeouts, child cleanup, output markers, and
      deterministic artifact digests.

The five-second preflight validates orchestration only. It never closes the
release-duration soak row.

## 4. Execute external matrices

- [ ] Compile and sign the installer; record installer and matrix digests.
- [ ] Run every clean Windows OS/architecture/privilege/install-mode cell.
- [ ] Exercise install, launch, repair, upgrade, rollback, uninstall, guarded
      purge, PATH/shortcut behavior, and relocated execution as required.
- [ ] Run every migration cell for every supported predecessor, fixture class,
      migration kind, and GUI/headless context.
- [ ] Run destructive recovery drills in disposable VMs or dedicated hosts.
- [ ] Retain logs, screenshots, event records, pre/post snapshots, and artifact
      digests for every cell.

Results must bind to the exact matrix and installer digests. A rerun of only a
failed step is acceptable only when the matrix policy permits it and the result
retains the complete attempt history.

## 5. Execute package-export journeys

- [ ] Export a complete package from a valid model (`package-export-complete`).
- [ ] Confirm an unpublishable model is refused and nothing is written (`package-export-refused`).
- [ ] Confirm the exported package has no authoring history and no `FaceN` token (`package-export-confidential`).
- [ ] Verify the package index names only files that were written.
- [ ] Execute required GUI and Worker variants without test doubles.

Console-only or synthetic exports are useful prechecks but cannot close
Gate H.

## 6. Review and approve

- [ ] Aggregate security, license, confidentiality, extension, package,
      migration, Windows, recovery, corpus, soak, and product findings.
- [ ] Close every critical/high finding or record a permitted governed
      disposition with owner, rationale, evidence, approver, and expiry.
- [ ] Capture the second release-input manifest and run invalidation comparison.
- [ ] Repeat every invalidated evidence family before requesting approvals.
- [ ] Obtain detached, verified approvals from product, architecture, QA,
      release, security, and licensing authorities.
- [ ] Confirm approval scope digests match the candidate artifact and evidence.

An approval over a prior digest is not transferable to a rebuilt artifact.

## 7. Seal and promote

- [ ] Assemble RC1, RC2, and RC3; require every row to be met.
- [ ] Create the content-addressed evidence archive.
- [ ] Independently verify the archive and check for unreferenced objects.
- [ ] Sign and timestamp the archive manifest.
- [ ] Store artifact, installer, SBOM, source offer, notices, evidence archive,
      signatures, and verification instructions in controlled retention.
- [ ] Perform a download-and-verify rehearsal from the publication location.
- [ ] Record the promotion decision and named release owner.

Promotion is prohibited when the release candidate reports `open`, the final
input comparison requires requalification, archive verification fails, or any
required approval is missing, invalid, expired, or scoped to another digest.

## 8. Post-release readiness

- [ ] Confirm support intake, severity routing, and incident contacts.
- [ ] Confirm rollback artifact availability and revocation instructions.
- [ ] Confirm the known-limitations and certified-scope pages match the release.
- [ ] Schedule credential, certificate, dependency, and approval-expiry review.
- [ ] Preserve a disposable environment capable of replaying installation and
      recovery against the retained artifacts.

The release record is complete only when a different qualified operator can
verify the artifact and reconstruct why it was promoted without relying on CI
state, private memory, or mutable links.
