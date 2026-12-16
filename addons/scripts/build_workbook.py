"""A6: baseline (T alone) vs final (T + add-ons) in two measures, smells removed and plans executable.

    py scripts/build_workbook.py [out.xlsx]

Reads, per repo under C:/Users/Rohit/dsarp-runs/final-e2e/<name>/: stages.txt, results/addons/outcomes.csv,
facades.jsonl, o_fallback.jsonl. The 300-smell mix is matched to T's triaged smells by kind and members
(dsarp.experiments.t_trials.match rules). Summary cells are formulas over the Smells sheet.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

RUNS = Path("C:/Users/Rohit/dsarp-runs/final-e2e")
TRIALS = Path("C:/Users/Rohit/dsarp-runs/arcan-trials/trials.json")
REPOS = ["apache-commons-cli", "apache-commons-csv", "apache-commons-text", "apache-commons-validator",
         "apache-commons-collections", "apache-commons-io", "apache-commons-lang", "apache-commons-compress",
         "apache-pdfbox", "log4j", "struts"]
KIND = {("cyclic_dependency", "package"): "package_cycle", ("cyclic_dependency", "class"): "class_cycle",
        ("unstable_dependency", "package"): "unstable_dependency", ("hub_like_dependency", "class"): "hub_like"}
JDK = ("java.", "javax.", "jdk.", "sun.", "com.sun.")
FONT, BOLD = Font(name="Arial", size=10), Font(name="Arial", size=10, bold=True)
HEAD = PatternFill("solid", start_color="DDE4EE")


def norm(kind, members):
    keep = [m for m in members if not m.startswith(JDK)]
    return frozenset(m.split("$", 1)[0] for m in keep) if kind == "class_cycle" else frozenset(keep)


def jsonl(p: Path):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def sheet(wb, title, header, rows, widths=None):
    ws = wb.create_sheet(title)
    ws.append(header)
    for c in ws[1]:
        c.font, c.fill = BOLD, HEAD
    for r in rows:
        ws.append(r)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.font = FONT
    for i, w in enumerate(widths or [], start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    ws.freeze_panes = "A2"
    return ws


T_EXECUTABLE = "builds and tests pass"                  # T's strictest build status


def production_packages(tree: Path):
    """Packages with .java files under any src/main/java of our clean tree (T's members_in_production
    counts the test package org.apache.commons.csv.issues as production, so it is not used)."""
    pkgs = set()
    for root in tree.glob("**/src/main/java"):
        for f in root.rglob("*.java"):
            pkgs.add(".".join(f.parent.relative_to(root).parts))
    return pkgs


def in_production(members, level, pkgs) -> str:
    if not pkgs:
        return ""                                       # no clean tree yet: unknown
    names = [m if level == "package" else m.split("$", 1)[0].rsplit(".", 1)[0] for m in members]
    return "yes" if any(n in pkgs for n in names) else "test code only"


def plan_rows(repo: str, res: Path, ofall):
    """One row per plan: T's (judged as is, or repaired by A7) and our planner's (A5).
    Executable = the patch applies, builds and the tests pass; baseline by T's own check, final by our gates."""
    add = res / "addons"
    judged = {r["group_id"]: r for r in jsonl(add / "judge.jsonl")}
    a7 = {r["group_id"]: r for r in jsonl(add / "a7.jsonl")}
    rows = []
    # T's combined record, not verify/<gid>/ folders: an interrupted earlier run can leave stale ones behind
    v = res / "verify" / "verification.json"
    for t in json.loads(v.read_text(encoding="utf-8")) if v.is_file() else []:
        if not (t.get("kept") and t.get("patch_lines")):
            continue
        gid = t["group_id"]
        j = a7.get(gid) or judged.get(gid) or {}
        verdict = j.get("verdict") or {}
        build = (t.get("build") or {}).get("status", "")
        rows.append([repo, gid, "T+A7" if gid in a7 else "T", t.get("status", ""), build, bool(t.get("accepted")),
                     build == T_EXECUTABLE or bool(t.get("accepted")),
                     verdict.get("state") or j.get("stage")
                     or ("not judged: T build broke" if build == "breaks the build" else "not judged"),
                     verdict.get("failed_gate") or "", (j.get("why") or "")[:200], j.get("repaired") or "",
                     bool(verdict.get("accepted"))])
    for (r_, key), o in ofall.items():
        if r_ == repo and o.get("stage") not in ("no_plan", "planned"):      # an A8 plan nobody executed yet
            rows.append([repo, key, o.get("planner", "O"), o.get("outcome") or o.get("final", ""), "", "", False,
                         o.get("stage", ""),
                         o.get("failed_gate") or "", (o.get("why") or "")[:200], "", bool(o.get("accepted"))])
    return rows


