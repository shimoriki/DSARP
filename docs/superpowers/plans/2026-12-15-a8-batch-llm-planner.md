# A8 Batch LLM Planner (plans only) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the single-smell A8 with a batch planner that writes validated, archived refactoring plans:
- phase 1 on top of the pipeline's applied changes;
- phase 2 for the remaining smells, grouped around SCC or hub centers with a wide scope;
- an all-smells mode for one repo.

It also provides tooling so Claude can execute a plan in a protected git workspace.

**Architecture:**
- A new subpackage `dsarp_addons/a8/` holds one module per concern:
  - base tree and facts;
  - targets and phases;
  - centers and scope;
  - prompt;
  - validation;
  - archive and rendering.
- `dsarp_addons/llm_planner.py` becomes the thin entry point (`run`, CLI).
- Two scripts support the later execution: `scope_check.py` and `a8_exec.py`.
- Nothing in A8's code applies, compiles or judges a plan. Only `a8_exec.py finish` calls the existing judge path.

**Tech Stack:**
- Python 3.13 (`py`), pytest;
- `openai` client against NVIDIA's endpoint;
- git CLI;
- dsarp-unified helpers: `prepare`, `measure`, `lf_patch`, `SourceFacts`, `top_level_edges`, `components`,
  `package_edges`, `_pkg`.

**Spec:** `docs/superpowers/specs/2026-12-15-a8-batch-llm-planner-design.md` (commit 920e36a). Read it with this
plan.

## Global Constraints

- Model `nvidia/nemotron-3-ultra-550b-a55b`, base URL `https://integrate.api.nvidia.com/v1`, temperature 1,
  top_p 0.95, max_tokens 16384, `extra_body={"chat_template_kwargs": {"enable_thinking": True}}`, stream=True. Keep
  the existing `nemotron()`.
- The key is read only from `NVIDIA_API_KEY`. Never write it to a file, log, prompt archive or exception text.
- Every plan and smell row carries `evidence_used`, `unsupported_claims`, `edge_direction_status`, `limitations`
  and `verification_status`. The value is `draft` unless `a8_exec.py finish` judged it.
- Constants: `RADIUS = 2`, `MAX_BATCH_SMELLS = 25`, `MAX_PACKAGES = 30`, `MAX_CLASSES = 60`, `MAX_EDGES = 800`,
  `MAX_PROMPT_CHARS = 120000`, up to 2 alternative plans per answer.
- Tool operations, exactly T's dict keys:
  - `move_class {class, from_package, to_package}`;
  - `move_member {members, from_class, to_class}`;
  - `extract_interface {client, provider, methods, interface_package}`;
  - `remove_unused_import {class, import}`;
  - `delete_member {member, owner}`.
- Plans are never overwritten. An `llm_exec*` workspace is never deleted or rewritten by any code.
- Windows paths. PYTHONPATH is `<worktree>/addons;C:\Users\Rohit\PycharmProjects\dsarp-unified`. Run in a fresh
  process.
- **Test command**, from `C:\Users\Rohit\dsarp-runs\gh-e2e\code\addons\addons`:

  ```bash
  PYTHONPATH="$PWD;C:/Users/Rohit/PycharmProjects/dsarp-unified" py -m pytest -q -p no:cacheprovider tests/<file>
  ```

## Review Focus

1. **No SCC anywhere** (only hub or unstable smells): each target becomes its own hub center. The run completes
   with one batch per center. Test in Task 3.
2. **An unparseable or truncated model answer** (the 16k cap with thinking on): the batch is `no_plan` with
   `why: "unparseable answer"`, and the raw answer is still archived. Test in Task 6.
3. **A huge scope** (pdfbox-sized): the prompt stays ≤ `MAX_PROMPT_CHARS`, and every trim is listed in
   `limitations`. Test in Task 4.
4. **A CRLF combined patch** on Windows: it is converted with `lf_patch` before `git apply` and applies. Test in
   Task 1.
5. **A model error in the middle of a run:** the run stops with the error. Batches finished before it keep their
   archive folders and `archive.jsonl` lines, and a rerun reuses them through the cache. Test in Task 7.

---

## File Structure

