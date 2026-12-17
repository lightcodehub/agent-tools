#!/usr/bin/env python3
"""Read-only template check and optional, source-located JSON extraction for bundled skills."""
import argparse
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote

sys.dont_write_bytecode = True
from case_refs import CASE_LITERAL, references as case_references
from design_header import check_header, header_fields, header_schema, title_of
from read_section import sections
from table_headers import (check as check_headers, displayed, document_links, heading_key, link_problem,
                           parse_markdown, scan, split_link)


ASSETS = Path(__file__).resolve().parent.parent / "assets"
REPORT = Path("tests/test-report.md")
STATUS = {"⏳ 待实现", "🔄 待迭代", "🧪 待测试", "✅ 已完成"}
SCHEMA = "agent-tools.documents/1"
TITLES = {"design-index": r".+ — 总体设计", "design-module": r"模块：\S.*",
          "api-module": r"模块：\S.*", "api-service": r".+ — 服务总览",
          "visual-spec": r".+ — 共享视觉规范", "test-report": r"测试报告"}
REPORT_PARTS = ("test-report", "unit-test-report", "integration-test-report")


def kind_for(path):
    """Path relative to design-doc, not inferred from a potentially mistyped heading."""
    if path == Path("index.md"):
        return "design-index"
    if path == Path("visual-spec.md"):
        return "visual-spec"
    if len(path.parts) == 3 and path.parts[0] == "external-service" and path.suffix == ".md":
        return "api-service" if path.name == "index.md" else "api-module"
    if len(path.parts) == 2 and path.name == "index.md" and path.parts[0] != "external-service":
        return "design-module"
    return None


def sha(data):
    return hashlib.sha256(data).hexdigest()


def issue(line, rule, detail):
    return dict(line=line or 1, rule=rule, detail=detail)


def date_ok(value):
    try:
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)) and date.fromisoformat(value) is not None
    except ValueError:
        return False


def common(text, tokens, kind, template):
    issues = []
    if not tokens or tokens[0].type != "heading_open" or tokens[0].tag != "h1" or tokens[0].map[0] != 0:
        issues.append(issue(1, "文档开头", "第一行应为模板一级标题"))
    if not re.fullmatch(TITLES[kind], title_of(tokens)):
        issues.append(issue(1, "文档标题", "须有唯一的一级标题，格式为 "+template.splitlines()[0]))
    if kind != "test-report":
        for n, name, value, _ in header_fields(tokens):
            if name in ("设计时间", "整理时间", "实施时间") and not (
                    name == "实施时间" and value == "—") and not date_ok(value):
                issues.append(issue(n, "日期", f"{name} 应为实际日历日期 YYYY-MM-DD"))
            if name in ("模块状态", "实施状态") and value not in STATUS:
                issues.append(issue(n, "实施状态", f"{name} 的取值不在状态约定内"))
    # Match only template slots. Legitimate braces in code, API paths and run directory conventions survive.
    slots = {s for s in re.findall(r"\{[^{}\n]+\}", template)
             if re.search(r"[\u4e00-\u9fff]|YYYY|^N%?$|^module(-[ab])?$|^anchor$", s[1:-1])}
    for item in tokens:
        if not item.map:
            continue
        line = item.map[0]+1
        if item.type in ("heading_open", "table_open") and item.level:
            issues.append(issue(line, "结构层级", "模板标题和表格不能嵌套在引用块或列表中"))
        if item.type == "heading_open" and item.markup not in ("#", "##", "###", "####", "#####", "######"):
            issues.append(issue(line, "标题格式", "使用模板的 ATX 标题"))
        if item.type == "html_block" and item.content.lstrip().startswith("<!--"):
            issues.append(issue(line, "模板注释", "成稿删除填写提示及隐藏注释"))
        if item.type == "inline":
            if any(n.type == "html_inline" and "<!--" in n.content for n in item.children):
                issues.append(issue(line, "模板注释", "成稿删除隐藏注释"))
            # Preserve the test storage convention in the general design. Concrete module
            # file paths and case IDs must still substitute the actual module name.
            body = item.content
            if kind == "design-index":
                body = body.replace("data/{module}/{case-id}/", "data/")
            for slot in sorted(set(re.findall(r"\{[^{}\n]+\}", body)) & slots):
                issues.append(issue(line, "模板占位", slot))
            value = re.sub(r"^(?:\*\*[^*]+\*\*(?:\s*[:：]|\s+)|[^:：\n]{1,32}[:：])\s*", "", item.content)
            if kind == "test-report":
                marker = displayed(item)
                if marker == "草稿，待核盘点、映射、执行边界、审查与技术结论。":
                    issues.append(issue(line, "报告草稿", "核实执行与审查证据后再交付成稿"))
                if re.fullmatch(r"(?:[^:：\n]{1,32}[:：]\s*)?待核(?:用例编号|失败及执行错误)?[。.]?", marker):
                    issues.append(issue(line, "未填写", "报告仍含待核占位，须写明实际结论或具体缺失原因"))
            if re.fullmatch(r"(?:TODO|TBD|待填(?:写)?|待补充|待定占位|\.{3}|…)[。.]?", value.strip("`* "), re.I):
                issues.append(issue(line, "未填写", "应填写真实内容或模板允许的缺失原因"))
    return issues


