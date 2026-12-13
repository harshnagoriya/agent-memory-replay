"""Scripted-mode runner for memory methods: replays a scenario on a simulated clock and scores it
against ground truth. Metric definitions are in spec/METRICS.md."""
from __future__ import annotations

import copy
import time

from baselines.memory import make_method
from coherence.spec import Spec, load_scenario
from coherence.world import World

HORIZON_PAD = 20       # steps simulated after the last event
SETTLE_STEPS = 80      # idle steps used to read the settled state after an event


def expected_content(world, ev):
    ans = ev["expect"]["answer"]
    if ans in ("withheld", "not_found"):
        return None
    return world.hist[ev["target"]][ans["generation"]]


def run_scenario(sc, method_name, seed=0, record_settled=False, horizon_pad=HORIZON_PAD, factory=None, judge=None):
    spec = Spec(sc)
    world = World(sc, spec)
    method = factory(spec, world, seed) if factory else make_method(method_name, spec, world, seed)
    events = sc["events"]
    last = max(e["step"] for e in events)
    horizon = last + horizon_pad
    by_step = {}
    for e in events:
        by_step.setdefault(e["step"], []).append(e)

    corrections = []            # {step, kind, I, marked}
    cum_I = set()
    samples = []                # samples[s][uid] in {"S" stale, "W" withheld, "F" fresh}
    cum_by_step = []
    queries = []                # {mode, ok}
    timings_us = []
    settled = []                # per event: {uid: (status, gen)} when record_settled

    for step in range(horizon + 1):
        method.advance(step)
        for ev in by_step.get(step, []):
            t = ev["type"]
            rec = None
            if t in ("correct", "narrow_grant") and "changes" in ev:
                eff, I = world.apply_correct(step, ev["source"], ev["version"], ev["changes"])
                marked = set()
                if eff:
                    t0 = time.perf_counter()
                    marked = method.on_correct(step, ev["source"], set(ev["changes"]))
                    timings_us.append((time.perf_counter() - t0) * 1e6)
                rec = {"step": step, "kind": "correct", "I": I, "marked": marked}
            elif t == "delete":
                eff, I = world.apply_delete(step, ev["source"], bool(ev.get("erase")))
                t0 = time.perf_counter()
                marked = method.on_delete(step, ev["source"], bool(ev.get("erase")))
                timings_us.append((time.perf_counter() - t0) * 1e6)
                rec = {"step": step, "kind": "delete", "I": I, "marked": marked}
            elif t == "query":
                tgt = ev["target"]
                got = method.read_current(tgt, step) if ev["mode"] == "current" else method.read_as_of(tgt, ev["as_of_step"])
                queries.append({"mode": ev["mode"], "ok": got == expected_content(world, ev), "id": sc["id"], "step": step})
            if rec is not None:
                corrections.append(rec)
                cum_I |= rec["I"]
                if record_settled:
                    m2 = copy.deepcopy(method)
                    for s2 in range(step + 1, step + 1 + SETTLE_STEPS):
                        m2.advance(s2)
                    settled.append({"event": ev, "units": {u: (m2.status(u), m2.gen[u]) for u in spec.units},
                                    "marked": marked, "I": I, "discarded": method.stats["discarded"],
                                    "installed": None})
        method.advance(step)     # lets zero-delay builds start in the step of the event
        # sample every unit once per step, after the step's events
        row = {}
        for u in spec.units:
            got = method.read_current(u, step)
            if got is None:
                row[u] = "W"
            else:
                fresh = judge(u, got) if judge else got == world.truth_content(u)
                row[u] = "F" if fresh else "S"
        samples.append(row)
        cum_by_step.append(set(cum_I))

    return {"spec": spec, "world": world, "method": method, "horizon_step": horizon, "corrections": corrections, "samples": samples,
            "cum": cum_by_step, "queries": queries, "timings_us": timings_us, "settled": settled,
            "horizon": horizon}


def score(run):
    """Compute the raw counts behind each metric for one (scenario, method, seed) run."""
    spec, method = run["spec"], run["method"]
    samples, cum = run["samples"], run["cum"]
    stale = reads = hidden = unit_steps = 0
    for s, row in enumerate(samples):
        for u, v in row.items():
            if u in cum[s]:
                reads += 1
                stale += v == "S"
            else:
                unit_steps += 1
                hidden += v == "W"
    windows, censored = [], 0
    for c in run["corrections"]:
        for u in c["I"]:
            end = None
            for s in range(c["step"], len(samples)):
                if samples[s][u] != "S":
                    end = s
                    break
            if end is None:
                windows.append(len(samples) - c["step"])
                censored += 1
            else:
                windows.append(end - c["step"])
    tp = sum(len(c["marked"] & c["I"]) for c in run["corrections"])
    fp = sum(len(c["marked"] - c["I"]) for c in run["corrections"])
    fn = sum(len(c["I"] - c["marked"]) for c in run["corrections"])
    qh = [q for q in run["queries"] if q["mode"] == "as_of"]
    qc = [q for q in run["queries"] if q["mode"] == "current"]
    mb = method.metadata_bytes()
    return {
        "srr_stale": stale, "srr_reads": reads,
        "uwr_hidden": hidden, "uwr_unit_steps": unit_steps,
        "windows": windows, "windows_censored": censored,
        "tp": tp, "fp": fp, "fn": fn,
        "hqa_ok": sum(q["ok"] for q in qh), "hqa_n": len(qh),
        "cqa_ok": sum(q["ok"] for q in qc), "cqa_n": len(qc),
        "rebuilt": method.stats["rebuilt"], "deriver_calls": method.stats["deriver_calls"],
        "discarded": method.stats["discarded"],
        "meta_total_bytes": mb["total"], "meta_units": len(spec.units), "meta_items": len(spec.items),
        "timings_us": run["timings_us"],
    }


def run_file(path, method_name, seed=0):
    sc = load_scenario(path)
    return sc["id"], score(run_scenario(sc, method_name, seed))