All paths below are under the worktree `C:\Users\Rohit\dsarp-runs\gh-e2e\code\addons\addons\`.

| File | Responsibility |
|---|---|
| `dsarp_addons/a8/__init__.py` | empty |
| `dsarp_addons/a8/base.py` | base tree (clean + applied patches), facts on it (edges, class facts) |
| `dsarp_addons/a8/targets.py` | target selection (targeted / `--all`), dropped list, phase split |
| `dsarp_addons/a8/centers.py` | package/class SCCs, centers, assignment, scope rings, trimming, batch ids |
| `dsarp_addons/a8/prompt.py` | `SYSTEM`, `GOAL`, batch context, prompt text within budget |
| `dsarp_addons/a8/validate.py` | step validation, dependency invalidation, prediction, plan choice |
| `dsarp_addons/a8/archive.py` | answer folders, `latest.txt`, `archive.jsonl`, `plan.md`, `index.md` |
| `dsarp_addons/llm_planner.py` | rewritten: `nemotron`, `ask_cached`, `run`, CLI |
| `scripts/scope_check.py` | patch vs plan scope contract |
| `scripts/a8_exec.py` | protected execution workspace: `init`, `step`, `revert`, `finish` |
| `tests/test_a8_*.py` | one test file per module; `tests/test_llm_planner.py` is replaced |
| `scripts/build_workbook.py`, `README.md` | show `planned` rows and an "A8 suggestions" sheet |

## Shared data shapes (used across tasks)

```python
Target  = dict   # an outcomes.csv row (smell_id, tool, type, level, severity, members ';'-joined, t_label, t_why,
                 # failed_gate, final_label, group_id, arcan, designite) + "member_list": List[str]
Facts   = {"edges": Set[Tuple[str, str]],            # top-level class edges on the base tree (jdeps)
           "classes": Dict[str, ClassFact],          # production + test classes
           "services": Dict[str, List[str]]}         # from prepare()["services"]
ClassFact = {"package": str, "file": str,            # file relative to the tree root, '/' separators
             "test": bool, "public": bool, "abstract": bool, "serializable": bool,
             "reflective": bool, "api": bool, "lines": int,
             "unused_imports": List[str], "methods": List[str]}
Center  = {"id": str, "kind": "package_scc" | "class_scc" | "hub",
           "packages": List[str], "classes": List[str]}
Scope   = {"core": List[str], "ring1": List[str], "ring2": List[str],      # packages
           "scattered": List[str],                                          # classes outside the rings
           "classes": Dict[str, List[str]],                                 # package -> classes shown
           "edges": List[Tuple[str, str, bool]],                            # (a, b, closes_cycle)
           "files": Dict[str, str],                                         # class -> relative file
           "trimmed": List[str]}                                            # human-readable trim notes
Batch   = {"batch": str, "phase": 1 | 2, "group": Optional[str], "center": Center,
           "smells": List[Target], "scope": Scope, "applied_ops": List[dict]}
Step    = model step dict + "status": "valid" | "invalid" | "out_of_scope", "reasons": List[str]
Plan    = {"steps": List[Step], "not_addressed": List[dict], "unsupported_claims": List[str],
           "evidence_used": List[str], "prediction": Dict[str, str],       # smell_id -> removed|reduced|none
           "predicted_new_cycle": bool, "edge_direction_status": "claimed", "limitations": List[str],
           "verification_status": "draft"}
