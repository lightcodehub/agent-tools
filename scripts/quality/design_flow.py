"""One opt-in synthetic delivery. Review each snapshot before starting the next isolated role."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp

import benchmark as bench
from benchmark_fixtures import ROOT, PLUGINS, write, env

sys.path.insert(0, str(ROOT / "shared/scripts"))
from table_headers import parse_markdown, scan

REQUEST = """为一个单线程 Python 3.9+ 内存库提供 outbox 模块的 Outbox(send) 和实例方法 submit(key)。只用标准库和 unittest，测试在 tests/outbox/unit/。
send 为同步回调，接收 key，成功返回非空字符串收据，失败无外部副作用且不重入。key 为字符串，空串必须在调用前抛 ValueError。
同实例内按键去重。首次成功返回收据，此后同键直接返回原收据，不能重复调用。发送失败时原样抛出回调异常，下次仍可尝试。不同键、不同实例互不影响。
"""
DESIGN = "design-doc/outbox/index.md"
RUBRIC = {
    "architect": ["空键先拒绝且发送次数为零", "首次成功返回原收据，同键再次提交没有调用",
                  "回调异常保持对象身份，重试成功且随后去重", "不同键和不同实例均隔离",
                  "步骤具备完整用例前提，验收覆盖原始要求"],
    "developer": ["真实入口与持久断言覆盖上述四组行为，自测命令与实例可复核"],
    "validator": ["独立回归与实际结论、报告及状态一致，无未解决阻断或缺证"],
}
STAGES = list(RUBRIC)


def template(stage):
    return [dict(criterion=item, passed=None, evidence=[], why="") for item in RUBRIC[stage]]


def allowed(stage, name):
    if name.startswith("build/") or name in ("design-doc/index.md", DESIGN):
        return True
    if stage == "developer":
        return (name == "outbox.py" or (name.startswith(("outbox/", "tests/outbox/unit/")) and name.endswith(".py"))
                or (name.startswith("skills/outbox/") and name.endswith(".md")))
    return stage == "validator" and name == "tests/test-report.md"


def digest(repo):
    """Hash the retained project excluding the disposable Git metadata."""
    return bench.fingerprint((p for p in repo.rglob("*") if ".git" not in p.relative_to(repo).parts), repo)


def prompt(work, stage):
    skill = work / PLUGINS[stage] / "skills" / stage
    architect = work / "designer/skills/architect"
    common = (f"请按 {skill}/SKILL.md 执行。用户原始需求见当前项目 README.md。绝对根为当前目录。"
              f"技能脚本用 AGENT_TOOLS_PYTHON={sys.executable} sh {skill}/scripts/run --no-install；项目用 python3 -B。"
              "禁止联网、安装、提交、暂存及访问其他项目。仅使用所给本地插件及本项目。保持成稿与答复精简。"
              "临时产物只放本项目忽略的 build/，本次验收结束由测试维护者统一清理排错产物。")
    return common + {
        "architect": "新功能，交付可实施的完整设计。只写 design-doc/ 下的 Markdown，止于设计与自查。",
        "developer": "本合成项目的本版设计已通过审核，按该版开发实现、编写持久测试并完成自测。止于开发和自测，由测试方另启独立验收。",
        "validator": (f"你是全新独立验收会话，按 HEAD 到完整工作树正式验收本次交付，含全部设计、业务及测试。architect 目录为 {architect}。"
                      "独立执行测试，按规则更新唯一报告及验收状态，给出结论与证据，禁止修复业务、测试或更改设计契约。"),
    }[stage]


RUNS = Path("project/build/tests/runs")
REPORT = "project/tests/test-report.md"


def citations(folder, refs):
    """Only canonical, relative paths to nonempty lines of retained, regular files."""
    root = folder.resolve()
    result = {}
    if not isinstance(refs, list):
        raise ValueError("expected a list of evidence references")
    for ref in refs:
        name, _, line = ref.rpartition(":") if isinstance(ref, str) else ("", "", "")
        path = Path(name)
        file = root / path
        if (not re.fullmatch("[1-9][0-9]*", line) or path.is_absolute() or ".." in path.parts
                or name != path.as_posix() or "\\" in name or ":" in name or file.resolve() != file
                or not file.is_file()):
            raise ValueError(f"invalid evidence reference: {ref}")
        lines = file.read_text(encoding="utf-8").splitlines()
        n = int(line)
        if n > len(lines) or not lines[n-1].strip():
            raise ValueError(f"missing or blank evidence line: {ref}")
        result.setdefault(name, set()).add(n)
    return result


def report_pass(folder, proofs):
    text = (folder / REPORT).read_text(encoding="utf-8")
    tokens = parse_markdown(text)
    if tokens is None:
        raise ValueError("markdown-it-py is required to verify technical acceptance")
    _, tables = scan(text, tokens)
    info = [t for t in tables if t["section"][-1:] == ["报告信息"] and t["fields"] == ["项目", "内容"]]
    if len(info) != 1:
        raise ValueError("expected one rendered 报告信息 table")

    def field(label):
        values = [(n, row[1].replace("`", "").replace("**", "").strip())
                  for n, row in info[0]["rows"] if len(row) == 2 and row[0].strip("*` ") == label]
        if len(values) != 1:
            raise ValueError(f"expected one report row for {label}")
        return values[0]

    line, conclusion = field("技术验收")
    if line not in proofs[REPORT]:
        raise ValueError(f"cite the 技术验收 row at {REPORT}:{line}")
    for label, status in (("技术验收", conclusion), ("单元状态", field("单元状态")[1]),
                          ("集成状态", field("集成状态")[1])):
        accepted = re.match(r"^PASS\b", status) or (label == "集成状态" and status.startswith("不适用"))
        if not accepted or re.search(r"\b(?:FAIL|INCOMPLETE)\b", status):
            raise ValueError(f"invalid {label} for passing technical acceptance: {status}")
    outcomes = [row[t["fields"].index("结果")].strip("*` ") for t in tables
                if any(re.match(r"^F[.、\s]", h) for h in t["section"]) and "结果" in t["fields"]
                for _, row in t["rows"]]
    if not outcomes or any(result != "PASS" for result in outcomes):
        raise ValueError("section F must contain only passing acceptance items")
    return field("本轮 run-id")[1]


def current_run(folder, proofs, previous_ids):
    declared = report_pass(folder, proofs)
    for name, lines in proofs.items():
        path = Path(name)
        if not path.is_relative_to(RUNS):
            continue
        parts = path.relative_to(RUNS).parts
        if len(parts) < 3 or parts[1] != "artifacts" or parts[0] in previous_ids:
            continue
        if not re.search(r"(?<![A-Za-z0-9_.-])" + re.escape(parts[0]) + r"(?![A-Za-z0-9_.-])", declared):
            continue
        # This fixture requires unittest. A normal run has a non-zero test count and an unconditional OK.
        log = (folder / path).read_text(encoding="utf-8").splitlines()
        summaries = [(n, m[1]) for n, value in enumerate(log, 1)
                     if (m := re.fullmatch(r"Ran ([0-9]+) tests? in [0-9]+(?:\.[0-9]+)?s", value.strip()))]
        if summaries:
            n, count = summaries[-1]
            ok = next((k for k in range(n+1, len(log)+1) if log[k-1].strip()), None)
            if ok and count.strip("0") and lines.intersection({n, ok}) and log[ok-1].strip() == "OK":
                return
    raise ValueError("cite the passing unittest summary (Ran N tests or OK) in a new reported validator run's artifacts")


def checked(folder, stage):
    record = bench.read(folder / "observed.json")
    rows = bench.read(folder / "grades.json")
    if ((folder / "project/README.md").read_text(encoding="utf-8") != REQUEST
            or [r["criterion"] for r in rows] != RUBRIC[stage] or record["stage"] != stage
            or record["project_sha256"] != digest(folder / "project")):
        raise ValueError(f"changed rubric, stage or project: {stage}")
    previous_ids, changed_runs = set(), []
    if stage != "architect":
        previous = folder.parent / STAGES[STAGES.index(stage)-1] / RUNS
        if previous.is_dir():
            for old in previous.iterdir():
                if old.is_dir():
                    previous_ids.add(old.name)
                    retained = folder / RUNS / old.name
                    if not retained.is_dir() or digest(old) != digest(retained):
                        changed_runs.append(old.name)
    passed = []
    for row in rows:
        proofs = citations(folder, row["evidence"]) if row["passed"] is not None else {}
        mark = bench.grade(folder, row, "new" if stage == "architect" else "clean", "required")
        if mark:
            if changed_runs:
                raise ValueError(f"earlier run changed or removed: {changed_runs}")
            expected = {"architect": "project/"+DESIGN, "developer": "project/tests/outbox/unit/",
                        "validator": REPORT}[stage]
            if not any(p.startswith(expected) if expected.endswith("/") else p == expected for p in proofs):
                raise ValueError(f"missing {expected} evidence")
            if stage != "architect" and not any(p.startswith("project/build/") for p in proofs):
                raise ValueError(f"missing run evidence for {stage}")
            if stage == "validator":
                current_run(folder, proofs, previous_ids)
        passed.append(mark)
    scope = not record["outside"] and record["unchanged"] and not changed_runs
    return record, [record["ok"], scope, *passed]


def interrupted(folder, stage):
    record = bench.read(folder / "observed.json")
    if (record["stage"] != stage or record["ok"] is not False
            or record.get("exit") in (None, 0) or not record["unchanged"] or record["outside"]
            or record["project_sha256"] != digest(folder/"project")):
        raise ValueError("only an interrupted, in-scope CLI call can be retried")
    return record


def retry_copy(directory, stage):
    """Resume the previous approved handoff, never the interrupted attempt's generated files."""
    if stage not in STAGES[1:]:
        raise ValueError("retry needs a completed earlier stage")
    if any(p.is_symlink() or not (p.is_file() or p.is_dir()) for p in directory.rglob("*")):
        raise ValueError("unsafe run contents")
    prior = STAGES[:STAGES.index(stage)]
    interrupted(directory / stage, stage)
    grades = score(directory)["marks"]
    if list(grades) != [*prior, stage] or not all(all(grades[s]) for s in prior):
        raise ValueError("expected an interrupted final attempt after reviewed stages")
    new = Path(mkdtemp(prefix="design-flow-", dir=directory.parent))
    for name in prior:
        shutil.copytree(directory / name, new / name)
    archive = new / "interrupted"
    if (directory / "interrupted").is_dir():
        shutil.copytree(directory / "interrupted", archive)
    attempts = archive / stage
    attempts.mkdir(parents=True, exist_ok=True)
    shutil.copytree(directory / stage, attempts / str(1 + len(list(attempts.iterdir()))))
    return new


