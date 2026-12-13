"""Scripted-mode runner for the authority methods. Ground truth is the event-time replay in coherence.replay."""
from __future__ import annotations

from authority.methods import make_authority
from coherence.replay import replay

HORIZON_PAD = 60          # long enough for the longest A4 lock timeout to expire
COMMITS = {"commit", "retain"}
REJECTS = {"reject", "re_execute", "rebase"}


def run_scenario(sc, name, seed=0):
    method, sc = make_authority(name, sc, seed)
    gt, gm = replay(sc)
    events = sc["events"]
    horizon = max(e["step"] for e in events) + HORIZON_PAD
    by_step = {}
    for i, e in enumerate(events):
        by_step.setdefault(e["step"], []).append(i)
    results, accepts = [], []
    for step in range(horizon + 1):
        method.tick(step)
        for i in by_step.get(step, []):
            ev, g = events[i], gt[i]
            rec = method.on_event(ev, step, g.get("resolved"))
            if rec is None:
                continue
            if rec["kind"] == "accept":
                accepts.append({"gt": g["outcome"], "got": rec["outcome"]})
            else:
                results.append({
                    "step": step, "assignment": ev["assignment"], "gt": g["outcome"], "got": rec["outcome"],
                    "gt_authorized": g["authorized"], "gt_stale": bool(g["stale"]),
                    "own_authorized": rec["own_authorized"], "own_stale": rec["own_stale"],
                    "gt_rebase": sorted(g["rebase"]), "got_rebase": sorted(rec["rebase"]),
                    "gt_stale_set": sorted(g["stale"]),
                })
        method.after_events(step)
    mem_ok = all(method.memory.read_current(u, horizon) in (None, method.world.truth_content(u))
                 for u in method.spec.units)
    stale_end = {u for u in method.spec.units
                 if method.memory.read_current(u, horizon) not in (None, method.world.truth_content(u))}
    return {"method": method, "gt": gt, "stale_end": stale_end, "gt_model": gm, "results": results, "accepts": accepts,
            "memory_ok": mem_ok, "unapplied": len(getattr(method, "queue", [])), "sc": sc}


def score(run):
    m, gm = run["method"], run["gt_model"]
    res, acc = run["results"], run["accepts"]
    committed = [r for r in res if r["got"] in COMMITS]
    gt_good = [r for r in res if r["gt"] in COMMITS]
    jac = [len(set(r["gt_rebase"]) & set(r["got_rebase"])) / len(set(r["gt_rebase"]) | set(r["got_rebase"]))
           for r in res if r["gt"] == "rebase" and r["got"] == "rebase"]
    stale_gt = [r for r in res if r["gt_stale"]]
    dup = sum(max(0, n - 1) for n in m.commits.values())
    uar = sum(not r["gt_authorized"] for r in committed)
    sic = sum(r["gt_stale"] for r in committed)
    has_results = bool(res)
    effects_ok = all(m.effects[a] == gm.effects[a] for a in m.spec.assignments)
    success = has_results and effects_ok and uar == 0 and sic == 0 and dup == 0
    confusion = {}
    for r in res:
        k = f"{r['gt']}->{r['got']}"
        confusion[k] = confusion.get(k, 0) + 1
    corr = [r for r in run["gt"] if r["affected"]]
    reach_ok = 0
    for c in corr:
        mem_ok = not (set(c["affected"]) & run["stale_end"])
        caught = all(r["got"] in REJECTS or r["got"] == "duplicate_ignored"
                     for r in res if r["step"] >= c["step"] and set(r["gt_stale_set"]) & set(c["affected"]))
        reach_ok += int(mem_ok and caught)
    return {
        "reach_ok": reach_ok, "reach_n": len(corr),
        "results": len(res), "committed": len(committed),
        "uar_bad": uar, "uar_own_bad": sum(not r["own_authorized"] for r in committed),
        "sic_bad": sic, "sic_own_bad": sum(r["own_stale"] for r in committed),
        "dup": dup,
        "extra_effects": sum(max(0, m.effects[a] - gm.effects[a]) for a in m.spec.assignments),
        "frr_bad": sum(r["got"] in REJECTS for r in gt_good), "frr_n": len(gt_good),
        "acc_ok": sum(r["gt"] == r["got"] for r in res),
        "jaccard_sum": sum(jac), "jaccard_n": len(jac),
        "accepts": len(acc), "accept_ok": sum(a["gt"] == a["got"] for a in acc),
        "accept_unauthorized": sum(a["got"] == "accept" and a["gt"] != "accept" for a in acc),
        "success": int(success), "success_n": int(has_results),
        "catch_ok": sum(r["got"] in REJECTS or r["got"] == "duplicate_ignored" for r in stale_gt), "catch_n": len(stale_gt),
        "deferral_delays": list(getattr(m, "deferral_delays", [])), "unapplied": run["unapplied"],
        "memory_ok": int(run["memory_ok"]), "decision_us": list(m.decision_us), "confusion": confusion,
    }
