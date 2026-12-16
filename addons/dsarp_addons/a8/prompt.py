"""A8 planning prompt: the system prompt (technique catalogue, safety rules, step schema), the batch context the
model sees, and rendering within the prompt budget."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..outcomes import read_csv, verification
from .base import _jsonl

MAX_PROMPT_CHARS = 120000
MODEL = "nvidia/nemotron-3-ultra-550b-a55b"

GOAL = {
    "cyclic_dependency": "the members must no longer form a dependency cycle",
    "unstable_dependency": "the first package must stop depending on packages less stable than itself "
                           "(instability I = Ce / (Ca + Ce))",
    "hub_like_dependency": "the hub must lose enough incoming or outgoing dependencies to stop being a hub",
    "god_component": "the package is too large: split it into cohesive parts or move classes to the related "
                     "packages they belong with",
    "feature_concentration": "the package holds several unrelated concerns: separate them",
    "scattered_functionality": "one concern is spread over several packages: gather its classes in one of them",
    "dense_structure": "the packages depend on each other too densely: remove dependencies between them",
}

SYSTEM = """You plan refactorings that remove architecture smells from a Java code base. You get one BATCH of
related smells around one center (a package cycle, a class cycle, or a hub) and the code around it: packages in
rings around the center, their classes with facts, the class dependencies ("a.B -> c.D" means a.B depends on c.D;
cycle_edges close a cycle of the center), unused imports, and what earlier planners tried and why it failed.
Make ONE plan for the whole batch: prefer steps that help several smells; never let steps conflict.

TECHNIQUES. Each step is kind "tool" (an automated operation exists) or kind "manual" (a developer, or an AI
coder, writes it later from your description). Use every technique that fits, not only the tool ones.
- cyclic_dependency (package or class): move a class or member to the side it belongs with (tool); remove an
  unused import (tool); extract an interface owned by the consumer so the dependency is inverted (tool); a
  callback, listener or event to reverse an edge (manual); merge two packages that are one concern (manual);
  extract the shared part into a new lower-level package (manual); inject a dependency instead of calling `new`
  (manual). Cut EVERY cycle_edge of a cycle you target, or the cycle survives.
- unstable_dependency: an interface in the stable package that the unstable class implements (tool when
  extract_interface fits, else manual); move the unstable class to its dependants (tool).
- hub_like_dependency: extract class (manual); split an interface by client (manual); a facade (manual); move
  members out (tool).
- god_component and feature_concentration: split the package by cohesive class groups (tool moves; manual when a
  new package is needed).
- scattered_functionality: gather the classes into one package (tool moves).
- dense_structure: layer the packages; remove dependencies with inversions or facades.

TOOL OPERATIONS (the "op" of a tool step, these keys exactly):
  {"op": "move_class", "class": FQN, "from_package": P, "to_package": P}
  {"op": "move_member", "members": [MEMBER, ...], "from_class": FQN, "to_class": FQN}
  {"op": "extract_interface", "client": FQN, "provider": FQN, "methods": [MEMBER, ...], "interface_package": P}
  {"op": "remove_unused_import", "class": FQN, "import": FQN}
  {"op": "delete_member", "member": MEMBER, "owner": FQN}   (only for a member nothing calls)
  MEMBER is "pkg.Class#name(paramTypes)".

SAFETY RULES.
- Never move or rename a class marked serializable (Serializable) or reflective (loaded by name).
- Public API (api: true) that moves or changes keeps a deprecated delegate at the old name, written in the same
  step: list the delegate in "creates" (new type) or in "files" (existing file).
- Do not change test logic. Test files may only get mechanical updates (an import or reference renamed for an
  element the step moves or renames); list those files in "test_files".
- Use only classes, files and dependencies from the input. A new type must be listed in "creates".
- Stay inside the classes and files of the input. Smallest change that works; one concern per step.
- If the input has applied_ops (changes the pipeline already made): build on them and never revert them; say why
  the smell survived them and finish the job.

STEP SCHEMA (every field on every step):
  {"id": "s1", "kind": "tool"|"manual", "technique": "...", "smells": [smell ids],
   "op": {...} (tool steps only), "description": "what to do, precisely" (manual steps; optional for tool),
   "files": [existing production files edited, as given in classes.*.file],
   "test_files": [test files edited mechanically: paths, or test class names when the path is not given],
   "creates": [new type FQNs], "removes_edges": ["a.B -> c.D", ...], "after": [step ids this one needs],
   "evidence": ["a.B -> c.D", ...] (dependencies from the input that justify the step), "rationale": "one sentence"}
Order the steps for execution; independent steps first.

ANSWER with one JSON object and nothing else:
{"plans": [{"steps": [ ... ], "not_addressed": [{"smell": "id", "why": "..."}]}]}
Give at most 2 alternative plans, best first. If nothing can be done, answer {"plans": []}."""


def history(results: Path) -> Dict[str, Dict[str, Any]]:
    """What T and A5 already tried per smell: T's label and reason, the failing gate, T's dropped ops, A5's reason."""
    out_csv = results / "addons" / "outcomes.csv"
    rows = read_csv(out_csv) if out_csv.exists() else []
    ver = verification(results)
    a5 = {r["key"]: r for r in _jsonl(results / "addons" / "o_fallback.jsonl")}
    return {r["smell_id"]: {"t_label": r.get("t_label", ""), "t_why": r.get("t_why", ""),
                            "failed_gate": r.get("failed_gate", ""),
                            "t_dropped_ops": (ver.get(r.get("group_id", "")) or {}).get("dropped_operations", []),
                            "a5_why": (a5.get(r["smell_id"]) or {}).get("why", "")} for r in rows}


