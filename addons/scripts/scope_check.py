"""Does a patch stay inside an A8 plan's scope contract?

    py scripts/scope_check.py <plan.json> <patch>     # exit 1 and one line per violation when it does not

The contract (plan.json "scope_contract") lists the production files the plan may edit, the test files it may
update mechanically, and the new files it may create (a '*' in a new-file pattern matches one file name).
"""
from __future__ import annotations

import fnmatch
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

HEADER = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def _flush(cur: Dict[str, str]) -> List[Tuple[str, str]]:
    if cur["kind"] == "rename":
        return [("deleted", cur["a"]), ("new", cur["b"])]
    return [(cur["kind"], cur["a"] if cur["kind"] == "deleted" else cur["b"])]


def _changes(patch: Path) -> List[Tuple[str, str]]:
    """(kind, path) per file of a git patch: kind is "new", "deleted" or "edit"; a rename is a delete and a new."""
    out: List[Tuple[str, str]] = []
    cur: Optional[Dict[str, str]] = None
    for line in patch.read_text(encoding="utf-8", errors="replace").splitlines():
        m = HEADER.match(line)
        if m:
            if cur:
                out += _flush(cur)
            cur = {"a": m.group(1), "b": m.group(2), "kind": "edit"}
        elif cur is not None:
            if line.startswith("new file mode"):
                cur["kind"] = "new"
            elif line.startswith("deleted file mode"):
                cur["kind"] = "deleted"
            elif line.startswith(("rename from ", "copy from ")):
                cur["kind"] = "rename"
    if cur:
        out += _flush(cur)
    return out


def _is_test(path: str) -> bool:
    return "/test/" in "/" + path or path.endswith("Test.java")


def scope_violations(plan: Dict, patch: Path) -> List[str]:
    c = plan["scope_contract"]
    files, tests, new = set(c.get("files", [])), set(c.get("test_files", [])), c.get("new_files", [])
    out = []
    for kind, path in _changes(Path(patch)):
        if kind == "new":
            if not any(fnmatch.fnmatchcase(path, p) and path.count("/") == p.count("/") for p in new):
                out.append("creates a file outside the plan: %s" % path)
        elif path not in files and path not in tests:
            verb = "deletes" if kind == "deleted" else "edits"
            out.append("%s a %sfile outside the plan: %s" % (verb, "test " if _is_test(path) else "", path))
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    if len(a) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    v = scope_violations(json.loads(Path(a[0]).read_text(encoding="utf-8")), Path(a[1]))
    for line in v:
        print(line)
    return 1 if v else 0


if __name__ == "__main__":
    sys.exit(main())
