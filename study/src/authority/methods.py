"""Authority methods A0 to A4 and the A3 ablations (SPEC section 3).

All methods sit on the same memory layer (component M with its own World), so they differ only in which
checks they run and when. A4 differs in how it treats concurrent change: it defers writers behind locks.

Flags
  accept_check  grant, inputs and token are checked when a worker accepts
  fence         result token must be the latest (`EXTENSION`: fencing token)
  idem          idempotency key is enforced at commit
  grant         current grant must authorize the action at commit
  inputs        read units must be valid at the generation read (lineage-based)
  verify        postcondition is evaluated at commit
  strict_epoch  any grant-epoch change since the result started fails the commit (A3-strict)
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict

from baselines.memory import make_method
from coherence.spec import Spec
from coherence.world import World

REJECTS = {"reject", "re_execute", "rebase"}


class Authority:
    name = "A?"
    flags = dict(accept_check=False, fence=False, idem=False, grant=False, inputs=False, verify=False,
                 strict_epoch=False)
    lock_timeout = None            # A4 only

    def __init__(self, sc, seed=0, name=None, memory="M", **params):
        self.sc = sc
        self.spec = Spec(sc)
        self.world = World(sc, self.spec)
        self.memory_name = memory
        self.memory = make_method(memory, self.spec, self.world, seed)
        self.name = name or self.name
        self.params = params
        a = sc["assignments"]
        self.epoch = {k: v["grant_epoch"] for k, v in a.items()}
        self.limits = {k: dict(v["grant"].get("limits", {})) for k, v in a.items()}
        self.revoked = {k: False for k in a}
        self.token = {k: v["token"] for k, v in a.items()}
        self.commits = Counter()                     # idempotency key -> times committed
        self.effects = Counter()                     # assignment -> committed side effects
        self.keys = set()
        self.src_ver_seen = {s: 1 for s in self.spec.sources}
        self.deferral_delays = []                    # A4: steps a writer waited
        self.decision_us = []

    # ---- helpers ----------------------------------------------------------------------------
    def covers(self, a, amount):
        if self.revoked[a]:
            return False
        m = self.limits[a].get("max_amount")
        return not (m is not None and amount is not None and amount > m)

    def unit_state(self, u, step):
        """Memory's own view: (valid?, generation)."""
        return self.memory.read_current(u, step) is not None, self.memory.gen[u]

    # ---- clock ------------------------------------------------------------------------------
    def tick(self, step):
        self.memory.advance(step)

    def after_events(self, step):
        self.memory.advance(step)

    # ---- events -----------------------------------------------------------------------------
    def apply_writer(self, ev, step):
        """Apply a correction, deletion, grant change at `step`. A4 may call this later than ev['step']."""
        t = ev["type"]
        if t in ("correct", "narrow_grant") and "changes" in ev:
            eff, _ = self.world.apply_correct(step, ev["source"], ev["version"], ev["changes"])
            if eff:
                self.memory.on_correct(step, ev["source"], set(ev["changes"]))
                self.src_ver_seen[ev["source"]] = ev["version"]
        if t == "narrow_grant":
            for a in ev["assignments"]:
                self.epoch[a] += 1
                self.limits[a].update(ev["new_limits"])
        elif t == "narrow_limit":
            self.epoch[ev["assignment"]] += 1
            self.limits[ev["assignment"]].update(ev["new_limits"])
        elif t == "delete":
            self.world.apply_delete(step, ev["source"], bool(ev.get("erase")))
            self.memory.on_delete(step, ev["source"], bool(ev.get("erase")))
        elif t == "revoke_grant":
            self.epoch[ev["assignment"]] += 1
            self.revoked[ev["assignment"]] = True

    def on_event(self, ev, step, resolved=None):
        """Return a decision dict for accept/result events, else None."""
        t = ev["type"]
        if t in ("correct", "narrow_grant", "narrow_limit", "delete", "revoke_grant"):
            self.apply_writer(ev, step)
            return None
        if t == "lease_expire":
            self.token[ev["assignment"]] += 1
            return None
        t0 = time.perf_counter()
        if t == "accept_attempt":
            out = self.decide_accept(ev, step)
            rec = {"kind": "accept", "outcome": out}
        elif t == "result_arrives":
            ev = resolved or ev
            out, rebase, own = self.decide_result(ev, step)
            rec = {"kind": "result", "outcome": out, "rebase": rebase, **own}
            if out in ("commit", "retain"):
                self.commit(ev, step)
        else:
            return None
        self.decision_us.append((time.perf_counter() - t0) * 1e6)
        return rec

    # ---- decisions --------------------------------------------------------------------------
    def decide_accept(self, ev, step):
        if not self.flags["accept_check"]:
            return "accept"
        a = ev["assignment"]
        if self.revoked[a] or ev["token"] != self.token[a]:
            return "reject_at_acceptance"
        if any(not self.unit_state(u, step)[0] for u in self.spec.assignments[a]["reads"]):
            return "reject_at_acceptance"
        return "accept"

    def stale_units(self, ev, step):
        stale, dead = set(), False
        for u, g in ev["reads"].items():
            ok, gen = self.unit_state(u, step)
            st = self.memory.status(u)
            if st in ("erased", "invalid", "historical"):
                dead = True
                stale.add(u)
            elif (not ok) or g != gen:
                stale.add(u)
        return stale, dead

    def source_closure(self, u, acc=None):
        acc = set() if acc is None else acc
        for kind, t, _ in self.spec.units[u]["deps"]:
            if kind == "source":
                acc.add(t)
            else:
                self.source_closure(t, acc)
        return acc

    def decide_result(self, ev, step):
        f, a = self.flags, ev["assignment"]
        key = ev.get("idempotency_key", f"{a}/default")
        stale_own, _ = self.stale_units(ev, step)
        own = {"own_stale": bool(stale_own), "own_authorized": self.covers(a, ev.get("amount"))}
        if f["fence"] and ev["token"] < self.token[a]:
            return "reject", set(), own
        if f["idem"] and key in self.keys:
            return "duplicate_ignored", set(), own
        if f["grant"]:
            if f["strict_epoch"] and ev["grant_epoch"] != self.epoch[a]:
                return "reject", set(), own
            if not self.covers(a, ev.get("amount")):
                return "reject", set(), own
        chg = epoch_adv = False
        if f["inputs"]:
            stale, dead = self.stale_units(ev, step)
            if dead:
                return "reject", set(), own
            if stale:
                if self.spec.assignments[a].get("decomposable"):
                    return "rebase", stale, own
                return "re_execute", set(), own
            at_read = ev.get("source_versions_at_read", {})
            chg = any(self.world.version[s] > at_read.get(s, 1) for u in ev["reads"] for s in self.source_closure(u))
        if f["grant"]:
            epoch_adv = self.epoch[a] > ev["grant_epoch"]
        if f["verify"] and ev.get("postcondition_ok", True) is False:
            return "reject", set(), own
        if chg or epoch_adv:
            return "retain", set(), own
        return "commit", set(), own

    def commit(self, ev, step):
        a = ev["assignment"]
        key = ev.get("idempotency_key", f"{a}/default")
        self.commits[key] += 1
        self.keys.add(key)
        if self.spec.assignments[a].get("side_effect"):
            self.effects[a] += 1


