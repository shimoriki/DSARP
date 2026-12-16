# DSARP add-ons

Add-ons to the teammate DSARP pipeline (T = the rest of this repo, github.com/indudhara59/DSARP @ b2bbe2e,
the commit this branch starts from). They read T's output files and never edit T: every add-on file is in
this `addons/` folder.

| Add-on | Module | What it does |
|---|---|---|
| A0 | `dsarp_addons/judge.py` | Builds the clean repo and runs its full suite; no patch is judged against a broken baseline |
| A1 | `dsarp_addons/judge.py` | Gates every T patch: apply, build, structure, dispatch, reflection, full tests vs baseline, API |
| A2 | `dsarp_addons/judge.py`, `outcomes.py`, `designite.py` | Re-runs Designite and Arcan; removed only if a detector saw the smell before and not after |
| A3 | `dsarp_addons/outcomes.py` | One outcome label per smell (removed, reduced, unchanged, not_reproduced, gate_fail, no_plan) |
| A4 | `dsarp_addons/fallbacks.py facades` | Redoes API-breaking class moves with a facade at the old location |
| A5 | `dsarp_addons/fallbacks.py oplanner` | Own planner for smells T has no plan for |
| A6 | `scripts/build_workbook.py` | Baseline (T alone) vs final (T + add-ons) workbook: `final_vs_baseline.xlsx` |
| A7 | `dsarp_addons/testpath.py` | Moves T's misplaced test/main files back into Maven source roots, then re-judges |
| A8 | `dsarp_addons/llm_planner.py`, `dsarp_addons/a8/` | Batch LLM planner (NVIDIA Nemotron): plans for unsolved smells around SCC/hub centers; plans only; archived; `--all` plans every smell of one repo |

## Run

    scripts/run_baseline.ps1 <repo>     # T end to end
    scripts/run_addons.ps1 <repo>       # judge, a7, facades, oplanner, llmplanner (A8 needs NVIDIA_API_KEY)
    py scripts/build_workbook.py

Needs `PYTHONPATH=<this addons folder>;<dsarp-unified>` (gates, Arcan adapter and planners come from dsarp-unified)
and DesigniteJava with its licence in `tools/.config` next to the jar. Paths in `configs/` and `scripts/`
point at the original machine.

## A8 plans

    py -m dsarp_addons.llm_planner <run root>          # unsolved smells, on top of the pipeline's applied changes
    py -m dsarp_addons.llm_planner <run root> --all    # every smell triage kept, from the clean tree

The key is read from `NVIDIA_API_KEY` only and is never written to any file. Each batch gets
`results/addons/llm_plans[_all]/<batch>/<answer sha>/` with `prompt.txt`, `answer.json`, `plan.json` and `plan.md`;
`<batch>/latest.txt` names the newest answer, `archive.jsonl` logs every plan and `index.md` gives the execution
order. A rerun with the same prompt reads the answer from `<batch>/cache.json`; a new answer gets a new folder and
the old ones stay. Every step of a plan is `valid`, `invalid` (with reasons) or `out_of_scope`; every plan is
`draft` until it is executed and judged.

## Executing an A8 plan

    py scripts/a8_exec.py init   results/addons/llm_plans/<batch>/<sha>      # makes llm_exec/<batch>/<sha>/tree
    # edit the tree for one step of plan.md, then: mvn -q -o test-compile
    py scripts/a8_exec.py step   results/addons/llm_exec/<batch>/<sha> s1 "move class"
    py scripts/a8_exec.py revert results/addons/llm_exec/<batch>/<sha>       # the step failed: undo it
    py scripts/a8_exec.py finish results/addons/llm_exec/<batch>/<sha>       # scope check, then every gate

The workspace is a git repository with one commit per step. Nothing in this code deletes or rewrites it: a revert is
a new commit and a second `init` refuses; `target/` is excluded so the per-step build is never committed. Each
`finish` makes a new `judge-<n>/` folder: it writes `batch.patch` there, stops with `judge.json` listing the
violations when the patch leaves the plan's scope contract (`py scripts/scope_check.py plan.json batch.patch`
checks it on its own), and otherwise judges the patch on a copy of the base tree (A1 gates, Arcan, Designite).
The result goes to `judge-<n>/judge.json` and `results/addons/llm_exec[_all].jsonl` (latest row per smell wins); the workbook counts a smell removed
by A8 only from there, and lists manual and out-of-scope steps on its "A8 suggestions" sheet.
