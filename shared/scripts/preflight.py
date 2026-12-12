#!/usr/bin/env python3
"""Read-only project discovery and working-tree delivery checks. Never runs a project test."""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import subprocess
import sys


SCHEMA = "agent-tools.preflight/1"
SKIP = {".git", "build", "node_modules", ".venv", "venv", "__pycache__", ".dart_tool", "vendor", "target"}
STACKS = {
    "Python": ("pyproject.toml requirements.txt setup.cfg setup.py Pipfile pytest.ini tox.ini", ".py"),
    "Go": ("go.mod go.work", ".go"),
    "TypeScript": ("tsconfig.json", ".ts .mts .cts .tsx"),
    "JavaScript": ("package.json", ".js .mjs .cjs .jsx"),
    "Dart": ("pubspec.yaml", ".dart"),
    "Rust": ("Cargo.toml", ".rs"),
    "JVM": ("pom.xml build.gradle build.gradle.kts", ".java .kt .scala"),
    ".NET": ("", ".cs .fs .csproj .fsproj .sln"),
    "C/C++": ("CMakeLists.txt", ".c .cc .cpp .h .hpp"),
}
MANIFESTS = {file: name for name, (files, _) in STACKS.items() for file in files.split()}
EXTENSIONS = {ext: name for name, (_, exts) in STACKS.items() for ext in exts.split()}
CONFIGS = re.compile(
    r"(?:(?:vitest|jest|playwright|cypress|mocha|vite)\.config\.\w+|tsconfig(?:\.[^/]+)?\.json|"
    r"conftest\.py|dart_test\.yaml|analysis_options\.yaml|Makefile|.*\.(?:csproj|fsproj|sln))$")
TEST_NAME = re.compile(r"^test_.*\.py$|_test\.(?:py|dart|go)$|(?:^|\.)(?:test|spec)\.[mc]?[jt]sx?$|Tests?\.(?:java|kt|cs)$")
SENSITIVE = re.compile(
    r"(?:^|[/._-])(?:auth\w*|security|permissions?|acl|roles?|tokens?|secrets?|credentials?|"
    r"crypto|payments?|billing|migrations?|schema|rollback|cancel\w*|delete|recovery|concurren\w*|"
    r"locks?|transactions?|deploy\w*|release|\.env)(?:[/._-]|$)|权限|鉴权|支付|迁移|并发|撤销|取消|回滚|删除|恢复",
    re.I)
REPORT = "tests/test-report.md"
PROBES = ("build/tests/runs/probe/artifacts/check.txt", "build/tests/datasets/probe/v1/check.txt")


def git(root, *args, data=None, allowed=(0,)):
    command = ["git", "--no-optional-locks", "-C", str(root), *args]
    proc = subprocess.run(command, input=data, capture_output=True, timeout=60,
                          env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
    if proc.returncode not in allowed:
        raise ValueError(proc.stderr.decode(errors="replace").strip() or f"git {args[0]} failed")
    return proc.stdout


def paths(data):
    return [os.fsdecode(item) for item in data.split(b"\0") if item]


def walk(folder, skip=()):
    def failed(exc):
        raise exc

    if folder.is_symlink():
        yield folder
    elif folder.exists():
        for parent, dirs, files in os.walk(folder, onerror=failed):
            dirs[:] = [d for d in dirs if d not in skip]
            for name in dirs:
                if (Path(parent) / name).is_symlink():
                    yield Path(parent) / name
            for name in files:
                yield Path(parent) / name


def inventory(root):
    state = dict(available=False, staged=[], unstaged=[], untracked=[], deleted=[], conflicts=[], partial=[])
    try:
        top = git(root, "rev-parse", "--show-toplevel", allowed=(0, 128))
    except FileNotFoundError:
        top = b""
    if not top or Path(os.fsdecode(top.rstrip(b"\n"))).resolve() != root:
        return state, {str(p.relative_to(root)) for p in walk(root, SKIP)}
    state["available"] = True
    records = paths(git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                        "--ignore-submodules=none", "--no-renames"))
    for record in records:
        xy, file = record[:2], record[3:]
        if xy == "??":
            state["untracked"].append(file)
        elif "U" in xy or xy in {"AA", "DD"}:
            state["conflicts"].append(file)
        else:
            for status, key in zip(xy, ("staged", "unstaged")):
                if status != " ":
                    state[key].append(file)
            if "D" in xy:
                state["deleted"].append(file)
    state["partial"] = sorted(set(state["staged"]) & set(state["unstaged"] + state["untracked"]))
    tracked = set(paths(git(root, "ls-files", "--cached", "-z")))
    state["tracked_build"] = sorted(p for p in tracked if p.startswith("build/") or p == "build")
    return state, (tracked - set(state["deleted"])) | set(state["untracked"])


