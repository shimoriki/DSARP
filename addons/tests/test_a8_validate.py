"""A8 validation: every step the model proposes is checked against the code; nothing it says is trusted."""
from dsarp_addons.a8 import centers as ce
from dsarp_addons.a8 import validate as va

CYCLE = [("a.A", "b.B"), ("b.B", "a.A")]


def _facts(edges, ser=(), tests=(), unused=None):
    names = {c for e in edges for c in e} | set(tests)
    cl = {}
    for c in names:
        test = c in tests
        cl[c] = {"package": c.rsplit(".", 1)[0], "test": test, "serializable": c in ser, "reflective": False,
                 "file": "src/%s/java/%s.java" % ("test" if test else "main", c.replace(".", "/")),
                 "methods": ["run"], "unused_imports": (unused or {}).get(c, []), "public": True, "api": True}
    return {"edges": set(edges), "classes": cl, "services": {}}


def _batch(f, typ="cyclic_dependency", members=("a", "b")):
    t = {"smell_id": "s1", "type": typ, "level": "package", "member_list": list(members)}
    return ce.make_batches({}, [t], f, {})[0]


def _step(sid="s1", kind="tool", op=None, **kw):
    st = {"id": sid, "kind": kind, "technique": "move class", "smells": ["s1"], "files": [], "test_files": [],
          "creates": [], "removes_edges": [], "after": [], "evidence": [], "rationale": "r"}
    if op is not None:
        st["op"] = op
    st.update(kw)
    return st


def _status(plan, i=0):
    return plan["steps"][i]["status"], plan["steps"][i]["reasons"]


MOVE_B = {"op": "move_class", "class": "b.B", "from_package": "b", "to_package": "a"}


def test_tool_step_unknown_class_invalid():
    f = _facts(CYCLE)
    p = va.validate_plan({"steps": [_step(op={**MOVE_B, "class": "x.Nope"})]}, _batch(f), f)
    st, why = _status(p)
    assert st == "invalid" and "unknown class x.Nope" in why
    assert any("unknown class x.Nope" in u for u in p["unsupported_claims"])


def test_tool_step_wrong_keys_invalid():
    f = _facts(CYCLE)
    op = {k: v for k, v in MOVE_B.items() if k != "to_package"}
    st, why = _status(va.validate_plan({"steps": [_step(op=op)]}, _batch(f), f))
    assert st == "invalid" and why[0].startswith("op keys must be")


def test_serializable_move_invalid():
    f = _facts(CYCLE, ser={"b.B"})
    st, why = _status(va.validate_plan({"steps": [_step(op=MOVE_B)]}, _batch(f), f))
    assert st == "invalid" and any("Serializable" in w for w in why)


def test_delete_member_with_callers_invalid(tmp_path):
    f = _facts(CYCLE)
    src = tmp_path / "src/main/java/a/A.java"
    src.parent.mkdir(parents=True)
    src.write_text("package a;\nclass A { void x(b.B o) { o.run(); } }\n", encoding="utf-8")
    op = {"op": "delete_member", "member": "b.B#run()", "owner": "b.B"}
    st, why = _status(va.validate_plan({"steps": [_step(op=op)]}, _batch(f), f, tree=tmp_path))
    assert st == "invalid" and any("called from a.A" in w for w in why)


def test_manual_step_files_out_of_scope(monkeypatch):
    f = _facts(CYCLE + [("z.Far", "y.Y")])
    step = _step(kind="manual", technique="extract class", description="split A",
                 files=["src/main/java/a/A.java", "src/main/java/z/Far.java"])
    p = va.validate_plan({"steps": [step]}, _batch(f), f)
    st, why = _status(p)
    assert st == "out_of_scope" and any("z/Far.java" in w for w in why) and len(p["steps"]) == 1


def test_creates_existing_name_invalid():
    f = _facts(CYCLE)
    step = _step(kind="manual", technique="extract class", description="d", creates=["a.A"])
    assert _status(va.validate_plan({"steps": [step]}, _batch(f), f))[0] == "invalid"


def test_test_files_must_be_tests():
    f = _facts(CYCLE, tests={"a.ATest"})
    ok = _step(op=MOVE_B, test_files=["src/test/java/a/ATest.java"])
    bad = _step(op=MOVE_B, test_files=["src/main/java/a/A.java"])
    assert _status(va.validate_plan({"steps": [ok]}, _batch(f), f))[0] == "valid"
    assert _status(va.validate_plan({"steps": [bad]}, _batch(f), f))[0] == "invalid"


def test_after_invalid_cascades():
    f = _facts(CYCLE)
    s1 = _step("s1", op={**MOVE_B, "class": "x.Nope"})
    s2 = _step("s2", kind="manual", technique="facade", description="d", after=["s1"])
    p = va.validate_plan({"steps": [s1, s2]}, _batch(f), f)
    assert _status(p, 1) == ("invalid", ["depends on invalid step s1"])


def test_created_package_usable_by_later_step():
    f = _facts(CYCLE)
    s1 = _step("s1", kind="manual", technique="extract package", description="d", creates=["a.core.Base"])
    s2 = _step("s2", op={**MOVE_B, "to_package": "a.core"}, after=["s1"])
    p = va.validate_plan({"steps": [s1, s2]}, _batch(f), f)
    assert [s["status"] for s in p["steps"]] == ["valid", "valid"]


def test_evidence_checked():
    f = _facts(CYCLE)
    p = va.validate_plan({"steps": [_step(op=MOVE_B, evidence=["b.B -> a.A", "q.Q -> r.R"])]}, _batch(f), f)
    assert p["evidence_used"] == ["b.B -> a.A"]
    assert "dependency not in the code: q.Q -> r.R" in p["unsupported_claims"]


