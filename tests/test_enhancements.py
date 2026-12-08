"""The additions of 0.22 on top of the existing planners: Leiden and name-similarity clusterings, role interfaces
for hub-like classes, caller-based Extract Class, Move Method with a delegate, structurally different plans,
failure-aware fallbacks, the fallback ranking and the extra affinity features."""

import json
import shutil
import subprocess
from pathlib import Path

import networkx as nx
import pandas as pd
import pytest

from dsarp.plan.facts import RepoFacts
from dsarp.plan.run import Planner, kind_of
from dsarp.program import ProgramModel

needs_jdk = pytest.mark.skipif(not shutil.which("javac"), reason="needs a JDK (javac)")


def _java(root: Path, pkg: str, name: str, body: str, imports: str = "", head: str = "public class") -> None:
    d = root / "src/main/java" / pkg.replace(".", "/")
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.java").write_text(f"package {pkg};\n{imports}\n{head} {name} {{\n{body}\n}}\n")


def _project(base: Path, make, smells: list[dict]):
    from dsarp.config import parse_config
    from dsarp.program import build_model
    from dsarp.triage import triage
    repo, res = base / "repo", base / "results"
    repo.mkdir(parents=True)
    (repo / "pom.xml").write_text("<project><modelVersion>4.0.0</modelVersion><groupId>s</groupId>"
                                  "<artifactId>x</artifactId><version>1</version></project>")
    make(repo)
    cfg = parse_config({"name": "x", "repo_url": "x", "build": "maven",
                        "detectors": [{"tool": "designite", "path": "x"}]}, Path("."))
    build_model(cfg, repo, res / "model", history_commits=0)
    rows = [{"tool": "designite", "severity": 5.0, "matched_with": "", "confirmed_by": "", "external_members": 0,
             "generated_only": False, "size": len(s["members"]), **s, "members": json.dumps(s["members"]),
             "attributes": json.dumps(s.get("attributes", {}))} for s in smells]
    pd.DataFrame(rows).to_csv(res / "smells.csv", index=False)
    triage(res, res / "model", res / "triage", repo="x")
    return repo, res


def _javac(repo: Path, out: Path) -> subprocess.CompletedProcess:
    files = [str(f) for f in repo.rglob("*.java")]
    return subprocess.run(["javac", "-d", str(out), *files], capture_output=True, text=True)


# ---------------------------------------------------------------------- Move Method with a delegate

def make_scatter(root: Path) -> None:
    _java(root, "com.dg.p", "Tax", "    public static int rate() { return 19; }")
    _java(root, "com.dg.q", "Fee", "    public static int fee() { return 2; }")
    # instance methods that need no state of Report: today's Move Method cannot move them (no parameter of the
    # destination type); with a delegate they can. (A body that used Report's constants would make the destination
    # use Report while Report's delegate uses the destination: a new class cycle, so no delegate is proposed.)
    _java(root, "com.dg.a", "Report",
          "    public static final int BASE = 100;\n"
          "    public int total() { return 100 + com.dg.p.Tax.rate() + com.dg.q.Fee.fee(); }\n"
          "    public int net() { String s = \"BASE\"; return com.dg.p.Tax.rate() - com.dg.q.Fee.fee(); }")
    _java(root, "com.dg.a", "Use", "    public int all() { Report r = new Report(); return r.total() + r.net(); }")


@pytest.fixture(scope="module")
def scatter(tmp_path_factory):
    if not shutil.which("javac"):
        pytest.skip("needs a JDK (javac)")
    return _project(tmp_path_factory.mktemp("scatter"), make_scatter, [
        {"smell_id": "d:2", "type": "scattered_functionality", "level": "package",
         "members": ["com.dg.p", "com.dg.q"], "central": "", "attributes": {"reported_by": ["com.dg.a"]}}])


def _plan(res, kind):
    p = Planner(res / "model", res / "triage", backend="highs", time_limit=20, max_api_breaks=None, log=lambda *_: None)
    row = next(r for _, r in p.groups.iterrows() if kind_of(r["type"], r["level"]) == kind)
    return p, row, p.plan_group(row)


