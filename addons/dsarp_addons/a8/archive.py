"""A8 archive: each model answer gets its own folder (prompt, raw answer, validated plan, plan.md) under its batch;
nothing is overwritten except the `latest.txt` pointer. `archive.jsonl` logs every new plan, `index.md` orders the
batches for execution."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .prompt import MODEL

STATUSES = ("valid", "out_of_scope", "invalid")


def _root_of(scope: Dict[str, Any]) -> str:
    """The source root of the scope's classes ('src/main/java/'), from any class file."""
    for cls, f in sorted(scope["files"].items()):
        tail = cls.replace(".", "/") + ".java"
        if f.endswith(tail):
            return f[: -len(tail)]
    return "src/main/java/"


def _src_root(cls: str, f: Optional[str], default: str) -> str:
    tail = cls.replace(".", "/") + ".java"
    return f[: -len(tail)] if f and f.endswith(tail) else default


def scope_contract(batch: Dict[str, Any], plan: Optional[Dict[str, Any]], facts_files: Dict[str, str],
                   users: Optional[Dict[str, List[str]]] = None) -> Dict[str, Any]:
    """Files the valid steps may edit, test files they may update mechanically, new files they may create, and
    the files using a moved class, which may change their imports only (`mechanical`)."""
    files, tests, new, mech = set(), set(), set(), set()
    root = _root_of(batch["scope"])
    for s in (plan or {}).get("steps", []):
        if s["status"] != "valid":
            continue
        files.update(s.get("files") or [])
        tests.update(s.get("test_files") or [])
        op = s.get("op") or {}
        for k in ("class", "from_class", "to_class", "client", "provider", "owner"):
            if op.get(k) in facts_files:
                files.add(facts_files[op[k]])
        if op.get("op") == "move_class":                      # a moved class stays in its own module
            own = _src_root(op["class"], facts_files.get(op["class"]), root)
            new.add(own + op["to_package"].replace(".", "/") + "/" + op["class"].rsplit(".", 1)[1] + ".java")
            mech.update((users or {}).get(op["class"], []))
        if op.get("op") == "extract_interface":                # next to the provider it is extracted from
            own = _src_root(op["provider"], facts_files.get(op["provider"]), root)
            new.add(own + op["interface_package"].replace(".", "/") + "/*.java")
        for c in s.get("creates") or []:
            new.add(root + c.replace(".", "/") + ".java")
    return {"files": sorted(files), "test_files": sorted(tests), "new_files": sorted(new),
            "mechanical": sorted(mech - files - tests)}


def _steps_md(plan: Dict[str, Any]) -> List[str]:
    out = []
    for s in plan["steps"]:
        if s["status"] != "valid":
            continue
        out.append("### %s — %s (%s)" % (s["id"], s.get("technique", ""), s.get("kind")))
        if s.get("op"):
            out.append("- Operation: `%s`" % json.dumps(s["op"], sort_keys=True))
        if s.get("description"):
            out.append("- Do: %s" % s["description"])
        for k, label in (("files", "Edit"), ("test_files", "Mechanical test updates"), ("creates", "Create"),
                         ("removes_edges", "Removes"), ("after", "After"), ("evidence", "Evidence"),
                         ("smells", "Smells")):
            if s.get(k):
                out.append("- %s: %s" % (label, ", ".join("`%s`" % x for x in s[k])))
        if s.get("rationale"):
            out.append("- Why: %s" % s["rationale"])
        if s.get("reasons"):
            out.append("- Note: %s" % "; ".join(s["reasons"]))
        out.append("")
    return out


