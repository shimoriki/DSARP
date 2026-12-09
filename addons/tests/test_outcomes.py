from types import SimpleNamespace as F

from dsarp_addons.outcomes import arcan_outcome, designite_outcome, designite_severity, final_label, t_label

KEEP = {"decision": "keep", "group_id": "G1", "type": "cyclic_dependency", "level": "package",
        "members": ["a.p", "a.q"]}
REC = {"group_id": "G1", "kept": 3, "patch_lines": 40, "accepted": False, "status": "removed"}
OK = {"stage": "judged", "verdict": {"accepted": True, "state": "PASS"}}


def cyc(*pkgs):
    return F(smell_type="Cyclic Dependency", component_level="package", affected_components=list(pkgs))


def test_triage_drop_is_not_applicable():
    assert final_label({**KEEP, "decision": "drop", "group_id": ""}, None, None, "removed") == "not_applicable"


def test_group_without_operations_is_no_plan():
    assert final_label(KEEP, {**REC, "kept": 0}, None, None) == "no_plan"
    assert final_label(KEEP, None, None, None) == "no_plan"


def test_patch_t_could_not_build_is_t_build_fail():
    assert final_label(KEEP, REC, None, None) == "t_build_fail"


def test_gate_failures_name_the_gate():
    assert final_label(KEEP, REC, {"stage": "build"}, None) == "build_fail"
    assert final_label(KEEP, REC, {"stage": "apply"}, None) == "gate_fail:apply"
    j = {"stage": "judged", "verdict": {"accepted": False, "state": "FAIL", "failed_gate": "behavioural"}}
    assert final_label(KEEP, REC, j, None) == "gate_fail:behavioural"


def test_tests_not_run_is_invalid_not_a_failure():
    j = {"stage": "judged", "verdict": {"accepted": False, "state": "INVALID", "failed_gate": "behavioural"}}
    assert final_label(KEEP, REC, j, None) == "invalid"


def test_accepted_patch_takes_the_detector_outcome():
    for d in ("removed", "reduced", "unchanged", "not_reproduced"):
        assert final_label(KEEP, REC, OK, d) == d
    assert final_label(KEEP, REC, OK, None) == "unconfirmed"


def test_t_label_reads_t_verdict_only():
    assert t_label(None) == "no_plan"
    assert t_label({**REC, "kept": 0}) == "no_plan"
    assert t_label(REC) == "t_rejected:removed"
    assert t_label({**REC, "accepted": True}) == "t_accepted:removed"


def test_arcan_smell_must_be_present_before():
    assert arcan_outcome(KEEP, [], [cyc("a.p", "a.q")]) == "not_reproduced"


def test_arcan_removed_reduced_unchanged():
    before = [cyc("a.p", "a.q", "a.r")]
    s = {**KEEP, "members": ["a.p", "a.q", "a.r"]}
    assert arcan_outcome(s, before, []) == "removed"
    assert arcan_outcome(s, before, [cyc("a.p", "a.q")]) == "reduced"
    assert arcan_outcome(s, before, before) == "unchanged"


def test_arcan_unknown_kind_or_missing_run_is_none():
    assert arcan_outcome({**KEEP, "type": "god_component"}, [], []) is None
    assert arcan_outcome(KEEP, None, []) is None


def row(smell, pkg, desc=""):
    return {"Smell": smell, "Package": pkg, "Description": desc}


def test_designite_package_smell():
    s = {**KEEP, "type": "god_component", "members": ["a.p"]}
    before = [row("God Component", "a.p")]
    assert designite_outcome(s, [], []) == "not_reproduced"
    assert designite_outcome(s, before, []) == "removed"
    assert designite_outcome(s, before, before) == "unchanged"


def test_designite_cycle_counts_member_packages():
    before = [row("Cyclic Dependency", "a.p"), row("Cyclic Dependency", "a.q")]
    assert designite_outcome(KEEP, before, before[:1]) == "reduced"
    assert designite_outcome(KEEP, before, []) == "removed"


def test_designite_unmapped_type_or_missing_run_is_none():
    assert designite_outcome({**KEEP, "type": "hub_like_dependency"}, [], []) is None
    assert designite_outcome(KEEP, None, []) is None


GOD = "... high number of classes. Number of classes in the component are: %d"
CYC = "... The participating components in the cycle are: %s"


def test_designite_severity_reads_the_number_designite_reports():
    s = {**KEEP, "type": "god_component", "members": ["a.p"]}
    assert designite_severity(s, [row("God Component", "a.p", GOD % 42)],
                              [row("God Component", "a.p", GOD % 40)]) == (42, 40)


def test_designite_severity_counts_listed_components_once():
    b = [row("Cyclic Dependency", "a.p", CYC % "a.p; a.q; a.r; a.p")]
    a = [row("Cyclic Dependency", "a.p", CYC % "a.p; a.q; a.p")]
    assert designite_severity({**KEEP, "members": ["a.p"]}, b, a) == (3, 2)


def test_designite_severity_after_removal_is_zero_and_missing_run_is_none():
    s = {**KEEP, "type": "god_component", "members": ["a.p"]}
    assert designite_severity(s, [row("God Component", "a.p", GOD % 42)], []) == (42, 0)
    assert designite_severity(s, None, []) is None
    assert designite_severity({**KEEP, "type": "hub_like_dependency"}, [], []) is None


def test_designite_does_not_judge_class_level_smells():
    # Designite reports cycles per package; a class cycle can never match, so Arcan must decide it
    s = {**KEEP, "level": "class", "members": ["a.p.X", "a.q.Y"]}
    rows = [row("Cyclic Dependency", "a.p", CYC % "a.p; a.q")]
    assert designite_outcome(s, rows, rows) is None
    assert designite_severity(s, rows, rows) is None
