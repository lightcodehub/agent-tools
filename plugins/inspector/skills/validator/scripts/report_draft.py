#!/usr/bin/env python3
"""Render a validator draft to stdout or create a new ignored artifact and print its gaps."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

from case_refs import citations
from coverage_map import inventory, match_cases, stated_ids
from delivery import digest
from read_section import sections as design_sections
from table_headers import displayed, parse_markdown
from snapshot import local, project, require_ignored, snapshot, verify_receipt

ASSETS = Path(__file__).resolve().parent.parent / "assets"
TODO = "待核"
DRAFT_NOTICE = "> 草稿，待核盘点、映射、执行边界、审查与技术结论。"
PENDING = re.compile(r"(?<!\w)待核(?:用例编号|失败及执行错误|设计、实际发现及未运行范围|设计和测试发现结果)?(?!\w)")
RESULTS = dict(通过="PASS", 失败="FAIL", 跳过="SKIPPED", 未实现="NOT_IMPLEMENTED", 未运行="NOT_RUN")
FACT_FIELDS = (
    "项目名称", "本次实施范围", "验证执行上下文", "数据集", "技术验收",
    "前置条件与替身", "数据隔离", "位置例外", "资源清理", "产物保留", "源码准入", "Git 忽略与索引",
    "拟提交内容", "文档一致性", "验证限制", "原需求核对", "独立反例与风险", "审查范围与基线",
    "设计、调用与断言", "审查完成情况", "文档核验", "架构粒度", "跨模块契约与验证边界",
    "功能覆盖与粒度", "公共代码规范", "结论依据", "文档交付", "范围外历史问题", "状态回写", "后续处理",
)
IT_FIELDS = ("计划测试范围", "项目内真实协作", "Mock 边界", "运行条件", "未满足条件")
BOUNDARY = ("参与模块", "真实调用范围", "Mock 边界", "运行条件")
FAILURE = ("失败位置", "错误摘要", "预期结果", "实际结果", "建议处理")
DECISIONS = {"PASS", "FAIL", "INCOMPLETE"}


def has_pending(line):
    """Recognise report placeholders without flagging prose such as 已核对待核清单."""
    return DRAFT_NOTICE in line or bool(PENDING.search(line))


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
    heading = re.search(r"^\| " + re.escape(column) + r" \|.*\n\| ---", body, re.M)
    if not heading:
        raise ValueError(f"expected table starting with {column}")
    start = heading.start()
    end = body.find("\n\n", start)
    end = end if end >= 0 else len(body)
    header = body[start:end].splitlines()[:2]
    data = ["| " + " | ".join(map(str, row)) + " |" for row in rows]
    return body[:start] + "\n".join(header + data) + body[end:]


def duration(run):
    start, end = (datetime.fromisoformat(run[k].replace("Z", "+00:00")) for k in ("started_at", "ended_at"))
    return (end - start).total_seconds()


def status(runs, complete=False):
    if any(r["status"] in {"ERROR", "FAIL"} or r["counts"].get("FAIL") for r in runs):
        return "FAIL"
    if complete and runs and all(r["status"] == "PASS" for r in runs):
        return "PASS"
    return "INCOMPLETE"


def environment(run):
    env = run["environment"]
    values = [env.get("platform", TODO)]
    if env.get("python"):
        values.append("Python " + env["python"])
    if env.get("runner"):
        values.append("runner " + env["runner"])
    return literal(" ".join(values))


def execution(runs):
    def stamp(raw):
        value = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
        return value.strftime("%Y-%m-%d %H:%M:%S.%f UTC")

    return "、".join(stamp(r["started_at"]) + " 至 " + stamp(r["ended_at"]) for r in runs) or "未知，未提供执行回执"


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


def quantity(value, complete):
    return str(value) if complete else f"已知 {value}"


def case_source(root, run, tag, name, ids, files):
    source = test_file(root, run, tag, name)
    supplied = {literal(files[key]) for key in ids if key in files}
    if supplied:
        if len(supplied) != 1 or (source != TODO and source not in supplied):
            raise ValueError(f"conflicting test files for {name}")
        return supplied.pop()
    return source


def suite(root, tag, runs, links, definitions, common, complete, facts):
    letter, label, asset = ("A", "单元", "unit") if tag == "UT" else ("B", "集成", "integration")
    fields = facts.get("fields", {})
    sections = re.split(r"(?=^### [AB]\.\d )", template(asset), flags=re.M)
    titles = [part.splitlines()[0] for part in sections]
    groups, counts, commands, errors = defaultdict(list), Counter(), [], []
    for run in runs:
        groups[run["module"]].append(run)
        counts.update(run["counts"])
        code = run["exit_code"] if run["exit_code"] is not None else "—"
        command = literal(run["command"])
        href = "../build/tests/runs/" + quote(run["run_id"], safe="") + "/artifacts/receipt.json"
        result = f'{run["status"]}，{duration(run):g} 秒，{literal(run["run_id"])} [回执]({href})'
        commands.append([command, literal(run["cwd"]), tag, run["module"], code, result])
        if run["status"] in {"ERROR", "UNKNOWN", "NOT_RUN"}:
            errors.append(f"#### 执行错误\n\n- 命令：{command}\n- 退出码：{code}\n- 原因：{literal(run['reason'] or TODO)}")
    state = status(runs, complete)
    total = sum(counts.values())
    rate = f"{100 * counts['PASS'] / total:.2f}".rstrip("0").rstrip(".") + "%" if total else "—"
    summary = dict(common, 测试日期=execution(runs), 实际测试范围="、".join(groups) or TODO, 执行情况=progress(runs),
                   用例盘点="完整" if complete else "不完整，待核设计、实际发现及未运行范围", 测试命令="见下表",
                   测试框架="、".join(sorted({literal(r["framework"]) for r in runs})) or TODO,
                   运行环境="、".join(sorted({environment(r) for r in runs})) or TODO,
                   总执行时间=f"{sum(map(duration, runs)):g} 秒（命令累计）" if runs else TODO,
                   模块数=len(groups), 测试实例数=total if complete else "未知", 通过率=rate if complete else "未知")
    if tag == "IT":
        summary["计划测试范围"] = fields.get("计划测试范围", TODO)
    summary[label + "状态"] = state
    summary.update({key: quantity(counts[code], complete) for key, code in RESULTS.items()})
    if complete:
        summary["盘点缺失范围"] = "无"
        for field in ("跳过", "未实现", "未运行"):
            if not counts[RESULTS[field]]:
                summary[field + "用例"] = "无"
    if state == "PASS":
        summary["本次" + label + "验证结论"] = f"本轮盘点的 {total} 个{label}测试实例全部通过。"
        summary["阻塞问题"] = "本轮测试执行无阻塞。"
    info = fill(sections[1].strip(), summary)
    sections[1] = table(info, "命令", commands or [[TODO, TODO, tag, TODO, "—", "未提供回执"]])
    retries = facts.get("retries", {}).get(tag)
    if facts.get("no_retries") or retries is not None:
        sections[1] = table(sections[1], "测试范围", retries or [["无", "—", "—", "—"]])
    sections[2] = fill(sections[2], summary)
    aggregate, details, skipped = [], [], []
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
                types = {definitions[k]["row"].get("类型", facts.get("types", {}).get(k, TODO)) for k in ids}
                kind = next(iter(types)) if len(types) == 1 and types <= {"正常", "异常", "边界"} else TODO
                note = literal(run["run_id"]) if len(group) > 1 else "—"
                source = case_source(root, run, tag, name, ids, facts.get("files", {}))
                diagnostic = facts.get("diagnostics", {}).get((run["run_id"], name), [])
                if outcome == "FAIL":
                    detail = sections[5][sections[5].index("- 测试文件"):]
                    info = dict(zip(FAILURE, diagnostic), 测试名称=literal(name), 测试文件=source)
                    errors.append("#### " + identity + "\n\n" + fill(detail, info))
                    note = f"见 §{letter}.4"
                elif outcome == "SKIPPED":
                    note = diagnostic[0] if diagnostic else TODO
                    skipped.append(identity + " " + literal(name) + "，" + note)
                elif outcome != "PASS":
                    note = TODO
                rows.append([identity, scenario or TODO, kind, source, literal(name), outcome, "—", note])
        state = status(group, complete)
        aggregate.append([f"[{module}](../design-doc/{module}/index.md)", len(rows) if complete else "未知",
                          *(quantity(subtotal[s], complete) for s in RESULTS.values()), state])
        block = sections[4].split(f"#### {letter}.3.2")[0].split("\n", 1)[1].strip()
        block = block.replace(f"{letter}.3.1 {{模块A}}", f"{letter}.3.{i} {module}").replace("{module-a}", module)
        meta = {"模块状态": state, "测试文件": "、".join(sorted({row[3] for row in rows})) or TODO}
        if tag == "IT":
            meta.update(zip(BOUNDARY, facts.get("integration", {}).get(module, [])))
        block = fill(block, meta)
        details.append(table(block, "用例编号", rows))
    absent = "\n\n模块未知，未提供本类执行回执，待核设计和测试发现结果。"
    sections[3] = table(sections[3], "模块", aggregate) if groups else titles[3] + absent
    sections[4] = titles[4] + ("\n\n" + "\n\n".join(details) if groups else absent)
    sections[5] = titles[5] + "\n\n" + ("\n\n".join(errors) or ("无。" if complete else "待核失败及执行错误"))
    if tag == "UT":
        sections[6] = titles[6] + "\n\n" + fields.get("覆盖率", "本轮执行回执未提供覆盖率。")
    else:
        sections[6] = fill(sections[6], fields)
    if complete and (skipped or errors):
        if skipped:
            summary["跳过用例"] = "、".join(skipped)
        summary["本次" + label + "验证结论"] = (
            f"本轮 {total} 个{label}实例中，{counts['PASS']} 个通过，{counts['FAIL']} 个失败，{len(skipped)} 个跳过。")
        summary["阻塞问题"] = f"失败及错误见 §{letter}.4。" if errors else "跳过的实例未取得执行证据。"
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
        if has_pending(value) or "未知" in value or "INCOMPLETE" in value:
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


def check_cells(row, sizes):
    if (not isinstance(row, list) or len(row) not in sizes
            or any(not isinstance(s, str) or not s.strip() or s.splitlines() != [s]
                   or re.search(r"(?<!\\)\|", s) for s in row)):
        raise ValueError(f"expected {sizes} nonempty single-line Markdown cells, escape pipes")


def read_facts(root, facts, groups, definitions):
    if isinstance(facts, (str, Path)):
        facts = json.loads(local(root, facts).read_text(encoding="utf-8"))
    allowed = {"complete", "no_retries", "fields", "issues", "history", "criteria", "integration",
               "types", "files", "diagnostics", "retries"}
    if not isinstance(facts, dict) or facts.keys()-allowed:
        raise ValueError("unknown report inputs, expected " + ", ".join(sorted(allowed)))
    for key in ("fields", "criteria", "integration", "types", "files", "retries"):
        if not isinstance(facts.get(key, {}), dict):
            raise ValueError(f"expected object for {key}")
    fields = facts.get("fields", {})
    unknown = fields.keys()-set(FACT_FIELDS+IT_FIELDS+("复验范围", "基线", "覆盖率", "数据位置"))
    if unknown:
        raise ValueError(f"unknown or computed fields: {sorted(unknown)}")
    check_cells(list(fields.values()), (len(fields),))
    if "技术验收" in fields and fields["技术验收"] not in DECISIONS:
        raise ValueError("invalid technical decision")
    tags = facts.get("complete", [])
    if not isinstance(tags, list) or set(tags)-groups.keys() or type(facts.get("no_retries", False)) is not bool:
        raise ValueError("complete must list applicable suites, no_retries must be boolean")
    for key, count in (("history", 5), ("issues", 6)):
        if not isinstance(facts.get(key, []), list):
            raise ValueError(f"expected {key} rows")
        for row in facts.get(key, []):
            check_cells(row, (count,))
    for tag, rows in facts.get("retries", {}).items():
        if facts.get("no_retries") or tag not in groups or not isinstance(rows, list):
            raise ValueError("invalid or conflicting retry record")
        for row in rows:
            check_cells(row, (4,))
    for module, row in facts.get("integration", {}).items():
        if module not in {r["module"] for r in groups.get("IT", [])}:
            raise ValueError(f"unknown integration module: {module}")
        check_cells(row, (4,))
    for key, value in facts.get("types", {}).items():
        if (key not in definitions or "类型" in definitions[key]["row"] or value not in {"边界", "正常", "异常"}):
            raise ValueError(f"invalid or conflicting case type: {key}")
    for key, name in facts.get("files", {}).items():
        if key not in definitions or Path(name).is_absolute() or not local(root, name).is_file():
            raise ValueError(f"invalid test file for {key}")
    diagnostics = {}
    if not isinstance(facts.get("diagnostics", []), list):
        raise ValueError("expected diagnostic rows")
    outcomes = {(r["run_id"], c["name"]): c["status"]
                for runs in groups.values() for r in runs for c in r["cases"]}
    for row in facts.get("diagnostics", []):
        check_cells(row, (3, 7))
        key = tuple(row[:2])
        if key in diagnostics or outcomes.get(key) != ("FAIL" if len(row) == 7 else "SKIPPED"):
            raise ValueError(f"unexpected or duplicate diagnostic: {key}")
        diagnostics[key] = row[2:]
    return dict(facts, diagnostics=diagnostics)


def criterion_cases(method, definitions):
    """Resolve §10's rendered references without altering the developer's handoff inventory."""
    result = set()
    for cell in parse_markdown(method) or ():
        if cell.type != "inline":
            continue
        # A range can span two separate code or link nodes. Ignore IDs in commands and URLs.
        for prefix, first, other, last, _ in citations(cell, [], 1):
            if other is None:
                result.add(prefix + first)
            else:
                result.update(stated_ids(f"{prefix}{first} 至 {other}{last}", definitions))
    return sorted(result)


def acceptance_rows(root, criteria, decisions, observed, definitions):
    """Associate explicit decisions with real §10 rows. Neither design status nor a test supplies a verdict."""
    grouped = defaultdict(list)
    for location, item in criteria.items():
        path, line = location.rsplit(":", 1)
        grouped[path].append((int(line), item))
    if decisions.keys() - {Path(path).parent.name for path in grouped}:
        raise ValueError("unknown module in criteria")
    for path, items in grouped.items():
        module = Path(path).parent.name
        entries = decisions.get(module, [])
        text = local(root, path).read_text(encoding="utf-8")
        try:
            heads = [h for h in design_sections(text.splitlines())
                     if h["level"] == 2 and h["heading"] == "10. 验收标准"]
        except ValueError:
            heads = []
        if len(heads) != 1:
            if entries:
                raise ValueError(f"cannot identify §10 for {module}")
            yield [literal(module), TODO, TODO, TODO, TODO]
            continue
        head = heads[0]
        items = [(n, item) for n, item in items if head["start"] < n <= head["end"]]
        if not isinstance(entries, list) or len(entries) > len(items):
            raise ValueError(f"expected up to {len(items)} decisions in §10 order for {module}")
        for i, (line, item) in enumerate(items):
            entry = entries[i] if i < len(entries) else []
            check_cells(entry, (0, 1, 2, 4))
            result = entry[0] if entry else TODO
            if entry and (result not in DECISIONS or (result == "PASS" and len(entry) == 4)):
                raise ValueError(f"invalid decision for {path}:{line}")
            title = literal(scenario_text(item["request"]))
            cases = criterion_cases(item["method"], definitions)
            evidence = [literal(key) + " " + "、".join(sorted(observed.get(key) or [TODO]))
                        for key in cases]
            if len(entry) > 1:
                evidence.append(entry[1])
            elif result == "PASS" and any(observed.get(key) != {"PASS"} for key in cases):
                evidence.append(TODO)
            gaps = ["无", "—"] if result == "PASS" else entry[2:] or [TODO, TODO]
            yield [f"[{title}](../{path}#{head['anchor']})", "，".join(evidence) or TODO, result, *gaps]


def draft(root, ut, it=(), mapping=None, no_it=False, output=None, facts=None, *, require_pass=False):
    root = project(root)
    candidate = snapshot(root)
    groups, seen, instances = {}, set(), {}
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
                instances[key] = item["status"]
            groups[tag].append(run)
    runs = groups["UT"] + groups["IT"]
    data = read_mapping(root, mapping, candidate)
    definitions, criteria = inventory(root)
    if no_it:
        if (it or any(k.rsplit("-", 2)[1] == "IT" for k in definitions)
                or any(path.is_symlink() or path.is_file() or any(path.iterdir())
                       for path in (root/"tests").glob("*/integration"))):
            raise ValueError("--no-it conflicts with integration evidence")
        del groups["IT"]
    links = defaultdict(list)
    observed = defaultdict(set)
    matches = match_cases(root, runs, data, definitions=definitions)
    for key, names in matches.items():
        for name in names:
            target = (key.rsplit("-", 2)[1], definitions[key]["module"], name)
            if target not in instances:
                raise ValueError(f"wrong suite for {key}")
            links[target].append(key)
            observed[key].add(instances[target])
    facts = read_facts(root, {} if facts is None else facts, groups, definitions)
    complete = set(facts.get("complete", []))
    complete.difference_update(key.rsplit("-", 2)[1] for key in definitions.keys()-matches.keys())
    complete.difference_update(tag for tag, _, _ in instances.keys()-links.keys())
    for tag, items in groups.items():
        if not items or any(not r["cases"] or "ERROR" in r["counts"] for r in items):
            complete.discard(tag)
    fields = dict(facts.get("fields", {}))
    version = "工作树 "+literal(candidate)
    if "基线" in fields:
        version += "，基线 "+literal(fields["基线"])
    common = dict(项目名称=fields.get("项目名称", literal(root.name)+"（待核）"), 源码版本=version,
                  本次实施范围=fields.get("本次实施范围", TODO))
    target = "见 A.0" if no_it else "见 A.0、B.0"
    decision = fields.get("技术验收", "待核，须独立判定")
    scope = common["本次实施范围"].rstrip()
    separator = "" if scope.endswith(tuple("。！？.!?，,；;")) else "，"
    fields.update(common, 执行时间与环境=execution(runs)+"，"+target, 项目根目录=literal(root)+"，经 Git 根目录核对",
                  测试命令与耗时=target, 单元状态=status(groups["UT"], "UT" in complete),
                  集成状态="不适用" if no_it else status(groups["IT"], "IT" in complete),
                  技术验收=decision, 技术验收结论=f"{decision}，{scope}{separator}版本见报告信息。")
    fields["本轮 run-id"] = "、".join(literal(r["run_id"]) for r in runs)
    fields["产物位置"] = "、".join(literal(f"build/tests/runs/{r['run_id']}/artifacts/") for r in runs)
    fields.setdefault("数据位置", "、".join(literal(f"build/tests/runs/{r['run_id']}/data/") for r in runs))
    fields["产物位置"] += "，按运行标识在执行机本地查阅"
    head, tail = fill(template(""), fields).split("\n## C.", 1)
    if "复验范围" not in fields and not re.match(r"^(?:本轮|本次)?\s*(?:为|是)?\s*复验", fields.get("审查完成情况", "")):
        tail = tail.replace("- 复验范围：待核\n", "")
    for key, column, width in (("history", "类别", 5), ("issues", "问题", 6)):
        rows = facts.get(key, [[TODO]*width]) or [["无"]+["—"]*(width-1)]
        tail = table(tail, column, rows)
    rows = list(acceptance_rows(root, criteria, facts.get("criteria", {}), observed, definitions))
    if require_pass and (decision != "PASS" or set(groups) != complete or
                         any(status(items, True) != "PASS" for items in groups.values()) or
                         not rows or any(row[2] != "PASS" for row in rows)):
        raise ValueError("PASS requires complete passing suites, mappings and §10 criteria")
    tail = table(tail, "验收项", rows or [[TODO]*5])
    parts = [suite(root, tag, items, links, definitions, common, tag in complete, facts)
             for tag, items in groups.items()]
    body = "\n\n".join([head.strip(), *parts, "## C." + tail])
    if has_pending(body):
        body = body.replace("# 测试报告", "# 测试报告\n\n" + DRAFT_NOTICE, 1)
    if output is not None:
        return write_draft(root, output, body, definitions, links, instances.keys())
    return body


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--ut", action="append", required=True)
    integration = parser.add_mutually_exclusive_group()
    integration.add_argument("--it", action="append", default=[])
    integration.add_argument("--no-it", action="store_true", help="confirmed no designed or actual integration cases")
    parser.add_argument("--map", dest="mapping", type=Path, help="reviewed cases mapping or same-candidate handoff")
    parser.add_argument("--facts", type=Path, help="optional reviewed inventory, evidence and decisions as JSON")
    parser.add_argument("--output", type=Path, help="new .md file in an existing ignored run artifacts directory")
    try:
        print(draft(**vars(parser.parse_args())))
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
