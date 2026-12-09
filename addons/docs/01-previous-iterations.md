# What worked and what did not: previous DSARP iterations (Jul–Dec 2026)

Sources: `dsarp-project/data/memory/current_status.md` (cycle-repair-loop), `dsarp-unified/STATUS.md`,
the 120- and 300-smell trial workbooks, the Tika three-way comparison, the Holdout run, and the
T v0.15.1 end-to-end run of 2026-12-07. "O" = our planner + gates, "T" = teammate pipeline
(github.com/indudhara59/DSARP), "F" = transformer pipeline (DSARP-OpenRewrite).

## Results by iteration

| Iteration | Planner / judge | Result | Verdict |
|---|---|---|---|
| ML label -> OpenRewrite (DSARP-OpenRewrite) | transformer labels | 0 of 120 target smells removed | failed: labels carry no parameters |
| F, final pipeline, 300 Arcan smells | transformer + generate_recipes, our gates | 4 success, 214 no plan, 37 build fail | failed; Aniche-trained model identical |
| Holdout (19 unseen repos, frozen arm) | O moves + facades, our gates | 12/29 accepted, 8/29 dissolved; placebo 0/29; McNemar p = 0.0078 | worked: the result of record |
| Tika three-way | T 0.10, O beam, agentic | T: 0 safe of 130 patches (45 "compiles" broke in Maven); O: 3 safe of 4; agentic 1 of 5 | O gates decisive; T as candidate source only |
| Agentic / LLM arms | local + hosted models | every local model failed the check; hosted best 1 of 5; repair fixes builds, never dissolves | not worth the cost yet |
| Mixed operators (interface extraction) | O | reach probe: +2 dissolvable, rule needed 10 | stopped |
| 120 Arcan smells, O vs T | both, our gates | O 6 success, T 32, O-then-T 33 | T plans better |
| 300 Arcan smells, five planners | both, our gates | O 33, T 66, O-then-T 91 success; T 49 gate fail, 74 smell unchanged, 111 no plan | planners complement each other |
| T v0.15.1 end to end, 9 repos | T alone, its own verify | 75 groups, 0 accepted; 43 "removed" all with `target_before.present = false` | void: prepare-build/baseline skipped, smell not reproduced |

## What worked (keep)

1. **Whole-project build** (`mvn test-compile`, every module). T's javac-without-libraries check
   said "compiles" on 45 Tika patches that Maven rejected.
2. **Full test suite against a measured baseline.** A flaky test can reject a patch, never accept one.
   Tests that did not run make the result INVALID. T's selected tests passed 49 patches that our full suite rejected.
3. **Refusing partial baselines.** Struts, karaf and wicket skip tested modules, so no candidate can be accepted there.
   `-fae` runs had silently skipped modules while the gate passed.
4. **Bytecode cycle oracle (ArchUnit)** with a ≥98% comparable-classes check and a "no new cycle" rule.
   The duplicate-class fix (log4j-api vs java9 stub) made the oracle path-independent.
5. **Detector re-run as the judge.** The smell must be present before and removed or reduced after.
   Without this, T's "removed" was vacuous.
6. **Dispatch gate** (ServiceLoader providers and order) and **reflection gate** (after the 2026-11-04
   fix, which removed 8 false rejections).
7. **Facades with fallback.** API breaks fell io 18 -> 0, lang 85 -> 0, validator 71 -> 9, with dissolve levels
   unchanged. When facades fail the build or structure gate, the target is measured again without them.
8. **Placebo arm and frozen plans.** The detector is repeatable, and a comment edit changes no cycle.
9. **Designite hygiene.** Trial-cap guard (empty CSVs exit 0), a canary health check, test code
   excluded from counts, distinct counts (UD30 duplicated UD).
10. **T's planners** (CP-SAT/MCTS, breaker, cutter): twice O's successes on the same 300 smells.

## What did not work (avoid or fix)

1. Predicting a refactoring label and guessing parameters (F, transformer): no plan for most smells.
2. Compile checks without libraries and test selection by changed class, used as final verdicts.
3. Skipping pipeline stages (prepare-build, baseline). Every verdict degraded to compiler-only.
4. Counting "removed" when the smell was never reproduced before the change.
5. Measurement defects found later: `_copy_repo` dropped packages named `build`. Spoon wrote cp1252.
   `rewrite_names` edited release notes. "Verified" did not imply the build compiled.
   Plans checked one by one were applied together (inheritance split).
6. LLM planners and repair loops: they fix compile errors, not smells.
7. O's own planner: 214 of 300 smells get no plan (class cycles and hubs are mostly unhandled).

## Environment facts that shape the next run

- T's `detect` stage builds commands with `shlex.split`, which strips Windows backslashes,
  so on this machine detector output is imported by `path`.
- A partial clone (`--filter=blob:none`) fails on Windows. Clone plainly first; T skips cloning when `.git` exists.
- The DesigniteJava jar (Professional 2.9.1) now fails licence validation (status 406). Registering the env key says
  "already registered". Above 50,000 LOC it writes header-only CSVs, so every Designite re-run waits on a working key.
- April Designite + Arcan output exists for log4j (4f474b3) and struts (d59aea5).
