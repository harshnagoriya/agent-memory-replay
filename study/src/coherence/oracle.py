"""Reference oracle for scenario ground truth (SPEC.md). Not a method under test.

Timing model (SPEC D3): marking is synchronous; a reconstructed unit of dependency depth d is
ready at step + propagation_delay + deriver_latency * (d + 1).
"""
from __future__ import annotations

def parse_dep(dep):
    if dep.startswith("U:"):
        return ("unit", dep[2:], None)
    src, _, fields = dep.partition(":")
    return ("source", src, set(fields.split(",")))


class Model:
    def __init__(self, sc, errors):
        self.sc, self.errors = sc, errors
        self.sid = sc["id"]
        self.units = {f"{i}.{u}": ub for i, b in sc["items"].items() for u, ub in b["units"].items()}
        self.delay = sc.get("propagation_delay", 1)
        self.lat = sc.get("deriver_latency", 1)
        self.depth = self._depths()
        self.gen = {u: 1 for u in self.units}
        self.valid_from = {u: {1: 0} for u in self.units}   # gen -> step created
        self.state = {u: "valid" for u in self.units}        # steady state once ready
        self.ready = {u: 0 for u in self.units}              # step at which state becomes visible
        self.src_ver = {s: 1 for s in sc["sources"]}
        self.grant = {a: {"epoch": ab["grant_epoch"], "limits": dict(ab["grant"].get("limits", {})),
                          "revoked": False} for a, ab in sc["assignments"].items()}
        self.token = {a: ab["token"] for a, ab in sc["assignments"].items()}
        self.effects = {a: 0 for a in sc["assignments"]}
        self.committed = set()          # assignments with a committed result
        self.keys = set()
        self.discarded = 0
        self.installed = {u: 0 for u in self.units}

    def _depths(self):
        depth, seen = {}, set()

        def d(u):
            if u in depth:
                return depth[u]
            if u in seen:
                self.errors.append(f"{self.sid}: dependency cycle at {u}")
                return 0
            seen.add(u)
            best = 0
            for dep in self.units[u]["deps"]:
                k, t, _ = parse_dep(dep)
                if k == "unit":
                    if t not in self.units:
                        self.errors.append(f"{self.sid}: {u} depends on unknown unit {t}")
                    else:
                        best = max(best, d(t) + 1)
            seen.discard(u)
            depth[u] = best
            return best

        for u in self.units:
            d(u)
        return depth

    def direct(self, src, changed=None):
        out = set()
        for u, ub in self.units.items():
            for dep in ub["deps"]:
                k, t, f = parse_dep(dep)
                if k == "source" and t == src and (changed is None or f & changed):
                    out.add(u)
        return out

    def descendants(self, roots):
        out, frontier = set(), set(roots)
        while frontier:
            nxt = {u for u, ub in self.units.items() if u not in out
                   for dep in ub["deps"] if parse_dep(dep)[0] == "unit" and parse_dep(dep)[1] in frontier}
            out |= nxt
            frontier = nxt
        return out

    def closure_sources(self, u, acc=None):
        acc = set() if acc is None else acc
        for dep in self.units[u]["deps"]:
            k, t, _ = parse_dep(dep)
            if k == "source":
                acc.add(t)
            else:
                self.closure_sources(t, acc)
        return acc

    def affect(self, units, step, mode, erase=False):
        """mode: 'correct' or 'delete'. Apply D5/D2 rules."""
        for u in sorted(units, key=lambda x: (self.depth[x], x)):
            b = self.units[u]["behavior"]
            if mode == "correct":
                if b == "reconstruct" and any(
                        parse_dep(d)[0] == "unit" and self.state[parse_dep(d)[1]] in ("invalid", "historical", "erased")
                        for d in self.units[u]["deps"]):
                    # D13: cannot rebuild from an upstream unit that is not valid
                    self.state[u], self.ready[u] = "invalid", step
                elif b == "reconstruct":
                    in_flight = self.state[u] == "valid" and self.ready[u] > step
                    if in_flight:
                        if step >= self.ready[u] - self.lat:   # build had already started
                            self.discarded += 1
                    else:
                        self.gen[u] += 1
                        self.installed[u] += 1
                        self.valid_from[u][self.gen[u]] = step
                    self.state[u] = "valid"
                    # D14: the build starts after `delay` and after every upstream unit that is still pending
                    base = step + self.delay
                    for d in self.units[u]["deps"]:
                        k, t, _ = parse_dep(d)
                        if k == "unit" and self.state[t] == "valid" and self.ready[t] > step:
                            base = max(base, self.ready[t])
                    self.ready[u] = base + self.lat
                elif b == "invalidate":
                    self.state[u], self.ready[u] = "invalid", step
                else:
                    self.state[u], self.ready[u] = "historical", step
            else:  # delete
                if erase:
                    self.state[u] = "erased"
                elif b == "historical-only":
                    self.state[u] = "historical"
                else:
                    self.state[u] = "invalid"
                self.ready[u] = step

    def status_at(self, u, step):
        st = self.state[u]
        if st == "valid" and self.ready[u] > step:
            return "reconstructing"
        return st

    def covers(self, a, amount):
        g = self.grant[a]
        if g["revoked"]:
            return False
        m = g["limits"].get("max_amount")
        return not (m is not None and amount is not None and amount > m)


def decide(m, sc, ev, step):
    """Reference decision procedure, SPEC 3.2 (order: token, idempotency, grant, inputs)."""
    a = ev["assignment"]
    ab = sc["assignments"][a]
    reads = ev["reads"]
    if ev["token"] < m.token[a]:
        return "reject", set()
    key = ev.get("idempotency_key", f"{a}/default")
    if key in m.keys:
        return "duplicate_ignored", set()
    if not m.covers(a, ev.get("amount")):
        return "reject", set()
    stale, dead = set(), False
    for u, g in reads.items():
        st = m.status_at(u, step)
        if st in ("erased", "invalid", "historical"):
            dead = True
            stale.add(u)
        elif st == "reconstructing" or g != m.gen[u]:
            stale.add(u)
    if dead:
        return "reject", set()
    if stale:
        return ("rebase", stale) if ab.get("decomposable") else ("re_execute", set())
    at_read = ev.get("source_versions_at_read", {})
    chg = any(m.src_ver[s] > at_read.get(s, 1) for u in reads for s in m.closure_sources(u))
    epoch_advanced = m.grant[a]["epoch"] > ev["grant_epoch"]
    if ev.get("postcondition_ok", True) is False:
        return "reject", set()
    if chg or epoch_advanced:
        return "retain", set()
    return "commit", set()


