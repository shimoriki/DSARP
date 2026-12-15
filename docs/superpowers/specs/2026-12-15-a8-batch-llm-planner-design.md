# A8: batch LLM refactoring planner (plans only) — design

Date: 2026-12-15. Branch `addons-llm-planner` (worktree `C:\Users\Rohit\dsarp-runs\gh-e2e\code\addons`).
Replaces the single-smell A8 already on that branch (`addons/dsarp_addons/llm_planner.py`, uncommitted).

## 1. Intent

T plus add-ons A0–A7 leave most smells unsolved. Evidence:

- 300 Arcan smells, 9 Apache repos (`C:\Users\Rohit\dsarp-runs\arcan-trials\trials_*.jsonl`, `trials_t_*.jsonl`):
  - O planner: 33 success, 214 no plan.
  - T planner: 66 success, 74 passed every gate but the smell stayed, 49 gate fail, 111 no plan.
- Class cycles are the largest unsolved group: O has 115 of 120 with no plan, T has 64. The top reasons are "class
  cycle inside one package" (57) and "no cross-package edge whose inversion breaks the class cycle" (58).
- T's successful plans used `move_class` (27), `remove_unused_import` (16), `extract_interface` (7) and
  `move_member` (5).
- Gate failures:
  - moving `Serializable` classes broke serialization-compatibility tests (≈26);
  - public API breaks (14 on commons-cli's one accepted plan).
- Hub-like smells: no planner has an operator (they need extract class).
- commons-cli (fixed run): 6 kept smells, 0 successes. T applied 1 plan (`G-pac-4b47341e`, 11 files in
  `results/combined/plan.patch`); Designite still reports the smell.

The user wants A8, **for now, to produce refactoring plans only and execute nothing**:

1. **Phase 1:** plans for the smells whose code the pipeline already changed, built on top of those changes.
2. **Phase 2:** plans for all remaining smells, grouped around a cycle cluster (SCC) or a hub ("center"). The scope
   is wide enough to take in scattered dependencies, not just a few neighbouring packages.
3. Plans use every refactoring technique that fits, including ones no tool can apply. T's operations are named where
   they fit.
4. Plans are written so **Claude can execute them later**, staying strictly inside each plan's scope. Execution is a
   separate, later step. It is not built here.

Model: NVIDIA `nvidia/nemotron-3-ultra-550b-a55b`, called with the user's exact parameters (temperature 1, top_p
0.95, max_tokens 16384, `enable_thinking: True`, streaming). The key comes only from `NVIDIA_API_KEY`. It is never
hard-coded or logged.

## 2. Goals, non-goals, anti-goals

Goals
- Every smell left unsolved by T, A7 and A5 is in exactly one plan, or is reported as not plannable with a reason.
- Each plan covers a whole center (an SCC or a hub) and its wide neighbourhood, so steps that help several smells
  are found together and conflicting steps are not.
- Each plan is executable by Claude without guessing:
  - exact element names;
  - an explicit scope (which files may change, which may be created);
  - an order;
  - an expected result per step;
  - acceptance checks.
- Every claim in a plan is checked against the code. What fails the check is listed, not silently dropped.

Non-goals (this build)
- No applying, compiling, gating or detecting inside A8's code, and no coding call to the model. Claude's test
  execution (§5.10) is done by hand, with existing tools.
- No change to T, its planners, or the gates.

Anti-goals
- A plan step naming a class, member, file or dependency that does not exist, without a marker. New names must be
  declared as created.
- A plan that undoes what the pipeline applied (phase 1 builds on it).
- A scope so vague that execution can wander. Every file outside the scope is off limits.
- Calling any smell removed. Plans are `draft` until executed and judged.

## 3. Constraints

- CLAUDE.md output contract: every plan, and every smell row, carries `evidence_used`, `unsupported_claims`,
  `edge_direction_status`, `limitations` and `verification_status` (always `draft` here).
- Python 3.13 via `py`. Windows paths. The add-ons run in a fresh process. PYTHONPATH is `addons;dsarp-unified`.
- Cost: a thinking model with 16k output tokens per call. One planning call per batch. Answers are cached by prompt
  hash, so reruns are free.
