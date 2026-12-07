# Evidence archive, recovery drills, and invalidation

Release evidence is useful only if the team can prove what it covered, detect
later alteration, and know when a candidate change makes it stale. These
controls turn an assortment of JSON reports into a governed release record.

## Sealed evidence archive

`Distribution/evidence_archive.py` copies each selected report or attachment
into a content-addressed object store. Object paths are derived from SHA-256,
and the manifest records a unique logical name, original filename, size,
digest, JSON format/version/status where applicable, candidate name, source
revision, and artifact digest.

The creator rejects symlinks, non-regular files, duplicate source paths,
unparseable JSON, unsafe output reuse, and configured safety-limit overflow.
Copies are written to a temporary file, flushed, rehashed, and atomically
published. Identical inputs share one object without losing their separate
logical manifest entries.

Verification is independent of creation. It recalculates every size and digest,
checks the content-addressed path, validates manifest totals and its canonical
content digest, rejects symlinks, and reports unreferenced objects. The archive
is not a signature: after verification, sign the manifest using the governed
release signing process and store that detached signature beside the archive.

```powershell
python Distribution/evidence_archive.py create `
  --output release-evidence-archive `
  --candidate RC2 --revision 0123456789abcdef `
  --artifact-sha256 $artifactSha `
  --evidence release-candidate.json --evidence approvals.json

python Distribution/evidence_archive.py verify `
  --archive release-evidence-archive --output archive-verification.json
```

Archive creation must run only after the candidate evidence set is complete.
Adding a missing report creates a new manifest digest and requires the archive
approval/signature to be repeated.

## Recovery drill qualification

Automated recovery code does not prove recovery under destructive conditions.
`Distribution/recovery_drill.py` generates an exhaustive plan over real fixture
classes and both GUI/headless contexts where applicable. The plan includes:

- application crash;
- power loss during save;
- disk full during save;
- interrupted upgrade;
- worker termination; and
- evidence-store corruption.

Each returned cell must attest that the failure was actually injected, no test
double was used, product detection happened before operator intervention, no
data was lost, and no state silently diverged. Scenario-specific assertions
must include observed outcomes. At least three digest-bound attachments are
required so QA can inspect pre-failure, failure, and recovered state.

Do not execute destructive drills on a developer workstation or the only copy
of a fixture. Use a disposable VM or dedicated test host, snapshot it first,
and place each fixture in an isolated temporary volume. The assessment tool is
safe to run locally because it only validates externally produced results.

## Input manifests and invalidation

`Distribution/release_invalidation.py` snapshots exact release inputs into a
`foamcad.release-input-manifest`. Inputs are classified as binary, installer,
source, documentation, policy, fixture, or extension registry. The comparison
engine maps a changed, added, removed, or identity-changed input to the evidence
families that must be repeated.

Default invalidation is deliberately broad. A binary change invalidates
package, profile, corpus, soak, Windows, migration, integration, security,
license, extension, confidentiality, and approval evidence. A fixture change
invalidates corpus, soak, migration, integration, recovery, and approvals.
Policy changes invalidate every affected technical audit and approvals.

The shipped `Resources/release-invalidation-policy.json` makes this mapping
reviewable and version-controlled. It conforms to
`Resources/schemas/release-invalidation-policy.schema.json`; custom release
policies must provide every category rather than silently falling back for a
missing rule.

Revision labels alone do not invalidate evidence: content manifests do. A
revision change with identical declared inputs is reported for review; a file
change with an unchanged revision still triggers requalification. This catches
dirty-tree or post-build modification cases that tag-based automation misses.

## Release sequence

1. Capture the release-input manifest before qualification.
2. Run technical qualification against the exact candidate.
3. Capture inputs again immediately before approval.
4. Compare manifests and repeat every invalidated evidence family.
5. Obtain formal approvals bound to evidence and artifact digests.
6. Build and independently verify the sealed evidence archive.
7. Sign the archive manifest and transfer it to controlled retention storage.

No invalidation result grants a waiver. `requires_requalification=false` means
only that the declared byte inputs did not change. Expired approvals, newly
discovered findings, infrastructure incidents, or policy decisions can still
require a repeat.
