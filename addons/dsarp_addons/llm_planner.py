"""Add-on A8: a language model plans refactorings for batches of related smells; nothing is executed.

    set NVIDIA_API_KEY=...
    py -m dsarp_addons.llm_planner <run root>          # targeted: what the pipeline left unsolved
    py -m dsarp_addons.llm_planner <run root> --all    # every smell triage kept, on the clean tree

Targeted mode plans on the base tree: the clean tree plus the changes the pipeline applied (T's combined patch and
accepted A7 repairs). Phase 1 makes one batch per applied group for the smells it touched but did not solve, built
on those changes; phase 2 groups the remaining smells around centers (package cycles, class cycles, hubs) with a
scope two rings wide plus scattered dependants. --all plans every kept smell from the clean tree, in separate
outputs. The model (NVIDIA Nemotron, OpenAI-compatible API) sees the technique catalogue (tool operations and
manual techniques), the safety rules and the batch context; each step it proposes is validated against the code,
and the plan's effect is predicted on the package graph.

Outputs (results/addons/): llm_plans[_all]/<batch>/<answer sha>/{prompt.txt, answer.json, plan.json, plan.md},
archive.jsonl and index.md there, and llm_fallback[_all].jsonl (one row per smell). Plans are never overwritten.
Execute a plan with scripts/a8_exec.py. The key is read from NVIDIA_API_KEY only and is never written anywhere.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .a8 import prompt as pr
from .a8.archive import save, write_index
from .a8.base import applied_patches, build_base_tree, load_facts
from .a8.centers import batch_id, make_batches
from .a8.prompt import MODEL, SYSTEM, context, history, render
from .a8.targets import applied_groups, load_targets, split_phases
from .a8.validate import choose, parse

BASE_URL = "https://integrate.api.nvidia.com/v1"
TRUNCATED = "\n[A8: answer truncated at max_tokens]"
MAX_TOKENS = 32768          # answer + reasoning; 16384 truncated a 25-smell Tika batch (--max-tokens)
RETRY_SMELLS = 10           # a batch still truncated is planned again in chunks of at most this many smells


def nemotron(prompt: str, system: str = SYSTEM) -> str:
    """The model's answer, streamed as in NVIDIA's example; the reasoning stream is not part of it."""
    key = os.environ.get("NVIDIA_API_KEY")
    if not key:
        raise RuntimeError("NVIDIA_API_KEY is not set")
    from openai import OpenAI
    client = OpenAI(base_url=BASE_URL, api_key=key, max_retries=5)   # Tika: one dropped connection ended a run
    stream = client.chat.completions.create(
        model=MODEL, messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        temperature=1, top_p=0.95, max_tokens=MAX_TOKENS,
        extra_body={"chat_template_kwargs": {"enable_thinking": True}}, stream=True)
    answer, finish = [], None
    for chunk in stream:
        if chunk.choices:
            if chunk.choices[0].delta.content is not None:
                answer.append(chunk.choices[0].delta.content)
            finish = chunk.choices[0].finish_reason or finish
    return "".join(answer) + (TRUNCATED if finish == "length" else "")


def ask_cached(text: str, ask: Callable[[str], str], cache: Path) -> Tuple[str, str]:
    """(answer, prompt sha256) for this exact prompt; from the cache when it was asked before. Only an answer
    that parses is cached, so a rerun asks again after an unparseable or truncated one (temperature 1)."""
    key = hashlib.sha256((MODEL + "\n" + SYSTEM + "\n" + text).encode("utf-8")).hexdigest()
    if cache.exists():
        hit = json.loads(cache.read_text(encoding="utf-8"))
        if hit.get("sha256") == key:
            return hit["answer"], key
    t0 = time.time()
    answer = ask(text)
    if parse(answer) is None:
        return answer, key
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"sha256": key, "model": MODEL, "secs": round(time.time() - t0), "answer": answer},
                                indent=1), encoding="utf-8")
    return answer, key


def _chunks(b: Dict[str, Any], size: int) -> List[Dict[str, Any]]:
    """The batch's smells in chunks of at most `size`, same center and scope (a superset of what each needs)."""
    out = []
    for i in range(0, len(b["smells"]), size):
        ts = b["smells"][i:i + size]
        out.append({**b, "batch": batch_id([t["smell_id"] for t in ts]), "smells": ts, "split_from": b["batch"]})
    return out


def _rows(batch: Dict[str, Any], plan: Optional[Dict[str, Any]], why: str, folder: Path, lim: List[str]
          ) -> List[Dict[str, Any]]:
    p = plan or {}
    return [{
        "key": t["smell_id"], "planner": "llm", "type": t["type"], "level": t["level"], "phase": batch["phase"],
        "batch": batch["batch"], "stage": "planned" if plan else "no_plan", "why": why,
        "plan": str(folder / "plan.md"), "valid_steps": sum(s["status"] == "valid" for s in p.get("steps", [])),
        "prediction": p.get("prediction", {}).get(t["smell_id"]),
        "evidence_used": p.get("evidence_used", []), "unsupported_claims": p.get("unsupported_claims", []),
        "edge_direction_status": "claimed" if plan else "requires_source_inspection",
        "limitations": lim,
        "verification_status": "draft"} for t in batch["smells"]]


