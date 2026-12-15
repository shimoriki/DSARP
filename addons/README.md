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
| A8 | `dsarp_addons/llm_planner.py` | LLM (NVIDIA Nemotron) plans the kept smells nobody solved, from their related packages; validated against the code, judged by A1 + A2 |

## Run

    scripts/run_baseline.ps1 <repo>     # T end to end
    scripts/run_addons.ps1 <repo>       # judge, a7, facades, oplanner, llmplanner (A8 needs NVIDIA_API_KEY)
    py scripts/build_workbook.py

Needs `PYTHONPATH=<this addons folder>;<dsarp-unified>` (gates, Arcan adapter and planners come from dsarp-unified)
and DesigniteJava with its licence in `tools/.config` next to the jar. Paths in `configs/` and `scripts/`
point at the original machine.