def discover(root, names, review):
    stacks, configs, tests = set(), [], []
    entries = defaultdict(list)
    for name in sorted(names):
        path = Path(name)
        if set(path.parts[:-1]) & SKIP:
            continue
        file, ext = path.name, path.suffix
        if ext in EXTENSIONS:
            stacks.add(EXTENSIONS[ext])
        if TEST_NAME.search(file):
            tests.append(name)
        if file not in MANIFESTS and not CONFIGS.fullmatch(file):
            continue
        configs.append(name)
        if file in MANIFESTS:
            stacks.add(MANIFESTS[file])
        if file in ("go.mod", "go.work"):
            entries["go test"].append(name)
        if file in ("pom.xml", "build.gradle", "build.gradle.kts", "Cargo.toml"):
            entries[{"pom.xml": "mvn test", "Cargo.toml": "cargo test"}.get(file, "gradle test")].append(name)
        if file in {"pytest.ini", "conftest.py"}:
            entries["pytest"].append(name)
        if file.startswith(("tsconfig.", "jest.", "vitest.", "playwright.", "cypress.")):
            prefix = file.partition(".")[0]
            if prefix == "tsconfig":
                stacks.add("TypeScript")
            else:
                entries[prefix].append(name)
        if file not in {"package.json", "pubspec.yaml", "pyproject.toml", "setup.cfg", "requirements.txt", "Makefile"}:
            continue
        target = root / name
        if not target.is_file() or target.resolve() != target or target.stat().st_size > 1024 * 1024:
            review.append(f"{name} 非普通本地配置或超过 1 MiB，需单独核对")
            continue
        try:
            text = target.read_text(encoding="utf-8")
            if file == "package.json":
                package = json.loads(text)
                if not isinstance(package, dict) or not isinstance(package.get("scripts", {}), dict):
                    raise ValueError("package.json")
                for key in package.get("scripts", {}):
                    if re.fullmatch(r"test(?:[:_-][\w:.-]+)?", key):
                        entries["scripts." + key].append(name)
                if '"typescript"' in text:
                    stacks.add("TypeScript")
            elif file == "pubspec.yaml":
                flutter = bool(re.search(r"(?m)^\s*(?:flutter(?:_test)?:|sdk:\s*flutter\b)", text))
                if flutter:
                    stacks.add("Flutter")
                entries["flutter test" if flutter else "dart test"].append(name)
            elif file == "Makefile":
                if re.search(r"(?m)^test\s*:", text):
                    entries["make test"].append(name)
            elif re.search(r"\bpytest\b", text):
                entries["pytest"].append(name)
        except ValueError:
            review.append(f"{name} 无法解析，需核对测试配置")
    if "Python" in stacks and "pytest" not in entries:
        for test in tests:
            if test.endswith(".py"):
                entries["unittest / pytest"].append(test)
                break
    if not entries and tests:
        entries["候选测试文件"] = tests[:8]
    return dict(stacks=sorted(stacks), configs=configs, test_entries=dict(entries),
                test_count=len(tests), test_examples=tests[:8])


def module_for(name):
    parts = Path(name).parts
    return parts[1] if len(parts) >= 3 and parts[0] in {
        "design-doc", "src", "lib", "pkg", "internal", "services", "packages", "modules", "tests"
    } and parts[1] not in {"support", "external-service"} else None


def risk(files, modules):
    sensitive = [p for p in files if SENSITIVE.search(p)]
    if sensitive:
        level, reasons = "高风险", ["路径涉及敏感操作，核实实际契约", *sensitive]
        checks = ["失败时序、权限与状态保留", "适用的故障对照、恢复和清理"]
    elif len(modules) > 1:
        level, reasons = "跨模块", ["涉及多个可能的模块", *modules]
        checks = ["生产装配、调用方与实际集成边界"]
    elif len(files) == 1:
        level, reasons = "小修", ["仅一个文件且未识别高风险路径"]
        checks = ["最小反例与直接调用方"]
    else:
        level, reasons = "常规", ["多文件或尚无明确变更"]
        checks = ["相关模块、受影响入口与边界回归"]
    return dict(level=level, reasons=reasons, checks=checks,
                delivery="以约定范围完成完整回归、适用集成和独立验收，不能因分级缩小范围")


def issue(rule, file, detail):
    return dict(rule=rule, file=file, detail=detail)


