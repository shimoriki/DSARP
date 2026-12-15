"""Add-on A8: a language model plans the smells the pipeline left unsolved; the gates decide.

    set NVIDIA_API_KEY=...
    py -m dsarp_addons.llm_planner <run root>

Runs after `dsarp_addons.judge` (A0-A3) and `fallbacks oplanner` (A5) and reuses their cached baseline. Targets:
every smell triage kept that neither T (+A7) nor A5 removed or reduced. For each one the model (NVIDIA Nemotron
through the OpenAI-compatible API) sees the smell, its packages and the related packages (the ones its classes
depend on or are used by), and the class dependencies between them, and proposes up to three plans built from the
two operations the gates can apply: move a class into a related package, or invert a dependency behind an
interface the consumer package owns.

Nothing the model says is trusted:
  * each operation is checked against the compiled class graph and the source (class exists, target package is
    related, same source root, the dependency exists, the interface can be placed); the rest is recorded as
    `unsupported_claims`, and cited dependencies that do not exist are too;
  * each plan is simulated on the package graph: a plan that creates a new package cycle, or (package cycles)
    leaves the cycle as large, is dropped; the first surviving plan is taken;
  * Spoon checks legality, then the plan goes through every gate (`measure`, with facades), and Arcan/Designite
    say whether the smell went, as for A5.

The model's answers are cached per smell (keyed by the prompt), so a rerun costs no tokens.
Output: results/addons/llm_fallback.jsonl, and results/addons/llm/<smell>/ (prompt, answer, gate work).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from dsarp.experiments.large_cycle import participation
from dsarp.refactoring.scc_planner import _pkg, components, package_edges

from .outcomes import ARCAN_KIND, SUCCESS, read_csv

BASE_URL = "https://integrate.api.nvidia.com/v1"
MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
MAX_OPS = 8           # per plan, as the O planners
MAX_EDGES = 150       # class dependencies shown to the model
RELATED = 6           # neighbour packages offered as targets, by number of class dependencies with the smell
MAX_CLASSES = 40      # classes listed per package

SYSTEM = """You plan refactorings that remove one architecture smell from a Java code base.
You may use only two operations:
  ["move", "<fully qualified class>", "<target package>"]: move a top-level class into another package of the input.
  ["invert", "<consumer package>", "<fully qualified class>"]: the classes of the consumer package stop depending
    on the class directly; they use an interface, owned by the consumer package, that the class implements.