```

---

### Task 1: Base tree and facts

**Files:**
- Create: `dsarp_addons/a8/__init__.py`, `dsarp_addons/a8/base.py`
- Test: `tests/test_a8_base.py`

**Interfaces:**
- Consumes:
  - `prepare(repo, out) -> {"edges", "services", ...}` (dsarp.experiments.scc_dissolve);
  - `lf_patch(patch, out_dir) -> Path` (dsarp.experiments.t_trials);
  - `top_level_edges`;
  - `SourceFacts`.
- Produces:
  - `applied_patches(results: Path) -> Tuple[List[Path], List[str]]` (patches, notes);
  - `build_base_tree(clean: Path, patches: List[Path], dest: Path, notes: List[str]) -> Path`;
  - `class_facts(tree: Path, services: Dict[str, List[str]]) -> Dict[str, ClassFact]`;
  - `load_facts(tree: Path, work: Path) -> Facts`.

- [ ] **Step 1: Write the failing tests**
  - `test_base_tree_applies_patches_in_order`:
    - a tmp git repo with `src/main/java/a/A.java`;
    - two LF patches;
    - after `build_base_tree`, `dest` holds both changes and `dest/.a8_base.json` lists the patch sha256s in
      order.
  - `test_base_tree_crlf_patch_applies` (Review Focus 4): the same patch written with `\r\n` line ends applies.
  - `test_base_tree_bad_patch_raises`: a patch whose context does not match raises `RuntimeError`, and the message
    contains the patch file name.
  - `test_base_tree_reused_when_patches_unchanged`: a second call with the same patches returns `dest` without
    re-copying (the mtime of a marker file is unchanged).
  - `test_base_tree_never_deletes_existing`: if `dest` exists with different patches, the new tree is created at
    `dest-<sha8>`, and the old `dest` files are untouched.
  - `test_class_facts`:
    - a class `implements java.io.Serializable` gives `serializable is True`;
    - a class named in `services` gives `reflective is True`;
    - `Class.forName("a.B")` in any file gives `B.reflective is True`;
    - `import x.Y;` with `Y` unused gives `"x.Y" in unused_imports`;
    - a file under `src/test/` gives `test is True`;
    - `public class` gives `public is True` and `api is True`.

- [ ] **Step 2: Run** `tests/test_a8_base.py`. Expected: FAIL (`ModuleNotFoundError: dsarp_addons.a8`).

- [ ] **Step 3: Implement `base.py`**
  - `applied_patches`:
    - `results/combined/plan.patch` if `results/combined/combined.json["selected"]` is non-empty;
    - then the patch of every accepted row in `results/addons/facades.jsonl` and the A7 rows of
      `results/addons/judge.jsonl`. Inspect both files for the accepted flag and the patch-path field.
    - If a field is missing, take no patch from that source and add a note.
  - `build_base_tree`:
    - if `dest/.a8_base.json` matches the sha256 list, return `dest`;
    - otherwise copy `clean` to a fresh `dest.tmp`, `git init` it, and run `git apply --whitespace=nowarn` on
      `lf_patch(p, dest.tmp/.patches)` for each patch;
    - on success, rename to `dest` and write `.a8_base.json` = `{"patches", "sha256", "notes"}`.
    - On failure, raise `RuntimeError(f"{patch.name}: {git stderr}")`.
  - `class_facts`:
    - text scan over `*.java`; one `ClassFact` per top-level type;
    - `api` = public and the package does not contain `.internal` or `.impl`, with the comment
      `# shortcut: text scan, no external-usage data; upgrade with japicmp or T's model`;
    - `methods` = declared method names (regex on declarations).
  - `load_facts(tree, work)`: `prepare(tree, work)`, then `top_level_edges(prepare["edges"])`, the services, and
    `class_facts`.

- [ ] **Step 4: Run** `tests/test_a8_base.py`. Expected: PASS.

- [ ] **Step 5: Commit**

  ```bash
  git add addons/dsarp_addons/a8 addons/tests/test_a8_base.py
  git commit -m "a8: base tree with applied patches, class facts"
  ```

### Task 2: Targets and phases

**Files:**
- Create: `dsarp_addons/a8/targets.py`
- Test: `tests/test_a8_targets.py`

**Interfaces:**
- Consumes:
  - `read_csv`, `SUCCESS`, `triaged` (dsarp_addons.outcomes);
  - `_jsonl` (move from `llm_planner.py` into `targets.py`).
- Produces:
  - `load_targets(results: Path, all_smells: bool) -> Tuple[List[Target], List[dict]]`. Returns (targets,
    dropped); each dropped item is `{smell_id, type, reason}`.
  - `applied_groups(results: Path) -> Dict[str, List[dict]]` (group key to applied ops);
  - `touched(ops: List[dict], patches: List[Path]) -> Tuple[Set[str], Set[str]]`. Returns (classes, packages):
    classes and packages named by ops, plus the packages of every file in the patches' `+++ b/` paths.
  - `split_phases(targets, groups, patches) -> Tuple[Dict[str, List[Target]], List[Target]]`. Returns `phase1`
    keyed by group, and the phase 2 list.

- [ ] **Step 1: Write the failing tests**
  - `test_targeted_excludes_success_and_a5_solved`:
    - the targets are the `keep` rows with `final_label` not in `SUCCESS`;
    - a smell solved in `o_fallback.jsonl` is excluded;
    - `drop` rows go to `dropped` with their `reason`.
  - `test_all_mode_keeps_every_keep_row`: with `all_smells=True`, the solved rows are included too.
  - `test_all_mode_without_outcomes_reads_triage`: when there is no `results/addons/outcomes.csv`, it uses
    `triaged(results)`.
  - `test_phase_split`:
    - a target whose member package is `to_package` of an applied `move_class` goes to `phase1[group]`;
    - an untouched target goes to phase 2.

