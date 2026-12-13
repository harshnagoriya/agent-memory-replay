"""Canonical source store plus ground truth for scoring. Methods read `fields`, `version`, `deleted` only."""
from __future__ import annotations

from copy import deepcopy

from .deriver import ScriptedDeriver
from .oracle import Model


class World:
    def __init__(self, sc, spec, deriver=None):
        self.spec = spec
        self.deriver = deriver or ScriptedDeriver()
        self.fields = deepcopy(spec.sources)
        self.version = {s: 1 for s in spec.sources}
        self.deleted: set[str] = set()
        self.erased: set[str] = set()
        self._model = Model(sc, [])           # impact sets and generation counting
        self.hist = {u: [None, self.truth_content(u)] for u in spec.units}   # hist[u][g] = correct content of generation g

    # ground-truth content of a unit under the current sources
    def truth_content(self, uid):
        up = {}
        for kind, t, _ in self.spec.units[uid]["deps"]:
            if kind == "unit":
                up[t] = self.truth_content(t)
        return self.deriver.build(self.spec, self, uid, up)

    def apply_correct(self, step, src, version, changes):
        """Return (effective, impact set I(c)). A version at or below the current one is logged only (D6)."""
        if version <= self.version[src]:
            return False, set()
        self.version[src] = version
        self.fields[src].update(changes)
        m = self._model
        m.src_ver[src] = version
        d = m.direct(src, set(changes))
        aff = d | m.descendants(d)
        before = {u: m.gen[u] for u in aff}
        m.affect(aff, step, "correct")
        for u in aff:
            if self.spec.units[u]["behavior"] == "reconstruct" and m.state[u] == "valid":
                c = self.truth_content(u)
                if m.gen[u] > before[u]:
                    self.hist[u].append(c)
                else:
                    self.hist[u][-1] = c
        return True, aff

    def apply_delete(self, step, src, erase):
        self.deleted.add(src)
        if erase:
            self.erased.add(src)
        m = self._model
        d = m.direct(src)
        aff = d | m.descendants(d)
        m.affect(aff, step, "delete", erase=erase)
        return True, aff
