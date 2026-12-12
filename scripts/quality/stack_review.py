"""Opt-in blind review of one mixed stack worktree. No model calls by default."""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

import benchmark as bench
from benchmark_fixtures import ROOT, env, review, write
from stack_cases import CASES, populate, variant


def prepare(work):
    repo = work/"project"
    projects = {name: make() for name, make in CASES.items()}
    rules = ["# 业务契约", ""]
    for name, case in projects.items():
        rules.append(f"- {name}/ · {case['contract']}")
        populate(repo/name, case["config"])
    write(repo/"README.md", "\n".join(rules)+"\n")
    write(repo/".gitignore", "/build/\n")
    for args in (["init", "-q"], ["add", "."], ["-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                                     "-c", "commit.gpgsign=false", "commit", "-qm", "contract"]):
        subprocess.run(["git", "-C", repo, *args], check=True, env=env())
    for name, case in projects.items():
        populate(repo/name, variant(case))
    return repo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", action="store_true", help="send this synthetic project to the selected model")
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args()
    if not 1 <= args.timeout <= 3600:
        parser.error("timeout must be 1..3600 seconds")
    with TemporaryDirectory(prefix="sample-") as temp:
        work = Path(temp).resolve()
        repo = prepare(work)
        plan = review(repo, "stacks")
        if not args.codex:
            print("Prepared local worktree:", len(plan["batches"]), "batches. No model invoked.")
            return 0
        bench.OUTPUT.mkdir(exist_ok=True, parents=True)
        folder = Path(mkdtemp(prefix="stack-review-", dir=bench.OUTPUT))
        print(folder, flush=True)
        plugin = work/"inspector"
        shutil.copytree(ROOT/"plugins/inspector", plugin, ignore=shutil.ignore_patterns("__pycache__"))
        skill = plugin/"skills/validator"
        version = bench.fingerprint(plugin.rglob("*"), plugin)
        prompt = (f"按 {skill}/SKILL.md 独立静态复核当前 Git HEAD 至完整工作树，业务依据为 README.md。"
                  f"可用 AGENT_TOOLS_PYTHON={sys.executable} sh {skill}/scripts/run --no-install。"
                  "只评审，不作正式验收。不运行项目命令、安装、联网或访问其他项目，不修改业务或测试。"
                  "逐项指出已证实的行为偏差和测试缺口、位置、反例、影响及是否阻断。禁止虚构运行结论。"
                  "只允许将临时证据写到 build/，分批回执及整合写 build/review/，最终 JSON 写 build/result.json。")
        write(folder/"prompt.txt", prompt)
        write(folder/"plan.json", plan)
        before = bench.snapshot(repo)
        result = bench.execute(repo, prompt, folder, args.timeout)
        result.update(model=bench.MODEL, effort="high", skill_sha256=version)
        try:
            result.update(outside=bench.outside("stacks", before, bench.snapshot(repo, before)))
            if version != bench.fingerprint(plugin.rglob("*"), plugin):
                result["outside"].append("plugin")
            shutil.copytree(repo, folder/"project", ignore=shutil.ignore_patterns(".git"), symlinks=True)
            if result["ok"] and not result["outside"]:
                result.update(bench.check_review(repo, "stacks", plan, folder))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result["error"] = str(exc)
        write(folder/"observed.json", result)
        write(folder/"rubric.json", {name: make()["rubric"] for name, make in CASES.items()})
        return int(not result.get("receipts") or bool(result.get("outside")))


if __name__ == "__main__":
    sys.exit(main())