def check_body(text, tokens, kind, assets=ASSETS):
    """Also used by audit_design.py with the exact tokens of the document under review."""
    if not kind or kind not in TITLES:
        return [issue(1, "文档类型", "没有对应的标准模板")]
    if tokens is None:
        return [issue(1, "解析器", "需要 markdown-it-py，不能降级判定格式通过")]
    parts = REPORT_PARTS if kind == "test-report" else [kind]
    source = "\n".join((assets/(name+".md")).read_text(encoding="utf-8") for name in parts)
    issues = common(text, tokens, kind, source)
    if kind == "test-report":
        from report_format import check_report
        issues.extend(check_report(text, tokens, assets))
    else:
        from design_format import check_design
        issues.extend(check_design(text, tokens, assets, kind))
    return issues


def links(file, root, text, tokens, cache, module_tables=()):
    findings = []
    destinations = list(document_links(tokens))
    for t in tokens:
        if t.type == "inline" and t.map:
            destinations.extend((t.map[0]+1, n.content, n.attrGet("src") or "")
                                for n in t.children if n.type == "image")
    for line, label, href in destinations:
        url = split_link(href)
        if url and (url.scheme or url.netloc):
            continue  # No network lookup or claim of external validity.
        try:
            path = Path(unquote(url.path)) if url else None
            if path is None or path.is_absolute() or not (file.parent/path).resolve().is_relative_to(root):
                problem = "须使用项目内有效的相对路径"
            else:
                problem = link_problem([(label, href)], file, cache, definition=False)
        except (ValueError, RuntimeError, OSError):
            problem = "链接无法定位"
        if problem:
            findings.append(issue(line, "本地引用", f"{href} · {problem}"))
    try:
        heads = sections(text.splitlines(keepends=True))
        seen = set()
        for h in heads:
            names = set([h["anchor"], *h["aliases"]])
            if names & seen:
                findings.append(issue(h["start"], "锚点冲突", "、".join(sorted(names & seen))))
            seen.update(names)
        for table in module_tables:
            if table["fields"] == ["功能", "API 定义"] and table["section"][-1:] == ["功能索引"]:
                findings.extend(feature_index(file, heads, table))
    except ValueError as exc:
        findings.append(issue(1, "章节定位", str(exc)))
    return findings


def extract(text, tokens, kind, tables):
    """Keep source wording, hierarchy and links. Cells are Markdown, not inferred clinical data."""
    stack, blocks, fields = [], [], []
    table = False
    for i, t in enumerate(tokens):
        if t.type == "heading_open":
            depth = int(t.tag[1:])
            stack = [(n, h) for n, h in stack if n < depth]
            stack.append((depth, displayed(tokens[i+1])))
        elif t.type in ("table_open", "table_close"):
            table = t.type == "table_open"
        elif not table and t.map and t.type in ("inline", "fence", "code_block"):
            if t.type == "inline" and tokens[i-1].type == "heading_open":
                continue
            blocks.append(dict(line=t.map[0]+1, end=t.map[1], section=[s for _, s in stack],
                               type=t.type, markdown=t.content))
            if t.type == "inline" and tokens[i-1].type == "paragraph_open":
                for number, raw in enumerate(t.content.splitlines(), t.map[0]+1):
                    match = re.match(r"^\*\*([^*]+)\*\*(?:\s*[:：]\s*|\s+|$)(.*)", raw)
                    if kind == "test-report" and t.level == 3:
                        match = match or re.match(r"^([^：:\s]+)(?:\s*[:：]\s*|\s+)(.+)", raw)
                    if match:
                        fields.append(dict(line=number, section=[s for _, s in stack],
                                           label=match[1], inline_value=match[2]))
    return dict(title=title_of(tokens), markdown=text,
                metadata=[dict(line=n, field=k, value=v) for n,k,v,_ in header_fields(tokens)]
                if kind != "test-report" else [],
                headings=sections(text.splitlines(keepends=True)), blocks=blocks, fields=fields,
                links=[dict(line=n, label=k, href=v) for n,k,v in document_links(tokens)],
                tables=[dict(line=t["line"], section=t["section"], columns=t["fields"],
                             rows=[dict(line=n, group=n in t["groups"], cells=row) for n,row in t["rows"]])
                        for t in tables])


