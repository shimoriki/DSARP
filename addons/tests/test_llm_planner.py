import json

import pytest

from dsarp_addons import llm_planner as lp

# a <-> b package cycle through a.A -> b.B -> a.C; c is a neighbour of b; d is unrelated
EDGES = {("a.A", "b.B"), ("b.B", "a.C"), ("b.B", "c.D"), ("c.D", "c.E"), ("d.F", "d.G")}
CYCLE = {"smell_id": "s1", "tool": "arcan", "type": "cyclic_dependency", "level": "package",
         "severity": "1", "members": ["a", "b"]}
ok = lambda cls, dest: True
never = lambda consumer, impl, moved: None


def test_context_lists_related_packages_and_their_dependencies():
    ctx = lp.context(CYCLE, EDGES, lambda p: [c for e in EDGES for c in e if c.startswith(p + ".")])
    assert list(ctx["packages"]) == ["a", "b", "c"]                  # d shares no dependency with the smell
    assert ctx["class_dependencies"][:2] == ["a.A -> b.B", "b.B -> a.C"]   # the smell's own first
    assert "d.F -> d.G" not in ctx["class_dependencies"]


def test_parse_reads_fenced_json_and_ignores_prose():
    answer = 'Sure.\n```json\n{"plans": [{"operations": [["move", "a.C", "b"]]}]}\n```'
    assert lp.parse(answer) == [{"operations": [["move", "a.C", "b"]]}]
    assert lp.parse("no json here") == [] and lp.parse('{"plans": 3}') == [] and lp.parse("{bad") == []


def test_validate_keeps_only_operations_the_code_allows():
    raw = {"operations": [["move", "a.C", "b"], ["move", "x.Nope", "b"], ["move", "a.A", "d"],
                          ["invert", "a", "b.B"], ["invert", "c", "a.A"], ["delete", "a.A", "b"]]}
    ops, bad = lp.validate(raw, EDGES, {"a", "b", "c"}, ok, never)
    assert ops == {"moves": [["a.C", "b"]], "inversions": [["a", "b.B"]]}
    assert [b.split(": ", 1)[1] for b in bad] == ["unknown class", "target package not related to the smell",
                                                  "the package does not depend on that class", "unknown operation"]
    _, bad = lp.validate({"operations": [["move", "a.C", "b"]]}, EDGES, {"a", "b"}, lambda c, d: False, never)
    assert "move not allowed" in bad[0]
    _, bad = lp.validate({"operations": [["move", "a.C", "b"]]}, EDGES, {"a", "b"}, ok, never, {"a.C"})
    assert bad == ["move a.C b: refused by Spoon"]


def test_choose_drops_plans_that_keep_the_cycle_and_records_false_evidence():
    cands = [{"operations": [["move", "c.D", "b"]], "evidence": ["b.B -> c.D", "a.X -> b.Y"]},   # cycle stays
             {"operations": [["move", "a.C", "b"]], "evidence": ["b.B -> a.C"]}]                  # cycle goes
    plan, why, log = lp.choose(cands, CYCLE, EDGES, {"a", "b", "c"}, ok, never)
    assert log[0]["rejected"] == "predicted not to shrink the cycle"
    assert log[0]["unsupported_claims"] == ["dependency not in the code: a.X -> b.Y"]
    assert plan["moves"] == [["a.C", "b"]] and plan["predicted_left"] == 0 and plan["size"] == 2
    assert lp.choose([], CYCLE, EDGES, {"a", "b"}, ok, never)[1] == "the model proposed no plan"


def test_choose_refuses_a_plan_that_creates_a_new_package_cycle():
    god = {**CYCLE, "type": "god_component", "members": ["c"]}
    plan, why, log = lp.choose([{"operations": [["move", "c.E", "a"]]}], god, EDGES | {("a.A", "c.D")},
                               {"a", "c"}, ok, never)
    assert plan is None and log[0]["rejected"] == "predicted to create a new package cycle"


def test_targets_skip_dropped_solved_and_a5_solved_smells(tmp_path):
    rows = [("s1", "keep", "no_plan"), ("s2", "keep", "removed"), ("s3", "drop", "not_applicable"),
            ("s4", "keep", "gate_fail:build"), ("s5", "keep", "unchanged")]
    (tmp_path / "outcomes.csv").write_text("smell_id,decision,final_label\n" +
                                           "".join("%s,%s,%s\n" % r for r in rows), encoding="utf-8")
    (tmp_path / "o_fallback.jsonl").write_text(json.dumps({"key": "s4", "accepted": True, "final": "removed"}) +
                                               "\n", encoding="utf-8")
    assert [s["smell_id"] for s in lp.targets(tmp_path)] == ["s1", "s5"]


def test_answers_are_cached_per_prompt(tmp_path):
    calls = []
    ask = lambda text: calls.append(text) or '{"plans": []}'
    cache = tmp_path / "answer.json"
    assert lp.ask_cached("p1", ask, cache) == '{"plans": []}'
    assert lp.ask_cached("p1", ask, cache) == '{"plans": []}' and calls == ["p1"]
    lp.ask_cached("p2", ask, cache)
    assert calls == ["p1", "p2"]                                       # a changed prompt asks again


def test_model_call_needs_the_key(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="NVIDIA_API_KEY"):
        lp.nemotron("hi")
