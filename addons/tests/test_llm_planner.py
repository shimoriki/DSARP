"""A8 entry point: targeted run (phase 1 + phase 2) and --all run, with a stub model and synthetic facts."""
import csv
import json
from pathlib import Path

import pytest

from dsarp_addons import llm_planner as lp

EDGES = {("a.A", "b.B"), ("b.B", "a.A"), ("c.C", "d.D"), ("d.D", "c.C")}
COLS = ["smell_id", "tool", "type", "level", "severity", "decision", "reason", "members", "group_id",
        "t_label", "t_why", "final_label", "failed_gate", "arcan", "designite"]


def _facts(tree, work):
    cl = {c: {"package": c[0], "file": "src/main/java/%s/%s.java" % (c[0], c[2]), "test": False, "public": True,
              "abstract": False, "serializable": False, "reflective": False, "api": True, "lines": 5,
              "unused_imports": [], "methods": ["run"]} for c in ("a.A", "b.B", "c.C", "d.D")}
    return {"edges": set(EDGES), "classes": cl, "services": {}}


def _root(tmp: Path, removed_s3=True) -> Path:
    root = tmp / "run"
    res = root / "results"
    add = res / "addons"
    (add / "tree" / "src").mkdir(parents=True)
    (add / "tree" / "src" / "x.txt").write_text("x", encoding="utf-8")
    rows = [
        {"smell_id": "s1", "type": "cyclic_dependency", "members": json.dumps(["a", "b"]), "final_label": "no_plan"},
        {"smell_id": "s2", "type": "cyclic_dependency", "members": json.dumps(["c", "d"]), "final_label": "no_plan"},
        {"smell_id": "s3", "type": "cyclic_dependency", "members": json.dumps(["c", "d"]),
         "final_label": "removed" if removed_s3 else "no_plan"},
    ]
    with (add / "outcomes.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for r in rows:
            w.writerow({**{k: "" for k in COLS}, "tool": "arcan", "level": "package", "decision": "keep", **r})
    (res / "combined").mkdir()
    (res / "combined" / "combined.json").write_text(json.dumps({"selected": ["G-1"]}), encoding="utf-8")
    (res / "combined" / "operations.json").write_text(json.dumps(
        [{"op": "move_class", "class": "a.Z", "from_package": "z", "to_package": "a"}]), encoding="utf-8")
    return root


ANSWER = json.dumps({"plans": [{"steps": [{
    "id": "s1", "kind": "tool", "technique": "move class", "smells": [], "files": [], "test_files": [],
    "creates": [], "removes_edges": [], "after": [], "evidence": [], "rationale": "r",
    "op": {"op": "move_class", "class": "b.B", "from_package": "b", "to_package": "a"}}]}]})


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(lp, "load_facts", _facts)
    monkeypatch.setattr(lp, "applied_patches", lambda res: ([], []))
    calls = []

    def stub(prompt):
        calls.append(prompt)
        return ANSWER
    return stub, calls


def _rows(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]


def test_run_targeted_writes_plans_and_rows(tmp_path, setup):
    stub, calls = setup
    root = _root(tmp_path)
    plans = lp.run(root, ask=stub)
    add = root / "results" / "addons"
    assert plans == add / "llm_plans" and (add / "a8_base" / ".a8_base.json").exists()
    rows = {r["key"]: r for r in _rows(add / "llm_fallback.jsonl")}
    assert set(rows) == {"s1", "s2"}                          # s3 was removed already
    assert rows["s1"]["phase"] == 1 and rows["s2"]["phase"] == 2 and len(calls) == 2
    for r in rows.values():
        assert r["planner"] == "llm" and r["stage"] in ("planned", "no_plan") and r["batch"].startswith("B-")
        for k in ("evidence_used", "unsupported_claims", "edge_direction_status", "limitations"):
            assert k in r
        assert r["verification_status"] == "draft"
    assert rows["s1"]["stage"] == "planned" and Path(rows["s1"]["plan"]).exists()
    assert len((plans / "archive.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert (plans / "index.md").exists()


def test_run_all_mode_separate_outputs(tmp_path, setup):
    stub, calls = setup
    root = _root(tmp_path)
    plans = lp.run(root, ask=stub, all_smells=True)
    add = root / "results" / "addons"
    assert plans == add / "llm_plans_all" and not (add / "llm_plans").exists()
    assert not (add / "a8_base").exists() and not (add / "llm_fallback.jsonl").exists()
    rows = _rows(add / "llm_fallback_all.jsonl")
    assert {r["key"] for r in rows} == {"s1", "s2", "s3"} and {r["phase"] for r in rows} == {2}
    plan = json.loads(next(plans.glob("B-*/*/plan.json")).read_text(encoding="utf-8"))
    assert plan["base"]["tree"] == str(add / "tree")


def test_model_error_mid_run(tmp_path, setup):
    stub, calls = setup
    root = _root(tmp_path)
    n = []

    def flaky(prompt):
        n.append(1)
        if len(n) == 2:
            raise RuntimeError("endpoint down")
        return ANSWER
    with pytest.raises(RuntimeError, match="endpoint down"):
        lp.run(root, ask=flaky)
    plans = root / "results" / "addons" / "llm_plans"
    assert len((plans / "archive.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    lp.run(root, ask=stub)
    assert len(calls) == 1                                    # batch 1 came from the cache
    assert len((plans / "archive.jsonl").read_text(encoding="utf-8").splitlines()) == 2


def test_unparseable_answer_is_no_plan(tmp_path, setup):
    root = _root(tmp_path)
    lp.run(root, ask=lambda p: "I cannot answer")
    rows = _rows(root / "results" / "addons" / "llm_fallback.jsonl")
    assert {r["stage"] for r in rows} == {"no_plan"} and {r["why"] for r in rows} == {"unparseable answer"}


def test_ask_cached(tmp_path):
    calls = []
    ok = '{"plans": []}'
    ask = lambda p: calls.append(p) or ok
    c = tmp_path / "cache.json"
    a1 = lp.ask_cached("P", ask, c)
    a2 = lp.ask_cached("P", ask, c)
    assert a1 == a2 and a1[0] == ok and len(calls) == 1
    assert lp.ask_cached("Q", ask, c)[0] == ok and len(calls) == 2


def test_missing_key_exits(tmp_path, monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="NVIDIA_API_KEY is not set"):
        lp.main([str(tmp_path)])
    with pytest.raises(RuntimeError, match="NVIDIA_API_KEY is not set"):
        lp.nemotron("hi")


def test_ask_cached_does_not_keep_unparseable(tmp_path):
    calls = []
    c = tmp_path / "cache.json"
    lp.ask_cached("P", lambda p: calls.append(p) or "garbage", c)
    lp.ask_cached("P", lambda p: calls.append(p) or "garbage", c)
    assert len(calls) == 2 and not c.exists()


def test_truncated_answer_reported(tmp_path, setup):
    root = _root(tmp_path)
    lp.run(root, ask=lambda p: '{"plans": [{"steps": [' + lp.TRUNCATED)
    rows = _rows(root / "results" / "addons" / "llm_fallback.jsonl")
    assert {r["why"] for r in rows} == {"unparseable answer (truncated at max_tokens)"}


def test_validation_error_is_no_plan(tmp_path, setup, monkeypatch):
    stub, calls = setup
    root = _root(tmp_path)

    def boom(*a, **k):
        raise TypeError("unhashable type: 'list'")
    monkeypatch.setattr(lp, "choose", boom)
    lp.run(root, ask=stub)
    rows = _rows(root / "results" / "addons" / "llm_fallback.jsonl")
    assert {r["stage"] for r in rows} == {"no_plan"}
    assert all(r["why"].startswith("validation error: TypeError") for r in rows)


def test_prompt_over_budget_not_sent(tmp_path, setup, monkeypatch):
    from dsarp_addons.a8 import prompt as pr
    stub, calls = setup
    root = _root(tmp_path)
    monkeypatch.setattr(pr, "MAX_PROMPT_CHARS", 50)
    lp.run(root, ask=stub)
    rows = _rows(root / "results" / "addons" / "llm_fallback.jsonl")
    assert not calls and all(r["why"].startswith("prompt over budget") for r in rows)


def test_rows_carry_limitations_and_work_dir_per_tree(tmp_path, setup, monkeypatch):
    stub, calls = setup
    root = _root(tmp_path)
    seen = []
    monkeypatch.setattr(lp, "applied_patches", lambda res: ([], ["A4 facade for G accepted but not stored"]))
    monkeypatch.setattr(lp, "load_facts", lambda tree, work: seen.append(Path(work)) or _facts(tree, work))
    plans = lp.run(root, ask=stub)
    add = root / "results" / "addons"
    rows = _rows(add / "llm_fallback.jsonl")
    assert all("A4 facade for G accepted but not stored" in r["limitations"] for r in rows)
    assert seen == [add / "a8_work" / "a8_base"]
    plan = json.loads(next(plans.glob("B-*/*/plan.json")).read_text(encoding="utf-8"))
    assert plan["base"]["work"] == str(add / "a8_work" / "a8_base")


def test_truncated_batch_split_and_retried(tmp_path, setup, monkeypatch):
    """Tika live run: a 25-smell answer hit max_tokens; the batch is planned again in chunks of RETRY_SMELLS."""
    monkeypatch.setattr(lp, "RETRY_SMELLS", 1)
    root = _root(tmp_path, removed_s3=False)
    asked = []

    def ask(p):
        n = p.count('"smell_id"')
        asked.append(n)
        return '{"plans": [{"steps": [' + lp.TRUNCATED if n > 1 else ANSWER
    lp.run(root, ask=ask, all_smells=True)
    rows = _rows(root / "results" / "addons" / "llm_fallback_all.jsonl")
    big = [r for r in rows if r["why"].startswith("unparseable answer (truncated at max_tokens); split into")]
    subs = [r for r in rows if r["key"] in ("s2", "s3") and r not in big]
    assert asked.count(1) >= 2 and len(big) == 2 and len(subs) == 2
    assert len({r["batch"] for r in subs}) == 2
    assert all(any("split from" in l for l in r["limitations"]) for r in subs)


def test_max_tokens_option(tmp_path, monkeypatch):
    seen = {}

    class Fake:
        def __init__(self, **kw):
            self.chat = self
            self.completions = self

        def create(self, **kw):
            seen.update(kw)
            return iter(())
    import openai
    monkeypatch.setattr(openai, "OpenAI", Fake)
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key")
    monkeypatch.setattr(lp, "run", lambda root, all_smells=False: root)
    monkeypatch.setattr(lp, "MAX_TOKENS", lp.MAX_TOKENS)
    lp.main([str(tmp_path), "--max-tokens", "40000"])
    lp.nemotron("hi")
    assert seen["max_tokens"] == 40000


def test_run_contract_lists_importers_of_moved_class(tmp_path, setup):
    stub, _ = setup
    root = _root(tmp_path)
    lp.run(root, ask=stub)
    plans = root / "results" / "addons" / "llm_plans"
    planned = [json.loads(p.read_text(encoding="utf-8")) for p in plans.glob("B-*/*/plan.json")]
    moved = [p for p in planned if p["plan"]]
    assert moved and moved[0]["scope_contract"]["mechanical"] == ["src/main/java/a/A.java"]   # a.A uses b.B