def feature_index(file, heads, table):
    """Check destinations, not link labels. A heading may have several aliases."""
    features = {h["start"]: h for h in heads
                if h["level"] == 3 and re.match(r"^3\.\d+\s", h["heading"])}
    anchors = {key: n for n, h in features.items() for key in [h["anchor"], *h["aliases"]]}

    def local_feature(href):
        url = split_link(href)
        if not url or url.scheme or url.netloc or not url.fragment:
            return None
        try:
            if url.path and (file.parent / unquote(url.path)).resolve() != file:
                return None
        except (ValueError, RuntimeError, OSError):
            return None
        return anchors.get(unquote(url.fragment))

    seen = set()
    for line, _ in table["rows"]:
        links = table["links"][line]
        for _, href in links[0]:
            target = local_feature(href)
            if target is None:
                yield issue(line, "功能索引目标", f"{href} 须直达本模块 §3 的功能标题")
            elif target in seen:
                yield issue(line, "功能索引重复", features[target]["heading"])
            else:
                seen.add(target)
        for _, href in links[1]:
            if local_feature(href) is not None:
                yield issue(line, "API 定义定位", f"{href} 指向功能标题，须直达签名或协议")
    for n in sorted(features.keys() - seen):
        yield issue(n, "功能索引漏项", features[n]["heading"])


def design_references(file, base, tokens, tables):
    """Share the architect's range and link semantics across standalone installations."""
    def rows(source):
        ids = defaultdict(list)
        for table in source:
            if table["fields"][:1] == ["用例编号"]:
                for line, cells in table["rows"]:
                    if line not in table["groups"]:
                        match = CASE_LITERAL.fullmatch(cells[0].strip("` "))
                        if match:
                            ids[match[1]+match[2]].append(line)
        return ids

    @lru_cache(maxsize=None)
    def index(path):
        body = path.read_text(encoding="utf-8")
        return rows(tables if path == file else scan(body)[1]), sections(body.splitlines(keepends=True))

    def locate(href):
        url = split_link(href)
        if not url or not url.fragment or url.scheme or url.netloc:
            return None
        try:
            target = (file.parent / unquote(url.path)).resolve() if url.path else file
            if (target.parent.parent != base or target.name != "index.md" or not target.is_file()):
                return None
            ids, heads = index(target)
        except (RuntimeError, ValueError, OSError):
            return None
        matches = [h for h in heads if unquote(url.fragment) in [h["anchor"], *h["aliases"]]]
        if len(matches) == 1:
            head = matches[0]
            for parent in heads:
                key = heading_key(parent["heading"])
                if key in ("8.2", "8.4") and parent["start"] <= head["start"] <= parent["end"]:
                    return target.parent.name, ("UT" if key == "8.2" else "IT"), ids, (head["start"], head["end"])
        return None

    return case_references(file.parent.name, tokens, (rows(tables), set(), []), locate)[1]


