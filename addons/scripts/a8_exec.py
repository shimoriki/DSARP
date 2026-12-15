"""Execute an A8 plan in a protected git workspace, then judge it.

    py scripts/a8_exec.py init   <answer folder>             # results/addons/llm_plans[_all]/<batch>/<sha8>
    py scripts/a8_exec.py step   <workspace> <step id> <technique>
    py scripts/a8_exec.py revert <workspace>
    py scripts/a8_exec.py finish <workspace>

`init` copies the plan's base tree to results/addons/llm_exec[_all]/<batch>/<sha8>/tree and commits it as "base".
Whoever executes the plan (Claude, a developer) edits that tree one step at a time, runs `mvn -q -o test-compile`,
and records the step with `step` (one commit per step). `revert` undoes the last step, or a failed uncommitted
attempt, with new commits: history is never rewritten and this script deletes nothing. `finish` writes
judge-<n>/batch.patch (base..HEAD, byte-exact), checks it against the plan's scope contract, and only then judges it
on a copy of the base tree with every gate (`measure`), Arcan and Designite; the workspace itself is never handed
to the judge. Every `finish` gets a new judge-<n> folder, so earlier judgements stay.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dsarp.experiments.large_cycle import _baseline_tests  # noqa: E402
from dsarp.experiments.scc_dissolve import measure, prepare  # noqa: E402
from dsarp.tools.arcan import ArcanAdapter  # noqa: E402

from dsarp_addons import designite  # noqa: E402
from dsarp_addons.outcomes import arcan_outcome, designite_outcome  # noqa: E402
from scope_check import scope_violations  # noqa: E402

GIT = ["git", "-c", "user.name=a8", "-c", "user.email=a8@localhost", "-c", "core.autocrlf=false"]


def _git(tree: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(GIT + list(args), cwd=tree, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), (r.stderr or r.stdout).strip()[:500]))
    return r.stdout


def _fail(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 1


def _layout(ws: Path) -> Dict[str, Any]:
    """Paths around a workspace results/addons/llm_exec[_all]/<batch>/<sha8>."""
    exec_dir = ws.parent.parent
    suffix = "_all" if exec_dir.name.endswith("_all") else ""
    addons = exec_dir.parent
    return {"addons": addons, "work": addons / ("a8_work" + suffix), "rows": addons / ("llm_exec%s.jsonl" % suffix)}


def init(folder: Path) -> int:
    plans_dir = folder.parent.parent
    ws = plans_dir.parent / plans_dir.name.replace("llm_plans", "llm_exec") / folder.parent.name / folder.name
    tmp = ws.with_name(ws.name + ".tmp")
    if ws.exists():
        return _fail("workspace exists: %s (it is never replaced; work in it or finish it)" % ws)
    if tmp.exists():
        return _fail("an interrupted init left %s; inspect it and remove it by hand" % tmp)
    plan = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    base = Path(plan["base"]["tree"])
    tmp.mkdir(parents=True)
    shutil.copytree(base, tmp / "tree", ignore=shutil.ignore_patterns(".git", "target"))
    for name in ("plan.json", "plan.md"):
        shutil.copy2(folder / name, tmp / name)
    (tmp / "workspace.json").write_text(json.dumps({"answer": str(folder), "base_tree": str(base),
                                                    "created": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=1),
                                        encoding="utf-8")
    _git(tmp / "tree", "init", "-q")
    exclude = tmp / "tree" / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as f:
        f.write("\ntarget/\n")                                  # build output of the per-step test-compile
    _git(tmp / "tree", "add", "-A")
    _git(tmp / "tree", "commit", "-q", "-m", "base")
    tmp.rename(ws)
    print("workspace:", ws / "tree")
    return 0


def _dirty(tree: Path) -> bool:
    return bool(_git(tree, "status", "--porcelain").strip())


def step(ws: Path, sid: str, technique: str) -> int:
    tree = ws / "tree"
    if not _dirty(tree):
        return _fail("nothing to commit for step %s" % sid)
    _git(tree, "add", "-A")
    _git(tree, "commit", "-q", "-m", "step %s: %s" % (sid, technique))
    print(_git(tree, "log", "-1", "--format=%h %s").strip())
    return 0


def revert(ws: Path) -> int:
    """Undo the last step (or a failed uncommitted attempt) with new commits; a revert is never reverted."""
    tree = ws / "tree"
    if _dirty(tree):
        _git(tree, "add", "-A")
        _git(tree, "commit", "-q", "-m", "attempt (reverted)")
    head = _git(tree, "log", "-1", "--format=%P%n%s").splitlines()
    if not head[0].strip() or head[1].startswith("Revert "):
        return _fail("nothing to revert: the last commit is the base or already a revert")
    _git(tree, "revert", "--no-edit", "HEAD")
    print(_git(tree, "log", "-1", "--format=%h %s").strip())
    return 0


def _arcan(d: Path):
    return ArcanAdapter().import_findings(d) if Path(d).is_dir() else None


def _designite_before(tree: Path, work: Path) -> Optional[List[Dict[str, str]]]:
    rows = designite.rows_from(work / "designite_base")
    return rows if rows is not None else designite.run(tree, work / "designite_base")


def finish(ws: Path) -> int:
    tree, lay = ws / "tree", _layout(ws)
    if _dirty(tree):
        return _fail("uncommitted changes: record them with `step` or undo them with `revert` first")
    plan = json.loads((ws / "plan.json").read_text(encoding="utf-8"))
    first = _git(tree, "rev-list", "--max-parents=0", "HEAD").split()[0]
    judge = ws / ("judge-%d" % (1 + sum(1 for d in ws.glob("judge-*") if d.is_dir())))
    judge.mkdir()
    patch = judge / "batch.patch"
    patch.write_bytes(subprocess.run(GIT + ["diff", "--binary", first, "HEAD"], cwd=tree, capture_output=True,
                                     check=True).stdout)
    violations = scope_violations(plan, patch)
    verdict: Dict[str, Any] = {"violations": violations, "patch": str(patch), "accepted": False}
    if violations:
        verdict.update(stage="scope_violation", verification_status="scope_violation")
        (judge / "judge.json").write_text(json.dumps(verdict, indent=1), encoding="utf-8")
        for v in violations:
            print(v)
        return 1
    base_tree = Path(plan["base"]["tree"])
    work = Path(plan["base"].get("work") or lay["work"] / base_tree.name)    # the planner's facts for this tree
    pkgs = list(plan["center"]["packages"])
    base = prepare(base_tree, work)
    tests = _baseline_tests(base_tree, work)
    # the patch is byte-exact against a copy of the base tree: no lf_patch, which would break CRLF files
    r = measure(base_tree, {"patch": str(patch), "component": pkgs, "size": len(pkgs) + 1,
                            "moves": [], "predicted_left": len(pkgs), "planner": "llm"},
                base, judge, tests, "text", False, keep_copy=True)
    v = r.get("verdict") or {}
    accepted = bool(v.get("accepted"))
    a_before, a_after = _arcan(work / "arcan_before" / "arcan"), _arcan(judge / "work" / "arcan_after" / "arcan")
    d_before = _designite_before(base_tree, work) if accepted else None
    copy = judge / "accepted_copy"
    d_after = designite.run(copy, judge / "designite_after") if d_before is not None and copy.is_dir() else None
    finals = {}
    with lay["rows"].open("a", encoding="utf-8") as f:
        for s in plan["smells"]:
            smell = {"type": s["type"], "level": s["level"], "members": s["member_list"]}
            arc = arcan_outcome(smell, a_before, a_after) if accepted else None
            des = designite_outcome(smell, d_before, d_after) if accepted else None
            final = (des or arc or "unconfirmed") if accepted else (r.get("stage") or "rejected")
            finals[s["smell_id"]] = final
            f.write(json.dumps({"key": s["smell_id"], "batch": plan["batch"], "workspace": str(ws), "judge": str(judge),
                                "stage": r.get("stage"), "accepted": accepted, "failed_gate": v.get("failed_gate"),
                                "why": (v.get("why") or r.get("why") or "")[:300], "arcan": arc, "designite": des,
                                "final": final, "verification_status": final}) + "\n")
    verdict.update(stage=r.get("stage"), accepted=accepted, failed_gate=v.get("failed_gate"),
                   why=(v.get("why") or r.get("why") or "")[:300], smells=finals)
    (judge / "judge.json").write_text(json.dumps(verdict, indent=1, default=str), encoding="utf-8")
    print("accepted" if accepted else "rejected", json.dumps(finals))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    cmds = {"init": (1, lambda x: init(Path(x[0]))), "step": (3, lambda x: step(Path(x[0]), x[1], x[2])),
            "revert": (1, lambda x: revert(Path(x[0]))), "finish": (1, lambda x: finish(Path(x[0])))}
    if not a or a[0] not in cmds or len(a) - 1 != cmds[a[0]][0]:
        print(__doc__, file=sys.stderr)
        return 2
    return cmds[a[0]][1](a[1:])


if __name__ == "__main__":
    sys.exit(main())
