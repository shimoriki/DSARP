from dsarp_addons.designite import rows_from

HEAD = "Project,Package,Smell,Description\n"


def test_rows_from_reads_architecture_smells(tmp_path):
    (tmp_path / "ArchitectureSmells.csv").write_text(HEAD + "p,a.b,God Component,x\n", encoding="utf-8")
    assert rows_from(tmp_path) == [{"Project": "p", "Package": "a.b", "Smell": "God Component", "Description": "x"}]


def test_trial_capped_run_is_none_not_zero_smells(tmp_path):
    (tmp_path / "ArchitectureSmells.csv").write_text(HEAD, encoding="utf-8")
    (tmp_path / "DesigniteLog01.txt").write_text(
        "The trial version allows you to analyze an application lesser than 50000 lines of code in size.",
        encoding="utf-8")
    assert rows_from(tmp_path) is None


def test_missing_output_is_none(tmp_path):
    assert rows_from(tmp_path) is None