Rules:
- Use only the classes, packages and dependencies listed in the input. Never invent a name.
- At most 8 operations per plan; fewer is better.
- Do not create a new cycle between packages.
- Move a class only to a package it already depends on or is used by.
- For every operation, cite the class dependencies ("a.B -> c.D", exactly as in the input) that justify it.
Answer with one JSON object and nothing else:
{"plans": [{"operations": [["move", "a.B", "c"]], "evidence": ["a.B -> c.D"], "rationale": "one sentence"}]}
Give up to 3 alternative plans, best first. If no plan is possible, answer {"plans": []}."""

GOAL = {
    "cyclic_dependency": "the members must no longer form a dependency cycle",
    "unstable_dependency": "the first package must stop depending on packages less stable than itself "
                           "(instability I = Ce / (Ca + Ce))",
    "hub_like_dependency": "the class must lose enough incoming or outgoing dependencies to stop being a hub",
    "god_component": "the package is too large: move classes out to the related packages they belong with",
    "feature_concentration": "the package holds several unrelated concerns: move the classes of one concern to "
                             "the related package where that concern lives",
    "scattered_functionality": "one concern is spread over several packages: gather its classes in one of them",
    "dense_structure": "the packages depend on each other too densely: remove dependencies between them",
}


def nemotron(prompt: str, system: str = SYSTEM) -> str:
    """The model's answer, streamed as in NVIDIA's example; the reasoning stream is not part of it."""
    key = os.environ.get("NVIDIA_API_KEY")
    if not key:
        raise RuntimeError("NVIDIA_API_KEY is not set")
    from openai import OpenAI
    client = OpenAI(base_url=BASE_URL, api_key=key)
    stream = client.chat.completions.create(
        model=MODEL, messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        temperature=1, top_p=0.95, max_tokens=16384,
        extra_body={"chat_template_kwargs": {"enable_thinking": True}}, stream=True)
    answer = []
    for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content is not None:
            answer.append(chunk.choices[0].delta.content)
    return "".join(answer)


def _jsonl(path: Path) -> Dict[str, Dict[str, Any]]:
    if not path.exists():
        return {}
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {r["key"]: r for r in rows}


def targets(out: Path) -> List[Dict[str, str]]:
    """Smells triage kept that no earlier stage removed or reduced (A3 label, A5 result)."""
    solved = {k for k, r in _jsonl(out / "o_fallback.jsonl").items()
              if r.get("accepted") and r.get("final") in SUCCESS}
    return [s for s in read_csv(out / "outcomes.csv")
            if s.get("decision") == "keep" and s["final_label"] not in SUCCESS and s["smell_id"] not in solved]


def member_packages(smell: Dict[str, Any]) -> Set[str]:
    members = smell["members"]
    return set(members) if smell["level"] == "package" else {_pkg(m) for m in members}


def _edge(a: str, b: str) -> str:
    return "%s -> %s" % (a, b)


def context(smell: Dict[str, Any], edges: Set[Tuple[str, str]], classes_in: Callable[[str], List[str]]) -> Dict[str, Any]:
    """What the model sees: the smell, its packages plus the most connected neighbours, and the class
    dependencies between those packages (the smell's own first)."""
    own = member_packages(smell)
    weight: Counter = Counter()
    for a, b in edges:
        pa, pb = _pkg(a), _pkg(b)
        if pa != pb and (pa in own) != (pb in own):
            weight[pb if pa in own else pa] += 1
    related = sorted(own) + [p for p, _ in weight.most_common(RELATED) if p not in own]
    rel = set(related)
    cross = [(a, b) for a, b in edges if _pkg(a) != _pkg(b) and _pkg(a) in rel and _pkg(b) in rel]
    cross.sort(key=lambda e: (-((_pkg(e[0]) in own) + (_pkg(e[1]) in own)), e))
    return {"smell": {k: smell[k] for k in ("smell_id", "tool", "type", "level", "severity", "members")},
            "goal": GOAL.get(smell["type"], "the smell must no longer be reported"),
            "packages": {p: sorted(classes_in(p))[:MAX_CLASSES] for p in related},
            "class_dependencies": [_edge(a, b) for a, b in cross[:MAX_EDGES]],
            "dependencies_not_shown": max(0, len(cross) - MAX_EDGES)}


def prompt(ctx: Dict[str, Any]) -> str:
    return ("Plan refactorings for this smell. Goal: %s.\nInput:\n%s"
            % (ctx["goal"], json.dumps({k: v for k, v in ctx.items() if k != "goal"}, indent=1)))


def ask_cached(text: str, ask: Callable[[str], str], cache: Path) -> str:
    """The model's answer for this exact prompt, from the cache when it was asked before."""
    key = hashlib.sha256((MODEL + "\n" + SYSTEM + "\n" + text).encode("utf-8")).hexdigest()
    if cache.exists():
        hit = json.loads(cache.read_text(encoding="utf-8"))
        if hit.get("sha256") == key:
            return hit["answer"]
    t0 = time.time()
    answer = ask(text)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"sha256": key, "model": MODEL, "secs": round(time.time() - t0), "prompt": text,
                                 "answer": answer}, indent=1), encoding="utf-8")
    return answer


