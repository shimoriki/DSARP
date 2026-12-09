"""Add-on A3: one outcome scale per smell; A2: per-smell confirmation by Arcan and Designite.

Smell rows are T's `triage/smells_triaged.csv` rows with `members` decoded to a list.
T's verdict (`verify/verification.json`) is the baseline label; the final label needs our gates
(`judge`, a `scc_dissolve.measure` row) to accept the patch AND a detector to see the smell
present before and removed or reduced after.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dsarp.experiments.smell_trials import smell_outcome

ARCAN_KIND = {("cyclic_dependency", "package"): "package_cycle", ("cyclic_dependency", "class"): "class_cycle",
              ("unstable_dependency", "package"): "unstable_dependency",
              ("hub_like_dependency", "class"): "hub_like"}
DESIGNITE_NAME = {"cyclic_dependency": "Cyclic Dependency", "unstable_dependency": "Unstable Dependency",
                  "god_component": "God Component", "feature_concentration": "Feature Concentration",
                  "scattered_functionality": "Scattered Functionality", "dense_structure": "Dense Structure",
                  "ambiguous_interface": "Ambiguous Interface"}
SUCCESS = ("removed", "reduced")


def read_csv(path: Path) -> List[Dict[str, str]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def triaged(results: Path) -> List[Dict[str, Any]]:
    rows = read_csv(Path(results) / "triage" / "smells_triaged.csv")
    for r in rows:
        r["members"] = json.loads(r.get("members") or "[]")
    return rows


def verification(results: Path) -> Dict[str, Dict[str, Any]]:
    f = Path(results) / "verify" / "verification.json"
    if not f.is_file():
        return {}
    return {r["group_id"]: r for r in json.loads(f.read_text(encoding="utf-8"))}


def has_plan(rec: Optional[Dict[str, Any]]) -> bool:
    return bool(rec and rec.get("kept") and rec.get("patch_lines"))


def t_label(rec: Optional[Dict[str, Any]]) -> str:
    """Baseline: what T's own verify says, nothing else."""
    if not has_plan(rec):
        return "no_plan"
    return ("t_accepted:" if rec.get("accepted") else "t_rejected:") + str(rec.get("status"))


def final_label(smell: Dict[str, Any], rec: Optional[Dict[str, Any]], judge: Optional[Dict[str, Any]],
                detector: Optional[str]) -> str:
    if smell.get("decision") != "keep" or not smell.get("group_id"):
        return "not_applicable"
    if not has_plan(rec):
        return "no_plan"
    if judge is None:
        return "t_build_fail"
    stage = judge.get("stage")
    if stage == "build":
        return "build_fail"
    if stage in ("apply", "error", "no_plan"):
        return {"apply": "gate_fail:apply", "error": "error", "no_plan": "no_plan"}[stage]
    v = judge.get("verdict") or {}
    if not v.get("accepted"):
        return "invalid" if v.get("state") == "INVALID" else "gate_fail:%s" % v.get("failed_gate")
    return detector or "unconfirmed"


def _confirm(before: str, after: str) -> str:
    return "not_reproduced" if before != "unchanged" else after


def arcan_outcome(smell: Dict[str, Any], before, after) -> Optional[str]:
    """Arcan findings before/after (ArcanAdapter objects); None when Arcan cannot judge this smell."""
    kind = ARCAN_KIND.get((smell.get("type"), smell.get("level")))
    if kind is None or before is None or after is None:
        return None
    s = {"kind": kind, "members": smell["members"]}
    return _confirm(smell_outcome(s, before), smell_outcome(s, after))


def _designite_name(smell: Dict[str, Any]) -> Optional[str]:
    """Designite's smell name, or None when Designite cannot judge it: its rows are per package,
    so a class-level smell (class members) never matches and would read as not_reproduced."""
    return None if smell.get("level") == "class" else DESIGNITE_NAME.get(smell.get("type"))


def _designite_hits(name: str, packages: List[str], rows) -> int:
    return len({r["Package"] for r in rows if r.get("Smell") == name and r.get("Package") in packages})


def _designite_measure(desc: str) -> float:
    """Designite's own size for one smell row: the number its description ends with (God Component
    classes), else how many distinct items it lists after the last ':' (cycle members, feature sets)."""
    tail = (desc or "").rsplit(":", 1)[-1].strip()
    try:
        return float(tail)
    except ValueError:
        return float(len({p.strip() for p in tail.split(";") if p.strip()}))


def designite_severity(smell: Dict[str, Any], before, after) -> Optional[Tuple[float, float]]:
    """(before, after) of Designite's measure summed over the smell's packages; 0 after = not detected."""
    name = _designite_name(smell)
    if name is None or before is None or after is None:
        return None
    pkgs = set(smell["members"])
    total = lambda rows: sum(_designite_measure(r.get("Description", "")) for r in rows
                             if r.get("Smell") == name and r.get("Package") in pkgs)
    return total(before), total(after)


def designite_outcome(smell: Dict[str, Any], before, after) -> Optional[str]:
    """Designite ArchitectureSmells rows before/after; package-level: a (smell, package) row per member."""
    name = _designite_name(smell)
    if name is None or before is None or after is None:
        return None
    pkgs = list(smell["members"])
    b, a = _designite_hits(name, pkgs, before), _designite_hits(name, pkgs, after)
    if b == 0:
        return "not_reproduced"
    return "removed" if a == 0 else "reduced" if a < b else "unchanged"
