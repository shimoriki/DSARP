from dsarp_addons.fallbacks import move_ops


def test_only_pure_move_plans_get_facades():
    mv = {"op": "move_class", "class": "a.p.X", "to_package": "a.q"}
    assert move_ops([mv]) == [["a.p.X", "a.q"]]
    assert move_ops([mv, {"op": "extract_interface", "element": "a.p.Y"}]) is None
    assert move_ops([]) is None


def test_designite_after_clears_a_read_only_leftover_copy(tmp_path, monkeypatch):
    import os, stat, subprocess
    from dsarp_addons import designite, fallbacks
    leftover = tmp_path / "dcopy" / ".git" / "objects"
    leftover.mkdir(parents=True)
    pack = leftover / "pack.idx"                     # git object files are read-only on Windows
    pack.write_text("x")
    os.chmod(pack, stat.S_IREAD)
    cloned = []

    def fake_run(cmd, **kw):
        if cmd[:2] == ["git", "clone"]:
            assert not (tmp_path / "dcopy").exists(), "stale copy left in place"
            cloned.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(fallbacks.subprocess, "run", fake_run)
    monkeypatch.setattr(designite, "run", lambda tree, out: [])
    assert fallbacks._designite_after(tmp_path / "tree", "p.patch", tmp_path) == []
    assert cloned