def merge_a8(ofall, repo: str, add: Path) -> None:
    """A8 rows over A5's: a plan only (llm_fallback.jsonl) or a judged execution (llm_exec.jsonl, latest wins).
    An A5 success is never replaced."""
    def a5_won(key):
        p = ofall.get((repo, key)) or {}
        return p.get("planner", "O") == "O" and p.get("accepted") and p.get("final") in ("removed", "reduced")
    for r in jsonl(add / "llm_fallback.jsonl"):
        if not a5_won(r["key"]):
            ofall[(repo, r["key"])] = {**r, "planner": "LLM", "accepted": False, "final": "",
                                       "llm_planned": r.get("stage") == "planned"}
    for r in jsonl(add / "llm_exec.jsonl"):
        if not a5_won(r["key"]):
            ofall[(repo, r["key"])] = {**r, "planner": "LLM", "llm_planned": False}


def a8_suggestions(repo: str, add: Path):
    """Manual and out-of-scope steps of the latest A8 plan per batch: the work tools cannot do or the plan's
    scope does not cover."""
    rows = []
    for mode, d in (("targeted", "llm_plans"), ("all", "llm_plans_all")):
        for latest in sorted((add / d).glob("*/latest.txt")):
            folder = latest.parent / latest.read_text(encoding="utf-8").strip()
            if not (folder / "plan.json").is_file():
                continue
            p = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
            for s in (p.get("plan") or {}).get("steps", []):
                if s.get("kind") == "manual" or s.get("status") == "out_of_scope":
                    rows.append([repo, mode, p.get("batch"), p.get("phase"),
                                 ", ".join(x.get("smell_id", "") for x in p.get("smells", [])), s.get("id"),
                                 s.get("kind"), s.get("technique"), s.get("status"),
                                 s.get("description") or json.dumps(s.get("op"), sort_keys=True),
                                 ", ".join(s.get("files") or []), "; ".join(s.get("reasons") or []),
                                 str(folder / "plan.md")])
    return rows


