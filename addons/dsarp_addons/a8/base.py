"""A8 base state: the clean tree plus the patches the pipeline applied, and the facts plans are checked against.

A base tree is never deleted or rebuilt in place: a different patch list gets a sibling folder.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from dsarp.experiments.t_trials import lf_patch

TYPE_DECL = re.compile(r"^((?:(?:public|protected|private|abstract|final|static|sealed|non-sealed|strictfp)\s+)*)"
                       r"(class|interface|enum|record|@interface)\s+(\w+)", re.M)
FOR_NAME = re.compile(r"(?:Class\.forName|loadClass)\(\s*\"([\w.$]+)\"")
IMPORT = re.compile(r"^import\s+([\w.]+)\s*;", re.M)
METHOD = re.compile(r"^[ \t]+(?:@\w+\s+)*(?:[\w<>\[\],.?]+\s+)+(\w+)\s*\([^;{}]*\)\s*(?:throws\s+[\w.,\s]+)?[{;]", re.M)
NOT_METHOD = {"if", "for", "while", "switch", "catch", "return", "new", "else", "throw", "synchronized", "try"}


def _jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def applied_patches(results: Path) -> Tuple[List[Path], List[str]]:
    """The patches the pipeline applied, in order: T's combined patch, then accepted A7 repairs."""
    patches, notes = [], []
    combined = results / "combined"
    selected = []
    if (combined / "combined.json").exists():
        selected = json.loads((combined / "combined.json").read_text(encoding="utf-8")).get("selected") or []
    if selected and (combined / "plan.patch").exists():
        patches.append(combined / "plan.patch")
    add = results / "addons"
    for r in _jsonl(add / "a7.jsonl"):
        if not (r.get("verdict") or {}).get("accepted"):
            continue
        gid = r["group_id"]
        p = add / "a7" / gid / "plan.patch"
        if gid in selected:
            notes.append("A7 repair of %s not applied: T's combined patch already holds that group" % gid)
        elif p.exists():
            patches.append(p)
        else:
            notes.append("A7 repair of %s accepted but %s is missing" % (gid, p))
    for r in _jsonl(add / "facades.jsonl"):
        if r.get("accepted"):
            notes.append("A4 facade for %s accepted but its patch is not stored; not applied"
                         % (r.get("group_id") or r.get("key")))
    return patches, notes


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _matches(tree: Path, shas: List[str]) -> bool:
    meta = tree / ".a8_base.json"
    return meta.exists() and json.loads(meta.read_text(encoding="utf-8")).get("sha256") == shas


def build_base_tree(clean: Path, patches: List[Path], dest: Path, notes: List[str]) -> Path:
    """A copy of `clean` with `patches` applied in order; reused when it already holds exactly these patches."""
    shas = [_sha(p) for p in patches]
    target = dest
    if dest.exists() and not _matches(dest, shas):
        target = dest.with_name("%s-%s" % (dest.name, hashlib.sha1("".join(shas).encode()).hexdigest()[:8]))
    if target.exists():
        if _matches(target, shas):
            return target
        raise RuntimeError("%s exists without a matching .a8_base.json; move it away by hand" % target)
    tmp = target.with_name(target.name + ".tmp")
    if tmp.exists():                                    # our own half-built scratch from a crashed run
        shutil.rmtree(tmp)
    shutil.copytree(clean, tmp, ignore=shutil.ignore_patterns(".git", "target"))
    subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
    with tempfile.TemporaryDirectory(prefix="a8patch-") as scratch:
        for i, p in enumerate(patches):
            lf = lf_patch(p, Path(scratch) / str(i))
            r = subprocess.run(["git", "apply", "--whitespace=nowarn", str(lf)], cwd=tmp,
                               capture_output=True, text=True)
            if r.returncode:
                raise RuntimeError("%s (%s) does not apply: %s" % (p.name, p, r.stderr.strip()[:500]))
    (tmp / ".a8_base.json").write_text(json.dumps({"patches": [str(p) for p in patches], "sha256": shas,
                                                   "notes": notes}, indent=1), encoding="utf-8")
    tmp.rename(target)
    return target


