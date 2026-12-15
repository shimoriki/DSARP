"""The workbook counts an A8 plan as planned, an executed and judged A8 plan as removed, and lists A8 suggestions."""
import csv
import importlib.util
import json
from pathlib import Path

from openpyxl import load_workbook

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("build_workbook", SCRIPTS / "build_workbook.py")
wbmod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wbmod)

COLS = ["smell_id", "tool", "type", "level", "severity", "decision", "reason", "members", "group_id", "t_label",
        "t_why", "final_label", "failed_gate", "success", "decided_by", "severity_reduced", "a7_repaired"]


def _repo(tmp: Path) -> Path:
    add = tmp / "runs" / "r" / "results" / "addons"
    add.mkdir(parents=True)
    with (add / "outcomes.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for sid in ("s1", "s2"):
            w.writerow({**{k: "" for k in COLS}, "smell_id": sid, "tool": "arcan", "type": "cyclic_dependency",
                        "level": "package", "members": json.dumps(["a", "b"]), "final_label": "no_plan",
                        "success": "False", "t_label": "no_plan"})
    row = {"planner": "llm", "stage": "planned", "batch": "B-1", "verification_status": "draft"}
    (add / "llm_fallback.jsonl").write_text("".join(json.dumps({**row, "key": k}) + "\n" for k in ("s1", "s2")),
                                            encoding="utf-8")
    (add / "llm_exec.jsonl").write_text(json.dumps({"key": "s2", "batch": "B-1", "stage": "judged", "accepted": True,
                                                    "final": "removed", "verification_status": "removed"}) + "\n",
                                        encoding="utf-8")
    folder = add / "llm_plans" / "B-1" / "abcd1234"
    folder.mkdir(parents=True)
    (folder.parent / "latest.txt").write_text("abcd1234", encoding="utf-8")
    steps = [{"id": "s1", "kind": "manual", "technique": "extract class", "description": "pull X out of A",
              "files": ["src/main/java/a/A.java"], "status": "valid", "reasons": []},
             {"id": "s2", "kind": "tool", "technique": "move class", "status": "out_of_scope",
              "op": {"op": "move_class", "class": "z.Z", "from_package": "z", "to_package": "a"},
              "files": [], "reasons": ["src/main/java/z/Z.java is outside the batch scope"]},
             {"id": "s3", "kind": "tool", "technique": "move class", "status": "valid",
              "op": {"op": "move_class", "class": "b.B", "from_package": "b", "to_package": "a"}, "files": [],
              "reasons": []}]
    (folder / "plan.json").write_text(json.dumps({"batch": "B-1", "phase": 2, "smells": [{"smell_id": "s1"}],
                                                  "plan": {"steps": steps}}), encoding="utf-8")
    return tmp / "runs"


def test_workbook_counts_planned_not_removed(tmp_path, monkeypatch):
    runs = _repo(tmp_path)
    trials = tmp_path / "trials.json"
    trials.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(wbmod, "RUNS", runs)
    monkeypatch.setattr(wbmod, "REPOS", ["r"])
    monkeypatch.setattr(wbmod, "TRIALS", trials)
    out = tmp_path / "wb.xlsx"
    wbmod.main(out)
    wb = load_workbook(out)
    sm = wb["Smells"]
    head = [c.value for c in sm[1]]
    rows = {r[head.index("smell_id")]: dict(zip(head, r)) for r in sm.iter_rows(min_row=2, values_only=True)}
    assert rows["s1"]["llm_planned"] is True and rows["s1"]["final_removed"] is False
    assert rows["s1"]["removed_by"] in ("", None)
    assert rows["s2"]["final_removed"] is True and rows["s2"]["removed_by"] == "LLM"
    assert rows["s2"]["llm_planned"] is False
    assert "planned by LLM (not executed)" in [c.value for c in wb["Summary"][1]]
    plans = [r for r in wb["Plans"].iter_rows(min_row=2, values_only=True)]
    assert [r[1] for r in plans] == ["s2"]                       # a plan nobody executed is not an executed plan
    sug = wb["A8 suggestions"]
    shead = [c.value for c in sug[1]]
    srows = [dict(zip(shead, r)) for r in sug.iter_rows(min_row=2, values_only=True)]
    assert [(r["step"], r["status"]) for r in srows] == [("s1", "valid"), ("s2", "out_of_scope")]
    assert srows[0]["what to do"] == "pull X out of A" and "outside the batch scope" in srows[1]["reasons"]