def _edge(a: str, b: str) -> str:
    return "%s -> %s" % (a, b)


def context(batch: Dict[str, Any], facts: Dict[str, Any], hist: Dict[str, Dict[str, Any]],
            tree: Optional[Path] = None) -> Dict[str, Any]:
    scope = batch["scope"]
    ring = {p: "core" for p in scope["core"]}
    ring.update({p: "ring1" for p in scope["ring1"]})
    ring.update({p: "ring2" for p in scope["ring2"]})
    classes = {}
    for c in scope["files"]:
        f = facts["classes"][c]
        classes[c] = {k: f[k] for k in ("package", "file", "public", "abstract", "serializable", "reflective", "api",
                                        "lines")}
        classes[c]["ring"] = ring.get(f["package"], "scattered")
    core = [c for c in classes if classes[c]["ring"] == "core"]
    cycle = [(a, b) for a, b, closes in scope["edges"] if closes]
    members: Dict[str, List[str]] = {}
    if tree is not None:
        for a, b in cycle:
            src = Path(tree) / facts["classes"][a]["file"]
            text = src.read_text(encoding="utf-8", errors="replace") if src.exists() else ""
            used = [m for m in facts["classes"][b].get("methods", []) if re.search(r"\b%s\s*\(" % re.escape(m), text)]
            if used:                                    # shortcut: text match, overloads not told apart
                members[_edge(a, b)] = used
    ctx = {
        "batch": batch["batch"], "phase": batch["phase"],
        "center": {k: batch["center"][k] for k in ("kind", "packages", "classes")},
        "smells": [{"smell_id": t["smell_id"], "tool": t.get("tool", ""), "type": t["type"], "level": t["level"],
                    "severity": t.get("severity", ""), "members": t["member_list"],
                    "goal": GOAL.get(t["type"], "remove the smell"), "history": hist.get(t["smell_id"], {})}
                   for t in batch["smells"]],
        "scope": {k: scope[k] for k in ("core", "ring1", "ring2", "scattered")},
        "classes": classes,
        "cycle_edges": [_edge(a, b) for a, b in cycle],
        "other_edges": [_edge(a, b) for a, b, closes in scope["edges"] if not closes],
        "unused_imports": {c: facts["classes"][c]["unused_imports"] for c in sorted(core)
                           if facts["classes"][c].get("unused_imports")},
        "edge_members": members,
        "limitations": list(scope["trimmed"]),
    }
    if batch.get("applied_ops"):
        ctx["applied_ops"] = batch["applied_ops"]
    return ctx


HEADER = "Plan refactorings for this batch.\nInput:\n"


def render(ctx: Dict[str, Any]) -> Tuple[str, List[str]]:
    """The prompt text; over MAX_PROMPT_CHARS, the least central context is dropped first and each drop recorded.
    The text can still be over budget when even the cycle edges do not fit: the caller must check."""
    ctx = copy.deepcopy(ctx)
    trims: List[str] = []

    def text() -> str:
        return HEADER + json.dumps(ctx, indent=1, sort_keys=True)

    def ring_classes(r: str) -> List[str]:
        return sorted(c for c, f in ctx["classes"].items() if f["ring"] == r)

    def on_cycle() -> set:
        return {x.strip() for e in ctx["cycle_edges"] for x in e.split("->")}

    def core_off_cycle() -> List[str]:
        keep = on_cycle()
        return [c for c in ring_classes("core") if c not in keep]

    def long_member_lists() -> List[int]:
        # a cut list is 10 members + "... N more" (11 entries): never cut it again, or the loop never ends
        return [i for i, s in enumerate(ctx["smells"])
                if len(s["members"]) > 10 and not str(s["members"][-1]).startswith("... ")]

    def cut_members(i: int) -> None:
        s = ctx["smells"][i]
        s["members"] = s["members"][:10] + ["... %d more" % (len(s["members"]) - 10)]

    steps = [("non-cycle class edges", lambda: ctx["other_edges"], ctx["other_edges"].remove),
             ("ring-2 class records", lambda: ring_classes("ring2"), ctx["classes"].pop),
             ("scattered class records", lambda: ring_classes("scattered"), ctx["classes"].pop),
             ("ring-1 class records", lambda: ring_classes("ring1"), ctx["classes"].pop),
             ("edge member lists", lambda: sorted(ctx["edge_members"]), ctx["edge_members"].pop),
             ("unused-import lists", lambda: sorted(ctx["unused_imports"]), ctx["unused_imports"].pop),
             ("core class records not on a cycle edge", core_off_cycle, ctx["classes"].pop),
             ("smell member lists cut to 10", long_member_lists, cut_members),
             ("applied operations", lambda: ctx.get("applied_ops", []), ctx.get("applied_ops", []).remove),
             ("cycle edges", lambda: ctx["cycle_edges"], ctx["cycle_edges"].remove),
             ("core class records on a cycle edge", lambda: ring_classes("core"), ctx["classes"].pop)]
    t = text()
    for what, items, drop in steps:
        n = 0
        while len(t) > MAX_PROMPT_CHARS and items():
            cur = list(items())
            for x in cur[len(cur) - max(1, len(cur) // 2):]:        # drop the last half (least ranked)
                drop(x)
                n += 1
            t = text()
        if n:
            trims.append("prompt budget: dropped %d %s" % (n, what))
    return t, trims