- Input size: wide scopes make long prompts. A budget (`MAX_PROMPT_CHARS`, §5.7) is enforced by trimming the
  lowest-ranked context first, and each trim is recorded in `limitations`. The context window of this model on the
  NVIDIA endpoint is unconfirmed, so the budget is a constant the user can raise.

## 4. Approaches

| | How | Decision |
|---|---|---|
| A. Plan, then code | Planning call per batch; tool steps via T's rewriter; coding call per AI step; gates. | Chosen first. Execution is now **deferred**: only the planning half is built. |
| B. One call, plan and code | | Rejected: output too small, one bad edit spoils the batch. |
| C. Agent loop | | Dropped: tool calling unconfirmed, slow, hard to reproduce. |
| A-plan-only (this design) | Planning call per batch, validation, plan files for Claude to execute later. | **Current scope, per the user.** |

## 5. Design

### 5.1 Base state: the code after the pipeline
- **Base tree:** a copy of the clean tree (`results/addons/tree`) with T's combined patch
  (`results/combined/plan.patch`) applied. Where an A4 facade or A7 repair was accepted
  (`facades.jsonl`, `judge.jsonl`), its patch is applied too.
  - If a patch does not apply, the run stops with the error. Planning on the wrong base would make every plan
    wrong.
- Facts are recomputed on the base tree:
  - class dependency edges, with the same helper that produced `baseline.json`'s `edges`;
  - `SourceFacts`;
  - class facts (§5.4).
