"""A8 validation: each step of a model plan is checked against the code of the base tree.

A step is "valid", "invalid" (removed from the executable plan, reasons recorded) or "out_of_scope" (it touches a
file outside the batch scope: kept for human review, not executable). Claims about dependencies are checked
against the class graph; the plan's effect on each smell is predicted on the package graph.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .centers import _production, _sccs

OPS = {
    "move_class": ("class", "from_package", "to_package"),
    "move_member": ("members", "from_class", "to_class"),
    "extract_interface": ("client", "provider", "methods", "interface_package"),
    "remove_unused_import": ("class", "import"),
    "delete_member": ("member", "owner"),
}
OP_CLASSES = {"move_class": ("class",), "move_member": ("from_class", "to_class"),
              "extract_interface": ("client", "provider"), "remove_unused_import": ("class",),
              "delete_member": ("owner",)}
CYCLE_TYPES = ("cyclic_dependency",)


def parse(answer: str) -> Optional[List[Dict[str, Any]]]:
    """The plans in the model's answer; [] for {"plans": []}; None when the answer is not the JSON asked for."""
    text = re.sub(r"<think>.*?</think>", "", answer or "", flags=re.S)
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", text):                 # the first JSON object holding "plans", prose around it
        try:
            data, _ = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("plans"), list):
            return [p for p in data["plans"] if isinstance(p, dict)]
    return None


def _strs(v: Any) -> Optional[List[str]]:
    """v as a list of strings ([] for None); None when it is anything else."""
    if v is None:
        return []
    return v if isinstance(v, list) and all(isinstance(x, str) for x in v) else None


def _pkg(c: str) -> str:
    return c.rsplit(".", 1)[0]


def _edge_pair(e: str) -> Optional[Tuple[str, str]]:
    parts = [x.strip() for x in str(e).split("->")]
    return (parts[0], parts[1]) if len(parts) == 2 and all(parts) else None


def _member(m: str) -> Tuple[str, str]:
    cls, _, rest = str(m).partition("#")
    return cls, rest.split("(", 1)[0]


def _callers(owner: str, name: str, facts: Dict[str, Any], tree: Path) -> List[str]:
    out = []
    for a, b in sorted(facts["edges"]):
        if b == owner and a in facts["classes"]:
            src = tree / facts["classes"][a]["file"]
            if src.exists() and re.search(r"\b%s\s*\(" % re.escape(name), src.read_text(encoding="utf-8", errors="replace")):
                out.append(a)
    return out


def _new_package(p: str, packages: Set[str], notes: List[str]) -> bool:
    """A package that does not exist yet but whose parent does: splitting a package into a subpackage."""
    if "." in p and p.rsplit(".", 1)[0] in packages:
        notes.append("creates new package %s" % p)
        return True
    return False


def _check_op(op: Dict[str, Any], facts: Dict[str, Any], classes: Set[str], packages: Set[str],
              tree: Optional[Path], notes: Optional[List[str]] = None) -> List[str]:
    notes = [] if notes is None else notes
    name = op.get("op")
    if name not in OPS:
        return ["unknown tool operation %r" % name]
    if set(op) - {"op"} != set(OPS[name]):
        return ["op keys must be %s" % ", ".join(("op",) + OPS[name])]
    for k in OPS[name]:
        listy = k in ("members", "methods")
        if not (isinstance(op[k], str) or (listy and _strs(op[k]) is not None)):
            return ["op %s must be %s" % (k, "a string or a list of strings" if listy else "a string")]
    fc = facts["classes"]
    bad = ["unknown class %s" % op[k] for k in OP_CLASSES[name] if op[k] not in classes]
    if bad:
        return bad
    why = []
    if name == "move_class":
        c = op["class"]
        if c in fc and fc[c]["package"] != op["from_package"]:
            why.append("%s is in %s, not %s" % (c, fc[c]["package"], op["from_package"]))
        if op["to_package"] not in packages and not _new_package(op["to_package"], packages, notes):
            why.append("unknown package %s" % op["to_package"])
        if fc.get(c, {}).get("serializable"):
            why.append("%s is Serializable: moving it changes its serialized form" % c)
        if fc.get(c, {}).get("reflective"):
            why.append("%s is loaded by name (reflection or ServiceLoader)" % c)
    elif name == "move_member":
        ms = op["members"] if isinstance(op["members"], list) else [op["members"]]
        for m in ms:
            cls, n = _member(m)
            if cls != op["from_class"] or n not in fc.get(cls, {}).get("methods", []):
                why.append("unknown member %s" % m)
    elif name == "extract_interface":
        for m in op["methods"] if isinstance(op["methods"], list) else [op["methods"]]:
            cls, n = _member(m)
            if cls != op["provider"] or n not in fc.get(cls, {}).get("methods", []):
                why.append("unknown method %s" % m)
        if op["interface_package"] not in packages and not _new_package(op["interface_package"], packages, notes):
            why.append("unknown package %s" % op["interface_package"])
    elif name == "remove_unused_import":
        if op["import"] not in fc.get(op["class"], {}).get("unused_imports", []):
            why.append("%s is not an unused import of %s" % (op["import"], op["class"]))
    elif name == "delete_member":
        cls, n = _member(op["member"])
        if cls != op["owner"] or n not in fc.get(cls, {}).get("methods", []):
            why.append("unknown member %s" % op["member"])
        elif tree is None:
            why.append("cannot check the callers of %s without the source tree" % op["member"])
        else:
            callers = _callers(op["owner"], n, facts, tree)
            if callers:
                why.append("%s is called from %s" % (op["member"], ", ".join(callers)))
    return why


