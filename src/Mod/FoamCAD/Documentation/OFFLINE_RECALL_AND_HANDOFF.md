# Offline Operation, Artifact Recall, and Release Hand-off

Hardened-V1 must remain operable without internet access, removable when a
published artifact is unsafe, and supportable after release engineering hands
the candidate to operations. These controls produce evidence contracts; they
do not assert that a rehearsal occurred.

## Offline campaign

Standard, Full, and Worker each require an offline scenario. The laboratory
removes the default route, disables DNS, installs a captured firewall policy,
and runs a representative document operation. Observations include every
network attempt, exit result, output digest, runtime duration, and external
dependency prompt.

External network attempts fail qualification even when the firewall blocks
them, because a blocked attempt still reveals an undeclared runtime dependency.
Loopback is permitted only on ports explicitly named by the scenario. The
campaign does not treat a cached online response as offline evidence; all
inputs must be sealed before isolation.

## Artifact recall

A recall declaration binds the candidate, artifact bytes, severity, reason,
declarer, declaration time, and optional replacement candidate. Each required
download endpoint or mirror is then observed independently. A passing endpoint:

- no longer serves the recalled artifact;
- serves the approved advisory bytes;
- confirms cache purge;
- completes within the recall time objective; and
- serves only the declared replacement digest, when a replacement exists.

The operational rehearsal must cover signing compromise, download disablement,
advisory publication, cache invalidation, replacement verification, and support
escalation. Recall evidence belongs in the incident archive and the release
archive of the replacement candidate.

## Cross-functional hand-off

The hand-off packet binds the final archive and its retained artifacts. At a
minimum it routes to release operations, support, security, records management,
and the product owner. Each recipient signs the same packet digest after issue.
Missing, stale, mismatched, or rejected acknowledgements leave hand-off
incomplete. Acceptance cannot conceal exceptions; exceptions require explicit
rejection and remediation.

The packet should include final distribution digests, installer and relocation
results, scope limitations, support procedures, recall contacts, retention
classes, trust material, SBOM and notices, source material, approval records,
and archive restoration instructions. Confidential artifacts remain access
controlled even though their digests appear in the packet.

## Promotion boundary

Offline, recall, and hand-off records are candidate-bound inputs. Templates,
locally constructed examples, or records from a superseded candidate cannot
satisfy promotion. The final assembly rejects stale digests and remains locked
until all required evidence and independent approvals are present.
