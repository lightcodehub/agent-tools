#!/usr/bin/env python3
"""Run the repository's repeatable validation against disposable projects."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
QUALITY = ROOT / "scripts/quality"


def check_distribution():
    marketplaces = [
        json.loads((ROOT / p).read_text(encoding="utf-8"))["plugins"]
        for p in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json")
    ]
    names = {p.name for p in (ROOT / "plugins").iterdir() if p.is_dir() and not p.name.startswith(".")}
    versions = {}
    for name in sorted(names):
        for market in marketplaces:
            items = [item["source"] for item in market if item["name"] == name]
            if len(items) != 1:
                raise ValueError(f"missing or duplicated distribution: {name}")
            src = items[0]
            if isinstance(src, dict):
                src = src["path"]
            if (ROOT / src).resolve() != ROOT / "plugins" / name:
                raise ValueError(f"wrong marketplace source: {name}")
        for host in ("codex", "claude"):
            manifest = ROOT / f"plugins/{name}/.{host}-plugin/plugin.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if data["name"] != name or versions.setdefault(name, data["version"]) != data["version"]:
                raise ValueError(f"host version mismatch: {name}")
    if any(len(market) != len(names) for market in marketplaces):
        raise ValueError("unmatched marketplace entry")
    return versions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", action="store_true", help="also run the opt-in isolated CLI exercise")
    args = parser.parse_args()
    if sys.version_info < (3, 9) or not shutil.which("git"):
        parser.error("Python 3.9+ and Git required")
    probe = subprocess.run([sys.executable, "-I", "-B", "-c", "import yaml, markdown_it"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if probe.returncode:
        parser.error(f"{sys.executable} needs PyYAML and markdown-it-py in an isolated tool environment; see scripts/README.md")
    folder = ROOT / "build/validation"
    folder.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(dir=folder, prefix="quality-"))
    print(output, flush=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    commands = {
        "shared": ["scripts/sync-shared.py", "--check"],
        "registration": ["-m", "unittest", "discover", "-s",
                         "plugins/engineer/skills/discover-skills/scripts/tests", "-q"],
        **{name: [str(QUALITY / f"{name}.py")] for name in ("runtime", "markdown_cases", "design_format_cases",
                          "report_format_cases", "document_gate_cases", "impact", "design_cases",
                          "design_probes_cases", "test_run_cases", "preflight_cases", "engineering_cases",
                          "report_draft_cases", "release_cases", "stack_review", "contracts", "changes", "reports",
                          "risk_cases", "coordinator", "compact_contract_cases", "acceptance_cases",
                          "verify_cases", "active_cases", "multi_acceptance_cases", "negative_cases", "review_context_cases",
                          "run_history_cases", "readback_cases",
                          "delivery", "benchmark_cases", "distribution")},
    }
    summary = {"versions": check_distribution(), "python": sys.version, "exit_codes": {}}
    for name, command in commands.items():
        log = output / f"{name}.log"
        with log.open("w", encoding="utf-8") as out:
            code = subprocess.run([sys.executable, "-B", *command], env=env, cwd=ROOT,
                                  stdout=out, stderr=subprocess.STDOUT).returncode
        summary["exit_codes"][name] = code
        print(name, "OK" if not code else f"FAILED: {log}", flush=True)
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if any(summary["exit_codes"].values()):
        for name, code in summary["exit_codes"].items():
            if code:
                print((output / f"{name}.log").read_text(encoding="utf-8", errors="replace")[-4000:], file=sys.stderr)
        return 1
    if args.codex:
        from quality.cli_case import run
        run(ROOT, output)
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(main())