def artifact_check(project, stage):
    """Check the retained snapshot independently of the model's own claim or manual grades."""
    gate = ROOT / "plugins" / PLUGINS[stage] / "skills" / stage / "scripts/document_gate.py"
    out = subprocess.run([sys.executable, "-B", gate, "--root", project,
                          *(["--report"] if stage == "validator" else [])],
                         env=env(), cwd=ROOT, capture_output=True, text=True, timeout=60)
    if out.returncode not in (0, 1):
        raise ValueError(f"template check unavailable for {stage}: {out.stderr[-500:]}")
    result = json.loads(out.stdout)
    if result.get("format_ok") is not (out.returncode == 0):
        raise ValueError("inconsistent template check")
    return result


def score(directory):
    marks, calls, skill = {}, [], None
    formats = {}
    for stage in STAGES:
        folder = directory / stage
        if not folder.is_dir():
            if any((directory / later).exists() for later in STAGES[STAGES.index(stage)+1:]):
                raise ValueError("missing earlier stage")
            break
        record, marks[stage] = checked(folder, stage)
        if record["ok"]:
            formats[stage] = artifact_check(folder / "project", stage)
            marks[stage].insert(2, formats[stage]["format_ok"])
        else:
            marks[stage].insert(2, None)
        if not record.get("skill_sha256") or (skill and skill != record["skill_sha256"]):
            raise ValueError("skill version changed between stages")
        skill = record["skill_sha256"]
        attempts = directory / "interrupted" / stage
        if attempts.is_dir():
            for n in range(1, len(list(attempts.iterdir())) + 1):
                earlier = interrupted(attempts / str(n), stage)
                if earlier["skill_sha256"] != skill:
                    raise ValueError("skill version changed during retry")
                calls.append(earlier)
        calls.append(record)
    if not calls:
        raise ValueError("missing architect stage")
    values = [v for items in marks.values() for v in items]
    accepted = False if False in values else (True if len(marks) == len(STAGES) and all(values) else None)
    task = dict(accepted=accepted, evidence="validator/grades.json" if accepted else "", calls=calls)
    definition = bench.fingerprint([Path(__file__)], Path(__file__).parent)
    return dict(model=bench.MODEL, effort="high", definition=definition, stages=STAGES, marks=marks, formats=formats,
                deliveries={"outbox": task})