# How each add-on works, in plain words. "Earlier finding" points to docs/01-previous-iterations.md.
ADDONS = [
    ("T (baseline)", "The teammate pipeline, github.com/indudhara59/DSARP @ b2bbe2e, run end to end with its own 14 "
     "stages and its own verdict. Never edited.",
     "Finds smells (Arcan + Designite output), groups them, plans moves with its model, writes one patch per group "
     "(verify/<group>/plan.patch), builds it with Maven and sets a status (removed / reduced / not_applicable) "
     "from its model, not from a detector re-run.",
     "repo", "results/verify/verification.json, report.html", "the BASELINE column"),
    ("A0 baseline validity", "Earlier runs compared patches against a suite that had silently stopped part way, so "
     "'no new failure' proved nothing.",
     "Clones T's checkout clean, compiles the whole project, runs the FULL test suite once and Arcan once. If the "
     "suite did not run or stopped part way (tested modules skipped), every verdict on that repo is INVALID. "
     "Surefire's per-test reports count as proof the suite ran (io prints no 'Tests run:' lines).",
     "T's checkout", "addons/baseline_tests.json, baseline_validity.json", "Repo tests sheet"),
    ("A1 final gates", "T accepted plans that broke tests it never ran, and T's build check skips modules.",
     "Applies T's patch to a clean copy, then: after-apply check, whole-project build, structure (cycle oracle, no "
     "new cycle), dispatch, reflection, the full test suite against A0 (a test that newly fails or stops running "
     "rejects; flaky ones are re-run, and a re-run can only reject), API break count (japicmp, advisory). "
     "A plan is executable only if every gate passes.",
     "verify/<group>/plan.patch", "addons/judge.jsonl", "FINAL plans executable"),
    ("A2 detector confirmation", "T's 'removed' is a model prediction; earlier trials found many 'removed' smells "
     "still present when Arcan was re-run.",
     "Runs Designite on the clean tree BEFORE and on every accepted copy AFTER (Arcan too). A smell counts as removed "
     "only if Designite (primary) or Arcan (when Designite has no mapping for the type) sees it before and not after. "
     "A smell neither tool can see stays 'unconfirmed' and does not count. Severity is noted separately.",
     "triage/smells_triaged.csv, accepted copy", "designite_before/, g/<group>/designite_after/",
     "FINAL smells removed, severity reduced"),
    ("A3 outcome scale", "Earlier sheets mixed 'patch applied', 'built' and 'removed' in one column.",
     "One label per smell: not_applicable, no_plan, t_build_fail, build_fail, gate_fail:<gate>, invalid, "
     "not_reproduced, unconfirmed, unchanged, reduced, removed.",
     "A1 + A2", "addons/outcomes.csv", "Smells sheet, final_label"),
    ("A4 facade fallback", "Accepted moves can break the public API (classes moved out of an exported package).",
     "For an accepted patch with API breaks, adds deprecated facades at the old names and keeps them only if every "
     "gate still passes.", "operations.json", "addons/facades.jsonl", "Facades (A4) sheet"),
    ("A5 O-planner", "T has no plan for many smells; on the 300-smell mix our planner then T removed 91 vs T 66.",
     "For smells T left without a plan (package/class cycle, unstable dependency, hub), our beam planner proposes "
     "moves; judged by A1 + A2 like any T plan.", "outcomes.csv no_plan rows", "addons/o_fallback.jsonl",
     "removed via O planner"),
    ("A6 this workbook", "Results were spread across run folders.",
     "Counts everything with formulas over the Smells and Plans sheets: T alone (BASELINE) vs T + add-ons (FINAL).",
     "all of the above", "final_vs_baseline.xlsx", "-"),
    ("A7 test-path repair", "T writes a moved test class to <new package dir>/src/test/java/<old path>, outside "
     "Maven's source roots, so those tests silently stop running (cli: 982 -> 802 tests) and A1 rejects the plan.",
     "Rewrites each misplaced target to src/test/java/<new package dir>/<File>, judges the repaired patch with "
     "A1 + A2, and its verdict replaces the original. Also re-runs Designite after for any accepted plan whose "
     "Designite after-run failed (licence server error).", "verify/<group>/plan.patch, judge.jsonl",
     "addons/a7/<group>/plan.patch, a7.jsonl", "removed via A7 repair"),
    ("A8 LLM planner", "Many kept smells stay unsolved: T and A5 have no plan, or their plan is rejected or changes "
     "nothing; many techniques (extract class, callbacks, facades) have no tool operation.",
     "Batch LLM planner (NVIDIA Nemotron): plans for unsolved smells around SCC/hub centers, first on top of the "
     "changes the pipeline applied, then the rest; tool operations and manual techniques; every step checked "
     "against the code; plans only, archived, never overwritten; --all plans every smell of one repo. A plan "
     "counts as removed only after scripts/a8_exec.py executed it and A1 + A2 judged it.",
     "outcomes.csv, o_fallback.jsonl, combined/plan.patch",
     "addons/llm_plans/<batch>/<sha>/plan.md, llm_fallback.jsonl, llm_exec.jsonl",
     "planned by LLM; removed via O / LLM planner"),
]

