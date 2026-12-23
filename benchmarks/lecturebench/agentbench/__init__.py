"""Pair same-model runs, costs and adjacent review snapshots."""

import json
from collections import Counter
from statistics import mean

from ..common import ARMS, METHODS, SUBSET, check, paired, read
from ..notebench import digest, rates

CONFIGS = {**ARMS, "direct": METHODS["direct"], "outline": METHODS["outline"]}


def reviews(export=None):
    published = {(r["lesson"], r["method"]): r["sha256"] for r in read("notebench/scores.csv")}
    recorded, outcomes = {}, Counter()
    for r in read("agentbench/reviews.csv"):
        k, m, run = r["lesson"], r["method"], int(r["run"])
        key = k, m, run
        check(key not in recorded and r["outcome"] in {"fixed", "partial", "clarify", "unsupported"}, key)
        recorded[key] = r["old_sha"], r["new_sha"]
        outcomes[r["outcome"]] += 1
    for (k, m, run), (_, new) in recorded.items():
        check(new == recorded.get((k, m, run+1), (published[k, m],))[0], (k, m, run))
    check(len(recorded) == 11, "review pairs")
    if export:
        eligible = {}
        for session in (export / "rounds").glob("*/*/*"):
            k, m = session.parent.parent.name, session.parent.name
            history = {}
            for f in session.glob("*/review.json"):
                meta = json.loads(f.read_text(encoding="utf-8"))
                if not meta["stale"] and meta["status"] == "completed":
                    text = f.with_name("note_knowledge.md").read_text(encoding="utf-8")
                    history[int(f.parent.name)] = (digest(text), text.splitlines(), meta)
            if not history or history[max(history)][0] != published[k, m]:
                continue
            for run in history:
                if run+1 in history:
                    key = k, m, run
                    check(key not in eligible, key)
                    eligible[key] = history[run], history[run+1]
        check(recorded.keys() == eligible.keys(), "review sessions")
        for r in read("agentbench/reviews.csv"):
            key = r["lesson"], r["method"], int(r["run"])
            (a, old, meta), (b, new, _) = eligible[key]
            check(recorded[key] == (a, b), key)
            check(1 <= int(r["finding"]) <= len(meta["output"]["findings"]), key)
            check(old[int(r["control_before"])-1] == new[int(r["control_after"])-1] != "", key)
            check(old[int(r["before"])-1] and new[int(r["after"])-1], key)
    return outcomes


def tables(data, refs, export=None):
    outcomes = reviews(export)
    usage = {}
    for r in read("agentbench/usage.csv"):
        key = r["lesson"], r["method"]
        total, cached, output = (int(r[f]) for f in ("input", "cached", "output"))
        price = (2 * (total - cached) + 0.04 * cached + 8 * output) / 1e6
        check(key not in usage and 0 <= cached <= total and output > 0 and int(r["requests"]) > 0, key)
        check(abs(float(r["cny"]) - price) < 0.0001, key)
        usage[key] = r
    check(set(usage) == {(k, m) for k in SUBSET for m in CONFIGS}, "usage")

    def avg(m, field):
        return mean(data[k, m][field] for k in SUBSET)

    yield "NativeRows", [(label, *rates(data, refs, m, SUBSET), avg(m, "text"), avg(m, "product"),
                          sum(data[k, m]["blocks"] == 0 for k in SUBSET),
                          sum(int(usage[k, m]["requests"]) for k in SUBSET),
                          sum(float(usage[k, m]["cny"]) for k in SUBSET)) for m, label in CONFIGS.items()]
    yield "NativePairs", [(label, *(f"{paired(data, [k], 'native', m, 'text')[0]:+.2f}" for k in SUBSET),
                           f"{paired(data, SUBSET, 'native', m, 'text')[0]:+.2f}")
                          for m, label in CONFIGS.items() if m not in ("native", "outline", "outline_native")]
    yield "ReviewCounts", [tuple(outcomes[s] for s in ("fixed", "partial", "clarify", "unsupported"))]