def render_plan_md(batch: Dict[str, Any], plan: Optional[Dict[str, Any]], alts: List[Dict[str, Any]], why: str,
                   base: Dict[str, Any], contract: Dict[str, Any], limitations: List[str]) -> str:
    c = batch["center"]
    lines = ["# Plan %s (phase %d)" % (batch["batch"], batch["phase"]), "",
             "Center: %s %s. Smells: %s." % (c["kind"], ", ".join(c["packages"] + c["classes"]),
                                             ", ".join("%s (%s)" % (t["smell_id"], t["type"]) for t in batch["smells"])),
             "Status: draft (not executed, not verified).", "",
             "## Base state", "",
             "- Tree: `%s`" % base.get("tree", ""),
             "- Applied patches: %s" % (", ".join("`%s`" % p for p in base.get("patches", [])) or "none"), ""]
    if batch.get("applied_ops"):
        lines += ["- Pipeline changes this plan builds on (never revert them):"]
        lines += ["  - `%s`" % json.dumps(o, sort_keys=True) for o in batch["applied_ops"]]
        lines.append("")
    lines += ["## Scope contract", "",
              "- May edit: %s" % (", ".join("`%s`" % f for f in contract["files"]) or "nothing"),
              "- May update mechanically (imports, renamed references only): %s"
              % (", ".join("`%s`" % f for f in contract["test_files"] + contract.get("mechanical", []))
                 or "nothing"),
              "- May create: %s" % (", ".join("`%s`" % f for f in contract["new_files"]) or "nothing"),
              "- Everything else is forbidden: other files, other `src/test` files, Serializable and reflectively "
              "loaded classes. Public API that moves keeps a deprecated delegate at the old name.", "",
              "## Steps", ""]
    if plan is None:
        lines += ["No plan: %s" % (why or "no reason given"), ""]
    else:
        lines += _steps_md(plan)
    lines += ["## Per-step check", "",
              "After each step run `mvn -q -o test-compile` (main and test code must compile). If it fails, revert "
              "that step and stop the batch.", "",
              "## Acceptance", ""]
    if plan:
        lines += ["- %s: predicted %s" % (k, v) for k, v in sorted(plan["prediction"].items())]
        gone = sorted({e for s in plan["steps"] if s["status"] == "valid" for e in s.get("removes_edges") or []})
        if gone:
            lines.append("- Must be absent afterwards: %s" % ", ".join("`%s`" % e for e in gone))
        if plan.get("predicted_new_cycle"):
            lines.append("- Warning: the simulation predicts a new package cycle.")
    lines += ["- Judge: `py scripts/a8_exec.py finish <workspace>` (scope check, every gate, Arcan, Designite).", "",
              "## Not addressed and invalid", ""]
    for p in ([plan] if plan else []) + list(alts):
        for s in p["steps"]:
            if s["status"] != "valid":
                lines.append("- step %s (%s): %s" % (s["id"], s["status"], "; ".join(s["reasons"])))
        for n in p.get("not_addressed") or []:
            lines.append("- smell %s not addressed: %s" % (n.get("smell"), n.get("why")))
        for u in p.get("unsupported_claims") or []:
            lines.append("- unsupported claim: %s" % u)
    lines += ["", "## Limitations", ""] + ["- %s" % x for x in limitations] + [""]
    return "\n".join(lines)


def _write_new(path: Path, text: str) -> None:
    if not path.exists():
        path.write_text(text, encoding="utf-8")


