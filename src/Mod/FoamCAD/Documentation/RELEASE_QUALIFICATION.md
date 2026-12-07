# FoamCAD Release Qualification

## Purpose

This runbook converts the Master Plan Gates A–I into evidence that a release
authority can reproduce and audit. It does not declare a release ready merely
because local tests pass. Clean provenance, external product environments,
supported Windows virtual machines, signing infrastructure, and independent
approvals remain separate requirements.

## Governing principles

1. Evidence is immutable after collection.
2. Every record is bound to one source revision, matrix digest, corpus digest,
   build identity, profile, platform, and dirty-state declaration.
3. Dirty source may produce developer evidence but never promotable evidence.
4. An omitted cell is incomplete, not passing.
5. A blocked external dependency remains blocked; a local double cannot replace
   the named product or authority.
6. Findings at high or critical severity block unless an authorized, explicit,
   scope-limited waiver exists.
7. Approvals bind the exact candidate report digest.
8. Changed inputs automatically invalidate dependent evidence.
9. The final archive rejects files not declared by its manifest.
10. Gates close only through their named authorities.

## Evidence directory

Use one new empty directory for a campaign:

```text
campaign/
  records/
  index.json
  specifications.json
  candidate.json
  evidence-seal.json
  archive-manifest.json
```

Never reuse a directory from an earlier candidate. The append-only store
refuses duplicate evidence identifiers, changed record bytes, mixed
provenance, untracked JSON, and index-body tampering.

## Step 1 — freeze the candidate

Record:

- full source revision;
- dirty status (must be false for promotion);
- build profile;
- build host and clean-root identity;
- capability-matrix SHA-256;
- certification-corpus SHA-256;
- staged-build SHA-256;
- toolchain and configure-input SHA-256.

Do not proceed if the revision is `unknown`, source is dirty, or the staged
build has no content identity. Preserve a source bundle or corresponding-source
locator alongside this record.

## Step 2 — generate campaign specifications

Run:

```powershell
python Distribution/release_qualification.py specs --output campaign/specifications.json
```

The generated file contains:

- the 30-cell Windows lifecycle matrix;
- the 27-cell forced-termination recovery matrix;
- all three package-export journeys;
- all ten operational rehearsals;
- the Hardened-V1 Gate A–I requirements.

This file is a template. `external_results_supplied` remains false until
results from the named environments are ingested and verified.

## Step 3 — reproduce build profiles

For Standard, Full, and Worker:

1. Check out the exact revision in clean root A on host A.
2. Configure with the locked toolchain and recorded profile.
3. Build from scratch.
4. Run the complete copied-build evidence suite.
5. Inventory every staged byte.
6. Repeat in clean root B on independently identified host B.
7. Compare artifact paths, sizes, and hashes.
8. Investigate every missing or differing artifact.

The comparison passes only when the same profile, revision, matrix, and
toolchain produce identical inventories and all checks pass. Two roots on one
host or two builds in one root remain incomplete. If Gate A retains Linux
Worker support, at least one Worker attestation must identify the supported
Linux host.

## Step 4 — certification and parity

Collect:

- complete certification-corpus campaign;
- semantic-safety campaign;
- GUI/headless parity record;
- frozen performance-envelope record;
- three clean deterministic corpus repetitions;
- required eight-hour and 50-cycle soak.

The soak must satisfy both time and cycle minima. A short preflight is useful
developer evidence but not qualification. Contract-visible observation and
artifact digests must remain identical unless the policy explicitly declares
a normalized nondeterministic field.

## Step 5 — package export

Execute the package-export journeys (and the governed-agent journey) using
version-pinned, production-like environments. Each response must carry:

- request digest;
- environment identity and executable digest;
- build version;
- supported contract version;
- output artifact digests;
- exact assertion set;
- start and finish timestamps;
- log digest;
- environment owner identity.

Responses from a test double or non-production environment are retained as
developer evidence with decision `blocked`; they never satisfy Gate H.

## Step 6 — distribution qualification

Complete all of the following:

- relocatable runtime inventory;
- moved-path launch and copied-build checks;
- NSIS structural audit;
- NSIS compilation;
- installer and ZIP byte inventories;
- Authenticode signing of every native artifact;
- RFC3161 timestamp verification;
- signature verification on a clean supported Windows host;
- 30-cell lifecycle campaign;
- 27-cell recovery campaign;
- SBOM, notices, and corresponding-source audit;
- confidentiality audit;
- documentation audit;
- ten operational rehearsals.

## Step 7 — candidate aggregation

Every requirement result names existing evidence IDs. The aggregator checks
that those records provide the formats required by the requirement. Unknown
IDs fail. Missing formats remain incomplete. Blocking findings override a
nominal pass.

Gate decisions use this precedence:

1. fail;
2. blocked;
3. incomplete;
4. pass.

The overall candidate also requires clean promotable provenance and all named
authorities. A technically green candidate without approvals is incomplete.

## Step 8 — approvals

Collect distinct approvals from:

- architecture;
- quality assurance;
- release engineering;
- security;
- licensing;
- product authority.

Each approval identifies the exact candidate subject digest, approver,
authority, decision, timestamp, and note. Expired approvals or approvals for an
earlier digest do not count. An implementer cannot self-approve a role whose
policy forbids that conflict.

## Step 9 — seal and archive

Verify the evidence store with clean provenance and no untracked records.
Create the evidence seal, assemble the archive, then create the archive
manifest. Copy the archive to independent storage and verify it offline.

After sealing, any changed, removed, or added file invalidates verification.
Do not edit records to improve presentation. Create a new candidate and new
evidence instead.

## Required stop conditions

Stop promotion immediately when:

- source is dirty or revision is unknown;
- a required matrix cell is absent;
- a product response comes from a double;
- a signature is invalid, untrusted, or untimestamped;
- a staged native file is unowned in the SBOM;
- confidential authoring geometry appears in a runtime package;
- recovery overwrites the only good copy;
- a high/critical finding has no authorized waiver;
- an approval binds a different digest;
- evidence verification reports tampering or mixed provenance.

## Developer evidence

Developer evidence is valuable for finding defects and stabilizing scripts.
Label it clearly. It may use dirty source, local machines, unsigned files,
short soak duration, or product doubles. These facts affect promotion, not the
technical observation itself. Never relabel developer evidence as release
evidence after collection.