- [ ] **Step 2: Run** `tests/test_a8_targets.py`. Expected: FAIL.

- [ ] **Step 3: Implement `targets.py`**
  - `member_list` = `members.split(";")`.
  - `applied_groups`: ops come from `results/combined/operations.json` and carry no group id. The key is
    `"+".join(combined.json["selected"])`, and all ops go under it. Comment it as
    `shortcut: one group per combined patch; split by group when T records it`.

- [ ] **Step 4: Run** `tests/test_a8_targets.py`. Expected: PASS.

- [ ] **Step 5: Commit**: `a8: target selection, all-smells mode, phase split`.

### Task 3: Centers, assignment, scope

**Files:**
- Create: `dsarp_addons/a8/centers.py`
- Test: `tests/test_a8_centers.py`

**Interfaces:**
- Consumes:
  - `Facts`, `Target`;
  - `components(package_graph) -> List[Set[str]]`;
  - `package_edges(edges, {}, set())`;
  - `_pkg`.
- Produces:
  - `find_centers(facts: Facts) -> List[Center]`;
  - `assign(targets: List[Target], centers: List[Center], facts: Facts) -> Dict[str, List[Target]]` (center id to
    targets; centers created for orphans are appended to `centers`);
  - `build_scope(center: Center, facts: Facts, seed_packages: Set[str] = frozenset()) -> Scope`;
  - `batch_id(smell_ids: List[str]) -> str` (`"B-" + sha1(";".join(sorted(ids)))[:8]`);
  - `make_batches(phase1: Dict[str, List[Target]], phase2: List[Target], facts: Facts, groups: Dict[str, List[dict]]) -> List[Batch]`.
    Phase 1 batches seed the scope with the touched packages.

- [ ] **Step 1: Write the failing tests** (synthetic facts; no files needed)
  - `test_package_scc_center`: packages `a <-> b` give one center, `kind == "package_scc"`, packages `["a","b"]`.
  - `test_class_scc_in_one_package_merges`: in `p`, the cycles `X<->Y` and `Z<->W` give one center of kind
    `class_scc` with all 4 classes.
  - `test_target_assigned_by_shared_member`: a cycle target on `a;b` goes to the `a,b` center.
  - `test_target_assigned_to_nearest_within_radius`: an unstable smell on package `d`, 2 hops from center `a,b`,
    is assigned there; at 3 hops it gets its own `hub` center.
  - `test_no_scc_repo_each_target_own_center` (Review Focus 1): no cycles and 3 hub targets give 3 hub centers
    and 3 batches.
  - `test_scope_rings_and_scattered`:
    - ring1 = packages with an edge to or from core;
    - ring2 = packages 2 undirected hops away;
    - a class in a package 4 hops away with an edge to a core class is in `scattered`.
  - `test_closes_cycle_flag`: edges inside the center's SCC carry `True`; others carry `False`. In `edges`,
    `True` edges come first.
  - `test_trim_records_limitations`: with `MAX_PACKAGES` patched to 3, ring2 packages are dropped first, and
    `trimmed` names each dropped package.
  - `test_batch_cap_splits_oversized`: 30 targets on one center give 2 batches of at most 25. Targets that share
    a class stay together.
  - `test_batch_id_stable`: `batch_id` gives the same id for the same smells in any order.

- [ ] **Step 2: Run** `tests/test_a8_centers.py`. Expected: FAIL.

- [ ] **Step 3: Implement `centers.py`**
  - **Class SCCs:** Tarjan, iterative (no recursion limit on big repos), over production class edges.
  - **Hub center for an orphan target:** its member with the highest in + out degree, computed at package level
    for package smells and at class level for class smells.
  - **Assignment:** a shared member first. Otherwise the nearest center by BFS over the undirected package
    graph, up to `RADIUS`. Ties go to the larger center, then to the smaller center id.
  - **Splitting:** greedy packing in target order, after first unioning targets that share a class.
  - **Trimming order:** ring2 (fewest edges to core first), then scattered (fewest edges), then ring1 (fewest
    edges). Then classes per package above `MAX_CLASSES` (keep those with edges to core), then edges above
    `MAX_EDGES` (keep `closes_cycle`). Each cut adds one line to `trimmed`.

