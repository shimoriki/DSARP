"""Add-ons A0-A3 on one repository's T results: baseline validity, final gates, detector confirmation, labels.

    py -m dsarp_addons.judge <run root> [--designite-before DIR] [--no-designite]

<run root> is a run_baseline.ps1 folder (results/, work/<name>/). Everything is written under
results/addons/; T's own files are only read. T's verdict is the pre-filter: a patch T's Maven build
already broke is labelled t_build_fail and not built again; every other patch goes through our gates
(scc_dissolve.measure: apply, after-apply, whole-project build, structure, dispatch, reflection,
full suite vs baseline with reject-only flake reruns, API) and, if accepted, through Arcan and
Designite. Designite is primary when it ran on both sides; otherwise Arcan decides.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

from dsarp.experiments.large_cycle import _baseline_tests
from dsarp.experiments.scc_dissolve import measure, prepare
from dsarp.experiments.t_trials import lf_patch
from dsarp.tools.arcan import ArcanAdapter

from . import designite
from .outcomes import (arcan_outcome, designite_outcome, designite_severity, final_label, has_plan, read_csv, t_label, triaged,
                       verification)

T_BROKE_BUILD = "breaks the build"


def clean_tree(checkout: Path, tree: Path) -> Path:
    """A clean clone of T's checkout at its HEAD (T's own workspace is never touched)."""
    if not (tree / ".git").exists():
        subprocess.run(["git", "clone", "-q", str(checkout), str(tree)], check=True)
    return tree


def baseline_validity(tests: Dict[str, Any]) -> Optional[str]:
    """A0: why no patch can be accepted against this baseline, or None."""
    # surefire's per-test reports count too: some builds print no "Tests run:" lines (io)
    if not tests or not (tests.get("tests_run") or tests.get("outcomes")):
        return "baseline test suite did not run"
    if tests.get("partial"):
        return "partial baseline: %s" % (tests.get("skipped_modules") or "suite stopped part way")
    return None


def judge_group(tree: Path, patch: Path, packages, base, tests, gdir: Path, patches: Path,
                keep: bool) -> Dict[str, Any]:
    plan = {"patch": str(lf_patch(patch, patches)), "component": packages, "size": len(packages) + 1,
            "moves": [], "predicted_left": len(packages), "planner": "T"}
    try:
        return measure(tree, plan, base, gdir, tests, "text", False, keep_copy=keep)
    except Exception as e:                              # one patch's crash must not end the batch
        return {"stage": "error", "why": "%s: %s" % (type(e).__name__, str(e)[:300])}


def judge_one(tree: Path, patch: Path, gid: str, pkgs, base, tests, gdir: Path, patches: Path, d_before,
              invalid: Optional[str]) -> Dict[str, Any]:
    """One patch through our gates, then Designite on the accepted copy: the judge.jsonl row."""
    t0 = time.time()
    r = judge_group(tree, patch, pkgs, base, tests, gdir, patches, keep=d_before is not None)
    adir = gdir / "work" / "arcan_after" / "arcan"
    row = {"group_id": gid, "stage": r.get("stage"), "level": r.get("level"), "verdict": r.get("verdict"),
           "why": (r.get("why") or (r.get("verdict") or {}).get("why") or "")[:300],
           "tests": r.get("tests"), "api": (r.get("api") or {}).get("count"),
           "compile": r.get("compile"), "novel_cycles": r.get("novel_cycles"),
           "arcan_after": str(adir) if adir.is_dir() else None, "designite_after": None}
    if invalid and (row["verdict"] or {}).get("accepted"):
        row["verdict"] = {**row["verdict"], "accepted": False, "state": "INVALID", "why": invalid}
    copy = gdir / "accepted_copy"
    if copy.is_dir():
        if d_before is not None:
            rows = designite.run(copy, gdir / "designite_after")
            row["designite_after"] = str(gdir / "designite_after") if rows is not None else None
        shutil.rmtree(copy, ignore_errors=True)
    row["secs"] = round(time.time() - t0)
    return row


def run(root: Path, designite_before: Optional[Path], use_designite: bool) -> Path:
    name = root.name
    res = root / "results"
    out = res / "addons"
    out.mkdir(parents=True, exist_ok=True)
    tree = clean_tree(root / "work" / name, out / "tree")
    base = prepare(tree, out)                           # A0: whole-project test-compile, oracle, jdeps, Arcan
    tests = _baseline_tests(tree, out)                  # A0: full suite on the clean tree
    invalid = baseline_validity(tests)
    arcan_before = ArcanAdapter().import_findings(out / "arcan_before" / "arcan")
    d_ok = designite.healthy(out / "designite_health") if use_designite else {"ok": False, "why": "switched off"}
    d_before = None
    if designite_before:                                # detector output T itself ingested (same commit)
        d_before = designite.rows_from(designite_before)
    elif d_ok.get("ok"):
        d_before = designite.run(tree, out / "designite_before")
    (out / "baseline_validity.json").write_text(json.dumps(
        {"invalid": invalid, "tests": {k: tests.get(k) for k in ("status", "tests_run", "failures", "errors",
                                                                  "partial", "skipped_modules")},
         "designite_health": d_ok, "designite_before": None if d_before is None else len(d_before)},
        indent=1, default=str), encoding="utf-8")

    recs = verification(res)
    groups = {g["group_id"]: g for g in read_csv(res / "triage" / "groups.csv")}
    judged_path = out / "judge.jsonl"
    judged: Dict[str, Dict[str, Any]] = {}
    if judged_path.exists():
        for line in judged_path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            judged[r["group_id"]] = r
    for gid, rec in recs.items():
        if gid in judged or not has_plan(rec) or (rec.get("build") or {}).get("status") == T_BROKE_BUILD:
            continue
        pkgs = json.loads((groups.get(gid) or {}).get("packages") or "[]")
        row = judge_one(tree, res / "verify" / gid / "plan.patch", gid, pkgs, base, tests, out / "g" / gid,
                        out / "patches", d_before, invalid)
        judged[gid] = row
        with judged_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")
        print(name, gid, row["stage"], (row["verdict"] or {}).get("state"), (row["verdict"] or {}).get("failed_gate"),
              flush=True)
    write_outcomes(res, recs, judged, arcan_before, d_before)
    return out


def write_outcomes(res: Path, recs, judged, arcan_before, d_before) -> None:
    import csv
    cache: Dict[str, Any] = {}

    def after(gid: str):
        if gid not in cache:
            j = judged.get(gid) or {}
            a = ArcanAdapter().import_findings(Path(j["arcan_after"])) if j.get("arcan_after") else None
            d = designite.rows_from(Path(j["designite_after"])) if j.get("designite_after") else None
            cache[gid] = (a, d)
        return cache[gid]

    rows = []
    for s in triaged(res):
        gid = s.get("group_id") or ""
        rec, j = recs.get(gid), judged.get(gid)
        a_out = d_out = sev = None
        if j and (j.get("verdict") or {}).get("accepted"):
            a_after, d_after = after(gid)
            a_out = arcan_outcome(s, arcan_before, a_after)
            d_out = designite_outcome(s, d_before, d_after)
            sev = designite_severity(s, d_before, d_after)
        detector = d_out if d_out is not None else a_out
        label = final_label(s, rec, j, detector)
        # still detected but smaller: fewer members flagged, a shorter cycle, or a lower Designite measure
        lower = label == "reduced" or (label == "unchanged" and sev is not None and 0 < sev[1] < sev[0])
        rows.append({"smell_id": s["smell_id"], "tool": s["tool"], "type": s["type"], "level": s["level"],
                     "severity": s["severity"], "size": s["size"], "decision": s["decision"],
                     "reason": s.get("reason", ""), "group_id": gid, "members": json.dumps(s["members"]),
                     "t_label": t_label(rec) if s.get("decision") == "keep" and gid else "not_applicable",
                     "t_build": ((rec or {}).get("build") or {}).get("status", ""),
                     "t_why": ((rec or {}).get("why_not_accepted") or "")[:200],
                     "final_label": label, "failed_gate": ((j or {}).get("verdict") or {}).get("failed_gate") or "",
                     "arcan": a_out or "", "designite": d_out or "",
                     "decided_by": "designite" if d_out is not None else ("arcan" if a_out is not None else ""),
                     "success": label in ("removed", "reduced"), "api_breaks": (j or {}).get("api"),
                     "a7_repaired": (j or {}).get("repaired") or "",
                     "designite_severity": "%g->%g" % sev if sev else "", "severity_reduced": lower})
    with (res / "addons" / "outcomes.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["smell_id"])
        w.writeheader()
        w.writerows(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("--designite-before", type=Path)
    ap.add_argument("--no-designite", action="store_true")
    a = ap.parse_args()
    print(run(a.root, a.designite_before, not a.no_designite))


if __name__ == "__main__":
    main()