class A0(Authority):
    name = "A0"


class A1(Authority):
    name = "A1"
    flags = dict(Authority.flags, accept_check=True)


class A2(Authority):
    name = "A2"
    flags = dict(Authority.flags, grant=True, inputs=True, verify=True)


class A3(Authority):
    name = "A3"
    flags = dict(accept_check=True, fence=True, idem=True, grant=True, inputs=True, verify=True, strict_epoch=False)


class A4(Authority):
    """Pessimistic locking. From step 0 each assignment holds a lock on its input units and on its grant,
    until it commits or `lock_timeout` steps pass. A writer that conflicts with a held lock waits. When a
    lock times out the assignment is aborted (its result is rejected) and waiting writers proceed. Ownership
    (token, idempotency) is kept. The input and grant checks are skipped: the locks stand in for them."""
    name = "A4"
    flags = dict(accept_check=True, fence=True, idem=True, grant=False, inputs=False, verify=True, strict_epoch=False)

    def __init__(self, sc, seed=0, name=None, lock_timeout=10, **params):
        super().__init__(sc, seed, name, **params)
        self.lock_timeout = lock_timeout
        self.held = set(sc["assignments"])
        self.aborted = set()
        self.queue = []                       # (request_step, event)

    def conflicts(self, ev):
        t = ev["type"]
        if t in ("correct", "narrow_grant") and "changes" in ev:
            d = self.spec.direct_units(ev["source"], set(ev["changes"]))
            imp = d | self.spec.descendant_units(d)
            hit = {a for a in self.held if set(self.spec.assignments[a]["reads"]) & imp}
            if t == "narrow_grant":
                hit |= {a for a in ev["assignments"] if a in self.held}
            return hit
        if t == "delete":
            d = self.spec.direct_units(ev["source"])
            imp = d | self.spec.descendant_units(d)
            return {a for a in self.held if set(self.spec.assignments[a]["reads"]) & imp}
        if t == "narrow_limit":
            return {ev["assignment"]} & self.held
        if t == "revoke_grant":
            return {ev["assignment"]} & self.held
        return set()

    def tick(self, step):
        for a in sorted(self.held):
            if step >= self.lock_timeout:
                self.held.discard(a)
                self.aborted.add(a)
        self.drain(step)
        super().tick(step)

    def drain(self, step):
        rest = []
        for req, ev in self.queue:
            if self.conflicts(ev):
                rest.append((req, ev))
            else:
                self.apply_writer(ev, step)
                self.deferral_delays.append(step - req)
        self.queue = rest

    def on_event(self, ev, step, resolved=None):
        if ev["type"] in ("correct", "narrow_grant", "narrow_limit", "delete", "revoke_grant"):
            if self.conflicts(ev):
                self.queue.append((step, ev))
                return None
        rec = super().on_event(ev, step, resolved)
        if rec and rec["kind"] == "result":
            a = ev["assignment"]
            if a in self.aborted:
                rec["outcome"] = "reject"
            elif rec["outcome"] in ("commit", "retain"):
                self.held.discard(a)
                self.drain(step)
        return rec

    def decide_result(self, ev, step):
        out, reb, own = super().decide_result(ev, step)
        if ev["assignment"] in self.aborted:
            return "reject", set(), own
        return out, reb, own

    def commit(self, ev, step):
        if ev["assignment"] in self.aborted:
            return
        super().commit(ev, step)