def inspect_project(root, *, files=None, report=False, export=False):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("expected a project root")
    base = root / "design-doc"
    if base.is_symlink():
        raise ValueError("design-doc must be a local directory")
    if files and (export or report):
        raise ValueError("full design scope required for --extract or --report")
    requested = [Path(p) for p in files] if files else sorted(
        {Path("design-doc/index.md"), *(p.relative_to(root) for p in base.rglob("*.md"))})
    if report:
        if not (ASSETS/"test-report.md").is_file():
            raise ValueError("--report requires the validator bundle")
        requested.append(REPORT)
    docs, issues, hashes, templates, cache, extracted = {}, [], {}, {}, {}, {}
    modules, indexed, omitted = set(), [], []
    cases, instances, references = {}, {}, defaultdict(set)
    full_scope, complete = False, set()
    it, has_b, report_headers, technical = False, False, {}, None

    def add(path, item):
        issues.append(dict(file=str(path), **item))

    def parent_title(path):
        if path.resolve() != path or not path.is_file():
            return ""
        return title_of(parse_markdown(path.read_text(encoding="utf-8")))

    for relative in dict.fromkeys(requested):
        if relative.is_absolute() or ".." in relative.parts or (relative != REPORT and not relative.is_relative_to("design-doc")):
            raise ValueError(f"expected project-relative design paths: {relative}")
        if relative == REPORT and not report:
            raise ValueError("use --report for tests/test-report.md")
        kind = "test-report" if relative == REPORT else kind_for(relative.relative_to("design-doc"))
        if kind is None:
            if files:
                raise ValueError(f"no registered template for {relative}")
            omitted.append(str(relative))
            continue
        file = root / relative
        if file.resolve() != file or not file.is_file():
            add(relative, issue(1, "文档路径", "应为项目内的非链接普通文件"))
            continue
        data = file.read_bytes()
        hashes[relative] = sha(data)
        text = data.decode("utf-8")
        tokens = parse_markdown(text)
        if tokens is None:
            raise ValueError("markdown-it-py required for document checks")
        parts = [kind] if kind != "test-report" else REPORT_PARTS
        for part in parts:
            templates[part] = sha((ASSETS/(part+".md")).read_bytes())
        docs[str(relative)] = dict(kind=kind, sha256=hashes[relative])
        local = check_body(text, tokens, kind)
        heads, tables = scan(text, tokens)
        local.extend(links(file, root, text, tokens, cache, tables if kind == "design-module" else ()))
        if kind != "test-report":
            spec = dict(header_fields=header_schema(parse_markdown((ASSETS/(kind+".md")).read_text(encoding="utf-8"))))
            local.extend(check_header(file, base, tokens, spec, parent_title))
        if kind in ("design-index", "design-module", "api-service", "test-report"):
            checked = check_headers(file, "report" if kind == "test-report" else kind, text=text, tokens=tokens)
            if kind == "test-report":
                report_headers = checked
            local.extend(issue(x.get("line"), "表格", x["problem"]) for x in checked["issues"])
        for finding in local:
            add(relative, finding)
        if kind == "design-index":
            for t in tables:
                if t["fields"] == ["模块标识", "职责摘要"]:
                    for line, _ in t["rows"]:
                        for label, href in t["links"][line][0]:
                            uri = split_link(href)
                            if uri:
                                target = Path(unquote(uri.path))
                                indexed.append(target.parent.name)
                                if label != target.parent.name:
                                    add(relative, issue(line, "模块标识", "索引标识与模块目录不一致"))
        elif kind == "design-module":
            modules.add(relative.parent.name)
            it |= any(heading_key(h["title"]) == "8.4" for h in heads)
            for finding in design_references(file, base, tokens, tables):
                add(relative, finding)
            for t in tables:
                if t["fields"][:1] != ["用例编号"]:
                    continue
                for line, cells in t["rows"]:
                    if line in t["groups"]:
                        continue
                    match = re.fullmatch(r"(.+)-(UT|IT)-([0-9]{3,})(?:\[[^\]]+\]|/.+)?", cells[0].strip("` "))
                    if not match or match[1] != relative.parent.name:
                        add(relative, issue(line, "用例归属", "用例前缀须为所属模块标识"))
                    else:
                        key = "-".join(match.groups())
                        cases[key] = dict(file=str(relative), line=line, kind=match[2], report_lines=[])
        elif kind == "test-report":
            has_b = any(heading_key(h["title"]) == "B" for h in heads)
            for t in tables:
                if t["fields"] == ["项目", "内容"]:
                    for line, cells in t["rows"]:
                        key = cells[0].strip("`* ")
                        if t["section"][-1:] == ["报告信息"] and key == "本次实施范围":
                            full_scope = bool(re.match(r"^(整体验收|全项目|全量|全部|整份)", cells[1]))
                        if key == "用例盘点" and cells[1].strip("`* ").startswith("完整") and t["section"]:
                            category = {"A.0": "UT", "B.0": "IT"}.get(heading_key(t["section"][-1]))
                            if category:
                                complete.add(category)
                        if key == "设计文档":
                            targets = t["links"][line][1]
                            url = split_link(targets[0][1]) if len(targets) == 1 else None
                            if (not url or url.scheme or url.netloc or url.fragment or url.query
                                    or (file.parent / unquote(url.path)).resolve() != base/"index.md"):
                                add(relative, issue(line, "设计文档定位", "应以相对路径链接项目的 design-doc/index.md"))
                        if key == "技术验收" and t["section"][-1:] == ["报告信息"]:
                            match = re.search(r"(?<![A-Za-z_])(PASS|FAIL|INCOMPLETE)(?![A-Za-z_])", cells[1])
                            if match:
                                technical = dict(file=str(relative), line=line, value=match[1])
                if {"用例编号", "测试名称", "结果"} <= set(t["fields"]):
                    for line, cells in t["rows"]:
                        row = dict(zip(t["fields"], cells))
                        instances[line] = dict(line=line, case_ids=[], test=row["测试名称"],
                                               result=row["结果"].strip("` "))
        if export and not local:
            extracted[str(relative)] = extract(text, tokens, kind, tables)
    if not files:
        for name, n in Counter(indexed).items():
            if n != 1 or name not in modules:
                add("design-doc/index.md", issue(1, "模块索引", f"{name} 应与一份模块详设唯一对应"))
        for name in sorted(modules-set(indexed)):
            add("design-doc/index.md", issue(1, "索引漏项", name))
    result = dict(schema=SCHEMA, scope="selected" if files else ("design-and-report" if report else "design"),
                  documents=docs, templates=templates, excluded=omitted, issues=issues)
    if report:
        result["headers"] = report_headers
    if report and REPORT in hashes:
        from report_evidence import check as evidence_check
        evidence = evidence_check(root / REPORT, linked_instances=references)
        result["evidence"] = evidence
        for note in evidence["issues"]:
            add(REPORT, issue(note.get("line") or note.get("lines", [1])[0], "报告证据", note["problem"]))
        for note in evidence["review"]:
            if note["problem"].startswith(("缺少用例编号", "用例类型与", "模块汇总未匹配", "明细分组缺少",
                                         "需核对用例编号或定位", "目标不是模块设计", "用例定义不唯一")):
                add(REPORT, issue(note.get("line") or note.get("lines", [1])[0], "报告定位", note["problem"]))
        for key, lines in references.items():
            if key not in cases:
                add(REPORT, issue(min(lines), "设计用例缺失", key))
                continue
            cases[key]["report_lines"] = sorted(lines - set(evidence["excluded_parents"]))
            for n in lines:
                if n in instances:
                    instances[n]["case_ids"].append(key)
        for key, case in cases.items():
            if full_scope and case["kind"] in complete and not case["report_lines"]:
                add(case["file"], issue(case["line"], "报告遗漏用例", f"{key} 未出现在声明完整的报告明细中"))
        if not has_b and (it or any(p.is_file() and p.name not in ("__init__.py", ".gitkeep")
                                    and "__pycache__" not in p.parts
                                    for p in (root/"tests").glob("*/integration/**/*"))):
            add(REPORT, issue(1, "集成测试", "存在集成设计或测试文件，不能省略 B 节"))
    for relative, digest in hashes.items():
        file = root / relative
        if file.resolve() != file or not file.is_file() or sha(file.read_bytes()) != digest:
            add(relative, issue(1, "版本变化", "核查过程中内容已变化，请重新核对"))
    result["format_ok"] = not issues
    if report:
        result["recorded_verdict"] = technical
    if export and result.get("evidence", {}).get("review"):
        result["extraction_blocked"] = "存在需复核的报告证据，未提取正文"
    if export and not issues and not result.get("extraction_blocked"):
        result["content"] = extracted
        result["cases"] = cases
        if report:
            result["instances"] = [row for n, row in instances.items() if n not in evidence["excluded_parents"]]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True, help="consumer repository root")
    parser.add_argument("--file", action="append", help="project-relative design file, repeat for a local check")
    parser.add_argument("--report", action="store_true", help="validator: check designs and the final report together")
    parser.add_argument("--extract", action="store_true", help="include structured source only after the full check")
    args = parser.parse_args()
    try:
        result = inspect_project(args.root, files=args.file, report=args.report, export=args.extract)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return int(not result["format_ok"] or bool(result.get("extraction_blocked")))


if __name__ == "__main__":
    sys.exit(main())
