#!/usr/bin/env python3
"""Check the final report against authoritative design rows and counted instances."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote

sys.dont_write_bytecode = True
from read_section import sections
from table_headers import document_links, heading_key, parse_markdown, scan, split_link, visible_lines


CASE = re.compile(r"(?<![\w.-])\w+(?:[.-]\w+)*?-(UT|IT)-[0-9]{3,}(?!\w)")
RESULTS = {"通过": "PASS", "失败": "FAIL", "跳过": "SKIPPED",
           "未实现": "NOT_IMPLEMENTED", "未运行": "NOT_RUN"}
# Require a complete declaration, not a loose substring of e.g. 非父级事件，不计入复测.
PARENT = re.compile(r"(?:^|[。；;]\s*)(?:父级事件，不计入末级统计|父级执行事件（不计入末级统计）)(?:[。；;]|$)")


def index_design(path):
    text = path.read_text(encoding="utf-8")
    definitions = defaultdict(list)
    for table in scan(text)[1]:
        kind = next(({"8.2": "UT", "8.4": "IT"}[key] for title in reversed(table["section"])
                     if (key := heading_key(title)) in {"8.2", "8.4"}), None)
        if not kind or "用例编号" not in table["fields"]:
            continue
        if ("测试场景" if kind == "UT" else "场景与输入") not in table["fields"]:
            continue
        col = table["fields"].index("用例编号")
        for line, cells in table["rows"]:
            if col < len(cells) and line not in table["groups"]:
                identity = re.sub(r"(?:\[[^]\n]+\]|/[^\n]+)$", "", cells[col].strip("` "))
                match = CASE.fullmatch(identity)
                if match and match[1] == kind:
                    definitions[match[0]].append(line)
    try:
        headings = sections(text.splitlines(keepends=True))
    except ValueError:
        headings = None
    return definitions, headings, len(text.splitlines())


def check_link(report, cache, case, href):
    url = split_link(href)
    if url is None:
        return "issues", "用例链接无效"
    if url.scheme or url.netloc or not url.path:
        return "review", "需在对应版本人工核对链接"
    target = (report.parent / unquote(url.path)).resolve()
    if not target.is_relative_to(report.parent.parent / "design-doc") or target.suffix != ".md":
        return "review", "非项目内设计文档"
    if not target.is_file():
        return "issues", "找不到设计文档"
    if target.name != "index.md" or target.parent.parent != report.parent.parent / "design-doc":
        return "review", "目标不是模块设计首页"
    if target not in cache:
        cache[target] = index_design(target)
    definitions, headings, size = cache[target]
    if not definitions:
        return "review", "未识别 §8.2 或 §8.4 权威定义表"
    fragment = unquote(url.fragment)
    match = re.fullmatch(r"L(\d+)(?:-L?(\d+))?", fragment)
    if match:
        start, end = int(match[1]), int(match[2] or match[1])
        if not 1 <= start <= end <= size:
            return "issues", "行号范围无效"
    else:
        matches = [h for h in headings or [] if fragment in (h["anchor"], *h["aliases"])]
        if len(matches) != 1:
            return "review", "需核对实际渲染的章节锚点"
        start, end = matches[0]["start"], matches[0]["end"]
    lines = definitions.get(case, [])
    if not any(start <= n <= end for n in lines):
        return "issues", f"链接未指向该用例定义，当前定义行 {lines}"
    if len(lines) > 1:
        return "review", f"用例定义不唯一 {lines}"
    return None


def case_links(labels, links, shared, notes, category, line, references, review):
    if re.search(r"(?:^|[。；;，、\s])设计外补充(?:用例|测试)?(?=$|[。；;，、\s])", labels + " " + notes):
        if links:
            review.append(dict(line=line, problem="设计外补充实例另有显式链接，核实归属"))
        return
    bound = defaultdict(list)
    for label, href in links:
        for match in CASE.finditer(label):
            bound[match[0]].append(href)
    # Include plain IDs in a mixed cell, but never inherit a section for a
    # malformed explicit link or count IDs from a destination as visible labels.
    plain = re.sub(r"\]\([^)]*\)", "]", labels)
    ids = {m[0]: m[1] for m in CASE.finditer(plain)}
    if not ids:
        review.append(dict(line=line, problem="缺少用例编号或设计外补充说明"))
    elif set(ids.values()) != ({"UT"} if category == "A" else {"IT"}):
        review.append(dict(line=line, problem="用例类型与单元或集成分节不符"))
    for case in ids:
        for href in bound.get(case, [None if "](" in labels or "][" in labels else shared]):
            references[case, href].append(line)


def compare(output, line, field, raw, actual, modules=None):
    value = raw.strip("` ")
    total = sum(actual.values())
    if field == "通过率":
        if value in {"—", "-"} and not total:
            return
        match = re.fullmatch(r"(\d+(?:\.(\d+))?)\s*%", value)
        if match and total:
            rate = 100 * actual["PASS"] / total
            if float(match[1]) <= 100 and abs(float(match[1])-rate) <= 0.5 * 10**-len(match[2] or "") + 1e-10:
                return
            output["issues"].append(dict(line=line, summary=value, detail=rate, problem="通过率与明细不符"))
            return
    elif field in (*RESULTS, "测试实例数", "总数", "模块数"):
        if value.isdecimal():
            count = modules if field == "模块数" else actual[RESULTS[field]] if field in RESULTS else total
            if count is not None and int(value) != count:
                output["issues"].append(dict(line=line, summary=int(value), detail=count, problem=field + "与明细不符"))
            return
    else:
        return
    output["review"].append(dict(line=line, problem=field + "未给可复算数值，核对盘点范围和统计口径"))


def check(report, *, linked_instances=None):
    report = report.resolve()
    text = report.read_text(encoding="utf-8")
    output = {"issues": [], "review": []}
    review = output["review"]
    counts, groups = defaultdict(Counter), defaultdict(Counter)
    references, events = defaultdict(list), defaultdict(list)
    summaries, marked, modules = [], set(), {}
    tokens = parse_markdown(text)
    destinations = {n: href for n, _, href in document_links(tokens, text)}
    heads, tables = scan(text, tokens, issues=review)
    heading_lines = {h["line"] for h in heads}
    definitions, href = {}, None
    for number, line in visible_lines(text, tokens):
        if number in heading_lines:
            href = None
        if line.startswith("- ") and "用例定义" in line:
            href = destinations.get(number)
        if href:
            definitions[number] = href

    statuses = []
    expected = {"A", "B"} & {heading_key(h["title"]) for h in heads}
    for table in tables:
        titles = table["section"]
        category = next((key for title in titles if (key := heading_key(title)) in ("A", "B")), None)
        fields = table["fields"]
        if fields == ["项目", "内容"]:
            for n, pair in table["rows"]:
                if len(pair) == 2 and pair[0] in ("单元状态", "集成状态"):
                    statuses.append((n, "A" if pair[0]=="单元状态" else "B", pair[1].strip("` ")))
        if not category:
            continue
        if fields == ["指标", "数量"]:
            summaries.extend((category, n, *row) for n, row in table["rows"] if len(row) == 2)
            continue
        if "模块" in fields and "总数" in fields and "通过" in fields:
            for line, cells in table["rows"]:
                col = fields.index("模块")
                if len(cells) != len(fields):
                    review.append(dict(line=line, problem="模块汇总列数不符"))
                    continue
                links = table["links"][line][col]
                key = (category, (links[0][0] if links else cells[col]).strip("` "))
                if key in modules:
                    output["issues"].append(dict(line=line, problem="模块重复汇总"))
                modules[key] = line, dict(zip(fields, cells))
            continue
        if not {"用例编号", "测试文件", "测试名称", "结果"}.issubset(fields):
            if "用例编号" in fields or "测试名称" in fields:
                review.append(dict(line=table["line"], problem="无法完整识别实例表"))
            continue
        name = next((m[1] for h in reversed(titles) if (m := re.match(r"^[AB]\.3\.\d+\s+(.+)", h))), "")
        group = (category, name.strip("` "))
        for line, cells in table["rows"]:
            if len(fields) != len(cells):
                output["issues"].append(dict(line=line, problem="结果表列数不符"))
                continue
            row = dict(zip(fields, cells))
            status = row["结果"].strip("` ")
            if status not in RESULTS.values():
                review.append(dict(line=line, problem="未识别的实例结果"))
            counts[category][status] += 1
            groups[group][status] += 1
            notes = row.get("备注", "")
            if PARENT.search(notes):
                if status == "PASS":
                    marked.add(line)
                else:
                    review.append(dict(line=line, problem="核对父事件异常，保留失败或跳过证据"))
            links = dict(zip(fields, table["links"][line]))
            case_links(row["用例编号"], links["用例编号"], definitions.get(line), notes,
                       category, line, references, review)
            if status not in ("PASS", "FAIL", "SKIPPED"):
                continue
            file = links["测试文件"][0][1].split("#", 1)[0] if links["测试文件"] else row["测试文件"].strip("` ")
            test = row["测试名称"].strip("` ")
            if file not in ("", "-", "—") and test not in ("", "-", "—"):
                events[group, file, test].append(line)

    cache = {}
    for (case, href), lines in references.items():
        result = ("review", "需核对用例编号或定位")
        if href and CASE.fullmatch(case):
            try:
                result = check_link(report, cache, case, href)
            except (ValueError, RuntimeError, OSError) as exc:
                result = ("review", f"链接无法解析或读取: {exc}")
        if result:
            group, problem = result
            output[group].append(dict(case=case, href=href, lines=lines, problem=problem))
        elif linked_instances is not None:
            linked_instances[case].update(lines)

    children = defaultdict(list)
    for (group, file, name), lines in events.items():
        if len(lines) > 1:
            review.append(dict(lines=lines, problem="同文件同名实例，核对参数和重试"))
        for match in re.finditer("/", name):
            parent = group, file, name[:match.start()]
            if name[match.end():].strip() and parent in events:
                children[parent].extend(lines)
    excluded = []
    for event, lines in children.items():
        parent = events[event]
        if len(parent) == 1 and parent[0] in marked:
            marked.remove(parent[0])
            excluded.append(parent[0])
            groups[event[0]]["PASS"] -= 1
            counts[event[0][0]]["PASS"] -= 1
        else:
            review.append(dict(lines=parent, children=lines, problem="核对父子事件是否重复计数"))
    for line in sorted(marked):
        review.append(dict(line=line, problem="核对父级事件的状态与子实例"))

    for category, line, field, value in summaries:
        names = [name for kind, name in groups if kind == category and name]
        if field == "模块数" and not names:
            review.append(dict(line=line, problem="无法从实例分组复算模块数"))
        elif category in counts:
            compare(output, line, field, value, counts[category], len(names))
    for key, (line, row) in modules.items():
        if key not in groups:
            review.append(dict(line=line, problem="模块汇总未匹配实例分组"))
            continue
        for field in (*RESULTS, "总数", "通过率"):
            if field in row:
                compare(output, line, field, row[field], groups[key])
        if "状态" in row:
            statuses.append((line, key, row["状态"].strip("` ")))
    for line, key, state in statuses:
        detail = groups.get(key) if isinstance(key, tuple) else counts.get(key)
        if detail and ((detail["FAIL"] and state != "FAIL") or
                       (state == "PASS" and sum(detail.values()) != detail["PASS"]) or state == "不适用"):
            output["issues"].append(dict(line=line, problem="模块或分类状态与实例状态不符"))
    for category, module in groups.keys() - modules.keys():
        if module and any(k == category for k, _ in modules):
            review.append(dict(module=module, problem="明细分组缺少对应模块汇总"))
    for category in sorted((expected | {"A"}) - counts.keys()):
        review.append(dict(problem=f"未识别 {category} 实例表，人工核对报告范围与格式"))
    output.update(rows=counts, excluded_parents=sorted(excluded),
                  distinct_links=len(references), links=sum(map(len, references.values())))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        result = check(args.report.resolve())
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return bool(result["issues"])


if __name__ == "__main__":
    raise SystemExit(main())