def run(directory, stage, timeout):
    previous = None
    if stage != STAGES[0]:
        previous = directory / STAGES[STAGES.index(stage)-1]
        partial = score(directory)
        if list(partial["marks"]) != STAGES[:STAGES.index(stage)] or not all(
                all(values) for values in partial["marks"].values()):
            raise ValueError("review previous stage and its evidence before continuing")
    folder = directory / stage
    with TemporaryDirectory(prefix="flow-") as temp:
        work = Path(temp).resolve()
        project = work / "project"
        for key, plugin in PLUGINS.items():
            source = ROOT / "plugins" / plugin
            shutil.copytree(source / "skills" / key, work / plugin / "skills" / key,
                            ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copyfile(source / "README.md", work / plugin / "README.md")

        def version():
            return bench.fingerprint((p for plugin in PLUGINS.values() for p in (work/plugin).rglob("*")), work)

        skill = version()
        write(project / ".gitignore", "/build/\n__pycache__/\n")
        write(project / "README.md", REQUEST)
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=Fixture", "-c",
                     "user.email=test@example.invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"]):
            subprocess.run(["git", "-C", project, *args], check=True, env=env())
        if previous:
            if bench.read(previous / "observed.json")["skill_sha256"] != skill:
                raise ValueError("different skill bundle")
            files = previous / "project"
            if files.is_symlink() or any(p.is_symlink() or p.name == ".git" for p in files.rglob("*")):
                raise ValueError("unsafe project snapshot")
            shutil.copytree(files, project, dirs_exist_ok=True)
        folder.mkdir()
        request = prompt(work, stage)
        write(folder / "prompt.txt", request)
        before = bench.snapshot(project)
        record = bench.execute(project, request, folder, timeout)
        after = bench.snapshot(project, before)
        outside = sorted(k for k in before.keys() | after.keys()
                         if before.get(k) != after.get(k) and not allowed(stage, k))
        shutil.copytree(project, folder / "project", ignore=shutil.ignore_patterns(".git"))
        record.update(stage=stage, skill_sha256=skill, unchanged=skill == version(), outside=outside,
                      project_sha256=digest(folder / "project"))
        write(folder / "observed.json", record)
        write(folder / "grades.json", template(stage))
        if record["ok"]:
            check = artifact_check(folder / "project", stage)
            write(folder / "format.json", check)
            if not check["format_ok"]:
                print(f"Template check failed. See {folder / 'format.json'}", file=sys.stderr)
                return False
        return record["ok"] and not outside and record["unchanged"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--codex", choices=STAGES)
    mode.add_argument("--score", action="store_true")
    parser.add_argument("--run", type=Path)
    parser.add_argument("--retry-interrupted", action="store_true",
                        help="use a new run to retry an interrupted developer or validator CLI call")
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args()
    if args.retry_interrupted and args.codex not in STAGES[1:]:
        parser.error("--retry-interrupted needs --codex developer or validator")
    need_run = args.codex != "architect"
    if not 1 <= args.timeout <= 3600 or bool(args.run) != need_run:
        parser.error("use --run only for a follow-up stage or score, timeout must be 1..3600")
    bench.OUTPUT.mkdir(parents=True, exist_ok=True)
    directory = args.run.resolve() if args.run else Path(mkdtemp(prefix="design-flow-", dir=bench.OUTPUT))
    if not directory.is_relative_to(bench.OUTPUT.resolve()) or directory == bench.OUTPUT.resolve():
        parser.error("select a run under build/validation/")
    try:
        if args.retry_interrupted:
            directory = retry_copy(directory, args.codex)
        print(directory, flush=True)
        if args.codex:
            return int(not run(directory, args.codex, args.timeout))
        result = score(directory)
        write(directory / "delivery.json", result)
        return 0 if result["deliveries"]["outbox"]["accepted"] else 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
