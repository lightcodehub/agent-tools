"""Resolve design IDs from rendered definition rows and project the direct impact of a change."""
from collections import defaultdict
import re

from case_locations import feature_title, case_tables
from case_refs import CASE_ID, CASE_LITERAL, references
from rendered_literals import rendered_text
from rendered_prose import table_fields
from table_headers import group_column


def definitions(module, tokens):
    """Only a scenario row in the right section of its owning module can define an ID."""
    ids = defaultdict(list)
    cells = set()
    issues = []
    allocated = {}
    for table, (kind, scene, _), _ in case_tables(tokens):
        fields = table_fields(table)
        if "用例编号" not in fields or scene not in fields:
            continue
        for row in table["rows"][1:]:
            if group_column(row, fields, scene) is not None:
                continue
            cell = row[fields.index("用例编号")]
            cells.add(id(cell))
            label = rendered_text(cell).strip()
            line = cell.map[0]+1
            match = CASE_LITERAL.fullmatch(label)
            if not match or match[1] != f"{module}-{kind}-" or not match[2].strip("0"):
                issues.append(dict(line=line, rule="用例编号待核实",
                                   detail=f"{label} · 本节需用 {module}-{kind}- 开头的单一有效编号"))
                continue
            name = match[1]+match[2]
            previous = allocated.setdefault((kind, match[2].lstrip("0")), name)
            if name != previous:
                issues.append(dict(line=line, rule="用例数字编号重复", detail=f"{previous}、{name}"))
            ids[name].append(line)
    for case, lines in ids.items():
        if len(lines) > 1:
            issues.append(dict(line=lines[0], rule="用例定义重复", detail=f"{case} · 定义行 {lines}"))
    return ids, cells, issues


def collect_callers(reverse, name, tables, resolve_document):
    """Index dependencies before filtering. A consumer need not mention its provider's tests."""
    for table in tables:
        fields = table["fields"]
        if "依赖模块" not in fields:
            continue
        for line, _ in table["rows"]:
            targets = defaultdict(list)
            for field in ("依赖模块", "关联接口或类型"):
                if field not in fields:
                    continue
                for _, href in table["links"][line][fields.index(field)]:
                    target = resolve_document(href)
                    if target and target != name:
                        targets[target].append(href)
            for target, links in targets.items():
                reverse[target].append(dict(file=name, line=line, links=links))


def impact(heads, tables, cases, refs, findings, focus, resolve_feature):
    """Return line numbers and relation hints only. Do not infer assertion or runtime coverage."""
    selected = [row for row in cases if not focus or
                any(match[0] == focus for match in CASE_ID.finditer(row["case"]))]
    uses = {line: ids for line, ids in refs.items() if not focus or focus in ids}
    if focus and not selected and not uses:
        return None

    features = []
    feature_lines = {resolve_feature(link) for row in selected for link in row["targets"]} if focus else set()
    for i, head in enumerate(heads):
        if head["level"] != 3 or not feature_title(head["title"]):
            continue
        apis = []
        end = float("inf")
        for child in heads[i+1:]:
            if child["level"] <= 3:
                end = child["line"]
                break
            if child["level"] == 4 and child["title"] not in ("验证关联", "行为规则"):
                apis.append([child["line"], child["title"]])
        if not focus or head["line"] in feature_lines or any(head["line"] <= line < end for line in uses):
            features.append(dict(line=head["line"], name=head["title"], entries=apis))

    rows = defaultdict(list)
    for table in tables:
        fields = table["fields"]
        for role, field in (("dependencies", "依赖模块"), ("callers", "调用方"), ("services", "外部服务"),
                            ("api_index", "API 定义"), ("steps", "实施内容"), ("acceptance", "验收条件")):
            if field not in fields:
                continue
            for n, values in table["rows"]:
                if focus and role in ("steps", "acceptance") and n not in uses:
                    continue
                if focus and role == "api_index" and not any(
                        resolve_feature(href) == f["line"] for f in features
                        for _, href in table["links"][n][0]):
                    continue
                info = dict(line=n, item=values[fields.index(field)])
                if role == "acceptance" and "对应需求" in fields:
                    info["requirement"] = values[fields.index("对应需求")]
                if role == "dependencies" and "关联接口或类型" in fields:
                    info["contract"] = values[fields.index("关联接口或类型")]
                rows[role].append(info)
    context = [h["line"] for h in heads if h["level"] == 2 and re.match(r"^(?:7|11)[.、\s]", h["title"])]
    return dict(features=features, cases=selected, references=uses, context=context, **rows, findings=findings)
