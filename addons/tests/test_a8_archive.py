"""A8 archive: every model answer and plan is kept, never overwritten; plan.md is what Claude executes later."""
import json

from dsarp_addons.a8 import archive as ar
from dsarp_addons.a8 import centers as ce
from dsarp_addons.a8 import validate as va

CYCLE = [("a.A", "b.B"), ("b.B", "a.A")]


def _facts():
    cl = {c: {"package": c.rsplit(".", 1)[0], "test": False, "serializable": False, "reflective": False,
              "file": "src/main/java/%s.java" % c.replace(".", "/"), "methods": [], "unused_imports": []}
          for c in ("a.A", "b.B")}
    cl["a.ATest"] = {"package": "a", "test": True, "serializable": False, "reflective": False,
                     "file": "src/test/java/a/ATest.java", "methods": [], "unused_imports": []}
    return {"edges": set(CYCLE), "classes": cl, "services": {}}


def _batch(f, sid="s1"):
    return ce.make_batches({}, [{"smell_id": sid, "type": "cyclic_dependency", "level": "package",
                                 "member_list": ["a", "b"]}], f, {})[0]


MOVE = {"id": "s1", "kind": "tool", "technique": "move class", "smells": ["s1"], "files": [],
        "test_files": ["src/test/java/a/ATest.java"], "creates": [], "removes_edges": ["b.B -> a.A"], "after": [],
        "evidence": ["b.B -> a.A"], "rationale": "r",
        "op": {"op": "move_class", "class": "b.B", "from_package": "b", "to_package": "a"}}
MANUAL = {"id": "s2", "kind": "manual", "technique": "extract class", "description": "pull X out of A",
          "smells": ["s1"], "files": ["src/main/java/a/A.java"], "test_files": [], "creates": ["a.X"],
          "removes_edges": [], "after": [], "evidence": [], "rationale": "r"}
BAD = {**MANUAL, "id": "s3", "files": ["src/main/java/q/Nope.java"]}
BASE = {"tree": "C:/base", "patches": ["p.patch"], "notes": ["A4 facade for G not stored"]}


def _save(tmp, answer="A", raw=None, why=""):
    f = _facts()
    b = _batch(f)
    chosen, plans, w = va.choose([raw or {"steps": [MOVE, MANUAL, BAD]}], b, f)
    folder = ar.save(tmp, b, "PROMPT", answer, "sha-p", chosen, plans, why or w, BASE, ["prompt budget: x"])
    return b, folder


def test_save_creates_answer_folder(tmp_path):
    b, folder = _save(tmp_path)
    assert folder.parent == tmp_path / b["batch"]
    assert {p.name for p in folder.iterdir()} == {"prompt.txt", "answer.json", "plan.json", "plan.md"}
    a = json.loads((folder / "answer.json").read_text(encoding="utf-8"))
    assert a == {"model": ar.MODEL, "prompt_sha256": "sha-p", "answer": "A"}
    assert (tmp_path / b["batch"] / "latest.txt").read_text(encoding="utf-8") == folder.name
    plan = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    assert plan["base"] == BASE and plan["center"]["packages"] == ["a", "b"]
    assert plan["verification_status"] == "draft"
    assert "src/main/java/a/B.java" in plan["scope_contract"]["new_files"]           # where the moved class lands
    assert "src/main/java/a/X.java" in plan["scope_contract"]["new_files"]           # the created type
    assert plan["scope_contract"]["files"] == ["src/main/java/a/A.java", "src/main/java/b/B.java"]
    assert plan["scope_contract"]["test_files"] == ["src/test/java/a/ATest.java"]


def test_save_never_overwrites(tmp_path):
    b, first = _save(tmp_path, answer="A")
    snap = {p.name: p.read_bytes() for p in first.iterdir()}
    _, second = _save(tmp_path, answer="B")
    assert second != first and {p.name: p.read_bytes() for p in first.iterdir()} == snap
    lines = (tmp_path / "archive.jsonl").read_text(encoding="utf-8").splitlines()
    _, again = _save(tmp_path, answer="B")
    assert again == second and (tmp_path / "archive.jsonl").read_text(encoding="utf-8").splitlines() == lines
    assert len(lines) == 2


