# Formal Review Campaign

## Required reviews

Hardened V1 requires security, confidentiality, extensions, licensing,
architecture, quality, product, and release review packets. A packet is a frozen
set of candidate-bound inputs and blocking questions for a named reviewer role.

## Packet construction

Each input has an identifier, title, artifact SHA-256, and required flag.
Typical inputs include the threat model, security scan, confidentiality audit,
extension registry, SBOM, native closure, notices audit, corresponding source,
test campaigns, scope statement, findings ledger, policy, and archive manifest.

Questions are explicit and answerable. Avoid prompts such as “looks good?”.
Examples include:

- Are all high and critical threats mitigated, transferred, or time-bound by an
  authorized acceptance?
- Does the runtime contain customer geometry, secrets, or authoring material?
- Is every executable extension signed, allowlisted, and least-privileged?
- Does every staged component have a pinned version and valid license path?
- Does corresponding-source material cover modified copyleft components?
- Do all candidate tests bind the same clean revision and artifact digests?
- Are supported-scope and known-limitation claims accurate?
- Is final publication immutable and recoverable?

## Review record

The reviewer answers every question with accepted, rejected, changes required,
or open. An accepted answer requires evidence identifiers and rationale. The
record binds packet digest, candidate digest, reviewer identity and role,
answers, review time, and signed-record digest.

Packet or candidate mismatches fail. A review cannot predate its packet. The
reviewer role must satisfy the packet. Blocking questions must be accepted.

## Separation of duties

Implementers prepare evidence and answer questions, but they cannot supply the
sole independent authority for their own work. Identity policy is evaluated in
the approval ledger. A review record does not substitute for the final
authority approval unless policy explicitly binds that role and subject.

## Changes required

Preserve the original packet and record. Remediate against a new revision,
invalidate dependent evidence, produce a new candidate digest where required,
and issue a new review packet. Do not edit an accepted or rejected record.

## Threat model

The threat model identifies trust boundaries, data classes, controls, threats,
mitigations, evidence, owners, states, and expiring risk acceptance. Every trust
boundary needs threat coverage. High or critical threats cannot remain merely
identified. Mitigated and closed threats require mitigation evidence.

The default boundaries cover GUI-to-core, core-to-worker, worker-to-product,
external evidence import, signing, and extension loading. Reviewers add threats
and boundaries when deployment architecture introduces more zones.

## Extension review

The locked registry pins publisher, version, root, entry points, permissions,
files, signatures, and production approval. Staged files must exactly match the
manifest. Forbidden or unlisted permissions, missing signature, unknown
publisher, changed entry point, or untracked file blocks approval.

Worker ships no interactive extension definitions. Full-profile extensions are
not implicitly approved for Standard or Worker.

## Licensing review

Review native and Python SBOMs, license expressions, notices, license texts,
source archives, written offers, modifications, build instructions, and
redistribution conditions. Automated audits find missing records; licensing
authority determines legal sufficiency.

## Campaign result

All eight review types need passing records bound to one candidate. Missing,
unknown, mismatched, or failed records keep the campaign incomplete. Automated
packet evaluation cannot create reviewer identity or formal approval.
