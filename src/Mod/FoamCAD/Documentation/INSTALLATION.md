# Installation and Relocatable Distribution

## Supported artifacts

Hardened V1 distributes:

- a signed NSIS installer;
- a signed or manifest-sealed ZIP runtime;
- the exact corresponding-source locator;
- notices and SBOM;
- offline verification instructions.

Both installer and ZIP contain the same runtime closure for a given profile.
Packaging differences are recorded, not silently ignored.

## Relocatable runtime

No runtime component may depend on:

- the build-tree absolute path;
- the source checkout;
- a developer home directory;
- a fixed drive letter;
- the original staging directory;
- an unrecorded system Python or Qt;
- user-global plugins.

Moved-path qualification copies the staged runtime to a different root, then
launches and runs the copied-build evidence suite. The record names original
and moved roots, exit status, checks passed/total, detected absolute source
references, host, and artifact digest.

## Installer invariants

The NSIS source must:

- request the declared privilege level;
- present the license;
- allow directory selection;
- use `$INSTDIR` for application files;
- use 64-bit registry view where required;
- write an uninstaller;
- include an uninstall section;
- preserve user data by default;
- avoid shell execution;
- avoid broad recursive deletion;
- avoid hard-coded drive paths.

The structural audit is necessary but not sufficient. `makensis` compilation
and clean-VM execution remain required.

## Application and user roots

Application files and user data must be disjoint. Neither root may contain the
other. The lifecycle manager stores immutable version slots below the
application root and keeps projects, preferences, recovery candidates, logs,
and caches below the user root.

Uninstall removes application slots but preserves user data. Purging user data
requires a separate explicit workflow and the exact confirmation token. The
shipping uninstall script must not embed that token.

## Clean install procedure

1. Start from a supported clean Windows VM snapshot.
2. Verify media digest and signature.
3. Verify RFC3161 timestamp and certificate trust.
4. Record Windows build, privilege, locale, and VM identity.
5. Install to the default path.
6. Launch from the installed shortcut.
7. Confirm curated workspace and branding.
8. Create and save a project.
9. Run copied-build checks.
10. Repeat to a non-default moved path.
11. Retain event logs and installer log.

## Repair procedure

1. Install and verify a known-good version.
2. Corrupt one application file in the active slot.
3. Confirm verification detects degradation.
4. Run repair using media for the same active version.
5. Confirm staged bytes are verified before replacement.
6. Confirm active version becomes intact.
7. Confirm projects and preferences are unchanged.
8. Confirm repair refuses an already-intact installation.

## Upgrade and rollback

Upgrade stages a new immutable slot, verifies it, then atomically changes the
active pointer. The previous slot becomes rollback. It is not modified.

Rollback verifies the old slot before activation and swaps active/rollback
pointers. It does not copy application bytes in place. If rollback media is
damaged, rollback stops and reports the slot as unsafe.

## Uninstall

Verify:

- application slots removed;
- active state removed;
- user projects retained;
- recovery data retained or deliberately archived;
- reinstall succeeds;
- retained project reopens;
- explicit purge rejects an incorrect token;
- exact purge workflow removes only the approved user root.

## Evidence

Each lifecycle cell records:

- bundle verified;
- operation complete;
- user data preserved;
- registry consistent;
- moved-path launch;
- event log clean;
- before/after slot inventory;
- lifecycle journal;
- screenshots or logs where required;
- operator and host identity.

The full Windows lifecycle campaign contains 30 cells: three supported Windows
versions × two privilege modes × five journeys. Missing cells are incomplete.
