"""A written plan.patch must apply to a clean checkout on every platform.

Tika on Windows: Path.write_text turned every "\n" of the diff into "\r\n", `git apply --check` then failed on the
clean working copy, and every verified plan read "the patch does not apply to a clean checkout" (not accepted)."""

from pathlib import Path

from dsarp.verify.workspace import Workspace, write_patch

PROJECT = Path(__file__).parent / "fixtures" / "javaproj"


def test_written_patch_applies_to_clean_copy(tmp_path):
    with Workspace(PROJECT, tmp_path / "ws") as ws:
        f = ws.path / "core/src/main/java/com/acme/util/Unused.java"
        f.write_text(f.read_text() + "\n// edit\n")
        patch = tmp_path / "plan.patch"
        write_patch(patch, ws.diff())
        ws.reset()
        assert b"\r\n" not in patch.read_bytes()
        assert ws.apply_check(patch)