# Changes made in this round, with the evidence that forced each one.
CHANGES = [
    ("Gate: moved test classes", "dsarp-unified/dsarp/tools/arcan_runner.py tests_no_worse",
     "csv: a plan that moved test classes was rejected for 'N tests stopped running' although the suite still ran "
     "964 tests, the same as the baseline.",
     "A test that vanished is matched to a new test with the same class simple name and method, one to one; it is "
     "not 'stopped'. If the moved test fails it still counts as a new failure.", "tests/test_known_answers.py (3)"),
    ("A7 test-path repair", "dsarp_addons/testpath.py", "cli 982 -> 802 tests on T's patch; 76-368 tests "
     "'stopped running' on io.", "See How add-ons work.", "tests/test_testpath.py (6)"),
    ("Detector-only 'removed'", "dsarp_addons/judge.py, scripts/build_workbook.py",
     "User rule: only smells Designite or Arcan can detect count.",
     "BASELINE removed also needs detector confirmation now, not only T's status.", "-"),
    ("Severity noted", "dsarp_addons/outcomes.py designite_severity", "User rule: note severity reductions too.",
     "Designite's own measure before->after (class count, cycle members, feature sets); 'severity reduced' = "
     "still detected but smaller. Never counted as removed.", "tests/test_outcomes.py (3)"),
    ("A0: surefire reports prove the suite ran", "dsarp_addons/judge.py baseline_validity",
     "io: Maven printed no 'Tests run:' lines, but surefire wrote 6,437 results (38 failing, as in T's baseline); "
     "A0 marked io INVALID and 6 plans that passed every gate were rejected.",
     "The suite counts as run if either the console totals or the per-test reports exist. io's 6 verdicts restored "
     "(backups *_falseinvalid.*).", "tests/test_judge.py (1)"),
    ("Designite before/after retry", "dsarp_addons/testpath.py run, retry_designite",
     "8 Dec 18:08: Designite's licence server answered 502. Designite fell back to trial mode and wrote empty CSVs: "
     "io's 6 accepted plans had no after-run, collections had no before-run at all.",
     "Before outcomes are written, a missing before-run is re-run on the clean tree, and every accepted plan "
     "without an after-run gets one more run on a fresh patched copy.", "tests/test_testpath.py (1)"),
    ("Maven off PATH for add-ons", "scripts/run_addons.ps1",
     "cli: WinError 2, a bare 'mvn' on PATH broke the add-on Maven calls.",
     "PATH holds only Git's usr/bin and the JDK; Maven is found by full path.", "-"),
]


def explain_sheets(wb, n_repos: int) -> None:
    """Baseline vs Final (metrics as rows, as in the earlier comparison workbooks), How add-ons work, Changes."""
    all_row = n_repos + 2                               # Summary: header, one row per repo, then ALL
    s = lambda col: "=Summary!$%s$%d" % (col, all_row)
    tplans = '=COUNTIFS(Plans!$C:$C,"T")+COUNTIFS(Plans!$C:$C,"T+A7")'
    ws = wb.create_sheet("Baseline vs Final", 0)
    ws.append(["Metric (all repos)", "BASELINE: T alone", "FINAL: T + add-ons", "Change", "How it is measured"])
    rows = [
        ("Smells found (T's triage)", s("B"), s("B"),
         "Arcan + Designite smells T read; the same list on both sides."),
        ("Plans (patches)", tplans, s("C"), "T's patches; FINAL adds our O-planner's."),
        ("Plans executable", s("D"), s("G"),
         "BASELINE: T's own build status 'builds and tests pass'. FINAL: every A1 gate passes."),
        ("Smells removed (Designite/Arcan confirmed)", s("E"), s("H"),
         "Plan executable AND the detector sees the smell before and not after."),
        ("  of which in production code", "", s("I"), "At least one member package under src/main/java."),
        ("Severity reduced, smell still present", s("F"), s("J"),
         "Fewer members flagged, a shorter cycle, or a lower Designite measure. Not counted as removed."),
        ("  removed thanks to A7 test-path repair", "", s("K"), "T's plan, fixed by A7."),
        ("  removed thanks to A5 O-planner / A8 LLM planner", "", s("L"), "Smells T did not solve."),
        ("T claims removed (not verified)", s("M"), "", "T's status 'removed' from its model; for reference only."),
    ]
    for i, (name, b, f, how) in enumerate(rows, start=2):
        ws.append([name, b, f, '=IF(OR(B%d="",C%d=""),"",C%d-B%d)' % ((i,) * 4) if b and f else "", how])
    for c in ws[1]:
        c.font, c.fill = BOLD, HEAD
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.font, c.alignment = FONT, Alignment(wrap_text=True, vertical="top")
    for col, w in zip("ABCDE", (42, 18, 18, 10, 80)):
        ws.column_dimensions[col].width = w
    sheet(wb, "How add-ons work", ["Step", "Problem it fixes (earlier finding)", "How it works", "Reads", "Writes",
                                   "Shows up as"], [list(a) for a in ADDONS], [22, 50, 80, 28, 34, 26])
    sheet(wb, "Changes this round", ["Change", "Where", "Evidence that forced it", "What it does now", "Tests"],
          [list(c) for c in CHANGES], [28, 40, 60, 70, 26])
    for name in ("How add-ons work", "Changes this round"):
        for row in wb[name].iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")


