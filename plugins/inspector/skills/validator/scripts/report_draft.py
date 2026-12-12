#!/usr/bin/env python3
"""Render a validator draft to stdout or create a new ignored artifact and print its gaps."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess

from coverage_map import inventory, match_cases
from delivery import digest
from table_headers import displayed, parse_markdown
from snapshot import local, project, require_ignored, snapshot, verify_receipt

ASSETS = Path(__file__).resolve().parent.parent / "assets"
TODO = "待核"
RESULTS = dict(通过="PASS", 失败="FAIL", 跳过="SKIPPED", 未实现="NOT_IMPLEMENTED", 未运行="NOT_RUN")


def literal(value):
    text = str(value).replace("\r", "\\r").replace("\n", "\\n").replace("|", r"\|")
    ticks = "`" * (max((len(s) for s in re.findall(r"`+", text)), default=0) + 1)
    if text.startswith(("`", " ")) or text.endswith(("`", " ")):
        text = " " + text + " "
    return ticks + text + ticks


def template(name):
    source = (ASSETS / (name + "-test-report.md" if name else "test-report.md")).read_text(encoding="utf-8")
    source = re.sub(r"(?s:<!--.*?-->)|^>.*$", "", source, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", source).strip()


def fill(body, fields):
    lines = []
    for line in body.splitlines():
        key = line.split(" | ")[0][2:] if line.startswith("| ") else None
        if key in fields:
            line = f"| {key} | {fields[key]} |"
        elif line.startswith("- ") and line[2:].partition("：")[0] in fields:
            label = line[2:].partition("：")[0]
            line = f"- {label}：{fields[label]}"
        elif "{" in line or "PASS / FAIL" in line:
            line = re.sub(r"\{[^{}]+\}", TODO, line)
            line = line.replace("PASS / FAIL / INCOMPLETE", TODO)
        lines.append(line)
    return "\n".join(lines)


def table(body, column, rows):
    start = body.index("| " + column + " |")
    end = body.find("\n\n", start)
    end = end if end >= 0 else len(body)
    header = body[start:end].splitlines()[:2]
    data = ["| " + " | ".join(map(str, row)) + " |" for row in rows]
    return body[:start] + "\n".join(header + data) + body[end:]


def duration(run):
    start, end = (datetime.fromisoformat(run[k].replace("Z", "+00:00")) for k in ("started_at", "ended_at"))
    return (end - start).total_seconds()


def status(runs):
    if any(r["status"] in {"ERROR", "FAIL"} or r["counts"].get("FAIL") for r in runs):
        return "FAIL"
    return "INCOMPLETE"


def environment(run):
    env = run["environment"]
    return literal(" ".join(str(env[k]) for k in ("platform", "python", "timezone") if k in env) or TODO)


def execution(runs):
    return "、".join(r["started_at"] + " 至 " + r["ended_at"] for r in runs) or "未知，未提供执行回执"


def progress(runs):
    if not runs:
        return "待核，未提供执行回执"
    if all(r["exit_code"] is None for r in runs):
        return "未启动"
    if status(runs) == "FAIL":
        return "失败"
    if all(r["status"] in {"PASS", "SKIPPED"} for r in runs):
        return "已完成"
    return "待核，执行不完整或结果未知"


def scenario_text(raw):
    """Render as inline prose, not a heading: comparison operators and multiplication must survive."""
    tokens = parse_markdown(raw)
    if not tokens:
        return TODO
    cells = [t for t in tokens if t.type == "inline"]
    if len(cells) != 1 or any(n.type in ("html_inline", "image") for n in cells[0].children):
        return TODO
    return displayed(cells[0]) or TODO


def test_file(root, run, tag, name):
    """Resolve only conventional unittest discovery IDs with an explicit start directory."""
    argv = run["argv"]
    folder = Path("tests") / run["module"] / ("unit" if tag == "UT" else "integration")
    if (run["framework"] != "unittest" or "discover" not in argv or argv.count("-s") != 1
            or {"-t", "--top-level-directory", "--start-directory"}.intersection(argv)):
        return TODO
    start = argv.index("-s") + 1
    parts = name.split(" ", 1)[0].split(".")[:-2]
    if (start >= len(argv) or root/argv[start] != root/folder or not parts
            or not all(part.isidentifier() for part in parts)):
        return TODO
    path = folder.joinpath(*parts).with_suffix(".py")
    return literal(path.as_posix()) if local(root, path).is_file() else TODO


def suite(root, tag, runs, links, definitions, common):
    letter, label, asset = ("A", "单元", "unit") if tag == "UT" else ("B", "集成", "integration")
    sections = re.split(r"(?=^### [AB]\.\d )", template(asset), flags=re.M)
    titles = [part.splitlines()[0] for part in sections]
    groups, counts, commands, errors = defaultdict(list), Counter(), [], []
    for run in runs:
        groups[run["module"]].append(run)
        counts.update(run["counts"])
        code = run["exit_code"] if run["exit_code"] is not None else "—"
        command = literal(run["command"])
        result = f'{run["status"]}，{duration(run):g} 秒，{literal(run["run_id"])}'
        commands.append([command, literal(run["cwd"]), tag, run["module"], code, result])
        if run["status"] in {"ERROR", "UNKNOWN", "NOT_RUN"}:
            errors.append(f"#### 执行错误\n\n- 命令：{command}\n- 退出码：{code}\n- 原因：{literal(run['reason'] or TODO)}")
    state = status(runs)
    summary = dict(common, 测试日期=execution(runs), 实际测试范围="、".join(groups) or TODO, 执行情况=progress(runs),
                   用例盘点="不完整，待核设计、实际发现及未运行范围", 测试命令="见下表",
                   测试框架="、".join(sorted({literal(r["framework"]) for r in runs})) or TODO,
                   运行环境="、".join(sorted({environment(r) for r in runs})) or TODO,
                   总执行时间=f"{sum(map(duration, runs)):g} 秒（命令累计）" if runs else TODO,
                   模块数=len(groups), 测试实例数="未知", 通过率="未知")
    summary[label + "状态"] = state
    summary.update({key: f"已知 {counts[code]}" for key, code in RESULTS.items()})
    info = fill(sections[1].strip(), summary)
    sections[1] = table(info, "命令", commands or [[TODO, TODO, tag, TODO, "—", "未提供回执"]])
    sections[2] = fill(sections[2], summary)
    aggregate, details = [], []
    for i, (module, group) in enumerate(groups.items(), 1):
        subtotal, rows = Counter(), []
        for run in group:
            subtotal.update(run["counts"])
            for case in run["cases"]:
                name, outcome = case["name"], case["status"]
                ids = links.get((tag, module, name), [])
                identity = "、".join(map(literal, ids)) or "待核用例编号"
                sources = [definitions[k]["row"] for k in ids]
                scenario = "、".join(literal(scenario_text(row.get("测试场景", row.get("场景与输入", TODO))))
                                    for row in sources)
                types = {row.get("类型", TODO) for row in sources}
                kind = next(iter(types)) if len(types) == 1 and types <= {"正常", "异常", "边界"} else TODO
                note = literal(run["run_id"]) if len(group) > 1 else "—"
                source = test_file(root, run, tag, name)
                if outcome == "FAIL":
                    detail = sections[5][sections[5].index("- 测试文件"):]
                    errors.append("#### " + identity + "\n\n" + fill(detail, {"测试名称": literal(name), "测试文件": source}))
                    note = f"见 §{letter}.4"
                elif outcome != "PASS":
                    note = TODO
                rows.append([identity, scenario or TODO, kind, source, literal(name), outcome, "—", note])
        state = status(group)
        aggregate.append([f"[{module}](../design-doc/{module}/index.md)", "未知",
                          *(f"已知 {subtotal[s]}" for s in RESULTS.values()), state])
        block = sections[4].split(f"#### {letter}.3.2")[0].split("\n", 1)[1].strip()
        block = block.replace(f"{letter}.3.1 {{模块A}}", f"{letter}.3.{i} {module}").replace("{module-a}", module)
        block = fill(block, {"模块状态": state, "测试文件": "、".join(sorted({row[3] for row in rows})) or TODO})
        details.append(table(block, "用例编号", rows))
    absent = "\n\n模块未知，未提供本类执行回执，待核设计和测试发现结果。"
    sections[3] = table(sections[3], "模块", aggregate) if groups else titles[3] + absent
    sections[4] = titles[4] + ("\n\n" + "\n\n".join(details) if groups else absent)
    sections[5] = titles[5] + "\n\n" + ("\n\n".join(errors) or "待核失败及执行错误")
    sections[6] = titles[6] + "\n\n回执未提供覆盖率，待核。" if tag == "UT" else fill(sections[6], {})
    sections[7] = fill(sections[7], summary)
    return "\n\n".join(part.strip() for part in sections)


def read_mapping(root, mapping, candidate):
    data = json.loads(local(root, mapping).read_text(encoding="utf-8")) if mapping else {}
    if not isinstance(data, dict):
        raise ValueError("expected a cases mapping")
    if "index_sha256" in data or "coverage" in data:
        # Only borrow associations. Every observed name and result comes from the validator.
        require_ignored(root, mapping)
        expected = data.pop("index_sha256", None)
        if (expected != digest(data) or data.get("schema") != 1
                or data.get("candidate") != candidate):
            raise ValueError("stale or changed handoff")
        data = {"cases": data["coverage"]["matched"]}
    if not isinstance(data.get("cases", {}), dict):
        raise ValueError("expected a cases mapping")
    return data


def write_draft(root, output, body, definitions, links, instances):
    path = local(root, output)
    relative = path.relative_to(root)
    if (len(relative.parts) != 6 or relative.parts[:3] != ("build", "tests", "runs")
            or path.parent.name != "artifacts" or path.suffix != ".md"):
        raise ValueError("expected build/tests/runs/<run-id>/artifacts/<draft>.md")
    require_ignored(root, path.parent)
    require_ignored(root, path)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(body + "\n")
    pending = defaultdict(list)
    section = "草稿"
    for line, value in enumerate(body.splitlines(), 1):
        if value.startswith(("## ", "### ")):
            section = value.split()[1].rstrip(".")
        if any(marker in value for marker in (TODO, "未知", "INCOMPLETE")):
            spans = pending[section]
            if spans and spans[-1][1] == line-1:
                spans[-1][1] = line
            else:
                spans.append([line, line])
    ranges = {key: ",".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)
              for key, spans in pending.items()}
    missing = sorted(definitions.keys() - {key for ids in links.values() for key in ids})
    return json.dumps(dict(draft=relative.as_posix(), pending_lines=ranges,
                           unmapped_instances=len(instances - links.keys()),
                           missing_cases=len(missing), first_missing=missing[:10]), ensure_ascii=False)


def draft(root, ut, it=(), mapping=None, no_it=False, output=None):
    root = project(root)
    candidate = snapshot(root)
    groups, seen, instances = {}, set(), set()
    for tag, paths in (("UT", ut), ("IT", it)):
        groups[tag] = []
        for path in paths:
            run = verify_receipt(root, path, role="validator", require_pass=False, candidate=candidate)
            if (run["run_id"] in seen or not re.fullmatch(r"\w+(?:[.-]\w+)*", run["module"])
                    or run["status"] not in {"PASS", "FAIL", "SKIPPED", "ERROR", "NOT_RUN", "UNKNOWN"}):
                raise ValueError("invalid or repeated run")
            seen.add(run["run_id"])
            for item in run["cases"]:
                if item["status"] not in (*RESULTS.values(), "ERROR") or not isinstance(item["name"], str):
                    raise ValueError("unknown instance result")
                key = (tag, run["module"], item["name"])
                if key in instances:
                    raise ValueError("duplicate instance, use the final attempt only")
                instances.add(key)
            groups[tag].append(run)
    runs = groups["UT"] + groups["IT"]
    data = read_mapping(root, mapping, candidate)
    definitions = inventory(root)[0]
    if no_it:
        if (it or any(k.rsplit("-", 2)[1] == "IT" for k in definitions)
                or any(path.is_symlink() or path.is_file() or any(path.iterdir())
                       for path in (root/"tests").glob("*/integration"))):
            raise ValueError("--no-it conflicts with integration evidence")
        del groups["IT"]
    links = defaultdict(list)
    for key, names in match_cases(root, runs, data, definitions=definitions).items():
        for name in names:
            target = (key.rsplit("-", 2)[1], definitions[key]["module"], name)
            if target not in instances:
                raise ValueError(f"wrong suite for {key}")
            links[target].append(key)
    common = dict(项目名称=literal(root.name)+"（待核）", 源码版本="工作树 "+literal(candidate))
    target = "见 A.0" if no_it else "见 A.0、B.0"
    fields = dict(common, 执行时间与环境=execution(runs)+"，"+target, 项目根目录=literal(root),
                  测试命令与耗时=target, 单元状态=status(groups["UT"]),
                  集成状态="不适用" if no_it else status(groups["IT"]),
                  技术验收="待核，须独立判定", 技术验收结论="待核，须独立判定")
    fields["本轮 run-id"] = "、".join(literal(r["run_id"]) for r in runs)
    for field, folder in (("产物位置", "artifacts"), ("数据位置", "data")):
        fields[field] = "、".join(literal(f"build/tests/runs/{r['run_id']}/{folder}/") for r in runs)
    head, tail = fill(template(""), fields).split("\n## C.", 1)
    head = head.replace("# 测试报告", "# 测试报告\n\n> 草稿，待核盘点、映射、执行边界、审查与技术结论。", 1)
    parts = [suite(root, tag, items, links, definitions, common) for tag, items in groups.items()]
    body = "\n\n".join([head.strip(), *parts, "## C." + tail])
    if output is not None:
        return write_draft(root, output, body, definitions, links, instances)
    return body


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--ut", action="append", required=True)
    integration = parser.add_mutually_exclusive_group()
    integration.add_argument("--it", action="append", default=[])
    integration.add_argument("--no-it", action="store_true", help="confirmed no designed or actual integration cases")
    parser.add_argument("--map", dest="mapping", type=Path, help="reviewed cases mapping or same-candidate handoff")
    parser.add_argument("--output", type=Path, help="new .md file in an existing ignored run artifacts directory")
    try:
        print(draft(**vars(parser.parse_args())))
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
