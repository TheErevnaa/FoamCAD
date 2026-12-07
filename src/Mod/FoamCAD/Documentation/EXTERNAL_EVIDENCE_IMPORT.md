# External Evidence Import

## Boundary

Clean build hosts, Windows
qualification machines, signing services, and independent reviewers produce
evidence outside the FoamCAD process. Their files are untrusted input until they
cross the quarantine boundary. A familiar filename or trusted network location
does not bypass validation.

The importer never executes an artifact, follows an embedded path, loads a
plugin, resolves an external reference, or repairs malformed content. It reads a
bounded UTF-8 JSON object, verifies declared identity, and copies accepted bytes
into content-addressed storage.

## Import expectation

Before transfer, the coordinating system creates an expectation containing:

- exact artifact format;
- transport SHA-256 obtained through an independent channel;
- release candidate identifier;
- expected producer identity;
- expected environment identity; and
- whether test-double evidence is allowed.

Hardened-V1 package-export expectations do not permit test doubles. Test
doubles remain useful for local contract tests but cannot satisfy Gate H.

## Producer envelope

External records include a producer object with stable producer and environment
identifiers plus an explicit test-double flag. The artifact binds its candidate,
source revision where applicable, contract version, inputs, observations,
decision, and creation time.

Product versions are pinned. Labels such as latest, installed, default, local,
or development are not reproducible version identities. Environment identity
binds the reviewed product installation and configuration, not merely a host
name that may later be repurposed.

## Inspection sequence

The importer performs these steps before writing destination state:

1. resolve the operator-supplied source as a regular file;
2. enforce the configured nonzero maximum byte size;
3. decode strict UTF-8 JSON and require an object root;
4. recalculate and compare the transport SHA-256;
5. identify the artifact through the closed schema registry;
6. reject unknown formats and unsupported versions;
7. validate the complete artifact against Draft 2020-12 schema;
8. enforce semantic domain invariants;
9. compare format, candidate, producer, and environment with expectation;
10. reject forbidden test-double or template-only pass records; and
11. return every deterministic rejection reason without importing bytes.

The optional JSON Schema library is not an optional release check. If it is not
installed on an import station, validation reports an explicit blocker and the
artifact is not accepted.

## Atomic storage

Accepted files are copied to a sibling temporary file under the controlled
destination. The importer hashes the temporary copy, compares it with the
source digest, then atomically replaces the content-addressed object path. The
path uses the full SHA-256 and therefore does not depend on the source filename.

If an object already exists at that digest, its bytes must hash correctly. A
collision between path and content is treated as store corruption.

The import record binds artifact digest, candidate, producer, and environment.
Its identifier is the canonical digest of those fields. Reimporting identical
evidence is idempotent; conflicting metadata at the same identifier is an error.

## Import audit

The store audit reads every import record, validates safe relative object paths,
requires the stored file, recalculates its SHA-256, and reconstructs the import
identifier. A missing records directory, malformed record, missing object,
changed object, or identity mismatch blocks promotion.

Imported evidence is still subject to freshness, clean-source, real-environment,
supersession, and candidate acceptance rules. Import success establishes safe
custody and identity, not that the observed product behavior passed.

## Supersession

A rerun creates a new artifact and may reference the exact prior artifact it
supersedes. It must use the same format and have a later creation time. The old
artifact and failed decision remain in the audit trail. An unrelated artifact,
cross-format record, self-reference, or unknown predecessor cannot be used to
hide a current failure.

## Operational handling

Transfer external files through the approved evidence channel. Do not email
unbounded logs or copy them into source control. Scan transfer media according
to organizational endpoint policy. Retain the independent digest message and
operator identity. Redact secrets at the producer; the importer deliberately
does not attempt to sanitize and then accept confidential evidence.

When import fails, preserve the quarantined original according to incident and
privacy policy, record the deterministic rejection, and ask the producer for a
new signed artifact. Never edit an external record by hand to make validation
pass.

## Release interpretation

The local importer and its tests close the software mechanism for accepting
external evidence. They do not supply the evidence. The package-export
journeys, two-host clean builds, lifecycle and recovery matrices, signatures,
soak duration, and independent approvals remain open until their real artifacts
successfully cross this boundary and satisfy the frozen candidate rules.
