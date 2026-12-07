# Confidentiality and extension qualification

This control pair prevents two common release failures: accidentally shipping
private data, and unintentionally expanding the executable trust boundary.

## Confidentiality audit

`Distribution/confidentiality_audit.py` examines both the staged runtime and
the authoring source. It reports file identity, rule, severity, and a bounded
description. It never includes the matched credential or sensitive content in
its JSON output.

The runtime stage must not contain editor state, test evidence, private keys,
credential files, customer/client/confidentially named files, development
caches, or source-only material. The authoring tree may contain tests and
documentation, but it must not contain private keys, credentials, or embedded
secret assignments. Binary and text scanning are bounded to keep the audit
predictable on large artifacts.

False positives are findings, not reasons to weaken the scanner. Resolve a
false positive with a narrow code change or a governed disposition containing
an owner, rationale, expiry, and approval. Never copy the matched string into
the disposition.

## Extension registry

`Resources/extension-registry.json` is deny-by-default. For the exact staged
package, every discoverable DLL, PYD, Qt plugin, FoamCAD module, and governed
Python extension must have:

- a canonical stage-relative path;
- publisher and version identity;
- an ABI compatibility declaration;
- explicit approval;
- a verified signature for native code; and
- an approved boundary for Python code.

Allowed script boundaries are `core-trusted`, `worker-isolated`, and
`restricted-api`. The label describes the enforced boundary; it is not a
promise to add isolation later. A registry entry absent from the package and a
package extension absent from the registry both fail qualification.

Case-folded paths are used during comparison because supported Windows
filesystems are normally case-insensitive. Two differently cased paths that
collapse to the same identity are a release blocker.

## Workflow

1. Build and install the release candidate into a new staging directory.
2. Generate an exhaustive file inventory and SBOM.
3. Populate the extension registry from that inventory and have the appropriate
   owners approve publisher, ABI, signature, and boundary data.
4. Run extension qualification against the immutable stage.
5. Run confidentiality audit against the same stage and the clean source tree.
6. Feed both reports into the finding registry and release candidate.

Example commands:

```powershell
python Distribution/extension_qualification.py `
  --stage stage --registry Resources/extension-registry.json `
  --output extension-qualification.json

python Distribution/confidentiality_audit.py `
  --stage stage --source . --output confidentiality-audit.json
```

An empty registry does not mean “extensions are allowed implicitly.” It passes
only when the exact stage has no discoverable extensions. A normal FoamCAD
distribution contains native and Python extensions, so release engineering is
expected to populate it from the actual staged inventory.

## Evidence handling

The reports contain paths, sizes, digests, identities, and findings. Treat them
as internal release records because filenames alone can reveal product or
customer context. Store them in the access-controlled evidence archive, not in
the shipped runtime. Evidence artifacts are excluded by the runtime
confidentiality rules.

Any change to stage contents, plugin registry, publisher allowlist, ABI policy,
or script boundary invalidates extension qualification. Any change to package
contents or source candidate invalidates confidentiality audit. Both must bind
to the same release-candidate digest used by formal approvals.
