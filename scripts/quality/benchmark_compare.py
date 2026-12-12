"""Compare paired benchmark runs offline. Emit JSON to stdout, leaving both runs intact."""
import argparse
from collections import Counter
import json
from math import fsum, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import benchmark as bench


TOKENS = ("uncached_input_tokens", "cached_input_tokens", "output_tokens")
LIMITS = dict(output_tokens=5000, tool_events=24, elapsed_seconds=120)


def require_pair(left, right, fields):
    for field in fields:
        if not left.get(field) or left[field] != right.get(field):
            raise ValueError(f"missing or mismatched {field}")


def rescore(directory, manifest):
    # score() writes summary.json. Give it a disposable output root and the original evidence.
    with TemporaryDirectory() as temp:
        root = Path(temp)
        bench.write(root / "run.json", manifest)
        for name, case in manifest["trials"].items():
            if case not in bench.RUBRIC or name not in {f"{case}-{i}" for i in range(1, 11)}:
                raise ValueError(f"invalid trial: {name}")
            (root / name).symlink_to((directory / name).resolve(), target_is_directory=True)
        return bench.score(root)


def measured(call, prices):
    usage = call.get("usage") or {}
    elapsed = call.get("elapsed")
    tools = usage.get("tools")
    raw, cached, output = (usage.get(key) for key in ("input_tokens", "cached_input_tokens", "output_tokens"))
    if any(type(n) is not int or n < 0 for n in (raw, cached, output) if n is not None):
        raise ValueError("invalid token count")
    if elapsed is not None and (type(elapsed) not in (int, float) or not isfinite(elapsed) or elapsed < 0):
        raise ValueError("invalid elapsed time")
    if tools is not None and (not isinstance(tools, dict) or
                              any(type(n) is not int or n < 0 for n in tools.values())):
        raise ValueError("invalid tool counts")
    uncached = None if None in (raw, cached) else raw - cached
    if uncached is not None and uncached < 0:
        raise ValueError("cached tokens exceed input tokens")
    values = dict(uncached_input_tokens=uncached, cached_input_tokens=cached, output_tokens=output,
                  tool_events=None if tools is None else sum(tools.values()), elapsed_seconds=elapsed)
    if prices:
        values["estimated_cost"] = (None if None in (uncached, cached, output) else
                                    sum(values[key] * price for key, price in zip(TOKENS, prices)) / 1_000_000)
    return values


def aggregate(calls, prices):
    rows = [measured(call, prices) for call in calls]
    totals, subtotals, means, unknown = {}, {}, {}, {}
    for key in rows[0]:
        data = [row[key] for row in rows]
        unknown[key] = data.count(None)
        add = fsum if key in ("elapsed_seconds", "estimated_cost") else sum
        reported = [value for value in data if value is not None]
        subtotals[key] = add(reported) if reported else None
        totals[key] = None if unknown[key] else subtotals[key]
        means[key] = None if unknown[key] else totals[key] / len(rows)
    return dict(calls=len(rows), total=totals, known_subtotal=subtotals, mean=means, unknown=unknown)


def change(before, after):
    return {key: None if not value or after[key] is None else round((after[key] / value - 1) * 100, 4)
            for key, value in before.items()}


def quality(before, after):
    regressions, unknown = [], []
    for name, row in before.items():
        for group, values in row["marks"].items():
            for i, old in enumerate(values):
                new = after[name]["marks"][group][i]
                item = f"{name}/{group}/{i + 1}"
                if old is True and new is False:
                    regressions.append(item)
                elif old is None or new is None:
                    unknown.append(item)
    status = "REGRESSION" if regressions else "UNKNOWN" if unknown else "NO_REGRESSION"
    return dict(status=status, regressions=regressions, unknown=unknown)


def benchmarks(baseline, candidate, prices=None):
    old, new = (bench.read(path / "run.json") for path in (baseline, candidate))
    require_pair(old, new, ("model", "effort", "benchmark_sha256", "trials"))
    left, right = rescore(baseline, old), rescore(candidate, new)
    report = dict(model=old["model"], effort=old["effort"], benchmark_sha256=old["benchmark_sha256"],
                  pairs=old["trials"], quality=quality(left["details"], right["details"]))
    counts = Counter(old["trials"].values())
    full_plan = all(counts[case] >= 3 for case in bench.RUBRIC)
    for side, run, manifest in (("baseline", left, old), ("candidate", right, new)):
        complete = (full_plan and run["stable_skills"] and run["completed"] == run["trials"]
                    and not any(m["unknown"] for m in run["metrics"].values()))
        report[side] = dict(benchmark_status=run["status"], full_benchmark=complete, stable_skills=run["stable_skills"],
                            completed=run["completed"], versions=manifest.get("versions"),
                            **aggregate(run["details"].values(), prices))
    report["by_trial"] = {name: dict(baseline=measured(left["details"][name], prices),
                                     candidate=measured(right["details"][name], prices)) for name in old["trials"]}
    a, b = report["baseline"], report["candidate"]
    report["mean_change_percent"] = change(a["mean"], b["mean"])
    ready = all(s["completed"] == s["calls"] and s["stable_skills"] for s in (a, b))
    previous = a["total"]["uncached_input_tokens"]
    current = b["total"]["uncached_input_tokens"]
    report["targets_met"] = dict(
        uncached_input_tokens=10 * current <= 7 * previous if ready and previous and current is not None else None,
        **{k: b["mean"][k] <= target if ready and b["mean"][k] is not None else None
           for k, target in LIMITS.items()})
    return report