@needs_jdk
def test_delegate_rule_accepts_stateless_instance_methods(scatter):
    from dsarp.plan.scatter_moves import delegable
    _, res = scatter
    rf = RepoFacts.build(ProgramModel(res / "model"))
    m = next(x for x in rf.member_info if x.startswith("com.dg.a.Report#total("))
    assert delegable(rf, m, "com.dg.a.Report", "com.dg.p.Tax") is None
    assert "not a production class" in delegable(rf, m, "com.dg.a.Report", "com.dg.missing.X")


@needs_jdk
def test_delegate_plan_compiles_keeps_the_api_and_removes_the_smell(scatter):
    from dsarp.verify.run import Verifier
    repo, res = scatter
    _, _, out = _plan(res, "scattered_functionality")
    assert out["model"]["move_method"]["with_delegate"] == 2
    mm = next(x for x in out["plans"] if x["name"] == "move_methods")
    op = mm["operations"][0]
    assert op["op"] == "move_member" and op.get("delegate") and op["from_class"] == "com.dg.a.Report"
    assert mm["simulation"]["target_removed"] and not mm["simulation"]["new_smells"]
    assert mm["checks"]["api_breaks"] == 0                           # the method stays where it was
    r = Verifier(res, repo, log=lambda *_: None).verify_plan(out, mm)
    assert r["compiles"] and r["kept"] == r["operations"], r.get("new_errors_codes")
    assert r["target_removed"] and r["prediction_matches"], (r.get("target_after"), r.get("predicted_after"))
    assert not r.get("new_smells_count"), r.get("new_smells")
    patch = (res / "verify" / out["group_id"] / "plan.patch").read_text()
    assert "public static int " in patch and "Report.BASE" not in patch     # strings are not qualified


@needs_jdk
def test_delegate_is_not_proposed_when_it_would_create_a_class_cycle(scatter):
    from dsarp.plan.scatter_moves import new_class_cycle
    _, res = scatter
    rf = RepoFacts.build(ProgramModel(res / "model"))
    m = next(x for x in rf.member_info if x.startswith("com.dg.a.Report#total("))
    assert new_class_cycle(rf, m, "com.dg.a.Report", "com.dg.p.Tax") is None
    # if Fee used Report, Tax (which would use Fee through the moved body) -> Fee -> Report -> Tax (the delegate)
    rf.edges[("com.dg.q.Fee", "com.dg.a.Report")] = rf.edges[next(iter(rf.edges))]
    rf.__dict__.pop("_class_graph_nx", None)
    rf.__dict__.pop("_class_scc", None)
    assert new_class_cycle(rf, m, "com.dg.a.Report", "com.dg.p.Tax") is not None


# ---------------------------------------------------------------------- role interfaces

def make_hub(root: Path) -> None:
    _java(root, "com.h", "Hub", "    public int a() { return 1; }\n    public int b() { return 2; }\n"
                                "    public int c() { return 3; }")
    for i, (pkg, calls) in enumerate((("com.c1", "h.a() + h.b()"), ("com.c2", "h.a() + h.b()"),
                                      ("com.c3", "h.c()"), ("com.c4", "h.a()"))):
        _java(root, pkg, f"Client{i}", f"    public int run(Hub h) {{ return {calls}; }}", "import com.h.Hub;")


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    if not shutil.which("javac"):
        pytest.skip("needs a JDK (javac)")
    return _project(tmp_path_factory.mktemp("hub"), make_hub, [
        {"smell_id": "h:1", "type": "hub_like_dependency", "level": "class", "members": ["com.h.Hub"],
         "central": "com.h.Hub"}])


