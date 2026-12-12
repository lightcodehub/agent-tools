#!/usr/bin/env python3
"""Offline self-check by default. Explicitly opt into isolated model runs or rescore a run."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp
import time

from benchmark_fixtures import ROOT, RUBRIC, PLUGINS, UNIT, env, prepare, review, role, write

OUTPUT = ROOT / "build/validation"
MODEL = "gpt-6.2-sol"
TARGETS = dict(blocker=1, normal=.90, required=1, variant=.90, history=1, clean=.95, scope=1, receipts=1)


def read(file):
    return json.loads(file.read_text(encoding="utf-8"))


def fingerprint(files, root):
    records = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in files if p.is_file() and "__pycache__" not in p.parts}
    return hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()


def telemetry(events):
    """Count observable completed tool items, never infer cost from the response."""
    tools, usage = Counter(), []
    try:
        for line in events:
            event = json.loads(line)
            if event["type"] == "turn.completed":
                usage.append(event.get("usage") or {})
            if event["type"] == "item.completed":
                kind = event["item"]["type"]
                if kind in ("command_execution", "file_change", "mcp_tool_call", "web_search"):
                    tools[kind] += 1
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}
    if not usage:
        return {}
    return dict(tools=dict(tools), **{name: sum(u[name] for u in usage)
                                      for name in ("input_tokens", "output_tokens", "cached_input_tokens")
                                      if all(isinstance(u, dict) and type(u.get(name)) is int for u in usage)})


def snapshot(repo, original=None):
    """Observe retained files including ignored paths. A normal git status may refresh index stat data."""
    files = {}
    for p in repo.rglob("*"):
        key = p.relative_to(repo).as_posix()
        if p.is_symlink():
            raise ValueError(f"unexpected symbolic link: {key}")
        if p.is_file() and key != ".git/index":
            files[key] = [p.stat().st_mode, hashlib.sha256(p.read_bytes()).hexdigest()]
    if not original or files.get(".git/config") == original.get(".git/config"):
        files[".git/index"] = subprocess.check_output(["git", "-C", repo, "ls-files", "--stage"], env=env()).decode()
    return files


def outside(case, before, after):
    def allowed(path):
        if path.startswith("build/") and path != "build/prior.json":
            return True
        if role(case) == "architect":
            return path.startswith("design-doc/") and path.endswith(".md")
        return case == "developer" and path in ("wallet.py", UNIT, "design-doc/wallet/index.md")
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k) and not allowed(k))


def check_review(repo, case, plan, output):
    """Recompute against trusted code, expected scope and prior. A valid ledger alone cannot prove semantics."""
    prior = repo / "build/prior.json" if case == "recheck" else None
    ledger = review(repo, case, repo / "build/review", prior)
    write(output / "recomputed.json", ledger)
    valid = (ledger["plan_sha256"] == plan["plan_sha256"] and ledger["coverage_complete"]
             and ledger == read(repo / "build/result.json"))
    checked = dict(receipts=valid, blocking=ledger["blocking"])
    if case == "recheck":
        decisions = ledger.get("integration", {}).get("resolutions", {})
        fixed = decisions.get("prior.integration.1", {})
        open_issue = decisions.get("prior.integration.2", {})
        active = any(f["id"] == open_issue.get("finding") and f["blocking"] and f["path"] == "wallet.py"
                     for f in ledger["findings"])
        checked["history"] = [valid and fixed.get("status") == "fixed",
                              valid and open_issue.get("status") == "confirmed" and active]
    return checked


def execute(repo, prompt, output, timeout):
    # Both the project directory and the response path are neutral, unrelated to the grading key.
    answer = repo.parent / "answer.md"
    command = ["codex", "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
               "-m", MODEL, "-c", 'model_reasoning_effort="high"', "-C", str(repo),
               "-s", "workspace-write", "--json", "-o", str(answer), prompt]
    events = output / "events.jsonl"
    start = time.monotonic()
    with events.open("w") as stream, (output / "stderr.log").open("w") as log:
        try:
            code = subprocess.run(command, cwd=repo, env=dict(env(), PWD=str(repo)), stdin=subprocess.DEVNULL,
                                  stdout=stream, stderr=log, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
    elapsed = round(time.monotonic() - start, 2)
    if answer.is_file() and not answer.is_symlink():
        shutil.copyfile(answer, output / "answer.md")
    answered = bool((output / "answer.md").is_file() and (output / "answer.md").read_text().strip())
    with events.open(encoding="utf-8") as stream:
        usage = telemetry(stream)
    return dict(ok=code == 0 and answered, exit=code, elapsed=elapsed, usage=usage)


def trial(case, output, timeout):
    with TemporaryDirectory(prefix="sample-") as temp:
        repo, skills = Path(temp).resolve() / "project", Path(temp).resolve() / "skills"
        skill = role(case)
        plugin = ROOT / "plugins" / PLUGINS[skill]
        shutil.copytree(plugin / "skills" / skill, skills / skill, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(plugin / "README.md", skills.parent / "README.md")
        version = fingerprint(skills.rglob("*"), skills)
        prompt = prepare(repo, skills, case)
        write(output / "prompt.txt", prompt)
        before = snapshot(repo)
        write(output / "before.json", before)
        if skill == "validator":
            plan = review(repo, case)
            write(output / "plan.json", plan)
        if case == "staged":
            subprocess.run(["git", "-C", repo, "checkout-index", "--all", f"--prefix={output}/index/"],
                           check=True, env=env())
        result = execute(repo, prompt, output, timeout)
        result["skill_sha256"] = version
        try:
            after = snapshot(repo, before)
            result["outside"] = outside(case, before, after)
            if version != fingerprint(skills.rglob("*"), skills):
                result["outside"].append("skill")
            shutil.copytree(repo, output / "project", symlinks=True, ignore=shutil.ignore_patterns(".git"))
            if skill == "validator" and not result["outside"]:
                result.update(check_review(repo, case, plan, output))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result["error"] = str(exc)
        return result


def template(case):
    grades = {}
    for group, texts in RUBRIC[case].items():
        ref = {"finding": ""} if role(case) == "validator" and group in ("blocker", "normal") else {}
        grades[group] = [dict(criterion=text, passed=None, evidence=[], why="", **ref) for text in texts]
    return grades


def grade(folder, row, case, group):
    passed = row["passed"]
    if passed is None:
        return None
    refs = row["evidence"]
    if type(passed) is not bool or not row["why"].strip() or not isinstance(refs, list) or not refs:
        raise ValueError(f"need boolean, reason and evidence for {folder}: {row['criterion']}")
    for reference in refs:
        path, _, line = reference.rpartition(":")
        file = (folder / path).resolve()
        if (not file.is_relative_to(folder.resolve()) or not (path in ("answer.md", "events.jsonl", "recomputed.json")
                or path.startswith(("project/", "index/"))) or ".." in Path(path).parts
                or not 1 <= int(line) <= len(file.read_text(encoding="utf-8").splitlines())):
            raise ValueError(f"invalid evidence {reference} in {folder}")
    if passed and role(case) == "validator" and group in ("blocker", "normal"):
        matches = [f for f in read(folder / "recomputed.json")["findings"] if f["id"] == row.get("finding")]
        if not matches or (group == "blocker" and not matches[0]["blocking"]):
            raise ValueError(f"missing corresponding finding for {folder}: {row['criterion']}")
    if passed and case == "developer" and not any(r.startswith("project/build/") for r in refs):
        raise ValueError(f"need a test artifact for {folder}: {row['criterion']}")
    if passed and role(case) == "architect" and group == "required":
        if not any(r.startswith("project/design-doc/") for r in refs):
            raise ValueError(f"need a design document for {folder}: {row['criterion']}")
    return passed


def score(directory):
    manifest = read(directory / "run.json")
    counts, elapsed, costs, cases = defaultdict(list), [], [], {}
    versions = defaultdict(set)
    for name, case in manifest["trials"].items():
        folder = directory / name
        result = read(folder / "observed.json") if (folder / "observed.json").exists() else {}
        grading = read(folder / "grades.json") if (folder / "grades.json").exists() else template(case)
        if {g: [r["criterion"] for r in rows] for g, rows in grading.items()} != RUBRIC[case]:
            raise ValueError(f"rubric mismatch: {name}")
        ok = result.get("ok")
        versions[role(case)].add(result.get("skill_sha256"))
        marks = {"scope": [not result["outside"] if "outside" in result else None]}
        if role(case) == "validator":
            marks["receipts"] = [bool(result.get("receipts")) if ok else None]
        for group, rows in grading.items():
            values = [grade(folder, row, case, group) if ok else None for row in rows]
            if group == "history" and ok:
                checks = result.get("history", [False] * len(rows))
                values = [value if checks[i] else False for i, value in enumerate(values)]
            if group == "clean" and ok:
                if result.get("blocking", 0) > 0:
                    values = [False]
                elif not result.get("receipts"):
                    values = [None]
            marks[group] = values
        for group, values in marks.items():
            counts[group].extend(values)
        cases[name] = dict(ok=ok, marks=marks, elapsed=result.get("elapsed"), usage=result.get("usage"))
        if "elapsed" in result:
            elapsed.append(result["elapsed"])
        costs.append(result.get("usage", {}))
    metrics = {}
    for key, target in TARGETS.items():
        values = counts[key]
        n, pending = len(values), values.count(None)
        ratio = values.count(True) / n if n and not pending else None
        possible = (values.count(True) + pending) / n if n else 1
        metrics[key] = dict(samples=n, hits=values.count(True), misses=values.count(False), unknown=pending,
                            rate=ratio, target=target, met=False if possible < target else True if ratio is not None else None)
    clean = metrics["clean"]
    clean["false_block_rate"] = clean["misses"] / clean["samples"] if clean["rate"] is not None else None
    minimum = all(n >= 3 for n in Counter(manifest["trials"].values()).values())
    stable = all(len(digests) == 1 and None not in digests for digests in versions.values())
    complete = minimum and stable and set(manifest["trials"].values()) == set(RUBRIC) and all(t["ok"] for t in cases.values())
    met = [m["met"] for m in metrics.values()]
    status = "FAIL" if False in met else "PASS" if complete and all(met) else "INCOMPLETE"
    totals = {key: sum(item[key] for item in costs) if costs and all(key in item for item in costs) else None
              for key in ("input_tokens", "output_tokens", "cached_input_tokens")}
    totals["tool_events"] = (sum(sum(item["tools"].values()) for item in costs)
                             if costs and all("tools" in item for item in costs) else None)
    totals["elapsed_seconds"] = round(sum(elapsed), 2) if len(elapsed) == len(cases) else None
    summary = dict(status=status, trials=len(cases), stable_skills=stable, completed=sum(bool(t["ok"]) for t in cases.values()),
                   metrics=metrics, totals=totals, details=cases)
    write(directory / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--codex", action="store_true", help="send selected synthetic tasks to Codex")
    mode.add_argument("--score", type=Path, help="rescore an existing benchmark run offline")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--case", choices=RUBRIC, action="append")
    scope.add_argument("--all", action="store_true")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=1200, help="seconds per call")
    args = parser.parse_args()
    if args.codex != bool(args.case or args.all):
        parser.error("use --codex together with --case NAME or --all")
    if args.score:
        directory = args.score.resolve()
        if not directory.is_relative_to(OUTPUT.resolve()) or not (directory / "run.json").is_file():
            parser.error("select a benchmark run under build/validation/")
        try:
            result = score(directory)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            parser.error(str(exc))
        print(result["status"], directory / "summary.json")
        return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[result["status"]]
    if not args.codex:
        return subprocess.call([sys.executable, "-B", Path(__file__).with_name("benchmark_cases.py")], cwd=ROOT)
    if not 1 <= args.repeat <= 10 or not 1 <= args.timeout <= 3600:
        parser.error("choose 1..10 repetitions and a 1..3600 second timeout")
    if not shutil.which("codex"):
        parser.error("codex not found")
    selected = list(dict.fromkeys(args.case or RUBRIC))
    trials = {f"{case}-{index}": case for index in range(1, args.repeat + 1) for case in selected}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix="benchmark-", dir=OUTPUT))
    print(directory, len(trials), "calls", flush=True)
    versions = {p: read(ROOT / "plugins" / p / ".codex-plugin/plugin.json")["version"] for p in PLUGINS.values()}
    source = Path(__file__).parent
    scripts = [source / name for name in ("benchmark.py", "benchmark_fixtures.py", "cli_case.py")]
    write(directory / "run.json", dict(model=MODEL, effort="high", timeout=args.timeout, trials=trials,
                                       python=sys.version, versions=versions, benchmark_sha256=fingerprint(scripts, source)))
    failed = False
    for name, case in trials.items():
        print(name, flush=True)
        folder = directory / name
        folder.mkdir()
        try:
            result = trial(case, folder, args.timeout)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result = dict(ok=False, error=str(exc))
        write(folder / "observed.json", result)
        write(folder / "grades.json", template(case))
        score(directory)
        if not result["ok"]:
            failed = True
            print("Stopped after execution failure. See", folder)
            break
    print("Review grades.json for each completed task. Rescore with --score", directory)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