def delivery_cost(run, prices):
    jobs, stages = run["deliveries"], run["stages"]
    if not stages or not isinstance(stages, list) or len(set(stages)) != len(stages) or not all(
            isinstance(stage, str) and stage.strip() for stage in stages):
        raise ValueError("expected unique stage names")
    calls, retries, accepted, pending = [], 0, 0, 0
    first_reviews = []
    by_stage = {stage: [] for stage in stages}
    for name, job in jobs.items():
        result = job["accepted"]
        if result is not None and type(result) is not bool:
            raise ValueError(f"expected true, false or null for {name}")
        attempts = job["calls"]
        if not isinstance(attempts, list) or not attempts:
            raise ValueError(f"missing calls for {name}")
        sequence = [call["stage"] for call in attempts]
        seen = list(dict.fromkeys(sequence))
        if not set(seen) <= set(stages):
            raise ValueError(f"unknown stage for {name}")
        if result and (seen != stages or sequence[-1] != stages[-1] or attempts[-1].get("ok") is False
                       or not job.get("evidence", "").strip()):
            raise ValueError(f"incomplete accepted delivery: {name}")
        for call in attempts:
            by_stage[call["stage"]].append(call)
        # A final acceptance after rework cannot establish what happened on the first review.
        reviews = [call for call in attempts if call["stage"] == stages[-1]]
        if reviews:
            initial = reviews[0].get("verdict")
            if initial is not None and initial not in ("PASS", "FAIL", "INCOMPLETE"):
                raise ValueError(f"unknown first review verdict for {name}")
            single = len(reviews) == 1 and sequence[-1] == stages[-1]
            if (initial is not None and single and result is not None and
                    (initial == "PASS") != result):
                raise ValueError(f"conflicting review and delivery result for {name}")
            if reviews[0].get("ok") is False:
                first_reviews.append(None)
            elif initial is not None:
                first_reviews.append(initial == "PASS")
            else:
                first_reviews.append(result if single else None)
        accepted += result is True
        pending += result is None
        retries += len(sequence) - len(seen)
        calls.extend(attempts)
    stats = aggregate(calls, prices)
    n = len(first_reviews)
    passed = first_reviews.count(True)
    initial = dict(reached=n, not_reached=len(jobs)-n, passed=passed, not_passed=first_reviews.count(False),
                   unknown=first_reviews.count(None), rate=passed/n if n and None not in first_reviews else None)
    # Failed jobs and superseded attempts are part of the cost of reaching acceptance.
    per_success = {k: v / accepted if accepted and not pending and v is not None else None
                   for k, v in stats["total"].items()}
    return dict(deliveries=len(jobs), accepted=accepted, pending=pending, retries=retries,
                first_review=initial, by_stage={k: aggregate(v, prices) if v else None for k, v in by_stage.items()},
                per_success=per_success, **stats)


def deliveries(baseline, candidate, prices=None):
    left, right = bench.read(baseline), bench.read(candidate)
    require_pair(left, right, ("model", "effort", "definition", "stages"))
    old, new = left["deliveries"], right["deliveries"]
    if not old or old.keys() != new.keys():
        raise ValueError("missing or mismatched deliveries")
    a, b = delivery_cost(left, prices), delivery_cost(right, prices)
    regressions = [name for name in old if old[name]["accepted"] is True and new[name]["accepted"] is False]
    unknown = [name for name in old if None in (old[name]["accepted"], new[name]["accepted"])]
    return dict(model=left["model"], effort=left["effort"], definition=left["definition"], stages=left["stages"],
                pairs=list(old), baseline=a, candidate=b, acceptance_regressions=regressions,
                acceptance_unknown=unknown, per_success_change_percent=change(a["per_success"], b["per_success"]),
                total_change_percent=change(a["total"], b["total"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--delivery", action="store_true", help="compare end-to-end delivery JSON manifests")
    parser.add_argument("--prices", type=float, nargs=3, metavar=("UNCACHED", "CACHED", "OUTPUT"),
                        help="optional prices per million tokens in a single currency")
    args = parser.parse_args()
    if args.prices and not all(isfinite(n) and n >= 0 for n in args.prices):
        parser.error("prices must be finite nonnegative numbers")
    try:
        compare = deliveries if args.delivery else benchmarks
        report = compare(args.baseline, args.candidate, args.prices)
        if args.prices:
            report["prices_per_million"] = dict(zip(TOKENS, args.prices))
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