def check_git(root, state, issues, review):
    if not state["available"]:
        issues.append(issue("Git", ".", "无法核验项目根、索引和忽略规则，另核对比较基线与增删"))
        return
    for file in state["conflicts"]:
        issues.append(issue("Git", file, "存在未解决冲突"))
    if state["staged"] and (state["unstaged"] or state["untracked"]):
        review.append("索引与工作树不同，仅交付暂存区时需另测该版本")
    for file in state["tracked_build"]:
        issues.append(issue("产物", file, "build 已进入索引"))
    ignore = root / ".gitignore"
    if (not ignore.is_file() or ignore.is_symlink()
            or "/build/" not in ignore.read_text(encoding="utf-8").splitlines()):
        issues.append(issue("忽略", ".gitignore", "项目根需有 /build/ 规则"))
    if (root / "build").is_symlink():
        issues.append(issue("产物", "build", "不能通过链接写入产物"))
        return
    candidates = set(PROBES)
    for path in walk(root / "build/tests"):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            issues.append(issue("产物", name, "需确认产物不经链接越界"))
        else:
            candidates.add(name)
    raw = git(root, "check-ignore", "--no-index", "-z", "-v", "--stdin",
              data=b"".join(os.fsencode(p) + b"\0" for p in sorted(candidates)), allowed=(0, 1))
    parts = paths(raw)
    ignored = {p for pattern, p in zip(parts[2::4], parts[3::4]) if not pattern.startswith("!")}
    for file in sorted(candidates - ignored):
        issues.append(issue("忽略", file, "最终规则未忽略测试路径"))


def check_tests(root, names, scope, design, issues, review, require_tests):
    modules = {Path(k).parent.name for k, doc in design["documents"].items() if doc["kind"] == "design-module"}
    sources = defaultdict(set)
    forbidden = {".md", ".txt", ".csv", ".json", ".jsonl", ".log", ".xml", ".yaml", ".yml", ".sqlite",
                 ".db", ".png", ".jpg", ".snap", ".pyc", ".class", ".exe", ".zip", ".pdf", ".html"}
    for path in walk(root / "tests"):
        relative = path.relative_to(root)
        name, parts = relative.as_posix(), relative.parts
        if path.is_symlink() or not path.is_file() or name not in names:
            issues.append(issue("准入", name, "测试须为纳入候选的本地普通文件"))
        elif name == REPORT:
            continue
        elif not (len(parts) >= 3 and parts[1] == "support" or
                  len(parts) >= 4 and parts[1] in modules and parts[2] in {"unit", "integration", "support"}):
            issues.append(issue("布局", name, "测试模块、源码目录或唯一报告路径与约定不符"))
        elif not path.suffix or path.suffix.lower() in forbidden or "__pycache__" in parts:
            issues.append(issue("准入", name, "测试目录不能保留数据、配置、文档或执行产物"))
        elif parts[1] != "support" and parts[2] != "support" and path.name not in {"__init__.py", "conftest.py"}:
            sources[parts[1]].add(parts[2])
    if require_tests:
        if not sources:
            issues.append(issue("测试", "tests", "未找到设计模块的持久测试源码"))
        for case in design.get("cases", {}).values():
            module = Path(case["file"]).parent.name
            category = "unit" if case["kind"] == "UT" else "integration"
            if module in scope["modules"] and category not in sources[module]:
                missing = f"tests/{module}/{category}"
                if not any(x["file"] == missing for x in issues):
                    issues.append(issue("测试", missing, "本次涉及模块有设计用例但未找到对应测试源码"))
        if not any(p.startswith("tests/") and p != REPORT for p in scope["files"]):
            review.append("无持久测试改动，逐项确认已有断言能识别本次错误")
        if not any(p.startswith("design-doc/") for p in scope["files"]):
            review.append("无设计改动，核实既有契约、实施时间和状态仍适用")
        review.append("核对完整回归、适用集成、逐实例断言与实际调用，目录或回执不能单独证明覆盖")
    return {module: sorted(items) for module, items in sources.items()}


def check_receipts(root, paths, candidate, issues):
    from snapshot import verify_receipt
    from test_origin import index_instances
    valid, seen, selected = [], set(), {}
    for path in paths:
        try:
            item = verify_receipt(root, path, candidate=candidate)
            if item["run_id"] in seen:
                raise ValueError("重复引用同次执行")
            index_instances(root, item, selected)
            seen.add(item["run_id"])
            valid.append(dict(path=str(path), run_id=item["run_id"], module=item["module"], counts=item["counts"]))
        except (OSError, ValueError) as exc:
            issues.append(issue("回执", str(path), str(exc)))
    return valid