def repo_tests(repo: str, add: Path):
    """A0's baseline run per repo: tests, failing, validity, Designite before."""
    from collections import Counter
    v = json.loads((add / "baseline_validity.json").read_text(encoding="utf-8")) \
        if (add / "baseline_validity.json").exists() else {}
    t = json.loads((add / "baseline_tests.json").read_text(encoding="utf-8")) \
        if (add / "baseline_tests.json").exists() else {}
    c = Counter((t.get("outcomes") or {}).values())
    judged = {r["group_id"]: r for r in jsonl(add / "judge.jsonl")}
    judged.update({r["group_id"]: r for r in jsonl(add / "a7.jsonl")})
    return [repo, len(t.get("outcomes") or {}) or "", c["failure"] + c["error"] if t else "", c["skipped"] if t else "",
            bool(t.get("partial")) if t else "", v.get("invalid") or ("valid" if v else "not run yet"),
            # rows Designite reported before (A0 or A7's re-run); accepted plans that also have an after-run
            max(0, len((add / "designite_before" / "ArchitectureSmells.csv").read_text(encoding="utf-8").splitlines())
                - 1) if (add / "designite_before" / "ArchitectureSmells.csv").exists() else "",
            sum(bool((r.get("verdict") or {}).get("accepted") and r.get("designite_after")) for r in judged.values()),
            len(judged) or "", sum(bool((r.get("verdict") or {}).get("accepted")) for r in judged.values()) or 0,
            round(sum(r.get("secs") or 0 for r in judged.values()) / 3600, 1) or ""]