- [ ] **Step 4: Run** `tests/test_a8_centers.py`. Expected: PASS.

- [ ] **Step 5: Commit**: `a8: SCC and hub centers, wide scope, batches`.

### Task 4: Prompt

**Files:**
- Create: `dsarp_addons/a8/prompt.py`
- Test: `tests/test_a8_prompt.py`

**Interfaces:**
- Consumes: `Batch`, `Facts`; `verification(results)` (outcomes.py); `o_fallback.jsonl` via `_jsonl`.
- Produces:
  - `SYSTEM: str`;
  - `GOAL: Dict[str, str]` (moved from `llm_planner.py`, plus `hub_like_dependency` and `dense_structure`);
  - `history(results: Path) -> Dict[str, dict]` (smell id to `{t_label, t_why, failed_gate, t_dropped_ops, a5_why}`);
  - `context(batch: Batch, facts: Facts, hist: Dict[str, dict]) -> dict`;
  - `render(ctx: dict) -> Tuple[str, List[str]]` (prompt text, extra trims).

- [ ] **Step 1: Write the failing tests**
  - `test_system_lists_every_technique_and_tool_op`: `SYSTEM` contains each of the 5 T op names with their exact
    keys, the word `manual`, "Serializable", "deprecated delegate", "test_files", "never revert" and the JSON
    shape `{"plans": [{"steps": [`.
  - `test_context_has_history_and_facts`:
    - each smell carries its history;
    - each class carries `serializable`, `reflective`, `api`, `lines`, `file`;
    - unused imports are listed for core classes only;
    - each `closes_cycle` edge `a -> b` lists `b`'s `methods` whose names occur in `a`'s source as `name(`
      (`edge_members`; comment it as `shortcut: text match, overloads not told apart`);
    - phase 1 batches carry `applied_ops`.
  - `test_render_within_budget` (Review Focus 3):
    - a scope with 5,000 edges renders to `len(text) <= MAX_PROMPT_CHARS`;
    - the returned trims are non-empty;
    - `closes_cycle` edges are kept before others.
  - `test_render_deterministic`: the same context gives the same text, so the cache hits.

- [ ] **Step 2: Run** `tests/test_a8_prompt.py`. Expected: FAIL.

- [ ] **Step 3: Implement `prompt.py`**
  - `SYSTEM` covers spec §5.6 parts 1–5: the catalogue per smell type, the safety rules (including delegates and
    mechanical-only `test_files`), the step schema with `files`, `test_files`, `creates`, `removes_edges`,
    `after`, `op`, `description`, and the ordering rule.
  - `render`:
    - the text is `"Plan refactorings for this batch.\nInput:\n" + json.dumps(ctx, indent=1, sort_keys=True)`;
    - if it is over budget, drop items in the Task 3 trim order (edges without `closes_cycle` first) until it
      fits, recording each drop.

- [ ] **Step 4: Run** `tests/test_a8_prompt.py`. Expected: PASS.

- [ ] **Step 5: Commit**: `a8: batch prompt with technique catalogue and budget`.

### Task 5: Validation and prediction

**Files:**
- Create: `dsarp_addons/a8/validate.py`
- Test: `tests/test_a8_validate.py`

**Interfaces:**
- Consumes:
  - `Facts`, `Scope`, `Batch`;
  - `package_edges`, `components`, `participation` (dsarp.experiments.large_cycle).
- Produces:
  - `parse(answer: str) -> Optional[List[dict]]` (None when unparseable; the fenced-JSON and `<think>`
    stripping of the current `parse` is kept);
  - `validate_plan(raw: dict, batch: Batch, facts: Facts) -> Plan`;
  - `choose(raws: List[dict], batch: Batch, facts: Facts) -> Tuple[Optional[Plan], List[Plan], str]` (chosen,
    all, why).

