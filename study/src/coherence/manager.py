"""Component M: lineage-aware coherence manager with unit-level dependency tracking."""
from __future__ import annotations

from .engine import Engine


class CoherenceManager(Engine):
    name = "M"

    def impacted_units_correct(self, src, changed):
        d = self.spec.direct_units(src, changed)               # field-level intersection
        return d | self.spec.descendant_units(d)

    def impacted_units_delete(self, src):
        d = self.spec.direct_units(src)
        return d | self.spec.descendant_units(d)

    def on_correct(self, step, src, changed):
        affected = self.impacted_units_correct(src, set(changed))
        for u in sorted(affected, key=lambda x: (self.spec.depth[x], x)):    # upstream first
            self._apply_behavior(u, step)
        return affected

    def _apply_behavior(self, u, step):
        b = self.spec.units[u]["behavior"]
        if b == "reconstruct" and any(k == "unit" and self.state[t] in ("invalid", "historical", "erased")
                                      for k, t, _ in self.spec.units[u]["deps"]):
            self.cancel(u)                                      # D13: nothing valid to rebuild from
            self.state[u] = "invalid"
        elif b == "reconstruct":
            self.state[u] = "reconstructing"
            self.schedule(u, step + self.delay, step)
        elif b == "invalidate":
            self.cancel(u)
            self.state[u] = "invalid"
        else:
            self.cancel(u)
            self.state[u] = "historical"

    def on_delete(self, step, src, erase):
        affected = self.impacted_units_delete(src)
        for u in affected:
            self.cancel(u)
            if erase:
                self.state[u] = "erased"
                self.hist[u] = []                               # purge history: as-of reads give not_found
                self.content[u] = None
            elif self.spec.units[u]["behavior"] == "historical-only":
                self.state[u] = "historical"
            else:
                self.state[u] = "invalid"                       # cannot be rebuilt from a missing source
        return affected

    def metadata(self):
        out = {}
        for u, ub in self.spec.units.items():
            deps = []
            for kind, t, f in ub["deps"]:
                deps.append([t, self.world.version[t] if kind == "source" else self.gen[t], sorted(f)])
            out[u] = {"gen": self.gen[u], "state": self.state[u],
                      "vf": self.hist[u][-1][0] if self.hist[u] else 0,
                      "beh": ub["behavior"][0], "deps": deps}
        return out