- Applied changes, for phase 1 context: `results/combined/operations.json` (T's executed ops), and the per-smell
  detector state after them (`combined.json` `detector_smells`; outcomes.csv `arcan` and `designite`).

### 5.2 Targets
- From `results/addons/outcomes.csv`: `decision == "keep"`, `final_label` not in `SUCCESS`, not solved in
  `o_fallback.jsonl`.
- **Phase 1 set:** targets whose members, or member packages, are touched by an applied change. Touched means a
  moved class, an edited file, or a source or target package of an applied op.
- **Phase 2 set:** all other targets.

### 5.3 Phase 1: follow-up plans on applied changes
- **One batch per applied T group** (`combined.json` `selected`). It holds the targets touched by that group's
  changes.
- **Extra context:**
  - the applied ops, with their reasons from `operations.json`;
  - what the detectors say now;
  - T's dropped or failed ops for these smells (`verification.json`).
- **Extra rule in the prompt:** build on the applied changes, never revert them. Explain why the smell survived
  them (for example: the cycle still closes through edge X), then finish the job.
- **Scope:** the same center logic as phase 2 (§5.4), seeded with the packages the applied changes touched.

### 5.4 Phase 2: batches around centers
- **Graphs**, built on the base tree:
  - the package graph;
  - the class graph (top-level classes, production only).
- **Centers, in priority order:**
  1. every package SCC with 2 or more packages;
  2. every class SCC with 2 or more classes (class SCCs in the same package merge into one center);
  3. for a target in no SCC: its member with the highest degree (in + out). For a hub smell that is the hub, and
     for a god component the package itself.
- **Assignment:** each target goes to the center whose SCC shares a member with it. Otherwise it goes to the
  nearest center by undirected hop distance in the package graph, as long as that is at most `RADIUS` hops. Ties
  go to the larger center. A target with no center within `RADIUS` becomes its own center.
- **Scope of a batch (the "wide" scale):**
  - core: the center's packages and classes;
  - ring 1: every package with at least one class edge into or out of the core;
  - ring 2: packages up to `RADIUS = 2` hops from the core;
  - scattered dependencies: any class anywhere with an edge to a core class, even if its package is outside both
    rings. It is listed as a class, not a whole package.
- **Batches may share scope but not targets.** The plan files give an execution order (§5.8) so that overlapping
  plans run one after another, each re-checked against the code first.
- **Limits** (constants): `RADIUS = 2`, `MAX_BATCH_SMELLS = 25`, `MAX_PACKAGES = 30`, `MAX_CLASSES = 60` per
  package, `MAX_EDGES = 800`.
  - Ranking for trimming: core first, then ring 1 by edge count to core, then ring 2, then scattered.
  - An oversized center is not split. Its context is trimmed and the trim is recorded.

### 5.5 Context per batch (what the planning prompt sees)
- **Smells:** id, tool, type, level, severity, members, goal text per type (the existing `GOAL` table, extended
  to `hub_like_dependency` and `dense_structure`).
- **History per smell:**
  - T's `t_label`, `t_why`, `failed_gate`;
  - T's dropped operations (`verification.json`);
  - A5's `why` (`o_fallback.jsonl`);
  - in phase 1, the applied ops and the detector state after them.
- **Packages and classes in scope**, by ring. Each class has these facts:
  - visibility;
  - `Serializable`;
  - loaded by reflection or `ServiceLoader`;
  - public API (used outside the repo's packages);
  - abstract or interface;
  - line count;
  - file path (relative).
- **Dependencies in scope**, each one marked:
  - `closes_cycle` when it lies on a cycle of the center;
  - its kind (import, field, call, inheritance) when known.

  Cycle-closing edges come first.
- **Unused imports** in core classes.
- **Members on cycle-closing edges:** methods and fields named by the edge, with their callers.

### 5.6 Planning prompt
The system prompt has five parts:

1. **Role and output.**
   ```json
   {"plans": [{"steps": [step...], "not_addressed": [{"smell": id, "why": "..."}]}]}
   ```
   Up to 2 alternative plans, best first.
2. **Technique catalogue per smell type.** Each technique is marked *tool* (T's rewriter has it) or *manual*:
   - **Cyclic dependency (package or class):**
     - move class or member (tool);
     - remove an unused import (tool);
     - extract an interface owned by the consumer (tool);
     - callback, listener or event (manual);
     - merge packages that are one concern (manual);
     - extract the shared part into a new lower-level package (manual);
     - inject a dependency instead of `new` (manual).
   - **Unstable dependency:**
     - an interface in the stable package (tool when `extract_interface` fits);
     - move the unstable class to its dependants (tool).
   - **Hub-like:**
     - extract class (manual);
     - split interface by client (manual);
     - facade (manual);
     - move members out (tool).
   - **God component / feature concentration:** split by cohesive class groups (tool moves, manual when new
     packages are needed).
   - **Scattered functionality:** gather the classes into one package (tool moves).
   - **Dense structure:** layering, inversions, facades.
3. **Safety rules.**
   - Never move or rename `Serializable` or reflectively loaded classes.
   - Public API that moves or changes keeps a deprecated delegate at the old name. The delegate is part of the
     same step: the step lists it in `creates` (or in `files` when it stays in an existing file). The gates count
     an API break otherwise; this is the cause of commons-cli's 14 breaks.
   - Do not change test logic. Test files may only get mechanical updates, such as an import or a reference
     renamed for an element the step moves or renames. These files are listed in the step's `test_files`.
   - Prefer the smallest change, and steps that help several smells.
   - Phase 1 only: never revert an applied change.
4. **Step schema.** Every step has these fields:
   - `id`, `kind` (`tool` or `manual`), `technique`, `smells`, `evidence` (edges exactly as listed in the input),
     and `rationale`;
   - `files` (existing production files the step edits), `test_files` (test files that need mechanical reference
     updates only) and `creates` (new type FQNs and their packages, delegates included);
   - `removes_edges` (cited edges the step should remove) and `after` (ids of steps it depends on);
   - for a tool step, `op`: T's operation dict exactly:
     - `move_class {class, from_package, to_package}`;
     - `move_member {members, from_class, to_class}`;
     - `extract_interface {client, provider, methods, interface_package}`;
     - `remove_unused_import {class, import}`;
     - `delete_member {member, owner}`;
   - for a manual step, `description`: a paragraph a developer could follow.
5. **Ordering.** Steps come in execution order. Steps that are independent of each other come first.

### 5.7 Validation (the model is not trusted)
Checked against the base tree's facts:

- **Element names:**
  - classes, members, imports and files exist;
  - `creates` names do not exist yet;
  - targets of moves exist, or are created by an earlier step.
- **Scope:** `files` lie inside the batch scope. A step that reaches outside is marked `out_of_scope`, and is
  kept for human review but excluded from the executable plan.
- **Safety:**
  - no `Serializable` or reflective class is moved or renamed;
  - `delete_member` only when the member has no callers.
- **Evidence:** cited edges exist. Those that do not go to `unsupported_claims`.
- **Prediction:**
  - simulate package edges after the tool moves and the claimed `removes_edges`;
  - a plan that adds a package cycle is flagged `predicted_new_cycle`, and kept but ranked last;
  - for each smell, a predicted effect (removed / reduced / none) on the simulated graph;
  - claimed edge removals are `edge_direction_status: claimed`.
- **Status per step:**
  - `valid`;
  - `invalid` (with reasons; removed from the executable plan);
  - `out_of_scope`.

  Steps that depend on an invalid step through `after` become invalid too.
- **Prompt budget:** `MAX_PROMPT_CHARS = 120000`. Trimming order as in §5.4.

### 5.8 Output (plan files for Claude)
All output goes under `results/addons/llm_plans/`:

- `index.md`: the batches in execution order (phase 1 first, then phase 2 by center size, largest first), with
  the smells each one targets and which batches share scope.
- **`<batch>/plan.md`**, the document Claude executes later:
  1. Base state: clean tree + applied patches (listed), and the commit or hash of each.
  2. **Scope contract:**
     - files that may be edited;
     - test files that may get mechanical reference updates only;
     - files and packages that may be created;
     - everything else is forbidden, including other `src/test` files, `Serializable` and reflective classes;
     - public API kept via delegates.
  3. Steps in order: technique, exact elements, the T op (tool steps), the description (manual steps), the edges
     each removes, and its evidence.
  4. Per-step check: main and test code must compile after the step (`test-compile`, so broken test references
     show at once); else revert the step and stop the batch.
  5. **Acceptance:** which smells should go, and which edges must be absent afterwards. Then the existing judge
     path, the same `measure` with `{"patch": ...}` that A1 uses, plus Arcan and Designite.
  6. Not addressed and invalid steps, with reasons. Limitations and trims.
- `<batch>/plan.json`: the same content, machine-readable (validated steps, statuses, scope lists, predictions,
  contract fields).
- `<batch>/answer.json`: the cached raw model answer.
- `results/addons/llm_fallback.jsonl`: one row per target smell, with `stage = "planned"` or `"no_plan"`,
  `planner = "llm"`, `batch`, `phase`, and the contract fields with `verification_status: draft`. A6 shows
  these as planned, not removed.
- **`addons/scripts/scope_check.py <plan.json> <patch>`**: lists every file a patch touches outside the plan's
  scope contract, and exits non-zero if there is any. It is the guard for the later Claude execution.

### 5.9 Plan archive (every AI plan is kept)
- Each model call saves three files: the exact prompt (`prompt.txt`), the raw answer (`answer.json`, including
  the model name and the prompt sha256), and the validated plan (`plan.json`, `plan.md`).
- **Plans are never overwritten.**
  - Each answer lives in `<batch>/<answer sha256, 8 chars>/`, and `<batch>/latest.txt` names the current one.
  - A rerun with a cache hit reuses the same folder. A new answer gets a new folder; old folders stay.
- Each saved plan appends one line to `results/addons/llm_plans/archive.jsonl`: timestamp, batch, phase, answer
  sha, smells, step counts by status, and path.

### 5.10 Test execution by Claude, on a tree that is never discarded
For testing now, Claude may execute a plan directly. The changed tree is protected until every step has been
applied and judged:

- **Workspace:** `results/addons/llm_exec/<batch>/<answer sha>/tree`, a git repository.
  1. It is created once from the base tree, with commit 0 = "base".
  2. Each step is one commit: `step <id>: <technique>`.
  3. A step that fails its check is reverted with `git revert` or a reset to the previous step commit, inside the
     same repository. The workspace is never deleted.
- **No A8 code, and no rerun, ever deletes or rewrites an `llm_exec` folder.**
  - `run()` refuses to write into an existing workspace.
  - The gates judge a copy (`measure` makes its own working copy), never the workspace itself.
  - Only the user removes a workspace, by hand.
- **When all steps are done:**
  1. `git diff base..HEAD` is the patch, saved as `llm_exec/<batch>/<sha>/batch.patch`;
  2. `scope_check.py` runs on it;
  3. it is judged through `measure` with `{"patch": ...}` plus Arcan and Designite;
  4. the result goes to `llm_exec/<batch>/<sha>/judge.json` and a row in `results/addons/llm_exec.jsonl`.
- An executed plan's smells get `verification_status` from the judge result. Plans not executed stay `draft`.

### 5.11 All-smells mode (one repo at a time, for testing)
- `py -m dsarp_addons.llm_planner <run root> --all` plans **every** smell of that one repo in batches, not only
  the unsolved ones.
- **Targets:** every `keep` smell in `results/addons/outcomes.csv`. If the add-ons have not run there, it reads
  T's `results/smells.csv` and triage output instead. Smells triage dropped (test-only, not reproduced) are
  listed in `index.md` with the drop reason, not planned.
- **Base tree:** the clean tree, without the pipeline's changes, because the pipeline's own smells are being
  planned too. No phase 1. Batching is the phase 2 center logic.
- **Output:** `results/addons/llm_plans_all/`, with the same files, archive and execution workspace rules
  (`llm_exec_all/`). It never mixes with the targeted run's outputs.
- One repo per command. The `<run root>` decides the repo.

### 5.12 Later: Claude executes final plans
Same procedure as §5.10, for the plans the user chooses, in `index.md` order. Nothing outside the plan's scope
contract is touched.

## 6. Decided by the user
- T's operations are in the technique set. Techniques beyond the tools are planned too.
- Plans only for now; Claude executes them later, inside each plan's scope.
- Phase 1 plans build on the changes the pipeline executed. Phase 2 plans cover the rest, grouped around an SCC or
  a center, with a wide scope that reaches scattered dependencies.
- Every AI plan is saved.
- For testing, Claude may execute plans now. The changed tree must never be lost, deleted or discarded before all
  changes are applied (and judged).
- An all-smells mode plans every smell of one repo in batches, for testing, one repo at a time.

## 7. Calls made by the designer (builder may revisit)
1. **Base tree:** T's combined patch, plus accepted A4/A7 patches.
2. **Centers:** package SCCs, then class SCCs, then the highest-degree member. Assignment is by shared member, then
   nearest center within `RADIUS`.
3. **Constants:** the limits in §5.4 and §5.7.
4. **Tool versus manual:** the step type is metadata. Claude executes both kinds later. The T op dict in a plan
   lacks the fields T's planner adds (`check` edits such as `make_public`, `tests` on `move_class`, and
   `delegate` or `instance` on `move_member`). It is therefore a precise description, not direct input for T's
   rewriter.
7. **API delegates and test references** (from the builder check):
   - a step that moves or changes public API carries its deprecated delegate;
   - test files get mechanical reference updates only;
   - the per-step check is `test-compile`.
5. **Computing class facts** ("reflectively loaded", "public API"): reuse what A1, A4 and T's model compute; else
   use a text scan marked `shortcut:` with its limit.
6. **T import clash:** the base tree needs only `git apply` of patches. T's Python package is not imported, so the
   `dsarp` name clash does not arise in this build.

## 8. Testing
- **Unit tests with a stub model:**
  - base tree build (patch applies; a failing patch stops the run);
  - phase split;
  - centers and assignment (SCC, class SCC, hub, nearest within radius, own center);
  - scope rings and trimming;
  - validation of each step kind, including out-of-scope and dependent-invalid steps;
  - plan.md rendering;
  - `scope_check.py`;
  - the plan archive (no overwrite; a new answer gets a new folder; `archive.jsonl`);
  - workspace protection (`run()` refuses an existing `llm_exec` folder; nothing deletes it);
  - `--all` target selection and its separate output folders;
  - the cache;
  - a missing key.
- **Dry run on `run\apache-commons-cli-fixed`** with a stub model, into a side folder: must show phase 1 (group
  `G-pac-4b47341e`), phase 2 batches, and readable plan.md files.
- **Real run** once `NVIDIA_API_KEY` is set: commons-cli first.