def validate_plan(raw: Dict[str, Any], batch: Dict[str, Any], facts: Dict[str, Any],
                  tree: Optional[Path] = None) -> Dict[str, Any]:
    fc = facts["classes"]
    files = {f["file"]: c for c, f in fc.items()}
    scope_files = set(batch["scope"]["files"].values())
    smell_ids = {t["smell_id"] for t in batch["smells"]}
    classes = {c for c, f in fc.items() if not f.get("test")}
    packages = {fc[c]["package"] for c in classes}
    status: Dict[str, str] = {}
    steps, unsupported, evidence = [], [], []
    raw_steps = raw.get("steps") if isinstance(raw.get("steps"), list) else []
    for i, st in enumerate(raw_steps):
        st = dict(st) if isinstance(st, dict) else {"raw": st}
        sid = str(st.get("id") or "s%d" % (i + 1))
        st["id"] = sid
        why: List[str] = []
        scope_why: List[str] = []
        for k in ("files", "test_files", "creates", "removes_edges", "after", "evidence", "smells"):
            if _strs(st.get(k)) is None:
                why.append("%s must be a list of strings" % k)
                st[k] = []
        kind = st.get("kind")
        for dep in st.get("after") or []:
            if status.get(dep) == "invalid":
                why.append("depends on invalid step %s" % dep)
            elif dep not in status:
                why.append("depends on unknown or later step %s" % dep)
        if kind == "tool":
            op = st.get("op") if isinstance(st.get("op"), dict) else {}
            notes: List[str] = []
            if "op" not in op and st.get("technique") in OPS:   # the model often names the op only in technique
                op = st["op"] = {"op": st["technique"], **op}
                notes.append("op name taken from technique %s" % st["technique"])
            why += _check_op(op, facts, classes, packages, tree, notes)
            for k in OP_CLASSES.get(op.get("op"), ()):
                f = fc.get(op.get(k), {}).get("file") if isinstance(op.get(k), str) else None
                if f and f not in scope_files:
                    scope_why.append("%s is outside the batch scope" % f)
        elif kind == "manual":
            if not st.get("technique") or not st.get("description"):
                why.append("manual step needs a technique and a description")
        else:
            why.append("kind must be tool or manual")
        for f in st.get("files") or []:
            if f not in files:
                why.append("unknown file %s" % f)
            elif fc[files[f]].get("test"):
                why.append("%s is a test file: list it in test_files" % f)
            elif f not in scope_files:
                scope_why.append("%s is outside the batch scope" % f)
        st["test_files"] = [fc[f]["file"] if f in fc and fc[f].get("test") else f   # a test class name -> its file
                            for f in st.get("test_files") or []]
        for f in st["test_files"]:
            if f not in files or not fc[files[f]].get("test"):
                why.append("test_files must be existing test files: %s" % f)
        for c in st.get("creates") or []:
            if c in fc:
                why.append("%s already exists" % c)
        for s in st.get("smells") or []:
            if s not in smell_ids:
                unsupported.append("step %s names smell %s, not in this batch" % (sid, s))
        for e in list(st.get("evidence") or []) + list(st.get("removes_edges") or []):
            pair = _edge_pair(e)
            if pair and pair in facts["edges"]:
                if e in (st.get("evidence") or []) and e not in evidence:
                    evidence.append(e)
            else:
                unsupported.append("dependency not in the code: %s" % e)
        st["removes_edges"] = [e for e in st.get("removes_edges") or [] if _edge_pair(e) in facts["edges"]]
        st["status"] = "invalid" if why else "out_of_scope" if scope_why else "valid"
        st["reasons"] = why + scope_why + (notes if kind == "tool" else [])
        if why:
            unsupported += ["step %s: %s" % (sid, w) if not w.startswith(("unknown class", "op keys")) else w
                            for w in why]
        if st["status"] != "invalid":                     # what a kept step creates exists for later steps
            for c in st.get("creates") or []:
                classes.add(c)
                packages.add(_pkg(c))
            packages.update(n.rsplit(" ", 1)[1] for n in (notes if kind == "tool" else []))
        status[sid] = st["status"]
        steps.append(st)
    prediction, novel = predict(steps, batch, facts)
    return {"steps": steps, "not_addressed": raw.get("not_addressed") or [],
            "unsupported_claims": list(dict.fromkeys(unsupported)), "evidence_used": evidence,
            "prediction": prediction, "predicted_new_cycle": novel, "edge_direction_status": "claimed",
            "limitations": [], "verification_status": "draft"}


