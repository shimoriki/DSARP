"""Add-on A7: repair T's misplaced file moves, then judge the repaired patch with the same gates.

    py -m dsarp_addons.testpath <run root>

T writes a class moved to a new package at `<new package dir>/src/test/java/<old path>` from the repo root,
outside Maven's source roots, e.g.
    rename to org/apache/commons/cli/attributes/src/test/java/org/apache/commons/cli/OptionTest.java
Maven never compiles such files, so the moved tests vanish and our behavioural gate rejects the patch
("N tests stopped running"). A7 rewrites those targets to `<module>/src/test/java/<new package dir>/<File>`,
judges the repaired patch exactly like `dsarp_addons.judge` (results/addons/a7/), and rewrites outcomes.csv with
the repaired verdict in place of the original one. Runs after judge; T's files are only read.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Optional, Tuple

_ROOT = re.compile(r"^(.*?)src/(main|test)/java/(.*)$")
_DIFF = re.compile(r"^diff --git a/(\S+) b/(\S+)$")


def fix_path(src: str, dst: str) -> Optional[str]:
    """The target `dst` should have, or None when it already sits in the source root `src` came from."""
    s, d = _ROOT.match(src), _ROOT.match(dst)
    if not s or not d or s.group(1) == d.group(1):
        return None
    pkg = d.group(1)
    if s.group(1) and pkg.startswith(s.group(1)):       # a module-relative misplacement keeps its module once
        pkg = pkg[len(s.group(1)):]
    return "%ssrc/%s/java/%s%s" % (s.group(1), d.group(2), pkg, d.group(3).rsplit("/", 1)[-1])


def repair(text: str) -> Tuple[str, int]:
    """(patch with every misplaced target rewritten in its diff, rename and +++ headers, files fixed)."""
    out, bad, fixed, n = [], None, None, 0
    for line in text.split("\n"):
        m = _DIFF.match(line)
        if m:
            bad, fixed = m.group(2), fix_path(m.group(1), m.group(2))
            if fixed:
                n += 1
                line = "diff --git a/%s b/%s" % (m.group(1), fixed)
        elif fixed and line in ("rename to " + bad, "+++ b/" + bad):
            line = line[: -len(bad)] + fixed
        out.append(line)
    return "\n".join(out), n


def needs_designite(row, d_before) -> bool:
    """An accepted plan whose Designite after-run failed (e.g. licence server 502 -> trial cap)."""
    return d_before is not None and bool((row.get("verdict") or {}).get("accepted")) and not row.get("designite_after")


def retry_designite(out: Path, rows, path: Path, gdir, patches: Path, d_before) -> None:
    """Re-run Designite on the patched tree for accepted plans that have no after-run; rewrite `path`."""
    from .fallbacks import _designite_after
    fixed = 0
    for gid, r in rows.items():
        if needs_designite(r, d_before) and \
                _designite_after(out / "tree", str(patches / ("%s.patch" % gid)), gdir(gid)) is not None:
            r["designite_after"], fixed = str(gdir(gid) / "designite_after"), fixed + 1
    if fixed:
        path.write_text("".join(json.dumps(r, default=str) + "\n" for r in rows.values()), encoding="utf-8")
    print(path.name, "Designite after re-run:", fixed, flush=True)


def run(root: Path) -> None:
    from dsarp.tools.arcan import ArcanAdapter

    from . import designite
    from .judge import judge_one, write_outcomes
    from .outcomes import read_csv, verification

    res, out = root / "results", root / "results" / "addons"
    judged = {r["group_id"]: r for r in map(json.loads,
                                            (out / "judge.jsonl").read_text(encoding="utf-8").splitlines())}
    a7_path = out / "a7.jsonl"
    done = {}
    if a7_path.exists():
        done = {r["group_id"]: r for r in map(json.loads, a7_path.read_text(encoding="utf-8").splitlines())}
    validity = json.loads((out / "baseline_validity.json").read_text(encoding="utf-8"))
    d_before = designite.rows_from(out / "designite_before")
    if d_before is None:                                # A0's run failed (collections: licence server 502)
        d_before = designite.run(out / "tree", out / "designite_before")
        print(root.name, "Designite before re-run:", None if d_before is None else len(d_before), flush=True)
    groups = {g["group_id"]: g for g in read_csv(res / "triage" / "groups.csv")}
    base = tests = None
    for gid, j in judged.items():
        if gid in done or (j.get("verdict") or {}).get("accepted"):
            continue
        text, n = repair((res / "verify" / gid / "plan.patch").read_text(encoding="utf-8", errors="replace"))
        if not n:
            continue
        if base is None:                                # judge's cached baseline, only when a patch needs it
            from dsarp.experiments.large_cycle import _baseline_tests
            from dsarp.experiments.scc_dissolve import prepare
            base, tests = prepare(out / "tree", out), _baseline_tests(out / "tree", out)
        patch = out / "a7" / gid / "plan.patch"
        patch.parent.mkdir(parents=True, exist_ok=True)
        patch.write_text(text, encoding="utf-8", newline="\n")
        pkgs = json.loads((groups.get(gid) or {}).get("packages") or "[]")
        row = judge_one(out / "tree", patch, gid, pkgs, base, tests, out / "a7" / gid / "g", out / "a7patches",
                        d_before, validity.get("invalid"))
        row["repaired"] = n
        done[gid] = row
        with a7_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")
        print(root.name, gid, "A7 repaired", n, row["stage"], (row["verdict"] or {}).get("state"),
              (row["verdict"] or {}).get("failed_gate"), flush=True)
    retry_designite(out, judged, out / "judge.jsonl", lambda g: out / "g" / g, out / "patches", d_before)
    retry_designite(out, done, a7_path, lambda g: out / "a7" / g / "g", out / "a7patches", d_before)
    # A repaired verdict replaces the original one; the original stays in judge.jsonl.
    write_outcomes(res, verification(res), {**judged, **done},
                   ArcanAdapter().import_findings(out / "arcan_before" / "arcan"), d_before)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
