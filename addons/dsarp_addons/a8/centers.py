"""A8 centers and batches.

A center is a package SCC, a class SCC inside one package, or (for a smell near no SCC) its most connected member.
Every target joins one center; the batch scope is the center plus every package with an edge into it (ring 1),
packages up to RADIUS hops away (ring 2) and any other class with an edge into the core (scattered).
"""
from __future__ import annotations

import hashlib
from collections import defaultdict, deque
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from .targets import _member_packages, _pkg, touched

RADIUS = 2
MAX_BATCH_SMELLS = 25
MAX_PACKAGES = 30
MAX_CLASSES = 60
MAX_EDGES = 800


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def batch_id(smell_ids: List[str]) -> str:
    return "B-" + _sha(";".join(sorted(smell_ids)))


def _center(kind: str, packages: Iterable[str], classes: Iterable[str]) -> Dict[str, Any]:
    p, c = sorted(set(packages)), sorted(set(classes))
    return {"id": "C-" + _sha("%s|%s|%s" % (kind, ";".join(p), ";".join(c))), "kind": kind, "packages": p, "classes": c}


def _size(c: Dict[str, Any]) -> int:
    return len(c["packages"]) + len(c["classes"])


def _production(facts: Dict[str, Any]) -> Tuple[Set[Tuple[str, str]], Dict[str, str]]:
    """Class edges between known production classes, and class -> package."""
    pkg = {c: f["package"] for c, f in facts["classes"].items() if not f.get("test")}
    return {(a, b) for a, b in facts["edges"] if a in pkg and b in pkg and a != b}, pkg


