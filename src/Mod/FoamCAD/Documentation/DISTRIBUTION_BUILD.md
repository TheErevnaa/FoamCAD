# Deterministic Distribution Build

## Objective

The distribution process turns an already verified profile build into two
deliverables: a relocatable ZIP and an NSIS installer carrying the same runtime
payload. Packaging does not compile product code, discover arbitrary files, or
repair an incomplete build. It consumes an explicit reviewed stage plan.

## Inputs

Freeze these inputs before staging:

1. clean source revision and source archive SHA-256;
2. candidate identifier and profile;
3. build artifact manifest from a passing clean-build observation;
4. ordered source-to-destination stage rules;
5. required runtime roots;
6. native binary inspection records;
7. component and notice catalog;
8. installer metadata;
9. signing policy; and
10. release policy and schema inventory.

Every input digest becomes evidence. An input change creates a new package and
invalidates downstream signature, relocation, matrix, and approval records.

## Runtime staging

Use a new absent or empty stage outside the source root. The stage builder:

- normalizes source and destination paths;
- rejects absolute, drive, dot, parent, and empty segments;
- rejects case-folded destination collisions;
- rejects symbolic links;
- requires every non-optional source;
- copies through a sibling temporary file;
- applies deterministic executable or data modes;
- verifies source and copied SHA-256;
- requires the configured runtime roots; and
- writes a canonical content-root manifest.

If staging fails, discard the exact stage. Do not reuse a partial stage. A stage
with any undeclared file fails verification by default.

## Runtime manifest

Each manifest entry binds destination path, SHA-256, byte size, executable bit,
and source path. The content root hashes ordered path/digest pairs. The manifest
digest binds candidate, revision, profile, entries, content root, and creation
time. Runtime verification recomputes all sizes and hashes and rejects links,
missing files, untracked files, and collisions.

## Native closure

Capture PE imports and delay-load imports using the approved inspection tool on
every staged EXE, DLL, and PYD. The inspection record must identify architecture
and imported DLL names. The evaluator requires a record for every native binary
and rejects records for absent binaries.

Each dependency must resolve to:

1. an identically named staged binary;
2. the frozen Windows system allowlist;
3. a Windows API-set contract; or
4. an explicitly approved external prerequisite.

Anything else is missing and blocks packaging. Same-name staged binaries with
different bytes are blocking because Windows loader search order can select the
wrong one. Every binary must match the package architecture.

## Relocatable ZIP

Build the ZIP only from a verified stage. Members are path-sorted, use the fixed
1980 ZIP epoch, deterministic compression, UTF-8 names, and stable permissions.
The ZIP contains files only—no explicit directory entries. Verification rejects
traversal, absolute paths, case collisions, unsorted members, CRC errors, excess
member count, or excessive expanded size.

Build twice in independent roots. The complete ZIP SHA-256 must match. A
matching content manifest with different ZIP bytes is not sufficient for the
reproducible-bundle exit criterion.

## NSIS source

The generator consumes the same runtime manifest. It refuses missing executable
or license inputs and rejects NSIS metacharacters in metadata. The generated
source:

- requests administrator execution;
- uses the selected `$INSTDIR`;
- writes 64-bit registration;
- installs only manifest files;
- creates the supported shortcut and uninstall registration;
- creates an uninstaller;
- deletes files individually from the manifest;
- removes directories only when empty; and
- never deletes profile or user-document roots.

The uninstall section deliberately does not use recursive directory deletion.
User-data purge, if ever provided as a support-only operation, is not embedded
in the production uninstaller.

## Installer compilation

Compile the generated source with the pinned NSIS toolchain through an argument
array, never a shell string. Capture tool version, source digest, payload
manifest digest, stdout/stderr hashes, exit code, and installer digest. Compile
twice from independent roots and compare the unsigned installer bytes before
signing.

## Notices and corresponding source

The notice catalog pins component ID, name, version, SPDX expression,
copyright, license file, optional upstream notice, and corresponding source or
written offer. Every declared file must exist and be hashed. Copyleft components
without source material or an applicable written offer block distribution.

Generated notices are sorted by component name and version. They supplement,
not replace, full license texts and upstream notices.

## Signing

Sign only the reviewed signable inventory. Require SHA-256 file digest and RFC
3161 timestamp. Verify signer, chain root, timestamp root, signing time,
revocation state, and final artifact digest. Repeat verification offline from a
clean host using frozen trust roots.

Signing changes executable bytes. Record both unsigned reproducibility evidence
and signed artifact evidence. Do not require independent signing operations to
produce byte-identical signatures when timestamp tokens legitimately differ;
require their unsigned inputs and verified signer policy to match.

## Moved-path qualification

Extract or install to a path different from both source and build roots. Rename
or move the complete directory, launch through its shipped entry point, and run
the copied-build checks. Scan outputs and configuration for absolute source
references. Repeat on a clean machine with no developer environment.

## Completion

Local stage, ZIP, NSIS-source, native-closure, and notice audits establish that
the packaging mechanism behaves correctly. Release completion additionally
requires clean-host independent reproduction, real NSIS compilation, signing,
timestamping, moved-path execution, Windows matrix results, and formal licensing
and release approvals.
