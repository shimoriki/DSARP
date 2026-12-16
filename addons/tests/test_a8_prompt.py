"""A8 prompt: the system prompt's catalogue and rules, the batch context, and the size budget."""
import json

from dsarp_addons.a8 import centers as ce
from dsarp_addons.a8 import prompt as pr


def _facts(edges, extra=None):
    names = {c for e in edges for c in e}
    classes = {c: {"package": c.rsplit(".", 1)[0], "file": "src/main/java/%s.java" % c.replace(".", "/"),
                   "test": False, "public": True, "abstract": False, "serializable": c == "a.A",
                   "reflective": False, "api": True, "lines": 10, "unused_imports": ["z.Old"],
                   "methods": ["run", "stop"]} for c in names}
    classes.update(extra or {})
    return {"edges": set(edges), "classes": classes, "services": {}}


CYCLE = [("a.A", "b.B"), ("b.B", "a.A")]


def _batch(facts, phase=2, ops=()):
    t = {"smell_id": "s1", "tool": "arcan", "type": "cyclic_dependency", "level": "package", "severity": "",
         "member_list": ["a", "b"]}
    if phase == 1:
        return ce.make_batches({"G": [t]}, [], facts, {"G": list(ops)})[0]
    return ce.make_batches({}, [t], facts, {})[0]


def test_system_lists_every_technique_and_tool_op():
    for needle in ("move_class", "from_package", "to_package", "move_member", "members", "from_class", "to_class",
                   "extract_interface", "client", "provider", "methods", "interface_package",
                   "remove_unused_import", "delete_member", "owner", "manual", "Serializable", "deprecated delegate",
                   "test_files", "never revert", '{"plans": [{"steps": [', "removes_edges", "creates", "after"):
        assert needle in pr.SYSTEM, needle
    for t in ("cyclic_dependency", "unstable_dependency", "hub_like_dependency", "god_component",
              "feature_concentration", "scattered_functionality", "dense_structure"):
        assert t in pr.GOAL and t in pr.SYSTEM


def test_context_has_history_and_facts():
    f = _facts(CYCLE + [("r.R", "a.A")])
    hist = {"s1": {"t_label": "no_plan", "t_why": "x", "failed_gate": "", "t_dropped_ops": [], "a5_why": "y"}}
    ctx = pr.context(_batch(f), f, hist)
    s = ctx["smells"][0]
    assert s["history"]["a5_why"] == "y" and s["goal"] == pr.GOAL["cyclic_dependency"]
    a = ctx["classes"]["a.A"]
    assert a["serializable"] and {"reflective", "api", "lines", "file", "ring"} <= set(a)
    assert a["ring"] == "core" and ctx["classes"]["r.R"]["ring"] == "ring1"
    assert set(ctx["unused_imports"]) == {"a.A", "b.B"}                    # core classes only
    assert ctx["cycle_edges"] == ["a.A -> b.B", "b.B -> a.A"] and ctx["other_edges"] == ["r.R -> a.A"]
    assert ctx["edge_members"] == {}                                        # no method name appears in source
    assert "applied_ops" not in ctx
    ops = [{"op": "move_class", "class": "r.R", "from_package": "r", "to_package": "a"}]
    assert pr.context(_batch(f, 1, ops), f, hist)["applied_ops"] == ops


def test_edge_members_from_source(tmp_path):
    f = _facts(CYCLE)
    src = tmp_path / "src/main/java/a/A.java"
    src.parent.mkdir(parents=True)
    src.write_text("package a;\nclass A { void x(b.B o) { o.run(); } }\n", encoding="utf-8")
    ctx = pr.context(_batch(f), f, {}, tree=tmp_path)
    assert ctx["edge_members"] == {"a.A -> b.B": ["run"]}


def test_render_within_budget(monkeypatch):
    monkeypatch.setattr(ce, "MAX_EDGES", 10000)
    monkeypatch.setattr(ce, "MAX_PACKAGES", 1000)
    edges = list(CYCLE) + [("p%d.C%d" % (i % 900, i), "a.A") for i in range(5000)]
    f = _facts(edges)
    text, trims = pr.render(pr.context(_batch(f), f, {}))
    assert len(text) <= pr.MAX_PROMPT_CHARS and trims
    assert "a.A -> b.B" in text and "b.B -> a.A" in text


