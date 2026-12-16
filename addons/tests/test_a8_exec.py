"""A8 execution tooling: the scope check and the protected git workspace a plan is executed in."""
import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sc = _load("scope_check")
ex = _load("a8_exec")

CONTRACT = {"files": ["src/main/java/a/A.java"], "test_files": ["src/test/java/a/ATest.java"],
            "new_files": ["src/main/java/a/B.java", "src/main/java/a/api/*.java"]}


def _patch(tmp, *files, new=(), name="p.patch"):
    lines = []
    for f in files:
        lines += ["diff --git a/%s b/%s" % (f, f), "--- a/%s" % f, "+++ b/%s" % f, "@@ -1 +1 @@", "-x", "+y"]
    for f in new:
        lines += ["diff --git a/%s b/%s" % (f, f), "new file mode 100644", "--- /dev/null", "+++ b/%s" % f,
                  "@@ -0,0 +1 @@", "+y"]
    p = tmp / name
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_scope_check_flags_outside_files(tmp_path):
    v = sc.scope_violations({"scope_contract": CONTRACT}, _patch(tmp_path, "src/main/java/a/A.java",
                                                                 "src/main/java/z/Z.java"))
    assert v == ["edits a file outside the plan: src/main/java/z/Z.java"]


def test_scope_check_test_files_allowed(tmp_path):
    ok = _patch(tmp_path, "src/test/java/a/ATest.java")
    assert sc.scope_violations({"scope_contract": CONTRACT}, ok) == []
    bad = _patch(tmp_path, "src/test/java/a/OtherTest.java")
    assert sc.scope_violations({"scope_contract": CONTRACT}, bad) == [
        "edits a test file outside the plan: src/test/java/a/OtherTest.java"]


def test_scope_check_new_file_matches_creates(tmp_path):
    ok = _patch(tmp_path, new=["src/main/java/a/B.java", "src/main/java/a/api/Port.java"])
    assert sc.scope_violations({"scope_contract": CONTRACT}, ok) == []
    bad = _patch(tmp_path, new=["src/main/java/q/New.java"], name="bad.patch")
    assert sc.scope_violations({"scope_contract": CONTRACT}, bad) == [
        "creates a file outside the plan: src/main/java/q/New.java"]
    (tmp_path / "plan.json").write_text(json.dumps({"scope_contract": CONTRACT}), encoding="utf-8")
    assert sc.main([str(tmp_path / "plan.json"), str(bad)]) == 1
    assert sc.main([str(tmp_path / "plan.json"), str(ok)]) == 0


