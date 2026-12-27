# FoamCAD known issues

Tracked implementation limitations found during certification. Each entry states
the symptom, the root cause, what was tried, and the path forward, so the fix
can be picked up as its own change.

---

## ISSUE-1 — DIRECT.FILL.HOLE cannot fill a through hole

**Status:** fixed 2026-07-18 · **Severity:** medium · **Area:**
`foamcad/direct/stack.py` (`compute_fill_face`) · **Found:** 2026-07-18,
per-class corpus certification

### Resolution

`compute_fill_face` now tries three heal methods in order instead of one, and
each of them exists because the others cannot reach its case:

1. `_sew_heal` — the original re-sew of the kept faces. Still first, because it
   is exact where the neighbours already close the gap, which is the fused-boss
   case this issue's first attempt regressed.
2. `_defeature_heal` — OCCT defeaturing, which *can* extend trimmed neighbours.
   This is what fills a through bore, a fillet and a planar pocket. It is
   guarded: the result is accepted only if it is a valid solid with strictly
   fewer faces, because `defeaturing` silently returns the input unchanged when
   it does not recognise the feature (a fused boss, exactly), and returning
   that would report a fill that filled nothing.
3. `_plug_heal` — the plug path this issue proposed, reached only when the
   first two fail, which in practice means a *blind* hole (its flat bottom has
   no neighbour to sew to and defeaturing declines the wall alone). It refuses
   anything that is not a cylinder bounding a void, tested by `_bounds_void`
   (is the point just inside the radius material or air?) rather than by
   `_is_internal`, which is what mis-classified the fused boss the first time.

Certified by `corpus/direct/fill`: `fillhole_through_55x38x22_d12` and
`fillhole_blind_48x36x24_d10x9` both restore `l*w*h` exactly, alongside the
fillet (`fillround_*`) and pocket (`fillfaceset_*`) cases the same change
unblocked. FC4 `[9]` and `PREP.DEFEATURE.HOLE` remain green.

### Symptom (as found)

`DIRECT.FILL.HOLE` on a solid with a *through* hole (a bore open at both ends)
fails to recompute — the healed shape is invalid — so the operation reports a
failure. It works for a *boss* or a *blind/removable* feature.

### Root cause

`compute_fill_face` heals by removing the selected faces and re-sewing the
remaining faces into a solid (`Part.Shell(keep).sewShape()` → `Part.Solid`).
A through hole punches a circular opening in *both* the top and bottom faces;
removing the cylindrical wall leaves those two faces with open inner loops, so
the re-sewn shell is not closed and `Part.Solid` is invalid.

`PREP.DEFEATURE.HOLE` fills the same holes correctly by a different method — it
fuses a solid *plug* (`_plug_for`) into the void and `removeSplitter()`s.

### What was tried

Routing cylindrical targets through the plug path (shared with
`PREP.DEFEATURE.HOLE`). It fixed through holes but **regressed FC4**: FC4's
`[9]` case fills what it calls a "boss cylinder", which is in fact an external
cylinder fused on top of a block (`Part.Fuse(block, boss)`). Its cylindrical
face is classified internal, so the plug path fused a plug into already-solid
material and left a stray internal cylinder — an invalid/partial fill. Reverted
rather than regress a passing certification.

### Path forward (taken — see Resolution above)

Choose the heal method by whether the cylindrical face bounds a *void* (a hole
→ plug) or *material* (a boss → remove-and-sew), robustly — `_is_internal`
alone was not sufficient for FC4's fused boss. A reliable test is whether a
point just inside the cylinder radius (toward the axis) is inside the solid
(boss) or outside it (hole). Then:

- hole → fuse `_plug_for(face)` (the DEFEATURE.HOLE path);
- boss / other → remove-and-sew (the current path).

Add a `corpus/direct/fill` case with a through hole once fixed, and keep FC4's
boss case green. The plug builder was drafted and can be recovered from git
history (the reverted `stack.plug_for`).

### Acceptance

- `DIRECT.FILL.HOLE` fills a through hole to the plain box volume (a new
  `corpus/direct/fill` case, golden = `l*w*h`).
- FC4 `[9]` still passes (boss removed, valid solid).
- `PREP.DEFEATURE.HOLE` regression stays green.

---

## ISSUE-2 — the live-GUI checks were never executed, and both fail against the built application

**Status:** **closed 2026-07-19** · **Severity:** high · **Area:**
`Gui/panel.py`, `Gui/commands.py`, `Gui/viewprovider.py`, `InitGui.py`,
`Distribution/branding.xml` ·
**Found:** 2026-07-19, first successful run of `Distribution/gui_evidence.py`

> **Resolution.** All six findings were product gaps, not stale checks; none of
> the checks were weakened. `gui_workflows_check.py` now reports **16 pass / 0
> fail** and `fc1_gui_landing_check.py` **11 pass / 0 fail** through
> `Distribution/gui_evidence.py`. See "Resolution" at the end of this entry for
> the decision taken on each row.

### Symptom

`Test/gui_workflows_check.py` and `Test/fc1_gui_landing_check.py` had never run
in a real Qt session. Under `FoamCADCmd` the first reported exactly two
failures — `a real GUI session is active` and `the FoamCAD main window is
available` — which are properties of the *runner*, not of the product, and the
second was skipped entirely. Neither state told anyone whether the GUI
deliverables they assert actually work.

They now run (see "How to run" below). They do not pass:

`gui_workflows_check.py` — 6 pass / 6 fail:

| failing check | what it means |
|---|---|
| `all 59 curated commands are registered` | `Gui/commands.COMMANDS` and `FoamGui.listCommands()` disagree |
| `Feature Browser opens without exception` | `Gui.panel` has no `show_feature_browser_panel` |
| `creation panel opens without exception` | `Gui.panel` has no `show_creation_panel` |
| `Section view opens without exception` | `Gui.panel` has no `show_section_panel` |
| `a direct-edit Coin dragger binds to a face` | `ViewProviderDirectEdit.setEdit` returned false |
| `the dragger owns a Coin interaction node` | consequence of the above |

`fc1_gui_landing_check.py` — 3 pass / 3 fail: six FoamCAD workspaces register,
but under the names `FoamCADModelWorkbench`, `FoamCADPrepareWorkbench`, … while
branding and the check expect `FoamCADModel`. `AutoloadModule` is observed as
`PartDesignWorkbench`, so the application does not land in its curated
workspace — which is FC1 exit criterion 2.

### Root cause

Three independent gaps, all of which were invisible because no check could
reach a live GUI:

1. `Gui/panel.py` exposes only `show_named_regions_panel`. The three panels the
   FC2/FC3/FC4 check asserts (`show_feature_browser_panel`,
   `show_creation_panel`, `show_section_panel`) and their dock object names
   (`FoamCADFeatureBrowser`, `FoamCADCreationPanel`, `FoamCADSectionEdit`)
   appear nowhere in the tree except in the check itself.
2. The workbench identifiers registered at runtime carry a `Workbench` suffix
   that the branding declaration and the landing check do not.
3. `Gui/autosave.py`, `Gui/recovery_dialog.py` and `Gui/evidence_bootstrap.py`
   were absent from `FoamCAD_Gui_SRCS` in `CMakeLists.txt`, so they existed in
   the source tree and in no install. **Fixed 2026-07-19** — added to the Gui
   source list; the three autosave checks now pass in a live session, which is
   the first evidence that FC11's recovery timer works at all.

### How to run

    python Distribution/gui_evidence.py --script Test/gui_workflows_check.py
    python Distribution/gui_evidence.py --script Test/fc1_gui_landing_check.py

Both are listed in `run_checks.GUI_ONLY`, so the headless runner reports them
as skipped-by-design with that reason attached rather than as failures.

### Resolution (2026-07-19)

Every row resolved as **product gap**. The checks asserted deliverables the
roadmap names and the product had not built; none was a check that outlived its
plan, and none was relaxed.

| finding | decision | fix |
|---|---|---|
| `show_feature_browser_panel` missing | product gap — FC3 "parametric feature browser" | Panel added to `Gui/panel.py`. The *query* half already existed (`foamcad/cad/browser.py`, `Facade.feature_tree()`); only the Qt rendering was missing, as `Gui/commands.FeatureBrowser` itself noted. |
| `show_creation_panel` missing | product gap — FC3 "simplified creation task panels" + "exact entry" | Panel added. Collects exact dimensions, units and placement, then calls the same `CAD.PRIMITIVE.CREATE` through `commands.invoke`. No unit arithmetic in the GUI. |
| `show_section_panel` missing | product gap — FC4 "section editing", **partially** | Section *view* (Coin `SoClipPlane`) added. Section *editing* is `DIRECT.SECTION_EDIT`, which the capability matrix records as `post_v1` / `facade=not_committed`; the panel discloses that in the UI rather than offering it (3.10). |
| 59 curated commands not registered | product gap | `register()` ran only from a workbench's `Initialize`, i.e. only once a user activated a FoamCAD workspace. Until then no `FoamCAD_*` command existed for macros, `Tools > Customize`, or a session that landed elsewhere. `InitGui.py` now registers at startup. |
| `setEdit` returns false | product gap — FC4 "interactive handles and exact dimensions" | Never wired, not a regression: `fc4_direct_edit_check.py` said so in its own report text. A Coin `SoTranslate1Dragger` is now built along the target face normal; it feeds `drag_delta`/`apply_drag` and computes nothing itself, so FC4 exit criterion 3 stays structural. |
| workbench names carry a `Workbench` suffix | product gap | `foamcad/capability/modes.py :: DEFAULT_WORKSPACES` is the authority for these strings, and `branding.xml` and `fc1_distribution_check.py` already agreed with it. `InitGui.py` was the sole outlier, so the **classes** were renamed rather than the branding. |

On `AutoloadModule = PartDesignWorkbench`: this is a *persisted user
preference*, not a product defect, and it is still observed on the development
machine from a pre-branding run. `StartupPostProcess::activateWorkbench`
honours it whenever it names a workbench that exists, and overriding a user's
chosen startup workspace would be a defect rather than a fix. What was broken
is the fallback FoamCAD uses for every fresh profile: it substitutes
`Config["StartWorkbench"]`, which named `FoamCADModel` while no such workbench
was registered, so the application landed in **no** workspace. The landing check
now asserts that branding's start workbench resolves, which is the mechanism
FC1 exit criterion 2 actually depends on.

### Acceptance

- [x] `gui_workflows_check.py` — 16 pass / 0 fail via `Distribution/gui_evidence.py`.
- [x] `fc1_gui_landing_check.py` — 11 pass / 0 fail (sections [5] and [6] were
      previously unreachable: the check returned early when `activateWorkbench`
      raised, so three of its assertions had never executed at all).
- [x] 2319 unit tests pass; `run_checks.py --no-units` 35/35, 2 skipped by design.

## ISSUE-3: WITHDRAWN - fc4_direct_edit_check was never aborting

**Status:** withdrawn 2026-07-19, the same day it was filed. It was not a
product defect. It was a false positive in the abort detection that had just
been added to `run_checks.py`, and the correction is recorded here rather than
deleted because a withdrawn issue is evidence about the tooling.

The new detection treated **any** `Traceback (most recent call last)` in a
check's output as a swallowed abort. FoamCAD prints a traceback for every
recompute error it *catches and handles*, so a check that deliberately
exercises a refusal path produces them on purpose.

`fc4_direct_edit_check` produces exactly two, both intentional:

* section [8] pulls a cylindrical face with `DIRECT.PULL.PLANAR` to prove a
  failed edit leaves the previous revision intact; and
* section [7] breaks a relink upstream to prove the edit "fails loudly".

Both are handled, both are asserted, and the check runs through section [10]
and reports ALL CHECKS PASSED with 45 assertions and no `[FAIL]`. There was
never an `Exception while processing file` marker in its output -- which is
foamcadcmd's actual signal that an exception escaped the script.

**The fix** was to narrow the detection to that marker alone. The original
concern remains real and remains addressed: `cad_corpus_check` *was* aborting
and being graded PASS, and that is what the detection exists to catch.

**The lesson worth keeping:** a detector for silent failure must itself be
specific, or it manufactures failures that look like product defects. This one
briefly did.


## ISSUE-4: FIXED — a staging file raced the supervisor's output scan

**Status:** fixed 2026-08-11. The staging race was fixed 2026-07-19; the
double-execution mechanism is now reproduced, explained, and prevented.

Three consecutive runs during a period when six agents and two builds were
running gave **0 pass / 0 fail**, **85 pass / 4 fail**, and **78 pass /
0 fail**. On a quiet machine it is stable at 78/0, and the full runner reports
35/35.

The check drives real nested `FoamCADCmd` processes, Windows Job Objects,
`O_EXCL` leases and file-backed cancellation, so it has genuine timing
surface: a lease clock, a process-start race, and a polled progress channel
are all things that behave differently when the CPU is saturated.

**Why this matters more than a flaky test usually does.** RC3 requires a
release-duration soak and a corpus repeated three times. Evidence gathered
from a check that reports a different result under load is not evidence a gate
can rest on, and a 0/0 run is the worst case: it emits no markers, so it looks
like a check that ran and found nothing wrong.

### Resolution (2026-07-19)

**The 0/0 runs were the markers being LOST, not the check doing nothing.**
`check()` printed without flushing, so a process killed part-way on a loaded
machine took every buffered marker with it — and a check that emits no
markers reads, to the runner, as one that ran and found nothing wrong. It now
flushes per assertion, which turns that into an honest partial count.

**The reasoning that closed this was wrong, and is retracted.** It ran: `check()`
is the only thing that emits a `[PASS]`, there are 78 call sites, none in a
loop, a passing run reports exactly 78 — therefore 78 is the maximum and the
85/4 run could not have been this check.

The bound was inferred; it should have been measured. On 2026-07-19 a full-suite
run reported **100 pass / 4 fail** from a byte-identical file — 104 markers,
where the static argument said 78 was the ceiling. `git diff` on the check was
empty and `grep -c` still counted 78 call sites. **The count is observed, so the
bound is not.** An argument from call sites cannot cap the markers in a stream
that a check's own descendants also write to.

It did not reproduce: the next full run gave 78/0, as did five consecutive runs
under a live release soak, and standalone runs give exactly 78 markers every
time. The mechanism remains **unknown**. What is ruled out: the file changing
(it did not), `check()` looping (it does not), and the supervisor leaking worker
output into the parent's stream (it pipes both `stdout` and `stderr` into
bounded captures rather than inheriting).

**Do not close this again on an argument. Close it on a reproduction.**

### Root cause found (2026-07-19), from the persisted anomaly log

The durable log paid for itself on its first recurrence. The captured stream
holds **two banner lines with the same pid**, sections [1]–[5] twice, [6]–[11]
once, and a single self-accounting line reading 78/0/0.

So `main()` ran **twice in one process with fresh module state**. The runner
counted every marker in the stream (104); the surviving run counted only its
own (78). Both numbers were right about different things, which is why no
amount of reasoning about call sites could reconcile them — and why the
earlier argument from the static count was wrong to begin with.

**The first attempt failed for a real reason**, printed one line above its
failures:

```
[INFO] worker completed in 0.5s, state=failed,
       detail="undeclared outputs: ['.progress.json.tmp']"
```

`worker_entry._report_progress` writes `.progress.json.tmp` and then
`os.replace`s it onto `progress.json` — the correct way to publish a file
atomically. `WorkerSupervisor` walks the workspace to check that nothing
undeclared was produced, and that walk can happen **between the write and the
rename**. Progress is reported repeatedly, so every report reopens the window;
under load it eventually lands, and a worker that had done nothing wrong was
failed.

The skip list already named `PROGRESS_FILE`, and the comment beside it already
called the progress channel "workspace furniture". It described the settled
name and not the one the write passes through. Staging files are now skipped on
the writer's own convention (leading dot, `.tmp` suffix), which also covers
`.worker-report.json.tmp` — that stages the same way into a path that IS
declared, and races identically.

Six consecutive runs report 78/0.

**At this point it was still unexplained, and deliberately not claimed:** why
`main()` ran twice in one process. With the race fixed the first attempt should
no longer fail, so the double run could simply stop being visible rather than
stop happening. The runner's discrepancy detector and anomaly log remained to
capture the evidence resolved below.

### First captured reproduction (2026-07-19)

The retained-output change below paid for itself on its first full run. The
anomaly recurred as **100 pass / 4 fail with rc=0**, and for the first time the
failing assertions are known:

```
  [FAIL] the contained worker succeeded
  [FAIL] and its result was published
  [FAIL] the durable record shows the job finished at 100%
  [FAIL] the head advanced to the child revision
```

These are real assertions from this check (lines 388 and 459 among them), in
the worker containment and publication path -- not stray text, and not another
check's output. They sit in `main()`'s ordinary body, so `check(False, ...)`
must have appended to `_failures`, and `main()` returns `1 if _failures else 0`.

**Yet rc was 0.** Those two facts cannot both be true of a single execution of
`main()`, which was the substance of what remained unexplained at that point:
something was running assertions whose failures did not reach the return value.

Ruled out on evidence rather than argument: it is not another check (the runner
gives each its own pipe and runs them sequentially), and it is not the
supervisor leaking worker output (it pipes both streams into bounded captures
rather than inheriting them).

The next step is to instrument `main()` to report `len(_failures)` beside its
return value, so the disagreement is observed at its source instead of inferred
from the runner. **Note the direction of the risk**: this run failed loudly only
because the surplus markers happened to be failures. The same mechanism
producing surplus `[PASS]` markers would inflate a check that really failed.

**One real inconsistency was found while looking.** Two places printed a bare
`[FAIL]` marker outside `check()`: the no-binary bail-out, and the
per-candidate detail line inside the path-escape loop — the latter for a
failure the following `check()` already records. The release runner counts
markers, so those lines made it report more failures than the check itself had
recorded. Both now use a `DETAIL` prefix outside the marker grammar.
`rg5_parity_check` had the same defect in its divergence detail and is fixed
with it.

**No timeout was raised.** Under §15.7 a worker that cannot start within its
budget on a busy machine is a finding, not a test-tuning problem, and no
assertion was found to need that treatment.

**The runner now refuses to grade a run whose two accounts disagree.** A check
returns non-zero exactly when it recorded a failure, so `rc == 0` alongside
`[FAIL]` markers means the markers and the check's own verdict are describing
different things. `run_checks` detects that, reports it as an evidence-integrity
warning distinct from an assertion failure, and fails the check — because a run
that contradicts itself cannot support a release claim in either direction. The
dangerous half is the quiet one: surplus `[PASS]` markers inflating a check that
really failed.

It also **keeps 400 lines of output instead of 8** whenever a check fails,
aborts, or disagrees with itself. The 104-marker run was overwritten before it
could be read, and the investigation had to wait for a recurrence that has not
come. An anomaly that discards its own evidence guarantees the next
investigation starts from nothing.

**One process lesson.** An earlier version of this resolution was written and
committed, then silently lost: a concurrent agent had been handed this file,
edited its own older copy, and that copy was committed over the top. Two
writers, no merge. The same hazard §3.12 describes for geometry applies to
the documents that record it.

### Final root cause and resolution (2026-08-11)

The retained anomaly was sufficient once compared with FoamCAD's command-line
loader. A `.py` argument first takes `Application::processFiles`' module path:
`loadModule(fileNamePure)`. If that module execution raises a Python exception,
FoamCAD deliberately retries the same file with `runFile(..., __main__)`.

That is the observed sequence. The first `worker_process_check` execution hit
the since-fixed `.progress.json.tmp` scan race, recorded four failures, then
dereferenced the missing publication and raised before reaching its own final
verdict. FoamCAD retried the entire file under `__main__` in the same PID; the
second execution passed and supplied rc 0. The two banners, two temporary
roots, first-run failures, and second-run self-accounting in the retained log
are therefore one coherent execution trace, not unexplained surplus output.

An isolated script now reproduces the loader behaviour exactly: its module
execution raises before a verdict, FoamCAD reruns it as `__main__` in the same
PID, and the successful retry returns 0. This also proves the dangerous quiet
case: if the first exception occurs before a `[FAIL]` marker, marker/return-code
discrepancy detection alone cannot see it.

`Distribution/run_checks.py` no longer passes check `.py` files directly to
FoamCAD. It creates a short `.FCMacro` wrapper, supplies the target through an
environment variable, and executes it once with
`runpy.run_path`, preserving FoamCAD's module-stem `__name__` and target import
directory. `.FCMacro` uses FoamCAD's direct `runFile` branch and has no
import-then-retry fallback. Uncaught exceptions still emit the runner's abort
marker and fail closed, but the target cannot run twice. A real FoamCADCmd
regression raises before its verdict, asserts that a durable counter is exactly
one, and requires the run to fail as an abort. The older marker/return
discrepancy check remains as independent defence.

## ISSUE-5: FIXED — PREP.ORIENT_FIX refused its own documented case

**Status:** **fixed 2026-07-19** · **Severity:** high · **Area:**
`foamcad/prep/handlers.py::_volume_change` · **Found:** 2026-07-19, while
reconciling corpus schema drift

### Symptom

`PREP.ORIENT_FIX` refused both of its authored cases, reporting that it "would
move geometry by 20.4896 mm" against its own 0 mm structural-only budget — for
an operation that reverses face orientation and moves nothing at all.

### Cause

Ours, introduced two tranches earlier with the volume guard. **OCCT reports a
SIGNED volume.** A solid whose faces point inward measures negative, so a box
of 4301 mm3 built inside-out reports -4301. `ORIENT_FIX` corrects the
orientation, the reading flips to +4301, and differencing the signed values
called that a material change of 8602 mm3 — twice the part — whose cube root
is 20.4896 mm. The cylinder case matched to four decimals the same way.

The guard was added for a real reason: `_deviation` is blind to a filled void,
where material moves but no vertex does. An orientation flip is its exact
mirror — the sign moves and the material does not — and the guard could not
tell them apart. Comparing `|Volume|` answers both, because §3.8 is about
material present.

### Lesson

A guard added to catch one blind spot introduced another, in the same measure,
pointing the opposite way. The reproduction came from a corpus case that had
been authored but left uncertified because the operation refused it — and the
right call at the time was exactly that: leave it failing and named rather than
loosen the golden until the refusal looked like a pass. Had the golden been
loosened, this defect would have been certified.

---

## ISSUE-6: FIXED — the RG5 parity comparison could never have passed

**Status:** **fixed 2026-07-19** · **Severity:** high · **Area:**
`Test/rg5_parity_check.py::compare` · **Found:** 2026-07-19, on the first
paired GUI/headless comparison ever run

### Symptom

The first run in which both parity records existed reported a semantic-digest
divergence between the GUI and headless environments. There was none: the two
digests were byte-identical on disk.

### Cause

Only one side had been through a file. `theirs` was loaded from JSON; `mine`
was the live object the session had just built. The digest is a sorted
collection of **tuples**, and JSON has no tuple, so the loaded side came back
as lists and the equality was false however perfectly the two environments
agreed.

**The assertion could therefore never have passed.** RG5's central claim —
contract equivalence between GUI and headless — was unfalsifiable in the
direction that mattered: always divergent, so the gate was not closable on any
evidence whatsoever.

### Lesson

This is ISSUE-3 pointed the other way. There, a detector reported a product
defect that was the detector's own; here, a comparison reported a divergence
that was the serialiser's. Both were found only because someone asked what the
check was actually comparing rather than accepting its verdict.

Both sides are now round-tripped through JSON, which asks the question actually
being asked: not whether two Python objects compare equal, but whether the two
environments would **publish** the same semantics. `artifact_kinds` is
normalised the same way even though it is a list on both sides today — the
moment anything builds it as a tuple, all 190 commands would read as divergent,
and a spurious mass-divergence report is precisely what cost this programme a
review cycle once before.

## ISSUE-7: FIXED — a release soak could not tell its own build had changed

**Status:** **fixed 2026-07-19** · **Severity:** high · **Area:**
`Distribution/release_soak.py` · **Found:** 2026-07-19, on inspecting a soak run
that looked healthy

### Symptom

`release-soak-run1` reported **4735 consecutive clean cycles, zero failures**.
Every cycle passed, the checkpoint was well-formed and resumable, and the run
was worthless as evidence: `foamcad/prep/handlers.py` and
`foamcad/semantic/rules.py` were rebuilt underneath it 48 and 80 minutes in,
while it ran. Cycles before and after those points exercised different code.

Nothing noticed. There was no mechanism that could have.

### Cause

The soak recorded a `policy_sha256` — the identity of the *test* — but nothing
identifying the *subject*. A soak's entire claim is "this build ran N cycles
without failing", and the claim is void if the build changed while it ran.

Watching the binary would not have helped, and this is the part worth
remembering: FoamCAD's operations are Python that `cmake --build` copies into
the build tree, so `FoamCADCmd.exe` can sit untouched for days while the code
it loads is replaced wholesale. The executable's timestamp was genuinely
unchanged throughout.

### Fix

`system_under_test_digest()` hashes the contents of every file that *is* the
system under test — `foamcad/**/*.py`, `Host/*.py`, and the probe — and the
soak re-reads it **per cycle** rather than once at the start, so a change is
attributed to the cycle where it happened instead of voiding the whole run by
implication. `sut_sha256` and `sut_changed_at` are recorded in both the
checkpoint and the result, and a change is a **blocking failure**, not a
warning: a run whose subject changed has not measured one build N times, it has
measured several builds a few times each, and no number of clean cycles
rescues that. `--resume` is covered too — resuming across a rebuild would
splice two builds into one record.

Content-addressed rather than mtime-based, so a rebuild that reproduces
identical bytes is correctly not a change.

Verified by injecting a modification mid-run: the run fails with
`sut_changed_at: [5]` and names the cycle. An unmodified run of the same
policy passes, so the guard is not merely refusing everything.

### Lesson

This one passed everything. It had no failing assertion, no traceback and no
red marker anywhere — it was 4735 green cycles that meant nothing, which is
the same shape as ISSUE-4's 0/0 and §3.10's central worry: the danger is not
evidence that looks bad, it is absence that looks like evidence. Every long
run should be asked what it can prove about *what* it measured, not only about
what happened.

## ISSUE-8: PARTLY FIXED — `review_required` promised a queue that does not exist

**Status:** **disclosure corrected 2026-07-19; the design question is open and
belongs to the gate owner** · **Severity:** high · **Area:**
`foamcad/capability/registry.py::is_permitted`, `foamcad/facade/dispatch.py` ·
**Found:** 2026-07-19, while certifying `DOC.IMPORT.OBJ`

### Symptom

`is_permitted` told an automation actor:

> `<operation>` is review_required: it may run, but the result enters the
> review queue before publication

It does not. `dispatch` decides `REQUIRES_REVIEW` from
`capability.requires_human_review`, which covers `human_review_required` and
`not_certified` **only**. For a row marked `review_required` the result
**commits**, and nothing is queued.

**This affects 41 of the 118 V1 rows** — a third of the release — including
`CAD.SKETCH.CREATE` and `CAD.SWEEP`, not some corner.

### Why it matters more than a wording slip

It is §3.10 aimed at the actor least able to catch it. A human might notice an
empty review queue; an agent cannot. The disclosure is the *only* thing an
automation author has to reason about safety with, and it described a
safeguard that was not there.

### What was actually true

The promise was mis-stated rather than empty. §12.16 does gate publication: a
region left `pending_review` or `invalidated` raises
`SEMANTIC.UNRESOLVED_REVIEW` at `Severity.BLOCKING`, and publication stops. So
an operation that leaves semantics unresolved **is** caught at the publication
boundary. An operation that touches no semantics — which most of these 41 are
— is caught nowhere.

### Fix applied

The disclosure now states what happens: the actor may run it, the result is not
certified automation-safe, **it commits and does not enter a review queue by
itself**, and any semantic region it leaves unresolved blocks publication under
§12.16. Nothing else in the tree asserted the old wording, so no check was
relying on the false claim — which is its own small finding: the promise was
never tested.

### The open question, deliberately not decided here

There are two readings, and only one is a documentation fix:

1. **The disclosure was wrong** — `review_required` means "not certified
   automation-safe", the publication-time semantic gate is the real control,
   and the text simply overstated it. This is what has been applied.
2. **The dispatcher is wrong** — `review_required` was intended to route results
   through `REQUIRES_REVIEW`, and that was never wired.

Reading 2 would change the lifecycle result of 41 V1 rows from `COMMITTED` to
`REQUIRES_REVIEW`, invalidating a large body of corpus evidence that asserts
`COMMITTED` today. That is a contract change under §3.14, not a defect fix, and
it is not an implementer's to make — the same reasoning as ADR-004. The
disclosure has been made truthful in the meantime, because a wrong promise
should not stand while the question is decided.

## ISSUE-9: FIXED — the creation and section panels reported every refusal as success

**Status:** **fixed 2026-07-19** · **Severity:** high · **Area:**
`Gui/panel.py` · **Found:** 2026-07-19, while building the PARAM GUI family

### Symptom

`_create_primitive` and `_cut_section` both branched on

```python
if getattr(result, "ok", None) is False:
```

`CommandResult` has no `ok` attribute — it carries `status` and `message`. The
test was therefore always `None is False`, the failure branch was unreachable,
and a refused primitive creation or a refused section cut was reported to the
user as success. `getattr(result, "error", "")` was equally absent, so even had
the branch fired it would have had nothing to say.

The comment sitting beside it read: *"the panel repeats it where the user is
looking, and says which way it went rather than clearing itself and implying
success."* That is exactly what it then failed to do. The intent was right and
the code never ran.

### Why this one matters

It is §3.8 at the surface where it is least recoverable. Everywhere else in
this programme a silent failure is caught by a check; here the user is told
their model changed the way they asked, and finds out otherwise later, or
never. A wrong answer in a log is a defect; a wrong answer in the window the
operator is looking at is a wrong belief.

### Fix

The outcome is now derived from the state the Facade actually returns, through
two named helpers. `succeeded` alone would have been the wrong predicate, and
this is the part worth keeping: it is `status is COMMITTED`, so it is False for
a **successful** `human_review_required` operation. `DIRECT.SECTION_EDIT` is
exactly that — a section cut that worked perfectly lands in
`REQUIRES_REVIEW`, and calling that a refusal would have replaced a false pass
with a false failure, teaching users to ignore the message either way.

So three outcomes are distinguished rather than two:

| state | shown |
|---|---|
| `COMMITTED` | `created Box (mm)` |
| `REQUIRES_REVIEW` | `created Box (mm) - awaiting review before publication` |
| `ROLLED_BACK` / `FAILED` | `refused (ROLLED_BACK): tolerance exceeded` |

The middle row is not decoration: §12.16 blocks publication until the review
queue is resolved, and saying so at the moment of the edit is cheaper than
discovering it at the publication boundary.

### Lesson

`getattr(obj, "name", default)` silently tolerates a name that does not exist,
which is the whole point of it and also the hazard: it converts a typo into a
permanently-false condition rather than an `AttributeError` anyone would have
noticed. Both call sites had been reviewed and neither reader checked the
attribute against the dataclass.

## ISSUE-10: FIXED — CAD.SKETCH.CONSTRAIN's rectangle was not fully constrained

**Status:** **fixed 2026-07-19** · **Severity:** medium · **Area:**
`foamcad/cad/handlers.py::_sketch_rectangle` · **Found:** 2026-07-19, while
building the DOC GUI family

### Symptom

The helper's docstring opens *"Add a closed, fully-constrained rectangle"* and
explains that this is deliberate, because §6.2 requires constraint status to be
meaningful and *"an under-constrained profile silently changes shape when a
later parameter moves"*.

The rectangle was not fully constrained. Four line segments carry 16 degrees of
freedom; the four coincidences removed 8 and the horizontal/vertical pair
removed 4, leaving **4**: width, height, and position. `FullyConstrained` was
`False` and the handler's own warning fired on every call.

### Fix

Two dimensions and one symmetry remove the remaining four:
`DistanceX` on the bottom edge, `DistanceY` on the right edge, and `Symmetric`
between opposite corners about the origin.

Symmetry rather than anchoring a corner, deliberately: the corners are built
symmetrically about the origin, so anchoring one would silently relocate the
profile, and this helper's callers position the **sketch**, not the profile
inside it.

Measured before and after rather than argued: HEAD emitted 8 constraints,
leaving 4 degrees of freedom; the fix emits 11, and a live probe reports
`FullyConstrained: True`, 0 remaining DoF, dimensions exactly as requested,
centred on the origin, and **no warning**.

### Lesson

The handler already warned about this, correctly, on every single call. The
warning was true, visible, and had simply never been read — so a docstring
asserting the opposite sat above it unchallenged. A warning nobody reads is
worth about as much as the check that never runs; this one was found only
because a GUI family was written against the operation and its evidence run
failed.

## ISSUE-11: FIXED — PREP's free-edge diagnostic counted a seam as a free edge

**Status:** **fixed 2026-07-19** · **Severity:** medium · **Area:**
`foamcad/prep/diagnose.py::_free_edges` (and the corpus's own copy,
`Test/prep_corpus_check.py::_free_edge_count`) · **Found:** 2026-07-19, while
extending `DIRECT.SELECT.RULE`'s face extraction to answer §12.8's
opening/free-edge predicates

### Symptom

§9.1 lists free edges as a defect to detect, and `PREP.ANALYZE` raises a
finding on any non-zero count. It reports one for closed solids.

Measured on a runtime, with the shipped helper:

| shape | `_free_edges` | truth |
| --- | --- | --- |
| 90x50x12 plate, three through bores | 3 | 0 |
| `Part.makeCylinder(5, 20)` | 1 | 0 |
| `Part.makeSphere(5)` | 3 | 0 |
| `Part.makeTorus(10, 3)` | 2 | 0 |
| box minus its +Z face (a genuine open shell) | 4 | 4 |

### Root cause

The tally is over `face.Edges`, one increment per face that lists the edge. A
periodic face — every cylinder, cone, sphere and torus — carries a *seam* edge
belonging to that one face, so it tallies once and reads as free. A sphere's
poles are zero-length degenerate edges, likewise used once.

### Path forward

The corrected test is written and certified in
`foamcad/direct/handlers.free_edge_hashes`: count uses over
`wire.OrderedEdges`, which lists a seam twice (once per direction, which is
what a seam topologically *is*), and skip edges whose `Degenerated` property is
set. That version returns 0 for every closed primitive above and 4 for the open
shell, and is unit-tested in `Test/test_direct.py::TestFreeEdgeDetection`.

Applying it to `diagnose._free_edges` needs the `corpus/prep` goldens whose
free-edge counts change to be re-derived, and the repair handler's
before/after counts (`foamcad/prep/handlers.py`) re-checked. Not done here
because PREP is outside this change's surface; the selection path does not
route through it.

### Lesson

The corpus for this defect existed and passed: `prep_corpus_check` verifies its
own dirty fixtures' free-edge counts before certifying the diagnosis against
them — but it verifies them with *a copy of the same helper*, so a shared error
cancels itself out on both sides of the comparison. An independent check has to
be independent of the thing it is checking, not merely written in a different
file. What actually caught it was running the new extraction on a *closed*
solid, where construction arithmetic says the answer must be zero and any other
number is a bug with nowhere to hide.


### Resolution (2026-07-19)

Both halves landed together, because fixing either alone would have left the
corpus judged by a method that shares the defect.

**The diagnostic** now counts edge uses over `wire.OrderedEdges` rather than
`face.Edges`. A seam is traversed twice by its face's wire, once per direction,
which is what a seam topologically is; degenerate edges are skipped, since a
sphere's poles are zero-length and bound nothing. Measured before and after on
five closed solids: cylinder 1—0, sphere 3—0, torus 2—0, three-bore plate
3—0, plain box 0—0. `Test/free_edge_seam_check.py` guards all five.

**The verifier** now asks the kernel a different QUESTION instead of
recomputing the same answer: how many faces claim this edge as an ancestor,
which is a topology query rather than an enumeration. So the corpus is judged
by two methods that CAN disagree, and they do not: `prep_corpus_check` 394/0
with no golden re-derived, which also settles that the fixtures were always
right and only the counting was wrong.

### Lesson

The check's docstring asserted its own independence — *"deliberately not
`diagnose._free_edges`"* — and it was independent by provenance and identical by
method. A verifier that reimplements the implementation's algorithm cannot
detect that algorithm's error; it can only detect a typo.

This is a golden read from the implementation, one level up, and it is harder
to see precisely because the file says the opposite. Worth checking the other
`Test/*` helpers that claim independence for the same shape: the question to ask
is not "does it import the module" but "could it return a different answer".


## ISSUE-12: FIXED — an unknown job's empty event stream verified as genuine

**Status:** fixed 2026-08-11 · **Area:** `Host/operator.py`

`Host.operator events no-such-job` returned exit 0 with `verified: true` because
an absent log and a valid empty log both reduced to the same empty sequence.
Automation could therefore treat a job that never existed as successfully
audited. The command now resolves the durable job record before verifying its
event chain; absence is a usage error, while a real job may still have a valid
empty chain. `TestOperatorCli` guards the distinction.


## ISSUE-13: FIXED — copied builds silently omitted production closure assets

**Status:** fixed 2026-08-11 · **Area:** `CMakeLists.txt`

The source tree passed while a fresh `FoamCAD` copied build omitted the current
release runner, 42 release CLIs, policies and schemas, runbooks, test helpers,
the revision migration module, and the known-issues disclosure. The stale copied
runner then launched a display-only check under `FoamCADCmd` and manufactured a
GUI failure. The CMake inventory now includes every product-owned Python module,
release resource, schema, runbook, test, and required distribution source.
`CMakeInventoryTests` compares the manifest in both directions so a new file
cannot disappear from a fresh build unnoticed.


## ISSUE-14: FIXED — combined GUI evidence depended on an active-pointer race

**Status:** fixed 2026-08-11 · **Area:** `Test/gui_workflows_check.py`

When the landing and workflow scripts ran in one unattended Qt session, the GUI
document already existed but `FoamGui.activeDocument()` could lag one event
behind, producing one false failure in an otherwise complete 57-pass run. The
check now resolves the GUI document by its stable document name. The paired live
session passes 11/11 landing assertions and 58/58 workflow assertions.


## ISSUE-15: FIXED — corpus isolation stopped at the nested repository boundary

**Status:** fixed 2026-08-11 · **Area:** `Distribution/corpus_campaign.py`,
`Distribution/run_checks.py`

The first clean three-pass campaign produced identical 41-check observations
and clean provenance, but all unit repetitions failed. Its isolated `TEMP` sat
beside `foamcad-src` while still inside the outer `FoamCAD` Git repository, so
two provenance tests found the outer commit where an unrelated temporary
directory must report `unknown`. Temporary campaign files now live outside
every enclosing Git repository, with a nested-repository regression. The runner
also preserves and prints the last 400 unittest lines on failure; previously it
kept only `Ran N tests`, forcing another full run to learn what already failed.


## ISSUE-16: FIXED — cancellation could race the leased-to-running transition

**Status:** fixed 2026-08-11 · **Area:** `Host/jobstore.py`,
`Host/jobmanager.py`

The second clean three-pass campaign completed two repetitions but one unit
suite caught `cancelling -> running`: an operator cancellation landed after the
manager checked the durable marker and before it transitioned the lease. The
job then raised `JobStoreError` instead of returning a cancelled outcome. The
store now makes the cancellation decision and `leased -> running` transition
under one in-process lock, and re-reads a cancellation that wins from another
store/process. The adjacent case where cancellation races a worker protocol
error is also a legal terminal transition. Deterministic same-store and
cross-store regressions cover both windows; the formerly intermittent
process-backed test then passed 20 consecutive runs.


## ISSUE-17: FIXED — scope evidence schema forbade required claim identity

**Status:** fixed 2026-08-11 · **Area:**
`Resources/schemas/scope-catalog.schema.json`

Instantiating the production closure campaign exposed that a real
`foamcad.scope-catalog` could never pass its shipped Draft 2020-12 schema. Each
claim was required to contain `capability_id`, `public_name`, and `limit_text`,
but the closed object schema did not define those properties, so
`additionalProperties: false` rejected all three. A complete 141-row matrix
catalog produced 141 identity failures (plus in-memory tuple diagnostics before
its JSON boundary).

The schema now defines and bounds every required claim field. One regression
builds the truthful catalog from the shipped capability-assurance matrix,
crosses a real JSON serialization boundary, and validates all 141 claims. A
second audits all 95 registered schemas recursively and rejects any closed
object whose `required` names are absent from `properties`.

The in-progress `b157bebecab7` duration soak was stopped and retained at
788/788 passing cycles rather than promoted: once this source defect was known,
continuing eight hours for a candidate that could not complete
`baseline-matrix` would have manufactured irrelevant confidence. Clean corpus
and soak qualification restart from the corrected commit.


## ISSUE-18: FIXED — valid scope catalogs were rejected by their evidence contract

**Status:** fixed 2026-08-11 · **Area:**
`foamcad/release/evidence_contract_policy.py`

The first corrected `baseline-matrix` submission crossed the complete evidence
acceptance path and exposed a second contradiction. The scope schema requires a
`failures` array; the evaluator therefore derives `pass` when that array is
empty. The compiled contract nevertheless allowed only the synthetic
`unknown` decision used for envelopes with no decision signal, so every valid
scope catalog failed with `decision-rejected` before its semantic rules ran.

Scope catalogs now accept the evaluator's derived `pass` decision. A regression
constructs 127 schema-valid certified claims, validates the closed-object
schema, evaluates the artifact with the production compiled contract, and
requires a passing result. The superseded `c9b4739260fb` campaign is retained
as diagnostic evidence; closure qualification restarts at the corrected
revision rather than rewriting an in-flight candidate.


## ISSUE-19: FIXED — release runtime omitted the mandatory schema validator

**Status:** fixed 2026-08-11 · **Area:** `pixi.toml`, `pixi.lock`

The copied runner passed all 41 FoamCADCmd checks but its isolated Python
environment failed schema-backed evidence tests because `jsonschema` was
available only in the developer's ambient Anaconda installation. The release
registry correctly failed closed with `Draft 2020-12 validator is not
installed`; however, the pinned runtime had no way to satisfy that gate.

`jsonschema` is now an explicit locked Pixi dependency for every supported
platform, so copied and packaged runtimes carry the validator used by evidence
acceptance. Distribution tests reject a manifest or lockfile that drops it.


## ISSUE-20: FIXED — copied release runner selected source-tree tests

**Status:** fixed 2026-08-11 · **Area:** `Distribution/run_checks.py`

The installed runner correctly walked upward to find the source-owned corpus,
but reused that repository root to select `src/Mod/FoamCAD/Test`. Invoking the
copy under `build/<profile>/Mod/FoamCAD` therefore exercised source scripts and
modules, not the copied payload it purported to qualify.

The runner now keeps the two roots distinct: repository discovery supplies the
corpus, build tools, and Git provenance, while the runner's own module tree
supplies checks and units. Its evidence records the selected module root and
whether it is a copied build. A synthetic nested-build regression guards the
separation.


## ISSUE-21: FIXED - release soak evidence could not satisfy its own contract

**Status:** fixed 2026-08-11 · **Area:**
`Resources/schemas/release-soak.schema.json`,
`foamcad/release/evidence_contract_policy.py`

The final-candidate duration run exposed a producer/consumer split that the
unit suite had not crossed. `Distribution/release_soak.py` emits a structured
policy, per-cycle timestamps and resource samples, SUT-change observations,
and summary fields such as `completed_cycles` and `elapsed_s`. The registered
schema instead required an obsolete string policy, `wall_time_s`, and summary
fields named `cycles`, `passed`, `failed`, `duration_s`, and
`release_duration`. The compiled field rules used the same obsolete summary
paths. A genuine release run could therefore execute cleanly for eight hours
and still be rejected before its duration evidence was considered.

The schema now describes the exact serialized runner output, including its
closed policy, cycle, sample, artifact, SUT-change, and summary structures.
The evidence contract now enforces the real runner fields plus release class,
an eight-hour policy and observation, at least 50 recorded passing cycles,
zero allowed or observed failures, deterministic artifacts, no timeouts or
resource-limit violations, and an unchanged SUT. One regression validates a
real short runner result after its JSON boundary; another validates and accepts
a complete synthetic release-class result through the compiled production
contract.

The superseded `129cf3953de9` duration run was stopped and retained at 604/604
passing cycles with zero SUT changes. It is non-qualifying because its frozen
contract could never accept the artifact it was designed to produce. Closure
qualification restarts from the corrected revision rather than rewriting the
in-flight candidate.

---

## ISSUE-22: FIXED — STEP/IGES import keeps the assembly tree (TI-D-005)

**Status:** open 2026-09-27, STEP structure fixed 2026-09-27, residuals fixed
2026-09-28 (headless: `assembly_corpus_check` 122/0,
`Test/test_import_structure.py`), carry-over items fixed 2026-09-28 round 8
(`import_carryover_check` 41/0, was 24 fails; live
`import_carryover_gui_check` 31/0, including a nested IGES file and link
colours) ·
**Severity:** low · **Area:**
`foamcad/prep/handlers.py` (`_insert_structure`, `_read_iges_tree`,
`_step_layers`, `_solidify_iges`, `_import`),
`foamcad/publish/handlers.py` (`write_xcaf`, `_assembly_roots`),
`foamcad/direct/pull_result.py` / `stack.py` (`create`),
`Gui/commands_document.py` (`_ImportCommand`, `apply_structure_colours`,
`apply_file_colours`)

DOC.IMPORT.STEP and DOC.IMPORT.IGES take `structure=True` (Import options ›
"Keep assembly structure", on by default in the GUI; the handler default stays
off so headless/legacy callers get the flat import). The file is read through
`Import.insert` (ImportOCAF2) into a hidden scratch document and rebuilt as
`App::Part` groups carrying the file's placements, named after the products
(exporter placeholders such as "Open CASCADE STEP translator …" become the
file name). A part or sub-assembly the file instances again is created once;
further occurrences are `App::Link`s with their own placement, and their own
colour when the file overrides it. Face colours are stored on the objects as
`FileColours` (document data, so a headless import keeps them), applied by the
GUI (links through `setElementColors`) and written back by DOC.EXPORT.* for
top-level bodies. STEP layers are read from the file text into the report and a
`Layer` property. IGES groups (402) and subfigures (308) become groups where
the file nests them. Pull and direct-edit results go into the source's group.
DOC.EXPORT.STEP/IGES/glTF write the top-level groups (placements and links
kept) when bodies sit in groups, with `FileColours` and region colours of
bodies at any depth (headless too). DOC.EXPORT.STEP writes region names as
AP242 face names (`ADVANCED_FACE('inlet',...)`, also in nested parts), and
DOC.IMPORT.STEP with structure reads them back into `FileFaceNames` and the
report's `face_names`; they stay document data, not regions (small core patch
in `Import/App/AppImportPy.cpp`: `faces=` on export, `faceNames=` on insert).

Round 8 (2026-09-28) closed the carry-over items:

- a flat (structure off) STEP import keeps the AP242 face names
  (`_flat_step_face_data`, matched by geometry);
- per-edge XCAF curve colours are read (`AppImportPy.cpp` `readEdgeColours`,
  insert side only; `faceNames=True` now returns 4-tuples, callers accept 3 or
  4), stored as `FileEdgeColours` and applied by the GUI as `LineColorArray`;
- IGES group and body names are matched to the file's 402/308 entity tree by
  fingerprint, not position (nested FRAME > WING > RIB/SPAR kept);
- a direct edit or Pull join of a feature inside a PartDesign Body becomes a
  `PartDesign::FeaturePython` in the Body after its base (the Tip when the
  base was), one undo step;
- with Merge on, "Keep assembly structure" is disabled in the GUI with a
  tooltip, and the report says `structure_ignored`.

Known limits: edge colours are not read for per-instance (SHUO) overrides or
IGES edges; a file-borne per-instance colour could not be authored as a
fixture (FoamCAD and OCCT write it as a part colour), so only the GUI's
occurrence-colour path is verified; reordering a direct-edit stack inside a
Body is not handled.

---

## ISSUE-23: FIXED — Move face rotate and Move copy limits (TI-A-24)

**Fixed 2026-09-28.** Rotate now builds a column whose side walls follow each
neighbour's own plane, so draft walls stay on their surfaces and overhangs or
bosses on the face survive; several faces rotate together about one axis
through their area-weighted centre (FoamCADCmd probe: box, frustum, boss and
two-face L-step all valid, only the rotated planes change;
`Test/test_pull_result_native.py` RotateFaceTests). Move copy uses
`copyObject` with dependencies, so copies stay parametric. Remaining: a curved
or non-manifold neighbour still extends along the old normal, and copying
with dependencies also duplicates shared inputs (a parameter spreadsheet) at
the document root.

The original description follows.

**Status:** open 2026-09-27 · **Severity:** low · **Area:**
`foamcad/direct/stack.py` (`compute_rotate_face`),
`foamcad/direct/handlers.py` (`_copy_placed`)

Move Face › Rotate (stack kind `rotate_face`) tilts one planar face about an
in-plane axis (X/Y/Z through the face centre, or a picked straight edge) by
less than ±89°. It is built as: extrude the face outward along its *old*
normal, then cut everything in the face's column beyond the new plane. So:

- neighbour faces are extended along the old normal, which is exact only for
  walls square to the face; draft walls are continued straight, not along
  their own surfaces;
- material above the new plane inside the face's column (an overhang or a
  boss standing on the face) is also cut away;
- one face per operation; several faces are refused.

Move Body › Move a copy leaves the original and places `count` copies, each
one further step of the move. An `App::Link` is copied as a link; any other
object is copied as a `Part::Feature` snapshot of its shape, so the copy is
not parametric and does not carry the original's view colour.

Path forward: rotate with `BRepOffsetAPI_DraftAngle`-style face replacement
(extend neighbours along their own surfaces), and copy parametric features
through `copyObject` with dependencies once copies of features are wanted.

## ISSUE-24: FIXED — Pull option limits (TI-A-23)

**Fixed 2026-09-28.** A Direction reference is kept as a `DirectionLink` and
re-derived on recompute; the arrow follows the chosen Direction; Both sides
with Modify moves the opposite face too (10 mm box, d=2: 1400 mm³); draft
combines with the options as `taper` (not with Wall thickness); Ctrl held at
drag start switches Pull to Copy face and ticks Move's copy; a "No merge"
toggle makes a new body. Verified by `Test/test_pull_result_native.py` and
the live `pull_reference_gui_check` (98/0). Ctrl-drag and No merge have unit
coverage only, no live drag.

The original description follows.

**Status:** open 2026-09-27 · **Severity:** low · **Area:**
`foamcad/direct/pull_result.py`, `Gui/commands.py` (`Pull`)

Pull's Both sides, Through all, Wall thickness and Direction options, plus
Result › Copy face, are built as a `PullResult` node, not as a Direct Edit
Stack offset. This has the following consequences:

- A Direction, whether an axis, an edge, a face normal or a datum line, is
  stored as a world vector when the pull is created. It is not re-derived if
  the reference or the component moves later.
- The in-canvas pull arrow still follows the face normal when a Direction is
  set. The distance you type or drag is measured along the chosen direction.
- Canvas Alt-click is already used for selection-depth cycling. Alt-direction
  is instead set by selecting a straight edge together with the face before
  Pull, which fills Direction › Reference, or by typing `Object.EdgeN`,
  `Object.FaceN` or a datum line name.
- Both sides with Result Modify on a solid face gives the same result as a
  one-sided pull. The inward half is already material.
- A draft angle cannot be combined with these options. A drafted pull stays
  `DIRECT.PULL.CONICAL`, and such a combination is refused.
- Copy face (the Ctrl-pull equivalent) makes a sheet copy of the face. Ctrl
  itself is not bound in the canvas.
- No-merge is Result › New body. There is no separate toggle for it.

## ISSUE-25: PARTLY FIXED — Items left open by the 2026-09-27 improvement round

**Area:** cross-cutting · **Found:** 2026-09-28, integration of the
`improvement-audit-20260927` roadmap (evidence:
`Plan/artifacts/improvement-fixes-20260927/`)

Two passes of that round landed (lanes A1–A9, then B1–B6). These roadmap
items are still open or only partly done:

- **CAD:**
  - IA-A-01 (true synchronous offset/move, XL) has a design note only.
  - ADR-IA-001 makes the PartDesign Body the base for new parametric work.
    Pad/Pocket end conditions, Revolve/Groove, Mirror, Pattern, Hole
    (`cad/hole.py`: simple, counterbore, countersink, tapped with ISO
    coarse pitch) and CAD.DATUM.CREATE (IA-A-10) are wired to the GUI.
  - CAD.BODY.MERGE: fixed 2026-09-28; the merged Body moves as one unit
    (tools follow the base) when moved through the facade
    (`partdesign_hole_datum_check` 43/0). A move made outside the facade
    (property editor, Transform) now carries the tools in the same
    transaction too, and one undo restores both
    (`merge_property_move_gui_check` 6/0; without the observer 4/2). Round
    8: the sync is an App-side observer (`foamcad/cad/merge_observer.py`,
    installed by `Init.py`), so a headless script's Placement change carries
    the tools at once, one undo step (`merge_headless_move_check` 9/0, was
    4 fails). The GUI only tells it to skip governed commands and previews.
    Round 3 (2026-09-29): a headless facade op that itself sets a merged
    Body's Placement now lists the carried tool Bodies in `modified` too.
    The observer records the tools it moved in the open transaction and
    `_recompute` reports them (`merge_headless_move_check` 18/0, was 4
    fails).
- **Param validation:** `facade/params.py` DECLARED covers every operation
  (`Test/test_param_coverage.py`).
- **CFD prep:**
  - PREP.SHARE_TOPOLOGY sharing is held by a hidden `SharedTopology`
    compound, which survives recompute and save/reopen
    (`Test/cfd_share_topology_check.py`). Face names and tags now follow
    the imprint through OCCT history (fixed 2026-09-28,
    `share_topology_keeps_names`). Round 8: CFD.CHT_SPLIT has a lineage
    test (`cht_split_keeps_names`), which found a named face split into a
    ring and a contact patch both keeping the name; the contact is now
    trimmed off as in share_topology, with a warning (41/0, was 2 fails).
    Both ops give the bodies copies; the compound holds the sharing. A
    default DOC.EXPORT now skips the compound and writes the bodies.
  - IB-13 GUI done 2026-09-28: EnclosureBox has per-face padding fields and
    handles, and subtracts all selected obstacles in one cut (live GUI
    probe). Round 8: the cut is a stage of the enclosure op
    (`subtract_obstacles`), so Done is one undo step; the Cylinder shape no
    longer sends the `up_axis` it rejects.
  - IA-A-12 GUI done 2026-09-28: Measure › Quality › Surface Quality colours
    faces by curvature, draft or deviation and restores them (live GUI
    probe). Round 8: Done adds no undo step. The facade closes the
    transaction of a command that changed nothing, which had caught the
    next colour change (`undo_steps_gui_check` 16/0, was 7 fails).
- **Export:** round 8: STEP AP242, IGES and glTF carry body and per-face
  (region) names (`export_names_check` 25/0, was 17 fails). IGES needed a
  core change in `Import/App/WriterIges.cpp` (OCCT names sub-shapes of a
  root simple shape only; assembly members' faces now get a 406 name). glTF
  is tessellated (headless it was written with no meshes) and names each
  face primitive in `extras.name`; the `.gltf` buffer is `<stem>.bin`.
  After share_topology the shared faces are written as coincident copies
  per body (BREP writes them once). FoamCAD cannot read IGES face names
  back, so the check parses the file.
- **GUI:**
  - D-12 is partial. Two tooltips still use plan jargon: "human_decision
    row" in `Gui/commands_query.py` and "(§14.4)" in
    `Gui/commands_param.py`.
  - D-01 lasso (2026-09-28, live probe 17/0):
    - Face filter at 2000 parts selects 1900/1900 (was 746); release about
      0.7–0.85 s (was 2.8 s). Front-facing test instead of a ray pick per
      object; objects that may be covered are still ray-picked, so occlusion
      stays correct (Smart/Body/Face).
    - Round 8: a front face of a non-convex object hidden by the same
      object is no longer selected. Only faces a cached per-object test
      marks as possibly self-hidden get a ray pick (`Gui/statusbar.py`;
      live probe 25/0; `test_lasso_occlusion` TestSelfHiding). Face release
      at 2000 parts: 869 ms front-only, 1054 ms with a warm cache in the
      final run (814 in the agent's run); about 1.25-1.5 s if released
      before the idle warm-up finishes.
    - First repaint after selecting 1900 objects: about 270 ms (was about
      520 ms). The rest is core: the tree select timer (~150 ms) and the GL
      paint (~80 ms).
    - Round 3 (2026-09-29): each part's face frames and self-hiding sets
      are cached by shape hash, warmed when the Face filter is chosen and
      again when a lasso starts. At 2000 parts the release is about
      0.35–0.41 s warm; the first lasso with a normal (~0.8 s) drag is
      0.44–0.55 s (was 0.87–1.07 s). Released within ~0.5 s of the press
      on a newly opened or changed document, one lasso can still take
      ~0.9 s. The ~0.25–0.35 s tree/selection sync and redraw after a
      large lasso is core FoamCAD.
    - Round 4 (2026-10-01): a bulk add (over 100 refs) uses the new core
      `Selection.addSelections` batch, one SetSelection instead of one
      notification per ref; the tree deselects/selects rows in one call.
      `select_refs` at 2,000 refs: 78 ms objects / 143 ms faces (was 233 /
      314). Still open: about 160–200 ms of tree/property-view resync after
      each bulk selection, stock Std_SelectAll about 450 ms at 2,000 objects,
      and a Face lasso on a cold document is bound by reading face frames
      (release about 640 ms).
      - Round 5 (2026-10-01), 2,000 objects, medians of 5, live GUI
        (`Plan/artifacts/issue25-round5-20261001/`): Std_SelectAll 1137 ms
        to idle (567 ms in the command) is now 200 ms (104 ms). Over 100
        unlogged selection entries now write one summary comment to the
        Python console instead of one line each (2,000 console blocks per
        call before, 1 after; `src/Gui/Selection/Selection.cpp`). The tree
        merges adjacent rows into ranges before calling Qt's select (Qt
        merged 2,000 one-row ranges pairwise; `src/Gui/Tree.cpp`). Quick
        Measure skips a selection of over 200 objects without measuring any
        (`src/Mod/Measure/Gui/QuickMeasure.cpp`). Two ribbon `IsActive`
        polls use `hasSelection` instead of listing the selection. The
        resync after a bulk selection is now 100 ms objects / 96 ms faces
        (was 126 / 127). Face lasso release is now 413 ms new / 346 ms
        changed / 297 ms warm (was 642 / 568 / 265); time to idle is
        550 / 456 / 416 ms (was 987 / 831 / 627). Still open: about 55% of
        the remaining 100 ms is a Coin bounding-box traversal during the
        3D repaint, because highlighting invalidates every selection root's
        bbox cache (py-spy profile `spy_spyB_objects.txt`). The cold Face
        frame read takes 100-440 ms per release, depending on how far the
        idle warmer got, and is spent in per-face and per-vertex
        Python-to-OCC calls (`ffbench2_before.txt`, `lprof_r5a.json`).
  - `Gui/gestures.py` Qt-vs-Coin coordinates: fixed 2026-09-28 (live probe,
    5/5).
  - `Test/live_pointer_drag_check.py`: fixed 2026-09-28, 26/0. The check
    pressed at the handle's start position; a planar Pull handle rides on
    the pulled face, so the press missed, changed the selection and ended
    the tool.
  - D-02 preview at 2000 parts: fixed 2026-09-28 for steady edits. Warm
    reusable preview children bring setValue-to-overlay to about 250–375 ms
    (was about 0.8 s, 0.5 s target). Round 8: a child is primed when a
    large document opens and when a previewing tool opens, and the result
    is shown before its workspace is cleaned; the first preview is 387-552
    ms (was 1234; the 500 ms target was met in 4 of 6 runs). Up to two warm
    FoamCADCmd children stay alive for 30 s after the last preview (one
    primed child costs about 42 MB). Round 3 (2026-09-29): the first edit
    after 0.45 s of quiet previews at once, and bursts keep the 150 ms
    debounce. The first Pull preview at 2000 parts is now a median of
    ~150–200 ms (136–485 ms over 22 GUI runs; was ~330–470 ms). During
    it a 20 ms Qt timer does not tick (timer starvation; other events are
    still dispatched at least every ~120 ms). A background preview
    activates the source document once, not twice, and mesh objects count
    towards the background threshold (2,500 facets ≈ 1 face).
    `foamcad/facade/preview.py` `isolated_facade` still activates 3 times
    per synchronous (small-document) preview.
  - D-09 / IF-03 memory: the "33 MB, mostly ATTR_TRACKING" attribution was
    wrong. Core `PyObjectBase::trackAttribute` leaks one weakref per tracked
    attribute read (about 1–3 MB per open/close cycle). Fixed 2026-09-28
    with a one-line `Py_DECREF` in `src/Base/PyObjectBase.cpp` (FoamCADBase.dll
    rebuilt). Dead weakrefs per headless cycle 6000 -> 0, and the object count
    stays at 18195 (was +24000 per cycle). In the GUI, dead weakrefs per cycle
    go from about 10000 to 0. No regressions: unit 3894 OK, run_checks 63/65
    (the two known owner-blocked fails), GUI checks green. The remaining 8–25 MB per GUI
    cycle was native memory; attributed and mostly fixed 2026-09-28:
    - About 85–90% was freed memory the default NT heap kept committed
      (about +33 MB committed per open/close of the 2000-part model;
      `_heapmin`/HeapCompact do not return it). FoamCAD.exe now opts into the
      Windows segment heap through `src/Main/segmentheap.manifest`. Over 10
      cycles, committed heap growth is +2.0 MB per cycle (was +32.8). Private
      bytes after close stay at 672–700 MB (was 722 -> 796 with spikes
      to 1135), and a cycle takes about 9.5 s (was 11.1). FoamCADCmd is unchanged.
    - `WrapperManager::addQObject` (`src/Gui/PythonWrapper.cpp`) added one
      `destroyed` connection per re-wrap of the same QObject. The main window
      had 926 at startup, and each `getMainWindow()` call added one. With
      `Qt::UniqueConnection` it stays at 3 (200 re-wraps add 0). Live heap
      growth is 1.46 -> 1.24 MB per cycle.
    - Still open, not fixable in FoamCAD: about 1.2 MB of live native memory
      per closed 3D view (about 0.8 MB with NaviCube, about 0.4 MB without)
      is kept by the AMD OpenGL driver (atio6axx.dll, "4.6.0 Compatibility
      Profile Context 2026.04.17"). Attributed 2026-09-28:
      - Raw Qt GL contexts with no FoamCAD or Coin code keep about 0.13 MB
        per distinct fixed-function state combination drawn, after the
        context is destroyed (1 state +0.25, 3 +0.5, 9 +1.3 MB per
        context). Clear-only contexts keep 0.
      - NaviCube and Quarter free everything correctly: ctor and dtor calls
        balance; textures and the FBO are deleted while the context is
        current; cache-context ids are shared, not leaked.
      - No cleanup-order change moves the number. One textured quad costs
        as much as six; GL objects created but not drawn cost 0.
      Each new view has its own QOpenGLWidget context, so this is paid per
      view. Mitigations are a driver update, running FoamCAD on the other
      GPU, or reusing GL contexts across views (a large redesign, not done).
  - Options panel leak: fixed 2026-09-28. Over 20 Pull cycles OptionField,
    QLabel, QAction, QDockWidget and QComboBox growth is 0. Causes: dimension
    pill filter classes defined per pill (closures pinned every panel) and a
    ribbon `findChildren(QAction)` sweep that pinned unnamed dock actions.
  - `Test/options_move_visible_gui_check.py` "Options body scrolls": made
    deterministic in round 8. It floats the dock at a known short and tall
    height and compares against `heightForWidth` (the status label wraps);
    35/0 in 3 runs plus the final run.
- **Quality:** `.github/workflows/foamcad.yml` fixed in round 8 so its
  stress/fuzz step can fail (runpy wrapper, one fuzz case per process), GUI
  checks write to the runner's temp folder, and the GUI step has a 7200 s
  session timeout. Validated locally only; it has never run on GitHub.
- **Corpus:** the govern cases (bore radius d/2), IGES `box_60x50x40`
  (1 solid) and the rg5 GUI record were regenerated 2026-09-28. Still open:
  `coincident_boxes_overlap` truth needs regenerating from
  `corpus/prep/dirty/authoring/author_cases.py`, and the GUI mockup needs
  `Plan/artifacts/gui-mockup/build_mockup.py` re-run; both are left to the
  owner.

## ISSUE-26: PARTLY FIXED — Items left open by the 2026-09-28 tool deep dive

**Area:** cross-cutting · **Found:** 2026-09-29, remediation of
`Plan/artifacts/tool-deep-dive-20260928/REPORT.md` (evidence:
`Plan/artifacts/tool-fixes-20260929/`)

The P0/P1/P2 findings of that report were fixed on
`codex/tool-deep-dive-fixes`. A second round (2026-09-29, evidence in the same
folder, `RESULTS2.md`) fixed the items that round left open, and a third
round (`RESULTS3.md`) fixed most of the rest. What remains are the limits
below.

**Fixed in round 2:**

- Handles (TD-L6-010) anchor on the picked point of a picked face
  (`foamcad/cad/pick_anchor.py`); a preview keeps the pick point.
- Apply Variant (L7-002) is one undo step. A read-only command no longer writes
  a semantics undo record (`Facade._record_semantics`); `commands_param.py` was
  not touched.
- The Import Report (L5-016) is filled for an opened FCStd from an import
  record stored on the imported body. PREP.ANALYZE findings reach the status
  bar as plain text, not raw codes.
- Core patch: `TopoShapePy::sewShape` passes its tolerance through
  (`src/Mod/Part/App/TopoShapePyImp.cpp`, one line). **Reason:** the binding
  parsed the tolerance and dropped it. PREP.SEW, PREP.HEAL, cap opening,
  mesh-to-solid and CAD.SURFACE.SEW therefore never closed a gap wider than
  1e-6 mm, and this cannot be fixed from `Mod/FoamCAD`. A call with no argument
  is unchanged.
- PREP.HEAL gives a parametric `HealedFeature`. It keeps a Source link, the
  policy and the tolerances, re-heals on recompute, and survives reopen.
- Core patch: IGES export writes every body name and App::Part group as
  406/402 entities, and they read back with DOC.IMPORT.IGES
  (`src/Mod/Import/App/WriterIges.cpp`). **Reason:** these entities are only
  reachable from C++. If the solid pairing cannot be verified, the export falls
  back to the old path.
- STL cancel works inside one body (64-face chunks, same triangles).
- glTF (.glb/.gltf) imports as tessellated bodies named after the file's nodes
  (DOC.IMPORT.GLTF, File > Import glTF).
- The first preview of a document with dense B-spline faces goes to the
  background, predicted from its pole count.
- Region colours are stored when a region is created and saved with it.
- Assembly Activate is driven through the ribbon by a GUI check.
- ROTATING_REGION, POROUS_REGION and CHT_SPLIT fuse a multi-solid fluid
  compound. Touching solids become one solid; solids that do not touch stay
  separate, with a warning naming the groups. Loose faces are refused, and so is
  an invalid fuse.
- Wall thickness finds sub-cell walls: centre and edge samples plus a
  pattern-search refinement. It is also faster on assemblies (grid_50 went from
  441 s to 13 s).
- Direct Revolve stores its axis as a line, with EdgeN kept only as a hint.
- The placed relink breaks symmetric ties by the stored face index. A moved
  symmetric body no longer silently relinks to the opposite face.
- Join and Cut Pulls carry region membership by the Pull's face history.
- A Pull to a new body, new component or face copy leaves the source's regions
  on the source (`dispatch._consumes`).
- Options dock: re-targeting keeps the values the user typed. Esc in an edited
  field reverts that field first. Surface Quality keeps the selection and draws
  it as a bounding box.

**Fixed in round 3:**

- Handles: a whole-body selection anchors Move's triad on its click point
  (a triple click keeps the point; Pivot shows "Picked point"). A tree or
  lasso selection has no click point and anchors at the bounding-box centre
  (Pivot "Centre"). CFD-region handles sit on the face or wall their value
  moves and drag outward: Enclosure (flow-relative, per face, cylinder
  radial, sphere clearance), Rotating/Porous zone (base, height, radius) and
  Overset margin, all driven in the live GUI (46/46).
- The STL, OBJ and glTF "tessellated, not exact" warnings are stored in the
  import record, so the Import Report of a reopened FCStd shows them.
- Heal: an over-budget re-heal fails the recompute with the deviation and
  budget named, keeps the previous shape (also across save/reopen), and the
  next in-budget edit clears it. The behaviour was already right; it is now
  tested headless and through the GUI.
- PREP.SHARE_TOPOLOGY and the solid side of CFD.CHT_SPLIT accept a body that
  is a compound of several solids. The solids are not fused; touching solids
  share their joint face and the object stays one multi-solid compound.
  Overlapping solids of one body are refused, and so are loose faces. A
  multi-solid ROTATING/POROUS zone body is split per solid.
- A Direct Revolve axis follows its edge, by FoamCAD's element map or by
  unchanged topology where there is none. An edge it cannot identify keeps
  the authored line and warns.
- A Join or Cut into another body leaves a solid Source in the model with its
  regions (`dispatch._consumes`; a DirectionLink is only read).
- A pulled face's region follows the Pull's own caps for taper, thin wall
  (both the inner face and the ring cap) and two-sided pulls on the body.
- Options dock: a value set by dragging a handle or typing in its pill
  carries on re-target; a value whose default depends on the target (Move's
  absolute position) stays with its target. Esc in a changed combo box or
  checkbox reverts it first; Esc in an open combo popup only closes it.
- Options dock: Space in a focused checkbox or button toggles or presses it
  instead of firing FoamCAD's Space shortcut (Std_ToggleVisibility), which
  used to hide the selected body.
- `TopoShape.pyi` declares `sewShape(tolerance=1e-6)` (Part rebuilt).

**Remaining limits:**

- Refinement Volume has no in-canvas handle: CFD.REFINEMENT_VOLUME is not
  previewable, and handles attach only to previewing tools. Its margin is
  typed in the panel. After a CFD handle drag, the restored selection loses
  a whole-body click point.
- A read-only command (any op that does not change the document) writes no
  semantics undo record. That is general, not specific to Apply Variant.
- STL: binary STL cannot hold region names, and the Export panel says so. ASCII
  is the default and carries `solid <region>`.
- Preview: slowness from causes other than B-spline pole count or mesh facet
  count is still only caught after the first slow run.
- Heal: a real source edit rarely reaches the over-budget path, because
  ShapeFix moves geometry by at most the working tolerance; the tests
  displace the re-heal's result to exercise it. The status-bar prompt elides
  long notices; the deviation and budget are in its tooltip and the Report
  view.
- Naming a face on the joint between two solids of one multi-solid compound
  goes to review at SEM.SURFACE.CREATE: the two coincident joint faces are
  both exact candidates.
- Wall thickness is a sampled minimum: exact on analytic walls, and an upper
  bound on free-form ones.
- A revolve axis whose edge moved and renumbered on a body with no element
  map keeps its authored line (warned); re-pick Axis. The placed relink
  refuses when several faces match exactly and none is the stored index.
- Options dock: values carry only when re-targeting the same command. This
  is by design: each tool keeps its own options, as in SpaceClaim/Discovery.
- If any `foamcad` module fails to import (for example a half-copied build),
  op lineage is silently not applied: names stay on stale face indices
  instead of the op failing. Seen during round 3 integration; not fixed.

**2026-10-01** (foamcad-src 6d6dcfb), fixed from the remaining limits above:

- Refinement Volume previews and has in-canvas margin handles
  (`foamcad/facade/preview.py`, `Gui/commands.py`; per-side handles, ISSUE-42).
  A CFD handle drag and every preview update keep the click point of face and
  triple-click selections (`Gui/manipulator.py`, `Gui/preview.py`).
- A command that empties the semantic names now writes an undo record
  (`Facade._record_semantics`). A truly read-only command still writes none,
  by design.
- Preview cost prediction also counts loose edges, point clouds and swept
  profiles past 500 poles (`Gui/preview_jobs.py`). Other causes (long
  recompute chains, say) are still caught only after the first slow run.
- A joint face on a multi-solid compound is matched by its stored normal
  (`foamcad/semantic/reconcile.py`, `_same_normal`); only a truly symmetric
  tie goes to review.
- Wall thickness solves the 8 thinnest face pairs exactly (`_wall_polish` in
  `foamcad/cad/handlers.py`, BUG-101), so it converges where the minimum lies
  on a common normal of two faces. It takes about 14 s on free-form bodies.
- A renumbered revolve axis edge with no element map is rematched to the
  nearest parallel straight edge, with a warning; equidistant candidates are
  refused (`foamcad/direct/stack.py`). The placed relink breaks twin ties by
  the face normal (`break_tie_by_normal`, `foamcad/direct/anchor.py`).
  Signatures recorded before this carry no normal and still refuse on a tie
  until re-picked.
- A `foamcad` import failure fails the op ("FoamCAD is incompletely
  installed") instead of skipping lineage (`foamcad/facade/dispatch.py`).
- Still open: binary STL region names and the rarely reached heal
  over-budget path; the read-only record and per-command options are by design.

## ISSUE-27: PARTLY FIXED — Ribbon extension hook limits (ADR-EXT-001)

**Area:** GUI / governance · **Found:** 2026-09-29, while implementing
`Plan/artifacts/ribbon-extension-hook-20260929/PLAN.md` (evidence:
`RESULTS.md` in the same folder)

The hook works as documented in `Documentation/RIBBON_EXTENSIONS.md`. These
limits are deliberate or deferred:

- **Not a loader gate or a sandbox.** An add-on's Python has already been
  imported and run by the time it calls `foamcad.ribbon.register`. A refusal
  (for example under the Worker profile) hides the tab and logs the reason. It
  does not stop the add-on's code or its FoamCAD commands. Enforcing this at
  load time is deferred.
- **Approval is not cryptographic.** Trust is a host-supplied
  `{extension_id: version}` map (`set_approvals`), with no signature or hash
  binding to the installed files. Nothing in the product provisions that map
  yet, so every add-on shows as `(unverified)` / declared.
  `foamcad/release/approvals.py` is the release ledger and is not wired to it.
- **Worker registry mismatch.** `foamcad/release/extensions.py` keeps its own
  Worker extension registry, separate from the mode policy's `may_load` used
  here. The two are not reconciled.
- **Full rebuild on change.** Any registry, approval or mode change rebuilds
  every extension page. The built-in pages are untouched. This is fine for a
  few tabs and has not been measured with many.
- **No licence entitlement.** Paid add-ons must check their own licence. The
  hook has no concept of entitlement.

**2026-10-01** (foamcad-src 6d6dcfb):

- Preferences > FoamCAD > Disabled extensions hides a listed extension's tab at
  once (`Gui/ribbon_extensions.py`) and, through FoamCAD's `DisabledAddons`,
  stops its InitGui.py loading after a restart (`Init.py`). A disabled add-on's
  App-side Init.py still runs, and `foamcad.*` namespace add-ons are not covered.
- A sync rebuilds only the extension pages that changed (`plan_pages`,
  `Gui/ribbon.py`), so "Full rebuild on change" is fixed.
- The Worker refusal text is shared (`WORKER_INTERACTIVE_REFUSAL`,
  `foamcad/capability/modes.py`, used by `foamcad/release/extensions.py`); the
  two Worker registries are still separate.
- Still open: no sandbox, approval is not cryptographic, no licence entitlement.

**2026-12-15** (PLAN-034 R3b, the Add-on Manager: Preferences > FoamCAD > Add-ons, `foamcad/addons.py`):

- Add-ons install from a package (`foamcad-addon.json`, ADR-EXT-001 amendment 2026-12-15). The package's files
  are checked against its manifest before anything is copied, and again when the page lists it or the user
  approves it. This is a check of the files, not a sandbox: an installed add-on's code runs with the user's
  rights from the next start. The manifest's permissions are a declaration the check compares with a fixed
  list; nothing enforces them at run time.
- An add-on copied into the Mod folder by hand, with no manifest, still loads. The page lists it with
  "foamcad-addon.json is missing" and does not approve it.
- A removal whose files are in use is done at the next start by FoamCAD's `Init.py`. An add-on whose own
  `Init.py` runs before FoamCAD's and takes its files into use again stays scheduled (its GUI is not loaded).
- The approvals file is in `%APPDATA%\FoamCAD` whatever profile folder (`FOAMCAD_USER_HOME`) is in use;
  `FOAMCAD_APPROVALS_FILE` moves it.

## ISSUE-28: PARTLY FIXED — Live agent sessions and recorded recipes (ADR-AGENT-001)

**Area:** agent / MCP / GUI · **Found:** 2026-09-29, while implementing
`Plan/artifacts/live-agent-recipes-20260929/PLAN.md` (evidence:
`RESULTS.md` in the same folder)

The feature works as documented in `Host/MCP-WORKFLOW.md`. These limits are
deliberate or deferred:

- **Local programs can drive FoamCAD without a click.** With **Allow agent
  sessions automatically** on (the default), any program run by the same
  Windows user can read a session token from `%LOCALAPPDATA%\FoamCAD\sessions`,
  then modify and save the open model. Other users and machines cannot reach
  it. Turn the preference off to stop this. `session_list` also returns each
  session's token to the MCP client, which predates this work.
- **Fixed references.** A face or edge the agent names directly, rather than
  through `reference_resolve`, is recorded as-is. The panel marks the step
  with a warning. After an edit, the step may pick a different face.
- **Unlinked parameters.** Only parameters declared in the `REFERENCES`
  table (`foamcad/facade/params.py`) are linked to earlier steps. Names,
  paths, Move targets, `reference`, `up_to`, `profile`, `previous` and
  semantic members are left out as ambiguous, so they replay as fixed
  values.
- **Lenient codec.** Suppose a client edits a step by adding a plain key beside
  the `$type`/`items` wrapper that `workflow_state` returns. The key is
  silently ignored, and the step replays with its old value.
- **Two journals on a panel branch.** A branch opened by the panel's Save has
  its own automatic session with a separate facade. An agent attached to that
  branch and the panel therefore keep separate journals.
- **Checkpoint disk use.** On Save, checkpoints are copied beside the file
  (`<file>.workflow`), and the app-data copies are kept, never deleted.
- **Read calls snapshot.** `document_inspect`, `reference_resolve` and
  `session_status` also reconcile native changes first, so a read can add a
  history entry for a preceding human edit.
- **No move to root.** `CAD.GROUP.ASSIGN` moves objects into a folder but
  cannot move them back to the document root. It has no corpus case yet, even
  though its capability-matrix row claims V1.
- **Misleading launcher refusal.** A FoamCAD process may be running without
  an app endpoint, for example a build older than this feature, or a
  windowless test run. The launcher then refuses with advice to click
  **Start Agent Session**, even when there is no window to click in.
  The cold start itself was checked live.
- **Idle-drop race.** The client reconnects when a send fails after the
  server's 30 s idle close. If a send lands between the server's idle error
  frame and the close, the client reads that frame as its reply. This case is
  not handled.

**2026-10-01** (foamcad-src 6d6dcfb), fixed:

- `session_list` no longer returns session tokens (BUG-072).
- Strict codec: a key beside a `$type` wrapper, or an unknown field, is refused
  (`foamcad/agent/codec.py`).
- Two journals: the workflow panel adopts the branch the agent created
  (`adopt_branch`, `Gui/workflow_panel.py`).
- Checkpoint disk use: on first save, app-data checkpoints whose copy beside the
  file has the same SHA-256 are pruned (`prune_app_data_checkpoints`,
  `foamcad/agent/workflow.py`; Preferences > FoamCAD > CheckpointPruneAppData,
  default on). Folders with branch or execution subfolders are kept.
- Move to root: `CAD.GROUP.ASSIGN` with `group="/"` moves objects back to the top
  of their container (`foamcad/cad/assembly_operations.py`); tree menu Move to
  Top Level (`Gui/commands_display.py`).
- The launcher refusal says whether a window exists to click in
  (`foamcad/agent/app_endpoint.py`).
- Idle-drop race: the server marks its idle-close frame `idle_closed` and the
  client resends (`foamcad/agent/session.py`).
- Still open: local programs can drive FoamCAD without a click, fixed
  references, unlinked parameters, and read calls that snapshot.

**2026-10-05** (working tree, BUG-202): a session keeps its last 4096 events
and its last 1024 idempotency receipts. A client that asks for events older
than that gets `gap: true` and the `oldest_seq` still held. A `request_id`
older than the last 1024 requests is treated as a new request and runs again.
The durable receipt journal keeps the same newest 1024 receipts (BUG-212):
unresolved in-flight prepares are never evicted, and the file is atomically
compacted once it holds more than 2 x 1024 commits. On Windows the compaction
rename relies on NTFS metadata journaling (no directory fsync).

## ISSUE-29: RESOLVED — `CAD.DELETE` limits

**Area:** facade / CAD / CFD · **Found:** 2026-09-30, geometry ladder models 8
and 9 (`Plan/artifacts/bug-register-20260929/BUG-REGISTER.md`, BUG-032 and
BUG-033)

- **Last obstacle.** An obstacle can leave a `CFD.SUBTRACT_OBSTACLE` domain
  while others remain. The last one is the domain cut's Tool, so deleting it
  is refused ("Racks is used by Domain. Delete those first"). Workaround:
  delete the Domain, then the obstacle, and publish the Air again.
- **Ribbon Delete bypasses the facade.** The ribbon's Delete still runs
  FoamCAD's `Std_Delete`. It does not retire the regions whose members lay
  on the deleted bodies.
- **Undo of retired regions not checked.** Native undo restores the deleted
  bodies. Whether it restores a region `CAD.DELETE` retired has not been
  tested.

**2026-10-01** (foamcad-src 6d6dcfb): all three fixed.

- Deleting a domain's last obstacle deletes the domain and shows its enclosure
  again, with a warning (`foamcad/cad/assembly_operations.py`). The fluid
  region and regions on faces identical to enclosure faces move to the
  enclosure; regions on obstacle walls are retired. A domain used elsewhere is
  still refused.
- Ribbon, key and tree Delete run `CAD.DELETE` (BUG-049).
- Undo, and checkpoint restore, bring retired regions back (tested in
  `Test/test_known_limits_native.py`, `LastObstacleDeleteTests`).

## ISSUE-30: PARTLY FIXED — Workflow property is rewritten whole on every recorded step

**Area:** agent / live session · **Found:** 2026-09-30, airliner benchmark
(`Plan/artifacts/bug-register-20260929/BUG-REGISTER.md`, BUG-039)

- BUG-039 removed the repeated parsing, copying and re-encoding. The property
  is still one JSON string holding the revision graph, the journal and the
  recipes, and every recorded step serialises all of it once. Headless, that
  is about 55 µs per step of history (33 ms per step at 600 steps). A build
  of several thousand live ops still slows down gradually. A fix would store
  the history as appended chunks, which is a persistence format change and
  needs an ADR.
- **2026-10-01:** a recorded step now encodes only the new revision and
  splices the stored JSON text of the rest (BUG-074; 129 MB synthetic
  history: 3.16 s -> 0.10 s per step), and revisions store their body
  inventory as a delta (BUG-077). The property is still one string rewritten
  whole on each step; appended chunks still need an ADR.

## ISSUE-31: PARTLY FIXED — Capability gaps found by the airliner benchmark

**Area:** facade / CAD / agent · **Found:** 2026-09-30, 787-inspired 1:100
airliner benchmark, built through MCP only
(`Plan/artifacts/airliner-benchmark-20260930/`)

- **~~No appearance op.~~ Fixed:** `CAD.APPEARANCE.SET` (BUG-043) stores a
  body's colour and transparency and shows them in the GUI.
- **~~No ellipse or B-spline sketch geometry.~~ Fixed 2026-10-01 (below).** `CAD.SKETCH.GEOMETRY.CREATE`
  made lines, circles and arcs only. Elliptic fuselage frames and airfoils
  are drawn as tangent biarc chains, with the fit error measured (≤ 0.02 mm
  airfoil deviation needs about 49 segments).
- **~~CAD.LOFT has no `max_degree`.~~ Fixed 2026-10-01 (below).** Part::Loft's MaxDegree stayed at 5. A
  smooth loft through three or more sections of 65 edges each came out
  invalid in OCCT; 49 edges per section works.
- **~~CAD.SHELL fails on a multi-section lofted fuselage.~~ Fixed 2026-10-03 (SM-60, below), with
  the limits listed there.** The error was
  "BRep_Tool:: no parameter on edge" at a 0.1 mm thickness. The benchmark's
  skin falls back to an offset loft minus the fuselage.
- **~~Registered parameters are immutable.~~ Fixed 2026-10-01 (below).** `PARAM.REGISTER` could not replace a
  formula, and no op unregisters a parameter. Re-binding a constraint to a new
  parameter leaves two parameters driving it. Correcting a profile formula
  means rebuilding.
- **~~No save/close through MCP.~~ Fixed 2026-10-01 (below).** Saving was `workflow_checkpoint` plus a file
  copy; the app endpoint has `list/create/open/activate`, no close, and
  `create` takes no document name.
- **~~view_capture renders the 3D view only.~~ Fixed 2026-10-01 (below).** A model-tree screenshot could not be
  taken without computer use.
- **Stock Part booleans hide their operands (by design, below).** Validation COMMON probes that
  reference the model hide the model parts in the GUI; the agent must show
  them again. This is FoamCAD's `ViewProviderBoolean`, not changed.

**2026-10-01** (foamcad-src 6d6dcfb):

- Fixed: sketch `ellipse`, `arc_of_ellipse` and `bspline` (poles or points,
  periodic) in `CAD.SKETCH.GEOMETRY.CREATE` (`foamcad/cad/sketch_operations.py`)
  and the ribbon (Arc of Ellipse, Closed Spline).
- Fixed 2026-10-02 (SM-11, not committed): an ellipse or arc of ellipse is
  dimensioned over the API with `CAD.SKETCH.CONSTRAINT.ADD`
  `major_radius`/`minor_radius`, which exposes its axis lines and returns the
  line as `axis_line`; an `angle` on that line holds the turn. `radius` and
  `diameter` on an ellipse are refused with that pointer (BUG-128).
- Fixed: `CAD.LOFT` `max_degree` (2-25, default 5) in the facade, MCP, the
  options panel and the Feature Browser.
- Fixed: `PARAM.REPLACE` and `PARAM.UNREGISTER` (`foamcad/param/handlers.py`;
  Parameters dock Edit Definition / Unregister), and re-binding removes the old
  driver.
- Fixed: MCP `document_create` (named), `document_save` and `document_close`.
- Fixed: `view_capture` `target="window"` grabs the main window
  (`Gui/agent_session.py`).
- Partly fixed: an outward `CAD.SHELL` with planar opened faces on a lofted
  fuselage falls back to the closed offset minus the opening
  (`_open_outward_shell`, `foamcad/cad/features.py`), leaving a rounded lip of
  at most t at the rim. Inward shells and curved opened faces still fail in
  OCC's offset.
- **2026-10-03** (SM-60, working tree, not committed): the CAD.SHELL gap is
  closed for the benchmark fuselage. When Part::Thickness fails or comes out
  invalid, an open shell is the closed shell (`foamcad/cad/closed_shell.py`
  ladder) minus a `ShellOpening` slab behind each opened face. On copies of the
  airliner `Fuselage`, 0.1 mm skins commit valid by the boolean-tree route:
  inward with the planar nose cap open, inward with a cylindrical barrel panel
  open, and outward with a B-spline tail panel open. The opened wall is gone,
  the other walls stay, and `ShellThickness` edits rebuild the skin, also after
  save and reopen (`Plan/artifacts/surface-modeling-20261001/sm60/shell_benchmark.json`,
  `Test/shell_benchmark_native_check.py`, `Test/test_shell_open_fallback_native.py`).
  **Still limited:** each shell takes 25-30 s; `Shape.Volume` of these skins is
  unreliable, so checks sample wall points (ISSUE-35); a thickness edit can
  rebuild with no wall (BUG-154, detected and refused); and one unexplained
  wrong volume (BUG-153, open). Not verified through the live MCP: the
  `foamcad` MCP server did not connect in this session.
- **2026-10-03 reconciliation (SM-63, working tree, not committed).** Closed only
  where a build-tree test or check shows it: the six struck items above
  (sketch ellipse/B-spline, `max_degree`, `PARAM.REPLACE`/`UNREGISTER`, MCP
  save/close, window capture, the SM-60 shell). Corrections and the limits still
  open, each pinned by an `expectedFailure` fixture in
  `Test/test_shell_limits_native.py` (4 expected failures, run in
  `Plan/artifacts/surface-modeling-20261001/sm63/shell_limits_native.txt`):
  - Volume: the "unreliable" claim above was too broad. On the airliner skins
    `Shape.Volume` agrees with the adaptive volume within 0.7 % (nose cap inward
    11168 vs 11161 mm^3, tail outward 9964 vs 10033). The several-percent error
    is the Porsche skin's (ISSUE-45): its closed-shell report says 1.289e8 mm^3
    where the adaptive volume is 5.02e7 (fixture
    `test_closed_shell_report_volume_matches_the_precise_volume`).
  - Time: the open shell takes 30 s on the fuselage (25-38 s seen;
    `test_open_shell_of_the_airliner_fuselage_takes_under_10_s`).
  - SM-25 `CAD.SURFACE.THICKEN` is an alternative now: it thickens the fuselage's 45 faces to one valid
    0.1 mm wall (`test_thicken_builds_the_airliner_open_skin`).
  - Not pinned by a deterministic fixture: BUG-153 (seen once in ~14 runs; the
    fixture is the volume assertion of
    `test_shell_open_fallback_native.test_airliner_fuselage_outward_skin_with_the_nose_cap_open`)
    and BUG-154 (intermittent, guarded by `_check_shell_edit`, which refuses
    the edit). Live MCP parity is unverified: the `foamcad` MCP server times out
    connecting from Claude Code, and the stdio fallback was not run. The status
    stays PARTLY FIXED.
- **2026-10-04 (SM-63, not committed):** live MCP parity is now shown. The stdio
  MCP attached to the built GUI ran CAD.SHELL, CAD.FILLET.VARIABLE,
  CAD.SURFACE.OFFSET and the SM-62 non-planar sweep live, all valid
  (`Plan/artifacts/surface-modeling-20261004-live/matrix1.evidence.json`, 64/0).
  The sketch ellipse/B-spline fix is also driven from the canvas: stock
  Sketcher clicks for a 4-pole B-spline (poles exact, pole-handle drag), an
  ellipse and an arc of ellipse, then save/reopen
  (`Plan/artifacts/surface-modeling-20261004-sketch/run4.evidence.json`, 29/0).
  BUG-153/154 (and BUG-172, the same signature) stay intermittent with no
  deterministic fixture; the suspected parallel-boolean cause is unproven.
  Status stays PARTLY FIXED.
- **2026-10-05 (not committed):** BUG-172/153 root cause measured: upstream
  `Part::Offset` returns the offset faces in a random order on each recompute,
  and the OperandFuse gap ladder depended on that order. Fuse operands are now
  sorted into a canonical face order (`closed_shell.canonical`); 32/32 loop runs
  gave identical volumes per stage
  (`Plan/artifacts/surface-modeling-20261001/bugfix-20261005/shell/`).
  **Still latent (BUG-210):** the Cut/MultiCommon nodes and the opening cuts
  still take the offset output in its raw order.
- By design: booleans hide their operands, as stock Part booleans do. Use
  `CAD.INTERFERENCE` for a probe; it creates and hides nothing.

## ISSUE-32: RESOLVED — Joints between nested sub-assemblies (BUG-060)

- **Symptom:** a native Revolute between two sub-assemblies drives the wrong body; the static
  group moves (its pitch flips) and the rotating group stays put.
- **FoamCAD behaviour:** `CAD.ASSEMBLY.JOINT.CREATE`/`EDIT` refuse a sub-assembly reference with a
  message naming the fix. Joint the part links instead: insert the parts flat in one assembly,
  fix each rotating part to the rotor link and each static part to the carrier with
  `keep_position`, and put one Revolute between carrier and rotor.
- **Cost:** each keep_position joint takes about 1.5-2.3 s in the live GUI (120 joints: 154 s,
  then a 0.8 s solve), so large flat assemblies build slowly.
- **2026-10-01** (BUG-060, foamcad-src 6d6dcfb): the refusal and workaround above are
  gone. The facade roots joint connectors at the component of the joint's own assembly (a
  sub-assembly, a part link inside one, or a full pick path), and grounds a nested
  sub-assembly's base component in its own frame (`native_joint_reference`,
  `_ground_sub_assembly_base` in `foamcad/cad/assembly_operations.py`). GUI Create joint uses
  the deepest assembly that holds both picks. Still refused, with a message: both connectors in
  the same child sub-assembly (create the joint inside it), and a face on a sub-assembly itself
  (pick it on the part link). The keep_position cost applies only to the flat workaround.

## ISSUE-33: RESOLVED (BUG-067) — Exploded configurations and the assembly solver

- An applied exploded configuration now survives recomputes, unrelated edits, undo/redo and
  save/reopen until it is collapsed (Apply configuration -> Assembled). An App-side observer
  re-applies the stored exploded pose after Assembly's solve-on-recompute.
- Facade pose edits (`SOLVE`, `GROUND`, `PLACE`, `JOINT.*`) collapse the assembly first, in the same
  undo step, and report a `collapse` artifact.
- **Remaining limit:** stock Assembly interactive tools that move parts outside the facade (dragging
  a part in Assembly edit mode, the stock joint task panel) do not collapse, so the next recompute
  puts the exploded pose back. Collapse before using them. Plain FoamCAD (without FoamCAD)
  re-solves on recompute.
- **2026-10-01** (foamcad-src 6d6dcfb): that remaining limit is fixed. Entering edit mode
  on an exploded assembly, or on one of its parts, collapses it to the assembled pose first, as
  one undo step (`exploded_for_edit`, `foamcad/cad/assembly_configs.py`; edit guard installed
  from `Gui/ribbon.py`).

## ISSUE-34: RESOLVED — Workflow history size grows with revisions x bodies

- **Symptom:** the `FoamCADWorkflow` property of a long session is large (24 MB after ~1200
  revisions of a ~300-body quadcopter), and the first save after opening such a document takes
  seconds while every row is encoded once.
- **Cause:** each revision stores the full body inventory (16.2), deep-copied from its parent in
  `RevisionGraph.branch`, so the history is revisions x bodies.
- **Per-step cost is fixed (BUG-074):** rows keep their encoding and JSON text, so a recorded step
  only encodes the new revision and splices the rest (129 MB synthetic history: 3.16 s -> 0.10 s).
- **Path forward:** store the inventory as a delta against the parent, or share unchanged entries,
  keeping `body_inventory` whole for Compare Revisions.
- **2026-10-01** (foamcad-src 6d6dcfb): rows store the inventory as a delta against the parent
  (BUG-077, `foamcad/agent/persistence.py`): the quadcopter history went from 382 MB to 8.6 MB,
  about 2.5 KB per op. Restore seeds the encoded-row caches, so the first write after opening
  takes 0.19-0.20 s instead of 1.1-1.7 s (BUG-113).

## ISSUE-35: PARTLY FIXED — Closed CAD.SHELL limits (BUG-090)

- **Symptom:** `CAD.SHELL` with no open faces on the fused, arched Porsche body loft fails in OCC's
  offset; the benchmark builds that skin as OML minus an inset inner loft instead.
- **Cause:** a closed shell is the solid minus its `makeOffsetShape`, and OCC's offset does not
  resolve fused lofts with cylindrical cut-outs. The result is also a `Part::Cut`, not a
  `Part::Thickness`, so `CAD.FEATURE.SET` cannot change its wall thickness (BUG-011 does not apply).
- **Path forward:** retry with `Join=Intersection` / a smaller tolerance before refusing, and record the
  thickness on the Cut so FEATURE.SET can rebuild its offset.
- **2026-10-01** (foamcad-src 6d6dcfb): a closed shell tries `Part::Offset` Join=Intersection,
  then Join=Arc, then offsets each boolean operand and recombines them (`foamcad/cad/closed_shell.py`).
  The result records `ShellThickness`, which `CAD.FEATURE.SET` rebuilds. The GUI's Thickness
  has Openings = None (closed skin). The Porsche arched body now shells by the per-operand route
  in about 52 s. **Still limited:** no tolerance step (OCC's fixed Precision::Confusion); the
  per-operand route can make the wall thicker than requested where operands meet; and
  `Shape.Volume` of such a skin is unreliable (sample it instead).
- **2026-10-03** (SM-60, working tree, not committed): open shells of the Porsche
  `BODY_OML_Arched` work too. Inward with the planar rear panel or the B-spline roof
  open, and outward with a cylindrical wheel arch open, all commit valid at 2 mm (53-72 s
  headless). From the GUI, Thickness on the picked rear panel commits in 85 s as one undo
  step. The Feature Browser's Edit dimension then rebuilds it at 3 mm as one undo step,
  and Undo restores it (`Test/shell_benchmark_gui_check.py`, 15/0). The body has a thin
  internal void, so an outward closed skin is two solids and the op warns (BUG-151). A
  wall as thick as the body is refused (BUG-152). **Still limited:** the wall-thicker-at-joins
  and volume limits above; no tolerance step; SM-25 `CAD.SURFACE.THICKEN` is no alternative
  here: it refuses the Porsche faces as 2 pieces and fails on the fuselage.
- **2026-10-03 reconciliation (SM-63, not committed):** the open limits are pinned
  in `Test/test_shell_limits_native.py`: THICKEN refusing the Porsche faces
  (`test_thicken_builds_the_porsche_open_skin`) and the shell report's volume
  (`test_closed_shell_report_volume_matches_the_precise_volume`, ISSUE-45). The
  wall-thicker-at-joins limit has no fixture yet (the op warns on every
  per-operand result), and neither has the missing tolerance step. Not
  MCP-verified. Status stays PARTLY FIXED.
- **2026-10-04 (SM-63, not committed):** the wall-thicker-at-joins limit now has its
  fixture, `test_boolean_tree_wall_is_the_thickness_at_a_join` (expectedFailure): two
  boxes butted into one 30 mm bar, eroded 2 mm by the boolean-tree rung, miss
  768 of 6656 mm^3 of the exact core, a 3 mm slab at the join. The tolerance step
  is not a missing retry: `foamcad/cad/closed_shell.py` records that probing
  1e-7..1e-2 mm with BRepOffsetAPI changed nothing on the failing bodies, so
  there is no tolerance rung to add. CAD.SHELL ran live through MCP in the
  2026-10-04 matrix on a simple box (`Op CAD.SHELL ... creates Hollow`,
  `Plan/artifacts/surface-modeling-20261004-live/matrix1.evidence.json`); the
  benchmark bodies above remain headless/GUI-harness evidence. Status
  stays PARTLY FIXED (the join and volume limits).

## ISSUE-36: PARTLY FIXED — Propeller/blade root fillets (BUG-057)

- **Symptom:** filleting a whole hub face that blades pass through fails ("BRep_API: command not
  done") at any useful radius.
- **Cause (OCCT limit):** OCCT cannot blend the corner where a blade-hub junction edge meets a hub
  rim edge of opposite convexity. Junction segments shorter or thinner than the radius cannot
  take it either (quadcopter prop: the 0.16 mm top-face edges at the 0.12 mm trailing edge fail
  at r >= 0.3).
- **FoamCAD behaviour:** seams are left out of face selections; the error names the failing edges
  or edge pairs with corner coordinates and a smaller radius that works, if any.
- **Workaround:** fillet the blade-hub junction edges on the cylindrical face as their own
  selection (r 0.6 works), blend the rim edges in a separate step or at a smaller radius, or keep
  the blade root inside the hub height.
- **2026-10-01** (BUG-057, foamcad-src 6d6dcfb): when the selection is closed loops of
  concave edges, `CAD.FILLET` falls back to a parametric rolling-ball fillet
  (`foamcad/cad/rolling_fillet.py`; Base/Edges/Radius) and reports a `blend_fallback` record
  and a warning. **Still limited:** mixed convex/concave picks, such as the whole hub face,
  still fail with the diagnosis above. The fallback surface is near-round, not exact (C0
  warnings), and it takes 30-100 s on the propeller.

## ISSUE-37: RESOLVED — Reported colour after a native appearance change (BUG-051)

- After a native Set Appearance on a body coloured by `CAD.APPEARANCE.SET`, the screen keeps the
  native colour (it is no longer re-applied), but `document_inspect` still reports the stored
  `FoamCADColor` until `CAD.APPEARANCE.SET` is run again. Syncing it back would change the model
  outside the facade.
- **2026-10-01** (foamcad-src 6d6dcfb): `document_inspect` compares the stored colour with the
  view and, when they differ, reports the colour on screen with `source: "view"` and the stored
  value under `stored` (`native_appearance`, `foamcad/cad/assembly_operations.py`;
  `foamcad/agent/inspection.py`). The model is not changed.

## ISSUE-38: OPEN — Recompute cost on large jointed assemblies and mixed-topology lofts (BUG-075/083)

- **Assembly solve on recompute:** every recompute that touches an assembly re-runs FoamCAD's full
  MbD solve (Assembly preference `SolveOnRecompute`). On the 445-link quadcopter this adds about
  2 s to each placement or upstream geometry edit, whatever changed. Facade overhead is ~0.3 s.
- **Mixed-topology lofts:** a loft whose sections have different edge counts or types (e.g. during
  a section-by-section migration to B-splines) can take 15-25 s in OCC, and downstream booleans
  scale with the resulting face count. Replace all sections before judging the result.
- **2026-10-01** (BUG-083, foamcad-src 6d6dcfb): sections can now be replaced together with one
  rebuild: `CAD.SKETCH.GEOMETRY.REPLACE` `replacements=[...]`, or Hold Rebuild in the GUI
  (`Gui/commands_rebuild.py`). A replace that leaves the loft with mixed edge counts warns. While
  a rebuild is held, downstream objects keep their old shape, and undo stays one step per sketch
  edit. The assembly solve cost above is unchanged.
- Evidence: `Plan/artifacts/perf-bug075-083-20261001/`.

## ISSUE-39: PARTLY FIXED — Appearance form has no live preview; bare sessions have no tree display entries (BUG-049)

- The Display > Appearance form (colour + transparency) commits one `CAD.APPEARANCE.SET` on OK;
  the viewport does not preview the colour while the form is open.
- With no workbench active (`NoneWorkbench`, as in a bare evidence session) the model-tree
  right-click has no Show/Hide/Delete entries at all, native or FoamCAD. A normal launch starts in
  FoamCADModel, where the FoamCAD entries replace the native ones.
- **2026-10-01** (foamcad-src 6d6dcfb): the Appearance form previews colour and transparency live
  on the selected bodies. Cancel restores them and records no undo step; OK is one
  `CAD.APPEARANCE.SET` (`Gui/commands_display.py`). The NoneWorkbench menu is stock FoamCAD
  behaviour (`NoneWorkbench::setupContextMenu` is empty upstream) and is not changed.

## ISSUE-40: PARTLY FIXED — Boolean sliver clean-up removes separate solids only (BUG-058)

- Boolean clean-up removes separate sub-tolerance solids from a result. A thin sliver still
  attached to the main solid (for example from a near-tangent planar cut of a lofted blade at r80)
  is part of that solid and is not removed. Workaround: trim just inside the boundary (e.g. r79.99).
- **2026-10-01** (foamcad-src 6d6dcfb): every boolean reports attached sliver faces (a
  `boolean_cleanup` record and a warning naming `merge_gap`). Fuse, Subtract and Common take a
  Merge gap (`merge_gap`) that closes them through a parametric fuzzy boolean
  (`foamcad/cad/fuzzy_boolean.py`; MergeGap is editable). **Still limited:** Merge gap is opt-in
  (default 0), so by default an attached sliver is only reported. The r80 prop-blade sliver
  could not be reproduced, so the fix is unverified on that model.

## ISSUE-41: OPEN — Crash dumps cover the GUI only (BUG-100/BUG-111)

- `FoamCAD.exe` writes `<UserAppData>/Diagnostics/crash-<pid>-<time>.dmp` on an unhandled
  exception or heap corruption (0xC0000374) and names it in `fault.log`; the newest
  `CrashDumpsKept` (Preferences, default 5) are kept. `FoamCADCmd.exe` has no such handler, and
  `__fastfail` (0xC0000409) terminates the process without any handler, so neither leaves a dump.
  Read a dump with `python Distribution/crash_dump_evidence.py --read <dmp>`.

## ISSUE-42: OPEN — Refinement Volume is axis-aligned

- A flow taken from a picked face or edge snaps to the nearest +/-X/Y/Z; a reference more than
  0.5 deg off an axis is reported as a warning.
- The box is not associative to its source bodies: their bounds are frozen at creation, so moving
  a body later does not move the box.
- Size and placement are expressions over `MarginXMin`..`MarginZMax` and
  `UpstreamExtension`/`DownstreamExtension`; edit those, not `Length` or `Placement`
  (`CAD.FEATURE.SET` refuses `Length`).

## ISSUE-43: OPEN — CAD.CURVE.EDIT scope (SM-17)

- Edits only splines made by `CAD.CURVE.CREATE`. Sketch B-splines, blend curves and splines
  through linked vertices are refused; edit those at their source.
- Editing an interpolated spline converts it to a pole definition (a warning says so); the
  original through-points are not kept.
- `preserve` is checked at open ends after the edit and refuses rather than corrects: to keep
  G1, the pole next to the end may only slide along the end tangent.
- There is no in-canvas pole editing yet; that is SM-40.

## ISSUE-44: OPEN — Theme line colour applies to new objects only (BUG-129)

- The default line colour follows the 3D background (white on dark, black on light), but
  objects already in a document keep the line colour stored with them. After switching
  theme, existing wires keep the old colour until their Line Color is changed.
- A default line colour the user set themselves (anything but the stock #191919, white or
  black) is never changed.

## ISSUE-45: PARTLY FIXED — Listed volume of thin B-spline solids can be off by several percent (BUG-133)

- `Shape.Volume` integrates each face at a fixed number of points. On thin solids
  bounded by B-spline faces with many knots, e.g. a car skin cut as the difference of
  two near-equal lofts, that is off by 5–8 %. On the Porsche 911 skin it gives 46.98 and
  53.84 million mm^3, where the tessellated volume is 51.10 million mm^3.
- Fixed 2026-10-02 for CAD.MEASURE only. It uses OCCT's adaptive integration
  (`Shape.preciseVolume`, a FoamCAD addition to Part) wherever a face is not analytic.
  The 911 skin now measures 51.11 million mm^3, in about 5 s. The adaptive integration
  is itself wrong on offset surfaces, so a body with any offset (or other non-B-spline
  freeform) face is converted to NURBS first; on an offset-heavy body such as a
  CAD.SHELL skin, CAD.MEASURE then takes about 50 s.
- Still open: the document inventory (`volume_mm3` in document_inspect), agent
  inspection, preview metrics and the model browser keep the fast integral, because
  the adaptive one costs seconds per freeform body. The CAD.SHELL report's
  `volume_mm3` is also the fast integral (about 2.6x off on the Porsche skin); its
  closed/open guards stay on it too, because they compare shapes that share faces and
  the error cancels. For a thin freeform result, use CAD.MEASURE's volume.

## ISSUE-46: OPEN — CAD.SURFACE.NETWORK scope (SM-21)

- Gordon networks (`profiles` + `guides`) must be bounded by their outer curves:
  the outer guides pass through every profile end, and the outer profiles through
  every guide end. Each curve crosses each curve of the other family once. Closed
  or periodic curves (a ring of profiles round a fuselage) are refused.
- The surface follows the curves to the accuracy that `samples` allows (3.4e-4 mm
  at the default 8 on a smooth network). The report states the distance per curve,
  and a warning is raised above `tolerance`. Raise `samples` to tighten the fit.
- ~~`boundaries` with `fill_type` coons needs edges of degree 3 or more (BUG-136).~~
  Fixed 2026-10-05 (working tree): the real OCCT limit is 4 poles per direction;
  coons now links lines, arcs and quadratics through exact cubic copies
  (`network.CubicCopy`) instead of refusing them
  (`Test/surface_network_native_check.py`). Arcs pass through stock GeomFill's
  polynomial approximation, about 4e-5 mm off.
- No GUI button or options panel yet (SM-46).

## ISSUE-47: OPEN — CAD.LOFT start/end conditions and guides scope (SM-22)

- `start`/`end` take `g0`, `normal` or `tangent` (with `face` and `weight`). Tangent
  matches the face exactly at the fit points; between them the seam is bounded at
  0.5 deg (section 12.1) by raising the pole count. On the cone fixture it is
  0.23 deg at 24 poles. The report states the measured seam angle and gap.
- Normal needs a planar section; a straight section is refused.
- `solid` (the default) needs closed sections and planar end sections for the caps.
  Open sections need `solid: false`.
- `guides` run through the SM-21 Gordon engine. They need open sections, and they
  cannot be combined with `start`/`end`, `solid`, `ruled`, `closed`, `max_degree` or
  `normalize`.
- `ruled`, `closed`, `max_degree`, `normalize` and `samples` do not apply with
  conditions; those reach Part::Loft only on a plain loft.
- No GUI options yet (SM-46). The facade path is verified headless only; the foamcad
  MCP server did not connect in this session, so live MCP verification is pending.

## ISSUE-48: OPEN — CAD.SWEEP modes and scale/twist laws scope (SM-23)

- `mode` `corrected`/`frenet` (and plain, `sections`, `path_edges`) stay on stock
  Part::Sweep. `fixed`, `binormal` and `auxiliary` go through a `SweepFeature`
  over OCCT MakePipeShell.
- `scale`/`twist` laws are built in-house (spike SM-23a). They are fitted, not exact:
  stations are added until every checked section is within `tolerance` (default
  0.01 mm), and the report gives the station count and the measured deviation.
  Corrected/Frenet frames along a curved path need about 60 stations (about 10 s);
  fixed/binormal need about 20 (under 1 s).
- A law needs one profile and a tangent-continuous path (corners over 0.5 deg are
  refused), and does not take `transition`. A twist turns the profile about the
  path's start tangent, carried along the frame.
- A law sweep that stays above tolerance, or self-intersects, fails loudly instead
  of committing a shape that is off.
- No GUI options yet (SM-62). The facade path is verified headless only; the foamcad
  MCP server did not connect in this session, so live MCP verification is pending.

## ISSUE-49: OPEN — CAD.SURFACE.BLEND scope (SM-24)

- The blend is a Hermite pole-row skin built in-house (spike SM-24a). Stations
  along the edges fix the cross-boundary pole rows from the support faces'
  tangent plane (G1) and normal curvature (G2). Stations double from 9 up to 257
  until SM-30 passes on both seams. The op refuses if it cannot pass.
- G1/G2 are met to the section 12.1 tolerances (G0 0.01 mm, G1 0.5 deg, G2 1e-5 /mm
  or 1 %) by sampling, not exactly. The report and the read-only `Achieved` and
  `Stations` properties give what was measured.
- Each side is one open edge of its support face. Edge chains and closed edges are
  refused; split a closed edge first. A solid edge shared by two faces needs
  `first_face`/`second_face`.
- The blend is not checked for self-intersection. With high tensions or a twisted
  pairing it can fold, and SM-30 does not detect that.
- No GUI yet (SM-40s). The facade path is verified headless only. The foamcad MCP
  server did not connect in this session, so live MCP verification is pending.

## ISSUE-50: OPEN — CAD.SURFACE.EXTEND / TRIM / OFFSET / THICKEN scope (SM-25)

- Routes come from spike SM-25a (`Plan/artifacts/surface-modeling-20261001/sm25a/DECISION.md`).
  `Part::Thickness` is not used: it returned null on every open face and shell.
- EXTEND works only across an outer edge that is an iso line at the face's
  parameter bound, on a face whose outer boundary is its parameter rectangle.
  Holes are kept. Trimmed outer boundaries, seams, periodic overlap and analytic
  surfaces past their natural bound are refused. The length is measured across
  the edge at its midpoint; elsewhere the width varies with the parameterisation
  (reported as `width_min_mm`/`width_max_mm`).
- THICKEN wedges are lofted between stations along each convex shared edge, so
  on a curved edge they are exact only at the stations. Verification bounds the
  error: one valid solid, every part contained, far skin within tolerance.
- Verification no longer costs a boolean `common` per slab and wedge (fix round 2): the volume of the result is
  checked against the volume of its parts (a lost or doubled part shows in milliseconds); a boolean remains only for
  at most 12 concave-edge overlaps and, on a solid across the source, for the slab pairs that meet across the source.
  A 200-face skin costs 11-16 s at 100 % CPU load (the OCCT thick solid takes 0.1 s; the far-skin check 7 s).
- There is no global self-intersection search. An offset past a radius of
  curvature is refused. Other folds are caught only when they show as an
  invalid shape, lost material or far-skin error.
- OFFSET verification is one-sided (skin to source). A skin that misses part
  of the source but is everywhere at the distance would pass, so the piece
  count is also checked.
- TRIM picks pieces by stored absolute points. If a tool moves enough that a
  point lands in another piece, the recompute keeps or discards that piece.
- No GUI yet (SM-40s). The facade path is verified headless only. The foamcad
  MCP server did not connect in this session, so live MCP verification is
  pending.
- THICKEN after T2 and the defect round (2026-10-13; evidence in
  `Plan/artifacts/thicken-t2-20261013/`). The T0 defects are in
  `Plan/artifacts/thicken-test-20261013/DEFECTS.md`; the plan is
  `Plan/SURFACE-THICKEN-PARITY-PLAN-20261013.md`. THICKEN now has a First and a Second
  Offset (`offset1`, `offset2`, `reverse`) with a Qt panel, two drag handles, double-click
  re-edit and MCP/GUI parity; `thickness`/`side` stay as the legacy form and old documents
  recompute unchanged. Fixed: BUG-278, 281..287, 289..297. In part: BUG-279 (2 ill-posed
  box-corner cases stay refused, typed: proven ill-posed, a 1000 mm slab into a 10 mm box corner has its far end 990.013 mm
  from the neighbouring faces, `Test/test_thicken_t3_native.py`) and BUG-288 (below).
  Pinned by `Test/test_surface_thicken_{native,offsets_native,legacy_native,defects_native,spec}.py`,
  `Test/mcp_thicken_t2_check.py` and `Test/surface_thicken_gui_check.py`.
- THICKEN (a) fixed in fix round 2 (`Plan/artifacts/thicken-w2-20261013/fix-round-2/topology/STATUS.md`): the cause
  was not the seam but a C0 knot (an interior knot of multiplicity >= degree, i.e. every rational circle: a cylinder
  after `transformGeometry`/`toNurbs`), which OCCT's offset refuses on any patch of such a surface. THICKEN now cuts a
  B-spline face along its C0 knot lines, re-bases each piece on its own segment of the surface and thickens the pieces
  as one shared-edge selection (`thicken_topology.split_c0`; report `c0_pieces`). A smooth closed B-spline face (a
  periodic loft) never needed it. THICKEN still open: (b) Large freeform skins (T3, `Plan/artifacts/thicken-w2-20261013/fix-round-2/t3-robust/STATUS.md`): the
  route ladder is thick solid, slabs and wedges, closed shell; a solid across the source adds a halves route (two
  verified one-sided solids, fused). The 45-face airliner skin thickens one-sided and symmetric up to 0.56 mm
  (0.28 mm each side; the halves route, 25-34 s at 70 % CPU load). It is refused as a fold when either side
  passes the 0.2813 mm radius of curvature at the nose (reverse 0.3 mm or more, symmetric 0.6 mm or more): the
  fold is real (offset points at s = -0.3 mm lie 0.2815 mm from the source), and no solid of uniform thickness
  along the normals exists there. A solid across the source has a 60 s time budget (one-sided: 30 s); an OCCT call cannot be
  interrupted, so a refusal can overrun by one call (BUG-288). A 196/200-face skin takes 11-16 s. Measured limit of
  the airliner symmetric case (fix round 3, `Plan/artifacts/thicken-w2-20261013/fix-round-3/r3-t3/STATUS.md`): the
  thick solid's far skin is now checked before its reference parts are built, which saves the 1-5 s the failed
  attempt wasted; t = 0.5 takes 28-29 s at 56-79 % CPU load (31.2 s before), so the 30 s one-sided budget is met only
  with headroom of about 1 s, and the symmetric case rests on the 60 s straddle budget. The remaining cost is
  the three far-skin checks (7 s of `distToShape`), the volume figures (`toNurbs`, 3.5 s) and the halves fuse (4.8 s).
  BUG-279 (box corner thickened deeper than the face size, e.g. a 10 mm corner by 50-1000 mm) is ill-posed and stays
  refused: the far end of one face's slab lies at distance sqrt((s-a)^2+(a/2)^2) from the neighbouring face, not s,
  so no solid is both the per-face sweep and at uniform distance from the whole source (deficit about a = 10 mm
  against the 0.01 mm tolerance); the refusal names the far skin and the facade types it INVALID_GEOMETRY. (c) `Shape.Volume`, `Face.Area` and `isInside` are unreliable on
  faces with long B-spline boundaries and on thin B-spline skins (BUG-287, BUG-133); THICKEN
  reports the adaptive `volume_mm3`. **Fixed 2026-10-15 (BUG-312, volume agent, round 2):** the output's own
  `Shape.Volume` is now right on offset skins: `foamcad/cad/thicken_finish.py` refits each
  `Part::GeomOffsetSurface` skin as a B-spline over the basis surface's (u, v) (`offset_fit.py`, deviation
  <= 0.1 x tolerance), cuts B-spline edges at their knots, and keeps the result only if it is one valid solid, its
  adaptive volume is unchanged (2e-5) and `Shape.Volume` is at least twice as near (Porsche roof: 2.2 % -> 0.01 %;
  if the knot cut fails the refit alone is kept, 0.2 %). `raw_volume_mm3` is that `Shape.Volume`; the report's `shape_volume` says what was done.
  **Trigger (fix round 3, r3-volume):** the finish runs only when the solid has a `Part::GeomOffsetSurface` skin and its
  `Shape.Volume` is more than 0.1 % off the adaptive volume, and never for a live preview (`geometry_preview` runs inside
  `thicken_finish.preview()`; the commit refits). The acceptance check is unchanged (adaptive volume unchanged within
  2e-5 and `Shape.Volume` at least twice as near). The refit solve is banded (the SVD's BLAS threads spun under load:
  one 2 mm reverse roof finish took 433 s, now 13-50 s). The roof commit still pays 13-30 s idle-to-loaded, of which
  the adaptive re-check of the finished solid is 4-10 s. **Still limited (BUG-299, proven):** a planar face with a long wiggly
  B-spline boundary (the Porsche rear plane, 207 knots) keeps `Shape.Volume` ~0.4 % off whatever is done to its edges
  (cutting at knots, `toNurbs`); only splitting the face itself into ~32 slabs converges, and that changes the
  topology, so it is not done: read `volume_mm3` (or `foamcad.cad.volume.volume`). `Solid.isInside` (BUG-300): product
  decisions now use `foamcad.cad.inside.contains` (a False on a freeform solid is confirmed by the winding number of
  a 0.01 mm tessellation; within about 0.02 mm of the boundary the tessellation cannot decide and OCCT's False stands;
  two sites that probe a face or a bounding box are unchanged). Other tools that read `Shape.Volume`/`isInside` of a face with a long edge can still be off. (d) Thickness at or below the tolerance is
  refused (BUG-286); lower the tolerance.
- THICKEN `walls=direction` (T4, `Plan/artifacts/thicken-w2-20261013/t4-walls/DESIGN.md`):
  `wall_direction` is the normal of the wall plane. Every free edge lying in a plane perpendicular to it
  gets a flush planar wall; the skins are carried past the edge with CAD.SURFACE.EXTEND's exact
  extension and cut at the plane. Limits: (a) a wall edge whose face is TRIMMED there (not an iso line of its surface) is
  continued on its own surface (plane, cylinder, cone, sphere, torus, B-spline or Bezier patch) when the face is
  exactly that surface on one side of the plane (a sphere cut at y = 0, a B-spline patch cut by an oblique plane); its
  other planar boundary edges (a second trimming plane) bound the continuation. A face trimmed elsewhere by a
  non-planar curve, a hole boundary and a patch whose surface ends before the wall plane are refused with "extend it first (CAD.SURFACE.EXTEND) or use
  walls=normal" whenever the normal wall is not already flush (it is flush, and accepted, when the surface
  normal lies in the plane, as at a symmetry plane). The carry grows until every skin reaches beyond the
  plane (an inward skin on a curved face needs more than the flat estimate) and refuses after 10x. (b) Free edges that are not
  planar-in-a-plane-perpendicular-to-the-direction keep their normal walls; when NO edge is, the call is
  refused (INVALID_INPUT, the free edges and the direction named). (c) A direction within 15
  degrees of the surface normal at the boundary is refused (the skin would need an extension of 3.7 x
  the thickness or more). (d) Curved corners are proven (fix round 2): a sphere lune (one face and two faces) with walls at two
  planes, two zones with walls at opposite planes, a sphere cut by two planes (an oblique wall plus a symmetry plane,
  mirrored about both), a quarter-torus patch. `wall_direction` is one direction, so of two walls with different
  normals one is cut flush and the other is flush by its normals lying in its symmetry plane.
  (e) CAD.SURFACE.SYMMETRIC takes a Thicken half model: give the Thicken object (or its faces); its
  faces on the mirror plane are the cut wall and are dropped, the skins are mirrored exactly as they are
  (no pole is moved) and the result is one solid of twice the half volume (checked to 1e-4). The seam is
  measured (SM-30), so `continuity` must be one the half already meets: a half that leaves the plane
  obliquely closes at G0 (a crease) and is refused at the default G2, with the measurement; a half whose
  normals lie in the plane (a half cylinder) closes at G2. (f) A face with a pole (a degenerate edge, a hemisphere about its axis, a revolved profile)
  thickens (fix round 2, BUG-308): OCCT offsets it as a closed shell, which is now taken as the solid. Inward past
  the radius is still the fold refusal, and a cone apex folds inward (its curvature is unbounded).
- THICKEN `result=add|cut` (T5, `Plan/artifacts/thicken-w2-20261013/t5-result/DESIGN.md`): the Thicken is
  a hidden `<name>_Thicken` and the feature is a stock Part::MultiFuse / Part::Cut called `name` on
  `target` (the CAD.POCKET pattern, through `handlers._boolean` so the BUG-093/056/092/219/220 guards
  apply). Limits: (a) `ctx.created` is [tool, result]; the report's `feature` names the result.
  (b) A cut that removes nothing, an add that leaves a separate solid, and an add of a thickened solid
  lying wholly inside the target are refused (clean rollback), where CATIA would silently produce a no-op
  or two bodies. (c) The Thicken panel opens from a double-click on the result in the tree or the 3D view
  (event filters, since a stock Part boolean has no Python view provider). It shows Result and Target as
  well as the offsets; changing them rebuilds the feature in one undo step (`replace`), refused when other
  features are built on the result. The live preview while editing shows the Thicken alone, the result is
  hidden until the panel closes. (d) `target` may be any visible solid; a `PartDesign::Body` target works
  (fix round 2: the result is one Part::MultiFuse / Part::Cut beside the Body, one undo step, recomputes when the
  pad changes; `Test/test_surface_thicken_faces_r2_native.py` ResultIntoBody, GUI `surface_thicken_result_gui_check.py`).
  (e) Freeform targets: the airliner and Porsche-roof skins thickened, then added / cut, give consistent adaptive
  volumes (`ResultWithFreeformTool`); `Shape.Volume` on such a result is unreliable (BUG-287/312), use `foamcad.cad.volume`.
- THICKEN `face_offsets` (T6, `Plan/artifacts/thicken-w2-20261013/t6-faces/DESIGN.md`, logic in
  `foamcad/cad/thicken_faces.py`): a mapping `'Obj.FaceN' -> [offset1, offset2]`; faces not listed use
  `offset1`/`offset2`. Where two faces with different pairs share an edge the solid STEPS (a wall on the
  bisector of the two normals at a convex edge, a plain step at a flat one); there is no ramp. Limits:
  (a) A convex corner whose faces have unequal pairs is built (fix round 2): each face owns a spherical
  Voronoi cell of the corner's blend; exact against 400 sum b + 20 pi/4 sum b^2 + pi/18 sum b^3 on a box corner and a
  0-mismatch membership oracle on a pyramid (`ConvexCornerUnequalReaches`). (b) Faces that share an edge but whose
  spans overlap by no more than the tolerance (face 1 only above, face 2 only below) are refused: the
  result would be two solids touching along a line. (c) `walls=direction` and the legacy `thickness` / `side` are
  accepted with `face_offsets` (per-face skins carried through the wall cut and the checks); the per-face route does
  not use the T3 thick-solid fallback ladder. (d) The run-time
  check trusts the step-wall exemption (a skin sample whose nearest source point lies on a source edge,
  inside the reach span, is not judged); a wrong wall would pass it. (e) Large skins use the uniform-plus-local
  route (`thicken_faces.LOCAL_FROM` = 24 faces, the modal pair on at least half the faces, no negative offsets): the whole
  skin is thickened uniformly, the changed faces' pieces are cut out and fused back, and only the neighbourhood of
  the pieces is verified. Timed on the 196-face tile skin (fix-round-3/r3-faces/STATUS.md; uniform 16.5 s):
  changed faces 3 / 28 / 98 take 49 s / 197 s / 554 s by the local route (machine 30-50 % CPU), a valid solid
  with the far skin within 1e-13 mm; forced onto the slab route (`LOCAL_FROM` = 10**9) the same 3 and 28 cases are
  REFUSED after 415 s and 427 s ("the 30 s time limit was hit while checking the fuse") and the 98 case builds in
  885 s (machine at 100 %), the same volume 15109.3 mm3. So the local route is the faster one at every changed-face
  count measured and is used whenever its plan exists. The plan needs the uniform thicken of the whole skin to verify
  inside the 30 s budget (16-23 s idle): on a machine at 100 % CPU it took 112 s, missed the budget, the plan was
  dropped and the 3, 28 and 98 cases ran the slab route instead (3 changed: refused after 822 s; 98 changed: built in
  1382 s). A dropped plan is now reported ("local_route_dropped" in the report, and in a refusal's text). The cases
  above 28 changed faces stay slow (minutes) and none is refused by a rule of ours.
  The slab route (skins under 24 faces, a changed pair that is not the majority, negative offsets)
  can still fail in OCCT when a wedge loft meets a near-tangent long B-spline edge (BUG-317 cause); that is now a
  typed refusal "wedge between face N and face M at the shared edge, edge centre (x, y, z), could not be built (...)"
  (INVALID_GEOMETRY), where it was the raw StdFail_NotDone text.
  (f) The Thicken panel's faces table is in mm and is shown for two or more picked faces; a row follows
  First / Second Offset until its cell is edited. Pinned by `Test/test_surface_thicken_faces{,_native}.py`
  and `Test/surface_thicken_faces_gui_check.py`.

## ISSUE-51: OPEN — CAD.SURFACE.SEW scope (SM-26)

- Behaviour comes from spike SM-26a (`Plan/artifacts/surface-modeling-20261001/sm26a/DECISION.md`).
  The tolerance is the only bound. Sewing closes every gap at or below it,
  and that includes a designed gap: a 0.05 mm slot sewn at 0.1 mm is closed.
  The op cannot tell design from defect. It reports every bridged gap with its
  place and measured width and warns, and the user lowers the tolerance to
  keep a gap.
- A free edge's `gap_mm` is the largest sampled distance to the nearest other
  face's edges. For an opening it is the distance across the opening, not a
  partner edge. Sewing never fills an opening; use CAD.SURFACE.FILL.
- Non-manifold detection covers a third face on a shared edge (a free edge
  lying on a shared one) and edges used more than twice. It does not search
  for self-intersecting faces.
- `heal` is the PREP stack capped at the tolerance. It removes small faces and
  edges and closes wire gaps below the tolerance. The surface may move by up
  to the tolerance, and it is measured and reported. Without `heal`, a lost
  face is refused.
- The deviation is sampled (5 x 5 per face, both directions), not a true
  Hausdorff distance.
- On a closed shell the outward check is one far point. A self-intersecting
  shell could pass it.
- The GUI panel has Tolerance, Solid and Heal. The report (bridged / free /
  non-manifold locations) is not drawn in the viewport yet (SM-40s). It is
  verified headless only. The foamcad MCP server did not connect in this
  session, so live MCP verification is pending.

## ISSUE-52: OPEN — CAD.SURFACE.MATCH scope (SM-27)

- Route from spike SM-27a (`Plan/artifacts/surface-modeling-20261001/sm27a/DECISION.md`):
  a least-squares re-fit of the target's first `order + 1` pole rows at the
  seam, with mid-span knot insertion until SM-30 passes (at most 6 rounds).
  G0/G1/G2 are met to the section 12.1 tolerances by SM-30 sampling
  (33 stations, 4 adaptive levels), not proven exact.
- Targets must be non-rational, non-periodic, untrimmed B-spline faces
  (other untrimmed faces are converted first). A rational face (a cylinder,
  any conic), a periodic face or a trimmed face is refused.
- The target side must start within 1 mm of the reference. The match pulls it
  onto the reference; it does not bridge a larger gap (use CAD.SURFACE.BLEND).
- G2 at a steep approach angle can move the surface several mm (8.1 mm for a
  25° fairing on a fuselage). `max_deformation` caps it; the movement is
  always reported.
- A locked side keeps its `order + 1` pole columns exactly. When the lock is
  incompatible with the requested continuity at a corner, the match is
  refused with the conflict in mm and SM-30's worst point; it never returns a
  part-matched surface. A grid must be matched seam by seam in an order that
  leaves each corner's later sides free (see the decision).
- The deformation and side shifts are sampled on a 25 x 25 grid.
- No GUI tool yet; it is facade/headless only. The foamcad MCP server did not
  connect in this session, so live MCP verification is pending.

## ISSUE-53: OPEN — DIRECT.REPLACE_FACE.NURBS certified classes (SM-28)

- ADR-RG7-001 (`Plan/decisions/ADR-RG7-001-nurbs-replace-face.md`) certifies
  only untrimmed, one-wire faces whose surface types convert exactly to
  B-splines and whose weights match up to a common factor. Anything else
  (trimmed faces, holes, offset surfaces, non-rational against rational) is
  refused. The fallback is the native Surface workbench.
- The bound pairs points by parameter. Two faces with the same shape but
  different parametrisations get a sound but loose bound (1.98 mm against a
  sampled 0.76 mm in the spike). A network patch built on the original's
  boundary curves can still be refused under a tight `max_deviation`.
- Agent runs are `review_required`: they commit and are flagged.
- GUI: Replace ▸ Replace NURBS. It has unit coverage and wiring tests, but has
  not yet been driven through `gui_evidence.py` in a live session.


## ISSUE-54: OPEN — Zebra / isophote display limits (SM-31)

- The stripes are drawn by a GLSL fragment shader (`Gui/zebra.py`). Coin skips
  the program on an OpenGL context without GLSL (for example some remote
  desktop drivers), and the faces then shade as usual with no stripes and no
  error.
- The shader uses the interpolated vertex normals that Part's tessellation
  sends. Stripes are evaluated per pixel, but on a coarse tessellation the
  normals themselves are approximate. Lower the shape's angular deflection
  for a finer judgement. On the SM-70 992 exterior the default tessellation
  made the stripes step at the facets; Deviation 0.02 and AngularDeflection
  2 deg gave smooth stripes (`Plan/artifacts/surface-modeling-20261001/sm70/zebra/*_fine.png`).
  Those smooth stripes still form closed islands across the 992 patches:
  that is the surface undulating, not a display limit (BUG-174).
  2026-10-05: a monotone C1 parameter map in the network rebuild cut iso-line
  wiggles from 1053 to 802; the islands remain, because they come from the
  5 mm hand-authored reference tables. 2026-10-06: ADR-SM-002 accepted;
  BUG-174 closed. Wiggles and energy are a regression gate; the islands are
  a documented limit of the design data until a finer reference exists.
- Fixed (BUG-190, 2026-10-04): world-axis stripes stayed tied to the old
  camera after a switch between orthographic and perspective. The rotation is
  now bound again to the new camera node (`Test/zebra_gui_check.py`).
- The shader sets every fragment's grey level and ignores the face colour, so
  a striped face is not expected to show its selection or preselection
  highlight colour. This follows from the shader; it has not been checked
  in a live session.
- `view_capture` with `display: "zebra"` has since been driven over a live
  MCP session: the stdio MCP server attached to the built GUI
  (`Test/mcp_live_matrix_gui_check.py`, 2026-10-04) and the Gate P3 seam
  check (`Plan/artifacts/surface-modeling-20261004-p3/run8.evidence.json`,
  99/0, GUI and MCP captures agree on every labeled P2 seam).

## ISSUE-55: OPEN — Curvature map and comb display limits (SM-32)

- Each tessellation vertex is projected to its face's surface in Python
  (`Surface.parameter`, then `curvatureAt`). That is quick on test bodies
  (about 4000 vertices per sphere) but can take seconds on a large model; the
  options panel previews on every change.
- The colour is per vertex of Part's own triangles, so on a coarse
  tessellation a narrow curvature peak between vertices is not shown. Lower
  the shape's deviation for a finer map. `CAD.CURVATURE` grid extremes have
  the same limit between grid points.
- The legend (quantity, values at blue/green/red, comb scale) is text in the
  options panel and in the `view_capture` result; there is no colour bar in
  the 3D view.
- The map is drawn over the faces at the same depth, so the selection and
  preselection highlight of a mapped face is expected to be hidden under it.
  Picking itself goes through (the overlay is unpickable; checked).
- Combs with no edge selected comb every edge of every mapped body, seams
  and cap circles included; on a busy model select the edges to comb.
- `view_capture` with `display: "curvature"` is checked in the live GUI
  harness (`Test/curvature_map_gui_check.py`), but has not been driven over a
  live MCP session, because the foamcad MCP server failed to connect on
  2026-10-02.

## ISSUE-56: OPEN — Sketch at Station limits (SM-43)

- A station on a straight edge (`"Box.Edge9"`) is attached by its edge name,
  so it has the same topological-naming limit as `support_face`: a model
  change that renumbers the edges moves the sketch to another edge. A datum
  line or an origin axis station has no such limit.
- The offset runs from the edge's start in its own parameter order and along
  its own direction, which is not always the end a user would call the
  start. The preview clip plane shows where it is before Done; a negative
  offset goes the other way.
- The agent-session recorder does not link `station=` (its nested `axis` is
  not one of the `REFERENCES` forms in `foamcad/facade/params.py`), so a
  recorded step replays with the axis name as written. The attached sketch
  itself follows its line in the model.
- The section preview uses the view's single clip plane: a clip plane the
  user turned on with Std_ToggleClipPlane is replaced while the tool is open
  and is off afterwards.
- The offset field's generic in-canvas drag handle has not been checked for
  this tool; typing the offset is checked (`Test/sketch_station_gui_check.py`).
- Not yet driven over a live MCP session (the foamcad MCP server failed to
  connect on 2026-10-02/03).

## ISSUE-57: OPEN — Image underlay limits (SM-42)

- The plan places the button on an "Insert" tab; FoamCAD has none, so Image
  Underlay sits in File › Import with Edit Underlay in its menu.
- Only XY, XZ and YZ planes at an offset are offered; an underlay on an
  arbitrary plane or face needs its Placement edited by hand (and then an
  edit without `plane` keeps that rotation).
- The two-point scale picks are rays onto the underlay's plane, not snapped
  to anything in the picture; accuracy is what the user clicks. The picks
  are view-only and not undoable on their own (a third click restarts).
- Lock is FoamCAD's own (`UnderlayLocked`): it makes the picture
  unselectable and the placement read-only in the property editor, and the
  op refuses moves. Placement can still be changed by a plain Python script
  that ignores the flag.
- The picture's pixel size is read only from PNG, JPEG and BMP headers;
  another format needs both width and height.
- Not yet driven over a live MCP session (the foamcad MCP server failed to
  connect on 2026-10-02/03).

## ISSUE-58: OPEN — Surface tab limits (SM-46)

- The Surface tools take their input from the selection made before the
  button and from typed panel values. There are no in-canvas handles of
  their own yet: Edit Curve › Move poles takes typed pole numbers and an
  offset (in-canvas pole dragging is SM-40). Loft, Sweep, Fill, Network and
  Blend Surface are armed list tools (SM-41, ISSUE-60); the other tools,
  with nothing selected, arm the generic pick mode or name what to pick.
- In-canvas handles (SM-45): Offset, Thicken and Extend drag their distance;
  Blend Curve and Blend Surface drag each tension, and Loft a weight whose
  end has a condition (one handle length is 0.5). The "Drag:" chooser
  switches between them. No tolerance gets a handle
  (`Test/surface_options_gui_check.py`). Every handle sits at the first
  picked element, not at the end its tension or weight belongs to.
- MCP-only options: Edit Curve's pole-spline form (`poles`, `degree`) and
  Deviation's scan `points` have no panel field; the remaining declared
  keys are set by picks or mapped fields (`test_surface_params`
  `SET_ELSEWHERE` lists each with where it comes from).
- Edit Curve refuses a spline through linked vertices (it follows them);
  the message says to move the vertices or recreate the curve from points.
- ~~Network › Coons needs boundary edges of degree 3 or more (BUG-136)~~; fixed
  2026-10-05, coons accepts lines and arcs. The panel defaults to Stretch.
- Sew, Curvature, Zebra Stripes and Curvature Map moved onto the tab
  unchanged; the Surface tab check only confirms their buttons are there,
  their own checks cover the tools. Loft, Sweep and Fill were then rebuilt
  as armed list tools (SM-41).
- The ribbon still overflows 1600 px on Design (1885 px), Sketch and
  Assembly (DR-004) and three other ribbon chrome checks regressed since 2026-09-23 (BUG-144, not caused by SM-46); the Surface tab fits.
  Fixed: on the 2026-10-05 build `ribbon_chrome_probe.py` passes 9/0, every tab
  fits a 1600 px window (BUG-144).
- Not yet driven over a live MCP session (the foamcad MCP server failed to
  connect on 2026-10-02/03).

## ISSUE-60: OPEN — Armed list tool limits (SM-41)

- Loft, Sweep, Fill, Network and Blend Surface open with or without a
  selection; canvas picks land on the active list (the radio above it).
  A full list hands on to the next one, but a list without a limit does
  not: Sweep's Profiles keeps taking bodies, so click Path before picking
  the path (a selection made before the button is split for you).
- Lists are reordered with Up / Down / drag and pruned with Remove / Delete
  or by unselecting in the canvas. Clicking a listed item again is ignored
  (it cannot be told apart from the highlight being restored).
- Canvas chips: Loft start/end condition and weight (plain loft only, not
  with guides), Fill continuity per edge, Blend continuity and tension. They
  hide when their anchor leaves the view and can be dragged aside. Blend
  tensions and Loft weights also have a 3D drag handle (SM-45).
- Fill's support face is chosen per row in the panel only (no chip).
- Not yet driven over a live MCP session (the foamcad MCP server failed to
  connect on 2026-10-02/03).

## ISSUE-59: OPEN — In-canvas pole editing limits (SM-40)

- Edit Curve has no symmetry plane; only Edit Surface mirrors a pole onto
  its partner.
- Poles are edited on untrimmed B-spline patches and splines only; a
  trimmed face is refused (convert or rebuild it first).
- When the edited source is changed later so its pole grid differs
  (degree, knots or pole count), the edit's recompute refuses with the old
  and new grids rather than moving the wrong poles; redo the edit.
- Done with no drag and no typed move does not close the panel; it shows
  "drag a pole, or pick poles and type a move".
- Drags move poles in the view plane, along X / Y / Z or along each pole's
  normal; there is no snapping to other geometry.
- Not yet driven over a live MCP session (the foamcad MCP server failed to
  connect on 2026-10-02/03).

## ISSUE-61: OPEN — Symmetric modelling limits (SM-44)

- The mirror plane is a global XY, XZ or YZ plane through the origin; there
  is no offset or picked datum plane yet. Move the half, or use CAD.MIRROR
  plus CAD.SURFACE.MATCH and CAD.SURFACE.SEW.
- A centreline face must be an untrimmed, non-rational, non-periodic
  B-spline whose seam lies on one iso boundary (u0, u1, v0 or v1). Planar
  faces pass unchanged. Anything else is refused with "split it there" or
  the reason.
- The constraint moves the two pole rows at the seam. A row end is a corner
  pole of the side boundaries too, so another face of the half built on the
  old boundary (a cap, a neighbouring patch) may no longer meet it. Sewing
  then reports free edges. A half already square to the plane moves no pole.
- G2 is not imposed separately: once G1 holds, the mirror image matches the
  curvature across the seam, and the SM-30 judge measures it at sample
  stations, not exactly.
- Locks apply the same sides to every centreline face.
- Not yet driven over a live MCP session (the foamcad MCP server failed to
  connect on 2026-10-03).

## ISSUE-62: RESOLVED (working tree, 2026-10-05) — Filling from several edges of one polyline (BUG-182)

- Stock `Surface::Filling` makes an unorientable face when three or more
  boundaries are edges of one `Part::Polygon` (seen 2026-10-04 on a planar
  rectangle). `CAD.SURFACE.FILL` refuses the result (INVALID_SHAPE) and keeps
  the revision. Create one line object per boundary edge instead.
- Fixed 2026-10-05 (not committed): OCCT `BRepFill_Filling::BuildWires` drops
  an edge joined through a shared vertex. `CAD.SURFACE.FILL` now gives each
  boundary edge at a shared joint its own parametric copy (`filling.BoundaryCopy`),
  so the mixed-polyline fill is valid and stays valid after edit and reopen
  (`Test/surface_filling_native_check.py`,
  `Plan/artifacts/surface-modeling-20261001/bugfix-20261005/fill/`).
- Also 2026-10-05 (BUG-183): an unrequested degree-3 G0 fill that overshoots its
  boundary box by more than 1 % of the diagonal is rebuilt at degree 2; the
  report's `degree_source` says so. **Still limited (BUG-209):** at degree 2 the
  corners of curved loops miss by 0.02–0.2 mm; the op warns.
- 2026-10-05 (BUG-209): the miss came from the B-spline approximation budget
  (9 segments, degree 8), not the degree-2 plate. The retry widens the budget
  until the boundary gap is within tolerance (`surface_filling_native_check`
  48 pass / 0 fail from src). The six-sided loop bowed 1 mm still misses by
  0.20 mm: no budget up to 100 segments, degree 14 meets 0.01 mm, so the
  stock budget is kept and the op warns.

## ISSUE-(number pending): OPEN — Document save limits (BUG-224, 225, 226, 242, 243; fix round 1, 2026-10-12)

- **Path length (BUG-224/225).** Windows refuses paths of 260 UTF-16 units or
  more unless the process declares long-path support *and* the system
  setting `LongPathsEnabled` is on. `FoamCAD.exe` and `FoamCADCmd.exe` now
  declare it (`src/Main/longpathaware.manifest`), so with the setting on the
  limit goes away. With it off: the temporary save name now costs 9
  characters instead of 37, so a first save works up to 250 characters; a
  re-save makes a `X.<timestamp>.FCBak` backup 16 characters longer than the
  file, which fails beyond 243 characters (FoamCAD logs "Cannot rename
  project file to backup file" and saves without the backup) -- these numbers
  follow from the code and await the post-build probe. A path that is
  too long now says so ("the path is N characters; Windows allows 259 ..."),
  and a non-ASCII path no longer surfaces as `UnicodeDecodeError`.
- **Extension (BUG-226).** Stock `Document.saveAs` appends `.FCStd` to a name
  without it (`CheckExtension` preference, a deliberate FoamCAD safeguard):
  `CON` is written as `CON.FCStd`, `x.FCStd.` as `x.FCStd.FCStd`. Kept as
  stock. The agent/MCP `save` call refuses such paths up front and now also
  refuses a save that landed under a different name than requested.
- **Undo depth (BUG-242).** FoamCAD's default is 100 steps (FoamCAD's is 20):
  `foamcad/support/defaults.py` seeds the stock `MaxUndoSize` preference once
  (profile revision r8) when the profile has no value; a value already stored
  always wins, including a 20 that an earlier Preferences OK wrote. It is set
  in Edit > Preferences > General > Document > "Maximum undo/redo steps"
  (up to 10000), and headless/agent documents follow the same preference
  (`Document.MaxUndoStackSize` binding) when the Facade turns undo on for them.
  A script that turns undo on itself keeps the core's 20 unless it sets
  `MaxUndoStackSize`. Every step keeps its transaction in memory.
- **Revision history memory (BUG-243).** The facade keeps every revision for
  the life of the session (immutable history, by design). Since fix round 3
  a branch shares its parent's inventory entries copy-on-write instead of
  deep-copying them: 10.8 -> 4.6 KB of Python memory per commit in the
  20-body ET-24 loop (`Plan/artifacts/fix-round-3-20261013/core-fixes/`).
  Growth is still linear: bounding it needs a retention policy for old
  revisions (deferred, owner decision BUG-243 option (b)).

## ISSUE-(number pending): PARTLY FIXED — Facade input limits and refusal codes (BUG-227..231; fix round 1, 2026-10-12)

What `foamcad/facade/params.py` now enforces before any handler runs, for every
caller (GUI, MCP, CLI):

- **Model-size limit:** any length Quantity, anywhere in a request (nested lists
  and dicts included, after unit conversion), must be within +/-1e7 mm (10 km,
  `MAX_LENGTH_MM`). A double still resolves a 1e7 mm coordinate to ~2e-9 mm,
  50x finer than OCCT's `Precision::Confusion` (1e-7 mm), and 10 km covers the
  largest CFD far field FoamCAD prepares. Tolerances share the bound; there is
  no tighter tolerance-to-model check, so a 1 km heal tolerance is still
  admitted. Angles, areas, volumes and bare numbers in vectors are not bounded.
- **Typed keys (`params.KINDS`):** `tools/targets/objects/bodies/around/obstacles`
  take an object name or a list of names; `name/label/region_name/...` take a
  string of at most 255 characters (`MAX_NAME_LENGTH`; None is refused);
  `description` takes any string; `faces/edges` take a 1-based index or a list.
  The MCP `input_schema` publishes these types; every other key is still `{}`
  until the MCP plan's P1 spec table types it, and an untyped key (`position`,
  `members`, `axis`, `base`, flags) still reaches the handler unchecked.
- **Refusal codes:** `CommandResult.error_code` carries INVALID_INPUT for every
  pre-handler refusal and for handler errors marked as input errors (UnitError,
  `_require` helpers, `params.input_error`), and for a raw TypeError/KeyError/
  IndexError/ValueError escaping a handler (its message is then
  prefixed with the op and the exception type). AttributeError is excluded:
  it is as often FoamCAD's own defect and must not read as the caller's fault. UNSUPPORTED_OPERATION covers an
  unknown, out-of-scope or not-permitted op. Every other handler refusal is
  still reported as INVALID_GEOMETRY by the session: in ET-22 after this change,
  4,877 refusals (was 27,642), a long tail of handler-worded input refusals
  ("requires walls=", "plane must be XY, XZ or YZ") mixed with real geometry
  failures. Path forward: mark each with `input_error(...)`, or let P1's schema
  refuse them first. Evidence: `Plan/artifacts/fix-round-1-20261012/mcp-validation/`.

## ISSUE-(number pending): PARTLY FIXED — Refine merges B-spline faces across a surface seam (BUG-219; fix round 1, 2026-10-12)

**Status:** fixed for CAD.BOOLEAN.FUSE/CUT/COMMON at commit time; open elsewhere · **Severity:** high · **Area:**
`foamcad/cad/handlers.py` (`_refine_left_surface`), FoamCAD core `src/Mod/Part/App/modelRefine.cpp`
(`FaceTypedBSpline::buildFace`) · **Found:** ET-03, 2026-10-07

### Symptom

A refined boolean on freeform operands is a valid solid with the wrong volume: Porsche BODY_OML common
143.29e6 mm3 instead of 209.39e6. Nothing is invalid, so the BUG-092 fallback never fired.

### Root cause

Part's face uniter (`ModelRefine`, used by every `Refine` property and by `Shape.removeSplitter()`)
merges two B-spline faces on the same surface that meet across the seam of a U-closed, **non-periodic**
surface. The merged face is rebuilt from the union boundary on the original surface, so its parameter
range runs past the last knot (BODY_OML: u 0.735..1.265 on a surface bounded 0..1) and lies on the
surface's extrapolation. OCCT's own `ShapeUpgrade_UnifySameDomain` does not merge them and keeps the
volume. Evidence: `Plan/artifacts/fix-round-1-20261012/boolean-219/` (probe_faces.json,
probe_uvbounds.json).

### Resolution (facade booleans)

After a refined recompute, any B-spline face whose parameter range overruns a non-periodic surface
bound by more than 1e-6 of the span (boolean faces stay below 2e-12 on the Porsche, quadcopter and
airliner models; the bad merges overrun by 0.03-0.3) makes the boolean drop `Refine`, recompute, warn
in the receipt (shown in the Report view and the prompt zone) and record a `boolean_repair` artifact
(strategy `unrefined_off_surface`). The faces either side of the seam stay split. If the unrefined
result has as many such faces, the operands brought them and Refine is kept. Tests:
`Test/test_boolean_refine_volume_native.py`, `Test/boolean_refine_volume_gui_check.py` (live GUI).

### Still open

- Only the user booleans are guarded. Other refine sites (`removeSplitter` in `cad/features.py`,
  `hole.py`, `rolling_fillet.py`, `surface_utils.py`, `direct/`, `cfd/`, `prep/`, and PartDesign's
  Refine) can hit the same merge.
- The check runs when the boolean is committed. A later recompute after an operand edit can make a
  refined boolean merge across a seam without a warning.
- The stored airliner model already carries two such refined booleans (Chk_PylonNacelle_S/P, overrun
  0.033; there the volume moves only 3.8e-8, so the check also drops refine where the change is
  negligible: correct geometry, faces stay split).
- Path forward: fix it once in core, in `FaceTypedBSpline` (do not merge, or reject the built face,
  when it leaves a non-periodic surface's parameter bounds). That needs a C++ rebuild of Part and a
  stated core-patch reason.

## ISSUE-(number pending): PARTLY FIXED — Invalid boolean results are ShapeFix-repaired, non-parametric (BUG-220; fix round 3, 2026-10-13)

When OCCT returns an invalid result (the Porsche BODY_Skin_Closed x BODY_Underside common:
"Unorientable shape"), CAD.BOOLEAN.FUSE/CUT/COMMON and DIRECT.COMBINE.* run ShapeFix on the raw
result. If that gives a valid solid, it is committed as a **non-parametric** `Part::Feature` with the
boolean's name, the raw invalid result is kept hidden as `<name>_Raw`, and the receipt (Report view
in the GUI) warns. A valid result is never touched; an unfixable one is refused as before.

- The repaired body does not update when its operands change; redo the boolean after an edit.
- No sliver filter (BUG-058) is applied to a repaired result.
- Acceptance is validity only (owner decision). On the Porsche case the volume closure against the
  operands is 3.75e-7; other cases are not checked for closure at commit.
- Tests: `Test/test_boolean_shapefix_native.py`.

## ISSUE-(number pending): ACCEPTED — Parallel OCCT boolean wall time grows with process age and load (BUG-250, 2026-10-13)

FoamCAD forces parallel OCCT booleans (`SetRunParallel(true)` and
`OSD_Parallel::SetUseOcctThreads`, `src/Mod/Part/App/TopoShapeExpansion.cpp`).
Their wall time rises with process age at constant CPU and is very sensitive
to machine load: the same common ran 1.5x slower in a long-lived process than
in a fresh one, and 6-17 s on 32 threads against a flat 21-25 s pinned to 4
cores. Memory and thread count stay flat; `MMGT_OPT=2` does not help. This is
the residual of BUG-244 (ET-31 same-process edits after reopen).

Owner decision 2026-10-13: accepted and documented; no OCCT thread-pool core
patch. Workaround for long sessions on a loaded machine: restart FoamCAD.
Evidence: `Plan/artifacts/fix-round-1-20261012/perf-244/`.

**Update 2026-11-09 (sweep):** no longer only documented. `Part/App/TopoShapeExpansion.cpp` now runs booleans on a bounded OSD thread pool (`FOAMCAD_OCCT_THREADS` overrides the cap). Build and an aged-process benchmark with the variable unset and set are pending; the issue stays open until they are run.

## ISSUE-(number pending): OPEN — Agent document history, view tools and proposals limits (MCP plan P3, P4, P7; 2026-10-13)

`DOC.HISTORY.UNDO/REDO`, `DOC.SAVE/SAVE_AS/REVERT/RECOMPUTE` (ADR-MCP-002), the `view_*` MCP tools
(ADR-MCP-001) and agent proposals of human_review_required ops (`proposal_submit`, D4).

- **Agent undo stops at a native step.** The agent undoes only revisions the facade committed with an
  undo step, while that step is the document's newest. A native edit, a native Undo/Redo or a revert
  on top makes `DOC.HISTORY.UNDO` refuse; it never undoes past one. Edit > Undo still works. Redo is
  dropped by any later commit.
- **Revert drops unsaved revisions' names.** `DOC.REVERT` reloads the file and commits a new revision
  carrying the saved head's region memberships; memberships of revisions after the save go with
  their geometry. It needs `discard_unsaved=true`.
- **A committed op that left no FoamCAD undo step** (it changed nothing in the document) is "not a
  FoamCAD operation with an undo step", so agent undo refuses at it.
- **view_overlay grid** needs the Draft Snapper (the ribbon's grid command); **view_style translucent**
  applies the ToggleTransparency preference value (default 70), not a per-call level;
  **view_overlay bounding_box** sets each object's `BoundingBox` view property, not the
  Std_SelBoundingBox selection-highlight preference.
- **View tools change GUI state only.** They are session events, not revisions, so a recipe replay
  does not restore a camera or style.
- **Proposals live in the session.** A pending proposal is lost when the session or FoamCAD closes;
  the agent submits it again. A proposal goes stale when the head moves before Confirm.
- **A native File > Revert ends an attached agent session** (NEW-14). `Document.restore()` signals
  delete-then-new for the same document, and the delete hooks stop its live session and drop its
  facade; the agent sees a closed pipe and must attach again. `DOC.REVERT` marks its own reload so
  its session survives (NEW-13); the native command is unchanged. **Fixed for the ribbon (BUG-274, wave D9):** the
  ribbon's File > Revert (`FoamCAD_Revert`) now asks the same question and runs `DOC.REVERT`, so the session survives
  (`Test/d9_g0_regression_gui_check.py`, 15/0); only the stock menu/shortcut `Std_Revert` still ends it.
- Tests: `Test/test_history_ops.py`, `Test/test_view_tools.py`, `Test/test_agent_proposals.py`;
  live: `Test/mcp_view_tools_gui_check.py`, `Test/mcp_history_mixed_gui_check.py`.

## ISSUE-(number pending): PARTLY FIXED — Typed spec vs handler reads (BUG-264/265; fix round 3, 2026-10-13)

The param spec (`foamcad/facade/param_spec.py`, generated) now refuses keys a handler ignores
(`Refused`, 68 keys), types the inline enums from handler tables, and publishes conditional
requirements as `RULES` (`input_schema.allOf`, checked by `params.check`). Open:

- **Qualified references** (BUG-277, FIXED wave E 2026-10-21): the Facade resolves a `{document, object}`
  reference once, before validation (`params.resolve_qualified`, also for CAD.BATCH steps). One naming the
  command's own document (or no document) becomes the object name for every object-typed key; one naming
  another document is refused with INVALID_INPUT, except on a key with a `<key>_document` companion
  (ASSEMBLY.INSERT/REPLACE `source`, split into the two keys) and the DUPLICATE / COPY.INDEPENDENT targets
  their handler resolves.
- **Handler-worded input refusals** (BUG-230/275, wave E 2026-10-21): `classify_failure` also codes value
  refusals worded anywhere in the message ("must be positive", "is not lower_snake_case", "no such file",
  "are the same object"...) as INVALID_INPUT and a reference to nothing as MISSING_REFERENCE. Of the 697
  ET-22 rows of record, 171 remain INVALID_GEOMETRY: kernel/recompute failures, publication blocking
  findings, "nothing matched"/"no free edges" state refusals, which are not caller input errors.
- Evidence: `Plan/artifacts/fix-round-3-20261013/handlers-spec/`.

## ISSUE-(number pending): FIXED (MCP server and GUI) -- OCCT parallel Booleans inflate private bytes (BUG-315; 2026-10-15)

FoamCAD runs every Boolean with `SetRunParallel(true)`; on Windows each of OCCT's per-core workers leaves free heap
behind, so the private bytes of a session that runs Booleans (a Thicken band cut is one cut and two commons) climb to
a plateau that grows with the core count (in-process loop: 66 MB at 1 core, 78 at 4, 88 at 8, 100 at 32), 15 to
20 MB swings between samples, and stay there. It is not a leak (flat from cycle 50 to 300) and not a Thicken change
(`f693f08b3b` fails the lane E soak the same way, 32.2 vs 35.5 MB; the wave-2 18.8 MB was a late low sample).

- **Fixed:** `foamcad/cad/occt_threads.cap_occt_threads()` limits OCCT's default pool to 4 workers; the MCP server calls
  it when it opens a document. `FOAMCAD_OCCT_THREADS=n` overrides, `0` leaves OCCT alone. Lane E soak 14.5 / 14.6 MB
  (limit 25 MB), 200-face skin Thicken no slower (5.0 s vs 5.5 s).
- **GUI:** `InitGui.py` calls the same cap at startup (default 4, `FOAMCAD_OCCT_THREADS` override). GUI-process timing, uncapped vs
  capped, 2 sessions each: 200-face skin Thicken 6.3 vs 6.0 s (band 29.5 vs 30.2 s), airliner fuselage skin (45 faces) Thicken 23.2 vs
  24.3 s (+5 %); a 0.16 s fuselage cut+common+fuse reads 0.195 s. `surface_thicken_gui_check.py` 130/0 after.
- **Open:** Windows only; a long MCP session still grows about 70 KB per committed step, the session history the server keeps by design
  (revision graph, journal, recipes), so 300 cycles read 26.9 to 46 MB over the 20-cycle warm-up (capped 26.9 / 29.3, uncapped 44 to 46).
- Tests: `Test/test_occt_threads_native.py`; evidence: `Plan/artifacts/thicken-w2-20261013/fix-round-2/mcp-soak/`.

## Datum planes at an angle or midway follow only their first reference (datum-tool-20261015)

CAD.DATUM.CREATE `mode="angle"` and `mode="midplane"` attach the plane to its
first plane reference and store the computed pose in `AttachmentOffset`. They
follow that plane when it moves, but not the hinge edge or the second plane:
FoamCAD's Attacher has no angle-about-edge or midplane mode. Re-create the
datum, or rotate it with Move/Rotate Datum, after moving the hinge or second
face. A `Part::DatumPlane` is infinite, so its inventory bounding box reads
about ±1e100.

## STL "Convert to solid" is tessellated, not exact (fix round 6, 2026-10-19)

The Import STL options panel has "Convert to solid (repair holes)", which sends
the picked file to `PREP.MESH_TO_SOLID` (STALE-TOOLS D8). The result is a
solid built from one face per triangle (coplanar triangles merged with
`refine`), not exact geometry: dimension, fillet and Pull edits see the
triangles, and a mesh whose holes exceed `max_hole_edges` (20) is refused, not
returned as a shell. The panel offers no hole-size or tolerance fields, and the
units correction is disabled while the option is set because the operation takes
no scale, so a file in the wrong unit needs the plain import.

**STEP exchange subset (G1, IO-3/IO-4).** A STEP file carries product names,
the assembly nesting and its placements, per-face colours and per-face names
(round-trip verified by `foamcad/cad/step_compare.py`, `Test/step_roundtrip_check.py`).
Layers, edge colours, per-occurrence (App::Link) colour overrides, PMI/GD&T and
material are not written; `step_compare` reports each as a loss rather than
dropping it silently (BUG-440, BUG-441). The round trip is read back by OCCT's
XDE reader and by `Part.read` plus a text parse of the file; no non-OCCT STEP
reader is installed, so a defect OCCT's writer and readers share is not seen
(BUG-442). IGES import still defaults to the flat read.

**DXF import subset (G1, IO-1/CR-15).** `SKETCH.IMPORT.DXF` reads ASCII DXF only (R12 to 2018): LINE, ARC, CIRCLE, ELLIPSE, LWPOLYLINE and POLYLINE (bulges), SPLINE (clamped NURBS, sketched as B-splines) and INSERT of BLOCKs (nested, rotated, scaled, mirrored). Anything else (TEXT, HATCH, DIMENSION, 3D entities, images, ...) is counted in the report as unsupported and not imported; binary DXF is refused with advice to save ASCII DXF (BUG-470). DWG is never read: a converter (`FOAMCAD_DWG_CONVERTER`, `dwg2dxf`, ODA File Converter) is detected (on PATH, or ODA File Converter's install folder from the Windows uninstall registry, wave E) and the message tells the user the command to run, because the product runs no external programs (`Test/test_security.py`); see ADR-IO1-001 (BUG-471). A file with no `$INSUNITS` is refused until a unit is chosen. Open chains are imported as construction geometry by default, so a drawing with an open gap yields no region at the default merge tolerance (0.01 mm) and the report names the chain count; raise the tolerance to heal a real gap. Overlapping or touching outlines that are not shared-endpoint loops are not split into regions (BUG-472). The native behaviour has not been run against a real ODA or LibreDWG converter, or on files from a real CAD program (only the hand-built corpus).

**Volume Extract review (G1, CF-4/CR-12).** `CFD.DETECT_OPENINGS` proposes every free-edge loop of an open wall (and the bore loops at a solid's joint end); the user accepts caps by id (`caps_accepted`), nothing is capped unasked. Only planar closed loops can be accepted; a non-planar or unclosed loop is flagged "needs review" and refused (BUG-460). Caps accepted on a surface wall are applied in memory for that extraction and are not stored as document objects (BUG-461). Leak-to-opening naming is by proximity of the leak path to an unaccepted proposal, so two openings closer than the search radius can be confused (BUG-462). The seed picked in the 3D view is the picked point offset along the face normal by a fixed small distance, so a pick on a very thin wall can land outside the fluid (BUG-463). The older `FoamCAD_ExtractInternal` command still exists; the ribbon now opens `FoamCAD_VolumeExtract`.


**Auto-Prep and the protected set (G1, CF-1/CF-3, CR-11).** `PREP.AUTO` chains check, heal, sew, remove duplicates and the preset's defeaturing, with a review (maximum deviation, volume change, unresolved findings) per stage and one revision per apply; it never shares topology, closes openings or infers inlets and outlets. "Ready" means no blocking or warning diagnostic remains, so a gap, overlap or open shell is reported and left, never closed. Protection is matched by geometric signature (surface type, area, centroid, bounding box, 1e-5 mm), so a protected face that another operation has legitimately merged into a bigger face is no longer recognised and is reported as modified rather than followed. The per-stage deviation of the sliver-face step is the cube root of the volume it removed (a conservative proxy, e.g. 0.1 mm for a 0.001 mm^3 chamfer), not a measured distance. A thin step or ledge whose neighbours cannot extend over it is refused by `PREP.REMOVE_SMALL` and stays in the model (BUG-452). `PREP.DEFEATURE.HOLE` run on its own on a compound that still holds a duplicate solid or a loose duplicate face fails with a misleading "parameters could not be used (Null shape)"; Auto-Prep avoids it by removing duplicates first (BUG-451).

**Unit-aware parameter expressions (G1, CR-06/PM-4).** A parameter formula is checked for dimension (length, angle, area, volume, scalar) when it is defined and each driven value is range-checked; a bare number literal added to, subtracted from or compared with a dimensioned value takes that value's document unit, as SolidWorks does (`radius + 10` is 10 mm; FIXED wave E, BUG-600); a scalar parameter or computed scalar there is still refused. Constraint expressions are dimension-checked the same way (FIXED wave A, BUG-601): `length > 10` reads 10 as millimetres, a length compared with a scalar parameter or an angle is refused, and `sin()` of an angle takes degrees. A formula that names a parameter not yet defined is accepted and checked when the name appears; the Register and Edit dialogs refuse undefined names. A document saved before CR-06 with a scalar parameter whose formula is a length is refused with a dimension message at the next Set or Apply Variant until it is unregistered and registered again with the right dimension (Edit Definition cannot change a dimension) (BUG-602). `PARAM.SET` stores a value without rebuilding the model; the model follows at Apply Variant (`PARAM.REGENERATE`) (BUG-603).

## Intent-preserving direct edits: what is inferred and kept (G1, CR-05/Q05; BUG-530..535)

`foamcad/direct/relations.py` infers coaxial cylinders, concentric holes/bolt circles, bolt-circle patterns (3 or more equal holes equally spaced on a circle), equal radii, mirrored cylinder pairs about a model symmetry plane and tangent face neighbours, with fixed tolerances (1e-5 mm length, 1e-6 direction). `maintain_relations` (default on) and `relations` (the ids to keep) are honoured by plain `DIRECT.PULL.PLANAR`, `DIRECT.PULL.CYLINDRICAL`, `DIRECT.MOVE.FACE` (feature translate, `pitch_diameter`) and `DIRECT.REPLACE_FACE.ANALYTIC`. A feature rotation or copy now maintains relations (BUG-530), cones (countersinks) and slots are related (BUG-531) and a planar pull carries tangent rounds of plain cylinders along (BUG-532); opt-in planar mirror pairs are listed but unticked. Limits (A2): rotating or copying a slot is refused with a reason; tilting a through-bore is refused because the tilted tool leaves the plate; planar-pair symmetry is capped at 50 pairs and buckets coordinates to 3 decimals (a rare boundary miss); tangent rounds are tracked for plain cylinders only, sphere/torus corner patches are not modelled; Pull Radius now resizes equal-radius siblings by default, untick `Equal radius` to release (BUG-533); bodies over 20000 faces skip inference with a warning (BUG-534, wave E7: grid lookups replaced the quadratic scans; 19600 faces infer in about 3 s); the Move with Relations dock lists up to 5000 relations in a scrolling list with a text filter (BUG-535, wave E7) and highlights hole/boss walls and their floors only. Hole-to-outer-wall concentricity is offered but unticked: a ticked one refuses any hole move.

## Minimum solid edits: Pad/Pocket options and the bracket chain (G1, FT-1/Q02; BUG-520..526)

`CAD.PAD` / `CAD.POCKET` take `thin` (+`thin_thickness`, `thin_side` inside/outside/both), `end_condition` `up_to_vertex` / `up_to_body` (+`up_to_offset`), `taper2` (second-side draft), `merge=false` (Pad: the pad is its own Body) and `scope` (Pocket: cut the named Bodies, or `all`); the Pad/Pocket options dock lists them (`Gui/solid_options.py`, opened by the native Pad/Pocket commands in `Gui/commands.py`), plus `start_offset` and `direction` (a picked edge or X/Y/Z); `CAD.REVOLVE` takes `thin`/`thin_thickness`/`thin_side`. A thin wall, an up-to-body length and an up-to-vertex plane follow later edits (`sync_derived`, run after every facade recompute and DOC.RECOMPUTE; BUG-523/524) and `scope='all'` also adopts and cuts plain Part solids (BUG-525). Limits: they follow when the facade or DOC.RECOMPUTE runs, not on a bare native recompute (FoamCAD refuses a nested recompute from an observer); PAD/REVOLVE need a sketch, so a Part::Box is refused with the path (CAD.SKETCH.CREATE on a face, or DIRECT.PULL.PLANAR; BUG-276); `scope` and `merge=false` need the PartDesign path (not `body=false`). Editing an early sketch dimension through `PARAM.REGENERATE` rebuilds the PartDesign features (pad, pocket, holes) but leaves a dependent Part::Fillet in an error state while the command still reports committed (BUG-521, `param/handlers.py`), and a hole whose position falls outside the edited plate silently cuts nothing (BUG-522); re-apply the fillet after the edit. `foamcad/drawing/observer.py` raises under a stub `FoamCAD` that lacks `addDocumentObserver` (BUG-526).

## Minimum sketch edits (G1, SK-1/SK-3/SK-5; BUG-510..513)

- Trim, extend, offset, mirror and chamfer are facade ops (`CAD.SKETCH.TRIM/EXTEND/OFFSET/MIRROR/CHAMFER`); in the GUI they are reached through the native Sketcher tools, and there is no dedicated chamfer dock (BUG-510). Mirror ties only lines, circles and arcs; other curves are copied untied (BUG-511).
- The new ops are not admitted to `CAD.BATCH` (`batch.py` was out of scope) (BUG-512). There is no standalone `CAD.SKETCH.STATUS` op: the DOF state is returned in each sketch op's artifact and shown by the status-bar chip (BUG-513).
- No Block ribbon button: its stock icon clashed with another command.
- CFD Geometry export (PUB.CFD_GEOMETRY): surfaces other than plane/cylinder/sphere (BSpline, cone, torus) are written and their area reported as `measured` with no deviation bound; per-face tessellation is not chunked or progress-reported for very large bodies; no OpenFOAM dict snippet is written; no live preview (Enter/Done writes directly).
- Drawing (DR-1/2/3/5, `foamcad/drawing`): sheets, base/projected views, length/radius/diameter dimensions of one model edge and PDF export only. Dimension kinds horizontal/vertical, angle, two-edge distance, section/detail views, hatching and template artwork/title-block fill are not offered (BUG-593). The GUI exports through TechDraw's own engine; headless, and if that fails, a simplified FoamCAD vector PDF (lines and text, no template artwork) is written and the artifact names the engine (BUG-592). Dangling dimensions are FoamCAD's own flag; stock TechDraw's value API still reads 0 for a lost edge, but the flagged dimension prints DANGLING in TechDraw's own GUI export as well as in the fallback (verified live in wave E, BUG-591). A dimension re-attaches by element name, or by identical edge geometry when the shape has no topological names; never to a different edge. Whether CAD.DELETE may delete an object a view draws was not tested (BUG-594).
- SEMANTIC.REFERENCES.CHECK/REPAIR (CR-03): only CFD region face tags use the identity resolver; mates and drawing dimensions must call foamcad.semantic.identity.classify_references (follow-up). A body that is rotated rather than translated classifies AMBIGUOUS, never MOVED. Face bbox evidence is captured at tag time and is dropped when a later facade command re-signs the member; the resolver then falls back to edge-length/area reach. No GUI preview panel yet (facade/MCP only).

- CAD.ANALYZE.CONTINUITY (CR-09, Quality Report): the numbers are sampled evidence (33 stations, doubled, then bisected where a value still varies), not a proof; a defect narrower than the refined spacing between stations can be missed. Degenerate edges (cone apex, sphere pole) and periodic seams are listed as not measured, never as a pass. A free edge with no partner within the pairing distance, a non-manifold edge, an edge past max_edges or the time budget leave the scope inconclusive. The report is stored in a hidden document property (FoamCADQualityReports, newest 12), which is not transacted: a run adds no Undo entry. The op is not in READ_ONLY_OPERATIONS (facade/dispatch.py, not edited here), so it still commits a revision node; adding it there is the recommended follow-up. The Plan copy of the capability matrix needs Plan/tools/sync_capability_matrix.py --sync.
- Interface Report (CFD.INTERFACE_REPORT, CF-6): read-only; it classifies pairs but never imprints, merges, cuts or names (use Share Topology / CHT Contact). Face pairing uses fuzzy `common` at the touching tolerance, so curved contacts that the kernel cannot intersect count as unpaired (BUG-550). Cost is O(pairs x face pairs) after a bounding-box prefilter; very large assemblies are slow and there is no progress display (BUG-551). Gap location is the nearest-point midpoint, not a gap-region centroid.
- Multi-volume extraction (CR-12): `seeds` keep every region containing a seed; a seed outside all regions is reported, not guessed. Leak location is grid-resolution (the point may lie beyond the face by up to the grid step); nearest face is exact distance to the rim (BUG-552). Port names label every fluid face in the port plane inside the cap's outline, so a port split by a wall standing on the opening names all its pieces (`fluid_faces`, BUG-553 wave E7); a name for a port that did not land on the fluid is refused.
- Rollback / suppress / error states (PM-1/2/3, Q04): a held feature has its link properties parked in a hidden JSON property (FoamHold) and its shape emptied, so it is never recomputed; Part-level features are held; PartDesign Body features are not (BUG-632): inside a Body a rollback bar moves the Body's Tip (FoamBodyBar records it) and Suppress uses the native Suppressed flag, a Body feature cannot be kept as an error state (a failing edit or a suppress that orphans a sketch's attachment is refused with the reason), and CAD.HISTORY.INSERT inside a Body is refused (add the feature after the Tip). The states are drawn in the Feature Browser dock and offered in its right-click menu; the native FoamCAD tree shows them as a hover tooltip only (BUG-630, Gui/native_tree_states.py), not as an icon, because Gui::TreeWidget redraws its own icons. A feature inserted ahead of a Fillet/Chamfer renumbers the body's edges; CAD.HISTORY.INSERT remaps the stored edges by geometry (BUG-631) and keeps the follower as a warning-bearing error state only when an edge no longer resolves. A configuration or Suppress can bypass a Part Fillet/Chamfer (BUG-623): consumers are re-linked to its base and restored on release. An unsuppress or roll forward that cannot rebuild a feature keeps it as an error state (on_failure=mark) rather than refusing; on_failure=refuse rolls the whole step back.

- Assembly DOF report (CR-19, Q07, CAD.ASSEMBLY.DOF): the native solver exposes no DOF or conflict data and silently drops conflicting Distance joints (returns 0), so FoamCAD re-derives mobility itself (numpy, first order, on copies of the poses). Coupler joints (Gears, Belt, RackPinion, Screw) and Distance on curved geometry are not modelled: DOF is then an upper bound (dof_exact=false, dof_lower_bound given). Singular poses (a collinear chain, a locked toggle) report extra instantaneous DOF. A flexible AssemblyLink is treated as one rigid body. Limit mates are classified at_min/at_max/within/violated but are inequalities and remove no DOF.

- Drawing dimensions flagged `review` (edge SPLIT/MERGED/AMBIGUOUS/RESHAPED after a recompute) have no GUI resolution step yet: re-dimension the edge. MOVED is accepted on unmapped edges only when exactly one compatible edge exists (w2-ident2, BUG-660).

- PM-5 part configurations (w2-config): only objects with a `Suppressed` property (direct-edit stack nodes, NurbsReplace, PartDesign features) can be suppressed per configuration; Part::Chamfer/Fillet cannot, so a configuration holding one of them can only vary its values. Configurations are per document (one parameter registry), not per body. A configuration switch is refused, never partially applied, when any bound or downstream feature errors or becomes inert (a hole/pocket that removes nothing).

- CR-07 master layout (Q06 subset): in-context editing is the AS-10 line below; automatic links refresh when Update runs, and in the GUI also when a document is opened (BUG-701; a headless session has no open event); where-used scans open documents, the document's folder and given search paths only; consumed values are snapshots with no cross-document solve-order guarantee; parameters are limited to length, angle and plain numbers; the source file must be saved before it can be consumed.
- AS-10 in-context editing: a sibling face is identified by a fingerprint (surface, normal, area), not a persistent id (CR-03), so a heavy edit can read missing or ambiguous and is flagged rather than guessed; the host must be an App::Part or PartDesign::Body in the same document as the sibling (no cross-document sibling); edge_set needs an App::Part host; deleting a sibling occurrence is not blocked, its references read missing and keep the last geometry; sibling ghosting depends on link ViewObject materials; the Esc hook yields to an armed tool, a modal dialog, text entry and a draw session.

- DR-7 / CR-22 IFC export (Q21 subset, w2-ifc): a declared subset only. Bodies are tessellated (IfcTriangulatedFaceSet), so exact B-Rep, curves and parametric history are not written (BUG-743, wave E: a uniform surface colour (IfcSurfaceStyle), the material name (IfcMaterial) and base quantities GrossVolume / GrossSurfaceArea / Height (Qto_FoamCADBaseQuantities) are written and read back; per-face colours, IfcDoor/IfcWindow, layered and profiled materials and image textures (box-projected coordinates) are written; per-face colours are written as an IfcIndexedColourMap and openings as IfcOpeningElement + IfcRelVoidsElement, see BUG-743 follow-up); MEP and structural analysis models are outside the subset and arrive as IfcBuildingElementProxy. A wall cut in FoamCAD is one tessellated solid; it gets IFC openings only when `assignments[<wall>]["openings"] = [{"object": <cutter object>}]` names the cutter solids, and no fillings are written only where the opening names one. Every object's losses are in `<file>.report.json` and the "IFC Export Report" dock. Import of IFC is not part of this route.

- Q12 / CR-16 assembly drawing (w2-dwg2): the BOM is a fixed five-column table (Item, Part, Description, Material, Qty) counted from the assembly's leaf occurrences; nested assemblies count their leaves, nested configurations are ignored (only the active configuration's hidden list applies). A part removed by a configuration flags its balloon and dimensions dangling and they are not re-attached to another part. CAD.DELETE refuses to delete a part a drawing view still draws, so a part leaves a drawing through a configuration or after its views are changed. The fallback PDF/DXF rendition (used headless) is simplified: no cut hatching, hidden lines on layer HIDDEN, tolerances printed as text; the stock Qt PDF writer (GUI) compresses text, so only its page count is read back. A section's plane is axis-aligned (x, y, z); no offset or aligned sections. A stretched dimension edge (same line, longer) is reported by the identity resolver as MERGED and goes to review (BUG-710).

- CF-5 / CR-13 wrap envelope (Q18 subset, w2-wrap): PREP.WRAP.ENVELOPE returns a tessellated envelope, never an analytic B-Rep; converting it to a solid is a separate step (export_path writes the STL for PREP.MESH_TO_SOLID). Channels narrower than about 4 resolutions close, and unprotected ones do so without a per-channel report (only protected passages are named); sealed cavities are filled; square channel corners round off under the closing, so a passage box touching the walls reports as closing. The reported deviation is sampled, and the default ceiling is the derived closing bound (about 2.1 x resolution + gap_close / 2), not the resolution. Above 6000 triangles the result is a Mesh object, which has no geometry preview (the report is still shown) because sewing a Part shell is superlinear (19,000 triangles took 67 s). Passages are checked, not carved: a passage that would close fails the wrap rather than being opened.

- Residual prep/volume defects (fix-A, 2026-10-20): BUG-451 (loose face beside a solid no longer fails PREP.DEFEATURE.HOLE; an identical duplicate solid keeps its hole, Auto-Prep removes duplicates first), BUG-452 (a thin planar step is levelled by moving one terrace onto the other; deviation is measured, not a cube root), BUG-460 (a closed non-planar opening loop is capped with a filled surface; an unclosed loop is still refused), BUG-461 (accepted caps on surface walls are kept as Cap_<id> objects), BUG-462 (a leak names the openings its path crosses, else the nearest), BUG-463 (seed depth shrinks until the segment clears every wall), BUG-550 (a curved contact the kernel cannot intersect is sampled; a partial one is an estimate and never pairs), BUG-551 (progress per pair; the solid boolean runs only for touching bodies), BUG-552 (the seed-path leak point is bisected onto the walls' envelope). BUG-553 fixed in wave E7 (a split port names every coplanar fluid face inside its cap; a port not on the fluid is refused by design).

- **Pack and Go (IO-5/Q15) follows XLink references only.** It copies the saved files: the GUI offers to save an edited document first and the operation warns when it is not saved (BUG-720). Document-level configurations (w2-config) travel inside the part documents and the manifest records and verifies them; display configurations and mates/BOM survive. A document Label follows its file name when reopened after a rename.

- **Q20 large assemblies (AS-8 / UX-0.8-0.9, w2-scale): a declared subset.** Lightweight is a hidden bounding-box proxy swapped in for `LinkedObject` (one proxy per distinct source; the exact source name is kept in `FoamCADExactSource` and restored by Exact shape); it is not a lazy-loaded exact shape. A box has faces that can be picked, but they are not those of the part: a joint, mate reference or in-place reference on one is refused, and so are export, measuring, comparing, drawing and the FoamMesh section until the part is exact again; a drawing view made before keeps its lines and is out of date. A part in another file is found again from the box (PLAN-038 F-6-1..6-6, 6-21). Suppress hides the component and sets `Suppressed` on every joint that touches it; the grounded component is refused. Large mode acts on the components present when it runs (components added later need it run again) and restores only the set it applied. Measurements: the fixture generator is `Test/q20_scale_fixture.py` (about 5 percent unique parts, the rest cycling four repeated parts, 6 joints), so the native solve covers 7 parts, not all 10,000 occurrences. Peak working set is the headless FoamCADCmd process peak after load, recompute and solve; orbit frame time is a programmatic camera rotation measured in the live GUI (software redraw cost on this machine's GPU, not a user-input latency). "Not measured" in `q20_results.md` means the row was not run. No per-component reload or streaming of exact geometry on demand exists.

- BUG-770 (w2-sweep, limit): PARAM.STUDY.RUN records volume, area, face count and (with a density from the panel or density_g_per_mm3) mass; other outputs need a new measure entry. The GUI run is one undo step ("FoamCAD: Study Run") that leaves the model identical; the headless run adds none. Cancel (Esc/Cancel) rolls the whole run back, so no partial table is kept.

- **STEP round trip (fix-B, BUG-440..445): a link's own colour override is not carried (OCCT).** Layers, edge colours and App::Link labels are written and read back (`Import.export(styles=...)`, the label as the assembly-usage name). OCCT's STEP writer emits no per-occurrence colour override (`ExportOCAF2.cpp` says so and a probe of the written Part 21 confirmed it: no `OVER_RIDING_STYLED_ITEM`), so a yellow `App::Link` over a blue part reads back blue. `step_compare` reports it as a declared loss (`instance_colour`), never a mismatch. Disposition: accept; a workaround is to give the repeat its own body colours. Also: both `step_compare` readers are OCCT, so a misread OCCT shares between writer and readers is not detectable; the independent reader adds entity counts (distinct faces/solids) from the raw Part 21 text. `DOC.EXPORT.STEP verify_roundtrip=true` runs the comparison on the staged file and puts the verdict in the receipt.
- BUG-670 (w2-perf, open): the Q19 repeated-session workload (open, DIRECT.MOVE.BODY, PREP.HEAL, DOC.SAVE_AS, DOC.EXPORT.STEP, undo, reopen, close; `Test/q19_workload_check.py`) retains native memory: airliner working set 151 -> 263 MiB over 10 repetitions (+8.6 %/rep least-squares, private bytes 113 -> 243 MiB, Python object count flat), and a live GUI session grows ~200 MiB per open/edit/close repetition (1077 -> 1912 MiB over 5, +18.6 %/rep). Not yet localised below the facade steps (heal and save/export each add a few MiB/rep headless); the per-view AMD GL leak in the notes is ~1.2 MB per view and does not explain it.
- BUG-671 (w2-perf, open): DOC.EXPORT.STEP of the whole Porsche 911 model (988 solids) is refused by the read-back guard (3.1 % more volume read back than written) after ~155 s; the quadcopter assembly takes ~48 s and the airliner ~8 s to export. Every other Q19 step is stable across repetitions.
- BUG-761 (w2-ux, open): UX-8 installer is not per-user and not repair/modify capable: Distribution/FoamCAD-installer.nsi requests admin, installs to Program Files with HKLM keys, registers no .FCStd association, sets NoModify/NoRepair=1, and has no opt-in update check. The installer itself could not be compiled or run here (no makensis).
- BUG-762 (w2-ux, open): the live-GUI harness (Distribution/gui_evidence.py) launches FoamCAD.exe, which ignores branding.xml, so sessions start in NoneWorkbench: no Structure/Model tree and no Ctrl+Z/Ctrl+S shortcuts until a check activates FoamCADModel itself (Test/q22_scaling_keyboard_gui_check.py does). Checks that do not activate it measure a half-built shell.
- BUG-870 (a7-options, limit): CAD.DRAFT on a plain Part solid adopts it into a new PartDesign Body (DraftBody), because FoamCAD has no Part-level draft API (`Part.Shape` offers only makeOffset2D/makeOffsetShape/makeThickness). A solid already in a Body, or the Body itself, is drafted in place. **Source done 2026-11-09, uncompiled: CAD.DRAFT on a Part solid is now a parametric Part::FeaturePython (PartDraftFeature) over the new TopoShape.makeDraft binding (BRepOffsetAPI_DraftAngle); no Body is created. Needs a Part rebuild; Test/waveF_part_draft_check.py, Test/a7_draft_check.py updated.**
- BUG-871 (a7-options, limit; curved walls fixed wave E3 2026-10-21): CAD.SHELL `face_thickness` (per-face wall) grows inward only. A curved wall face (cylinder, cone, torus, B-spline) takes the slab between it and its inward offset; a closed face with no boundary (a whole sphere) or a radius smaller than its wall cannot be offset and is refused with the face named. An outward per-face shell is refused: separate outward offsets of adjacent faces leave gaps at convex corners. **Source done 2026-11-09 (native check pending): outward per-face shell: equal thickness = whole body offset with intersection joins minus the body (non-convex and curved ok); mixed thickness = per-face columns plus mitre wedges on straight planar edges; vertices of non-prismatic corners with mixed thickness keep a step. cad/shell_ext.py build_outward; Test/waveG_native_check.py [871].** **2026-11-09c source: a convex polyhedron with mixed thicknesses is mitred exactly (intersection of the offset planes, shell_ext._mitred_convex); the step remains only for mixed thicknesses on curved or non-convex bodies. Test/waveH_native_check.py pending.**
- BUG-872 (a7-options, limit; circular up_to fixed wave E3 2026-10-21): CAD.PATTERN.* of a Body or a Body feature fuses whole-shape copies; a feature-level pattern needs the `faces` option, which patterns the boss or pocket the picked faces enclose and requires that feature to close onto a planar cap. Boss versus pocket is decided by whether the copy overlaps the base (a volume heuristic). `up_to` works for the linear pattern and, with `angle_spacing`, for the circular one (as many instances as fit before the reference's angle about the axis). **Source done 2026-11-09 (native check pending): `feature` = boss|pocket states the boss/pocket choice; a face pattern on a curved base closes with the neighbouring face's own surface (cad/pattern_ext.py _cap_on_neighbour). Still limit: a pattern of a whole Body fuses whole-shape copies by design.** **2026-11-09c source: a Body or Body feature built on an earlier feature is patterned as the feature it added or removed (pattern_ext.feature_delta), not the whole solid; native check Test/waveH_native_check.py pending.**
- BUG-873 (a7-options, FIXED in wave E6): CAD.MEASURE max distance between curved entities is no longer the largest of sampled points: the best sampled pairs are refined by a compass search over the edge / face parameters to 1e-12 of the parameter range (`max_distance_kind: refined`; `exact` when both are straight-edged). A circle-to-point maximum matches the closed form to 1e-11 mm. Degenerate edges (a sphere's seam) are skipped (BUG-1160).
- BUG-892 (a9-drawing, limit): the wave-A drawing extensions are a declared subset. Ordinate dimensions are stock distance dimensions with the value printed at each vertex (no TechDraw ordinate style); centre marks, centre lines and cosmetic threads have no facade operation of their own to remove one: one deleted on the sheet with TechDraw's cosmetic delete stays deleted (DRAWING.REFRESH forgets it instead of redrawing it, wave E), otherwise they go with their view; the fallback PDF hatches each named face on its own wire, as TechDraw fills a face (wave E; the face numbering is rebuilt from the view's visible edges, so a view whose smooth/seam lines differ from TechDraw's face finder can number faces differently); aligned and NoParallel (offset) section views need the Qt event loop for their geometry, so they have no headless geometry; DRAWING.EXPORT.DWG writes the DXF plus the converter command and never a DWG itself (the product starts no external program) and refuses with install advice when no converter is found; DRAWING.PRINT writes a PDF at the chosen paper and scale, with no hardware printing. The earlier line saying a `review` dimension has no GUI resolution step is superseded: the Resolve panel (DRAWING.DIMENSION.RESOLVE) re-points it to a listed candidate.
- BUG-881 (a8-assembly, improved in wave E6): Tangent holds cylinder-plane, sphere-plane, cylinder-cylinder (outside: axes r1 + r2 apart; a pin inside a bore: R - r), cylinder-sphere and sphere-sphere, as one native Distance joint verified after the solve (the native Distance joint's RevCyl / CylSph / SphSph cases; the earlier note that Distance does not hold cylinder-cylinder was wrong). Cone tangency is refused with advice: the native Distance joint has no cone case and falls back to a plane-on-plane joint that does not touch the cone (`AssemblyObject::makeMbdJointDistance`). **Source done 2026-11-09, uncompiled (AssemblyObject.cpp PlaneCone); cone-plane only, cone vs cylinder/sphere/cone still refused.** **2026-11-09c: cone-plane case added to Test/assembly_mates_native_check.py (old 'cone refused' check rewritten; pending run).**
- BUG-882 (a8-assembly, limit): mate limits exist only where the native joint has them (length on Slider/Cylindrical, angle on Revolute/Cylindrical); a limit on any other mate is refused naming the supported ones. OndselSolver applies a limit (ASMTTranslationLimit / RotationLimit) only to a joint that leaves the marker-z translation or rotation free; a limited Distance or Angle mate would need a new native joint type in `src/Mod/Assembly/App/AssemblyObject.cpp` and `JointObject.py` (FoamCAD core, the AssemblyApp target), which the thin-core-patch rule keeps out of FoamCAD. Symmetric and Width are built as two native Distance joints, verified after the solve, and are not a single native joint (the native solver has no symmetry joint). **Angle limit source done 2026-11-09, uncompiled: Angle mate with angle_min/angle_max and reference3/reference4 (hinge axis on each part) is a native Revolute joint with the rotation limit, verified after the solve (cad/assembly_mates.py _create_angle_range). Needs the AssemblyApp rebuild and a native check.** **2026-11-09c: Distance range and Angle range cases added to Test/assembly_mates_native_check.py (pending run).**
- BUG-883 (a8-assembly, FIXED in wave E6): a mirror component pattern of a sub-assembly is built as a rigid App::Link to the sub-assembly with the mirror placement (labelled `mirror N (rigid)`; reported as `rigid_mirrors`), no longer refused. Hole alignment covers conical (tapered / countersunk) holes and pins at their throat radius as well as cylinders (`surfaces` per row). Motion samples start at the first simulated time; the pre-simulation pose (frame 0) is reported separately as `initial_pose`.
- BUG-441 / BUG-442 (a8-assembly, confirmed limit): OCCT's STEP writer emits no OVER_RIDING_STYLED_ITEM for an App::Link colour override, so a per-occurrence colour is a declared loss (`instance_colour`) in the STEP comparison; the raw Part 21 entity counts and, since wave E, the straight-edge lengths measured from the file's own coordinates and declared unit are the reader independent of OCCT (curved edges and placements are still read only by OCCT).
- BUG-800 (a1-sketch-dxf, limit; E2 improved): CAD.SKETCH.TEXT records each string and its settings on the sketch (`FoamCADText`); `edit` = N rewrites text N in place (one undo step, unchanged settings kept) and the Sketch Text dialog's Text chooser fills its fields from an existing text. The dialog draws the outlines live in the 3D view, on the sketch's plane, as the fields change. Still a limit: the letters are geometry, not a live string (constraints a user adds to glyph geometry are dropped by an edit and counted as constraints_dropped); the height is the capital-letter height, and fonts other than the bundled osifont are looked up by file name in the Windows Fonts folder only. **Source done 2026-11-09 (native check pending): CAD.SKETCH.TEXT also creates a SketchText annotation (App::FeaturePython `<Sketch>_TextN`, properties Text/Height/Tracking/Angle/Font; editing a property in the property panel regenerates the glyphs); cad/sketch_transform.py `write_text`, `SketchTextAnnotation`. Test/waveG_native_check.py [800].**
- BUG-801 (a1-sketch-dxf, fixed E2): CAD.SKETCH.RECTANGLE draws the rectangle in all four of the native tool's methods (corner, centre, three_point, centre_three_point) with the native tool's constraints (H/V when square to the axes, Parallel + Perpendicular when turned, a Symmetric construction centre for the centre modes), one undo step; the 3-point and centre 3-point ribbon buttons route to it in `ribbon_routes.csv`. The buttons still open the native interactive tool for mouse picking; its method is chosen by finding the tool's method combo box (4 entries, unnamed), so a stock-UI change to that widget would need select_rectangle_method updated.
- BUG-802 (a1-sketch-dxf, limit; E2 improved): SKETCH.EXPORT.DXF on R2000 writes every curve exactly: ELLIPSE for a counter-clockwise ellipse or elliptic arc, and SPLINE (clamped, rational where needed) for B-splines including periodic ones, clockwise ellipses, hyperbola and parabola arcs; R12 still writes those as polylines (R12 has no SPLINE or ELLIPSE). Constraints and dimensions are not written: DXF has no public constraint entity (AutoCAD keeps parametric constraints in undocumented ACAD_ASSOCNETWORK objects), so a DXF round trip reproduces the outline, not the constraints. **Source done 2026-11-09 (native check pending): XDATA carries sketch constraints through DXF (Test/test_dxf_xdata_constraints.py passes in CPython).**
- BUG-803 (a1-sketch-dxf, limit; E2 improved): CAD.SKETCH.PATTERN.LINEAR with `parametric` makes the native Sketcher array (construction spacing lines held Equal / Parallel / Perpendicular with a driving spacing Distance), so changing that dimension moves every copy; `clone` also holds the copies Equal to the seed. Rows of a parametric pattern step square to the columns, to their left. Still a limit: CAD.SKETCH.MOVE, ROTATE, SCALE and the circular pattern rebuild constraints from their type, geometry, position and value because Sketcher.Constraint has no copy; a constraint referring to geometry outside the selection is not carried (constraints_dropped), and circular copies are not parametric: Sketcher has no polar-array API, and constraint-built polar copies proved redundant with the carried constraints. **Source done 2026-11-09: CAD.SKETCH.PATTERN.CIRCULAR parametric=true (PolarStep Angle constraint drives every copy); Test/test_polar_parametric.py passes (stub sketch); Test/waveG_native_check.py [803] solves it for real (pending).**
- BUG-900 (a10-ux-shell, limit): the per-user installer (Distribution/FoamCAD-installer.nsi: MultiUser current-user, .FCStd association, repair/modify, opt-in update check, no network, no HKLM) was never compiled or run here (no makensis); it is covered by static unit tests only. foamcad/release/installer.py audit_nsis still requires admin-install markers (RequestExecutionLevel admin, MUI_PAGE_LICENSE, MUI_PAGE_DIRECTORY, SetRegView 64) that conflict with the per-user design; the lead must reconcile the audit with BUG-761's intent.
- BUG-901 (a10-ux-shell, limit): BUG-365 (rubber band stuck after an offscreen save) is mitigated, not root-caused: captures force the FramebufferObject renderer and the Save Picture dialog is guarded; the C++ cause is unfixed and no live rubber-band test exists.
- BUG-902 (a10-ux-shell, limit): Print, Print to PDF and Print Preview are stock FoamCAD commands reached from the File ribbon; the print dialogs were not driven by the GUI check. Named views store the camera only (not draw style, section planes or visibility); the frame-time chip is per session and measures 3D views only.
- BUG-990 (c1-drafting, limit; E2 improved): the Drafting tab's interactive tools are the stock Draft commands; they edit the document directly and the history records them as native checkpoints (not typed facade commands), like the native Sketcher tools. Every Draw/Modify button now has a typed equivalent for agents and scripts: `DRAFT.MODIFY` trim_extend (to a boundary object or by a distance), stretch (points inside a box move) and split joined the existing actions, so the Drafting tab has no gaps left in `Test/mcp_coverage/ribbon_routes.csv`.
- BUG-991 (c1-drafting, limit; E2 improved): Bezier Curve (B-spline menu), Split (Join menu), Path Array and Point Array (Array menu), Label and Shape from Text (Text menu) are on the Drafting tab with their stock icons, each with a typed equivalent (`DRAFT.DRAW` bezier / label / shapestring, `DRAFT.MODIFY` split / array_path / array_point). `DRAFT.MODIFY` split works on open wires (the stock `Draft.split` fails on them in this Draft) and opens a closed wire at the point as the stock tool does. Still a limit: the tab is contextual as a whole (hidden in the compact preset until pinned, brought forward after Draft to Sketch / Sketch to Draft), not group by group.
- BUG-992 (c1-drafting, limit; E2 improved): `DRAFT.HATCH` offers all 8 patterns of the stock FCPAT.pat (diagonal, diagonal_left, crosshatch, crosshatch_fine, crosshatch_wide, square, horizontal, vertical); other pattern files need the stock Draft Hatch dialog. `DRAFT.SKETCH.BRIDGE` to_sketch now also holds a regular polygon's sides Equal and turns each selected Draft linear dimension whose ends land on sketch points into a driving sketch dimension (one that would over-constrain is skipped and counted). Still a limit: to_draft does not carry sketch constraints back (Draft objects have no constraints), and `DRAFT.MODIFY` offset moves a curve to the left of its first segment (positive distance): a counter-clockwise outline shrinks.
- BUG-1000 (c2-bim, limit): FoamCAD's stock `importIFC` fails against the bundled ifcopenshell 0.8.4 and NativeIFC only opens a lazy project object, so the BIM tab's IFC Import is FoamCAD's own `PUB.IFC_IMPORT` (ifcopenshell reads, FoamCAD builds the solids). It reads IfcElement bodies only: curved surfaces come back faceted (coplanar triangles are merged, a box returns as 6 faces), and 2D annotation is not read; the report lists these losses. Openings, spaces, body-less elements and the aggregation, nesting, connection, system, covering and space-boundary relations are read, and PUB.IFC_EXPORT writes them back with their original ids (BUG-1000, PLAN-024 OD-B). Since wave E the element's surface colour (shown on the view, kept as `FileColours`), material name and quantity sets (in mm units) are read (BUG-1000). An IfcMapConversion contributes its translation only; its rotation and scale are not applied.
- BUG-1001 (c2-bim, limit): the modelling buttons on the BIM tab (Arch_Wall, Arch_Structure, BIM_Slab, Arch_Roof, Arch_Stairs, Arch_Window, BIM_Door, Arch_Space, Arch_SectionPlane, levels and grids) are the stock BIM commands, registered the first time the tab is opened (a few seconds). They edit the document directly, not through a facade operation: the journal records each one as a native checkpoint (`OBSERVER.DETECTED_CHANGE`, source `native/checkpoint-only: Create Wall`; verified live in wave E, `Test/e8_export_gui_check.py`), which is reviewable but not replayable, and they have no MCP route (they take their geometry from view picks or the selection, so they carry no parameter set to route): they are listed gaps in `Test/mcp_coverage/ribbon_routes.csv`. The facade equivalents on the BIM tab are `PUB.IFC_IMPORT`, `PUB.IFC_EXPORT` and `PUB.IFC_CLASSIFY`. Stock BIM objects are exported only through their solid shape and `IfcType`.
- BUG-1002 (c2-bim, limit): `PUB.IFC_CLASSIFY` proposes a class from label words (wall, slab, column, beam, roof, ...) then from bounding-box proportions (thin slab/wall, square column, long beam, footing); everything else stays IfcBuildingElementProxy, and the result is a suggestion the user edits in the IFC Export table. The proportions use the smallest plan rectangle over the directions of the body's horizontal edges (wave E), so a turned wall is recognised and its plan angle is reported; a body with no straight horizontal edge falls back to the axis-aligned box.
- BUG-1003 (c2-bim, FIXED): `PUB.IFC_EXPORT` treated an App::Part or App::DocumentObjectGroup of solids as ONE element (the container's Shape is the compound of its members and it consumed them), so a model grouped by storey exported as a single proxy per group. The IFC operations now skip containers and write their members (`handlers._export_objects(flatten_containers=True)`, `ifc_export.candidate_rows`); STEP/BREP/STL export keep the old behaviour. Found by the import-then-re-export check in Q21 [8].
- BUG-950 (b5-style3d, limit; E2 improved): the 3D sketch has a solver: `CAD.SKETCH3D.EDIT` constrain / unconstrain adds or removes coincident, fix, length, axis (x/y/z), parallel, perpendicular and angle constraints between its own points and straight segments; they are solved (least-squares, minimal movement of the free points) on every recompute, so they hold when a snapped source moves; a conflicting constraint is refused and the result reports the constraints and the remaining degrees of freedom. Edit 3D Sketch has Add constraint / Remove constraint actions. Still a limit: no tangent or equal-length constraints and no constraints on spline segments; an edge snap whose `t` was given as a point (`near`) keeps its fraction when the edge changes; a sketch is not a Sketcher object (no profile mode, no Pad/Revolve of a closed loop, no DXF export).
- BUG-951 (b5-style3d, limit; E2 improved): Style Spline's Match to edge with `linked` (Keep linked in the panel) stays linked: the matched end is re-matched to the edge on every recompute, so the spline follows when the neighbour changes; Unlink end stops it and keeps the current shape. Still a limit: Style Spline is a pole-polygon editor, not a Class-A surfacing tool. Curvature continuity of a spline with fewer than 6 poles shares poles between the two ends and the op warns; lowering the degree is an approximation within the tolerance, raising is exact. Tangent and Curvature canvas handles exist for the first and last two end poles only. A closed spline is refused for the end actions.
- BUG-952 (b5-style3d, limit; E2 improved): the curvature comb artifact also lists each interior knot with the exact curvature on both sides of it (`knots`: curvature_before / curvature_after), so a discontinuity at a knot is reported exactly, not sampled; the drawn teeth are still samples (60 locally, 40 by default in the artifact) and a spike narrower than a sample between knots can hide. The 3D sketch click-to-place snaps vertex, edge, face, then lands on the panel's Click plane: the Draft working plane by default, the plane facing the view, or a global XY / XZ / YZ plane (no longer always Z = 0).
- BUG-930 (b3-surfaces-edit, limit): `CAD.SURFACE.BOUNDARY` is a Hermite boundary-sum patch fitted by least squares to a uniform B-spline (degree 3, or 5 with a G2 side; 12 poles by default, 4 x poles samples). Each constrained edge is measured at 17 stations and refused above the declared tolerances (gap 0.01 mm, tangent 1 deg, curvature 1e-3/mm + 5 %); a G2 patch needs more poles (the check uses 40) and a G1/G2 side only holds when the edges meeting it leave their shared corner tangent to that side's support face. Two- and four-edge patches only (no n-sided patch: use Surface Fill); the patch is not a Class-A surface.
- BUG-931 (b3-surfaces-edit, limit): `CAD.SURFACE.EXTEND` tangent / curvature modes sew a 5 x 41 B-spline strip (a straight departure along the tangent plane for G1; the face's normal curvature across the edge for G2) to a copy of the face, so the result is a face plus a strip, not one re-trimmed surface; natural mode continues the surface itself. Extend to a point / face bisects the length until the gap is within 1e-5 mm (it may refuse a target beside the extension or beyond the surface's end); `whole_boundary` extends the outer edges of a rectangular face naturally; since E5 a trimmed face (any outline, holes kept) is grown as one re-trimmed face: a plane by a 2D offset of its outline, another surface by a uv offset of the outline on the surface continued exactly (refused when the measured width is outside 0.75..1.25 x the length).
- BUG-932 (b3-surfaces-edit, limit): `CAD.SURFACE.REBUILD` and `CAD.SURFACE.EDIT` remove_knot / reduce_degree refit or alter the surface and report the measured deviation; they refuse above the typed tolerance. Boundary continuity with a neighbour is kept only on the sides given in `locks` (E11: G0/G1/G2 rows held exactly, then measured; refused when the pole count or the uniform knots cannot carry the locked side); unlocked sides do not keep it. `CAD.SURFACE.UNTRIM` mode 'all' needs a finite natural range (a plane or cylinder is refused: use 'holes').
- BUG-933 (b3-surfaces-edit, limit): per-face offsets (`face_distances`) of faces at different distances on one side join into one shell since E5 (method `per_face_joined`: the per-face thicken's far skin, step walls where neighbours differ); distances on both sides of the surface still give separate unjoined skins and the report says why (`not_joined_because`). Mutual trim cuts the tool faces by the target and picks pieces by point, not by region colour.
- BUG-920 (b2-sweep-loft-fillet, limit; E4 improved): `CAD.FILLET` offers conic (`rho`) and two-distance (`distances`, asymmetric) rounds and a `hold_line` (a curve on a face beside the edge that the round touches; a radius law from its distance, 17 stations, deviation reported). Conic and two-distance rounds are built exactly on straight edges between planar faces (a quadratic rational section extruded along the edge and cut or fused; each tool is checked to lie wholly inside or outside the solid); elsewhere they are refused with the reason. The Fillet panel has Conic and Hold line modes. Still a limit: setback corners are not offered, because OCCT's `BRepFilletAPI_MakeFillet` has no vertex-blend setback parameters (the corner where three rounds meet is OCCT's own patch), and conic or two-distance rounds on curved edges or faces are refused because `makeFillet` builds circular sections only.
- BUG-921 (b2-sweep-loft-fillet, limit; E4 improved): `CAD.FILLET` `propagate=false` on straight edges between planar faces rounds only the picked edges (exact section blend; the result reports `stops_short_of`). On curved chains it still refuses a pick that does not cover the tangent chain and names the missing edges, because OCCT always blends the whole chain. `face_fillet` rounds two planar faces that need not share an edge (radius or distances, optional rho) along the line where their planes meet, over the stretch both faces cover; parallel faces are refused. The Fillet panel has a Face fillet mode (pick two faces). Face fillets between curved faces are not offered (there is no OCCT face-to-face blend binding in Part).
- BUG-922 (b2-sweep-loft-fillet, limit; E4 improved): a full round of a planar face between two planar side faces with straight, parallel side edges is built exactly (circle tangent to the three planes; `method` exact, `strip_mm` 0, a single cylinder face). Other full rounds still use the relief ladder, because OCCT's fillet fails at exactly half the wall width; they leave a strip of a few micrometres (reported as `strip_mm`, method relief, with the reason the exact build was refused).
- BUG-923 (b2-sweep-loft-fillet, limit; E4 improved): `CAD.SWEEP` `guide` takes one guide (uniform scale, as before) or two guides `[g1, g2]`: the chord between the two guides' crossings with each path-normal plane places, turns and scales the profile (33 stations, lofted; guide deviation reported and checked against the tolerance). The Sweep panel's guide list takes two curves. Two guides refuse scale, twist, orientation mode and transition (the guides set them). Still a limit: the profile is scaled uniformly between the guides (its aspect does not change); independent two-rail shape control is the surface tool `CAD.SURFACE.SWEEP2` (wave D `sweep_two_rail`).
- BUG-924 (b2-sweep-loft-fillet, limit; E4 improved): thin walls on `CAD.SWEEP` / `CAD.LOFT` also take non-planar sections (the swept or lofted surface is offset into the wall, `kind` surface offset) and, on a loft, start/end conditions, seams and Normal interior sections (each offset loop is lofted with the same conditions, seams moved to the offset loop's nearest vertex). The Loft panel no longer refuses them. Still a limit: an open section is thickened both ways only (a one-sided open wall is refused); thin with interior face tangency is refused because the offset loops do not lie on the face; a non-planar thin loft takes no conditions or seams (offsetting a conditioned loft surface fails in OCCT where its end derivative vanishes).
- BUG-925 (b2-sweep-loft-fillet, limit; E4 improved): a `CAD.LOFT` with seam vertices or interior sections whose sections have equal edge counts is lofted exactly: each edge becomes its own B-spline (lines and polynomial curves exactly, rational arcs within 1e-6 mm), slots share degree and knots, and the loft is one face per edge slot (`exact_sections` true, `section_fit_mm` 0, corners kept). Sections with different edge counts, one-edge sections (a circle has no corner to keep, and a one-edge exact build is a single high-degree span OCCT booleans reject), or tangent-to-face conditions, still use the fitted ladder (corners within the fit tolerance): unequal edge counts have no edge-to-edge correspondence to build exactly, and the face-tangent derivatives are computed on the fitted common B-spline.
- BUG-926 (b2-sweep-loft-fillet, limit; E4 improved): an interior section can be tangent to a face it lies on (`interior: [{section, face: 'Obj.FaceN'}]`, crossing angle and gap reported; a section off the face is refused), besides crossing normal to its plane. A centerline loft honours CAD.SWEEP's mode, frenet, binormal, auxiliary, transition and scale. Still a limit: the one-guide `guide` scaling is refused on a centerline loft (a loft takes `guides`); an interior condition on the first or last section is refused (use start/end); the interior face and the centreline orientation options are API-only (not yet in the Loft panel).
- BUG-927 (b2-sweep-loft-fillet, limit; E4 improved): `CAD.SWEEP` `profile_orientation=normal_to_path` also turns non-planar profiles (by their mean, Newell, plane) and turns each profile square to the path at the path point nearest to it, wherever along the path it lies. Still a limit: the profile is turned once, not re-turned along the path (that is the sweep's Frenet / binormal mode).
- BUG-960 (b6-datums-analysis, FIXED in wave E6): mean-plane and bounding-box datums made from references are driven by a `DatumDriver` FeaturePython (each datum's Placement is the expression `<driver>.Out_<i>`), so editing or moving a referenced face / body moves them on recompute; a mean plane keeps its normal side. `CAD.CURVE.COMPOSITE` is a `CompositeCurve` FeaturePython linked to its source edges and rebuilds on recompute. `CAD.CURVE.FROM_FILE` makes a `FileCurve` (a CurveFeature, spline or polyline) that re-reads its file on recompute when the file's size or time changes, and keeps the last points when the file is gone. Typed-point mean planes have no references and stay where they are.
- BUG-961 (b6-datums-analysis, FIXED in wave E6): `CAD.COMPARE.BODIES` face status is exact: each face is intersected with the other body's faces by a fuzzy boolean common at `tolerance`, and the overlapping share of its area decides (all: unchanged, none: added / removed, some: changed; reported as `overlap`, `method: boolean`). A face the boolean cannot intersect falls back to the sampled probes and says `method: sampled`.
- BUG-962 (b6-datums-analysis, improved in wave E6): `CAD.ANALYZE.DRAFT` finds undercuts exactly for every face that releases to one side: the whole face is swept along its release direction and intersected with the part (`undercut_method: swept`); a face with samples on both sides of the parting plane keeps one ray per sample (`sampled`). `pull_direction: auto` (Best axis in the panel) analyses X, Y and Z and keeps the axis with the fewest undercut, then under-drafted, faces (`pull_candidates`), and each undercut face names the first other world direction that releases it (`side_actions`). Building a core, cavity, slides or a parting surface is mould tooling, which is outside FoamCAD's scope; a zero-draft wall gives no parting edge beside it and a split face gets no edge cut into it.
- BUG-963 (b6-datums-analysis, FIXED in wave E6): the facade keeps the committed shape of every body a revision creates or changes (session memory per open document, dropped when the document closes (BUG-1190), the last 64 revisions, bodies of up to 400 faces), and Compare Revisions diffs faces (`face_diff`): a changed body, or an added feature (Pull, Fillet ...) diffed against the body it was made from (`against`), is painted per face -- changed faces amber, new surface green, unchanged grey. Bodies without both snapshots (made outside the facade, older than the store, or reopened from a file) and bodies over 400 faces keep the per-body colour and dashed boxes.
- BUG-910 (b1-solid-features, fixed wave E3 2026-10-21 for curved drafts): `CAD.RIB` draft takes 0..30 deg on straight and curved (arc, spline) parallel profiles; a curved web is the ruled walls between the profile strip and its widened copy, closed by the two strips. The profile ends are extended along their tangents to reach the part, which is wrong for a profile whose tangent leaves the part, so turn `extend` off and draw the end onto the part.
- BUG-911 (b1-solid-features, fixed wave E3 2026-10-21): the results of `CAD.RIB`, `CAD.SCALE`, `CAD.THREAD`, `CAD.DOME`, `CAD.SPLIT_LINE`, `CAD.WRAP` and `CAD.BOUNDARY.BOSS` are parametric `Part::FeaturePython` features (ReplayFeature): their scalar parameters are properties in group Parameters, their inputs are linked, and a change to either reruns the operation on recompute (also after save/reopen). A per-axis `CAD.SCALE` still turns every face into a B-spline: a non-uniform scale of a circle is an ellipse, and OCCT has no analytic elliptic cylinder, cone or ellipsoid surface.
- BUG-912 (b1-solid-features, fixed wave E3 2026-10-21): `CAD.THREAD` takes `runout` (a far-end taper over that length, 0..length-P), a whole or partial (split, D-flat) cylinder face, and an ISO 965 `tolerance_class` (6g/6h/4g6g... external, 6H/5H/7H internal) that is carried into the designation; the modelled groove is the basic 60 degree ISO / UN profile with a flat crest of P/8 (a class does not change the modelled geometry). It matches an unnamed size to the face diameter only within 0.1 P (external) or 0.25 P (internal). The modelled thread is slow to preview, so the panel hands the preview to the background job.
- BUG-913 (b1-solid-features, limit; holed faces fixed wave E3 2026-10-21): `CAD.DOME` on a non-circular outline is a B-spline loft through 24 scaled outlines ending at the apex (volume within 1e-4), not an analytic surface: no analytic surface passes through an arbitrary outline and an apex. Its sections follow the spherical cap of the equal-area circle unless `elliptical` or `continuous` is set. On a face with holes the dome is built over the outer outline and the holes are carried through it. `continuous` is ignored (with a warning) on a circular face, which is always a spherical cap or, with `elliptical`, a half-ellipsoid. **Improved 2026-11-09 (native check pending): the loft over a non-circular outline refines its section count (24, 48, 96, 192) until the volume settles to 1e-7. Remaining limit: no analytic surface exists through a general outline, so it stays a B-spline.** **2026-11-09c: convergence check in Test/waveH_native_check.py (pending run).**
- BUG-914 (b1-solid-features, limit): `CAD.SPLIT_LINE` silhouette is exact for cylinder and sphere faces and a sampled contour for other faces (the largest angle between the face normal and the view direction is reported as `max_normal_deviation_deg`); a box or other all-planar part has no silhouette and is refused. A projected or intersection curve must cross a face edge to edge to split it: a curve that ends inside a face imprints an edge but does not split the face. **Source done 2026-11-09 (native check pending): cone silhouettes are exact generator lines (root-found on the exact normal); other faces refine the contour grid (48 doubling to 384) until within 0.001 deg. cad/split_line.py; Test/waveG_native_check.py [914].**
- BUG-915 (b1-solid-features, limit): `CAD.WRAP` wraps onto cylinder, cone and plane faces only (not a sphere, torus or free-form face), the sketch plane must be parallel to the axis (cylinder, cone) or the face (plane), and a wrapped outline is sampled into a fitted B-spline whose error is reported as `max_wrap_error_mm` (bound 1e-4 mm); a wrap across a seam or beyond the face edge is refused. **Source done 2026-11-09 (native check pending): sphere wrap uses great-circle mapping from the sketch origin, torus/free-form project along the sketch normal; neither is isometric, so the report has max_stretch and a warning. cad/wrap.py _FreeMap. Cylinder/cone/plane unchanged.** **2026-11-09c: sphere/torus wrap checks in Test/waveH_native_check.py (pending run).**
- BUG-916 (b1-solid-features, limit): `CAD.BOUNDARY.BOSS` from boundary loops closes non-planar loops with a `Surface::Filling` face, which is bounded (volume bracketed, validity checked), not an exact interpolating surface; guide curves are verified against the lofted solid to `guide_tolerance` (deviation reported) and never drive its shape, so a guide that the loft does not follow is refused rather than interpolated. **Source done 2026-11-09 (native check pending): a 3 or 4 edge non-planar loop is an exact Coons patch (Part::GeomFillSurface, FillType Coons, verified to 1e-6 mm); other loops still Surface::Filling (bounded). cad/boundary_boss.py _coons; report key `coons`.** **2026-11-09c: Coons check in Test/waveH_native_check.py (pending run).**
- BUG-917 (b1-solid-features, limit): the seven Design > Features panels (Rib, Dome, Thread, Scale, Wrap, Split Line, Boundary Boss) take their picks from the selection when the tool opens; changing the pick means closing and reopening the tool. The live check types values into the panel and does not drag the in-canvas length handles, so drag-to-resize on these panels is not evidenced.
- BUG-940 (b4-surfaces-blend, limit): `CAD.SURFACE.BLEND` conic, variable-section, hold-line and rolling-ball options build a rational or sampled section and are G1 (conic, rolling ball) or G2 (cubic, hold line) only as measured by SM-30 at its stations (G0 0.01 mm, G1 0.5 deg); there is no Class-A claim. A rolling ball needs a ball side that fits between the faces (the panel previews one side at a time; a radius too large for the gap is refused), runs between two faces or along one edge shared by two faces, and refuses hold lines. A hold line must lie inside its support face within 0.01 mm and be an open edge of the same object as that face. `trim_support` (E11) cuts the support along its hold line only when the line runs from boundary to boundary of the face, and keeps a trimmed copy sewn to the blend (the support object is hidden, not edited).
- BUG-941 (b4-surfaces-blend, limit): `CAD.SURFACE.MATCH` curvature_scale other than 1 is G1 at the seam (the scaled curvature is a target of the least-squares pole fit, not a continuity class; the report gives the measured ratio against the requested scale). A chain follows the reference faces run by run and hands over at the faces' shared vertex within 0.05 mm, or (E11) on a seam inside the faces at the parameter where the nearest face changes, the faces touching within 0.05 mm; a reference face that does not run along the target seam is refused by name. The Match panel's slider is a spin box with a slider beside it, not an in-canvas handle.
- BUG-942 (b4-surfaces-blend, limit): `CAD.SURFACE.TRANSFORM` keeps analytic faces analytic for move, rotate and uniform scale; a per-axis scale turns every non-planar analytic face into a B-spline (planar faces stay planes since E5, `planes_kept`). The result is a plain `Part::FeaturePython` feature of the source: it is parametric in its options and source link, not in a sketch or dimension behind the source, and a Copy keeps the source visible; the copy follows edits of the source (it recomputes from the link).
- BUG-943 (b4-surfaces-blend, limit): `CAD.SURFACE.FAIR` works on B-spline faces, rational (weights kept) and trimmed (the faired surface is cut back to the face's outline and holes; the report gives the trim boundary shift) since E5; a periodic or analytic face is refused by name (Rebuild or Convert to NURBS first), and a trimmed face's trim edges are not continuity-held. It minimises the pole-net second-difference energy, not the true thin-plate or curvature-variation energy, and the deviation bound is enforced at a dense 61 x 61 sample grid, so a dip narrower than the grid spacing can exceed it. Holding G2 fixes three rows each side, so a face needs at least seven poles in the faired direction.
- BUG-944 (b4-surfaces-blend, limit): `CAD.SURFACE.DEFORM` bend, twist and lattice move the poles of an untrimmed non-rational B-spline face and refine (knot insertion, adaptive in u / v) until the sampled distance to the exact map is within the tolerance (default 0.01 mm, never loosened by the tool); the check samples 21 x 21 points per face, and a request that needs more than 12 refinements or 6000 poles is refused with the location of the worst point. A degree-1 face (a flat plane) needs Rebuild first for a tight tolerance. Since E5 the deformed faces are re-sewn at the tolerance (a closed shell comes back a solid); the report's `sewing` gives the seams kept against the source's, and falls back to the loose faces when sewing would drop a face or a seam. Lattice handles are typed as text in the panel, not dragged in the canvas.
- BUG-945 (b4-surfaces-blend, limit): `CAD.SURFACE.FLATTEN` unrolls plane, cylinder and cone faces exactly (with seams and holes) and other untrimmed B-spline faces by as-rigid-as-possible flattening of a grid mesh, which is not an exact developable map: the largest and mean edge strain and the area ratio are reported, and the face is refused when the largest strain exceeds max_distortion (default 1 %). A strongly curved face can give an outline that overlaps itself, which is refused as an invalid face; a trimmed non-analytic face, a cone with its apex inside, and a torus or sphere are refused. The flat face is a new feature at the origin; there is no mapping back to the 3D face.
- BUG-670 (q19-memory-bar, limit): the Q19 airliner repeated-session memory bar is measured on trimmed memory (gc, CRT `_heapmin`, `HeapCompact` and `HeapOptimizeResources` on every process heap) over 24 repetitions, slope of the last half < 5 % per repetition, plus a deceleration test and live-heap tests (`Test/q19_workload_check.py`). Committed memory still rises (private bytes 115 -> 257 MiB over 24 repetitions: +8.3 MiB/rep early, +2.5 MiB/rep late) because the allocator keeps fragmented segments; it flattens, and live heap bytes (33 -> 37 MiB) and Python objects (+0.02 %/rep) do not grow. One real native leak remains: every `PREP.HEAL` that changes a shape leaves ~1,780 heap blocks (~0.15 MiB live, far more committed once fragmented) behind. `Part.ShapeFix.FixSmallFace` is created with a raw `new` in `ShapeFix_FixSmallFacePyImp.cpp` (`PyMake`) that nothing frees, unlike the sibling `ShapeFix.Shape`/`Wireframe` wrappers, which call `setHandle(new ...)` in `PyInit`; reusing one instance (`cad/shapefix_reuse.py`) does not stop it (a clean shape retains 0, a modified one 1,763 blocks per call, measured). Fix: make `PyMake` return `new ShapeFix_FixSmallFacePy(nullptr)` and `PyInit` call `setHandle(new ShapeFix_FixSmallFace)`, then build with a fresh instance per call; this is a FoamCAD core patch and has not been applied. The check budgets the known retention (2,500 blocks/rep) so a new leak is still caught. The quadcopter fixture is opt-in (`Q19_FIXTURES=quadcopter`): its STEP export alone takes 90-120 s per repetition.

- BUG-970 (b7-cfd-cuts; wave E7): `CFD.SYMMETRY_CUT` cuts on XY / XZ / YZ or a `Custom` plane through any unit `normal` at an offset (verified by mirroring, like the axis planes); the offset has an in-canvas handle along the plane normal (D7). The cut is a parametric Part::MultiCommon of the domain and a half-space box, so the source stays in the document; the result is the new domain.
- BUG-971 (b7-cfd-cuts, limit): `CFD.MIDSURFACE` pairs opposing planar parallel walls only (a curved wall such as a tube is refused, naming 'planar'); patches of an L or T section are extended in-plane to the other wall's mid plane so they meet at junctions (`junctions_closed`, wave E7; `junction_note` only when no junction strip lies inside the solid) and `uncovered_area_mm2` / `unpaired_faces` report what was not covered. `CFD.PERIODIC_SECTOR` pairs and validates the periodic faces; the periodic coupling itself is the solver's.
- BUG-1010 (c3-ux-platform, limit): SpaceMouse navigation of FoamCAD views uses FoamCAD's native 3Dconnexion support (`FOAMCAD_3DCONNEXION_SUPPORT=Both`, NavLib active); it is present in the build and not blocked by FoamCAD event filters, but no device or 3DxWare driver was available, so motion was never observed. Checklist in `Documentation/SPACEMOUSE.md`.
- BUG-1011 (c3-ux-platform, limit): localisation covers the ribbon (tabs, groups, buttons, drop-downs, FoamCAD tooltips) and the preferences-page labels; docks, panels, dialogs and the Customize dialog stay English. One sample locale (German, machine-assisted first pass); the `.ts` is read directly, no `.qm` is compiled by CMake.
- BUG-1012 (c3-ux-platform, limit): the Quick Access Toolbar, the File menu and tooltips of buttons wrapping stock FoamCAD commands follow FoamCAD's own language, not FoamCAD's Language preference.
- BUG-1013 (c3-ux-platform, open): `Distribution/FoamCAD-installer.nsi` passes `audit_nsis` but is never compiled (no makensis in the build environment), so the installer itself is unverified (carried from BUG-900).
- BUG-1050 (d4-solid-features, limit): `CAD.LOFT` has no tangency-along-guide weight. Start / end condition weights and the Gordon-surface guided loft are real; the guided loft takes its guide curves as position constraints only, because the Gordon construction (`Part.BSplineSurface` interpolation through the curve network) exposes no tangent-continuity input along a guide (R1-B14).
- BUG-1051 (d4-solid-features, keep-features fixed in source, native check pending): `CAD.FILLET keep_features=[faces]` blends and then puts back the material the round removed inside the bounding box of the named feature faces (`cad/fillet_keep.py`; the Fillet panel's Keep features field). The footprint is a box, not recognised feature geometry. Conic/two-distance rounds work on a Body tip (BUG-920). Round corners / vertex setback needs the vertex-blend kernel tracked under BUG-920 and is not offered until that lands. Curvature-continuous blends between surfaces are `CAD.SURFACE.BLEND` (G2).
- BUG-1052 (d4-solid-features, fixed wave F 2026-11-09, native check pending): copy with mates is `CAD.ASSEMBLY.DUPLICATE with_joints` (wave E6); a mate reference (a named connector stored on a part, `CAD.ASSEMBLY.MATEREF.SET/DELETE/LIST/APPLY`) is stored as geometry-described JSON on the part (`FoamCADMateRefs`), re-found after renumbering by surface kind, radius, plane offset or axis, and mated on insert (`CAD.ASSEMBLY.INSERT mate_references=true`) or on Apply. A reference with no matching surface is reported lost, and one with several equal candidates ambiguous; neither is guessed.
- BUG-1053 (d4-solid-features, fixed wave E3 2026-10-21): a helix sweep (`CAD.SWEEP helix_pitch=`) winds about X / Y / Z or a typed direction through `helix_origin` (default the origin), or about a picked straight edge or line object (`helix_axis="Obj.EdgeN"`, the Sweep panel's Helix axis edge list).
- BUG-1020 (d1-prep, fixed in source, native check pending): `PREP.FIX_TOPOLOGY mode=self_intersection` also rebuilds ONE connected lump that crosses itself: faces are cut along their mutual intersections (generalFuse), each fragment is kept when the generalized winding number of the original skin is material (>0.5) on exactly one side, and the kept fragments are sewn into a solid. Still refused (never guessed) when the skin is open near the fold, a face crosses only itself (no other face to cut it), or the sewn result is invalid.
- BUG-1021 (d1-prep; wave E7): "similar holes" in `PREP.DEFEATURE.HOLE` means the same diameter and kind (`similar_by=size`, default) or only the picked hole's pattern (`similar_by=pattern`: a bolt circle from `direct.relations`, or a row / grid of equal steps of at least three holes); the panel's Similar by choice sets it (R4-B4).
- BUG-1022 (d1-prep; wave E7): `PREP.FIX_TOPOLOGY mode=gap close_gaps=` snaps each later body onto the nearest earlier one, keeping the first in place; `anchor=N` keeps solid N in place instead and snaps the others nearest-first outward from it (R4-m10). A chain of snaps accumulates: each body lands on the already-moved one.
- BUG-1023 (d1-prep; wave E7): Fix Topology's Close gaps defaults to the widest gap the snap must close (measured on the selection) and has an in-canvas handle that spans that gap; an Anchor field sets `anchor`. `tolerance` fields (Merge Faces / Simplify / Stitch) stay typed by design: a tolerance is not a geometric dimension of the model, so the manipulator rule gives it no handle (R4-B7, R4-B2).

## Assembly review (wave D3): what stays out (AS-1..AS-11; BUG-1040..1042)

- **Slot, Path, Cam, Universal, Profile-center and Linear-coupler mates** have no joint type in the native
  `Assembly` solver (`JointObject.JointTypes`); adding one is a solver change, which is out of scope for the thin
  core patch. Width and Symmetric exist as mates (`CAD.ASSEMBLY.MATE.CREATE`).
- **Limit mates** work on Revolute, Cylindrical and Slider joints only; the native solver reads limits for no
  other type (BUG-882).
- **Drag** (`CAD.ASSEMBLY.DRAG`, Drag component...) is move-then-solve with a live DRY_RUN preview. A pinned mouse
  drag is the stock Assembly edit mode (double-click the assembly, drag a part): the part follows the mouse while the
  native solver holds its joints and grounded parts stay put, one undo step (BUG-1042, wave E6 live check); that drag
  is a stock FoamCAD edit and is not recorded in the facade journal. There is no smart snap.
- **Mass roll-up** uses the density typed on a part, then the material library, then a stock FoamCAD material card;
  a part with none is reported unweighted, never guessed. Per-dimension configurations and design tables belong to the
  Parameters configurations (D6).
- **Insert from Explorer by drag-drop, mate-on-drop and a configuration choice at insert** are not built: the main
  window's file drop opens the file, and the 3D view has no drop hook in the stock widgets. Insert part... keeps its
  picker and Mate infers the type afterwards.
- **Toolbox fasteners** need a fastener library asset; FoamCAD adds no new asset sets.
- **Native Activate / Bill of Materials buttons** stay raw stock commands (status "native"); FoamCAD BOM table and
  Motion are the wrapped equivalents.

## Properties, history, parameters, export, capture (wave D6; BUG-1070..1075)

- BUG-1070 (d6-export, FIXED wave E): STEP / IGES take `unit` (mm, cm, m, inch, ft; Export options "Write in units").
  On OCCT 7 `write.step.unit` only relabels, so FoamCAD writes scaled copies; OCCT 8 converts the coordinates
  itself, so FoamCAD then writes unscaled (`publish.handlers.step_writer_converts`, BUG-2175). The reader gets the
  true size either way; IGES converts itself. The export reads the file back and compares its area and unit label. The stock "Unit" preference
  no longer relabels FoamCAD's default mm export.
- BUG-1071 (d6-export, FIXED wave E): STEP / IGES / BREP / glTF take `frame` (a coordinate system, datum plane or
  App::Part; Export options "Coordinate system"), glTF takes `up_axis` Y (default) or Z. A frame writes each placed
  body as its own product (the assembly tree is not kept) and skips `verify_roundtrip`. PMI is not exported.
- BUG-1180 (e8-export, FIXED wave E): one placed body exported on its own was written at the origin: FoamCAD's
  ExportOCAF2 drops the placement of a lone non-assembly shape. Its placement is now baked into a copy (STEP, IGES, glTF).
- BUG-1072 (d6-capture, limit): the Turntable "Also make an MP4 video" option needs an `ffmpeg` binary. FoamCAD ships
  none (ffmpeg is GPL); the option is enabled only when one is found in the PATH or beside the Python / FoamCAD
  installation, and the numbered PNG sequence is always written (R5-m78).
- BUG-1073 (d6-history, fixed wave E3 2026-10-21): Fix Feature offers "Edit in its options panel..." first and double-click opens the panel for Thicken, the parametric B1 features (a Parameters card that previews the edit and commits it as one CAD.BATCH undo step), and PartDesign / Sketcher / editable Part features (their stock task panel).
  Every other feature is edited through Fix Feature (each dimension, Reattach a reference...) or the in-canvas
  dimension editor; a generic "re-open the creating tool" is not built (R1-m76).
- BUG-1074 (d6-history, fixed in source, native check pending): `CAD.BODY.FEATURE_FOLDER` files the features of a PartDesign Body into nested labelled folders (a hidden property on the feature, because a Body Group is the Tip chain and cannot hold folders); the Feature Browser groups by folder. The native Structure tree (Gui::TreeWidget) still lists a Body's features flat.
- BUG-1075 (d6-print, limit): Print, Print to PDF and Print Preview are the stock native dialogs (File tab); the GUI
  evidence suite checks that they are registered, active and in the ribbon but cannot drive the modal print dialogs
  (same as BUG-902) (R5-m79).

## Viewport selection, right-click and visibility (wave V, PLAN-016; BUG-1230..1237, BUG-1310)

- BUG-1235 (v8-menu, fixed wave V): the "Use FoamCAD native RMB menu" action switches the 3D view to the stock FoamCAD
  menu; the stock menu now carries "Use FoamCAD menu" at the top to switch back (Preferences > FoamCAD still has the
  checkbox). It is added by an application event filter (`input_context.install_native_menu_return`) because under the
  None and Blank workbenches the stock 3D menu has no items for a workbench manipulator to insert beside.
- Sketch-edit right-click (v8-docs, by design): while a sketch is open for editing, right-click is FoamCAD's stock
  Sketcher menu. This is intentional (PLAN-016 Q4), not a limitation; Pointer help says so. Report a missing required
  sketch action here before changing it.
- BUG-1237 (v8-retest, confirmed in part; fixed wave V by v1, which swallows the second press when a gesture is pending): double-click on a face or an edge does not run its gesture (tangent chain,
  edge loop), because the native second press promotes the selection to the whole object before the deferred gesture
  reads it. The triple-click and Face-filter symptoms in the original report were QTest artifacts (QTest stamps every
  release 500 ms apart, so a synthetic triple never reaches `advance_click`'s count of 3). Details and measurements:
  Plan/artifacts/viewport-context-audit-20261021/waveV/V8/bug1237.md.
- Right button not owned (v1, limit): in the OpenSCAD, TinkerCAD, Gesture and MayaGesture navigation styles the right
  button drags the camera or its press is postponed by the style, so FoamCAD does not take the right button there; the
  stock menu opens on a tap as usual (see waveV/V1/rmb-ownership.md).
- Pull across several bodies (v5; changed by BUG-3951): faces picked on several bodies (faces only) are pulled
  together by one Distance in one undo step, pre-selected or armed first, with no live preview; a mix with edges or
  sketches on another body is still refused by name. The context menu still offers no Pull row for such a selection.
  Combine > Intersect for three or more bodies has no row: chaining pairwise commons does not always match a single
  boolean (waveV/V5/rows.md).
- BUG-1310 (v8-tree, fixed wave V): a new `InitGui.py` hook was written with a literal line break inside an f-string, a
  SyntaxError that stopped `InitGui` from loading, so no `FoamCAD_*` command was registered in that build (a GUI check saw
  "No such command 'FoamCAD_SelectTangent'"). Fixed. No unit test parses `InitGui.py` as a whole, so the next one is
  found only by a GUI run.
- Per-face transparency (v6 gate G-FT FAIL; addressed by BUG-3648 in PLAN-027 lane T, owner D19; GUI replay pending):
  the cause was `ViewProviderGeometryObject::onChanged(Transparency)` writing one transparency into the face material,
  with `Transparency` following Face1's material, so a per-face list made the whole body transparent or opaque. With
  SoBrepFaceSet's opaque pass (BUG-1291), `ViewProviderPartExt` now puts the per-face values back, and
  `CAD.APPEARANCE.SET faces=[...] transparency=N` stores `"N:#RRGGBBTT"` and paints it on that face only; a whole-body
  transparency covers every face. Measurements of the old state: waveV/V6/gate-GFT.md.
- Hidden faces (v6, by design): `CAD.VISIBILITY.FACES` stores the face numbers (`FoamCADHiddenFaces`) and clears them,
  with a message, when the body's topology (counts and surface types) changes; hiding every face is refused. A topology
  change that is undone after the clear does not bring the faces back. A box selection can still add a hidden face for
  an instant: `Gui/face_hide.py` removes it again on `addSelection` (a native box reads the B-Rep, not the picture).
  Only the Part view provider is mirrored (one `SoBrepFaceSet`/`SoBrepEdgeSet` per object); see waveV/V6/gate-GFH.md.
- BUG-1290 (v6, fixed in PLAN-015 W1 — faces now drawn through `ShapeAppearance`): per-face colours from `CAD.APPEARANCE.SET faces=[...]` were stored but never drawn
  in upstream 1.1: `_show_style` writes `vobj.DiffuseColor`, which the 1.1 Part view provider no longer has
  (`hasattr(vobj, "DiffuseColor")` is False; `ShapeAppearance` is the property). The stored `FoamCADFaceColors` and
  `selection_tools` are right; the picture is not. Seen in waveV/V6/fhprobe (unhidden edit of faces 6, 4, 1: 0 px changed).
- Tree menu separators (v4, not a defect): with two bodies selected, core `Tree.cpp` adds separators around a "Rename"
  item a multi-selection omits; the popup collapses consecutive separators (`separatorsCollapsible()`), so none is seen.
- Several-body panels (v5, limit): Offset Face, Fill, Fillet, Chamfer and Combine on several bodies commit one
  `CAD.BATCH` but show no live preview (geometry previews do not take a batch). A hole wall a few pixels wide on screen
  picks its rim edge on a real click, not the face.
- BUG-1250..1252 (v2, limits/open): a vertex has no "Set rotation centre" row (no stock command); "Section view" from a
  face was not seeded with that face's plane (fixed in PLAN-015 W1 for axis-aligned faces; an oblique face still opens
  at the default plane); "Plane from face" runs the generic datum command, seeded with the picked face (by design).
- BUG-1300/1301 (v7, limits): face focus does not reach parts inside an `App::Link`/`App::Part`; a view-provider
  rebuild without a shape change (an appearance edit) while focused brings the hidden faces back in the picture.
- BUG-1303 (lead, limit; follows gate G-FT): focus draws no ghosted face (default Hidden, or Keep outlines), so a face
  outside the focus cannot be clicked. Shift+click adds only faces still drawn, such as a part outside a part-scoped
  focus ("Hide Other Faces of Part"); to add a hidden face, exit focus and reselect.

## Stability and recovery (PLAN-015 W1, M0+M1; BUG-1400..1495)

Evidence: `Plan/artifacts/plan015-W1-20261022/` (one folder per agent, `INT/` for the integration).

- Autosave: the default interval is 4 minutes, so unsaved work is at most 5 minutes old (4 min tick + 60 s deferral
  cap). A checkpoint is held off while a dialog is open, a drag is in progress, a governed command runs or a previous
  checkpoint is still writing; the status bar says so. "Later" in the recovery dialog offers the same unsaved work at
  the next start, until it is restored or its source is saved; there is no discard button.
- Save interruption: tested by real process kills before, during and at the replace of a save (save-new, overwrite,
  replace) and by constructed and environmental states (read-only, missing folder, Unicode paths, disk full). Disk full
  is simulated (an injected ENOSPC), not a real full volume. A newer recovery schema is refused; there is no migration
  (schema 1 is the only one).
- Undo across documents (BUG-1441, fixed in W2): a facade edit to a document that is not the active one no longer
  leaves a "-> name" step on the active document (the facade parks the active document for the edit). A true
  two-document command keeps FoamCAD's linked undo. Related BUG-378.
- Long sessions: closing a document now releases its revision history (BUG-1481) and its MCP session server thread
  (BUG-1590, fixed in W2: +209 MiB per airliner cycle before). The §12.3 retention campaign is still not passed:
  - headless, the airliner grows +2.24 MiB of private memory per cycle with a flat live heap (allocator retention,
    BUG-1484, Limit);
  - the live GUI keeps a residual +4.7 MiB per cycle (BUG-1591, open);
  - the 30-cycle heavy-model runs need `run_checks.py --timeout 9000` (BUG-1592).
- Opening a model with 10,000 occurrences: the tree's state overlay rebuilt the feature tree on every paint, a ~31 s
  freeze that could last indefinitely (BUG-1403, fixed in W1); one ~5 s build remains after opening.
- Lost undo after Hole (BUG-1495, fixed in W2): closing an options form now hands keyboard focus back to the 3D view
  and re-activates the main window, so Ctrl+Z after Done works (100 of 100 rounds; HOLE_THROUGH campaign 300/0).
- Refusals: Fill, Hole, Round, fuzzy booleans and the per-face shell refuse an invalid or empty result instead of
  committing it. Since W2 a Fillet refusal names the failing edges (BUG-1462) and input refusals carry INVALID_INPUT
  (BUG-1461).
- Previously unlisted register rows: BUG-574, 733, 751 (not reproduced in W1), 884 (not reproduced in 7 reruns), 1064,
  1291 (per-face transparency, a FoamCAD core limit), 1301 (not reproduced in W1) stay as recorded in the register.

## Tool lifecycle, panels and handles (PLAN-015 W2, M2; BUG-1500..1593)

- Startup recovery (BUG-1500): automatic checkpoint results defer once a document, tool or meaningful input
  establishes authoring. A statusbar Recovery available control preserves deliberate review; idle startup still
  offers recovery. Deferral leaves checkpoints and notification watermarks unchanged. This closes the initial
  asynchronous offer path that could take Ctrl+Z after a valid commit; it does not establish a fix for the
  historical BUG-1593 action, whose focus was not recorded. The statusbar control is outside the470-ribbon census.


Evidence: `Plan/artifacts/plan015-W2-20261022/` (one folder per agent, `INT/` for the integration). Open after W2, plus one
behaviour change (the last item):

- Validation messages: tools explain an invalid input in their status line. Only Pull, Move, Offset, Fillet, Chamfer,
  Hole, Shell, Measure and the in-canvas pill use the shared invalid state. The assembly, mates, surface and some
  direct-edit tools still write the status line themselves (W3).
- Undo right after Done can be lost: in 1 of 1000 campaign actions, Ctrl+Z after Pull (chamfer) committed with Done
  did nothing (BUG-1593; the same case after Hole is fixed, BUG-1495). Click the canvas, or use Edit > Undo.
- Arming (BUG-1551, BUG-1573): Fillet, Chamfer, Pad, Pocket, Fill All Holes, Fix Topology, Fix All and Volume Extract
  do not wait for a pick when started with nothing selected; they show a hint. Select first, then start the tool.
- Pad with a picked Body and a free sketch targets that Body; invalid end conditions explain their actual
  reason (BUG-1512/1550). Export DXF remains available without a sketch to explain the missing selection (BUG-1572).
  Native export receipts preserve the authoring revision, and scratch exports park the source active document to
  avoid an empty GUI Undo step (BUG-1570). Serialized live checks pass: export8/0, Pad/DXF19/0 and solid-options30/0; frozen candidate retakes remain separate.
- Short-screen window fit (BUG-1542): the earlier 699x496 logical-pixel minimum fitted the 516px test screen.
  Later real-input testing found an off-screen persisted window: a Cancel target below the 1080px desktop was
  clamped by Windows. The harness now checks window/screen bounds and cursor read-back before claiming input.
- Snapping for in-canvas handles has no specification and is not implemented.
- Some CFD-prep commands still use chains of input dialogs (Bulk Rename, Split Region, Create Interface, Save
  Selection, Protect).
- Under heavy parallel GUI test load, `FoamApp.newDocument` hung twice and `fitAll` after closing a document crashed
  once (BUG-1536, not reproduced on demand).
- Core patch (Sketcher): a completed sketch element is now one undo step, including its auto-constraints (BUG-1561,
  `DrawSketchDefaultHandler.h`; FoamCAD opened a separate "Add Auto-Constraints" step).
- A part document has one active configuration (PM-5). Two occurrences of one part can still show different
  configurations: Assembly > Instances > Occurrence configuration (CAD.ASSEMBLY.OCCURRENCE.CONFIGURE, BUG-1614)
  pins a named configuration on selected occurrences. The pin is a snapshot: the configuration is evaluated on a
  copy of the part document and stored as a hidden variant solid in the assembly (with that configuration's part
  number, description and material for the BOM); the part document is untouched. A later edit of the part is not
  followed until the card's Update from part is applied. Joints are re-attached by the Replace Component rules
  (unmatched ones suspended, removed or refused, the card's choice). The part must be saved so its configurations
  are in the file.
- PartDesign fillets and chamfers lose edge names on a sketch resize (BUG-1611). PARAM.SET / PARAM.REGENERATE / a
  configuration switch find them again by geometry (the C3 edge classifier; the corners of a symmetric part are told
  apart by their place in the shape's bounding box), so the outcome depends on the shapes and not on the edit
  history (BUG-1922/1924). A feature that a regenerate suppressed is tried again at every later regenerate and
  restored when it builds; one that still fails stays suppressed and is named in a warning. Edges that cannot be
  matched uniquely (several candidates in the same place) are not guessed: the feature stays in error.
  W4 R3-D: edges are first told apart by the faces they sit between (equal-length parallel edges), follow a dimension
  edit that moves and resizes them, and an edge cut in two by a hole is taken as both pieces (and whole again when
  the pieces rejoin); a refusal names the candidate edges and the CAD.FEATURE.EDIT way out.
- Large-file open (BUG-1661/1730) has an owner-approved native cancellation hook between restored objects
  and embedded files. Native checks passed 49/0, preserving the previous document, active document, Undo and file
  bytes, then completing a retry. Serialized real Esc/Cancel checks pass78/0 at1k/10k, including early abort and GUI cleanup. Frozen retakes remain separate. Applies to files announcing 500 or more objects. Other native work remains synchronous.
- Warm new document (BUG-1653, W3b B-B): `newDocument` / Std_New is bound by native view creation. Only about 16 ms of
  FoamCAD Python runs in it; the rest (490-530 ms of 690-790 ms warm wall on a quiet machine, 1.4-1.7 s when other
  builds load the CPU) is Qt/Coin/OpenGL window setup. The 1 s warm budget holds on a quiet machine and is not
  reachable by Python work when the machine is loaded.
- Restore and preview-copy work still run on the GUI thread (BUG-1650..1655). The open-specific cancellation
  hook does not establish copyObject latency or cancellation. Observers avoid Restoring documents. Onboarding
  continues one slower retry after its initial 40 checks, and stops if the original document closes or is replaced.
- Repeated open/close can still hang or fault in native Qt paths (BUG-1710/1750; BUG-1536 class). Historical
  Pavilion runs blocked in QBasicMutex::lockInternal from several painting/deletion paths. Available evidence
  does not establish lock ownership or one cause. A later 10k run produced two fatal-AV diagnostics, including
  onboarding visibility recovery during restore, followed by QImageReader/QIcon/QDockWidget mutex stacks and
  Windows AppHang closure. The unsafe onboarding fallback and incomplete joint attachment were corrected;
  neither correction proves this native Qt class resolved. Keep failed records and require repeated-open retakes.
  Evidence: Plan/artifacts/plan015-W3-20261023/B-F/ and plan015-W4-20261024/lead/core-exit-audit/.
- Diagnostics and help (PLAN-015 M6, N9-29, BUG-1900..1904): the next-action text for handler refusals is added by one
  table in `foamcad/facade/params.py` (`_NEXT_ACTION`), keyed on the handler's wording; a handler family that words a
  refusal differently from the sampled 71 paths gets no hint until a row is added. Per-command help is compared to
  the `TOOL_SCHEMAS` data table and the facade parameter table only; the live option panels (built in GUI code) are
  not enumerated, and the 253 ribbon buttons with no facade operation (view/native commands) show tooltip and place only.
  The silent-input cases found in that audit now refuse (BUG-1901..1904; W4 H-4). The sampled message
  score and data-table help audit do not establish complete live-panel option coverage.
- Reimport and the Replace preview (PLAN-015 H-2, BUG-1883 / BUG-1884, built; limits below): `DOC.REIMPORT.STEP` and
  `DOC.REIMPORT.DXF` (ribbon File > Import > STEP > Update from File..., card `FoamCADReimportCard`) re-read a changed
  file into the same object and list, before anything changes, which mates, drawing dimensions, sketch constraints and
  features are kept, moved, ambiguous or lost (C3 identity rules; nothing ambiguous is re-attached). `CAD.ASSEMBLY.REPLACE`
  now has a PREVIEW_ONLY result and the Replace card a Preview button. Limits: STEP reimport updates one plain
  `Part::Feature` from a file holding that part (`solid=N` picks one of several). It is read with the scale of the
  import and follows a part that itself moved in the new file; a body of a document saved before PLAN-038 lane 21d does
  that from its second update on, as its place in the file was not kept. Colours and the assembly structure of the
  file are not re-read (the colours are dropped and reported as a loss, use a fresh Import STEP for them); DXF reimport
  rebuilds one sketch in place and drops Coincident constraints (regenerated from the file) and any constraint whose
  geometry has no unambiguous match; named regions are reported through the facade's reconciliation report and a region
  that cannot be mapped sends the update to review. A reimport of a mated part whose faces were renamed by the file is
  matched by geometry only. Evidence: Plan/artifacts/plan015-W4-20261024/H-2/.
- STEP export (PLAN-015 F-B and W4 H-11, BUG-1842, 1880..1882): a `unit` other than mm, or a `frame`, keeps the assembly
  tree (parts, groups, links, bodies inside a placed part). What cannot be mirrored (a link array, a transform link, a
  copy-on-change link, a link without a target, a lone exported link that a frame would have to move) is refused with
  the object and the reason, nothing written; objects without geometry stay out and are listed (`tree_omitted`). User
  data is written as STEP property sets (PROPERTY_DEFINITION on the product, text values) and listed in the receipt
  (`user_properties.carried` / `.not_carried`); a value that is not text (a link, a placement) and every property on an
  IGES export is a listed loss with its reason. User data = a dynamic property that FoamCAD did not create: not in a
  FoamCAD group or a group name the product itself uses, not `FoamCAD`-named, not on a FoamCAD feature, plus the
  BOM/custom properties set by `CAD.PART.METADATA.SET` / `CAD.PART.PROPERTIES.SET`; a user property placed in a group
  that carries a product-internal name is treated as internal. FoamCAD's own STEP import does not restore the
  properties (OCCT does not expose them); only a text reader sees them. A set `ShapeMaterial` is still not carried.
  R2000 DXF now passes ezdxf 1.4.4 `readfile` plus `audit()` with no error and no fix, and the ODA File Converter
  27.9.0 (the product writes table handles for AC1015); neither is AutoCAD, which was not available. The declared
  default stays R12 (widest compatibility for CNC consumers); R2000 is opt-in.

- CFD prep and naming (PLAN-015 F-C / H-10, BUG-1860..1865, 1901): an extracted or capped opening is named but stays
  `unclassified` unless the user supplies an explicit `port_roles` entry or uses `SEM.SURFACE.CLASSIFY`
  (Regions panel, Classify...). Roles are never inferred from a name such as "Inlet" or from where a face lies.
  Re-running extraction on edited walls replaces the stale fluid in one undoable step; region names and roles
  are retained where identity resolves them, and losses are listed for review. Naming a face that another published region already holds
  commits with a warning (publication stays blocked by PARTITION.OVERLAP until the regions are merged or one is
  reclassified), it does not move the face. A no-op `PREP.AUTO` is treated as read-only (no revision), so it also adds
  no Undo entry.

- Drawings and silent commits (PLAN-015 F-D, BUG-1820..1822, 1800, 1902..1904): the Base View panel passes a selected
  assembly as `assembly=` so the view follows it; selecting an assembly together with loose solids is refused. The PDF
  that TechDraw writes (Qt) draws every label as outlines; FoamCAD adds an invisible text layer (render mode 3,
  incremental update) from the sheet's own labels, so the text is searchable and copyable but is the FoamCAD
  rendition of the labels (position and size from `sheet_content`), not TechDraw's glyphs. The Qt writer emits no text for any label font (probe: Arial, Segoe UI, Times New Roman, Courier New, osifont and the default all give 0 text operators,
  0 font programs), so BUG-1821 stays an overlay (PLAN-015 W4 H-3). BUG-1822 (H-3): default placement keeps views, the detail circle, the BOM and the
  title inside 12 mm margins, the BOM is sized from the data sheet's real column widths, and a dimension flagged DANGLING/REVIEW is moved to free paper
  (a DANGLING dimension uses TechDraw's text-only rendering until it resolves; REVIEW retains its rendering). The overlay words come from `sheet_content`, so they do not sit exactly
  under TechDraw's printed labels. New detail views retain their requested model point and reproject it when a model edit moves the bounding-box centre. Legacy details without that point require explicit recapture or recreation; their original point cannot be inferred after an earlier edit. Native qualification of these drawing corrections is tracked in PLAN-015. `CAD.FILLET`/`CAD.CHAMFER` with no edges or faces, `CAD.HOLE` with neither `face` nor `position` and
  `CAD.DATUM.CREATE` with no reference, position or plane are refused (PLAN-015 W4 H-4, BUG-1902..1904; they were
  documented defaults that committed with a warning); an unknown `target_body` and a `DIRECT.MOVE.BODY` with no
  position, rotation or `up_to` are refused too. To round or bevel every edge pass every edge index. A linear or
  circular pattern of a Hole, Pocket or Groove in a Body is accepted when it removes material; picking the wall
  faces of such a feature with 'Pattern faces' patterns the owning feature (BUG-1800; the result warning names it).
  Walls of a hole that is itself a pattern copy extend that pattern (one MultiTransform of the source feature, the grid
  of both patterns; the earlier pattern stays in the tree), and the wall of a through hole in a non-Body solid patterns
  as a live Part feature (W4 R3-D). A pattern made this way follows the Body's own frame, so a circular pattern turns
  about the Body's origin axis.

- Surface Trim pick anchors (BUG-1840) can only be derived for a document saved before the fix while its picks still
  lie within 1 mm of the faces (the Anchors are derived on load/first recompute and the migration is recorded in
  the feature's `AnchorNote`). A pre-fix document whose upstream edit already moved the surface far enough to leave
  a Trim invalid keeps its fixed XYZ picks and still refuses, naming the distance; re-pick the point once.
  The Gordon refine ladder (BUG-1841) stops when its rungs show the tolerance cannot be reached, or after 120 s;
  the refusal then lists every samples value tried and the best fit.

- Edit Dimension now re-attaches dependent fillets and chamfers by geometry, with a warning (BUG-1802, W4 R3-B),
  as does PARAM.REGENERATE (BUG-1611/1922/1924). Truly ambiguous or lost edges still refuse and name candidates
  and the repair route. Native Sketcher edits have a separate recompute path and may still roll back; they were
  not qualified by the Edit Dimension checks. The later W4 lead check qualifies a real canvas constraint-label click followed by Edit Dimension (12/0 assertions, int6-gui-small-options); it projects the native label fields instead of guessing a pixel offset.
- Stall monitor and crash diagnostics (PLAN-015 W4 H-8, BUG-1751/1632/1750/1761/1762/1823). The monitor no longer
  reads another thread's Python frames (that walk faulted inside CPython, four crash dumps); the in-process sampler
  is opt-in (`FOAMCAD_STALL_STACKS=1`) and `FOAMCAD_STALL_NATIVE=1` now starts the out-of-process watcher
  `Gui/native_stacks.py`. The heartbeat timer is coarse unless `FOAMCAD_STALL_TIMER=precise`; this is NOT a fix of
  the hang class: a GUI session still hung with the coarse timer (`Plan/artifacts/plan015-W4-20261024/H-8/coarse1-stall-native.txt`:
  GUI thread and a WINMM timer thread both in `QBasicMutex::lockInternal` under `QCoreApplication::postEvent`, no
  holder). A second hang (`fix4-stall-native.txt`) was an exception inside `malloc` during a QFactoryLoader plugin
  scan in a dock repaint, after which the crash handler itself blocked in `MiniDumpWriteDump` (0-byte `.dmp`): a
  heap fault in the allocator formerly left no usable dump and looked like a hang. W4 R3-C replaced in-process
  dump writing with the helper below and live-verified abort, terminate, access-violation, heap and heap-lock modes.
  An OS-raised fail-fast that bypasses all registered handlers can still leave no dump (BUG-1632 remains partial).
- Heap corruption in the assembly journey (PLAN-015 W4 R3-C, BUG-2076/1823, fixed) and crash dumps (BUG-2070/2074/2075). `Gui/assembly_tree.py` kept QTreeWidgetItem wrappers of FoamCAD's native tree in `_MARKED`; the native tree deletes those rows when a document closes, PySide cannot see it (not a QObject), so `clear_offenders` wrote into freed memory (access violation in `clear_offenders`, later 0xC0000374 in an unrelated malloc). Rows are now re-found by text. FoamCAD.exe writes crash dumps through a helper process (`FoamCAD.exe --foamcad-dump-helper <pid>`, one idle ~22 MB process per session) because MiniDumpWriteDump in a heap-faulted process blocks; startup pruning of dumps is logged in fault.log (`crash_dump_total`); native-watcher files are per pid. Evidence: `Plan/artifacts/plan015-W4-20261024/R3-C/`.
- (Historical, Qt/PySide 6.8.3; the S10 stack bundles PySide 6.11.3, which has the PYSIDE-3463 fix — see the S10 entry below.) Bundled PySide6.8.3 has the upstream PYSIDE-3463 ownership defect in `QObject.thread()`. A first-chance PLAN-015 diagnostic captured a corrupted cached main-QThread during image-plugin initialization. GUI dispatchers now obtain their owner with static `QThread.currentThread()` instead of the affected getter. This avoids transferring the main-thread wrapper to a short-lived dispatcher. Native lifecycle qualification is tracked separately; the historical native fault classes above are not closed solely by this source change.
- Bounding-box preview while the camera moves (PLAN-015 M4 P-C/P-E, `Gui/interaction_lod.py`) is OFF by default: with it on, sketches, datums and annotations vanished during every orbit of a large model, which users read as the model disappearing. It is opt-in (Preferences > FoamCAD > Performance, `FastOrbit`); when on, a model with at least `FastOrbitMinObjects` bodies (default 1000; sketches, 2D objects, datums and origin features are not counted or boxed) is drawn as grey axis-aligned boxes of its visible bodies while the camera moves and as the real scene 250 ms after the last camera change (1 s watchdog). It never attaches while an object is in edit, a task dialog is open, or a FoamCAD tool, preview, face focus, context edit or sketch station is active. Colours, transparency and rotated-part outlines are not shown while moving; picking never sees the boxes; the settled image is pixel-compared in `Test/m4pc_lod_check.py`. The cause is not removed: 10,000 bodies cost about 60-130 ms a frame in Coin (about 11 microseconds a body), so with the default (off) the large-model 33.3 ms frame budget is NOT met, and even with boxes the frame stays at about 33-36 ms median (p95 40-44 ms) against a 16.5 ms empty-scene floor.
- Sliced (cooperative) autosave (PLAN-015 M4 P-D/P-D2/P-J, core `App::Document` save-copy session + `Gui/autosave.py`) writes the recovery copy in short GUI-thread slices and validates it before promoting it; it is ON by default since BUG-2349 r5 (`AutosaveSliced`, or `FOAMCAD_AUTOSAVE_SLICED=0` turns it off): a document the worker cannot write (an unsaved one) was otherwise checkpointed by one GUI-thread saveCopy (655-671 ms on the pavilion). The history observer's snapshot is now incremental (M4P-J: only objects that signalled a change, plus their `InList` dependents, are re-read; an idle-time catch-up drains big bursts), which took the 10,000-body begin from 2.3 s to 7 ms in steady state. Before r5 it stayed off because the first checkpoint after a mass edit is still not guaranteed under 100 ms: opening the 10k fixture reveals its hidden shapes (10,514 visibility edits, `Gui/onboarding.py`), and the first `beginSaveCopy` then pays `foamcad.observer.diff` plus journaling of those 10,514 changes (about 270 ms in one of two final runs; 37 ms in the other, depending on whether an earlier reconcile consumed the edits). Undo/redo/abort/restore, a missing shape cache, or an object with more than 400 dependents force the full walk (about 1.8 s on 10k). The catch-up's own slices reach 150-190 ms on 10k (Python GC pauses while 10k snapshots are built, not the reads). A slice aborts and the autosave restarts if the document changes under it. With no worker (FOAMCAD_WORKER_SAVE=0, FOAMCAD_EXECUTION=inline, or a core budget under 2 with no scheduler pool), a document edited faster than a sliced session can finish (three sessions in a row aborted by edits) gets one blocking GUI-thread saveCopy checkpoint: about 655-671 ms on the pavilion in the GUI (778-890 ms headless) and 150-165 ms on a 1k-link assembly. m4pd_sliced_gui_check records it live (editing_load "150" sync_checkpoint_ms). With a worker (the default) continuous editing never blocks (BUG-2586).
- Single-pick fast path (PLAN-015 M4 P-I, core `SoFCUnifiedSelection`): a plain click whose front hit is a face now does a single ray pick instead of pick-all; edge and vertex hits, and tools that ask for every hit, keep the legacy pick-all. Switch: `User parameter:BaseApp/Preferences/View/SinglePickFastPath` (default true). The same change stops every `SoFCSelectionRoot` being touched on each click (the click-13 highlight flip). 2,000-body click p95 measured about 72 ms in diagnosis; 10,000-body selection stays about 430 ms median, of which about 180-200 ms is Coin's native repaint, so that 100 ms budget is NOT met.
- Viewing while an agent works (BUG-2166). During an MCP request, a recompute or an OCCT boolean now keeps the window processing events: middle-drag orbit, Shift+middle pan and wheel zoom work; left/right clicks, keys and editing stay blocked until the request ends. Remaining limits: (a) refine (`makeElementRefine`) and per-feature bookkeeping still run 0.4-0.8 s without progress, so the view can hitch that long (before: 11-12 s on `Test/busy_navigation_gui_check.py`); (b) work outside recompute and OCCT progress (export, standalone validity checks, Python loops in handlers) can still pause the view; (c) an agent request holds the one progress sequencer, so nested progress bars inside it (CFD interface report BUG-551, publish handlers, assembly-scale cancel BUG-1661) no longer advance or offer their own cancel; (d) shapes with 500+ faces (`Mod/Part/BackgroundMeshFaces`, FoamCAD default since profile r10) are display-meshed on a worker thread, so the previous picture shows until the new one is ready.
- Display sag and angle caps (BUG-2167, BUG-2268). `Mod/Part/MeshDeviationMaxAbsolute` (FoamCAD default 2 mm since r12; 5 mm in r10, 0.5 mm in r11; 0 turns it off) caps the absolute display sag, and `Mod/Part/MeshAngularDeflectionMax` (5 deg since r12, 15 deg in r11; 0 turns it off) caps the angular deflection every object stores (28.5 deg in older files). Both apply at draw time, so old documents draw smooth too; a profile still holding a value an earlier revision seeded is moved to the r12 one, any other value is kept (BUG-2276). Big models with many curved faces now take more triangles and memory to draw. An object's View-tab Deviation / Angular Deflection can still make it finer (CAD.DISPLAY.SET), but not coarser than the caps.
- Dependency stack S10 (PLAN-017, 2026-11-05): OCCT 8.0.1, Qt/PySide 6.11.3, Python 3.14, VTK 9.6.2, Boost 1.90;
  SMESH, CalculiX and FEM are no longer built or bundled (FoamMesh meshes). The app-local Qt 6.8.3 `Qt6Widgets.dll`
  overlay for BUG-2163 is dropped: Qt 6.11 carries the QTBUG-136074 fix, and 390 accessibility/model-tree churn
  cycles with three external UIA clients gave 0 crashes (bounded, synthetic stress). BUG-1750 did not reproduce in
  710 open/newdoc cycles on Qt 6.11.3 but stays open (an unloaded machine; too few cycles to exclude its rate).
  Evidence: `Plan/artifacts/dependency-update-20261105/stability/REPORT.md`.
  OCCT 8 behaviour changes handled: the STEP writer converts to `write.step.unit` itself (BUG-2175, see BUG-1070);
  auxiliary-mode sweeps no longer use curvilinear equivalence, which distorts the profile on OCCT 8 (BUG-2177).
  Limit: on OCCT 8 an auxiliary spine of a different length from the path is matched by normal-plane projection,
  not arc length, so such a sweep can differ from the OCCT 7 result; no check covers that case yet.

## Rebrand to FoamCAD (PLAN-018, 2026-11-06; BUG-2182, BUG-2183)

- Names only: icons, images, stylesheets, splash, layout and artwork file names are unchanged, including icon resource names, the default icon theme name and the preference-pack keys (they are data identifiers). The TechDraw SVG templates keep their original XML namespace prefix, because templates in users' files depend on it. Licence texts, copyright headers and NOTICE keep their original wording, and the README's "Origins and licence" section states where FoamCAD comes from.
- Files: `.foamcad` is the native format. `.FCStd` files still open. In the GUI, Save on a document opened from `.FCStd` goes through Save As and proposes the same name with `.foamcad`, so the old file is never silently overwritten; a script's `doc.save()` writes back to the `.FCStd` it was opened from. The backup, macro, material and parameter files are `.foamcad.bak`, `.foammacro`, `.foammat` and `.foamparam`.
- Scripts: the old module names still import, through an alias to `FoamApp` / `FoamGui` (`src/App/FoamLegacyNames.py`). Two renamed preferences (`Mod/Arch` IFC FoamCAD-properties, `Mod/Start` ShowOnlyFoamCADFiles) are copied once from their old keys.
- Translations: 144 BIM strings whose source text changed are now untranslated, so they show in English until they are translated again.
- Help: links to the upstream website, wiki and forum are removed. Macro > Download stays greyed out (it had no FoamCAD source), and Std_OnlineHelp (F1) has no online target.
- Preference packs keep their stock display names.
- IFC import fails with ifcopenshell 0.8.5 (`'Settings' object has no attribute 'USE_BREP_DATA'`, BUG-2182). This predates the rebrand; the old tree fails the same way.
- `q19_workload_check`'s "growth is decelerating" verdict flips on noise at its 0.75 bar (BUG-2183). The airliner workload retains about 2.3 MiB per repetition in both the old and the renamed tree.
- Not run: the installer install/uninstall round trip (paused by the user); the installer is built.

## Multi-core kernel and core budget (PLAN-019 P1, 2026-11-07; BUG-371, BUG-2192, BUG-2193)
- One setting decides how many cores compute: Preferences > FoamCAD > Performance > "Cores used for computing" (0 = automatic, which is `clamp(logical cores - 2, 4, 8)`). `FOAMCAD_CORE_BUDGET` overrides it. The GUI process's own OCCT pool picks up a change only after a restart; workers read it per job. Existing installs keep a previously saved resource-scheduler budget.
- Offload workers get a memory cap of max(4 GiB, 1.5 GiB x budget), held under 60% of physical memory. A worker that runs out reports "Memory limit: ..." and leaves the model unchanged; the ring Boolean that used to fail with "Null shape" (BUG-371) now commits.
- Validity checks (`TopoShape::isValid`, `analyze`, Boolean/Section input checks, the Part Boolean result check) run OCCT's shape analyser serially: its parallel mode gave different verdicts for the same shape (BUG-3903, a split K05_loft read invalid 8 of 18 times). `FOAMCAD_OCCT_PARALLEL_CHECK=1` turns the parallel check back on for measurement. `MeshPart.meshFromShape` meshes in parallel (about 3-4.5x, identical meshes); `FOAMCAD_OCCT_SERIAL=1` makes both serial. Core patch in Part/MeshPart: those calls had no parallel flag.
- The Part bindings release Python's lock around OCCT Booleans, checks, tessellate, fillet/chamfer/thickness and file I/O, so Python threads keep running during long shape calls. `FOAMCAD_GIL_RELEASE=0` restores the old behaviour. The GUI thread keeps the lock while the progress tick hook is set. Core patch in `TopoShapePyImp.cpp`: the bindings held the lock for the whole call.
- Such lock-free calls on the same shape data are serialised against each other, but code that holds the lock and touches the same shape at the same time (a recompute, display meshing) is not protected (BUG-2193).
- `Shape.fuse` element-name digests vary from run to run (BUG-2192); counts and volume are stable.
- STEP import is single-threaded: OCCT offers no parallel option. generalFuse uses about one core on many small tools.
- makeOffsetShape, makeOffset2D, generalFuse, slice and removeSplitter still hold Python's lock.

## Change sets and replicas (PLAN-019 P2 core patches)

Core patches (each carries a FoamCAD comment at the site): `App::Document` change journal (`DocumentP.h`, hooks in `Document.cpp`, `ChangeSet.cpp`) and the `Document::Status::ApplyingChangeSet` bit; `PropertyContainer::SaveSubset`; a `Document::containsLabel` override that returns false while a set is applied; two `Part/App/PartFeature.cpp` guards (element-name cache in `Feature::onBeforeChange`, `FilletBase::onChanged`) that stand down while a set is applied.

- Status flags other than Touched/Invalid/Error/ViewType are not carried by a change set.
- A mid-stage error during `applyChangeSet` leaves the replica partly applied; the caller must resync from a snapshot.
- Label uniqueness is not re-negotiated while applying; labels arrive as the master had them.
- View-provider properties are not part of a change set.
- The tombstone list is capped at 100000 entries; a replica older than the floor gets `FoamApp.ResyncRequired`.
- `applyChangeSet` clears Spreadsheet cells and empties `ExpressionEngine` before restoring them, because both property types restore additively; the cell clear reaches the Spreadsheet module through the object's Python `clear()`.
- A replica's own undo/redo advances its `ChangeSeq`; a replica driver keeps the applied-through master sequence itself and re-anchors with `adoptChangeSeq`. `Document.commitTransaction` leaves the application-level active transaction set, so call `FoamApp.closeActiveTransaction()` after applying a set.
- Redo of an applied set leaves the restored objects Touched, as any redo does.
- `AttacherEngine` is derived from `AttacherType` on every file load, so a loaded copy differs from the in-memory master in that one index; `_ElementMapVersion` is a save marker. Neither is a change-set defect, and comparisons skip both.
- Shape payloads relayed by a replica are content-identical but not byte-identical to the master's (3 of 9 files equal in the box case).
- Pre-existing: after a spreadsheet cell with an alias expression has been read (`Sheet.get`), `renameProperty` on a dynamic property of another document raises TypeError after renaming, so the journal misses the rename.
- While a change set is applied (`ApplyingChangeSet`), property `onChanged` side effects are suppressed and the master's values are pasted back. The applied state is the master's, so derived values (e.g. `PartDesign::Hole.ThreadDiameter`) are not recomputed on the replica. The allow list is empty. A class that needs its callback during apply must be added to it explicitly (BUG-2206).
- While applying, `Document::addObject` from inside an object's code returns no object, so auto-created children (TechDraw weld symbols, TileWeld) arrive only through the change set, not twice (BUG-2203).

## Hang watchdog, icon pre-cache, off-thread capture (PLAN-019 P8, 2026-11-07; BUG-1750, BUG-1761, BUG-1762, BUG-2190, BUG-2191)

- **Hang watchdog:** runs in every session unless `FOAMCAD_STALL_NATIVE=0`. After 5 s without a GUI heartbeat it writes a minidump and native stacks to `Diagnostics/` (newest 5 kept), then asks the user to keep waiting or close and restart from the last checkpoint.
  - This is containment, not a fix for BUG-1750, BUG-1761 or BUG-1762.
  - Legitimate GUI blocks over 5 s also prompt.
  - Evidence runs get the dump only, with no dialog.
  - Restart is a hard terminate after the user's click; the next start forces the recovery offer.
- **Icon pre-cache:** `icon_cache.warm()` primes the image plugins and `transparent.svg` synchronously (about 24 ms). The 580 stock icons are primed in about 16 ms idle slices after the main window shows; the longest measured slice was 31.6 ms.
- **Off-thread capture and update check:** the turntable MP4 is encoded by a `QProcess`, and the update check runs on a worker thread (BUG-2190, BUG-2191). `make_video` still blocks and remains for headless use only.
- **Hang-cycle gate:** `Distribution/hang_cycles.py` never counts a not-run chunk (for example a lock timeout) as passed.
- **GC freeze at startup:** the first visible idle turn runs `gc.collect(); gc.freeze()` (`icon_cache.settle_gc`, about 100-230 ms once, at idle), so the ~150k startup objects leave the cyclic collector. Before this, one full collection (~225 ms) fired mid-operation and failed the Pavilion feature-tree (250 ms), ribbon-refresh (600 ms) and event-loop-gap timing checks intermittently. `FOAMCAD_GC_FREEZE=0` opts out. Frozen objects are still freed by reference counting; only cyclic garbage that forms from them afterwards is never collected. Residual: a 90-220 ms native `processEvents` gap during the update-check fetch remains (bar 500 ms), unattributed to P8 (reproduces with icon warm, GC freeze and watchdog all off).
- **q19 airliner retention (BUG-2208):** private bytes grow about 2.7-3.3 MiB per edit/heal/save cycle on the airliner, and the q19 workload check fails its 0.5 MiB/cycle bar. This predates PLAN-019 (failed runs since 2026-11-06). It is allocator fragmentation from the facade save path, which re-reads and re-parses the 47 MB workflow property on every save. Live heap bytes are flat.


## Background scheduler, async display, stepped open (PLAN-019 P3-P7 wave 2, 2026-11-07)

- **Scheduled by default:** facade operations started from the GUI run in a worker process pool and are applied on the GUI thread when they finish. Set `FOAMCAD_EXECUTION=inline` to run them synchronously (debug only). The Python console and macros always run directly (D5).
  - Operations always queue and run in order; a repeat does not replace the waiting one (BUG-4814).
  - Only GUI call sites that pass `then=` run in the pool (tool panels and most ribbon commands); they return a pending receipt and the tool stays open showing "Working in the background..." until the result is applied. A call without `then=` still runs on the GUI thread (BUG-2227). Read-only paths stay inline.
  - JobManager workflow steps still call `facade.execute` unless they are given a `step_runner`.
  - An idle worker that is old or large is replaced, one at a time (BUG-4809). Otherwise pool workers exit only on a shutdown request or their idle timeout. A worker whose GUI process died (crash or force kill) stays alive and keeps `bin/FoamCADCmd.exe` locked until it is stopped (BUG-2235).
  - Handler side effects that need a view provider do not run in a worker. Objects a worker creates get the stock Part display (BUG-2236), and sources a command replaces are hidden through the document `Visibility` property (BUG-2237). Custom view providers (for example the Draft array) are applied only when the command runs on the GUI thread.
- **Worker file base:** workers are built from the document's own file plus the change journal from sequence 0, guarded by the file size and mtime captured when the pool binds.
  - A file rewritten with the same size and mtime, or changed before the pool binds, is not detected (there is no periodic digest check or worker heartbeat).
  - A detected change falls back to a `saveCopy` snapshot, which blocks the GUI thread for about 9 s on a 357-object model.
- **Cancelling a running study** kills its worker and loses the partial rows (BUG-2212). Study progress is a busy bar only.
- **Still synchronous:** about 40 GUI call sites that read the result right after the call (region split/interface/bulk rename/save selection, identity apply and others) block the GUI thread while they compute, as before PLAN-019.
- **Properties editor:** a Data-tab edit no longer recomputes the whole document on the GUI thread; the recompute is delegated to the scheduler (BUG-2209). Set `FOAMCAD_PE_DELEGATE=0` or the preference `Mod/FoamCAD/Scheduler/DelegatePropertyEditorRecompute=false` to restore stock behaviour.
- **Drawings run in the worker pool.** `await_geometry` no longer waits.
  - TechDraw runs hidden-line removal inline in a headless worker. The GUI process restarts TechDraw's own asynchronous HLR after applying a drawing result, so a freshly created view can show empty for a moment.
  - A drawing operation that runs in the GUI process (instant and pinned ones such as New Sheet and the PDF/SVG export, drawing operations of a document whose linked files cannot go to the worker (see the next entry), the Python console, macros, `FOAMCAD_EXECUTION=inline`) no longer runs hidden-line removal inline (BUG-4262, replacing BUG-2232's `TechDraw.setSynchronous` wrapper; the switch stays in TechDraw for scripts). A view it creates is still drawing when it commits: the result names it in a `drawing_pending` artifact (edge counts read `None`), section and broken views are placed by their model box until drawn, and the GUI warns on the status line if the view ends up with no visible edges (it stays; Undo removes it) instead of rolling the command back.
  - Such an operation waits in the queue (without blocking the window) while TechDraw is still drawing a view of the document, at most 120 s; a script that reads a view's edges right after a drawing call in the GUI must wait for `waitingForResult()` to turn false (`Gui/drawing_ready.when_geometry_ready`).
  - Deleting a drawing view or closing a document no longer waits for its HLR, which finishes in the pool (BUG-4406). It still blocks the GUI thread until a running face finding, section cut or detail cut of that view ends.
- **Documents that link other files** run in the worker pool with copies of the linked files (BUG-4773). A command still runs on the GUI thread, with the reason in the status bar, while a linked file is unsaved, on another drive, over 512 MB together, on a path over 240 characters, or named by the command. Save As stays on the GUI thread.
- **Interference check** (BUG-4909): when the kernel returns only part of the shared volume of two bodies (seen with drilled plates at a slight angle), the reported volume can be too small, and a small clash can be missed. FoamCAD notices only if one of 32 sample points falls in the missing part.
- **Parallel recompute (PLAN-019 P6-HIST H3-H4) is not delivered** (BUG-4815): code and tests exist, no command uses it.
- **Non-facade paths (PLAN-019 §4.8).** `Test/nonfacade/ledger.csv` lists every way the model changes outside the facade and what happens to each one: routed to a facade op, run as a pool task, delegated to a later wave, or an approved exception with its cost.
  - The stall monitor tags console and macro blocks as exempt but never drops them. It tags them only when `FOAMCAD_STALL_STACKS=1` (BUG-1751); otherwise they show as `unknown`.
  - Known exceptions: tree drag-and-drop, Draft/Arch/BIM tools, Assembly solves, and the first open of the BIM tab (`bim_adapter.ensure_bim_commands` imports the BIM modules on the GUI thread, about 0.2 s once per session).
  - Importing a coloured STEP reads the file a second time on the GUI thread to apply colours.
- **Async display:** shapes with at least `BackgroundMeshFaces` faces (now 20) are meshed on a 2-thread background pool and appear after the build. The pavilion takes about 1.4 s cold.
  - Overlays wait for `MeshGeneration`/`MeshStale` or `PartGui.whenDisplayIdle`.
  - The mesh cache holds OCCT shape handles up to `DisplayMeshCacheMB` (256) and is purged after a document closes.
  - Cancelling a build cannot interrupt the topology copy, which takes about 0.55 s on a 2300-face model.
  - A TShape mutated in place after display could give a stale cache hit. None was found in FoamCAD code.
  - A profile that already seeded `BackgroundMeshFaces=500` keeps that value.
  - The status-bar frame warmer now waits until no display mesh is pending, so it no longer adds 64-111 ms GUI turns while a large shape displays.
  - The background warmer writes its replica change sets off the GUI thread (`Document.beginExportChangeSet`, BUG-3299): the set's data and the shapes' handles are taken on the GUI thread, the binary BREP and the deflate are written on a C++ thread. While such a writer (or a sliced save's) runs, mesh adoption and in-place display meshing leave document shapes alone. An explicit tessellation of a document shape from Python or a macro during that window (about 0.1-0.5 s after a keep-warm turn) is not held back: it may race the writer. A synchronous `exportChangeSet` (dispatch, settle, recovery) still runs on the GUI thread.
  - Adopt and apply slices start no face or job that the slowest recent one says would overrun the 6 ms budget (BUG-2226/2243); a single face slower than the slice still runs whole (`max_adopt_face_ms`).
  - Drawing a very large mesh is not sliced (W7-X30b, BUG-2226). With the stock `View/UseVBO=false` Coin draws in immediate mode: the first frame of one 457,000-triangle plate (the 900-hole plate of `Test/async_display_gui_check.py`) costs about 70 ms of GUI turn (faces about 20, edges about 20, Coin's bounding box about 10 ms), and every later frame about 40 ms. With 2-5 such plates shown (the gate's G1b/G1c add a copy each time) a frame is 60-120 ms at 85-90 % CPU, so the 50 ms turn bar of G1 is not met for that fixture by construction. `UseVBO=true` makes later frames cheap but its first frame uploads the buffers in one 145-240 ms turn; the default is unchanged.
  - The G1 gates judge a turn by the GUI thread's own CPU time (`cpu_ms` of a stall-monitor event, `QueryThreadCycleTime`) and print the wall time beside it. A turn lost to machine load or a GL driver wait (a document's 3D view created or destroyed: 170-200 ms at 12-25 % CPU) is not display work; the check lets those happen outside its windows.
- **Undo/redo without recompute:** after Undo or Redo, a touched object is marked up to date instead of recomputed when all of these hold:
  - its shape is the one recorded when it was last up to date, with the same properties;
  - its inputs are up to date;
  - its untouched dependents match what they now read.

  Any other touched object is still recomputed on the GUI thread; a feature edited and recomputed outside a transaction is recomputed after undo. `history.reconcile` still snapshots the document on the GUI thread (about 284 ms on the pavilion Cut, BUG-2225), and undo still shows about 1.5 s of display work (BUG-2224). Recorded states pin up to 4 shapes per object, only for documents open in the GUI, and are freed when the document closes (BUG-2230). Objects with a Proxy, or with properties whose repr is unstable, are never purged. This is interim until P6 replaces undo/redo with change sets.
- **Stepped open:** documents open in stages, sliced across GUI turns (`FOAMCAD_STEPPED_OPEN=0` restores stock open).
  - The file stage restores one large shape file in a single slice: about 230 ms on the pavilion and up to 820 ms on large BIM files (BUG-2221).
  - `saveCopy(x)` appends `.foamcad` to the file name it writes (BUG-2220).
  - Open, drag-and-drop and files given on the command line use the stepped open too (BUG-2252).
- **Sketcher drag** on large sketches (about 250 or more elements) solves on a worker thread.
  - Controlled by the preferences `Mod/Sketcher/DragSolveThread` and `DragSolveMinElements`, and by `FOAMCAD_SKETCH_DRAG_THREAD=0`.
  - Until the worker's private copy is ready (up to several seconds for very large fully constrained sketches), the drag solves inline.
  - Esc during a drag cancels the move and leaves no undo step. The stock kernel committed it.
  - B-spline piece drags and constraint-label drags are not threaded.
  - Radius-constrained arc chains drag slowly and stop about 1e-4 short of the target in stock planegcs; the cost grows about n^2.3 (BUG-2210).

## Native stability candidates (2026-11-09; BUG-1536/1662/1750/1653/1484/1675/1671) - written, NOT yet built or run

- **Pooled 3D view (BUG-1653).** Core patch (`src/Gui/Document.cpp`, `View.*`, `MDIView.*`, `View3DInventor.*`, `ActiveObjectList.h`;
  reason: the cost is native `View3DInventor` construction, unreachable from Python). One hidden, document-less view is built
  400 ms after a view is created and adopted by the next document that has no view. ON by default since 2026-11-09 (`FOAMCAD_VIEW_POOL=0` or
  `User parameter:BaseApp/Preferences/View/PooledView=false` turns it off). The pooled view is parked out of the application's passive list (else
  `setActiveDocument` would attach it) and deleted at `aboutToQuit`. A hidden view creates no GL context until it is shown, so
  the pool calls `QOpenGLWidget::grabFramebuffer()` in its idle slice to run initializeGL early. Still unbuilt/unmeasured:
  run `Test/native_newdoc_profile_gui_check.py` (needs p95 < 1 s) before trusting the saving.
- **Segment heap for `FoamCADCmd` (BUG-1484/1675).** `src/Main/CMakeLists.txt` now gives the headless runner and pool workers the
  same segment-heap manifest as `FoamCAD.exe`. Effect on the +2.24 MiB/cycle headless retention is unmeasured.
- **Serialised lifecycle calls (BUG-1536/1662/1750).** `Gui/native_calls.py`: `fit_all` never runs inside a lifecycle call, on a
  closed document or on a missing view, and is re-queued at most 20 times; `new_document`/`close_document` record re-entrancy and
  appear as `native.<op>` stages in hang records. Used by the recovery dialog and workflow panel `fitAll` sites; other sites
  (onboarding, agent_session, view_tools, preview, ribbon) are unchanged. This removes Python-provoked causes; it does not fix the
  native Qt defect and the three bugs stay open until a loaded endurance run is clean.
- **Unexplained solver error retry (BUG-1671).** `CAD.ASSEMBLY.SOLVE` retries a `-1` up to twice when diagnostics name no
  conflicting or violated joint; a real over-constraint is reported at once. The artifact carries `retries`.

- **Surface leftovers residuals (BUG-930/931/933/962, 2026-11-09).** Boundary and Style Spline make no Class-A claim. Whole-boundary
  Tangent/Curvature strips close corners with ruled patches, which can overlap at concave corners (the report lists corners skipped).
  Opposite-side per-face offsets are bridged by ruled walls whose edge selection is unverified natively. Draft analysis finds the best
  pull direction but does not split faces exactly or produce core/cavity tooling (out of scope by the 2026-10-19 decision).

- **Network panel lacks the constrained-fill settings (2026-11-09).** `CAD.SURFACE.NETWORK` reads `max_degree`, `max_segments`, `tolerance_3d` and `tolerance_g1` for `fill_type` "constrained" (as `CAD.SURFACE.FILL`), but the Network options panel has no fields for them; they are reachable only over the facade/MCP. Listed in `Test/test_surface_params.py` `SET_ELSEWHERE` until the panel gets them.

## FCStd text BREP: what stays below bit-exact after the BUG-2351 fix (PLAN-021, 2026-11-12)

OCCT prints the BREP text's doubles through the stream's float format at a precision it sets itself: 17 for curves
and surfaces, 15 for locations and for each shape's vertex points, tolerances and parameter ranges. The first
BUG-2351 fix (general format) therefore wrote vertex points and ranges at 15 significant digits, so large
coordinates lost digits and a replica opened from a saveCopy differed from its master (BUG-2438, ArchDetail and
BIMExample in `changeset_fixtures_check`). `TopoShape::exportBrep` now writes curves, surfaces and every shape's
data in the general format at 17 digits (`ExactShapeSet`), which reads back bit for bit. Two things stay:

- **Locations are written fixed-point at 15 decimals, on purpose.** OCCT's reader re-derives a rotation from the
  twelve numbers (`gp_Trsf::SetValues`), so a location written with every digit drifts by an ulp on each save and
  reopen (measured: a replica of an opened master then differs), while 15 decimals read back to the same text. The
  first save of a shape with a located sub-shape therefore rounds its rotation entries (about 1e-16 relative) and
  translations under 10 mm to 15 decimals; translations of 10 mm and more are exact, and from then on save, reopen
  and replicas are stable (the format of every release before PLAN-021). The binary BREP paths avoid the text
  entirely; making `SaveBinaryBrep` the FCStd default would remove the residue (a format decision, not made). A
  plain BREP file export (`exportBrep(filename)`, `BRepTools::Write`) keeps OCCT's own format.
- **Files saved before the fix keep their damage.** The old writer dropped the digits of small doubles (knots,
  pcurve coordinates); reopening such a file cannot bring them back. Re-import the body from its STEP source and save
  again.

## Fill refuses a heal that reaches far past the body (PLAN-021 2A, 2026-11-12; BUG-2460)

Fill on the pavilion's curved top face (Pavilion_Shell_vents50, Face4, the roof's outer skin) committed a closed,
valid solid of 4.448e12 mm3 for a body of 8.869e11: OCCT's defeaturing extended the two neighbouring faces 109 m
above and 111 m below the 4.4 m tall body. `direct/stack.py:check_fill_reach` now refuses any healed body that
sticks out of the body's bounding box, on any side, by more than the body's own size along that axis (typed
INVALID_INPUT refusal, body unchanged). Two things stay:

- **The refusal comes after the kernel call.** The pavilion still spends 173 s in `defeaturing` before it is
  refused; there is no cheap way to know beforehand what the kernel will extend.
- **A legitimate heal that grows the body by more than its size is refused too**, e.g. filling the top of a very
  flat frustum (base 100 mm, top 98 mm, 1 mm tall) whose sides would meet 49 mm above it. No such case is known in
  the corpus; a wrong body inside the box is not caught by this rule.

## Curve Analysis on a whole body omits the per-edge combs (PLAN-021, 2026-11-13; BUG-2577)

- `CAD.CURVE.ANALYZE` returns `comb: null` for every edge, and says why in `comb_omitted`, when edges x samples exceeds `COMB_POINT_BUDGET` (20000 comb points); analyze fewer edges (a pick or `edges`) to get their combs.

## Open-190 lane I limits (2026-11-16; BUG-2503, BUG-2526, BUG-258, BUG-2398)

- **Second Cut on a self-folding swept skin (BUG-2503, OCCT limit).** On the birth_doc skin (an ellipse sweep whose
  profile reaches past the path's radius of curvature) the first batch of box cuts leaves a vertex tolerance of
  about 11 km, and every later Cut fails inside OCCT ("BOPAlgo_AlertBuilderFailed"). Guards: CAD.SWEEP refuses the
  self-folding sweep (BUG-2522); Part::Cut names the operand with the oversized tolerance instead of "is not a
  solid" for a Compound; CAD.BOOLEAN.CUT refuses and keeps the previous revision. Check:
  `Test/bug2503_cut_guard_check.py`.
- **Refine that gives up (BUG-2526).** `removeSplitter` hands its input back unchanged when the refined copy is no
  longer closed. `tolerance_health.refined` keeps the unrefined shape (coplanar faces stay split) and now prints
  "Refine skipped: refining made the shape unsound" to the Report view instead of passing it on as "nothing to
  merge". Check: `Test/test_offload_refine_tolerance.py` RefineFallbackWarningTest.
- **A native-suite process stuck in the kernel (BUG-258, OS limit).** Seen once: a FoamCADCmd that finished its work
  kept a thread in the kernel and its DLL locks after Stop-Process. Guards: run_checks starts native children in a
  kill-on-close job with a tree timeout; `locked_build.py` detects build files held by such a process and refuses
  (or renames them with `--move-locked`). Checks: `Test/test_native_gate.py`, `Test/test_locked_build.py`.
- **Draft current layer is GUI state (BUG-2398, by design).** The Draft toolbar's current layer is session state with
  no facade operation. An MCP/agent client names the layer on each op instead (`layer` on DRAFT.DRAW, DRAFT.HATCH,
  DRAFT.MODIFY, DRAFT.SKETCH.BRIDGE), or adds objects with `DRAFT.LAYER action=add`; a non-layer is refused.
  Check: `Test/test_drafting.py` LayerLockTests.test_bug2398_an_agent_names_the_layer_on_each_draft_op.
- **Filled boundary loops warn (BUG-916, limit).** A non-planar loop of more than 4 edges is still closed with a
  `Surface::Filling` face (bounded, not exact); CAD.BOUNDARY.BOSS now says so in its warnings and points to 3- or
  4-edge loops (exact Coons). Check: `Test/b1_boundary_check.py` [5] "FiveEdgeTop".

## Headless MCP crash isolation limits (2026-11-16; BUG-2721)

`Host/mcp_supervisor.py` keeps the headless MCP server alive through a native kernel crash (`Host/MCP-WORKFLOW.md`,
"Crash isolation"). What it does not do:

- **The crashed call's own work is lost.** The document returns to the state after the last answered call; steps of
  a `workflow_run` that had finished before the crashing step are gone with it (checkpoints the run wrote stay).
- **A live session attached with `session_attach` is dropped** by the restart (`live_session_dropped: true`); the
  client attaches again. A server started with `-Gui` (`--session`) is not supervised: the kernel runs in the
  FoamCAD window, whose crash is not covered here.
- **Every call that changes the document pays for the recovery point** (a native copy, about 15-20 ms on a 10-feature
  model; it grows with the model and its history). Read-only calls pay about 0.1 ms for the extra process.
- **A supervisor that is killed leaves its recovery folder** (`%TEMP%\foamcad-mcp-recovery-*`, one document copy);
  a normal end removes it.

Checks: `Test/test_mcp_supervisor.py`, `Test/bug2721_mcp_crash_isolation_check.py`.

## An open tool panel and agent changes (2026-11-20; BUG-3225 decided)

An options panel left open beside the model (D9 C14: "Keep tool open" keeps it armed after a commit) used to refuse
every MCP call with `BUSY_DOCUMENT` / `tool_panel_open` (BUG-296), reads included. The decision (D9, lane VC):

- **A read is never refused.** Operations the facade classifies as non-mutating (`CAD.CAMERA.GET`,
  `CAD.CAMERA.RENDER`, queries) run beside any open panel (`agent_session.panel_guards`).
- **A change is refused only while the panel holds a typed edit** that has not been committed: the agent's change
  would be overwritten by the panel's commit, or the panel's preview would be built on a model that moved under
  it. The refusal names the reason (`tool_panel_open`); committing (Done/Enter) or Esc releases the document.
- **An idle kept-open panel does not hold the document.** After Done, with nothing typed since, an agent's change
  runs (`agent_session.panel_holds_document`, via the panel's `_foamcad_pending_edit`).

Since 2026-11-20 every options form reports its pending edit (`options_host`, typed values or listed picks), and
an idle form (no typed edit) whose model changed under it, by an agent or an undo, opens again on its target on
the current geometry (BUG-3237) instead of saying "The model changed. Reopen this tool". That notice remains for a
form holding a typed edit, and for a form that cannot re-open on a target (no opening command, e.g. Camera); if
the target cannot be found again the tool closes (and stays armed when it was armed), as after its own commit.

**A dialog that holds a transaction** (Transform, PartDesign's Pad panel, Assembly's joint panel; PLAN-038 F-29-1): a
transaction is one for the whole application, so an agent's change in any document would commit the dialog's. Until OK
or Cancel an agent's command that runs at once, its undo, redo, save, workflow call (a dry run and a preview too, their
commands run on a copy), `document_save`, `document_close` and `app_quit` are refused with `BUSY_DOCUMENT` /
`dialog_open` and the title of the dialog. Reads are answered; a command that runs in the background waits for the
dialog. `document_create` and `document_open` are not refused.

Checks: `Test/test_bug3225_panel_guard.py`, `Test/p24_w1i_camera_gui_check.py` (step 6),
`Test/p24_w4vc_panel_hold_gui_check.py`, `Test/p38_agent_beside_dialog_gui_check.py`.

## Folded lofts: what the reader does not judge (2026-11-17; BUG-2728 fixed, these limits remain)

OpenCascade's wire compatibility step (`Part::Loft` `CheckCompatibility`, on by default) reverses a polygon section
wrongly when the sections turn about 70 deg or more per step, and builds a solid folded through itself that it
reports valid (three squares at 90 deg: 5334.2 mm3, not 10666.7). Fixed: CAD.LOFT builds such a loft again with the
step off, and the validity scan reports a folded `Part::Loft` / PartDesign loft not valid (`LOFT_FAILED`). The fold
is read off the rails of the built shape (`loft_precheck.fold`), which leaves:

- **Sections with fewer than three vertices are not judged** (a circle, an ellipse, a two-arc outline): three rails
  are needed to tell which way round a section is joined. OpenCascade built the round elbows tried right.
- **A loft closed on itself (`Closed`) is not judged.**
- **A PartDesign loft whose own shape was refined** (its rails merged away) is not judged.

Checks: `Test/test_loft_precheck.py` TestBuiltLoftFold, `Test/bug2724_loft_followup_check.py` (BUG-2728 lines).

## Named views: one store, and what an old file keeps (PLAN-024 4-A, 2026-11-20; BUG-2779, BUG-2855)

Named views (Save View, Named Views, the Structure Views list, `view_named`, `view_capture camera=`) now live
in the document's camera store with CAD.CAMERA.SET / DELETE, one undo step each; a view adds its display state
(`view`: draw style, hidden, shown) to the stored camera. Views that older builds wrote to the document's Meta
(`FoamCAD.NamedViews`) are listed until the first camera or view is saved, which writes them into the camera
store (BUG-3218, 4-FQ: also when the file already had a store from an older build); Meta is left as it was,
as for legacy cameras, and Undo of that first save lists them from Meta again.

View Turntable over MCP with `video: mp4` encodes in the background (BUG-2190); the reply says
`video_state: "encoding"` and the file appears when ffmpeg finishes.

## BIM IFC Elements: typing into the Change type box (PLAN-024 4-FQ, 2026-11-20; BUG-3216)

The stock IFC Elements dialog applies its Change type box on every index change. Typing a name into the closed
box (keyboard search) therefore writes each entry the search passes through ('C' sets Cable Carrier Fitting) to
the selected rows, and the dialog's rebuild then drops the row selection, so the rest of the typed name changes
nothing. Pick the type from the open list with the mouse, or double-click the row's IFC type cell and type there:
the cell editor commits once, with the typed type. Not fixed in FoamCAD: the dialog is stock BIM code
(`BimIfcElements.onObjectTypeChanged`), and a fix there is a core patch outside `src/Mod/FoamCAD`, which the thin
core patch rule keeps out of this lane; a FoamCAD-side fix would have to replace the stock dialog's signal wiring
at run time.

## Pattern of a whole Body copies the whole solid (PLAN-024 OD-A, 2026-11-20; BUG-872)

By design, not a defect (owner decision 2026-11-20). CAD.PATTERN.LINEAR / CIRCULAR / MIRROR of a Body, or of a
Body feature that has no earlier feature under it, copies the whole solid: each instance is the complete accumulated
shape. A Body feature that was built on an earlier feature (a Pad, Pocket, Hole... with a `BaseFeature`), or a Body
whose Tip is such a feature, is patterned as the feature it added or removed (`foamcad/cad/pattern_ext.py`
`feature_delta`): a boss is copied and fused, a pocket is copied and cut, and the earlier solid is not duplicated. A
feature that both adds and removes material falls back to the whole solid. To pattern one feature of a single-feature
Body, use the `faces` option (the boss or pocket the picked faces enclose).

Checks: `Test/waveH_native_check.py` (feature_delta of a boss, of a pocket, and of a first feature),
`Test/test_od_a_owner_decisions.py` (this entry).

## A Hole that ran on a worker loses its thread class (PLAN-024 OD-A2, 2026-11-20; BUG-3291)

Fixed (PLAN-024 OD-A3, 2026-11-20). A tapped CAD.HOLE (PartDesign::Hole) that the scheduler routed to a worker
landed with `ThreadClass` 'None' and the list ['None']; in process it is '4G' and the ISO list. Cause: the change-set
apply restored ThreadClass on the new Hole's constructor list ['None'], `Hole::Restore` then set the ISO list, and
the apply's put-back of what callbacks overwrote (`src/App/ChangeSet.cpp`) pasted the pre-callback image back,
list included. A set carries an enumeration's list only when it is custom, so the put-back now restores the index on
the list the callbacks left.

Checks: `Plan/artifacts/plan-024-20261117/W6/OD-A3/tools/hole_route_diag.py` (FoamCADCmd, one worker: routed ==
inline, and a reopened copy == inline); `Test/od_a2_followups_p24_gui_check.py` no longer excuses a ThreadClass
difference.

## Non-adaptive area and volume on closed B-spline faces (PLAN-024 W7-X31, 2026-11-22; BUG-251 verified)

OCCT's non-adaptive mass properties (`Face.Area`, `Shape.Volume`) read about 4e-4 low on closed non-periodic
B-spline faces (Group012 face 138: 441702.44 against 441872.44 from a tensor Gauss-Legendre quadrature). The
facade's mass properties use adaptive `preciseMassProperties(1e-6)`, which agrees with the quadrature to 8.1e-7,
so `CAD.MEASURE` areas, volumes and centroids are not affected. Scripts that read `Face.Area` directly see the
low value.

Evidence: `Plan/artifacts/plan-024-20261117/W7/X31/REPORT.md`.

## Offsetting a long tangent chain of an imported forging fails (PLAN-027 NS, 2026-11-24; BUG-3630)

On Schenkel.stp, Face318 is a drafted corner round (a cone) inside one tangent chain of 94 faces: the drafted walls,
the torus blends and the top face all meet smoothly. Select Tangent Chain now returns those 94 faces, the same set
Offset Face's chain check asks for (before, it returned the seed alone). Offsetting the whole chain by +1 or -0.5 mm
fails in the kernel's face offset, and the band route refuses curved faces that touch, so the round cannot be resized
by Offset Face on this part. Headless probe: `compute_offset_face` on a copy of the part, 2 s, refused.

## Limits recorded by the PLAN-027 fix round (2026-11-24)

Rows the fix round closed carry their BUG ids in the register; these are the limits it left, each with the lane record
in `Plan/artifacts/plan-027-20261124/<lane>/FIXES.md`. Owner questions are in `OWNER-QUESTIONS-2.md` there.

- Pull Cylindrical on the M8 tube wall (BUG-3792, lane A). Growing the wall by +3.4 stops at the tolerance guard
  because refining unites faces across a closed surface's seam; the unrefined result is not used as a fallback. A
  shrink of -1 is refused "would cut the body into 2 pieces" (the thinner wall breaks through to the branch bore),
  which is true. The +1.6 case works.
- Move "Local" is the body's parent frame (BUG-3783, lanes B3, NS2; owner question D38). For a top-level body Local
  equals World, so on a rotated body it does not follow the body's own axes. Reference with nothing chosen falls back to
  the parent pose. Changing it would change recorded MCP workflows, so it waits for the answer.
- Scale "about" a point picked on a Mirror or Pattern copy is used as given (lane C2; owner question D42).
- No dimension layout engine (BUG-3590, BUG-3786; owner D33). A new dimension gets a first offset that avoids earlier
  parallel dimensions of the same kind and concentric diameters turn 20 degrees, but a constraint icon can still sit
  on a label and nothing spreads labels again after edits. Dragged labels stay where they are put.
- IFC export writes every body as `IfcTriangulatedFaceSet` (BUG-3711 part c; owner question D44). A re-import gives
  faceted bodies with exact volumes. Export with `persist: false` to leave the GlobalIds off the objects.
- Direct-edit report volumes are the fast estimate (BUG-3551; owner question D46). The material before/after figures of
  a Pull use `Shape.Volume` and can differ from `CAD.MEASURE` by about 2 % on freeform bodies. The CAD.SCALE report
  is exact.
- Detail view scale (BUG-3640; owner D35). A detail view too large for the sheet drops to the largest standard scale
  that fits a free place; the floor for how small it may go is an open question (D43).
- Recompute re-attaches a Fillet/Chamfer's lost edges from the remembered geometry (BUG-3817, BUG-3612, BUG-3845). A
  feature that kept no remembered edges is not guessed at. The merged-body case of a Pull result read in its Body's
  frame is not covered (BUG-3876, remaining case).
- Live GL garbage (BUG-3852) and window disappearances (BUG-3591, BUG-3850). The garbled on-screen buffer while
  `view_capture` is correct is the driver (see the AMD note in ISSUE-25); FoamCAD Python issues no raw GL. The lost
  windows have two proven mechanisms: a "not responding" box answered Yes (the watcher starts a bare FoamCAD.exe), and an
  access violation in `QWidget::setParent` while a tool dock closes (BUG-3972; lane B added a guard, whether it fires
  is for the GUI replay). No further cause is known.
- Window grab speckle (BUG-3553). A `window` capture while FoamCAD is inactive is repainted from `saveImage`; if a
  grab still shows speckle on a given stack it is the plain-grab fallback or the driver.
- Kept parked for a GUI replay (no cause found by reading): BUG-3579 (Trim of sliver pieces), BUG-3588 (G,L after a
  line ignored once), BUG-3632 (Redo on a 409-face import blocks 25-45 s), BUG-3657 (units change in Preferences),
  BUG-3762 and BUG-3968 (pavilion and component-face Project Curve previews), BUG-3827, BUG-3879, BUG-3887, BUG-3935,
  BUG-3867, BUG-3741, BUG-3857.

## Gallery textures in the 3D view: relief and roughness (PLAN-028 PI, 2026-11-27)

- **No live bump or per-pixel roughness.** The viewer is fixed-function Coin. `SoBumpMap` drew the normal map as
  the colour on the reference machine (AMD driver), so it is not used. The six gallery pictures carry their relief
  baked into the colour map, lit from the upper left (`foamcad/scene/texture_gen._relief`). It does not move with
  the scene's lights.
- **Roughness is one value per picture.** The roughness map's mean sets the copy's shininess and specular level.
  There is no anisotropic highlight on brushed metal.
- The normal and roughness maps are still generated at build time (`Resources/textures/*-normal.png`,
  `*-roughness.png`) for a later shader path and for export.

## First draw of a large mesh stalls inside the AMD driver (PLAN-027 step 13, 2026-12-05; BUG-4500)

**Status:** open, driver-side · **Severity:** low · **Area:** `src/Mod/Part/Gui/SoBrepFaceSet.cpp`,
`src/Gui/DisplayApplyQueue.cpp` · **Found:** lane H runs 6p-6x and c8 on ERE-3 (AMD Radeon)

On ERE-3 (AMD), opening the pavilion shows one GUI stall of 20-180 ms in the cold-show window
(G1a stall share 1.4-2.9 % against a 1 % bar). A native sampler aligned to the gate window puts
every remaining stall inside the AMD driver (`wglMakeCurrent` -> `DrvReleaseContext`) while it
flushes the first draw of the finished mesh; no FoamCAD Python or OCCT work is inside it.

Tried: VBO build slice 12 -> 6 ms with a 16 ms gap between build frames (b324cd40c2, halved the
share), one display-idle callback per event-loop turn (f15580df40), corner-map reserve and
off-thread free (2173679340). Drawing a partly built buffer was refused: the shape would visibly
fill in (look freeze). Path forward: an upload path that avoids the client-array copy while the
VBO builds, if a driver-neutral one appears.

## Real-time shadows are off while a section view is on (PLAN-034 E1, 2026-12-15; BUG-4710)

The shadow pass (Coin's shadow group) is not clipped by the section plane on the AMD driver: its shader has no
clip vertex, so the hidden half kept casting and was drawn. While a view has a section, its real-time shadows step
aside (a one-time status note says so) and come back when the section is cleared. Ambient occlusion stays on and
is drawn with the section caps. Path forward: a shadow shader that honours the clip plane.

## Weld symbols and revision rows take no font or text size (PLAN-034 E1-A, 2026-12-15; BUG-4706)

**Area:** Drawing · `foamcad/drawing/dims_ext.py` (`styled`) · **Found:** PLAN-034 E1-A

A Note, a surface finish symbol, a feature control frame and a datum take `font` and `text_height`
(Font and Text size on their panel). A weld symbol is drawn by the native weld object and a revision
row is a table cell: neither takes them, and `DRAWING.ANNOTATE` refuses the two parameters for those
kinds.

## Material library: what the values are, and where the id does not show (PLAN-034 R4b, 2026-12-15)

**Area:** Materials · `foamcad/cad/material_library.py`, `foamcad/cad/material_ops.py` · **Found:** PLAN-034 R4b

- A fluid's density, viscosity, specific heat and conductivity are one state: 20 °C and 1 atm. FoamCAD does
  not evaluate a fluid at another temperature or pressure; the hand-off carries the library id, and FoamFlow
  evaluates the fluid by that id. A solid's density is its source's design value, not certified material data.
- The BOM table on a sheet and the BOM CSV keep their columns: they show the material name. The library id and
  the density are in the BOM rows that `CAD.ASSEMBLY.BOM` returns and in the export manifest, not in a column.
- The Structure tree's Material entry is still the stock material-card form (it sets `ShapeMaterial`) and its
  list shows the stock cards only; the library is browsed and assigned from the Material tab.
- Nine of the 18 earlier material names have a different density in the library (Steel, Copper, Brass, Cast
  Iron, ABS, Nylon PA6, Oak, Water, Air). A part of an older file that used the earlier table's density gets
  the library's when the file opens, so its mass changes; the Report view lists each part. A density the user
  typed is kept.

---

## ISSUE-(number pending): OPEN, shipped in 1.1.5 by owner decision (2026-12-16) -- Pavilion Cut and three pool timings over their bounds

**Status:** open · **Severity:** high (BUG-2185), medium (BUG-4732), low (BUG-4733, BUG-4734) · **Found:** ERE-3, 2026-12-16, on the 1.1.5 candidate with nothing else running (evidence `Plan/artifacts/open-defects-20261216/RC115Q/`)

- **BUG-2185, Pavilion Cut.** The Cut on the pavilion shell commits in about 13.5 s where the bar is 1.25 x the bare
  kernel Boolean on the same machine (about 10.1 s, so 12.6 s). The window stays responsive (longest GUI turn
  0.2-0.4 s) and undo/redo are instant; only the total is over. About 2 s is inside the Boolean handler (a rebuild
  of Base before the cut, and a refine that is computed and then discarded because it breaks STEP tolerance), and
  about 0.7 s between the worker and the window.
- **BUG-4732, scheduler pool latency.** `sched_latency_check`: pool p50 overhead over inline 108 ms against 60 ms
  (p95 also over 250 ms in earlier runs). Present before PLAN-035.
- **BUG-4733, first preview after idle.** `idle_pool_cpu_check`: the first request after an idle spell answered in
  84 ms against 50 ms; marginal, passes on some runs.
- **BUG-4734, preview priming.** `prime_preview_check`: one owner-thread-turn row is flaky (33.5 ms against 38.8 ms
  for the whole snapshot).

The owner chose to publish 1.1.5 with these open; the fixes follow in the next version. Still open in 1.1.6 (owner release decision 2026-12-20); of these only BUG-2185 is open in 1.1.7.

---

## A see-through glTF body is shown opaque (PLAN-038 lane 21d, 2026-12-24)

With an alpha below 1 the colour is right and the alpha is kept in `FileColours`, but the display of file colours leaves
it out.

---

## Kept as they are in documents saved before (PLAN-038 lane 21d, 2026-12-24)

- A coloured body that an earlier version read from glTF in several pieces stays in pieces; import the file again.
- A part used twice in a STEP file that was imported with a scale has its repeat at the wrong place; import it again.
- Two flush faces of different colour in one glTF mesh stay two faces.
- Stairs of 2 steps, or low or steep ones, have a slab that crosses itself until a size of them is edited.

---

## Left-over joints of a flexible sub-assembly in files of 1.1.6 and before (PLAN-038 F-6-13)

Each redo of Flexible, and each undo of Rigid, left one more copy of the sub-assembly's joints in the file. The copies are in no
joint group and hold nothing. Opening such a file changes nothing; Solve gives their number in a warning. Setting the
sub-assembly to Rigid or Flexible removes them, in the same undo step. A joint in no assembly that is not a copy of
another one stays and is named.

---

## A plane, axis or point in an .iv file has no size (PLAN-037, 2026-12-24; BUG-5043)

These keep one size on the screen. A VRML or X3D export writes the size they had in the view; an .iv file does not hold
it, so one read by another program shows them one unit in size. FoamCAD sizes them again when it draws them.

---

## Two windows that save one file in the same moment (PLAN-038, 2026-12-24; F-26-3)

FoamCAD looks at the file once more directly before it replaces it and asks when another window or program wrote it. A
write that falls into the moment between that look and the replacement is not noticed, and FoamCAD's own model replaces
it. The file then holds one whole model, never a mixture. Closing the gap would need a lock on the file.

---

## A file saved with a temporary display on by 1.1.6 or older has the display's look (PLAN-038, 2026-12-24; F-20-3)

Colour By Region, Show Unassigned, Isolate Domain, Isolate in an assembly and the open Appearance form wrote their
colours, transparency and hidden bodies into a file saved meanwhile. Files are written correctly now; an older one is
opened as it is, because it does not tell the display's colours from the user's. To set it right: Show All brings hidden
bodies back; colours given to single faces with FoamCAD's Appearance are kept in the model and come back when the
Appearance of that body is applied again; the colour and transparency of a whole body have to be chosen again.

---

## Recorded workflows on inputs held in several parts (PLAN-038, 2026-12-24; F-21-1)

A recorded workflow or script that runs Transform, Deform, Trim, Project, Curve Trim, Curve Offset or Fill on inputs
held in different App::Parts without `frame="world"` gives another result than before: every input now stands where the
model shows it, and the point and direction numbers are read in the first input's part (before: each input's own part).
The window sends `frame="world"` for such inputs and is not affected, nor are features already in a saved file. Give
`frame="world"` in the workflow to have the numbers mean the model's coordinates.

---

## Suppressed primitives of files up to 1.1.6 have lost their place (PLAN-038, 2026-12-24; F-12-27)

A PartDesign primitive with a placement of its own that was suppressed when a version up to 1.1.6 saved the file stands
at the origin of its Body when it is restored, because the file does not hold the place. FoamCAD says so; set the
placement again. Newer files keep it in the hidden property `SuppressedPlacement`. Version 1.1.6 opens such a file,
ignores that property and drops it when it saves, so the place is lost again.

---

## Drawn explode lines do not follow a later edit (PLAN-038, 2026-12-24; F-7-12)

The lines of an exploded view stand where they were drawn. After a part is moved, or a step is changed, draw them again;
the old ones are replaced.

---

## An object that comes back after a delete stands last in the document (PLAN-038, 2026-12-24; F-16-7)

Undo of a delete, a dry run of `CAD.DELETE` and a rolled-back batch that had deleted an object all put it back with its
name, label, shape and links, but at the end of the document's object list. The core adds a restored object there.

---

## Without a window a kernel call that never returns is not ended (PLAN-038, 2026-12-24; BUG-5121)

In the window such a call runs in a worker and is ended after 120 s. `FoamCADCmd`, a script and an MCP session without a
window run it in their own process, which cannot stop it: end that process and open the saved file again. Known example:
a shell of 720.2 mm to the inside on a mirrored body with one face open.

---

## Links on the faces and edges of a Combine (PLAN-037, 2026-12-24; BUG-5115, BUG-5120)

- **Faces that become one.** A link on a face or edge that an edit makes one with its neighbours goes to the one, and is on its
  own again when they part. A link that was made on the one face belongs to no part: it is lost, with a message, when they part.
- **A file of 1.1.6 or earlier.** A Combine that was refined there holds wrong names. The file is repaired when it opens. Above
  the size that is computed while a file opens, the first edit loses the links whose face or edge it moves; each is named, and
  Undo brings them back. Mark to Recompute before the first edit avoids it.
- **A file of this version in 1.1.6.** It opens with the same shapes. The links follow edits there as they did in 1.1.6: they may
  go to another face, or a feature on such a link may fail when it is computed again.
- **Refined Part::Cut and Part::Fuse.** The same holds for them. A face that is only cut or holed by an edit, not made one with
  another, is not looked for under a new name.

---

## Editing the angle of an Angle mate means the angle between its faces (PLAN-038, 2026-12-24; F-6-14)

An edited value was set as the angle between the two connectors, so a mate made with 30 deg and changed to 40 could stand
at 140. It now means what it means when the mate is made: the angle between the two faces, 0 to 180 deg. A workflow or
macro recorded before that edits such an angle can therefore turn the part another way when it is replayed. A saved file
opens as it was. A joint made with Joint > Angle in this version keeps the angle of its connectors.

---

## Hand-over to FoamMesh: bodies with two names, contacts and tools left open (PLAN-038, 2026-12-24; F-11-17 to F-11-21)

- **Two volume names on one solid** go over as one body with the first name. A porous, rotating or other fluid role on a
  plain fluid is taken over; a solid with a fluid role, or two different zone roles, blocks the hand-over with both names.
- **CHT Contact** names the contact faces and pairs them. A wall made from the remaining faces gives them up. A wall that
  lists them one by one together with other faces keeps them, and the hand-over is refused with its name: take the contact
  faces out of that wall. A fluid that is extracted again loses its side of the pair: run CHT Contact again.
- **Files saved before** are not changed. Bodies that touch without a pair, shown bodies without a name, and a baffle that
  sticks out of the fluid are named as warnings.
- **Publish to FoamMesh with a tool open** applies the value on screen first, as a change of tool does. With a
  value in a tool that only Done applies, nothing is sent and the box says so.

---

## Formulas on sketch dimensions named like a unit or constant (PLAN-038, 2026-12-24; F-36-4)

- **Files saved by 1.1.6 and older.** A formula that uses a dimension named `h`, `m`, `mm` or `pi`, or one with blanks or quotes
  in its name, was saved in a form that cannot be read again. Such a formula is still lost when the file is opened; the Report
  view names the error. Files saved by this version keep it.
- **Typing such a name.** `Sketch.Constraints.h` in a formula is still refused. Use the number, `Sketch.Constraints[n]`, or
  give the dimension another name.

---

## Limits of direct edits and caps (PLAN-038 lane 28, 2026-12-24)

- **Cap on a body above 400 faces.** The cap itself is checked at every size, the whole body only up to 400 faces. Above
  that, a cap that cuts through a wall of the body can stay unnoticed; Repair's check finds it.
- **Shortened edge under another surface tool (F-2-5).** Pull on an edge follows an edge that became shorter. Boundary, Ruled
  and Swept do not: they fail with a message, and the edge must be picked again.
- **Moving the result of a direct edit moves its original body (F-24-7).** The result takes its place from that body, so a
  move, a joint, a parameter or the property editor hands the move on to it. When another body is made from the same original,
  the move is refused with that body's name. An expression belongs on the placement of the original body; one on the result is
  taken off, with a message.

---

## Lightweight components and links to part files (PLAN-038, 2026-12-24; F-22-14 to F-22-17)

- **A part updated from its file, shown in another open document.** The lightweight components of the document that is
  updated follow at once. Those in other open documents keep their box until Lightweight is used on them again, and the
  joints of such documents are not moved to the new faces.
- **A link array with elements of its own (Show Element) and a scale on one of them.** The scale of such an element, set in the
  property editor or by a script, is not in the shape of the array: a BREP file has it unscaled, CAD.ASSEMBLY.EXPORT
  scaled. DOC.EXPORT.STEP of such an array is not to be relied on. No FoamCAD command makes such an element.
- **Boxes around a lightweight component.** Enclosures and refinement volumes around a lightweight component are refused:
  only its box is loaded. Use Exact on it first.
- **glTF with a scaled link.** The file holds the bodies in their places, without the tree of the assembly.
- **A file saved into another folder by 1.1.6 or before.** Its links lead to the places relative to the new folder. That
  is written in the file; open the original and save it again with Save As.

## Small rests of the PLAN-038 repairs (2026-12-24)

- **Esc during a pattern (F-16-21).** Esc in the 3D view does not stop a pattern that is being computed when no form is open;
  Cancel in the progress bar does.
- **Draft's own boxes show rounded numbers (F-36-6).** X, Y, Z, length and angle are shown with the decimals of the
  preferences. A point taken over from the pointer and confirmed in the box is as exact as the text shows; a number typed
  in is taken as typed.
- **Shell with free-form or leaning walls.** The rim beside a leaning free-form wall is thinner than the wall thickness,
  and free-form walls are up to a fifth thinner along the edge they share.
- **glTF with many copies of a detailed mesh (F-9-22).** The import takes longer with every copy: 960 triangles take 0.3 s
  for one copy and 18 s for 80.
- **First Pull on a very large shell (BUG-5098).** The first Pull after opening the pavilion benchmark takes about 12 s, the
  next ones about 8 s; the goal is 10 s.
- **Clicking beside two very close edges (BUG-5109).** Where two edges lie 0.3 mm apart the first click can take the other one
  (1 point of 520 tried).
- **Short waits of the window.** A Done button can come a little late when command tests are slow (BUG-5067); the side panels
  take about 29 ms at a time to redraw after a style change (BUG-5099); one of 60 saves held the window for 6.9 s, not seen
  again and not explained (BUG-5104).
- **Open surfaces seen from behind on AMD graphics (BUG-5227).** An imported or otherwise open surface looks nearly black from
  its back side; the model is right. Sketch areas and bodies are not affected.