def predict(steps: List[Dict[str, Any]], batch: Dict[str, Any], facts: Dict[str, Any]
            ) -> Tuple[Dict[str, str], bool]:
    """Per smell removed / reduced / none, and whether a new package cycle appears, on the simulated graph."""
    edges, pkg = _production(facts)
    valid = [s for s in steps if s["status"] == "valid"]
    moved: Dict[str, str] = {}
    gone: Set[Tuple[str, str]] = set()
    inverted: Set[Tuple[str, str]] = set()
    for s in valid:
        op = s.get("op") or {}
        if op.get("op") == "move_class":
            moved[op["class"]] = op["to_package"]
        elif op.get("op") == "remove_unused_import":
            gone.add((op["class"], op["import"]))
        elif op.get("op") == "extract_interface":
            inverted.add((pkg.get(op["client"], _pkg(op["client"])), op["provider"]))
        gone |= {p for p in map(_edge_pair, s.get("removes_edges") or []) if p}
    where = lambda c: moved.get(c) or pkg.get(c) or _pkg(c)
    after_edges = {(a, b) for a, b in edges if (a, b) not in gone and (where(a), b) not in inverted}
    pg_before = {(pkg[a], pkg[b]) for a, b in edges if pkg[a] != pkg[b]}
    pg_after = {(where(a), where(b)) for a, b in after_edges if where(a) != where(b)}
    pg_after |= {(where(impl), consumer) for consumer, impl in inverted if where(impl) != consumer}
    before = _sccs({p for e in pg_before for p in e}, pg_before)
    after = _sccs({p for e in pg_after for p in e}, pg_after)
    novel = any(not any(c <= b for b in before) for c in after)
    cls_before = _sccs({c for e in edges for c in e}, edges)
    cls_after = _sccs({c for e in after_edges for c in e}, after_edges)
    touched = {c for c in moved} | {c for e in gone for c in e} | {c for _, c in inverted}
    out = {}
    for t in batch["smells"]:
        members = set(t["member_list"])
        if t["type"] in CYCLE_TYPES:
            b4, af = (before, after) if t["level"] == "package" else (cls_before, cls_after)
            n0 = sum(len(c & members) for c in b4 if len(c & members) >= 2)
            n1 = sum(len(c & members) for c in af if len(c & members) >= 2)
            out[t["smell_id"]] = "removed" if n0 and not n1 else "reduced" if n1 < n0 else "none"
        else:
            mp = members if t["level"] == "package" else {_pkg(m) for m in members}
            hit = any(c in members or pkg.get(c, _pkg(c)) in mp for c in touched)
            out[t["smell_id"]] = "reduced" if hit else "none"
    return out, novel


def choose(raws: List[Dict[str, Any]], batch: Dict[str, Any], facts: Dict[str, Any], tree: Optional[Path] = None
           ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str]:
    """The first plan with a valid step, preferring plans that help a smell and never add a package cycle."""
    if not raws:
        return None, [], "model gave no plan"
    plans = [validate_plan(r, batch, facts, tree) for r in raws]
    usable = [(i, p) for i, p in enumerate(plans) if any(s["status"] == "valid" for s in p["steps"])]
    if not usable:
        return None, plans, "no valid step"
    rank = sorted(usable, key=lambda ip: (ip[1]["predicted_new_cycle"],
                                          all(v == "none" for v in ip[1]["prediction"].values()), ip[0]))
    return rank[0][1], plans, ""