def test_render_deterministic():
    f = _facts(CYCLE + [("r.R", "a.A")])
    ctx = pr.context(_batch(f), f, {})
    assert pr.render(ctx) == pr.render(json.loads(json.dumps(ctx)))


def test_history_reads_outcomes_verification_and_a5(tmp_path):
    res = tmp_path / "results"
    (res / "addons").mkdir(parents=True)
    (res / "addons" / "outcomes.csv").write_text(
        "smell_id,group_id,t_label,t_why,failed_gate\ns1,G-1,no_plan,nothing compiled,\n", encoding="utf-8")
    (res / "verify").mkdir()
    (res / "verify" / "verification.json").write_text(json.dumps(
        [{"group_id": "G-1", "dropped_operations": [{"op": "extract_interface"}]}]), encoding="utf-8")
    (res / "addons" / "o_fallback.jsonl").write_text(json.dumps({"key": "s1", "why": "no move"}) + "\n",
                                                     encoding="utf-8")
    h = pr.history(res)["s1"]
    assert h == {"t_label": "no_plan", "t_why": "nothing compiled", "failed_gate": "",
                 "t_dropped_ops": [{"op": "extract_interface"}], "a5_why": "no move"}


def test_render_trims_core_classes_to_budget():
    """Review fix: a 40-package x 60-class SCC with 25 smells must still fit; cycle edges survive longest."""
    classes = {"p%d.C%d" % (i, j): {"package": "p%d" % i, "file": "src/main/java/p%d/C%d.java" % (i, j),
                                    "public": True, "abstract": False, "serializable": False, "reflective": False,
                                    "api": True, "lines": 100, "ring": "core"} for i in range(40) for j in range(60)}
    pk = ["p%d" % i for i in range(40)]
    ctx = {"batch": "B-1", "phase": 2, "center": {"kind": "package_scc", "packages": pk, "classes": []},
           "smells": [{"smell_id": "s%d" % k, "tool": "arcan", "type": "cyclic_dependency", "level": "package",
                       "severity": "", "members": pk, "goal": "g", "history": {}} for k in range(25)],
           "scope": {"core": pk, "ring1": [], "ring2": [], "scattered": []}, "classes": classes,
           "cycle_edges": ["p%d.C0 -> p%d.C0" % (i, (i + 1) % 40) for i in range(40)], "other_edges": [],
           "unused_imports": {}, "edge_members": {}, "limitations": []}
    text, trims = pr.render(ctx)
    assert len(text) <= pr.MAX_PROMPT_CHARS
    assert any("core class records" in t for t in trims)
    assert "p0.C0 -> p1.C0" in text and '"p0.C0"' in text            # classes on cycle edges are kept longest


def test_render_cuts_member_lists_once_and_goes_on(monkeypatch):
    """Live Tika run: a smell with more than 10 members, still over budget after the cut, looped forever
    (10 members + '... N more' is 11 entries, so the same list was cut again and again)."""
    import threading
    monkeypatch.setattr(pr, "MAX_PROMPT_CHARS", 20000)
    pk = ["p%d" % i for i in range(30)]
    ctx = {"batch": "B-1", "phase": 2, "center": {"kind": "package_scc", "packages": pk, "classes": []},
           "smells": [{"smell_id": "s1", "tool": "arcan", "type": "cyclic_dependency", "level": "package",
                       "severity": "", "members": pk, "goal": "g", "history": {}}],
           "scope": {"core": pk, "ring1": [], "ring2": [], "scattered": []}, "classes": {},
           "cycle_edges": ["p%d.C%d -> p%d.C0" % (i % 30, i, (i + 1) % 30) for i in range(2000)],
           "other_edges": [], "unused_imports": {}, "edge_members": {}, "limitations": []}
    out = []
    th = threading.Thread(target=lambda: out.append(pr.render(ctx)), daemon=True)
    th.start()
    th.join(20)
    assert not th.is_alive(), "render did not finish"
    text, trims = out[0]
    assert "prompt budget: dropped 1 smell member lists cut to 10" in trims
    assert any("cycle edges" in t for t in trims) and len(text) <= pr.MAX_PROMPT_CHARS
