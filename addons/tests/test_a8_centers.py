"""A8 centers: SCC and hub centers, target assignment, the wide scope around a center, batches."""
from dsarp_addons.a8 import centers as ce


def facts(edges, extra=()):
    """Synthetic facts: production classes named in `edges` (plus `extra`), package = FQN minus the class."""
    names = {c for e in edges for c in e} | set(extra)
    classes = {c: {"package": c.rsplit(".", 1)[0], "file": "src/main/java/%s.java" % c.replace(".", "/"),
                   "test": False} for c in names}
    return {"edges": set(edges), "classes": classes, "services": {}}


def target(sid, members, level="package", typ="cyclic_dependency"):
    return {"smell_id": sid, "level": level, "type": typ, "member_list": members}


CYCLE = [("a.A", "b.B"), ("b.B", "a.A")]


def test_package_scc_center():
    cs = ce.find_centers(facts(CYCLE))
    assert [(c["kind"], c["packages"]) for c in cs] == [("package_scc", ["a", "b"])]


def test_class_scc_in_one_package_merges():
    cs = ce.find_centers(facts([("p.X", "p.Y"), ("p.Y", "p.X"), ("p.Z", "p.W"), ("p.W", "p.Z")]))
    assert len(cs) == 1 and cs[0]["kind"] == "class_scc" and cs[0]["packages"] == ["p"]
    assert cs[0]["classes"] == ["p.W", "p.X", "p.Y", "p.Z"]


def test_target_assigned_by_shared_member():
    f = facts(CYCLE)
    cs = ce.find_centers(f)
    got = ce.assign([target("t", ["a", "b"])], cs, f)
    assert got == {cs[0]["id"]: [target("t", ["a", "b"])]}


def test_target_assigned_to_nearest_within_radius():
    near = facts(CYCLE + [("c.C", "b.B"), ("d.D", "c.C")])              # d - c - b: 2 hops
    cs = ce.find_centers(near)
    t = target("u", ["d"], typ="unstable_dependency")
    assert ce.assign([t], cs, near) == {cs[0]["id"]: [t]}
    far = facts(CYCLE + [("c.C", "b.B"), ("d.D", "c.C"), ("e.E", "d.D")])
    cs2 = ce.find_centers(far)
    t2 = target("u", ["e"], typ="unstable_dependency")
    got = ce.assign([t2], cs2, far)
    hub = [c for c in cs2 if c["kind"] == "hub"]
    assert len(hub) == 1 and hub[0]["packages"] == ["e"] and got == {hub[0]["id"]: [t2]}


def test_no_scc_repo_each_target_own_center():
    f = facts([("a.A", "x.X"), ("b.B", "y.Y"), ("c.C", "z.Z")])
    ts = [target("h%d" % i, [p], typ="hub_like_dependency") for i, p in enumerate("abc")]
    cs = ce.find_centers(f)
    assert cs == []
    batches = ce.make_batches({}, ts, f, {})
    assert len(batches) == 3 and {b["center"]["kind"] for b in batches} == {"hub"}


def test_scope_rings_and_scattered():
    edges = CYCLE + [("r1.R", "a.A"), ("r2.S", "r1.R"), ("f1.F", "f2.G"), ("f2.G", "f3.H"),
                     ("f3.H", "f4.I"), ("f4.I", "b.B")]
    f = facts(edges)
    s = ce.build_scope(ce.find_centers(f)[0], f)
    assert s["core"] == ["a", "b"]
    assert set(s["ring1"]) == {"r1", "f4"} and set(s["ring2"]) == {"r2", "f3"}
    assert s["scattered"] == []                       # f4 is a ring package already
    edges.append(("far.Q", "a.A"))                    # far.Q also depends on core, through no ring package
    f2 = facts(edges)
    f2_center = ce.find_centers(f2)[0]
    s2 = ce.build_scope(f2_center, f2)
    assert "far" in s2["ring1"]                       # a direct edge makes it ring 1
    edges2 = CYCLE + [("q1.Q", "q2.Q"), ("q2.Q", "q3.Q"), ("q3.Q", "a.A")]
    f3 = facts(edges2)
    with_limits = ce.build_scope(ce.find_centers(f3)[0], f3)
    assert with_limits["files"]["a.A"] == "src/main/java/a/A.java"