def run(root: Path, ask: Callable[[str], str] = nemotron, all_smells: bool = False) -> Path:
    """Plan every batch; returns the plans folder. A model error stops the run; finished batches stay archived."""
    res = root / "results"
    out = res / "addons"
    suffix = "_all" if all_smells else ""
    plans_dir = out / ("llm_plans" + suffix)
    plans_dir.mkdir(parents=True, exist_ok=True)
    if all_smells:
        patches, notes, tree, groups = [], [], out / "tree", {}
    else:
        patches, notes = applied_patches(res)
        tree, groups = build_base_tree(out / "tree", patches, out / "a8_base", notes), applied_groups(res)
    work = out / ("a8_work" + suffix) / tree.name                # one per base tree: prepare's cache is per folder
    facts = load_facts(tree, work)
    targets, dropped = load_targets(res, all_smells)
    phase1, phase2 = ({}, targets) if all_smells else split_phases(targets, groups, patches)
    batches = make_batches(phase1, phase2, facts, groups)
    hist = history(res)
    base = {"tree": str(tree), "work": str(work), "patches": [str(p) for p in patches], "notes": notes}
    files = {c: f["file"] for c, f in facts["classes"].items()}
    users: Dict[str, set] = {}                                 # class -> files that use it (import updates on a move)
    for a, b2 in facts["edges"]:
        if a in files:
            users.setdefault(b2, set()).add(files[a])
    users = {c: sorted(fs) for c, fs in users.items()}
    rows_path = out / ("llm_fallback%s.jsonl" % suffix)
    rows: List[Dict[str, Any]] = []
    status: Dict[str, Dict[str, Any]] = {}
    rows_path.write_text("", encoding="utf-8")
    i = 0
    while i < len(batches):                                    # truncated batches add their chunks after them
        b = batches[i]
        i += 1
        text, trims = render(context(b, facts, hist, tree=tree))
        chosen, plans = None, []
        if len(text) > pr.MAX_PROMPT_CHARS:                    # even the cycle edges do not fit: never sent
            answer, sha = "", hashlib.sha256(text.encode("utf-8")).hexdigest()
            why = "prompt over budget (%d > %d chars after trimming)" % (len(text), pr.MAX_PROMPT_CHARS)
        else:
            answer, sha = ask_cached(text, ask, plans_dir / b["batch"] / "cache.json")
            try:
                raws = parse(answer)
                if raws is None:
                    why = "unparseable answer" + (" (truncated at max_tokens)" if TRUNCATED in answer else "")
                else:
                    chosen, plans, why = choose(raws, b, facts, tree)
            except Exception as e:                             # a malformed answer must not end the run
                chosen, plans, why = None, [], "validation error: %s: %s" % (type(e).__name__, str(e)[:200])
        if TRUNCATED in answer and chosen is None and len(b["smells"]) > RETRY_SMELLS:
            subs = _chunks(b, RETRY_SMELLS)
            batches[i:i] = subs
            why += "; split into " + ", ".join(s["batch"] for s in subs)
        folder = save(plans_dir, b, text, answer, sha, chosen, plans, why, base, trims, files, users)
        split = ["split from %s after a truncated answer" % b["split_from"]] if b.get("split_from") else []
        rows += _rows(b, chosen, why, folder, list(b["scope"]["trimmed"]) + trims + list(notes) + split)
        status[b["batch"]] = {"status": "planned" if chosen else "no_plan", "why": why, "folder": str(folder)}
        rows_path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        write_index(plans_dir, batches, status, dropped)
        print(root.name, b["batch"], "phase", b["phase"], len(b["smells"]), "smells",
              status[b["batch"]]["status"], why, flush=True)
    write_index(plans_dir, batches, status, dropped)
    return plans_dir


def main(argv: Optional[Sequence[str]] = None) -> None:
    global MAX_TOKENS
    p = argparse.ArgumentParser(prog="dsarp_addons.llm_planner", description=__doc__.splitlines()[0])
    p.add_argument("root", type=Path, help="run root (holds results/)")
    p.add_argument("--all", action="store_true", help="plan every kept smell on the clean tree")
    p.add_argument("--max-tokens", type=int, default=None, help="answer budget (default %d)" % MAX_TOKENS)
    a = p.parse_args(argv)
    MAX_TOKENS = a.max_tokens or MAX_TOKENS
    if not os.environ.get("NVIDIA_API_KEY"):
        sys.exit("NVIDIA_API_KEY is not set")
    print("plans:", run(a.root, all_smells=a.all))


if __name__ == "__main__":
    main()