def inspect_project(root, *, plan=False, files=(), receipts=(), docs_only=False, review_only=False):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("expected a project directory")
    if sum((plan, docs_only, review_only)) > 1 or (plan and receipts):
        raise ValueError("select one mode, --plan cannot verify receipts")
    state, names = inventory(root)
    changed = set().union(*(state[k] for k in ("staged", "unstaged", "untracked", "conflicts")))
    requested = set()
    for file in files:
        path = Path(file)
        if (not path.parts or path.is_absolute() or ".." in path.parts or path.parts[0].casefold() == ".git"
                or (root / path).resolve() != root / path or (root / path).is_dir()):
            raise ValueError(f"expected a project-relative file without links: {file}")
        if not plan and path.as_posix() not in names and path.as_posix() not in changed:
            raise ValueError(f"file absent from candidate or not recorded as deleted: {file}")
        requested.add(path.as_posix())
    selected = requested if requested and (plan or review_only) else changed | requested
    scope = dict(requested=sorted(requested), changed=sorted(changed), files=sorted(selected),
                 outside=sorted(changed - requested) if requested else [],
                 modules=sorted({m for p in selected if (m := module_for(p))}))
    issues, review = [], []
    mode = "plan" if plan else "docs-only" if docs_only else "review-only" if review_only else "delivery"
    result = dict(schema=SCHEMA, mode=mode, git=state, scope=scope, risk=risk(scope["files"], scope["modules"]),
                  candidate=None, documents=None, receipts=[], issues=issues, review=review,
                  **discover(root, names, review))
    if not selected:
        review.append("无工作树差异，核对已提交变更、基线与实际范围")
    if scope["outside"]:
        review.append("另核对声明范围外的已有改动与依赖，不自动排除或修改")
    if plan:
        if not state["available"]:
            review.append("未定位 Git 根，按现有文件盘点，无法推断变更")
        return result

    from document_gate import inspect_project as inspect_documents
    from snapshot import snapshot
    check_git(root, state, issues, review)
    if state["available"]:
        try:
            result["candidate"] = snapshot(root)
        except (OSError, ValueError) as exc:
            issues.append(issue("候选", ".", str(exc)))
    if not selected and not review_only:
        issues.append(issue("范围", ".", "未识别工作树变更，已提交内容需指明 --file 并另核对完整基线"))
    if scope["outside"] and not review_only:
        issues.append(issue("范围", ".", "工作树含 --file 清单之外的变更，逐项核对交付归属"))
    changed_inputs = []
    for file in sorted(selected):
        path = Path(file)
        if not (file == REPORT or (not file.startswith("tests/") and path.suffix.lower() in {".md", ".rst"})):
            changed_inputs.append(file)
        if file in state["deleted"] and file not in state["untracked"]:
            continue
        if (file.startswith("build/") or path.suffix.lower() in {".pyc", ".log", ".junit", ".trx"}
                or set(path.parts) & {"__pycache__", ".pytest_cache", ".dart_tool"}):
            issues.append(issue("产物", file, "生成物不能进入交付范围"))
    if docs_only and changed_inputs:
        issues.append(issue("范围", changed_inputs[0], "仅文档检查不能包含实现、测试、配置或未知输入"))
    if REPORT in selected:
        review.append("唯一报告由 validator 独占，另以报告联检和本轮证据核对")
    design = inspect_documents(root, export=True)
    result["documents"] = {key: design[key] for key in ("scope", "format_ok", "documents", "excluded")}
    issues.extend(design["issues"])
    required = bool(changed_inputs) and not review_only
    result["tests"] = check_tests(root, names, scope, design, issues, review, required)
    if required and not receipts:
        issues.append(issue("回执", ".", "实现、测试或配置变更需提供同版正常自测 --receipt"))
    if receipts and result["candidate"]:
        result["receipts"] = check_receipts(root, receipts, result["candidate"], issues)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True, help="consumer project root")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="discover project, risks and entry points only")
    mode.add_argument("--docs-only", action="store_true", help="reject non-document changes")
    mode.add_argument("--review-only", action="store_true", help="local review, no execution evidence required")
    parser.add_argument("--file", dest="files", action="append", default=[], help="project-relative file, repeatable")
    parser.add_argument("--receipt", dest="receipts", action="append", default=[], help="developer receipt, repeatable")
    try:
        result = inspect_project(**vars(parser.parse_args()))
    except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return int(bool(result["issues"]))


if __name__ == "__main__":
    sys.exit(main())
