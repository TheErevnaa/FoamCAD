# FoamCAD release operations runbook

This runbook converts the FC11 release requirements into an operator sequence.
It is deliberately conservative: a locally passing pipeline is not a release
approval, and missing evidence remains visible as an open or blocked row.

## Roles and separation of duties

The release operator creates artifacts and evidence. The security reviewer owns
the security approval. The open-source reviewer owns the licensing approval. A
certificate custodian controls the production signing identity. The
integration authority owns the package-export results.
One person may perform more than one role only when the applicable organizational
policy permits it, but evidence must still identify the authority and decision.

Do not place certificate private keys, authentication tokens, waiver credentials,
or customer models in the source tree, staging tree, qualification tree, or logs.
The automated security scan records only hashes for suspicious content.

## Preconditions

Before beginning, record:

- the committed source revision and branch;
- the supported Windows versions and architectures;
- the production profile definitions;
- the pinned dependency environment or lockfile;
- the installer compiler version;
- the Windows SDK and `signtool` version;
- the certificate subject and SHA-256 thumbprint;
- the RFC 3161 timestamp service URL;
- the named security and licensing reviewers;
- the versioned external-product test environments.

The worktree used for production artifacts must be clean. A dirty build can be
used for diagnosis, but its profile evidence must say `source_dirty: true` and
the artifact must not be promoted.

## 1. Build the three profiles

Build Standard, Full, and Worker from the same committed revision and pinned
toolchain. Use a fresh build and install directory for every profile. Retain the
profile-build matrix, build logs, installed-file inventories, and provenance
records. Every artifact must identify the profile, revision, production flag,
and source-dirty state.

Reject the profile matrix if:

- fewer or more than the three required profiles are present;
- revisions differ;
- a production flag is false;
- source dirtiness is true;
- an installed-file inventory cannot be reproduced;
- a required runtime or plugin is resolved from the developer machine.

## 2. Execute runtime and GUI qualification

Run the consolidated headless checks against the installed production build, not
against source imports. Run unit tests with warnings promoted where practical.
Then launch a real GUI session and execute the live GUI assertion suite. Retain
the session identity, executable path, runtime version, assertion count, failure
list, and start/finish timestamps.

A console-only simulation is not GUI evidence. A GUI session is acceptable only
when the evidence states that Qt was up and all required assertions executed.

## 3. Run transactional lifecycle qualification

Run `lifecycle_matrix.py` in a new output directory. It covers clean install,
duplicate-install refusal, upgrades, rollback chains, tampered-media refusal,
repair, user-data preservation, explicit purge confirmation, lock contention,
path separation, and deterministic failures at transaction checkpoints.

Run `lifecycle_fuzz.py` with the recorded production seed, scenario count, and
step count. Preserve the full trace. A later investigator must be able to replay
the exact scenario from its seed. Any invariant failure blocks promotion even if
a subsequent rerun passes.

The local lifecycle runs do not replace VM testing. Execute install, launch,
upgrade, rollback, repair, and uninstall on every supported Windows version for
standard-user and administrator configurations. Confirm that uninstall preserves
user data by default and that purge requires the documented confirmation path.

## 4. Stage and inspect the bundle

Create staging media from an installed profile. Verify `bundle-manifest.json`
before running or signing any staged executable. The verifier must reject:

- absolute, parent-relative, duplicate, or case-colliding paths;
- missing, untracked, or hash-mismatched files;
- symbolic links or reparse-style indirection;
- missing or dirty production provenance;
- unexpected executables, scripts, plugins, or nested archives.

Staging is an offline operation. The installer and uninstall paths must not fetch
content or invoke a shell to expand the trusted computing base.

## 5. Security and licensing evidence

Run the source and staged-bundle security audit with the checked-in policy. Every
waiver must name a rule, subject, rationale, owner, and expiry. Expired or broad
waivers are invalid. Zero unwaived high or critical findings is necessary but is
not the formal security approval.

Generate CycloneDX SBOM evidence from the staged bundle. Run the license audit
against the reviewed component registry, notices, and corresponding-source offer.
Unknown components fail closed. Retain the SBOM, notices, license report, and the
reviewer's signed decision. Automation does not provide legal advice.

## 6. Compile and test the installer