def test_archive_jsonl_line(tmp_path):
    b, folder = _save(tmp_path)
    line = json.loads((tmp_path / "archive.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert set(line) == {"ts", "batch", "phase", "answer_sha", "folder", "smells", "steps_by_status", "path"}
    assert line["steps_by_status"] == {"valid": 2, "out_of_scope": 0, "invalid": 1} and line["smells"] == ["s1"]


def test_unparseable_answer_archived(tmp_path):
    f = _facts()
    b = _batch(f)
    folder = ar.save(tmp_path, b, "PROMPT", "garbage", "sha-p", None, [], "unparseable answer", BASE, [])
    md = (folder / "plan.md").read_text(encoding="utf-8")
    assert "No plan" in md and "unparseable answer" in md
    assert json.loads((folder / "answer.json").read_text(encoding="utf-8"))["answer"] == "garbage"


def test_plan_md_sections(tmp_path):
    _, folder = _save(tmp_path)
    md = (folder / "plan.md").read_text(encoding="utf-8")
    heads = ["Base state", "Scope contract", "Steps", "Per-step check", "Acceptance", "Not addressed and invalid",
             "Limitations"]
    pos = [md.index("## " + h) for h in heads]
    assert pos == sorted(pos)
    assert "Everything else is forbidden" in md and "test-compile" in md
    assert "src/main/java/q/Nope.java" in md                    # the invalid step is reported with its reason
    assert "prompt budget: x" in md and "A4 facade for G not stored" in md


def test_api_key_never_written(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "sk-test-123")
    _save(tmp_path)
    assert not any("sk-test-123" in p.read_text(encoding="utf-8", errors="ignore")
                   for p in tmp_path.rglob("*") if p.is_file())


def test_index_order(tmp_path):
    f = {"edges": set(CYCLE) | {("c.C", "d.D"), ("d.D", "c.C"), ("e.E", "c.C"), ("e.E", "a.A")},
         "classes": {c: {"package": c.rsplit(".", 1)[0], "test": False, "file": "src/main/java/%s.java" % c,
                         "serializable": False, "reflective": False, "methods": [], "unused_imports": []}
                     for c in ("a.A", "b.B", "c.C", "d.D", "e.E")}, "services": {}}
    t1 = {"smell_id": "s1", "type": "cyclic_dependency", "level": "package", "member_list": ["a", "b"]}
    t2 = {"smell_id": "s2", "type": "cyclic_dependency", "level": "package", "member_list": ["c", "d"]}
    t3 = {"smell_id": "s3", "type": "cyclic_dependency", "level": "package", "member_list": ["a"]}
    batches = ce.make_batches({"G": [t3]}, [t1, t2], f, {"G": []})
    res = {b["batch"]: {"status": "planned", "why": "", "folder": "x"} for b in batches}
    ar.write_index(tmp_path, batches, res, [{"smell_id": "d1", "type": "god_component", "reason": "test code only"}])
    md = (tmp_path / "index.md").read_text(encoding="utf-8")
    assert md.index(batches[0]["batch"]) < md.index(batches[1]["batch"]) and batches[0]["phase"] == 1
    assert "d1" in md and "test code only" in md
    assert "shares scope with" in md


def test_chosen_plan_not_repeated_as_alternative(tmp_path):
    _, folder = _save(tmp_path)
    md = (folder / "plan.md").read_text(encoding="utf-8")
    assert md.count("step s3 (invalid)") == 1
    assert json.loads((folder / "plan.json").read_text(encoding="utf-8"))["alternatives"] == []


def test_same_answer_new_validation_gets_new_folder(tmp_path):
    """Live test finding: re-validating a cached answer with a changed validator must not be lost."""
    f = _facts()
    b = _batch(f)
    first = ar.save(tmp_path, b, "PROMPT", "A", "sha-p", None, [], "no valid step", BASE, [])
    snap = {p.name: p.read_bytes() for p in first.iterdir()}
    chosen, plans, w = va.choose([{"steps": [MOVE]}], b, f)
    second = ar.save(tmp_path, b, "PROMPT", "A", "sha-p", chosen, plans, w, BASE, [])
    assert second != first and {p.name: p.read_bytes() for p in first.iterdir()} == snap
    assert json.loads((second / "plan.json").read_text(encoding="utf-8"))["plan"] is not None
    assert (tmp_path / b["batch"] / "latest.txt").read_text(encoding="utf-8") == second.name
    lines = [json.loads(l) for l in (tmp_path / "archive.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2 and lines[0]["answer_sha"] == lines[1]["answer_sha"]


def test_contract_move_keeps_module_and_allows_importers():
    """Tika live run: a moved class lands in its own module's source root, not the batch's first root, and the
    files that use it may update their imports."""
    files = {"a.A": "mod1/src/main/java/a/A.java", "b.B": "mod2/src/main/java/b/B.java",
             "b.C": "mod2/src/main/java/b/C.java"}
    batch = {"scope": {"files": dict(files)}}
    plan = {"steps": [{"status": "valid", "files": [], "test_files": [], "creates": [],
                       "op": {"op": "move_class", "class": "b.B", "from_package": "b", "to_package": "a"}}]}
    users = {"b.B": ["mod1/src/main/java/a/A.java", "mod2/src/main/java/b/C.java", "mod2/src/main/java/b/B.java"]}
    c = ar.scope_contract(batch, plan, files, users)
    assert c["new_files"] == ["mod2/src/main/java/a/B.java"]
    assert c["files"] == ["mod2/src/main/java/b/B.java"]
    assert c["mechanical"] == ["mod1/src/main/java/a/A.java", "mod2/src/main/java/b/C.java"]
