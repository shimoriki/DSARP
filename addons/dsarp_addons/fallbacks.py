"""Add-ons A4 (facades on accepted T patches that break API) and A5 (our planner for smells T has no plan for).

    py -m dsarp_addons.fallbacks facades <run root>
    py -m dsarp_addons.fallbacks oplanner <run root>

Both run after `dsarp_addons.judge` (they reuse its cached baseline in results/addons/) and only read T's files.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from dsarp.experiments.large_cycle import _baseline_tests
from dsarp.experiments.scc_dissolve import facade_first, measure, prepare
from dsarp.experiments.smell_trials import run_trial
from dsarp.experiments.t_trials import lf_patch
from dsarp.verification.effect_checker import remove_tree

from . import designite
from .outcomes import ARCAN_KIND, designite_outcome, read_csv


def _jsonl(path: Path) -> Dict[str, Dict[str, Any]]:
    if not path.exists():
        return {}
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {r["key"]: r for r in rows}


def _append(path: Path, row: Dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def move_ops(ops: List[Dict[str, Any]]) -> Optional[List[List[str]]]:
    """[[class, to_package]] when every kept operation is a class move (facades exist only for moves)."""
    if not ops or any(o.get("op") != "move_class" for o in ops):
        return None
    return [[o["class"], o["to_package"]] for o in ops]


def facades(root: Path) -> None:
    res, out = root / "results", root / "results" / "addons"
    tree, base, tests = out / "tree", prepare(out / "tree", out), _baseline_tests(out / "tree", out)
    judged = [json.loads(l) for l in (out / "judge.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    path, done = out / "facades.jsonl", _jsonl(out / "facades.jsonl")
    for j in judged:
        gid = j["group_id"]
        if gid in done or not (j.get("verdict") or {}).get("accepted") or not j.get("api"):
            continue
        ops = json.loads((res / "verify" / gid / "operations.json").read_text(encoding="utf-8")).get("kept") or []
        moves = move_ops(ops)
        row: Dict[str, Any] = {"key": gid, "group_id": gid, "api_without": j.get("api")}
        if moves is None:
            row.update(stage="not_applicable", why="plan has operations other than class moves")
        else:
            plan = {"patch": str(lf_patch(res / "verify" / gid / "plan.patch", out / "patches")),
                    "component": j.get("component") or [], "size": 1, "moves": moves, "predicted_left": 0,
                    "planner": "T+facades"}
            t0 = time.time()
            try:
                r = facade_first(lambda p, f: measure(tree, p, base, out / "f" / gid, tests, "text", f), plan)
                v = r.get("verdict") or {}
                row.update(stage=r.get("stage"), accepted=bool(v.get("accepted")), failed_gate=v.get("failed_gate"),
                           api_with=(r.get("api") or {}).get("count"), fallback=bool(r.get("facade_fallback")),
                           secs=round(time.time() - t0))
            except Exception as e:
                row.update(stage="error", why="%s: %s" % (type(e).__name__, str(e)[:300]))
        _append(path, row)
        print(root.name, gid, row.get("stage"), row.get("api_without"), "->", row.get("api_with"), flush=True)


def _designite_after(tree: Path, patch: Optional[str], work: Path) -> Optional[List[Dict[str, str]]]:
    if not patch:
        return None
    copy = work / "dcopy"
    remove_tree(copy)                               # git objects are read-only: ignore_errors left them behind
    subprocess.run(["git", "clone", "-q", str(tree), str(copy)], check=True)
    try:
        ok = subprocess.run(["git", "apply", "--whitespace=nowarn", str(Path(patch).resolve())], cwd=copy).returncode == 0
        return designite.run(copy, work / "designite_after") if ok else None
    finally:
        remove_tree(copy)


def oplanner(root: Path) -> None:
    res, out = root / "results", root / "results" / "addons"
    tree, base, tests = out / "tree", prepare(out / "tree", out), _baseline_tests(out / "tree", out)
    d_before = designite.rows_from(out / "designite_before")
    path, done = out / "o_fallback.jsonl", _jsonl(out / "o_fallback.jsonl")
    for s in read_csv(out / "outcomes.csv"):
        kind = ARCAN_KIND.get((s["type"], s["level"]))
        if s["final_label"] != "no_plan" or kind is None or s["smell_id"] in done:
            continue
        members = json.loads(s["members"])
        smell = {"id": s["smell_id"], "repo": root.name, "kind": kind, "severity": s["severity"], "members": members}
        work = out / "o" / s["smell_id"].replace(":", "_")
        r = run_trial(tree, smell, base, tests, work, "text", True)
        d_out = None
        if r.get("accepted") and d_before is not None:
            d_out = designite_outcome({"type": s["type"], "members": members}, d_before,
                                      _designite_after(tree, r.get("patch"), work))
        r.update(key=s["smell_id"], planner="O", designite=d_out,
                 final=(d_out if d_out is not None else r.get("outcome")) if r.get("accepted") else r.get("stage"))
        _append(path, r)
        print(root.name, kind, r.get("stage"), r.get("failed_gate"), r.get("final"), flush=True)


if __name__ == "__main__":
    {"facades": facades, "oplanner": oplanner}[sys.argv[1]](Path(sys.argv[2]))