- [ ] **Step 1: Write the failing tests**
  - `test_tool_step_unknown_class_invalid`: `move_class` of `x.Nope` is `invalid`, with reason
    `"unknown class x.Nope"`, and the reason is in `unsupported_claims`.
  - `test_tool_step_wrong_keys_invalid`: `move_class` without `to_package` is `invalid`, with a reason starting
    `"op keys must be"`.
  - `test_serializable_move_invalid`: moving a `serializable` class is `invalid`, with a reason containing
    `"Serializable"`.
  - `test_delete_member_with_callers_invalid`: invalid when any other class's source references the member name.
  - `test_manual_step_files_out_of_scope`: a file outside `scope["files"]` gives `out_of_scope`. The step stays
    in `steps`.
  - `test_creates_existing_name_invalid`.
  - `test_test_files_must_be_tests`: a `test_files` entry under `src/main` is `invalid`.
  - `test_after_invalid_cascades`: a step with `after: ["s1"]`, where `s1` is invalid, becomes `invalid` with
    reason `"depends on invalid step s1"`.
  - `test_evidence_checked`: a cited edge not in `facts["edges"]` goes to `unsupported_claims`; existing edges go
    to `evidence_used`.
  - `test_prediction_and_new_cycle`:
    - a move that empties a 2-package cycle predicts `removed` for that smell;
    - a move that creates a package cycle sets `predicted_new_cycle`, and `choose` ranks the plan last;
  - `test_choose_needs_one_valid_step`: plans with only invalid steps give `(None, all, "no valid step")`.
  - `test_plan_contract_fields`: every `Plan` has the 5 contract fields; `verification_status == "draft"`.

- [ ] **Step 2: Run** `tests/test_a8_validate.py`. Expected: FAIL.

- [ ] **Step 3: Implement `validate.py`**
  - Prediction:
    - package edges after the valid `move_class` steps (`package_edges(edges, moved, set())`);
    - minus the claimed `removes_edges` mapped to packages;
    - per smell: a cycle is `removed` when its members no longer share a component, and `reduced` when its
      `participation` drops; other types are `reduced` when any `removes_edges` edge touches their members,
      else `none`.

- [ ] **Step 4: Run** `tests/test_a8_validate.py`. Expected: PASS.

- [ ] **Step 5: Commit**: `a8: step validation, dependency cascade, prediction`.

### Task 6: Archive and rendering

**Files:**
- Create: `dsarp_addons/a8/archive.py`
- Test: `tests/test_a8_archive.py`

**Interfaces:**
- Consumes: `Batch`, `Plan`.
- Produces:
  - `save(plans_dir: Path, batch: Batch, prompt: str, answer: str, prompt_sha: str, chosen: Optional[Plan], alts: List[Plan], why: str, base: dict) -> Path`
    (returns the answer folder; `base` is `.a8_base.json` plus the tree path);
  - `render_plan_md(batch: Batch, plan: Optional[Plan], alts: List[Plan], why: str, base: dict) -> str`;
  - `write_index(plans_dir: Path, batches: List[Batch], results: Dict[str, dict], dropped: List[dict]) -> None`.

- [ ] **Step 1: Write the failing tests**
  - `test_save_creates_answer_folder`: writes `<batch>/<sha8>/prompt.txt`, `answer.json`
    (`{"model", "prompt_sha256", "answer"}`), `plan.json` and `plan.md`, and sets
    `<batch>/latest.txt == "<sha8>"`.
  - `test_save_never_overwrites`:
    - saving a different answer for the same batch creates a second folder, and the first folder's files are
      byte-identical;
    - saving the same answer again leaves the files untouched and appends no `archive.jsonl` line.
  - `test_archive_jsonl_line`: one line per new folder, with keys `ts, batch, phase, answer_sha, smells,
    steps_by_status, path`.
  - `test_unparseable_answer_archived` (Review Focus 2): `chosen=None, why="unparseable answer"` still writes
    `answer.json` and a `plan.md` that says "No plan" and gives the reason.
  - `test_plan_md_sections`: `plan.md` contains these headings in order: "Base state", "Scope contract",
    "Steps", "Per-step check", "Acceptance", "Not addressed and invalid", "Limitations".
    - The scope contract lists `files`, `test_files` and `creates` of the valid steps, plus "Everything else is
      forbidden".
    - The per-step check names `test-compile`.
  - `test_api_key_never_written`: with `NVIDIA_API_KEY=sk-test-123` in the environment, no file under
    `plans_dir` contains `sk-test-123`.
  - `test_index_order`: phase 1 first, then phase 2 by center size descending. Dropped smells are listed with
    their reasons, and batches that share scope packages are named.

- [ ] **Step 2: Run** `tests/test_a8_archive.py`. Expected: FAIL.