def test_remove_unused_import_must_be_unused():
    f = _facts(CYCLE, unused={"a.A": ["z.Old"]})
    ok = {"op": "remove_unused_import", "class": "a.A", "import": "z.Old"}
    bad = {"op": "remove_unused_import", "class": "a.A", "import": "b.B"}
    assert _status(va.validate_plan({"steps": [_step(op=ok)]}, _batch(f), f))[0] == "valid"
    assert _status(va.validate_plan({"steps": [_step(op=bad)]}, _batch(f), f))[0] == "invalid"


def test_prediction_and_new_cycle():
    f = _facts(CYCLE)
    p = va.validate_plan({"steps": [_step(op=MOVE_B)]}, _batch(f), f)
    assert p["prediction"] == {"s1": "removed"} and not p["predicted_new_cycle"]
    g = _facts([("a.A", "b.B"), ("b.B", "c.C")])
    t = {"smell_id": "s1", "type": "unstable_dependency", "level": "package", "member_list": ["a"]}
    gb = ce.make_batches({}, [t], g, {})[0]
    worse = {"steps": [_step(op={"op": "move_class", "class": "c.C", "from_package": "c", "to_package": "a"})]}
    fine = {"steps": [_step(op={"op": "move_class", "class": "b.B", "from_package": "b", "to_package": "c"})]}
    wp = va.validate_plan(worse, gb, g)
    assert wp["predicted_new_cycle"]
    chosen, plans, why = va.choose([worse, fine], gb, g)
    assert chosen["steps"][0]["op"]["class"] == "b.B" and len(plans) == 2


def test_choose_needs_one_valid_step():
    f = _facts(CYCLE)
    raw = {"steps": [_step(op={**MOVE_B, "class": "x.Nope"})]}
    chosen, plans, why = va.choose([raw], _batch(f), f)
    assert chosen is None and len(plans) == 1 and why == "no valid step"
    assert va.choose([], _batch(f), f) == (None, [], "model gave no plan")


def test_plan_contract_fields():
    f = _facts(CYCLE)
    p = va.validate_plan({"steps": [_step(op=MOVE_B)]}, _batch(f), f)
    for k in ("evidence_used", "unsupported_claims", "edge_direction_status", "limitations", "verification_status"):
        assert k in p
    assert p["verification_status"] == "draft" and p["edge_direction_status"] == "claimed"


def test_parse():
    assert va.parse('<think>{"x":1}</think>```json\n{"plans": [{"steps": []}]}\n```') == [{"steps": []}]
    assert va.parse('{"plans": []}') == []
    assert va.parse("no json here") is None
    assert va.parse('{"plans": [{"steps": [') is None


def test_malformed_values_invalid_not_crash():
    """Review fix: lists where strings belong (and the reverse) make the step invalid instead of crashing."""
    f = _facts(CYCLE)
    steps = [_step("s1", op={**MOVE_B, "class": ["b.B"]}),
             _step("s2", kind="manual", technique="t", description="d", files=[["x"]]),
             _step("s3", kind="manual", technique="t", description="d", after="s1", creates="a.New"),
             "not a step"]
    p = va.validate_plan({"steps": steps}, _batch(f), f)
    assert [s["status"] for s in p["steps"]] == ["invalid"] * 4
    assert va.validate_plan({"steps": "nope"}, _batch(f), f)["steps"] == []


def test_unsupported_removes_edges_not_counted():
    f = _facts(CYCLE)
    st = _step(kind="manual", technique="callback", description="d", removes_edges=["q.Q -> r.R"])
    p = va.validate_plan({"steps": [st]}, _batch(f), f)
    assert p["steps"][0]["removes_edges"] == [] and p["prediction"] == {"s1": "none"}
    assert "dependency not in the code: q.Q -> r.R" in p["unsupported_claims"]


def test_parse_object_followed_by_prose():
    assert va.parse('{"plans": []}\nNote: {braces} in prose') == []
    assert va.parse('prefix {"x": 1} then {"plans": [{"steps": []}]}') == [{"steps": []}]


def test_test_files_given_as_class_names_resolved():
    """Live test finding: the model sees test class names, not their paths."""
    f = _facts(CYCLE, tests={"a.ATest"})
    p = va.validate_plan({"steps": [_step(op=MOVE_B, test_files=["a.ATest"])]}, _batch(f), f)
    assert p["steps"][0]["status"] == "valid" and p["steps"][0]["test_files"] == ["src/test/java/a/ATest.java"]


def test_move_into_new_subpackage_allowed():
    """Live test finding: splitting a package into a new subpackage is valid; an unrelated new package is not."""
    f = _facts(CYCLE)
    sub = va.validate_plan({"steps": [_step(op={**MOVE_B, "to_package": "a.split"})]}, _batch(f), f)
    assert sub["steps"][0]["status"] == "valid" and "creates new package a.split" in sub["steps"][0]["reasons"]
    far = va.validate_plan({"steps": [_step(op={**MOVE_B, "to_package": "zz.qq"})]}, _batch(f), f)
    assert far["steps"][0]["status"] == "invalid"


def test_op_name_taken_from_technique():
    """Live Tika run: the model often names the op in "technique" and leaves "op" out of the op dict."""
    f = _facts(CYCLE)
    op = {k: v for k, v in MOVE_B.items() if k != "op"}
    p = va.validate_plan({"steps": [_step(op=op, technique="move_class")]}, _batch(f), f)
    st, why = _status(p)
    assert st == "valid" and p["steps"][0]["op"]["op"] == "move_class"
    assert "op name taken from technique move_class" in why
    other = va.validate_plan({"steps": [_step(op=op, technique="cyclic_dependency")]}, _batch(f), f)
    assert _status(other)[0] == "invalid"
