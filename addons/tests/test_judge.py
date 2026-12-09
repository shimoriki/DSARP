from dsarp_addons.judge import baseline_validity


def test_full_suite_baseline_is_valid():
    assert baseline_validity({"tests_run": 120, "partial": False}) is None


def test_partial_or_missing_suite_blocks_acceptance():
    assert "partial" in baseline_validity({"tests_run": 120, "partial": True, "skipped_modules": ["core"]})
    assert baseline_validity({"tests_run": 0}) == "baseline test suite did not run"
    assert baseline_validity({}) == "baseline test suite did not run"


def test_surefire_reports_prove_the_suite_ran_without_console_counts():
    # io: Maven printed no "Tests run:" lines, but surefire wrote 6,437 per-test results
    assert baseline_validity({"tests_run": None, "outcomes": {"a.T#t": "passed"}, "partial": False}) is None
    assert baseline_validity({"tests_run": None, "outcomes": {}}) == "baseline test suite did not run"
