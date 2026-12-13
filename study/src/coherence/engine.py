"""Shared machinery: installed unit state, a build queue with simulated time, and bookkeeping.

Every method (proposed and baselines) derives from `Engine`, so all of them pay the same
deriver latency and use the same deriver. They differ only in which units they mark and rebuild.
"""
from __future__ import annotations

import json
from collections import Counter


class Task:
    __slots__ = ("uid", "earliest", "trigger", "started", "finish", "result")

    def __init__(self, uid, earliest, trigger):
        self.uid, self.earliest, self.trigger = uid, earliest, trigger
        self.started = self.finish = self.result = None


class Engine:
    name = "engine"

    def __init__(self, spec, world, seed=0, **params):
        self.spec, self.world, self.seed, self.params = spec, world, seed, params
        self.lat, self.delay = spec.lat, spec.delay
        self.deriver = world.deriver                 # agent mode swaps in an LLM deriver
        self.state = {u: "valid" for u in spec.units}
        self.gen = {u: 1 for u in spec.units}
        self.content = {u: world.truth_content(u) for u in spec.units}      # initial build is correct
        self.hist = {u: [(0, self.content[u])] for u in spec.units}           # (valid_from, content)
        self.tasks: dict[str, Task] = {}
        self.install_step: dict[str, int] = {}
        self.stats = Counter()

    # ---- build queue -------------------------------------------------------------------
    def schedule(self, uid, earliest, trigger):
        old = self.tasks.get(uid)
        if old is not None and old.started is not None:
            self.stats["discarded"] += 1
        self.tasks[uid] = Task(uid, earliest, trigger)

    def cancel(self, uid):
        t = self.tasks.pop(uid, None)
        if t is not None and t.started is not None:
            self.stats["discarded"] += 1

    def blocks(self, upstream, uid):
        """True if a pending build of `upstream` must finish before `uid` may start."""
        return upstream in self.tasks

    def upstream_content(self, uid):
        up = {}
        for kind, t, _ in self.spec.units[uid]["deps"]:
            if kind == "unit":
                up[t] = self.content[t] if self.state[t] == "valid" else None
        return up

    def advance(self, step):
        changed = True
        while changed:
            changed = False
            if not self.tasks:
                break
            order = sorted(self.tasks, key=self.spec.rank.__getitem__)
            for uid in order:                                # install finished builds
                t = self.tasks.get(uid)
                if t and t.started is not None and t.finish <= step:
                    self._install(t)
                    del self.tasks[uid]
                    changed = True
            for uid in order:                                # start eligible builds
                t = self.tasks.get(uid)
                if not t or t.started is not None or t.earliest > step:
                    continue
                if any(k == "unit" and self.blocks(tg, uid) for k, tg, _ in self.spec.units[uid]["deps"]):
                    continue
                t.started, t.finish = step, step + self.lat
                t.result = self.deriver.build(self.spec, self.world, uid, self.upstream_content(uid))
                self.stats["deriver_calls"] += 1
                changed = True
        self.after_advance(step)

    def after_advance(self, step):
        pass

    def _install(self, t):
        if t.result is None:
            self.state[t.uid] = "invalid"                    # input gone, cannot rebuild
            return
        self.gen[t.uid] += 1
        self.content[t.uid] = t.result
        self.hist[t.uid].append((t.trigger, t.result))
        self.install_step[t.uid] = t.finish
        self.state[t.uid] = "valid"
        self.stats["rebuilt"] += 1
        self.on_installed(t.uid)

    def on_installed(self, uid):
        pass

    # ---- reads ---------------------------------------------------------------------------
    def read_current(self, uid, step):
        return self.content[uid] if self.state[uid] == "valid" else None

    def read_as_of(self, uid, t):
        if self.state[uid] == "erased":
            return None
        best = None
        for vf, c in self.hist[uid]:
            if vf <= t:
                best = c
        return best

    def status(self, uid):
        return self.state[uid]

    # ---- events (default: ignore) ---------------------------------------------------------
    def on_correct(self, step, src, changed):
        return set()

    def on_delete(self, step, src, erase):
        return set()

    # ---- metadata for the overhead metric ---------------------------------------------------
    def metadata(self):
        return {u: {"gen": self.gen[u]} for u in self.spec.units}

    def metadata_bytes(self):
        md = self.metadata()
        total = len(json.dumps(md, sort_keys=True, separators=(",", ":")).encode())
        return {"total": total, "per_unit": total / len(self.spec.units),
                "per_item": total / len(self.spec.items)}
