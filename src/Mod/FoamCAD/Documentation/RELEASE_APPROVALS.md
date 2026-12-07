# Release authority approvals

Final promotion requires product-lead, architecture, QA, release, security, and
licensing decisions. Approval records bind named people to exact evidence bytes
and retain rationale, findings, expiry, independence, and detached signature.

## Required fields

Each record has a stable approval ID; authority role, identity, organization,
contact, and independence group; approve or reject decision; decision and expiry
timestamps; substantive rationale; digest-bound scope; findings; signature; and
record digest.

Approvals expire within 366 days. Expired decisions and unresolved high or
critical findings block promotion. Accepting a blocking finding requires an
explicit authority disposition and rationale.

## Independence

One person may not supply multiple required approvals in the same release set.
Security and licensing independence groups must differ from release. Further
organizational separation may be enforced outside the repository.

## Signature verification

GPG and minisign verification commands are templated to payload, signature, and
fingerprint inputs. Arbitrary tools and unresolved variables are refused.
Organizational-attestation records require verification through the owning trust
system; a placeholder signature never passes locally.

The signature timestamp equals the decision timestamp. The record digest detects
any later change to authority, rationale, scope, findings, or signature fields.

## Scope

Scope references are safe relative paths under the approval workspace with
format, status, size, and SHA-256. Mutation, missing files, broken formats, or
status changes invalidate the decision.

## Rejection and rerun

A reject decision is evidence, not a tool error. Preserve it. Correct the release
artifact or finding, create new evidence, and request a new approval. Never edit
an old decision into an approval.