Run the structural installer audit, then compile with the recorded `makensis`
binary and the verified stage. Preserve compiler output and the installer digest.
Do not accept structural audit success as compilation evidence.

On clean VMs test:

1. interactive and silent install;
2. first launch with no existing user profile;
3. launch with an existing compatible user profile;
4. upgrade from every supported predecessor;
5. rollback to the preceding version;
6. repair after controlled application-file corruption;
7. silent and interactive uninstall;
8. preserved user settings and documents;
9. explicit purge behavior;
10. reboot behavior where files are locked.

Capture screenshots only as supporting material. The authoritative result must be
machine-readable and identify VM image, OS build, privilege mode, installer hash,
case result, and timestamps.

## 7. Sign and verify trust

Create the signature plan before contacting the certificate. Confirm every native
executable, DLL, and installer is present in the plan. Sign with SHA-256 and an
HTTPS RFC 3161 timestamp service. Never export the private key into the release
workspace.

After signing, verify each artifact with the Windows trust provider. Verification
must establish a successful signature, SHA-256 digest, valid timestamp, expected
certificate identity, and an unchanged artifact inventory. Repeat trust checks on
a clean supported Windows image without developer certificates installed.

## 8. Determinism, soak, corpus, and integrations

Run the real-kernel soak with isolated workspaces and explicit environment inputs.
Retain bounded stdout/stderr tails, process return codes, timeouts, artifact hashes,
and normalized output hashes. Three deterministic repetitions satisfy only the
local rerun floor; the release-duration soak defined by the master plan remains a
separate requirement.

Execute the full certification corpus three times. Case selection, ordering, and
exclusions must be recorded. Run the package-export journeys against a
versioned installed build. Mocks and import checks are
useful diagnostics but are not Gate H acceptance.

## 9. Assemble and seal evidence

Run `qualification_runner.py` in a new, empty directory. Supply existing headless,
GUI, profile, licensing, integration, and soak evidence where available. The
runner executes local lifecycle/security/installer/signature planning, assembles
the release requirements, and creates a Merkle evidence index.

Run `evidence_chain.py verify` immediately after creation and again after copying
the qualification directory to durable storage. A changed JSON byte, metadata
field, path, identifier, or untracked evidence file must be investigated. Signing
the chain root through the organization's approved attestation system is external
to this repository.

## 10. Promotion decision

Promotion requires `release_ready: true`, no unreviewed failures, and recorded
decisions from every external authority. `locally_qualified: true` is insufficient.
The release operator must compare the qualification result with the master-plan
ledger and document every deferred item with owner, rationale, and target release.

If promotion is rejected, do not rewrite the original evidence. Create a new run
for the corrected artifact and link it to the rejected run. This preserves the
audit trail and prevents a passing rerun from erasing an earlier failure.

## Incident and rollback handling

For a failed install or upgrade, preserve the lifecycle journal and evidence log
before manual intervention. Use the lifecycle recovery operation first. Do not
delete version slots referenced by the current state or rollback chain. If manual
recovery is unavoidable, record every filesystem operation and hash the preserved
media before and after investigation.

For a compromised certificate, stop distribution, revoke according to certificate
policy, retain the signed artifact and timestamp evidence for investigation, and
produce a new build under a new qualification run. Re-signing the same unqualified
bytes does not close the incident.

For a security or licensing finding discovered after release, preserve the SBOM,
stage manifest, evidence-chain root, and authority decisions. Use these records to
identify affected versions and downstream integrations before issuing remediation.

## Evidence retention checklist

Retain at minimum:

- source revision and clean-worktree attestation;
- dependency locks and tool versions;
- profile build and install matrices;
- headless and live GUI evidence;
- lifecycle matrix and state-campaign traces;
- staged manifest and package evidence;
- threat model, security scan, waivers, and approval;
- SBOM, notices, source offer, license audit, and approval;
- installer compilation and clean-VM matrix;
- signature plan, signing output, and clean-machine verification;
- soak and three-pass corpus evidence;
- package-export journey results;
- release qualification, evidence index, and index verification;
- final named promotion decision.

Retention duration and storage controls are organizational decisions. The evidence
chain detects later byte changes; it does not by itself provide access control,
timestamp authority, identity attestation, or durable archival.