def _sccs(nodes: Iterable[str], edges: Iterable[Tuple[str, str]]) -> List[Set[str]]:
    """Strongly connected components with 2+ nodes (iterative Tarjan: no recursion limit on big repos)."""
    succ: Dict[str, List[str]] = defaultdict(list)
    for a, b in edges:
        succ[a].append(b)
    index, low, on, stack, out, counter = {}, {}, set(), [], [], [0]
    for root in sorted(set(nodes)):
        if root in index:
            continue
        work = [(root, 0)]
        while work:
            v, i = work.pop()
            if i == 0:
                index[v] = low[v] = counter[0]
                counter[0] += 1
                stack.append(v)
                on.add(v)
            nxt = succ[v]
            if i < len(nxt):
                work.append((v, i + 1))
                w = nxt[i]
                if w not in index:
                    work.append((w, 0))
                elif w in on:
                    low[v] = min(low[v], index[w])
                continue
            if work and work[-1][0] != v:                # v finished: propagate low to its caller
                caller = work[-1][0]
                low[caller] = min(low[caller], low[v])
            if low[v] == index[v]:
                comp = set()
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.add(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    out.append(comp)
    return out


def _package_graph(edges: Set[Tuple[str, str]], pkg: Dict[str, str]) -> Set[Tuple[str, str]]:
    return {(pkg[a], pkg[b]) for a, b in edges if pkg[a] != pkg[b]}


def find_centers(facts: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Package SCCs first, then class SCCs that sit inside one package (merged per package)."""
    edges, pkg = _production(facts)
    pg = _package_graph(edges, pkg)
    out = [_center("package_scc", comp, []) for comp in _sccs({p for e in pg for p in e}, pg)]
    per_pkg: Dict[str, Set[str]] = defaultdict(set)
    for comp in _sccs(pkg, edges):
        homes = {pkg[c] for c in comp}
        if len(homes) == 1:                              # a cross-package class cycle is inside a package SCC
            per_pkg[homes.pop()] |= comp
    out += [_center("class_scc", [p], cls) for p, cls in sorted(per_pkg.items())]
    return sorted(out, key=lambda c: (c["kind"] != "package_scc", -_size(c), c["id"]))


def _undirected(pg: Set[Tuple[str, str]]) -> Dict[str, Set[str]]:
    nb: Dict[str, Set[str]] = defaultdict(set)
    for a, b in pg:
        nb[a].add(b)
        nb[b].add(a)
    return nb


def _distances(start: Set[str], nb: Dict[str, Set[str]], limit: int) -> Dict[str, int]:
    dist = {p: 0 for p in start}
    q = deque(start)
    while q:
        p = q.popleft()
        if dist[p] == limit:
            continue
        for n in nb.get(p, ()):
            if n not in dist:
                dist[n] = dist[p] + 1
                q.append(n)
    return dist


def _hub(t: Dict[str, Any], edges: Set[Tuple[str, str]], pg: Set[Tuple[str, str]]) -> Dict[str, Any]:
    degree: Dict[str, int] = defaultdict(int)
    for a, b in (pg if t["level"] == "package" else edges):
        degree[a] += 1
        degree[b] += 1
    best = max(sorted(t["member_list"]), key=lambda m: degree[m])
    if t["level"] == "package":
        return _center("hub", [best], [])
    return _center("hub", [_pkg(best)], [best])


def assign(targets: List[Dict[str, Any]], centers: List[Dict[str, Any]], facts: Dict[str, Any]
           ) -> Dict[str, List[Dict[str, Any]]]:
    """Shared member first, else the nearest SCC center within RADIUS, else the target's own hub center."""
    edges, pkg = _production(facts)
    pg = _package_graph(edges, pkg)
    nb = _undirected(pg)
    sccs = list(centers)
    out: Dict[str, List[Dict[str, Any]]] = {}
    for t in targets:
        mp, mc = _member_packages(t), set(t["member_list"])
        shared = [c for c in sccs if mp & set(c["packages"]) or mc & set(c["classes"])]
        chosen: Optional[Dict[str, Any]] = None
        if shared:
            chosen = sorted(shared, key=lambda c: (-_size(c), c["id"]))[0]
        else:
            dist = _distances(mp, nb, RADIUS)
            near = [(min(dist[p] for p in c["packages"] if p in dist), c) for c in sccs
                    if any(p in dist for p in c["packages"])]
            if near:
                chosen = sorted(near, key=lambda dc: (dc[0], -_size(dc[1]), dc[1]["id"]))[0][1]
        if chosen is None:
            chosen = _hub(t, edges, pg)
            if all(c["id"] != chosen["id"] for c in centers):
                centers.append(chosen)
        out.setdefault(chosen["id"], []).append(t)
    return out


def build_scope(center: Dict[str, Any], facts: Dict[str, Any], seed_packages: Set[str] = frozenset()
                ) -> Dict[str, Any]:
    edges, pkg = _production(facts)
    pg = _package_graph(edges, pkg)
    core = sorted(set(center["packages"]) | set(seed_packages))
    cs = set(core)
    dist = _distances(cs, _undirected(pg), RADIUS)
    to_core: Dict[str, int] = defaultdict(int)
    for a, b in edges:
        if (pkg[a] in cs) != (pkg[b] in cs):
            to_core[pkg[b] if pkg[a] in cs else pkg[a]] += 1
    ring1 = sorted(p for p, d in dist.items() if d == 1)
    ring2 = sorted(p for p, d in dist.items() if d >= 2)
    trimmed: List[str] = []
    for name, ring in (("ring2", ring2), ("ring1", ring1)):
        for p in sorted(ring, key=lambda p: (to_core[p], p)):
            if len(core) + len(ring1) + len(ring2) <= MAX_PACKAGES:
                break
            ring.remove(p)
            trimmed.append("dropped %s package %s (%d edges to core)" % (name, p, to_core[p]))
    shown_pkgs = cs | set(ring1) | set(ring2)
    core_classes = {c for c, p in pkg.items() if p in cs}
    scat_count: Dict[str, int] = defaultdict(int)
    for a, b in edges:
        for x, y in ((a, b), (b, a)):
            if y in core_classes and pkg[x] not in shown_pkgs:
                scat_count[x] += 1
    scattered = sorted(scat_count, key=lambda c: (-scat_count[c], c))
    for c in scattered[MAX_CLASSES:]:
        trimmed.append("dropped scattered class %s (%d edges to core)" % (c, scat_count[c]))
    scattered = sorted(scattered[:MAX_CLASSES])
    core_edges: Dict[str, int] = defaultdict(int)
    for a, b in edges:
        if pkg[a] in cs or pkg[b] in cs:
            core_edges[a] += 1
            core_edges[b] += 1
    classes: Dict[str, List[str]] = {}
    for p in sorted(shown_pkgs):
        members = sorted((c for c, q in pkg.items() if q == p), key=lambda c: (-core_edges[c], c))
        if len(members) > MAX_CLASSES:
            trimmed.append("package %s: showing %d of %d classes" % (p, MAX_CLASSES, len(members)))
        classes[p] = sorted(members[:MAX_CLASSES])
    shown = {c for cl in classes.values() for c in cl} | set(scattered)
    cyc_pk = set(center["packages"]) if center["kind"] == "package_scc" else set()
    cyc_cl = set(center["classes"]) if center["kind"] == "class_scc" else set()
    ed = [(a, b, (pkg[a] in cyc_pk and pkg[b] in cyc_pk) or (a in cyc_cl and b in cyc_cl))
          for a, b in edges if a in shown and b in shown]
    ed.sort(key=lambda e: (not e[2], e[0], e[1]))
    if len(ed) > MAX_EDGES:
        trimmed.append("showing %d of %d class edges (cycle-closing edges first)" % (MAX_EDGES, len(ed)))
        ed = ed[:MAX_EDGES]
    files = {c: facts["classes"][c]["file"] for c in sorted(shown)}
    return {"core": core, "ring1": ring1, "ring2": ring2, "scattered": scattered, "classes": classes,
            "edges": ed, "files": files, "trimmed": trimmed}


def _split(targets: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Batches of at most MAX_BATCH_SMELLS; targets sharing a member class always stay together."""
    groups: List[List[Dict[str, Any]]] = []
    for t in targets:
        cls = {m for m in t["member_list"]} if t["level"] != "package" else set()
        home = next((g for g in groups if cls and any(set(o["member_list"]) & cls for o in g
                                                      if o["level"] != "package")), None)
        if home is None:
            groups.append([t])
        else:
            home.append(t)
    batches: List[List[Dict[str, Any]]] = []
    for g in groups:
        if batches and len(batches[-1]) + len(g) <= MAX_BATCH_SMELLS:
            batches[-1].extend(g)
        else:
            batches.append(list(g))
    return batches


def make_batches(phase1: Dict[str, List[Dict[str, Any]]], phase2: List[Dict[str, Any]], facts: Dict[str, Any],
                 groups: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Phase 1 batches (one per applied group) first, then phase 2 by center size, largest first."""
    centers = find_centers(facts)
    by_id = {c["id"]: c for c in centers}
    known = set(_production(facts)[1].values())
    own = lambda ts: {p for t in ts for p in _member_packages(t)} & known     # a target never loses its package
    out: List[Dict[str, Any]] = []
    for g, ts in phase1.items():
        assigned = assign(ts, centers, facts)
        by_id.update({c["id"]: c for c in centers})
        cid = max(assigned, key=lambda k: (len(assigned[k]), k))
        ops = groups.get(g, [])
        scope = build_scope(by_id[cid], facts, touched(ops, [])[1] | own(ts))
        out.append({"batch": batch_id([t["smell_id"] for t in ts]), "phase": 1, "group": g, "center": by_id[cid],
                    "smells": ts, "scope": scope, "applied_ops": ops})
    assigned = assign(phase2, centers, facts)
    by_id.update({c["id"]: c for c in centers})
    for cid in sorted(assigned, key=lambda k: (-_size(by_id[k]), k)):
        for ts in _split(assigned[cid]):
            scope = build_scope(by_id[cid], facts, own(ts))
            out.append({"batch": batch_id([t["smell_id"] for t in ts]), "phase": 2, "group": None,
                        "center": by_id[cid], "smells": ts, "scope": scope, "applied_ops": []})
    return out