@needs_jdk
def test_role_interfaces_group_clients_and_compile(hub, tmp_path):
    from dsarp.plan.classlevel import role_interfaces
    from dsarp.plan.simulate import apply, interface_name
    from dsarp.verify.rewrite import Rewriter
    repo, res = hub
    model = ProgramModel(res / "model")
    rf = RepoFacts.build(model)
    roles = role_interfaces(rf, "com.h.Hub", set(rf.edges))
    every = max(roles, key=lambda c: len(c.ops))
    assert len(every.ops) == 4 and {interface_name(o) for o in every.ops} == {"com.h.HubRole"}
    st = apply(rf, every.ops)
    assert not any(b == "com.h.Hub" for a, b in st.edges)            # no client depends on the hub any more
    assert ("com.h.Hub", "com.h.HubRole") in st.edges
    work = tmp_path / "w"
    shutil.copytree(repo, work)
    Rewriter(model).apply(work, every.ops)
    r = _javac(work, tmp_path / "out")
    assert r.returncode == 0, r.stderr
    src = (work / "src/main/java/com/c1/Client0.java").read_text()
    assert "HubRole h" in src and "import com.h.HubRole;" in src


# ---------------------------------------------------------------------- clustering

def test_leiden_communities_are_connected():
    from dsarp.plan.cluster_split import communities
    g = nx.Graph()
    g.add_weighted_edges_from([(0, 1, 5), (1, 2, 5), (3, 4, 5), (4, 5, 5), (2, 3, 0.1), (6, 7, 1)])
    for c in communities(g, 1.0, "leiden"):
        assert nx.is_connected(g.subgraph(c))
    assert {frozenset(c) for c in communities(g, 1.0, "leiden")} >= {frozenset({6, 7})}


def test_name_similarity_joins_classes_about_the_same_concept():
    from dsarp.plan.cluster_split import with_names
    names = ["XmlParser", "XmlParserConfig", "XmlParserFactory", "PdfFont", "PdfFontCache", "PdfFontLoader", "Util"]
    ats = [{"class": f"com.x.{n}", "fixed": None, "size": 1, "types": [f"com.x.{n}"]} for n in names]
    g = nx.Graph()
    g.add_nodes_from(range(len(ats)))
    h = with_names(g, ats)
    assert h is not None and h.has_edge(0, 1) and h.has_edge(1, 2) and h.has_edge(3, 4) and h.has_edge(4, 5)
    assert not any(h.has_edge(a, b) for a in range(3) for b in range(3, 7))     # no edge across the concepts
    assert with_names(g, ats[:2]) is None                              # too few similar pairs


# ---------------------------------------------------------------------- different plans and fallbacks

def test_distance_cut_forces_a_structurally_different_plan():
    from dsarp.plan import solver as slv
    from dsarp.plan.generator import different, diversity_cut
    m = slv.LinearModel()
    xs = [m.binary(f"x{i}") for i in range(6)]
    m.add({v: 1 for v in xs}, lb=4)
    m.minimize({v: 1 + 0.1 * i for i, v in enumerate(xs)})
    first = [v for v in xs if slv.solve(m, backend="highs").value(v) > 0.5]
    assert first == ["x0", "x1", "x2", "x3"]
    cut = different(first)
    assert cut == {"vars": first, "max_shared": 2} and different(["x0"]) is None
    diversity_cut(m, cut)
    second = [v for v in xs if slv.solve(m, backend="highs").value(v) > 0.5]
    assert len(set(first) & set(second)) <= 2


def test_next_fallback_avoids_failed_steps_and_near_copies():
    from dsarp.verify.run import next_fallback
    a = {"op": "move_class", "class": "a.A", "to_package": "b"}
    b = {"op": "move_class", "class": "a.B", "to_package": "b"}
    c = {"op": "move_class", "class": "a.C", "to_package": "b"}
    d = {"op": "move_class", "class": "a.D", "to_package": "b"}
    e = {"op": "move_class", "class": "a.E", "to_package": "b"}
    failed = {"name": "rec", "operations": [a, b, c, d, e]}
    tried = [{"accepted": False, "dropped_operations": [a]}]
    todo = [{"name": "has_a", "operations": [a, c]},
            {"name": "copy", "operations": [b, c, d, e]},
            {"name": "fresh", "operations": [{"op": "move_class", "class": "a.F", "to_package": "b"}]}]
    assert todo[next_fallback(todo, tried, [failed])]["name"] == "fresh"
    assert todo[next_fallback(todo[:2], tried, [failed])]["name"] == "copy"


