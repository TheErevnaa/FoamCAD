# Publication, Support Bundles, and Retention

## Immutable publication

Publication is a controlled copy of candidate-bound artifacts into a named
repository and channel. Requests enumerate artifact name, SHA-256, size, media
type, optional signature digest, retention class, and immutability requirement.

Candidate and stable channels must be immutable. Receipts record repository,
channel, object and version identifiers, source and stored digests, size,
immutability, operator, and time. Every expected artifact must appear exactly
once and its bytes must remain unchanged.

## Channels

Internal is for nonpromotable engineering artifacts. Release-candidate is for
fully assembled but not yet promoted candidates. Stable is for the one
promotion-locked release. Moving an object between channels is a new publication
with a new receipt; aliases do not establish evidence.

## Promotion lock

Promotion requires a passing candidate, promotable clean provenance, passing
approval ledger bound to the candidate report, sealed archive, frozen policy,
source revision, and release tag. The promotion lock hashes these values.

Verification compares every input. A changed tag, source, candidate, archive,
approval ledger, or policy invalidates promotion. Locks are never edited.

## Retention classes

Each class declares minimum duration, replica count, immutability requirement,
and deletion approval role. Stored objects bind class, creation time,
immutability deadline, replica identifiers, legal holds, and superseded state.

An object is deletion-eligible only after both retention and immutability expire,
all legal holds are removed, it is superseded, replica policy passes, and the
authorized deletion workflow approves. Eligibility is not deletion.

## Replication

Replica identifiers represent independently governed copies. Multiple keys in
one mutable directory do not establish independent replication. Periodically
verify each replica digest and record repair without changing the stored object
identity.

## Support bundles

Support bundles use explicit bounded inputs and destinations. Text inputs are
redacted for credential assignments, private-key markers, authorization values,
Windows usernames, and email addresses. Findings record redaction code and count
without retaining matched secret bytes.

Each entry binds redacted size and digest plus the source digest. The ZIP uses a
fixed epoch and private permissions. Verification rejects missing, untracked,
changed, unsafe, or still-secret entries.

Redaction is defense in depth, not permission to collect unnecessary data.
Operators review the manifest and organizational privacy basis before transfer.
Customer geometry is excluded unless the customer and support policy authorize
it explicitly.

## Tutorial and operations evidence

Clean-install tutorials and operational rehearsals reference published
candidate artifacts. Each assertion carries evidence digest. Missing or failed
assertions prevent campaign completion. Destructive tutorial steps require
recovery instructions.

## Audit

Retain failed candidates, invalidated evidence, findings, approvals, publication
receipts, and promotion locks according to their governed class. Do not describe
an archived failed candidate as released. Stable promotion remains a distinct
event supported by a verified lock.