def save(plans_dir: Path, batch: Dict[str, Any], prompt: str, answer: str, prompt_sha: str,
         chosen: Optional[Dict[str, Any]], alts: List[Dict[str, Any]], why: str, base: Dict[str, Any],
         limitations: List[str] = (), facts_files: Optional[Dict[str, str]] = None,
         users: Optional[Dict[str, List[str]]] = None) -> Path:
    """The folder of this prompt, answer and validated plan; an existing folder (all three the same) is left as it is,
    so a cached answer re-validated by a changed validator gets a new folder next to the old one."""
    bdir = plans_dir / batch["batch"]
    answer_sha = hashlib.sha256((answer or "").encode("utf-8")).hexdigest()[:8]
    files = facts_files if facts_files is not None else batch["scope"]["files"]
    contract = scope_contract(batch, chosen, files, users)
    lim = list(batch["scope"]["trimmed"]) + list(limitations) + list(base.get("notes", []))
    others = [a for a in alts if a is not chosen]                  # before chosen is copied below
    if chosen is not None:
        chosen = {**chosen, "limitations": lim}
    plan_json = json.dumps({
        "batch": batch["batch"], "phase": batch["phase"], "group": batch.get("group"), "center": batch["center"],
        "smells": [{k: t.get(k) for k in ("smell_id", "tool", "type", "level", "member_list")} for t in batch["smells"]],
        "applied_ops": batch.get("applied_ops") or [], "base": base,
        "scope": {k: batch["scope"][k] for k in ("core", "ring1", "ring2", "scattered", "files")},
        "scope_contract": contract, "plan": chosen, "alternatives": others,
        "why": why, "limitations": lim, "verification_status": "draft"}, indent=1, default=list)
    sha = answer_sha
    if (bdir / sha).exists() and ((bdir / sha / "plan.json").read_text(encoding="utf-8") != plan_json
                                  or (bdir / sha / "prompt.txt").read_text(encoding="utf-8") != prompt):
        sha = answer_sha + "-" + hashlib.sha256((prompt + plan_json).encode("utf-8")).hexdigest()[:6]
    folder = bdir / sha
    new = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True)
    _write_new(folder / "prompt.txt", prompt)
    _write_new(folder / "answer.json", json.dumps({"model": MODEL, "prompt_sha256": prompt_sha, "answer": answer},
                                                  indent=1))
    _write_new(folder / "plan.json", plan_json)
    _write_new(folder / "plan.md", render_plan_md(batch, chosen, others, why, base, contract, lim))
    (bdir / "latest.txt").write_text(sha, encoding="utf-8")
    if new:
        counts = {k: 0 for k in STATUSES}
        for s in (chosen or {}).get("steps", []):
            counts[s["status"]] += 1
        with (plans_dir / "archive.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "batch": batch["batch"],
                                "phase": batch["phase"], "answer_sha": answer_sha, "folder": sha,
                                "smells": [t["smell_id"] for t in batch["smells"]], "steps_by_status": counts,
                                "path": str(folder)}) + "\n")
    return folder


def write_index(plans_dir: Path, batches: List[Dict[str, Any]], results: Dict[str, Dict[str, Any]],
                dropped: List[Dict[str, Any]]) -> None:
    """Execution order: phase 1 first, then phase 2 by center size; overlapping scopes named."""
    size = lambda b: len(b["center"]["packages"]) + len(b["center"]["classes"])
    order = sorted(batches, key=lambda b: (b["phase"], -size(b) if b["phase"] == 2 else 0))
    reach = {b["batch"]: set(b["scope"]["core"]) | set(b["scope"]["ring1"]) for b in order}
    lines = ["# A8 plans", "", "Execute in this order. Each plan is a draft until executed and judged.", ""]
    for i, b in enumerate(order, 1):
        r = results.get(b["batch"], {})
        shares = [o["batch"] for o in order if o is not b and reach[o["batch"]] & reach[b["batch"]]]
        lines.append("%d. `%s` phase %d, %s %s: %s — %s%s%s" % (
            i, b["batch"], b["phase"], b["center"]["kind"], ", ".join(b["center"]["packages"]),
            ", ".join(t["smell_id"] for t in b["smells"]), r.get("status", "?"),
            (" (%s)" % r["why"]) if r.get("why") else "",
            ("; shares scope with %s" % ", ".join(shares)) if shares else ""))
        if r.get("folder"):
            lines.append("   plan: `%s`" % (Path(r["folder"]) / "plan.md"))
    if dropped:
        lines += ["", "## Not planned (dropped by triage)", ""]
        lines += ["- %s (%s): %s" % (d["smell_id"], d["type"], d.get("reason", "")) for d in dropped]
    (plans_dir / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