def _answer(tmp, base_tree):
    """An archived answer folder: results/addons/llm_plans/B-1/abcd1234 with plan.json and plan.md."""
    add = tmp / "run" / "results" / "addons"
    folder = add / "llm_plans" / "B-1" / "abcd1234"
    folder.mkdir(parents=True)
    plan = {"batch": "B-1", "phase": 2, "center": {"packages": ["a", "b"], "classes": []},
            "smells": [{"smell_id": "s1", "type": "cyclic_dependency", "level": "package",
                        "member_list": ["a", "b"]}],
            "base": {"tree": str(base_tree), "patches": [], "notes": []}, "scope_contract": CONTRACT}
    (folder / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (folder / "plan.md").write_text("# plan\n", encoding="utf-8")
    return add, folder


def _base(tmp):
    t = tmp / "base"
    (t / "src/main/java/a").mkdir(parents=True)
    (t / "src/main/java/a/A.java").write_text("package a;\nclass A {}\n", encoding="utf-8")
    (t / "target").mkdir()
    (t / "target" / "junk.class").write_text("x", encoding="utf-8")
    return t


def _log(tree):
    return subprocess.run(["git", "log", "--format=%s"], cwd=tree, capture_output=True, text=True,
                          check=True).stdout.splitlines()


def test_init_creates_protected_workspace(tmp_path, capsys):
    add, folder = _answer(tmp_path, _base(tmp_path))
    assert ex.main(["init", str(folder)]) == 0
    ws = add / "llm_exec" / "B-1" / "abcd1234"
    assert (ws / "tree" / "src/main/java/a/A.java").exists() and not (ws / "tree" / "target").exists()
    assert _log(ws / "tree") == ["base"] and (ws / "plan.md").exists() and (ws / "plan.json").exists()
    snap = sorted(str(p) for p in ws.rglob("*"))
    assert ex.main(["init", str(folder)]) == 1
    assert "workspace exists" in capsys.readouterr().err
    assert sorted(str(p) for p in ws.rglob("*")) == snap


def test_step_commits_and_revert_keeps_history(tmp_path):
    add, folder = _answer(tmp_path, _base(tmp_path))
    ex.main(["init", str(folder)])
    ws = add / "llm_exec" / "B-1" / "abcd1234"
    src = ws / "tree" / "src/main/java/a/A.java"
    src.write_text("package a;\nclass A { int x; }\n", encoding="utf-8")
    assert ex.main(["step", str(ws), "s1", "move_class"]) == 0
    assert _log(ws / "tree")[0] == "step s1: move_class"
    assert ex.main(["revert", str(ws)]) == 0
    assert src.read_text(encoding="utf-8") == "package a;\nclass A {}\n"
    log = _log(ws / "tree")
    assert len(log) == 3 and log[1] == "step s1: move_class" and log[2] == "base"
    src.write_text("package a;\nclass A { broken }\n", encoding="utf-8")       # a failed, uncommitted attempt
    assert ex.main(["revert", str(ws)]) == 0
    assert src.read_text(encoding="utf-8") == "package a;\nclass A {}\n" and len(_log(ws / "tree")) == 5
    assert ex.main(["revert", str(ws)]) == 1                                   # nothing left to revert? base stays
    assert len(_log(ws / "tree")) == 5


def test_finish_judges_a_copy(tmp_path, monkeypatch):
    base = _base(tmp_path)
    add, folder = _answer(tmp_path, base)
    ex.main(["init", str(folder)])
    ws = add / "llm_exec" / "B-1" / "abcd1234"
    (ws / "tree" / "src/main/java/a/A.java").write_text("package a;\nclass A { int x; }\n", encoding="utf-8")
    ex.main(["step", str(ws), "s1", "move_class"])
    seen = []

    def fake_measure(repo, plan, base_, out, tests, engine, facades, keep_copy=False):
        seen.append(dict(repo=Path(repo), patch=Path(plan["patch"]).read_bytes(), out=Path(out)))
        (Path(out) / "work").mkdir(exist_ok=True)
        return {"stage": "judged", "verdict": {"accepted": True, "why": "ok"}}
    works = []
    monkeypatch.setattr(ex, "measure", fake_measure)
    monkeypatch.setattr(ex, "prepare", lambda tree, work: works.append(Path(work)) or {"arcan": None})
    monkeypatch.setattr(ex, "_baseline_tests", lambda tree, work: {})
    monkeypatch.setattr(ex, "_arcan", lambda d: None)
    monkeypatch.setattr(ex, "_designite_before", lambda tree, work: None)
    head = _log(ws / "tree")
    tree_files = {p: p.read_bytes() for p in (ws / "tree").rglob("*") if p.is_file() and ".git" not in p.parts}
    assert ex.main(["finish", str(ws)]) == 0
    j1 = ws / "judge-1"
    assert seen[0]["repo"] == base and ws / "tree" not in [seen[0]["repo"], *seen[0]["repo"].parents]
    assert seen[0]["out"] == j1 and works == [add / "a8_work" / "base"]
    assert "+class A { int x; }" in (j1 / "batch.patch").read_text(encoding="utf-8")
    assert seen[0]["patch"] == (j1 / "batch.patch").read_bytes()          # byte-exact: no CRLF rewriting
    judge = json.loads((j1 / "judge.json").read_text(encoding="utf-8"))
    assert judge["accepted"] is True and judge["violations"] == []
    rows = [json.loads(l) for l in (add / "llm_exec.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[0]["key"] == "s1" and rows[0]["verification_status"] == "unconfirmed"
    assert rows[0]["judge"] == str(j1)
    snap = {p: p.read_bytes() for p in j1.rglob("*") if p.is_file()}
    assert ex.main(["finish", str(ws)]) == 0                               # a second judgement: new folder
    assert seen[1]["out"] == ws / "judge-2" and {p: p.read_bytes() for p in j1.rglob("*") if p.is_file()} == snap
    assert _log(ws / "tree") == head
    assert tree_files == {p: p.read_bytes() for p in (ws / "tree").rglob("*") if p.is_file() and ".git" not in p.parts}


def test_finish_uses_plan_work_dir(tmp_path, monkeypatch):
    base = _base(tmp_path)
    add, folder = _answer(tmp_path, base)
    plan = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    plan["base"]["work"] = str(tmp_path / "w")
    (folder / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    ex.main(["init", str(folder)])
    ws = add / "llm_exec" / "B-1" / "abcd1234"
    (ws / "tree" / "src/main/java/a/A.java").write_text("package a;\nclass A { int y; }\n", encoding="utf-8")
    ex.main(["step", str(ws), "s1", "move_class"])
    works = []
    monkeypatch.setattr(ex, "measure", lambda *a, **k: {"stage": "judged", "verdict": {"accepted": False}})
    monkeypatch.setattr(ex, "prepare", lambda tree, work: works.append(Path(work)) or {"arcan": None})
    monkeypatch.setattr(ex, "_baseline_tests", lambda tree, work: {})
    monkeypatch.setattr(ex, "_arcan", lambda d: None)
    assert ex.main(["finish", str(ws)]) == 0 and works == [tmp_path / "w"]


def test_init_ignores_build_output(tmp_path):
    add, folder = _answer(tmp_path, _base(tmp_path))
    ex.main(["init", str(folder)])
    ws = add / "llm_exec" / "B-1" / "abcd1234"
    (ws / "tree" / "target" / "classes").mkdir(parents=True)
    (ws / "tree" / "target" / "classes" / "A.class").write_bytes(b"\xca\xfe")
    assert ex.main(["step", str(ws), "s1", "compile only"]) == 1


def test_finish_stops_on_scope_violation(tmp_path, monkeypatch):
    add, folder = _answer(tmp_path, _base(tmp_path))
    ex.main(["init", str(folder)])
    ws = add / "llm_exec" / "B-1" / "abcd1234"
    (ws / "tree" / "src/main/java/z").mkdir(parents=True)
    (ws / "tree" / "src/main/java/z/Z.java").write_text("package z;\nclass Z {}\n", encoding="utf-8")
    ex.main(["step", str(ws), "s1", "extract class"])
    monkeypatch.setattr(ex, "measure", lambda *a, **k: pytest.fail("judged despite a scope violation"))
    assert ex.main(["finish", str(ws)]) == 1
    judge = json.loads((ws / "judge-1" / "judge.json").read_text(encoding="utf-8"))
    assert judge["violations"] == ["creates a file outside the plan: src/main/java/z/Z.java"]


def test_no_code_deletes_exec_dirs():
    root = Path(__file__).resolve().parents[1]
    files = list((root / "dsarp_addons").rglob("*.py")) + list((root / "scripts").glob("*.py"))
    bad = []
    for f in files:
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"rmtree|unlink|remove_tree|os\.remove", line) and "llm_exec" in line:
                bad.append("%s:%d" % (f.name, i))
    assert bad == []
    text = (SCRIPTS / "a8_exec.py").read_text(encoding="utf-8")
    assert not re.search(r"rmtree|unlink|remove_tree|os\.remove|reset --hard|clean -", text)


def test_scope_check_mechanical_files_imports_only(tmp_path):
    """A user of a moved class may change its import lines only."""
    contract = {**CONTRACT, "mechanical": ["src/main/java/q/User.java"]}
    ok = tmp_path / "ok.patch"
    ok.write_text("diff --git a/src/main/java/q/User.java b/src/main/java/q/User.java\n--- a/src/main/java/q/User.java\n"
                  "+++ b/src/main/java/q/User.java\n@@ -1,2 +1,2 @@\n-import b.B;\n+import a.B;\n \n", encoding="utf-8")
    assert sc.scope_violations({"scope_contract": contract}, ok) == []
    bad = tmp_path / "bad.patch"
    bad.write_text(ok.read_text(encoding="utf-8") + "@@ -9 +9 @@\n-    int x = 1;\n+    int x = 2;\n", encoding="utf-8")
    assert sc.scope_violations({"scope_contract": contract}, bad) == [
        "changes more than imports in src/main/java/q/User.java"]