def _is_test(rel: str) -> bool:
    return "/test/" in "/" + rel or rel.endswith("Test.java")


def class_facts(tree: Path, services: Dict[str, List[str]]) -> Dict[str, Dict[str, Any]]:
    """One fact record per top-level type of every .java file under `tree`."""
    files = [f for f in tree.rglob("*.java") if "target" not in f.relative_to(tree).parts]
    texts = {f: f.read_text(encoding="utf-8", errors="replace") for f in files}
    reflective = {c for provs in services.values() for c in provs}
    for t in texts.values():
        reflective.update(FOR_NAME.findall(t))
    out: Dict[str, Dict[str, Any]] = {}
    supers: Dict[str, str] = {}                         # fqn -> superclass, resolved to an FQN where possible
    for f, text in texts.items():
        rel = f.relative_to(tree).as_posix()
        m = re.search(r"^package\s+([\w.]+)\s*;", text, re.M)
        pkg = m.group(1) if m else ""
        types = [(mm, mm.group(3)) for mm in TYPE_DECL.finditer(text)]
        names = {n for _, n in types}
        body = IMPORT.sub("", text)
        unused = [i for i in IMPORT.findall(text) if not re.search(r"\b%s\b" % re.escape(i.rsplit(".", 1)[-1]), body)]
        methods = list(dict.fromkeys(n for n in METHOD.findall(text) if n not in NOT_METHOD and n not in names))
        for mm, name in types:
            mods, kind = mm.group(1).split(), mm.group(2)
            brace = text.find("{", mm.end())
            header = text[mm.start():brace if brace >= 0 else len(text)]
            fqn = "%s.%s" % (pkg, name) if pkg else name
            ext = re.search(r"\bextends\s+([\w.]+)", header) if kind == "class" else None
            if ext:
                sup = ext.group(1)
                imp = [i for i in IMPORT.findall(text) if i.rsplit(".", 1)[-1] == sup]
                supers[fqn] = sup if "." in sup else imp[0] if imp else ("%s.%s" % (pkg, sup) if pkg else sup)
            test = _is_test(rel)
            public = "public" in mods
            out[fqn] = {
                "package": pkg, "file": rel, "test": test, "public": public,
                "abstract": "abstract" in mods or kind in ("interface", "@interface"),
                # shortcut: Serializable only when declared on the type itself, not inherited from a supertype
                "serializable": bool(re.search(r"\b(Serializable|Externalizable)\b", header)),
                "reflective": fqn in reflective,
                # shortcut: text scan, no external-usage data; upgrade with japicmp or T's model
                "api": public and not test and ".internal" not in "." + pkg and ".impl" not in "." + pkg,
                "lines": text.count("\n") + 1,
                "unused_imports": unused, "methods": methods,
            }
    # inherited Serializable: a repo superclass that is, or a JDK Throwable (shortcut: by name, not by class file)
    changed = True
    while changed:
        changed = False
        for c, sup in supers.items():
            if out[c]["serializable"]:
                continue
            simple = sup.rsplit(".", 1)[-1]
            if (out.get(sup, {}).get("serializable")
                    or (sup not in out and re.fullmatch(r"Throwable|\w*(Exception|Error)", simple))):
                out[c]["serializable"] = changed = True
    return out


def load_facts(tree: Path, work: Path) -> Dict[str, Any]:
    """Class edges (jdeps, via the gates' cached `prepare`), service providers and class facts on `tree`."""
    from dsarp.experiments.scc_dissolve import prepare
    from dsarp.refactoring.scc_planner import top_level_edges
    work.mkdir(parents=True, exist_ok=True)
    data = prepare(tree, work)
    services = data.get("services") or {}
    return {"edges": top_level_edges(tuple(e) for e in data["edges"]), "services": services,
            "classes": class_facts(tree, services)}
