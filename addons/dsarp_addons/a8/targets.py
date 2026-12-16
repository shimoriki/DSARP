"""A8 targets: the smells to plan (unsolved ones, or every kept smell with --all), the dropped ones with their
reason, and the split into phase 1 (code the pipeline changed) and phase 2 (the rest)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from ..outcomes import SUCCESS, read_csv
from .base import _jsonl

CLASS_KEYS = ("class", "from_class", "to_class", "client", "provider", "owner")
PACKAGE_KEYS = ("from_package", "to_package", "interface_package")
PATCH_FILE = re.compile(r"^(?:\+\+\+ b|--- a)/(\S+\.java)\s*$", re.M)


def _pkg(cls: str) -> str:
    return cls.rsplit(".", 1)[0]


def _with_members(row: Dict[str, Any]) -> Dict[str, Any]:
    m = row.get("members")
    return {**row, "member_list": m if isinstance(m, list) else json.loads(m or "[]")}


def load_targets(results: Path, all_smells: bool) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """(targets, dropped). Targeted: kept smells not removed/reduced by T, A7 or A5. --all: every kept smell."""
    out = results / "addons" / "outcomes.csv"
    rows = read_csv(out) if out.exists() else read_csv(results / "triage" / "smells_triaged.csv")
    dropped = [{"smell_id": r["smell_id"], "type": r["type"], "reason": r.get("reason", "")}
               for r in rows if r.get("decision") != "keep"]
    kept = [_with_members(r) for r in rows if r.get("decision") == "keep"]
    if all_smells:
        return kept, dropped
    solved = {r["key"] for r in _jsonl(results / "addons" / "o_fallback.jsonl")
              if r.get("accepted") and r.get("final") in SUCCESS}
    return [r for r in kept if r.get("final_label") not in SUCCESS and r["smell_id"] not in solved], dropped


def applied_groups(results: Path) -> Dict[str, List[Dict[str, Any]]]:
    """The ops T applied, keyed by the groups of the combined patch.
    shortcut: one group per combined patch (operations.json has no group id); split by group when T records it."""
    c = results / "combined"
    if not (c / "combined.json").exists() or not (c / "operations.json").exists():
        return {}
    selected = json.loads((c / "combined.json").read_text(encoding="utf-8")).get("selected") or []
    if not selected:
        return {}
    return {"+".join(selected): json.loads((c / "operations.json").read_text(encoding="utf-8"))}


def touched(ops: List[Dict[str, Any]], patches: List[Path]) -> Tuple[Set[str], Set[str]]:
    """(classes, packages) named by the applied ops, plus the packages of every file the patches change."""
    classes = {o[k] for o in ops for k in CLASS_KEYS if o.get(k)}
    packages = {o[k] for o in ops for k in PACKAGE_KEYS if o.get(k)} | {_pkg(c) for c in classes}
    for p in patches:
        for path in PATCH_FILE.findall(p.read_text(encoding="utf-8", errors="replace")):
            m = re.search(r"/java/(.+)/[^/]+\.java$", "/" + path)
            if m:
                packages.add(m.group(1).replace("/", "."))
    return classes, packages


def _member_packages(t: Dict[str, Any]) -> Set[str]:
    return set(t["member_list"]) if t["level"] == "package" else {_pkg(m) for m in t["member_list"]}


def split_phases(targets: List[Dict[str, Any]], groups: Dict[str, List[Dict[str, Any]]], patches: List[Path]
                 ) -> Tuple[Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """Phase 1: targets whose members or member packages an applied group touched (first group wins)."""
    hit = {g: touched(ops, patches) for g, ops in groups.items()}
    phase1: Dict[str, List[Dict[str, Any]]] = {}
    phase2 = []
    for t in targets:
        for g, (classes, packages) in hit.items():
            if set(t["member_list"]) & classes or _member_packages(t) & packages:
                phase1.setdefault(g, []).append(t)
                break
        else:
            phase2.append(t)
    return phase1, phase2
