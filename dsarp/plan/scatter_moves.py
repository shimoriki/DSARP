"""Move Method plans for scattered functionality (added to :func:`.restructure.consolidate`).

Designite reports scattered functionality when a package has more than one method that uses classes
of two or more concern packages other than its own. :func:`.restructure.consolidate` gathers the
concern classes into one package; that is often impossible (they are widely used public API). This
planner moves the scattering *methods* instead (Move Method, in the spirit of JDeodorant's
feature-envy refactoring, Tsantalis and Chatzigeorgiou, IEEE TSE 2009): a method that uses concern
classes of packages P1 and P2 and moves into a concern class of P1 only uses one package other than
its own afterwards, so it no longer counts.

For every scattering method, the destinations are the concern classes it uses whose package leaves
fewer than two other concern packages; among them the class it uses most (member-level uses), then
the cheapest. A method moves only if the existing, verified member moves allow it:

* static methods (with the static members of their class they need, :func:`.classlevel.movable_group`);
* instance methods that take the destination as a parameter and use no state of their class
  (:func:`.classlevel.movable_instance`).

Per reporting package, the smell needs at most one scattering method left; the plans fix the cheapest
``n - 1`` movable methods of each package (``move_methods``) or only the packages where that removes
the package's share completely (``move_methods_min``). Most scattering methods in practice use the
state of their class or three and more concern packages: these plans then reduce the smell (fewer
scattering methods) without removing it, and the simulation reports exactly that.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict

from .extra import extra
from .facts import RepoFacts
from .generator import Plan


def _uses(rf: RepoFacts, m: str) -> Counter:
    """Member-level uses of production classes by method ``m``."""
    from .classlevel import index
    out: Counter = Counter()
    for _, top, _ in index(rf).member_uses.get(m, []):
        out[top] += 1
    return out


def _dest_ok(rf: RepoFacts, dest: str, names: set[str], callers: set[str]) -> bool:
    if rf.kind.get(dest) != "class" or rf.protected.get(dest) or rf.fixed(dest) or dest not in rf.prod:
        return False
    taken = {mid.split("#", 1)[1].split("(")[0] for mid, i in rf.member_info.items() if i["owner"] == dest}
    if names & taken:
        return False
    if str(rf.visibility.get(dest, "public")) != "public":
        if any(rf.package.get(u) != rf.package.get(dest) for u in callers):
            return False
    return True


def delegable(rf: RepoFacts, m: str, owner: str, dest: str) -> str | None:
    """Why method ``m`` of ``owner`` cannot move to ``dest`` keeping a delegating method, or None if it can.

    Move Method with a delegate (Fowler, *Refactoring*, Move Function, keeping the old function as a
    delegate): the body becomes a static method of ``dest`` and ``m`` stays where it is, with the same
    signature, modifiers and overriding, and only calls the new method. Callers, subclasses and the public API
    do not change. The body must not need the object: no instance field or instance method of ``owner`` (or of
    its super classes, which the model reports as members of ``owner``'s hierarchy), no nested type of
    ``owner``; from another package everything else of ``owner``'s package that it uses must be public (the
    new method cannot see package-private code there)."""
    from .classlevel import index
    info = rf.member_info.get(m)
    if info is None or info["kind"] != "method" or info.get("protected"):
        return "not a method that may change"
    name = m.split("#", 1)[1].split("(")[0]
    if name.startswith("<"):
        return "constructor or initializer"
    if rf.kind.get(owner) != "class" or rf.protected.get(owner):
        return "not in a class (interface, enum) or protected by the configuration"
    # a widely used public class may not move (rf.fixed), but it may receive a new static method: that adds to its
    # API and changes nothing that exists
    if rf.kind.get(dest) != "class" or dest not in rf.prod or rf.protected.get(dest):
        return "destination is not a production class that may change"
    if dest == owner:
        return "same class"
    ix = index(rf)
    other_pkg = rf.package.get(dest) != rf.package.get(owner)
    nested = ix.nested.get(owner, set())
    supers = _supertypes(rf, owner)
    for tgt, top, kind in ix.member_uses.get(m, []):
        if top in supers and "#" in tgt:
            return "uses a member inherited from a super class (it may need the object)"
        if top == owner:
            if "#" not in tgt:
                if tgt != owner:
                    return "uses a nested type of its class"
                continue
            if tgt in nested or tgt.split("#", 1)[0] in nested:
                return "uses a nested type of its class"
            ti = rf.member_info.get(tgt)
            if ti is None:
                continue
            if not ti["static"]:
                return "uses instance members of its class (the object's state)"
            if other_pkg and ti["visibility"] != "public":
                return f"uses {tgt.split('#', 1)[1]}, which is not public"
        elif other_pkg and rf.package.get(top) == rf.package.get(owner):
            if str(rf.visibility.get(top, "public")) != "public":
                return f"uses {top.rsplit('.', 1)[-1]}, which is not public"
            ti = rf.member_info.get(tgt)
            if ti is not None and ti["visibility"] != "public":
                return f"uses {tgt.split('#', 1)[1]}, which is not public"
    if other_pkg and str(rf.visibility.get(owner, "public")) != "public" and \
            any(top == owner for _, top, _ in ix.member_uses.get(m, [])):
        return "its class is not public"
    return None                       # a name already taken in dest: the rewriter gives the moved body another


def _supertypes(rf: RepoFacts, c: str) -> set[str]:
    """All classes and interfaces ``c`` extends or implements, transitively."""
    cache = rf.__dict__.setdefault("_supertypes_cache", {})
    if c not in cache:
        if "_parents" not in rf.__dict__:
            d = rf.model.deps
            ext = d[d["kind"].isin(["extends", "implements"])]
            par: dict[str, set[str]] = defaultdict(set)
            for a, b in zip(ext["source_type"], ext["target_type"]):
                if a != b:
                    par[a].add(b)
            rf.__dict__["_parents"] = par
        par, out, todo = rf.__dict__["_parents"], set(), [c]
        while todo:
            for b in par.get(todo.pop(), ()):
                if b not in out:
                    out.add(b)
                    todo.append(b)
        cache[c] = out
    return cache[c]


SIGNATURE_KINDS = {"param_type", "return_type", "throws", "type_arg", "type_bound"}


def stub_still_scatters(rf: RepoFacts, m: str, dest: str, concern: set[str]) -> bool:
    """The delegate keeps the method's signature: its parameter, return and exception types stay in the old
    package, and it calls ``dest``. If those use concern classes of two or more packages other than its own, the
    delegate still counts as a scattering method and nothing is gained."""
    from .classlevel import index
    own = rf.package.get(m.split("#", 1)[0])
    pk = {rf.package.get(top) for _, top, kind in index(rf).member_uses.get(m, [])
          if kind in SIGNATURE_KINDS and top in concern} | {rf.package.get(dest)}
    return len(pk - {own, None}) >= 2


def new_class_cycle(rf: RepoFacts, m: str, owner: str, dest: str) -> str | None:
    """A class or package cycle the move would create: the body makes ``dest`` use the classes the method uses,
    and the delegate makes ``owner`` use ``dest``. A class it would use that already reaches ``dest`` (directly,
    or through ``owner``) closes a new cycle, unless the two are on a cycle today; the same for their packages.
    Returns that class or package, or None."""
    import networkx as nx
    from .classlevel import index
    g = rf.__dict__.get("_class_graph_nx")
    if g is None:
        g = nx.DiGraph()
        g.add_edges_from(e for e in rf.edges if e[0] != e[1])
        rf.__dict__["_class_graph_nx"] = g
        rf.__dict__["_class_scc"] = {c: i for i, comp in enumerate(nx.strongly_connected_components(g)) for c in comp}
    scc = rf.__dict__["_class_scc"]
    if scc.get(owner) is None or scc.get(owner) != scc.get(dest):
        if dest in g and owner in g and nx.has_path(g, dest, owner):
            return owner                                   # the delegate's call closes a cycle on its own
    used = {top for _, top, _ in index(rf).member_uses.get(m, []) if top in rf.prod and top != dest}
    for t in sorted(used):
        if scc.get(t) is not None and scc.get(t) == scc.get(dest):
            continue                                       # already on a cycle with dest
        if t == owner or (t in g and dest in g and nx.has_path(g, t, dest)) or \
                (t in g and owner in g and nx.has_path(g, t, owner)):
            return t
    # the same on the package graph: the destination's package starts to use the packages of the classes the body
    # uses (and the old package uses the destination's); a package cycle is a new architectural smell
    pg = rf.__dict__.get("_package_graph_nx")
    if pg is None:
        pg = nx.DiGraph()
        pg.add_edges_from({(rf.package.get(a), rf.package.get(b)) for a, b in rf.edges
                           if rf.package.get(a) and rf.package.get(b) and rf.package.get(a) != rf.package.get(b)})
        rf.__dict__["_package_graph_nx"] = pg
        rf.__dict__["_package_scc"] = {q: i for i, comp in enumerate(nx.strongly_connected_components(pg))
                                       for q in comp}
    pscc = rf.__dict__["_package_scc"]
    dp, op_ = rf.package.get(dest), rf.package.get(owner)
    if dp != op_ and (pscc.get(op_) is None or pscc.get(op_) != pscc.get(dp)) and dp in pg and op_ in pg \
            and nx.has_path(pg, dp, op_):
        return op_                                     # the delegate's call: old package -> destination's
    for q in sorted({rf.package.get(t) for t in used} - {dp, None}):
        if pscc.get(q) is not None and pscc.get(q) == pscc.get(dp):
            continue
        if q in pg and dp in pg and nx.has_path(pg, q, dp):
            return q                                   # the body: destination's package -> q
    return None


def _delegate_op(rf: RepoFacts, m: str, owner: str, dest: str, why: str, concern: set[str] | None = None) -> dict | None:
    if delegable(rf, m, owner, dest) is not None:
        return None
    if concern is not None and stub_still_scatters(rf, m, dest, concern):
        return None
    if new_class_cycle(rf, m, owner, dest) is not None:
        return None
    from .classlevel import index
    uses_owner = sum(1 for _, top, _ in index(rf).member_uses.get(m, []) if top == owner)
    cost = round(2.5 + 0.2 * uses_owner, 3)        # no caller changes and no API change: the method stays
    return {"op": "move_member", "delegate": True, "member": m, "members": [m], "from_class": owner, "to_class": dest,
            "callers": [], "cost": cost,
            "reason": why.replace("(Move Method)", "(Move Method; the old method stays and delegates)")}


def _op(rf: RepoFacts, m: str, owner: str, dest: str, why: str) -> dict | None:
    from .classlevel import index, movable_group, movable_instance
    info = rf.member_info.get(m)
    if info is None or info["kind"] != "method":
        return None
    ix = index(rf)
    if info["static"]:
        grp = movable_group(rf, owner, {m})
        if not grp:
            return None
        members, extra_op = sorted(grp), {}
    else:
        k = movable_instance(rf, owner, m, dest)
        if k is None:
            return None
        members, extra_op = [m], {"instance": True, "param_index": {m: k}}
    callers = {a for x in members for _, a in ix.member_users.get(x, []) if a not in (owner, dest)}
    names = {x.split("#", 1)[1].split("(")[0] for x in members}
    if not _dest_ok(rf, dest, names, callers | {owner}):
        return None
    api = any(rf.member_info[x]["api"] for x in members)
    cost = round(1.5 + 0.5 * len(members) + 0.3 * len(callers) + (5.0 if api else 0.0), 3)
    return {"op": "move_member", **extra_op, "member": members[0], "members": members, "from_class": owner,
            "to_class": dest, "callers": sorted(callers), "cost": cost, "reason": why}


def move_methods(rf: RepoFacts, gid: str, methods: list[str], concern: set[str]) -> tuple[list[Plan], dict]:
    from .restructure import _plan
    t0 = time.time()
    xf = extra(rf)
    per_pkg: dict[str, list[str]] = defaultdict(list)
    spread: dict[str, set[str]] = {}
    for m in methods:
        owner = xf.method_owner.get(m)
        own = rf.package.get(owner)
        pk = {rf.package[c] for c in xf.method_targets.get(m, ()) if c in concern} - {own, None}
        if len(pk) >= 2:
            per_pkg[own].append(m)
            spread[m] = pk
    over = {p: ms for p, ms in per_pkg.items() if len(ms) > 1}
    options: dict[str, dict] = {}
    for p, ms in over.items():
        for m in ms:
            owner = xf.method_owner[m]
            uses = _uses(rf, m)
            dests = [c for c in xf.method_targets.get(m, ()) if c in concern
                     and len(spread[m] - {rf.package[c]}) < 2]
            best = None
            for c in sorted(dests, key=lambda c: (-uses.get(c, 0), c)):
                name = m.split("#", 1)[1].split("(")[0]
                why = (f"{name} uses classes of {len(spread[m])} concern packages; in "
                       f"{c.rsplit('.', 1)[-1]} it uses only one other (Move Method)")
                op = _op(rf, m, owner, c, why) or _delegate_op(rf, m, owner, c, why, concern)
                if op is not None and (best is None or op["cost"] < best["cost"]):
                    best = op
                    if uses.get(c, 0) > 0:
                        break                   # the most used destination that works
            if best is not None:
                options[m] = best
    info = {"scattering_methods": sum(len(v) for v in per_pkg.values()),
            "to_fix": sum(len(v) - 1 for v in over.values()), "movable": len(options),
            "with_delegate": sum(1 for o in options.values() if o.get("delegate"))}
    plans = []
    for name, full_only in (("move_methods", False), ("move_methods_min", True)):
        ops, moved, left = [], set(), 0
        for p in sorted(over):
            need = len(over[p]) - 1
            cands = sorted((options[m] for m in over[p] if m in options), key=lambda o: o["cost"])
            if full_only and len(cands) < need:
                left += need
                continue
            chosen = 0
            for o in cands:
                if chosen >= need:
                    break
                if moved & set(o["members"]):
                    continue
                ops.append(o)
                moved |= set(o["members"])
                chosen += 1
            left += need - chosen
        if ops and all(ops != p_.operations for p_ in plans):
            plans.append(_plan(gid, name, None, sum(o["cost"] for o in ops), float(left),
                               {"methods_moved": len(ops), "still_to_fix": left}, ops, time.time() - t0,
                               status="optimal" if left == 0 else "feasible"))
    return plans, info
