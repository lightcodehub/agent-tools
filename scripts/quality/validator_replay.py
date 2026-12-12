"""Replay only acceptance on a reviewed Outbox input. A replay is not a new end-to-end trial."""
import argparse
import json
from math import isfinite
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp

import benchmark as bench
import benchmark_compare as compare
import design_flow as flow
from benchmark_fixtures import PLUGINS, ROOT, env, write


def verify_source(run):
    dev = run/"developer"
    if not run.is_relative_to(bench.OUTPUT.resolve()) or not (dev/"project").is_dir():
        raise ValueError("select a retained delivery under build/validation")
    if dev.is_symlink() or any(p.is_symlink() or p.name == ".git" or not (p.is_dir() or p.is_file())
                               for p in dev.rglob("*")):
        raise ValueError("expected ordinary files in the reviewed developer snapshot")
    record, marks = flow.checked(dev, "developer")
    if not all(marks) or not flow.artifact_check(dev/"project", "developer")["format_ok"]:
        raise ValueError("developer inputs and evidence must have passed review")
    source = dev/"project"
    if (source/"tests/test-report.md").exists() or (source/".gitignore").read_text() != "/build/\n__pycache__/\n":
        raise ValueError("expected the original test fixture without a previous verdict")
    return record["project_sha256"]


def replay(run, timeout):
    fingerprint = verify_source(run)
    directory = Path(mkdtemp(prefix="validator-replay-", dir=bench.OUTPUT))
    print(directory, flush=True)
    folder = directory/"validator"
    folder.mkdir()
    shutil.copytree(run/"developer", directory/"developer")
    # Only project inputs are visible to the task, not grading keys, previous answers or the old report.
    with TemporaryDirectory(prefix="flow-") as temp:
        work = Path(temp).resolve()
        repo = work/"project"
        for key, plugin in PLUGINS.items():
            src = ROOT/"plugins"/plugin
            shutil.copytree(src/"skills"/key, work/plugin/"skills"/key, ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copyfile(src/"README.md", work/plugin/"README.md")
        def version():
            return bench.fingerprint((p for plugin in PLUGINS.values() for p in (work/plugin).rglob("*")), work)

        skill = version()
        write(repo/".gitignore", "/build/\n__pycache__/\n")
        write(repo/"README.md", flow.REQUEST)
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=Fixture", "-c",
                     "user.email=test@example.invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"]):
            subprocess.run(["git", "-C", repo, *args], check=True, env=env())
        shutil.copytree(directory/"developer/project", repo, dirs_exist_ok=True)
        if flow.digest(repo) != fingerprint:
            raise ValueError("copied inputs differ from the reviewed snapshot")
        request = flow.prompt(work, "validator")
        write(folder/"prompt.txt", request)
        before = bench.snapshot(repo)
        observed = bench.execute(repo, request, folder, timeout)
        observed.update(stage="validator", skill_sha256=skill, unchanged=skill == version(), model=bench.MODEL,
                        effort="high", input_sha256=fingerprint)
        write(folder/"observed.json", observed)
        after = bench.snapshot(repo, before)
        observed["outside"] = sorted(k for k in before.keys() | after.keys()
                                     if before.get(k) != after.get(k) and not flow.allowed("validator", k))
        shutil.copytree(repo, folder/"project", ignore=shutil.ignore_patterns(".git"))
        observed["project_sha256"] = flow.digest(folder/"project")
        write(folder/"observed.json", observed)
        write(folder/"grades.json", flow.template("validator"))
        if not observed["ok"] or observed["outside"] or not observed["unchanged"]:
            return False
        check = flow.artifact_check(folder/"project", "validator")
        write(folder/"format.json", check)
        return check["format_ok"]


def assess(run, result, baseline_replay=None, prices=None):
    if prices is not None and (len(prices) != 3 or not all(isfinite(n) and n >= 0 for n in prices)):
        raise ValueError("expected three finite nonnegative prices per million tokens")
    fingerprint = verify_source(run)
    baseline = baseline_replay or run
    if result == baseline:
        raise ValueError("need two distinct validator runs")
    rows = {}
    streams = set()
    for side, root in (("baseline", baseline), ("replay", result)):
        original_call = side == "baseline" and baseline_replay is None
        if not original_call and verify_source(root) != fingerprint:
            raise ValueError("unmatched replay snapshot")
        folder = root/"validator"
        record, marks = flow.checked(folder, "validator")
        if not original_call and (record["input_sha256"] != fingerprint or record["model"] != bench.MODEL
                                  or record["effort"] != "high"):
            raise ValueError("replay inputs or model changed")
        if original_call:
            original = bench.read(run/"delivery.json")
            if (original["model"] != bench.MODEL or original["effort"] != "high"
                    or record != original["deliveries"]["outbox"]["calls"][-1]
                    or record["skill_sha256"] != bench.read(run/"developer/observed.json")["skill_sha256"]):
                raise ValueError("inconsistent baseline delivery")
        with (folder/"events.jsonl").open(encoding="utf-8") as stream:
            if record["usage"] != bench.telemetry(stream):
                raise ValueError("recorded usage differs from CLI events")
            stream.seek(0)
            first = json.loads(stream.readline())
            thread = first.get("thread_id")
            if first.get("type") != "thread.started" or not thread or thread in streams:
                raise ValueError("missing or repeated CLI session")
            streams.add(thread)
        check = flow.artifact_check(folder/"project", "validator")
        marks.insert(2, check["format_ok"])
        passed = False if False in marks else (None if None in marks else True)
        usage = compare.measured(record, prices)
        if usage.get("estimated_cost") is not None and not isfinite(usage["estimated_cost"]):
            raise ValueError("estimated cost exceeds numeric range")
        rows[side] = dict(passed=passed, verdict=check.get("recorded_verdict"), marks=marks,
                          skill=record["skill_sha256"], usage=usage)
    if prices is not None:
        rows["prices_per_million"] = dict(zip(compare.TOKENS, prices))
    rows["change_percent"] = compare.change(rows["baseline"]["usage"], rows["replay"]["usage"])
    rows.update(input_sha256=fingerprint, model=bench.MODEL, effort="high")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--from-run", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--codex", action="store_true")
    mode.add_argument("--score", type=Path)
    parser.add_argument("--baseline-replay", type=Path, help="compare with a prior replay of the same input")
    parser.add_argument("--prices", type=float, nargs=3, metavar=("UNCACHED", "CACHED", "OUTPUT"),
                        help="optional prices per million tokens, offline scoring only")
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args()
    if args.baseline_replay and not args.score:
        parser.error("--baseline-replay requires --score")
    if args.prices and not args.score:
        parser.error("--prices requires --score")
    if not 1 <= args.timeout <= 3600:
        parser.error("expected 1..3600 seconds")
    run = args.from_run.resolve()
    try:
        if args.codex:
            return int(not replay(run, args.timeout))
        if args.score:
            rows = assess(run, args.score.resolve(), args.baseline_replay.resolve() if args.baseline_replay else None,
                          args.prices)
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0 if rows["replay"]["passed"] and rows["baseline"]["passed"] else 1
        print(verify_source(run))
        return 0
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
