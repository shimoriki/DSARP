"""A8 targets: which smells get planned, which are listed as dropped, and the phase 1 / phase 2 split."""
import csv
import json
from pathlib import Path

from dsarp_addons.a8 import targets as tg

COLS = ["smell_id", "tool", "type", "level", "severity", "decision", "reason", "members", "group_id",
        "t_label", "t_why", "final_label", "failed_gate", "arcan", "designite"]


def _row(sid, members, decision="keep", final="no_plan", level="package", typ="cyclic_dependency", reason=""):
    return {"smell_id": sid, "tool": "arcan", "type": typ, "level": level, "severity": "", "decision": decision,
            "reason": reason, "members": json.dumps(members), "group_id": "", "t_label": "", "t_why": "",
            "final_label": final, "failed_gate": "", "arcan": "", "designite": ""}


def _write_csv(path: Path, rows, cols=COLS):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def _results(tmp: Path) -> Path:
    res = tmp / "results"
    _write_csv(res / "addons" / "outcomes.csv", [
        _row("s1", ["a", "b"]),
        _row("s2", ["c"], final="removed"),
        _row("s3", ["d"]),
        _row("s4", ["e"], decision="drop", final="not_applicable", reason="test code only"),
    ])
    (res / "addons" / "o_fallback.jsonl").write_text(
        json.dumps({"key": "s3", "accepted": True, "final": "reduced"}) + "\n", encoding="utf-8")
    return res


def test_targeted_excludes_success_and_a5_solved(tmp_path):
    targets, dropped = tg.load_targets(_results(tmp_path), all_smells=False)
    assert [t["smell_id"] for t in targets] == ["s1"]
    assert targets[0]["member_list"] == ["a", "b"]
    assert dropped == [{"smell_id": "s4", "type": "cyclic_dependency", "reason": "test code only"}]


def test_all_mode_keeps_every_keep_row(tmp_path):
    targets, dropped = tg.load_targets(_results(tmp_path), all_smells=True)
    assert [t["smell_id"] for t in targets] == ["s1", "s2", "s3"]
    assert [d["smell_id"] for d in dropped] == ["s4"]


def test_all_mode_without_outcomes_reads_triage(tmp_path):
    res = tmp_path / "results"
    cols = ["smell_id", "tool", "type", "level", "severity", "decision", "reason", "members", "group_id"]
    _write_csv(res / "triage" / "smells_triaged.csv",
               [{k: v for k, v in _row("t1", ["x"]).items() if k in cols},
                {k: v for k, v in _row("t2", ["y"], decision="drop", reason="not reproduced").items() if k in cols}],
               cols)
    targets, dropped = tg.load_targets(res, all_smells=True)
    assert [t["smell_id"] for t in targets] == ["t1"] and targets[0]["member_list"] == ["x"]
    assert dropped[0]["reason"] == "not reproduced"


def test_applied_groups(tmp_path):
    res = tmp_path / "results"
    (res / "combined").mkdir(parents=True)
    (res / "combined" / "combined.json").write_text(json.dumps({"selected": ["G-1", "G-2"]}), encoding="utf-8")
    ops = [{"op": "move_class", "class": "a.X", "from_package": "a", "to_package": "b"}]
    (res / "combined" / "operations.json").write_text(json.dumps(ops), encoding="utf-8")
    assert tg.applied_groups(res) == {"G-1+G-2": ops}
    assert tg.applied_groups(tmp_path / "none") == {}


def test_touched_reads_ops_and_patch_paths(tmp_path):
    p = tmp_path / "plan.patch"
    p.write_text("diff --git a/src/main/java/q/r/Z.java b/src/main/java/q/r/Z.java\n"
                 "--- a/src/main/java/q/r/Z.java\n+++ b/src/main/java/q/r/Z.java\n", encoding="utf-8")
    ops = [{"op": "move_class", "class": "a.X", "from_package": "a", "to_package": "b"},
           {"op": "move_member", "members": ["c.K#m()"], "from_class": "c.K", "to_class": "d.L"}]
    classes, packages = tg.touched(ops, [p])
    assert classes == {"a.X", "c.K", "d.L"}
    assert packages == {"a", "b", "c", "d", "q.r"}


def test_phase_split(tmp_path):
    ops = [{"op": "move_class", "class": "a.X", "from_package": "a", "to_package": "b"}]
    t_hit = {"smell_id": "h", "level": "package", "member_list": ["b", "z"]}
    t_cls = {"smell_id": "c", "level": "class", "member_list": ["a.X", "q.Y"]}
    t_off = {"smell_id": "o", "level": "package", "member_list": ["far"]}
    phase1, phase2 = tg.split_phases([t_hit, t_cls, t_off], {"G-1": ops}, [])
    assert {k: [t["smell_id"] for t in v] for k, v in phase1.items()} == {"G-1": ["h", "c"]}
    assert [t["smell_id"] for t in phase2] == ["o"]