def main(out: Path) -> None:
    smells, stages, facades, ofall, plans, suggestions = [], [], [], {}, [], []
    for repo in REPOS:
        d = RUNS / repo
        st = {}
        raw = (d / "stages.txt").read_bytes() if (d / "stages.txt").exists() else b""
        # PowerShell 5 Tee-Object writes UTF-16 with a BOM
        for line in raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig").splitlines():
            if ": " not in line:
                continue
            name, rest = line.split(": ", 1)
            st[name] = rest
        raw = (d / "addons_stages.txt").read_bytes() if (d / "addons_stages.txt").exists() else b""
        for line in raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig").splitlines():
            if ": " in line:
                name, rest = line.split(": ", 1)
                st["addon " + name] = rest
        stages.append([repo] + [st.get(s, "not run") for s in
                                ("checkout", "ingest", "model", "triage", "learn", "plan", "explain", "prepare-build",
                                 "baseline", "align", "verify", "loop", "combine", "report",
                                 "addon judge", "addon a7", "addon facades", "addon oplanner",
                                 "addon llmplanner")])
        add = d / "results" / "addons"
        for r in jsonl(add / "o_fallback.jsonl"):
            ofall[(repo, r["key"])] = r
        merge_a8(ofall, repo, add)                      # A8 runs only where A5 did not succeed
        suggestions.extend(a8_suggestions(repo, add))
        for r in jsonl(add / "facades.jsonl"):
            facades.append([repo, r["group_id"], r.get("stage"), r.get("accepted"), r.get("api_without"),
                            r.get("api_with"), r.get("fallback"), r.get("failed_gate") or r.get("why", "")])
        f = add / "outcomes.csv"
        prod = production_packages(add / "tree")
        if f.exists():
            with f.open(encoding="utf-8", newline="") as fh:
                for r in csv.DictReader(fh):
                    o = ofall.get((repo, r["smell_id"])) or {}
                    o_ok = bool(o.get("accepted"))
                    o_success = o_ok and o.get("final") in ("removed", "reduced")
                    t_removed = r["final_label"] == "removed"
                    smells.append({**r, "repo": repo, "o_final": o.get("final", ""), "o_success": o_success,
                                   "llm_planned": bool(o.get("llm_planned")),
                                   "production": in_production(json.loads(r["members"]), r["level"], prod),
                                   "combined": r["success"] == "True" or o_success,
                                   # the two measures, baseline (T alone) and final (T + add-ons)
                                   # removed counts only when Designite or Arcan sees it before and not after
                                   "base_removed": r["t_label"] == "t_accepted:removed" and t_removed
                                                   and not r.get("a7_repaired"),
                                   "base_reduced": r["t_label"].startswith("t_accepted:")
                                                   and r.get("severity_reduced") == "True"
                                                   and not r.get("a7_repaired"),
                                   "t_claims_removed": r["t_label"].endswith(":removed"),
                                   "final_removed": t_removed or (o_ok and o.get("final") == "removed"),
                                   "final_reduced": (r.get("severity_reduced") == "True"
                                                     or (o_ok and o.get("final") == "reduced")),
                                   "removed_by": ("T+A7" if r.get("a7_repaired") else "T") if t_removed else
                                                 (o.get("planner", "O") if o_ok and o.get("final") == "removed"
                                                  else "")})
        plans.extend(plan_rows(repo, d / "results", ofall))

    # 300-smell mix: sampled smell -> T triaged smell
    index = {}
    for s in smells:
        kind = KIND.get((s["type"], s["level"]))
        if kind:
            index.setdefault((s["repo"], kind, norm(kind, json.loads(s["members"]))), s)
    mix = []
    for t in json.loads(TRIALS.read_text(encoding="utf-8")):
        s = index.get((t["repo"], t["kind"], norm(t["kind"], t["members"])))
        mix.append([t["repo"], t["kind"], t["severity"], len(t["members"]), "|".join(t["members"])[:300],
                    s["smell_id"] if s else "no matching T smell", s["decision"] if s else "",
                    s["t_label"] if s else "", s["final_label"] if s else "", s["decided_by"] if s else "",
                    s["o_final"] if s else "", bool(s and s["combined"])])

    wb = Workbook()
    wb.remove(wb.active)
    cols = ["repo", "smell_id", "tool", "type", "level", "severity", "size", "decision", "reason", "group_id",
            "t_label", "t_build", "t_why", "final_label", "failed_gate", "designite", "arcan", "decided_by",
            "success", "api_breaks", "a7_repaired", "designite_severity", "o_final", "o_success", "combined", "base_removed",
            "base_reduced", "t_claims_removed", "final_removed", "final_reduced", "removed_by", "llm_planned", "production", "members"]
    sm = sheet(wb, "Smells", cols, [[s.get(c, "") for c in cols] for s in smells],
               [24, 18, 9, 22, 8, 8, 6, 8, 30, 16, 22, 22, 40, 20, 14, 12, 12, 10, 8, 8, 8, 12, 14, 8, 9, 9, 9, 9, 9, 9,
                9, 9, 12, 60])
    # one row per distinct smell: Designite and Arcan often report the same cycle under two ids
    a7_files = {(p[0], p[1]): p[10] for p in plans}
    removed = {}
    for s in smells:
        if s["final_removed"]:
            key = (s["repo"], s["type"], s["level"], frozenset(json.loads(s["members"])))
            removed.setdefault(key, []).append(s)
    rows = []
    for (repo, typ, level, members), ss in removed.items():
        s = ss[0]
        if s["removed_by"] in ("O", "LLM"):
            o = ofall[(repo, s["smell_id"])]
            # O's trial outcome is Arcan's re-run; Designite overrides it only when its after-run worked
            by = "designite" if o.get("designite") else "arcan"
            ops = o.get("ops") or {}
            change = "%s-planner moved " % s["removed_by"] + ", ".join(
                ["%s to %s" % (c.rsplit(".", 1)[-1], p) for c, p in ops.get("moves", [])] +
                ["inverted %s -> %s" % (p, c.rsplit(".", 1)[-1]) for p, c in ops.get("inversions") or []]) \
                if s["removed_by"] == "O" else "A8 plan %s executed (%s)" % (o.get("batch"), o.get("workspace", ""))
            baseline = "no: T had no plan"
        else:
            by = s["decided_by"]
            change = "T's plan" + (", A7 repaired %s files so it builds" % a7_files.get((repo, s["group_id"]))
                                   if s["removed_by"] == "T+A7" else "")
            baseline = "no: T's own verdict rejected it" if s["t_label"].startswith("t_rejected") else "yes"
        sev = s.get("designite_severity") or ""
        rows.append([repo, typ, level, ", ".join(sorted(members)), " = ".join(x["smell_id"] for x in ss),
                     s["group_id"], s["removed_by"], by + (" (severity %s)" % sev if sev and sev != "None" else ""),
                     change, baseline])
    rm = sheet(wb, "Removed smells", ["repo", "type", "level", "members", "smell ids (same smell)", "plan",
                                      "removed by", "confirmed by", "what changed", "counts for baseline?"],
               rows, [24, 20, 8, 80, 40, 16, 10, 22, 60, 28])
    rm.append([])
    for note in ["%d rows = %d distinct smells removed, each seen by Designite or Arcan before and not after."
                 % (sum(len(v) for v in removed.values()), len(removed)),
                 "None count for the baseline: T alone confirms 0 removals.",
                 "O-planner rows with no Designite after-run were confirmed by Arcan alone.",
                 "Severity reduced but smell still present is in Smells (final_reduced), not here."]:
        rm.append([note])
        rm.cell(rm.max_row, 1).font = FONT
    n = sm.max_row
    rng = lambda col: "Smells!$%s$2:$%s$%d" % (col, col, max(n, 2))
    letter = {c: sm.cell(1, i + 1).column_letter for i, c in enumerate(cols)}
    pcols = ["repo", "plan", "planner", "T status (T's prediction)", "T build", "T accepted",
             "baseline executable", "final verdict", "failed gate", "why", "A7 files fixed", "final executable"]
    pl = sheet(wb, "Plans", pcols, plans, [24, 22, 8, 14, 22, 9, 10, 14, 14, 50, 8, 10])
    prng = lambda i: "Plans!$%s$2:$%s$%d" % ((pl.cell(1, i).column_letter,) * 2 + (max(pl.max_row, 2),))

    summ = wb.create_sheet("Summary", 0)
    head = ["repo", "smells", "plans (T + O)",
            "BASELINE plans executable", "BASELINE smells removed", "BASELINE severity reduced (not removed)",
            "FINAL plans executable", "FINAL smells removed", "of which in production code",
            "FINAL severity reduced (not removed)",
            "removed via A7 repair", "removed via O / LLM planner", "T claims removed (unverified)",
            "planned by LLM (not executed)"]
    summ.append(head)
    for c in summ[1]:
        c.font, c.fill, c.alignment = BOLD, HEAD, Alignment(wrap_text=True)
    R, L, PR = rng(letter["repo"]), letter, prng(1)
    for repo in REPOS + ["ALL"]:
        crit = '"%s"' % repo if repo != "ALL" else '"*"'
        f = lambda col, val: 'COUNTIFS(%s,%s,%s,%s)' % (R, crit, rng(L[col]), val)
        p = lambda i: 'COUNTIFS(%s,%s,%s,TRUE)' % (PR, crit, prng(i))
        summ.append([repo,
                     "=COUNTIFS(%s,%s)" % (R, crit),
                     "=COUNTIFS(%s,%s)" % (PR, crit),
                     "=" + p(7),
                     "=" + f("base_removed", "TRUE"),
                     "=" + f("base_reduced", "TRUE"),
                     "=" + p(12),
                     "=" + f("final_removed", "TRUE"),
                     "=COUNTIFS(%s,%s,%s,TRUE,%s,\"yes\")" % (R, crit, rng(L["final_removed"]), rng(L["production"])),
                     "=" + f("final_reduced", "TRUE"),
                     "=" + f("removed_by", '"T+A7"'),
                     "=" + f("removed_by", '"O"') + "+" + f("removed_by", '"LLM"'),
                     "=" + f("t_claims_removed", "TRUE"),
                     "=" + f("llm_planned", "TRUE")])
    for row in summ.iter_rows(min_row=2):
        for c in row:
            c.font = BOLD if row[0].value == "ALL" else FONT
    summ.column_dimensions["A"].width = 26
    for col in "BCDEFGHIJKLMN":
        summ.column_dimensions[col].width = 15
    summ.append([])
    for note in [
        "BASELINE = T (github.com/indudhara59/DSARP @ b2bbe2e) end to end with its own stages and its own verdict.",
        "  plans executable: T's build status is 'builds and tests pass' (or T accepted the plan).",
        "  smells removed: T accepted the plan, its status for the smell is 'removed', and Designite or Arcan "
        "finds the smell before and not after.",
        "FINAL = T + add-ons: our gates (A0, A1), detector re-run (A2, Designite primary, Arcan otherwise), "
        "A7 test-path repair, A5 our planner for smells T has no plan for.",
        "  plans executable: the patch applies, the whole project builds and the full suite shows no new failure "
        "and no lost test (Plans sheet).",
        "  smells removed: plan executable AND the detector finds the smell before and not after "
        "(Designite when it detects the type and ran on both sides, Arcan otherwise; neither = not counted).",
        "  severity reduced: plan executable, smell still detected but smaller: fewer member packages flagged, "
        "a shorter cycle, or a lower Designite measure (class count, cycle members, feature sets). "
        "Shown on its own, never counted as removed.",
        "T claims removed: T's status 'removed', which T sets from its own model even for plans it never built "
        "or did not accept; shown for reference, not counted as removed.",
    ]:
        summ.append([note])

    sheet(wb, "Smell mix 300", ["repo", "kind", "severity", "size", "members", "T smell", "T triage", "T verdict",
                                "final label", "decided by", "O fallback", "combined success"], mix,
          [24, 18, 9, 6, 50, 18, 8, 22, 20, 10, 14, 10])
    sheet(wb, "A8 suggestions", ["repo", "mode", "batch", "phase", "smells", "step", "kind", "technique", "status",
                                 "what to do", "files", "reasons", "plan"], suggestions,
          [24, 9, 12, 6, 30, 6, 8, 20, 12, 60, 40, 40, 60])
    sheet(wb, "Facades (A4)", ["repo", "group", "stage", "accepted", "API breaks without", "API breaks with",
                               "fell back", "why"], facades, [24, 16, 10, 9, 10, 10, 9, 50])
    sheet(wb, "Repo tests", ["repo", "baseline tests (A0)", "failing before", "skipped", "partial", "A0 verdict",
                             "Designite smells before", "passed plans with Designite after", "plans judged",
                             "plans passed gates",
                             "judge hours"],
          [repo_tests(r, RUNS / r / "results" / "addons") for r in REPOS], [26, 12, 10, 9, 8, 22, 10, 10, 9, 10, 9])
    explain_sheets(wb, len(REPOS))
    sheet(wb, "Stages",["repo", "checkout", "ingest", "model", "triage", "learn", "plan", "explain", "prepare-build",
                         "baseline", "align", "verify", "loop", "combine", "report",
                         "add-on judge", "A7 testpath", "A4 facades", "A5 O-planner", "A8 LLM planner"], stages,
          [24] + [16] * 19)
    wb.save(out)
    print(out, len(smells), "smells,", len(mix), "mix rows")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("C:/Users/Rohit/PycharmProjects/dsarp-final/final_vs_baseline.xlsx"))