def test_scattered_class_outside_rings(monkeypatch):
    monkeypatch.setattr(ce, "RADIUS", 1)
    edges = CYCLE + [("m.M", "a.A"), ("n.N", "m.M"), ("n.K", "b.B")]
    f = facts(edges)
    s = ce.build_scope(ce.find_centers(f)[0], f)
    assert "n" not in s["ring1"] + s["ring2"] or s["scattered"] == []
    monkeypatch.setattr(ce, "MAX_PACKAGES", 3)       # core a, b + one ring package: n.K is then scattered
    s2 = ce.build_scope(ce.find_centers(f)[0], f)
    assert len(s2["core"] + s2["ring1"] + s2["ring2"]) == 3
    assert any(t.startswith("dropped ring1 package") for t in s2["trimmed"])
    assert s2["scattered"] and all(c.rsplit(".", 1)[0] not in s2["ring1"] for c in s2["scattered"])


def test_closes_cycle_flag():
    f = facts(CYCLE + [("r.R", "a.A")])
    s = ce.build_scope(ce.find_centers(f)[0], f)
    flags = [e[2] for e in s["edges"]]
    assert flags == sorted(flags, reverse=True)
    assert {(a, b) for a, b, c in s["edges"] if c} == set(CYCLE)
    assert ("r.R", "a.A", False) in s["edges"]


def test_trim_records_limitations(monkeypatch):
    monkeypatch.setattr(ce, "MAX_PACKAGES", 3)
    f = facts(CYCLE + [("r1.R", "a.A"), ("r2.S", "r1.R"), ("r3.T", "r1.R")])
    s = ce.build_scope(ce.find_centers(f)[0], f)
    assert s["ring1"] == ["r1"] and s["ring2"] == []
    assert sorted(t for t in s["trimmed"] if "ring2" in t) == ["dropped ring2 package r2 (0 edges to core)",
                                                              "dropped ring2 package r3 (0 edges to core)"]


def test_batch_cap_splits_oversized(monkeypatch):
    monkeypatch.setattr(ce, "MAX_BATCH_SMELLS", 25)
    f = facts(CYCLE)
    ts = [target("s%02d" % i, ["a.A", "b.B"] if i < 2 else ["a", "b"], level="class" if i < 2 else "package")
          for i in range(30)]
    batches = ce.make_batches({}, ts, f, {})
    assert sorted(len(b["smells"]) for b in batches) == [5, 25]
    together = [b for b in batches if any(t["smell_id"] == "s00" for t in b["smells"])][0]
    assert any(t["smell_id"] == "s01" for t in together["smells"])


def test_batch_id_stable():
    assert ce.batch_id(["x", "y"]) == ce.batch_id(["y", "x"])
    assert ce.batch_id(["x"]).startswith("B-") and len(ce.batch_id(["x"])) == 10


def test_phase1_batch_seeds_touched_packages():
    f = facts(CYCLE + [("t.T", "z.Z")])
    ops = [{"op": "move_class", "class": "t.T", "from_package": "t", "to_package": "a"}]
    b = ce.make_batches({"G-1": [target("p", ["a", "b"])]}, [], f, {"G-1": ops})
    assert len(b) == 1 and b[0]["phase"] == 1 and b[0]["group"] == "G-1" and b[0]["applied_ops"] == ops
    assert {"t"} <= set(b[0]["scope"]["core"])


def test_sccs_match_brute_force():
    import random
    for s in range(200):
        rnd = random.Random(s)
        nodes = [str(i) for i in range(rnd.randint(2, 12))]
        edges = {(rnd.choice(nodes), rnd.choice(nodes)) for _ in range(rnd.randint(0, 25))}
        edges = {e for e in edges if e[0] != e[1]}
        reach = {n: {n} for n in nodes}
        changed = True
        while changed:
            changed = False
            for a, b in edges:
                if reach[b] - reach[a]:
                    reach[a] |= reach[b]
                    changed = True
        brute = {frozenset(m for m in nodes if m in reach[n] and n in reach[m]) for n in nodes}
        assert {frozenset(c) for c in ce._sccs(nodes, edges)} == {c for c in brute if len(c) > 1}


def test_phase2_scope_keeps_target_packages(monkeypatch):
    """Review fix: a target 2 hops from an SCC keeps its own package even when ring trimming is needed."""
    monkeypatch.setattr(ce, "MAX_PACKAGES", 30)
    edges = CYCLE + [("a.A", "m.M"), ("m.M", "far.Z")] + [("a.A", "r%d.R" % i) for i in range(40)]
    f = facts(edges)
    b = ce.make_batches({}, [target("t", ["far"], typ="unstable_dependency")], f, {})
    assert len(b) == 1 and "far" in b[0]["scope"]["core"] and "far.Z" in b[0]["scope"]["files"]
