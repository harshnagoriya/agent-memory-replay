"""Static declaration of a scenario that every method may see (no expectations, no events)."""
from __future__ import annotations

from copy import deepcopy

import yaml


def parse_dep(dep: str):
    if dep.startswith("U:"):
        return ("unit", dep[2:], frozenset())
    src, _, fields = dep.partition(":")
    return ("source", src, frozenset(fields.split(",")))


def load_scenario(path) -> dict:
    with open(path) as fh:
        return yaml.safe_load(fh)


class Spec:
    def __init__(self, sc: dict):
        self.id = sc["id"]
        self.sources = {s: dict(b["fields"]) for s, b in sc["sources"].items()}
        self.units: dict[str, dict] = {}
        self.items: dict[str, dict] = {}
        for item, body in sc["items"].items():
            self.items[item] = {"kind": body["kind"], "units": []}
            for u, ub in body["units"].items():
                uid = f"{item}.{u}"
                self.units[uid] = {"item": item, "behavior": ub["behavior"],
                                   "deps": [parse_dep(d) for d in ub["deps"]]}
                self.items[item]["units"].append(uid)
        self.assignments = deepcopy(sc["assignments"])
        self.delay = sc.get("propagation_delay", 1)
        self.lat = sc.get("deriver_latency", 1)
        self.depth = {}
        for u in self.units:
            self._depth(u)
        self.order = sorted(self.units, key=lambda u: (self.depth[u], u))   # topological
        self.rank = {u: i for i, u in enumerate(self.order)}
        self.src_index = {}                                                  # source -> [(unit, fields)]
        for u, ub in self.units.items():
            for kind, t, f in ub["deps"]:
                if kind == "source":
                    self.src_index.setdefault(t, []).append((u, f))
        self.children = {u: set() for u in self.units}                       # unit -> dependents
        for u, ub in self.units.items():
            for kind, t, _ in ub["deps"]:
                if kind == "unit":
                    self.children[t].add(u)
        # item graph: edge upstream item -> dependent item
        self.item_children = {i: set() for i in self.items}
        for u, ub in self.units.items():
            for kind, t, _ in ub["deps"]:
                if kind == "unit" and self.units[t]["item"] != ub["item"]:
                    self.item_children[self.units[t]["item"]].add(ub["item"])

    def _depth(self, u):
        if u in self.depth:
            return self.depth[u]
        d = 0
        for kind, t, _ in self.units[u]["deps"]:
            if kind == "unit":
                d = max(d, self._depth(t) + 1)
        self.depth[u] = d
        return d

    def direct_units(self, src, changed=None):
        """Units with a dependency on `src` (restricted to `changed` fields when given)."""
        return {u for u, f in self.src_index.get(src, ()) if changed is None or f & changed}

    def descendant_units(self, roots):
        out, frontier = set(), set(roots)
        while frontier:
            nxt = set()
            for u in frontier:
                nxt |= self.children[u]
            nxt -= out
            out |= nxt
            frontier = nxt
        return out

    def descendant_items(self, roots):
        out, frontier = set(), set(roots)
        while frontier:
            nxt = set()
            for i in frontier:
                nxt |= self.item_children[i]
            nxt -= out
            out |= nxt
            frontier = nxt
        return out

    def last_step(self, sc_events):
        return max((e["step"] for e in sc_events), default=0)
