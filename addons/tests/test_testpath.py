from dsarp_addons.testpath import fix_path, needs_designite, repair

MISPLACED = """diff --git a/src/test/java/org/apache/commons/cli/OptionTest.java b/org/apache/commons/cli/attributes/src/test/java/org/apache/commons/cli/OptionTest.java
similarity index 95%
rename from src/test/java/org/apache/commons/cli/OptionTest.java
rename to org/apache/commons/cli/attributes/src/test/java/org/apache/commons/cli/OptionTest.java
index 6fb12869..50376192 100644
--- a/src/test/java/org/apache/commons/cli/OptionTest.java
+++ b/org/apache/commons/cli/attributes/src/test/java/org/apache/commons/cli/OptionTest.java
@@ -15,1 +15,1 @@
-package org.apache.commons.cli;
+package org.apache.commons.cli.attributes;
diff --git a/src/main/java/org/apache/commons/cli/Option.java b/src/main/java/org/apache/commons/cli/Option.java
--- a/src/main/java/org/apache/commons/cli/Option.java
+++ b/src/main/java/org/apache/commons/cli/Option.java
@@ -1,1 +1,1 @@
-a
+b
"""

FIXED = "src/test/java/org/apache/commons/cli/attributes/OptionTest.java"


def test_misplaced_test_move_goes_under_the_test_source_root():
    assert fix_path("src/test/java/org/apache/commons/cli/OptionTest.java",
                    "org/apache/commons/cli/attributes/src/test/java/org/apache/commons/cli/OptionTest.java") == FIXED


def test_module_prefix_is_kept():
    assert fix_path("core/src/test/java/a/B.java", "core/a/c/src/test/java/a/B.java") == "core/src/test/java/a/c/B.java"
    assert fix_path("core/src/test/java/a/B.java", "a/c/src/test/java/a/B.java") == "core/src/test/java/a/c/B.java"


def test_correctly_placed_paths_are_left_alone():
    assert fix_path("src/main/java/a/B.java", "src/main/java/a/c/B.java") is None
    assert fix_path("pom.xml", "pom.xml") is None


def test_repair_rewrites_every_header_of_a_misplaced_file_only():
    text, n = repair(MISPLACED)
    assert n == 1
    assert "diff --git a/src/test/java/org/apache/commons/cli/OptionTest.java b/" + FIXED in text
    assert "rename to " + FIXED in text
    assert "+++ b/" + FIXED in text
    assert "attributes/src/test" not in text
    assert "+++ b/src/main/java/org/apache/commons/cli/Option.java" in text
    assert "+package org.apache.commons.cli.attributes;" in text


def test_clean_patch_is_unchanged():
    clean = MISPLACED.replace("org/apache/commons/cli/attributes/src/test/java/org/apache/commons/cli/OptionTest.java",
                              FIXED)
    assert repair(clean) == (clean, 0)


def test_accepted_plan_without_designite_after_is_retried():
    ok = {"verdict": {"accepted": True}, "designite_after": None}
    assert needs_designite(ok, d_before=[{}])
    assert not needs_designite({**ok, "designite_after": "x"}, d_before=[{}])
    assert not needs_designite({**ok, "verdict": {"accepted": False}}, d_before=[{}])
    assert not needs_designite(ok, d_before=None)          # no Designite before: nothing to compare with