- [ ] **Step 3: Implement `archive.py`**
  - Write each file only if absent. The `archive.jsonl` append happens only when the folder is new.
  - `latest.txt` is the only file rewritten.

- [ ] **Step 4: Run** `tests/test_a8_archive.py`. Expected: PASS.

- [ ] **Step 5: Commit**: `a8: plan archive, plan.md and index.md`.

### Task 7: Entry point

**Files:**
- Modify (rewrite): `dsarp_addons/llm_planner.py`
- Replace: `tests/test_llm_planner.py`

**Interfaces:**
- Consumes: Tasks 1–6.
- Produces:
  - `nemotron(prompt: str, system: str = SYSTEM) -> str` (unchanged);
  - `ask_cached(text: str, ask, cache: Path) -> Tuple[str, str]` (answer, prompt_sha). The key is
    sha256(MODEL + SYSTEM + text), as now.
  - `run(root: Path, ask=nemotron, all_smells: bool = False) -> Path` (returns the plans dir);
  - CLI: `py -m dsarp_addons.llm_planner <root> [--all]`. It exits with "NVIDIA_API_KEY is not set" when the key
    is missing.
- Output dirs:
  - targeted: plans `results/addons/llm_plans`, base tree `results/addons/a8_base`, rows `llm_fallback.jsonl`;
  - `--all`: plans `results/addons/llm_plans_all`, base tree = the clean tree `results/addons/tree`, rows
    `llm_fallback_all.jsonl`.

- [ ] **Step 1: Write the failing tests** (stub `ask`; `load_facts` monkeypatched to synthetic facts)
  - `test_run_targeted_writes_plans_and_rows`:
    - a phase 1 batch and a phase 2 batch are archived;
    - `llm_fallback.jsonl` has one row per target, with `stage` `planned` or `no_plan`, `planner == "llm"`,
      `batch`, `phase`, and the contract fields.
  - `test_run_all_mode_separate_outputs`: `all_smells=True` writes only under `llm_plans_all/`, makes no phase 1
    batch, and uses the clean tree.
  - `test_model_error_mid_run` (Review Focus 5):
    - a stub that raises on the 2nd batch makes `run` raise;
    - batch 1's folder and `archive.jsonl` line remain;
    - a rerun with a working stub calls the model only for batch 2 (cache hit for batch 1).
  - `test_missing_key_exits`: as in the existing test.

- [ ] **Step 2: Run** `tests/test_llm_planner.py`. Expected: FAIL.

- [ ] **Step 3: Implement `run`**
  1. `load_targets`;
  2. base tree (targeted: `build_base_tree`; all: the clean tree);
  3. `load_facts(base, plans_dir / "base")`;
  4. `make_batches` (targeted: after `split_phases`; all: every target in phase 2);
  5. per batch: `context`, `render`, `ask_cached` (the cache file is `plans_dir/<batch>/cache.json`), `parse`,
     `choose`, `save`; the model call is not wrapped in `try`;
  6. `write_index`;
  7. the smell rows.

  Remove the old move/invert, Spoon `dry_run`, `measure` and `smell_outcome` code from this module.

- [ ] **Step 4: Run** the whole suite: `tests/`. Expected: all pass. The old A8 tests are replaced; the other
  add-on tests are unchanged.

- [ ] **Step 5: Commit**: `a8: batch planner entry point, --all mode`.

### Task 8: Scope check and protected execution workspace

**Files:**
- Create: `scripts/scope_check.py`, `scripts/a8_exec.py`
- Test: `tests/test_a8_exec.py`

**Interfaces:**
- Consumes:
  - `plan.json` from Task 6;
  - `measure`, `prepare`, `_baseline_tests` (as `judge_group` uses them);
  - `arcan_outcome`, `designite_outcome`, `designite.run`, `ArcanAdapter`.
- Produces:
  - `scope_violations(plan: dict, patch: Path) -> List[str]`, and the CLI `scope_check.py <plan.json> <patch>`
    (exit 1 when there is any violation);
  - `a8_exec.py init <answer folder>`;
  - `a8_exec.py step <workspace> <step id> <technique>`;
  - `a8_exec.py revert <workspace>`;
  - `a8_exec.py finish <workspace>`.

