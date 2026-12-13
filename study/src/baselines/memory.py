"""Memory baselines B0 to B5 and the method registry.

B0, B1: never touch derived units. B2: fixed TTL refresh. B3: source-level, item-granularity withholding.
B4: coarse lineage (the proposed method at item granularity). B5: PACMI as published (arXiv 2610.05732).
"""
from __future__ import annotations

import random

from coherence.engine import Engine
from coherence.manager import CoherenceManager


class NoUpdate(Engine):
    """B0. Source changes are ignored by the derived store."""
    name = "B0"


class SourceOnlyUpdate(Engine):
    """B1. The canonical source record is updated (the World does that for every method) and derived
    units are left as they are. On derived-unit metrics it matches B0 by construction: no derived
    unit is ever rebuilt, and no metric reads the source store directly."""
    name = "B1"


class TTLExpiry(Engine):
    """B2 (DECISION D12). Each item expires `ttl` steps after its last build, is withheld while all of
    its units are rebuilt from current sources, then serves again. Phase of the first expiry is drawn
    per item from the seed. Upstream units in other items are read as installed (possibly stale)."""
    name = "B2"

    def __init__(self, spec, world, seed=0, ttl=10, **kw):
        super().__init__(spec, world, seed, ttl=ttl, **kw)
        self.ttl = ttl
        rng = random.Random(f"{seed}:{spec.id}:{ttl}")
        self.next_exp = {i: rng.randint(1, ttl) for i in spec.items}
        self.expired = {i: False for i in spec.items}

    def advance(self, step):
        for i, body in self.spec.items.items():
            if not self.expired[i] and step >= self.next_exp[i]:
                self.expired[i] = True
                for u in body["units"]:
                    self.schedule(u, step, step)
        super().advance(step)

    def blocks(self, upstream, uid):
        return upstream in self.tasks and self.spec.units[upstream]["item"] == self.spec.units[uid]["item"]

    def after_advance(self, step):
        for i, body in self.spec.items.items():
            if self.expired[i] and not any(u in self.tasks for u in body["units"]):
                self.expired[i] = False
                self.next_exp[i] = step + self.ttl

    def read_current(self, uid, step):
        if self.expired[self.spec.units[uid]["item"]]:
            return None
        return super().read_current(uid, step)

    def metadata(self):
        return {u: {"gen": self.gen[u], "exp": self.next_exp[self.spec.units[u]["item"]]} for u in self.spec.units}


class CoarseLineage(CoherenceManager):
    """B4 (field_aware=True) and B3 (field_aware=False). Dependencies are tracked per item, not per unit.
    Any affected item is withheld and rebuilt whole. B3 also ignores which fields changed."""
    name = "B4"

    def __init__(self, spec, world, seed=0, field_aware=True, **kw):
        super().__init__(spec, world, seed, field_aware=field_aware, **kw)
        self.field_aware = field_aware
        self.name = "B4" if field_aware else "B3"

    def _items_to_units(self, direct_units):
        items = {self.spec.units[u]["item"] for u in direct_units}
        items |= self.spec.descendant_items(items)
        return {u for i in items for u in self.spec.items[i]["units"]}

    def impacted_units_correct(self, src, changed):
        return self._items_to_units(self.spec.direct_units(src, changed if self.field_aware else None))

    def impacted_units_delete(self, src):
        return self._items_to_units(self.spec.direct_units(src))

    def read_current(self, uid, step):
        item = self.spec.units[uid]["item"]
        if all(self.state[u] == "valid" for u in self.spec.items[item]["units"]):
            return self.content[uid]
        return None

    def metadata(self):
        out = {}
        for i, body in self.spec.items.items():
            deps = sorted({(kind, t) for u in body["units"] for kind, t, _ in self.spec.units[u]["deps"]
                           if not (kind == "unit" and self.spec.units[t]["item"] == i)})
            out[i] = {"gen": max(self.gen[u] for u in body["units"]),
                      "state": "valid" if all(self.state[u] == "valid" for u in body["units"]) else "x",
                      "deps": [[t, self.world.version.get(t, 0)] for _, t in deps]}
        return out


