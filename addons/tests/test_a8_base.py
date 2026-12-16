"""A8 base tree: the clean tree plus the patches the pipeline applied, and the class facts computed on it."""
import json
import subprocess
from pathlib import Path

import pytest

from dsarp_addons.a8 import base

A = "package a;\n\npublic class A {\n    int x = 1;\n}\n"


def _clean(tmp: Path) -> Path:
    tree = tmp / "clean"
    f = tree / "src" / "main" / "java" / "a" / "A.java"
    f.parent.mkdir(parents=True)
    f.write_text(A, encoding="utf-8", newline="\n")
    return tree


def _patch(tmp: Path, name: str, old: str, new: str, crlf: bool = False) -> Path:
    """A git patch of src/main/java/a/A.java from `old` to `new`."""
    d = tmp / ("mk_" + name)
    for side, text in (("a", old), ("b", new)):
        (d / side).mkdir(parents=True, exist_ok=True)
        (d / side / "A.java").write_text(text, encoding="utf-8", newline="\n")
    out = subprocess.run(["git", "diff", "--no-index", "a/A.java", "b/A.java"], cwd=d,
                         capture_output=True, text=True).stdout
    out = out.replace("a/a/A.java", "a/src/main/java/a/A.java").replace("b/b/A.java", "b/src/main/java/a/A.java")
    p = tmp / name / "plan.patch"
    p.parent.mkdir(parents=True, exist_ok=True)
    data = out.encode("utf-8")
    p.write_bytes(data.replace(b"\n", b"\r\n") if crlf else data)
    return p


def _src(tree: Path) -> str:
    return (tree / "src" / "main" / "java" / "a" / "A.java").read_text(encoding="utf-8")


B1 = A.replace("int x = 1;", "int x = 2;")
B2 = B1.replace("}\n", "    int y = 3;\n}\n", 1)


def test_base_tree_applies_patches_in_order(tmp_path):
    p1, p2 = _patch(tmp_path, "p1", A, B1), _patch(tmp_path, "p2", B1, B2)
    dest = base.build_base_tree(_clean(tmp_path), [p1, p2], tmp_path / "base", [])
    assert "int x = 2;" in _src(dest) and "int y = 3;" in _src(dest)
    meta = json.loads((dest / ".a8_base.json").read_text(encoding="utf-8"))
    assert meta["patches"] == [str(p1), str(p2)] and len(meta["sha256"]) == 2


def test_base_tree_crlf_patch_applies(tmp_path):
    dest = base.build_base_tree(_clean(tmp_path), [_patch(tmp_path, "p1", A, B1, crlf=True)], tmp_path / "base", [])
    assert "int x = 2;" in _src(dest)


def test_base_tree_bad_patch_raises(tmp_path):
    bad = _patch(tmp_path, "bad", "package a;\nclass Other {}\n", "package a;\nclass Other { int z; }\n")
    with pytest.raises(RuntimeError, match="plan.patch"):
        base.build_base_tree(_clean(tmp_path), [bad], tmp_path / "base", [])


def test_base_tree_reused_when_patches_unchanged(tmp_path):
    clean, p1 = _clean(tmp_path), _patch(tmp_path, "p1", A, B1)
    dest = base.build_base_tree(clean, [p1], tmp_path / "base", [])
    marker = dest / ".a8_base.json"
    t0 = marker.stat().st_mtime_ns
    assert base.build_base_tree(clean, [p1], tmp_path / "base", []) == dest
    assert marker.stat().st_mtime_ns == t0


def test_base_tree_never_deletes_existing(tmp_path):
    clean = _clean(tmp_path)
    first = base.build_base_tree(clean, [], tmp_path / "base", [])
    before = _src(first)
    second = base.build_base_tree(clean, [_patch(tmp_path, "p1", A, B1)], tmp_path / "base", [])
    assert second != first and second.name.startswith("base-")
    assert _src(first) == before and "int x = 2;" in _src(second)


def _java(tree: Path, rel: str, text: str) -> None:
    f = tree / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def test_class_facts(tmp_path):
    t = tmp_path / "t"
    _java(t, "src/main/java/a/S.java", "package a;\nimport x.Y;\npublic class S implements java.io.Serializable {\n"
                                      "  void run() { }\n}\n")
    _java(t, "src/main/java/a/P.java", "package a;\nclass P { Object o = Class.forName(\"a.B\"); }\n")
    _java(t, "src/main/java/a/B.java", "package a;\nabstract class B { }\n")
    _java(t, "src/main/java/a/Svc.java", "package a;\npublic class Svc { }\n")
    _java(t, "src/test/java/a/STest.java", "package a;\npublic class STest { }\n")
    facts = base.class_facts(t, {"src/main/resources/META-INF/services/x.Api": ["a.Svc"]})
    s, b, svc = facts["a.S"], facts["a.B"], facts["a.Svc"]
    assert s["serializable"] and s["public"] and s["api"] and "x.Y" in s["unused_imports"]
    assert s["methods"] == ["run"] and s["file"] == "src/main/java/a/S.java" and s["package"] == "a"
    assert b["reflective"] and b["abstract"] and not b["public"] and not b["api"]
    assert svc["reflective"] and not facts["a.P"]["reflective"]
    assert facts["a.STest"]["test"] and not s["test"]


def test_applied_patches(tmp_path):
    res = tmp_path / "results"
    (res / "combined").mkdir(parents=True)
    (res / "combined" / "plan.patch").write_text("x", encoding="utf-8")
    (res / "combined" / "combined.json").write_text(json.dumps({"selected": ["G-1"]}), encoding="utf-8")
    add = res / "addons"
    (add / "a7" / "G-2").mkdir(parents=True)
    (add / "a7" / "G-2" / "plan.patch").write_text("y", encoding="utf-8")
    (add / "a7.jsonl").write_text(json.dumps({"group_id": "G-2", "verdict": {"accepted": True}}) + "\n" +
                                  json.dumps({"group_id": "G-3", "verdict": {"accepted": False}}) + "\n",
                                  encoding="utf-8")
    (add / "facades.jsonl").write_text(json.dumps({"group_id": "G-1", "accepted": True}) + "\n", encoding="utf-8")
    patches, notes = base.applied_patches(res)
    assert patches == [res / "combined" / "plan.patch", add / "a7" / "G-2" / "plan.patch"]
    assert any("facade" in n for n in notes)


def test_serializable_inherited(tmp_path):
    """Live test finding: exceptions are Serializable through Throwable; subclasses of a Serializable repo class too."""
    src = tmp_path / "src/main/java"
    files = {"a/MyEx.java": "package a;\npublic class MyEx extends Exception {}\n",
             "a/SubEx.java": "package a;\npublic class SubEx extends MyEx {}\n",
             "a/Base.java": "package a;\nimport java.io.Serializable;\npublic class Base implements Serializable {}\n",
             "b/Child.java": "package b;\nimport a.Base;\npublic class Child extends Base {}\n",
             "b/Plain.java": "package b;\npublic class Plain extends Object {}\n",
             "b/Other.java": "package b;\npublic class Other {}\n"}
    for rel, text in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text, encoding="utf-8")
    f = base.class_facts(tmp_path, {})
    assert [c for c in sorted(f) if f[c]["serializable"]] == ["a.Base", "a.MyEx", "a.SubEx", "b.Child"]
