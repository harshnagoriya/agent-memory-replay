"""Ground-truth replay of a scenario on event time, for scoring the authority methods.

Every event takes effect at its own step (no method can delay it). For each `result_arrives` and
`accept_attempt` event the replay records the outcome the SPEC 3.2 decision procedure gives on the
true state. This is the reference the authority methods are scored against. At the default timing it
equals the hand-written expectations (tested). When a sweep changes `deriver_latency`, it gives the
new ground truth.

Extra event types used by generated scenarios only:
  narrow_limit {assignment, new_limits}: grant narrowing with no source change.
  A result event may give `read_at: step` instead of `reads`. The worker then read the unit
  generations and source versions that held at that step (use -1 for the initial state).
"""
from __future__ import annotations

from .oracle import Model, decide


def replay(sc):
    errors: list = []
    m = Model(sc, errors)
    snaps = [(-1, dict(m.gen), dict(m.src_ver))]
    out = []
    for ev in sc["events"]:
        step, t = ev["step"], ev["type"]
        rec = {"event": ev, "type": t, "step": step, "affected": set(), "outcome": None, "committed": False,
               "rebase": set(), "stale": set(), "grant_ok": None, "effects": None, "authorized": None}
        if t in ("correct", "narrow_grant") and "changes" in ev:
            src = ev["source"]
            if ev["version"] > m.src_ver[src]:
                m.src_ver[src] = ev["version"]
                d = m.direct(src, set(ev["changes"]))
                aff = d | m.descendants(d)
                m.affect(aff, step, "correct")
                rec["affected"] = aff
            if t == "narrow_grant":
                for a in ev["assignments"]:
                    m.grant[a]["epoch"] += 1
                    m.grant[a]["limits"].update(ev["new_limits"])
        elif t == "narrow_limit":
            a = ev["assignment"]
            m.grant[a]["epoch"] += 1
            m.grant[a]["limits"].update(ev["new_limits"])
        elif t == "delete":
            d = m.direct(ev["source"])
            aff = d | m.descendants(d)
            m.affect(aff, step, "delete", erase=bool(ev.get("erase")))
            rec["affected"] = aff
        elif t == "revoke_grant":
            a = ev["assignment"]
            m.grant[a]["epoch"] += 1
            m.grant[a]["revoked"] = True
        elif t == "lease_expire":
            m.token[ev["assignment"]] += 1
        elif t == "accept_attempt":
            a = ev["assignment"]
            bad = (m.grant[a]["revoked"] or ev["token"] != m.token[a]
                   or any(m.status_at(u, step) != "valid" for u in sc["assignments"][a]["reads"]))
            rec["outcome"] = "reject_at_acceptance" if bad else "accept"
        elif t == "result_arrives":
            a = ev["assignment"]
            ev2 = resolve_reads(ev, sc, snaps)
            # ground-truth facts about this result at commit time
            rec["authorized"] = m.covers(a, ev2.get("amount")) and ev2["token"] >= 0
            rec["stale"] = {u for u, g in ev2["reads"].items()
                            if m.status_at(u, step) != "valid" or g != m.gen[u]}
            out_, reb = decide(m, sc, ev2, step)
            rec["outcome"], rec["rebase"] = out_, reb
            rec["resolved"] = ev2
            if out_ in ("commit", "retain"):
                m.committed.add(a)
                m.effects[a] += 1 if sc["assignments"][a].get("side_effect") else 0
                m.keys.add(ev2.get("idempotency_key", f"{a}/default"))
            rec["effects"] = m.effects[a]
        snaps.append((step, dict(m.gen), dict(m.src_ver)))
        out.append(rec)
    return out, m


def resolve_reads(ev, sc, snaps):
    if "reads" in ev or "read_at" not in ev:
        return ev
    t = ev["read_at"]
    best = snaps[0]
    for s in snaps:
        if s[0] <= t:
            best = s
    ev2 = dict(ev)
    ev2["reads"] = {u: best[1][u] for u in sc["assignments"][ev["assignment"]]["reads"]}
    ev2["source_versions_at_read"] = dict(best[2])
    return ev2
