# Plan: final gates and add-ons on top of the teammate pipeline

Rule (user, 2026-12-07): every change to the main pipeline is an add-on. T (`T/`, github.com/indudhara59/DSARP
@ b2bbe2e) is not edited. Add-ons run after T's stages, read T's output files and write their own beside them
under `<results>/addons/`. If the add-ons are not run, T's results stay exactly as they are.

Baseline = T run end to end with its own stages only (`scripts/run_baseline.ps1`). The stages are
checkout, ingest, model, triage, learn, plan, explain, prepare-build, baseline, align, verify, loop,
combine and report. Repositories: the nine smell-mix repos (Arcan output of the 300-smell trials),
log4j and struts (April Arcan + Designite output). See `01-previous-iterations.md` for why each add-on exists.

## Add-ons (package `dsarp_addons`, run with `scripts/run_addons.ps1 <name>`)

| # | Add-on | Reads | Writes | Why (finding in 01) |
|---|---|---|---|---|
| A0 | **baseline validity**: whole-project test-compile, full test suite and Arcan run on a clean copy of T's checkout. A partial suite (tested modules skipped) makes the repo INVALID for acceptance. | T checkout | `addons/baseline.json`, `addons/baseline_tests.json` | worked 3 |
| A1 | **final gates** on every T patch that T itself built: apply (LF) to a clean copy, then after-apply, whole-project build, structural (cycle oracle, ≥98% comparable, no new cycle), dispatch, reflection, full suite vs A0 with reject-only flake reruns, API (japicmp, advisory). | `verify/<gid>/plan.patch`, `verification.json` | `addons/judge.jsonl` | worked 1–4, 6 |
| A2 | **detector confirmation**, per triaged smell of the group: present before AND removed/reduced after. Designite is primary when a health check passes (licence, canary cycle, no trial cap). Otherwise Arcan decides and Designite reads "unavailable". Designite runs on the clean tree before and on every accepted copy after. A smell counts as removed only when Designite or Arcan sees it before and not after; a type neither detects stays `unconfirmed`. Severity is kept apart: `designite_severity` (before->after of Designite's own measure: class count, cycle members, feature sets) and `severity_reduced` (still detected but smaller), never counted as removed. | `triage/smells_triaged.csv`, after-tree | fields in `judge.jsonl` | worked 5, 9 |
| A3 | **one outcome scale** per smell: `no_plan`, `not_applicable`, `t_build_fail`, `build_fail`, `gate_fail:<gate>`, `invalid`, `not_reproduced`, `unchanged`, `reduced`, `removed`. Success = accepted by A1 AND reduced/removed by A2. | A1, A2 | `addons/outcomes.csv` | didn't 4 |
| A4 | **facade fallback** for accepted patches that break API: derive moves from `operations.json`, add deprecated facades, and keep them only if every gate still passes. | `operations.json` | `addons/facades.jsonl` | worked 7 |
| A5 | **O-planner fallback** for smells T has no plan for (package/class cycle, unstable dependency, hub): our planner, judged by A1+A2. | A3 `no_plan` rows | `addons/o_fallback.jsonl` | 300 smells: O-then-T 91 vs T 66 |
| A6 | **comparison** in two measures, smells removed and executable plans: T alone (baseline) vs T + A0–A5, A7 (final), per smell and per repo. Also a confusion matrix of T's verdict vs the final gates, and the 300-smell mix subset. | T + A0–A5, A7 | `final_vs_baseline.xlsx` | — |
| A7 | **test-path repair**: T writes a test class moved to a new package at `<new package dir>/src/test/java/<old path>`, outside Maven's source roots, so the moved tests silently stop running (cli: 982 to 802 tests). A7 rewrites those targets to `src/test/java/<new package dir>/<File>`, judges the repaired patch with A1+A2, and its verdict replaces the original one in `outcomes.csv` (`a7_repaired` = files fixed). With A7, the behavioural gate (dsarp-unified `tests_no_worse`) matches a moved test class by simple name and method, so a test that moved is not counted as stopped; a moved test that fails is still a regression. | `verify/<gid>/plan.patch`, `judge.jsonl` | `addons/a7.jsonl`, `addons/a7/<gid>/plan.patch` | found in this run (cli, csv) |

## Tasks

1. Baseline: T end to end on 11 repos; `report.html` per repo; baseline results table (A6 reads it).
2. A3 labels + T-output readers, test-first (pure functions).
3. A2 Designite/Arcan smell identity and before/after presence, test-first; Designite health check.
4. A0 + A1 judge driver reusing `dsarp-unified` gates (`scc_dissolve.prepare/measure`).
5. A4 facade fallback driver.
6. A5 O-planner fallback driver (`smell_trials.plan_smell/run_trial`).
7. Run A0–A5 on the 11 repos (Designite primary where licensed; log4j/struts have April Designite before-data).
8. A6 workbook: baseline vs final, smell mix subset, log4j, struts.

## Known limits

- Designite is licensed (new key, December 2026). It is the primary detector; Arcan confirms when Designite has no
  mapping for a smell type. A Designite run that hits a trial or licence cap writes header-only CSVs, and the add-ons
  then report "unconfirmed" rather than "removed".
- Baseline options, all T's own: `model --no-tests` on log4j and struts (log4j: javac AssertionError in test sources;
  struts: a default-package test class crashes plan), `baseline --no-coverage` everywhere (commons-parent JaCoCo 0.8.15
  clashes with T's 0.8.12 agent), `plan --groups 200`. Detector output is passed by path, not through T's detect stage.
- log4j: T's baseline ran 10,567 tests (1 failing) but reports PARTIAL, because `log4j-core-java9` has `src/test`
  sources yet `<packaging>pom</packaging>`, so Maven never runs them in any build. T's check (verify/baseline.py:170)
  only exempts modules whose test classes were built. T therefore proves no log4j plan; A0 judges the patches itself.
- Windows shim (`compat/sitecustomize.py`): maps `./mvnw` and `./gradlew` to the .cmd/.bat wrappers and decodes
  subprocess output with `errors="replace"`. It changes no stage logic.
- Struts was a partial baseline earlier (2 tested modules skipped). If A0 confirms that, no struts patch can be accepted.