def parse(answer: str) -> List[Dict[str, Any]]:
    """The plans in the model's answer; nothing when it is not the JSON asked for."""
    m = re.search(r"\{.*\}", answer or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        return []
    plans = data.get("plans") if isinstance(data, dict) else None
    return [p for p in plans if isinstance(p, dict)] if isinstance(plans, list) else []


def validate(raw: Dict[str, Any], edges: Set[Tuple[str, str]], related: Set[str],
             accept: Callable[[str, str], bool], blocked, refused: Set[str] = frozenset()
             ) -> Tuple[Dict[str, list], List[str]]:
    """The operations of one proposed plan that the code allows, and why each other one was refused."""
    classes = {c for e in edges for c in e}
    moves: Dict[str, str] = {}
    inversions: List[List[str]] = []
    bad: List[str] = []
    for op in (raw.get("operations") or [])[:MAX_OPS]:
        if not (isinstance(op, list) and len(op) == 3 and all(isinstance(x, str) for x in op)):
            bad.append("malformed operation: %r" % (op,))
            continue
        kind, a, b = op
        if kind == "move":
            why = ("unknown class" if a not in classes else
                   "target package not related to the smell" if b not in related else
                   "class is already in that package" if b == _pkg(a) else
                   "class moved twice" if a in moves else
                   "refused by Spoon" if a in refused else
                   "move not allowed here (other source root, hidden constructor or private package)"
                   if not accept(a, b) else "")
            if not why:
                moves[a] = b
        elif kind == "invert":
            reason = blocked(a, b, moves) if b in classes else None
            why = ("unknown class" if b not in classes else
                   "consumer package not related to the smell" if a not in related else
                   "class is in the consumer package" if a == _pkg(b) else
                   "the package does not depend on that class" if not any(
                       _pkg(x) == a and y == b for x, y in edges) else
                   "interface cannot be placed: %s" % reason if reason else "")
            if not why:
                inversions.append([a, b])
        else:
            why = "unknown operation"
        if why:
            bad.append("%s: %s" % (" ".join(op), why))
    return {"moves": [[c, p] for c, p in moves.items()], "inversions": inversions}, bad


def predict(edges: Set[Tuple[str, str]], ops: Dict[str, list], target: Set[str]) -> Tuple[int, int, List[List[str]]]:
    """Target packages in a cycle before and after the plan, and package cycles the plan would create."""
    before = components(package_edges(edges, {}))
    after = components(package_edges(edges, dict(map(tuple, ops["moves"])), [tuple(i) for i in ops["inversions"]]))
    novel = [sorted(c) for c in after if not any(c <= b for b in before)]
    return participation(target, before), participation(target, after), novel


def choose(cands: List[Dict[str, Any]], smell: Dict[str, Any], edges: Set[Tuple[str, str]], related: Set[str],
           accept, blocked, refused: Set[str] = frozenset()) -> Tuple[Optional[Dict[str, Any]], str, List[Dict[str, Any]]]:
    """The first proposed plan that survives validation and simulation, in the plan format of `measure`."""
    target = member_packages(smell)
    cycle = smell["type"] == "cyclic_dependency" and smell["level"] == "package"
    size = len(target) if cycle else len(target) + 1      # as the O planners: shrink clause for package cycles only
    shown = {_edge(a, b) for a, b in edges}
    log: List[Dict[str, Any]] = []
    for i, raw in enumerate(cands):
        ops, bad = validate(raw, edges, related, accept, blocked, refused)
        cited = [e for e in raw.get("evidence") or [] if isinstance(e, str)]
        rec: Dict[str, Any] = {"index": i, "ops": ops, "rationale": str(raw.get("rationale", ""))[:300],
                               "evidence_used": [e for e in cited if e in shown],
                               "unsupported_claims": bad + ["dependency not in the code: %s" % e
                                                            for e in cited if e not in shown]}
        if not (ops["moves"] or ops["inversions"]):
            rec["rejected"] = "no valid operation"
        else:
            before, left, novel = predict(edges, ops, target)
            rec.update(predicted_before=before, predicted_left=left, novel_cycles=novel)
            if novel:
                rec["rejected"] = "predicted to create a new package cycle"
            elif cycle and left >= before:
                rec["rejected"] = "predicted not to shrink the cycle"
        log.append(rec)
        if "rejected" not in rec:
            return ({"component": sorted(target), "size": size, **ops, "extractions": [],
                     "predicted_left": rec["predicted_left"], "planner": "llm"}, "", log)
    return None, "no proposed plan survived validation" if cands else "the model proposed no plan", log


def trial(tree: Path, s: Dict[str, str], base: Dict[str, Any], tests, work: Path,
          ask: Callable[[str], str]) -> Dict[str, Any]:
    """Ask, validate, check legality with Spoon, then every gate; Arcan's verdict where it knows the smell."""
    from dsarp.experiments.mixed_plan import dry_run
    from dsarp.experiments.scc_dissolve import PLAN_ATTEMPTS, facade_first, measure, move_accept
    from dsarp.experiments.smell_trials import smell_outcome
    from dsarp.refactoring.inversion_facts import InversionFacts
    from dsarp.refactoring.scc_planner import top_level_edges
    from dsarp.refactoring.strategies import SourceFacts
    from dsarp.tools.arcan import ArcanAdapter
    t0 = time.time()
    smell = {**s, "members": json.loads(s["members"])}
    row: Dict[str, Any] = {"key": s["smell_id"], "planner": "LLM", "model": MODEL, "type": s["type"],
                           "level": s["level"], "members": smell["members"]}
    facts = SourceFacts(tree)
    edges = top_level_edges(tuple(e) for e in base["edges"])
    ctx = context(smell, edges, facts.classes_in)
    cands = parse(ask_cached(prompt(ctx), ask, work / "answer.json"))     # a failing model call stops the run
    try:
        inv_facts = InversionFacts(base.get("snapshot") or {}, facts)
        refused: Set[str] = set()

        def blocked(consumer, impl, moved):
            return "refused by Spoon" if impl in refused else inv_facts.blocked(consumer, impl, moved)
        plan, why, log, spoon = None, "", [], []
        for _ in range(PLAN_ATTEMPTS):
            plan, why, log = choose(cands, smell, edges, set(ctx["packages"]), move_accept(facts, refused), blocked,
                                    refused)
            if not plan:
                break
            verdict = dry_run(tree, plan, work / "legality")
            shutil.rmtree(work / "legality", ignore_errors=True)
            if verdict.get("ok") or not verdict.get("refused"):
                break
            refused.add(verdict["refused"])
            spoon.append({"type": verdict["refused"], "why": verdict.get("why")})
            plan, why = None, "Spoon refused: %s" % verdict["refused"]
        row.update(proposed=len(cands), candidates=log, spoon_refused=spoon,
                   evidence_used=sorted({e for r in log for e in r["evidence_used"]}),
                   unsupported_claims=[c for r in log for c in r["unsupported_claims"]])
        if not plan:
            row.update(stage="no_plan", why=why, accepted=False)
        else:
            r = facade_first(lambda p, f: measure(tree, p, base, work, tests, "text", f), plan)
            v = r.get("verdict") or {}
            kind = ARCAN_KIND.get((s["type"], s["level"]))
            adir = work / "work" / "arcan_after" / "arcan"
            after = ArcanAdapter().import_findings(adir) if r.get("stage") == "judged" and adir.is_dir() else None
            row.update(ops={"moves": plan["moves"], "inversions": plan["inversions"]},
                       predicted_left=plan["predicted_left"], stage=r.get("stage"), accepted=bool(v.get("accepted")),
                       failed_gate=v.get("failed_gate"), why=(v.get("why") or r.get("why") or "")[:300],
                       tests={k: (r.get("tests") or {}).get(k) for k in ("tests_run", "failures", "errors")},
                       api=(r.get("api") or {}).get("count"), facade_fallback=bool(r.get("facade_fallback")),
                       arcan=smell_outcome({"kind": kind, "members": smell["members"]}, after) if kind else None,
                       patch=r.get("patch"))
    except Exception as e:                       # one smell's crash must not end the batch
        row.update(stage="error", why="%s: %s" % (type(e).__name__, str(e)[:300]), accepted=False)
    row["secs"] = round(time.time() - t0)
    return row


def run(root: Path, ask: Callable[[str], str] = nemotron) -> None:
    from dsarp.experiments.large_cycle import _baseline_tests
    from dsarp.experiments.scc_dissolve import prepare

    from . import designite
    from .fallbacks import _append, _designite_after
    from .outcomes import designite_outcome
    out = root / "results" / "addons"
    tree, base, tests = out / "tree", prepare(out / "tree", out), _baseline_tests(out / "tree", out)
    d_before = designite.rows_from(out / "designite_before")
    path, done = out / "llm_fallback.jsonl", _jsonl(out / "llm_fallback.jsonl")
    for s in targets(out):
        if s["smell_id"] in done:
            continue
        work = out / "llm" / re.sub(r"[^\w.-]", "_", s["smell_id"])
        r = trial(tree, s, base, tests, work, ask)
        d_out = None
        if r.get("accepted") and d_before is not None:
            d_out = designite_outcome({"type": s["type"], "members": r["members"]}, d_before,
                                      _designite_after(tree, r.get("patch"), work))
        r.update(designite=d_out, final=(d_out or r.get("arcan") or "unconfirmed") if r.get("accepted")
                 else r.get("stage"))
        r["verification_status"] = r["final"]
        _append(path, r)
        print(root.name, s["smell_id"], s["type"], r.get("stage"), r.get("failed_gate"), r.get("final"), flush=True)


if __name__ == "__main__":
    if not os.environ.get("NVIDIA_API_KEY"):
        sys.exit("NVIDIA_API_KEY is not set")
    run(Path(sys.argv[1]))