- [ ] **Step 1: Write the failing tests**
  - `test_scope_check_flags_outside_files`: a patch touching a file not in the contract is reported.
  - `test_scope_check_test_files_allowed`: a listed test file passes. A test file not listed is flagged.
  - `test_scope_check_new_file_matches_creates`: a new file at the path of a `creates` FQN passes; any other new
    file is flagged.
  - `test_init_creates_protected_workspace`:
    - the workspace is at `results/addons/llm_exec[_all]/<batch>/<sha8>/tree`;
    - `git log` shows one commit, "base";
    - a second `init` exits non-zero with "workspace exists" and leaves the folder untouched.
  - `test_step_commits_and_revert_keeps_history`:
    - `step` commits the working changes as `step s1: move_class`;
    - `revert` restores the previous commit's state with a new commit;
    - `git log` keeps every commit; nothing is deleted.
  - `test_finish_judges_a_copy`:
    - `measure` is monkeypatched and records the repo path it got;
    - the path is not inside the workspace;
    - `batch.patch` and `judge.json` are written;
    - the workspace tree is unchanged.
  - `test_no_code_deletes_exec_dirs`: grep every `dsarp_addons/**/*.py` and `scripts/*.py` for `rmtree` or
    `unlink`. No call may take a path built from `llm_exec`. This is a static check written as a test.

- [ ] **Step 2: Run** `tests/test_a8_exec.py`. Expected: FAIL.

- [ ] **Step 3: Implement both scripts**
  - `finish`:
    1. `git diff base..HEAD > batch.patch`, written next to `tree`;
    2. `scope_violations`. If there are any, write them to `judge.json` and stop without judging.
    3. `measure(base_tree, {"patch": ..., "component": center packages, "size": len(packages) + 1, "moves": [], "predicted_left": len(packages), "planner": "llm"}, prepare(base_tree, work), work, tests, "text", False, keep_copy=True)`;
    4. Arcan and Designite outcomes per smell;
    5. append a row to `results/addons/llm_exec[_all].jsonl` with `verification_status` = the final label.

    `base_tree` is the tree recorded in `plan.json` (it is passed to `measure`, never the workspace), and
    `work` = `<workspace>/../judge`.

- [ ] **Step 4: Run** `tests/test_a8_exec.py`. Expected: PASS.

- [ ] **Step 5: Commit**: `a8: scope check and protected execution workspace`.

### Task 9: Workbook, README, dry run

**Files:**
- Modify: `scripts/build_workbook.py`, `README.md`
- Test: `tests/test_workbook_a8.py`

**Interfaces:**
- Consumes: `llm_fallback.jsonl` rows (Task 7), `llm_exec.jsonl` rows (Task 8), the `<batch>/latest.txt` plans.

- [ ] **Step 1: Write the failing test** `test_workbook_counts_planned_not_removed`:
  - a `planned` A8 row is counted under a new "planned by LLM" column, not under "removed via O / LLM planner";
  - an `llm_exec.jsonl` row with `removed` is counted as removed;
  - the "A8 suggestions" sheet lists every `manual` or `out_of_scope` step of the latest plans.

- [ ] **Step 2: Run** `tests/test_workbook_a8.py`. Expected: FAIL.

- [ ] **Step 3: Implement**
  - `build_workbook.py`: load the rows; add the column and the sheet.
  - `README.md`:
    - the A8 row text: "Batch LLM planner (NVIDIA Nemotron): plans for unsolved smells around SCC/hub centers;
      plans only; archived; `--all` plans every smell of one repo";
    - a section "Executing an A8 plan" with the `a8_exec.py` init/step/revert/finish commands.

- [ ] **Step 4: Run** the whole suite: `tests/`. Expected: all pass.

- [ ] **Step 5: Dry run with a stub model**, in a fresh process, on a copy of the run root:
  1. Copy the run root to `C:\Users\Rohit\dsarp-runs\gh-e2e\run\apache-commons-cli-fixed-a8dry`.
  2. Run `run(..., ask=stub)` twice: targeted, then `all_smells=True`. The stub returns:
     - one valid `move_class`;
     - one manual extract-class step;
     - one step with an unknown class.
  3. Expected:
     - targeted: phase 1 batch for `G-pac-4b47341e`, plus at least one phase 2 batch;
     - each `plan.md` has all 7 sections;
     - the unknown class shows in "Not addressed and invalid";
     - `archive.jsonl` has one line per batch;
     - the real run root's `results/addons` has no `llm_plans*` folder.

- [ ] **Step 6: Commit**: `a8: workbook and README for batch plans`.