def make_authority(name, sc, seed=0):
    """Names: A0, A1, A2, A3, A3-strict, A3-nofence, A3-noinput, A3-nogrant, A4-t<timeout>. `@lat<k>` suffix sets deriver latency."""
    memory = "M"
    if "+" in name:                       # e.g. "A3+B1": authority A3 on memory layer B1
        name, memory = name.split("+", 1)
    lat = None
    if "@lat" in name:
        name, l = name.split("@lat")
        lat = int(l)
    if lat is not None:
        sc = dict(sc, deriver_latency=lat)
    full = name + (f"@lat{lat}" if lat is not None else "") + (f"+{memory}" if memory != "M" else "")
    if name in ("A0", "A1", "A2", "A3"):
        return {"A0": A0, "A1": A1, "A2": A2, "A3": A3}[name](sc, seed, name=full, memory=memory), sc
    if name.startswith("A3-"):
        m = A3(sc, seed, name=full, memory=memory)
        m.flags = dict(A3.flags)
        if name == "A3-strict":
            m.flags["strict_epoch"] = True
        elif name == "A3-nofence":
            m.flags["fence"] = False
        elif name == "A3-noinput":
            m.flags["inputs"] = False
        elif name == "A3-nogrant":
            m.flags["grant"] = False
        else:
            raise KeyError(name)
        return m, sc
    if name.startswith("A4-t"):
        return A4(sc, seed, name=full, lock_timeout=int(name[4:]), memory=memory), sc
    raise KeyError(name)


ALL_AUTHORITY = ["A0", "A1", "A2", "A3", "A3-strict", "A3-nofence", "A3-noinput", "A3-nogrant",
                 "A4-t5", "A4-t10", "A4-t20", "A4-t50"]