class PACMI(Engine):
    """B5. PACMI (Wang et al., arXiv 2610.05732v1) at item granularity (guess G1).
    Four-state lattice active < needs_verification < historical_only < superseded, strongest wins.
    Direct target -> superseded. `supports` edge -> needs_verification, `used-by` edge -> historical_only (G3).
    No repair (G5). `strict=True` withholds needs_verification on current reads (G4)."""
    name = "B5"
    LATTICE = ["active", "needs_verification", "historical_only", "superseded"]
    SUPPORTS_KINDS = {"summary", "fact", "profile", "reflection", "index"}

    def __init__(self, spec, world, seed=0, strict=False, **kw):
        super().__init__(spec, world, seed, strict=strict, **kw)
        self.strict = strict
        self.name = "B5-strict" if strict else "B5"
        self.item_state = {i: "active" for i in spec.items}

    def _rank(self, s):
        return self.LATTICE.index(s)

    def _strengthen(self, item, s):
        if self._rank(s) > self._rank(self.item_state[item]):
            self.item_state[item] = s
            return True
        return False

    def _cascade(self, direct_items):
        changed = set()          # every item this cascade reaches, whether or not its state changed
        queue = []
        for i in sorted(direct_items):
            self._strengthen(i, "superseded")
            changed.add(i)
            queue.append(i)
        seen = set(queue)
        while queue:
            u = queue.pop(0)
            for v in sorted(self.spec.item_children[u]):
                s = "needs_verification" if self.spec.items[v]["kind"] in self.SUPPORTS_KINDS else "historical_only"
                self._strengthen(v, s)
                changed.add(v)
                if v not in seen:
                    seen.add(v)
                    queue.append(v)
        return {u for i in changed for u in self.spec.items[i]["units"]}

    def on_correct(self, step, src, changed):
        direct = {self.spec.units[u]["item"] for u in self.spec.direct_units(src, set(changed))}   # G2, G6
        return self._cascade(direct)

    def on_delete(self, step, src, erase):
        direct = {self.spec.units[u]["item"] for u in self.spec.direct_units(src)}                  # G7
        return self._cascade(direct)

    def read_current(self, uid, step):
        s = self.item_state[self.spec.units[uid]["item"]]
        ok = {"active"} if self.strict else {"active", "needs_verification"}
        return self.content[uid] if s in ok else None

    def status(self, uid):
        return self.item_state[self.spec.units[uid]["item"]]

    def metadata(self):
        out = {}
        for i in self.spec.items:
            edges = [[c, "supports" if self.spec.items[c]["kind"] in self.SUPPORTS_KINDS else "used-by"]
                     for c in sorted(self.spec.item_children[i])]
            out[i] = {"s": self.item_state[i], "e": edges}
        return out


_EMB = {}
_MODEL = []


def _model():
    if not _MODEL:
        from fastembed import TextEmbedding
        import os
        _MODEL.append(TextEmbedding("BAAI/bge-small-en-v1.5", threads=int(os.environ.get("EMB_THREADS", "2"))))   # MIT license
    return _MODEL[0]


def embed_many(texts):
    """Unit-norm embeddings (BAAI/bge-small-en-v1.5 via fastembed/ONNX, CPU), cached by text, batched."""
    import numpy as np
    new = [t for t in dict.fromkeys(texts) if t not in _EMB]
    if new:
        for t, v in zip(new, _model().embed(new, batch_size=64)):
            v = np.asarray(v, dtype="float32")
            _EMB[t] = v / (np.linalg.norm(v) or 1.0)
    return [_EMB[t] for t in texts]


def embed(text):
    return embed_many([text])[0]


class SimilarityInvalidation(CoherenceManager):
    """B6 (optional in the task). On a correction, mark units whose content embedding has cosine
    similarity >= theta with the changed text. No dependency traversal: a unit that depends on a marked
    unit but is not textually close stays served. Marked units follow their declared behavior."""
    name = "B6"
    EMB_BYTES = 384 * 4

    def __init__(self, spec, world, seed=0, theta=0.7, **kw):
        super().__init__(spec, world, seed, theta=theta, **kw)
        self.theta = theta
        self.name = f"B6-th{theta:g}"

    def _similar(self, text):
        q = embed(text)
        cand = [u for u in self.spec.units if self.state[u] == "valid" and self.content[u] is not None]
        vecs = embed_many([self.content[u] for u in cand])
        return {u for u, v in zip(cand, vecs) if float(v @ q) >= self.theta}

    def on_correct(self, step, src, changed):
        text = f"{src}: " + "; ".join(f"{k}={self.world.fields[src][k]}" for k in sorted(changed))
        marked = self._similar(text)
        for u in sorted(marked, key=lambda x: (self.spec.depth[x], x)):
            self._apply_behavior(u, step)
        return marked

    def on_delete(self, step, src, erase):
        text = f"{src}: " + "; ".join(f"{k}={v}" for k, v in sorted(self.world.fields[src].items()))
        marked = self._similar(text)
        for u in marked:
            self.cancel(u)
            if erase:
                self.state[u], self.hist[u], self.content[u] = "erased", [], None
            elif self.spec.units[u]["behavior"] == "historical-only":
                self.state[u] = "historical"
            else:
                self.state[u] = "invalid"
        return marked

    def metadata_bytes(self):
        mb = super().metadata_bytes()
        n = len(self.spec.units)
        mb["total"] += self.EMB_BYTES * n
        mb["per_unit"] = mb["total"] / n
        mb["per_item"] = mb["total"] / len(self.spec.items)
        return mb


def make_method(name, spec, world, seed=0):
    if name.startswith("B6-th"):
        return SimilarityInvalidation(spec, world, seed, theta=float(name[len("B6-th"):]))
    if name == "M":
        return CoherenceManager(spec, world, seed)
    if name == "B0":
        return NoUpdate(spec, world, seed)
    if name == "B1":
        return SourceOnlyUpdate(spec, world, seed)
    if name.startswith("B2-ttl"):
        return TTLExpiry(spec, world, seed, ttl=int(name[len("B2-ttl"):]))
    if name == "B3":
        return CoarseLineage(spec, world, seed, field_aware=False)
    if name == "B4":
        return CoarseLineage(spec, world, seed, field_aware=True)
    if name == "B5":
        return PACMI(spec, world, seed)
    if name == "B5-strict":
        return PACMI(spec, world, seed, strict=True)
    raise KeyError(name)


B6_METHODS = ["B6-th0.5", "B6-th0.6", "B6-th0.7", "B6-th0.8", "B6-th0.9"]
ALL_METHODS = ["B0", "B1", "B2-ttl2", "B2-ttl5", "B2-ttl10", "B2-ttl20", "B2-ttl50", "B3", "B4", "B5", "B5-strict", "M"]