def test_ranker_learns_only_when_it_beats_chance():
    import random
    from dsarp.verify.ranking import AcceptanceRanker, plan_features
    rnd = random.Random(0)

    def plan(n, api):
        return {"operations": [{"op": "move_class"}] * n, "checks": {"api_breaks": api, "warnings": 0},
                "benefit": 0.5, "confidence": {"agreement": 0.5}}
    ex = []
    for i in range(80):
        n, api = rnd.randint(1, 10), rnd.randint(0, 6)
        ok = (n + 2 * api + rnd.random() * 2) < 9                         # small plans with little API pass
        ex.append({"group_id": f"g{i}", "features": plan_features(plan(n, api)), "accepted": ok})
    model, info = AcceptanceRanker.train(ex)
    assert model is not None and info["cv_auc"] >= 0.6
    assert model.predict(plan(1, 0)) > model.predict(plan(9, 5))
    none, why = AcceptanceRanker.train(ex[:10])
    assert none is None and "too few" in why["why"]
    noise = [{**e, "accepted": rnd.random() < 0.5} for e in ex]
    m2, i2 = AcceptanceRanker.train(noise)
    assert m2 is None or i2["cv_auc"] >= 0.6


def test_lessons_keep_ranking_examples(tmp_path):
    from dsarp.lessons import Lessons
    from dsarp.verify.ranking import examples_from
    les = Lessons(tmp_path / "lessons")
    les.log_ranking({"group_id": "G1", "type": "god_component", "plan": "p", "accepted": True}, {"log_steps": 1.0})
    les.save()
    again = Lessons(tmp_path / "lessons")
    assert again.ranking_examples()[0]["accepted"] is True
    assert examples_from([tmp_path])[0]["features"] == {"log_steps": 1.0}


# ---------------------------------------------------------------------- affinity features

def test_feature_selection_keeps_the_base_set_unless_the_extra_features_help():
    import numpy as np
    from dsarp.learn import affinity as af
    rnd = np.random.default_rng(0)
    rows = []
    for q in range(120):
        pos = rnd.integers(0, 4)
        for k in range(4):
            lab = int(k == pos)
            rows.append({"query": f"q{q}", "repo": "r", "source": "current", "class": f"c{q}", "package": f"p{k}",
                         "group": f"p{q % 12}", "label": lab, "hard_negative": 0, "weight": 1.0,
                         "structural_out": rnd.random() * 0.2, "structural_in": rnd.random() * 0.2,
                         "cochange": rnd.random() * 0.2, "semantic": rnd.random() * 0.2,
                         "package_name": rnd.random() * 0.2, "log_size": rnd.random(),
                         "community": 0.8 * lab + 0.2 * rnd.random(), "name_tfidf": rnd.random()})
    df = pd.DataFrame(rows)
    feats, sel = af.select_features(df)
    assert sel["chosen"] == "extended" and "community" in feats
    m = af.fit(df, features=feats)
    assert m.features == feats and len(m.coef) == len(feats)
    feats2, sel2 = af.select_features(df.drop(columns=["community", "name_tfidf"]))
    assert feats2 == af.FEATURES and "extended" not in sel2


def test_type_errors_of_a_missing_library_are_not_new_when_code_moves():
    from dsarp.verify.compile import new_errors
    cols = ["file", "line", "code", "message"]
    msg = "incompatible types: org.x.Tis cannot be converted to java.io.InputStream"
    before = pd.DataFrame([[f"F{i}.java", i, "compiler.err.prob.found.req", msg] for i in range(5)], columns=cols)
    after = pd.DataFrame([[f"F{i}.java", i, "compiler.err.prob.found.req", msg] for i in range(4)]
                         + [["G.java", 9, "compiler.err.prob.found.req", msg],
                            ["G.java", 12, "compiler.err.prob.found.req",
                             "incompatible types: int cannot be converted to java.lang.String"]], columns=cols)
    out = new_errors(before, after)
    assert list(out["line"]) == [12]                                   # only the genuinely new error
