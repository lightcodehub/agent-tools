#!/usr/bin/env python3
"""Check rendered Markdown tables against the assets shipped with this plugin."""
import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

sys.dont_write_bytecode = True
from read_section import ATX, CODE, plain_title, protect_code, sections

try:
    from markdown_it import MarkdownIt
except ImportError:
    MarkdownIt = None


def parse_markdown(text):
    if MarkdownIt is None:
        return None
    # Use one token tree for prose, links, headings and table membership.
    parser = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"]).disable("text_join")
    return parser.parse(text)


def split_link(href):
    """Validate one rendered destination without decoding path delimiters."""
    try:
        url = urlsplit(href)
        if url.scheme in ("http", "https") and not url.hostname:
            return None
        if url.netloc:
            # markdown-it percent-encodes IPv6 brackets, including unmatched ones.
            _ = urlsplit("//" + unquote(url.netloc)).port
        if "\x00" in unquote(url.path) or not href.strip():
            return None
        return url
    except ValueError:
        return None


def displayed(inline):
    return "".join(n.content for n in inline.children if n.type in ("text", "text_special", "code_inline")).strip()


def _links(inline):
    line = inline.map[0] + 1 if inline.map else 1
    spans = CODE.finditer(inline.content)
    label = []
    href = None
    for child in inline.children:
        if child.type == "link_open":
            start, label, href = line, [], child.attrGet("href")
        elif child.type == "link_close":
            yield start, "".join(label).strip(), href
            href = None
        elif href is not None and child.type in ("text", "text_special", "code_inline"):
            label.append(child.content)
        if child.type in ("softbreak", "hardbreak"):
            line += 1
        elif child.type == "code_inline":
            # Inline code nodes normalize line breaks into spaces.
            span = next(spans, None)
            if span:
                line += span[2].count("\n")
        else:
            line += child.content.count("\n")


def links_in(inline):
    return [(label, href) for _, label, href in _links(inline)]


def document_links(tokens, text=""):
    """Emit source line, visible label and destination of real link nodes."""
    if tokens is None:
        for n, line in visible_lines(text):
            for label, href in inline_links(line):
                yield n, label, href
        return
    for token in tokens:
        if token.type == "inline":
            yield from _links(token)


def inline_links(text):
    if MarkdownIt is not None:
        return links_in(MarkdownIt("commonmark").parseInline(text)[0])
    masked, restore = protect_code(_strip_comments(text))
    return [(restore(m[1]), restore(m[2], literal=True)) for m in LINK.finditer(masked)
            if m.start() == 0 or masked[m.start()-1] not in ("!", "\\")]


GROUP_LABEL = re.compile(r"^(?:本组|(?:对应|适用|覆盖|验证|关联|所属)?(?:功能|共享规则|用例组|分组|归属))\s*[:：]")


def group_caption(inline):
    """A caption is a standalone link, a strong label or an ownership statement."""
    label = displayed(inline)
    if GROUP_LABEL.match(label) or label.rstrip("：:").endswith("组"):
        return True
    children = [n for n in inline.children if n.type != "text" or n.content.strip()]
    if not children or children[0].type not in ("strong_open", "link_open"):
        return False
    depth = 0
    for node in children[:-1]:
        depth += node.nesting
        if depth == 0:
            return False
    return children[-1].type == children[0].type.replace("_open", "_close")


def group_column(row, fields, scene_field):
    filled = [i for i, cell in enumerate(row) if cell.content.strip()]
    if len(filled) != 1 or fields[filled[0]] not in ("用例编号", scene_field):
        return None
    index = filled[0]
    if fields[index] == "用例编号" and re.search(r"-(?:UT|IT)-\d+", displayed(row[index])):
        return None  # A linked case ID alone is still an incomplete case.
    return index if group_caption(row[index]) else None


COMMENT_OR_CODE = re.compile(r"(?<!\\)<!--.*?-->|" + CODE.pattern, re.S)


def _strip_comments(text):
    if "<!--" not in text:
        return text
    return COMMENT_OR_CODE.sub(lambda m: m[0] if m[1] else "\n" * m[0].count("\n"), text)


def visible_lines(text, tokens=None):
    """Keep physical line numbers. An inline comment cannot consume later blocks."""
    if tokens is None:
        tokens = parse_markdown(text)
    lines = text.splitlines()
    if tokens is not None:
        for token in tokens:
            if token.type in ("fence", "code_block", "html_block"):
                start, end = token.map
                lines[start:end] = [None] * (end - start)
            elif token.type == "inline" and any(n.type == "html_inline" and n.content.startswith("<!--")
                                                  for n in token.children):
                start, end = token.map
                lines[start:end] = _strip_comments("\n".join(lines[start:end])).split("\n")
        for n, line in enumerate(lines, 1):
            if line is not None:
                yield n, line
        return
    fence, comment = None, False
    for n, line in enumerate(lines, 1):
        mark = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = None
        elif comment or re.match(r"^ {0,3}<!--", line):
            comment = "-->" not in line
        elif mark and not (mark[1][0] == "`" and "`" in mark[2]):
            fence = mark[1]
        else:
            yield n, _strip_comments(line)


def cells(line):
    value = re.sub(r"^(?:\s*>\s*)+", "", line).strip().removeprefix("|")
    if value.endswith("|") and not value.endswith(r"\|"):
        value = value[:-1]
    return [x.strip().replace(r"\|", "|") for x in re.split(r"(?<!\\)\|", value)]


def _fallback_scan(lines, issues):
    heads, tables, stack = [], [], []
    table = previous = None
    for n, line in lines.items():
        heading = ATX.match(line)
        if heading:
            level = len(heading[1])
            stack = [h for h in stack if h["level"] < level]
            try:
                title = plain_title(heading[2] or "")
            except ValueError:
                title = heading[2] or ""
            stack.append(dict(line=n, level=level, title=title))
            heads.append(stack[-1])
        if "|" not in line or heading:
            table = previous = None
            continue
        if previous and n != previous[0] + 1:
            table = previous = None
        row = cells(line)
        if table is None and previous and all(re.fullmatch(r":?-+:?", x) for x in row):
            table = dict(line=n-1, section=[h["title"] for h in stack],
                         fields=previous[1], separator_width=len(row), rows=[], links={}, groups={})
            tables.append(table)
            if issues is not None and len(row) != len(previous[1]):
                issues.append(dict(line=n, problem="分隔行列数不符，表格未核实"))
        elif table:
            if table["fields"][0] == "规范项":
                try:
                    row[0] = plain_title(row[0])
                except ValueError:
                    pass  # Keep the source label when markup cannot be resolved.
            table["rows"].append((n, row))
            table["links"][n] = [inline_links(cell) for cell in row]
            filled = [i for i, cell in enumerate(row) if cell]
            if (len(filled) == 1 and filled[0] < len(table["fields"]) and
                    table["fields"][filled[0]] in ("用例编号", "测试场景", "场景与输入") and
                    not re.search(r"-(?:UT|IT)-\d+", row[filled[0]]) and
                    table["links"][n][filled[0]]):
                table["groups"][n] = filled[0]
        elif issues is not None and previous and _looks_like_separator(line):
            issues.append(dict(line=n, problem="疑似表格分隔行无效"))
        previous = n, row
    return heads, tables


def _looks_like_separator(line):
    return bool(re.fullmatch(r"[\s:|=+-]+", line) or
                any(re.fullmatch(r":?-+:?", value) for value in cells(line)))


def scan(text, tokens=None, issues=None):
    """Take table membership and row numbers from the renderer, retaining source widths."""
    if tokens is None:
        tokens = parse_markdown(text)
    lines = dict(visible_lines(text, tokens))
    if tokens is None:
        if issues is not None:
            issues.append(dict(line=1, problem="缺少 markdown-it-py，按源码列出候选，表格及链接渲染未核实", fallback=True))
        return _fallback_scan(lines, issues)
    heads, tables, stack, covered = [], [], [], set()
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            level = int(token.tag[1:])
            stack = [h for h in stack if h["level"] < level]
            stack.append(dict(line=token.map[0]+1, level=level, title=displayed(tokens[i+1])))
            heads.append(stack[-1])
        elif token.type == "html_block" and token.content.lstrip().startswith("<!--"):
            if issues is not None and "-->" not in token.content:
                issues.append(dict(line=token.map[0]+1, problem="HTML 注释未闭合，后续正文未核实"))
        elif token.type == "fence" and issues is not None:
            if token.map[1] - token.map[0] <= len(token.content.splitlines()) + 1:
                issues.append(dict(line=token.map[0]+1, problem="代码围栏未闭合，后续正文未核实"))
        elif token.type == "table_open":
            start, end = token.map
            covered.update(range(start+1, end+1))
            table = dict(line=start+1, section=[h["title"] for h in stack],
                         separator_width=len(cells(lines[start+2])), rows=[], links={}, groups={})
            tables.append(table)
        elif token.type == "tr_open":
            n = token.map[0] + 1
            row = []
        elif token.type in ("th_open", "td_open"):
            row.append(tokens[i+1])
        elif token.type == "tr_close":
            values = [_strip_comments(cell.content).strip() for cell in row]
            table["links"][n] = [links_in(cell) for cell in row]
            if n == table["line"]:
                table["fields"] = values
                continue
            fields = table["fields"]
            if fields[0] == "规范项":
                values[0] = displayed(row[0])
            table["rows"].append((n, values))
            if issues is not None and "模块标识" in fields:
                col = fields.index("模块标识")
                links = table["links"][n][col]
                if len(links) == 1 and links[0][0] != displayed(row[col]):
                    issues.append(dict(line=n, column="模块标识", problem="模块标识全文须为首页链接"))
            scene = next((f for f in ("测试场景", "场景与输入") if f in fields), None)
            if scene and (column := group_column(row, fields, scene)) is not None:
                table["groups"][n] = column
            # GFM fills missing cells and silently drops extra columns.
            if issues is not None and len(cells(lines[n])) != len(fields):
                issues.append(dict(line=n, section=heading_key(table["section"][-1]) if stack else "",
                                   problem="数据行列数不符"))
    if issues is not None:
        for n, line in lines.items():
            if n in covered or "|" not in line or "|" not in lines.get(n-1, ""):
                continue
            if _looks_like_separator(line):
                issues.append(dict(line=n, problem="疑似表格未被渲染，核对分隔行及列数"))
    return heads, tables


# Headers are read from the templates. An absent optional heading does not
# require a table. Applicability of those headings is checked against the project.
SECTIONS = {
    "design-index": {"2.3": False, "3.1": False, "3.3": False, "5.1": True, "6.1": True},
    "design-module": {"1.1": False, "1.2": False, "1.3": False, "8.2": True, "8.3": True, "10": True},
    "api-service": {"API 模块索引": True},
    "test-report": {"E": True, "F": True},
    "unit-test-report": {"A.2": True},
    "integration-test-report": {"B.2": True},
}
ASSETS = Path(__file__).resolve().parent.parent / "assets"
LINK = re.compile(r"\[((?:`[^`\n]*`|\\.|[^\[\]\\`\n])+)\]\(([^()\s]+)\)")


def heading_key(title):
    matched = re.match(r"^([A-Z]|\d+)(?:\.(\d+))?\.?\s+", title)
    if matched:
        return ".".join(x for x in matched.groups() if x)
    return title.split("（")[0].strip()


def rules_for(kind):
    kinds = ["test-report", "unit-test-report", "integration-test-report"] if kind == "report" else [kind]
    rules = {}
    for part in kinds:
        _, models = scan((ASSETS / (part + ".md")).read_text(encoding="utf-8"))
        for table in models:
            key = heading_key(table["section"][-1])
            if key in SECTIONS[part]:
                labels = None
                if part == "design-index" and key == "5.1":
                    labels = [row[0] for _, row in table["rows"]]
                    if (key in rules or len(table["fields"]) != 3 or len(labels) != 8
                            or not all(labels) or len(set(labels)) != 8):
                        raise ValueError("总设计模板 §5.1 须有一张三列八项的代码规范表")
                rules[key] = (table["fields"], SECTIONS[part][key], labels)
        if part == "design-index" and "5.1" not in rules:
            raise ValueError("总设计模板缺少 §5.1 代码规范表")
    return rules


def no_risk(heads, visible):
    """A single explicit conclusion in §6.1 may stand in for the risk table."""
    starts = [h["line"] for h in heads if heading_key(h["title"]) == "6.1"]
    if len(starts) != 1:
        return False
    start = starts[0]
    end = next((h["line"] for h in heads if h["line"] > start), float("inf"))
    body = "".join(line.strip() for n, line in visible.items() if start < n < end).strip("* ")
    return bool(re.fullmatch(
        r"(?:本次|当前|目前|暂|现阶段)?(?:未发现|未识别出?|不存在|没有|无)"
        r"(?:影响(?:总体方案|跨模块实施)(?:[、和或及与](?:总体方案|跨模块实施))?的|已知|重大|相关|新增|跨模块)?风险[。.!！]?",
        body))


def no_modules(tokens, section):
    """A documented empty inventory may replace only its own module summary."""
    within = False
    for i, token in enumerate(tokens or ()):
        if token.type == "heading_open" and token.level == 0:
            within = token.tag == "h3" and heading_key(displayed(tokens[i+1])) == section
        if within and token.type == "paragraph_open" and token.level == 0:
            return bool(re.match(r"^(?:无可枚举模块|模块未知)\s*[，。；、:：]\s*\S+", displayed(tokens[i+1])))
    return False


def module_link_problem(found, file):
    if len(found) != 1 or not found[0][0].strip():
        return "模块标识须直接链接对应模块首页"
    _, href = found[0]
    url = split_link(href)
    if url is None or url.scheme or url.netloc or url.fragment or url.query:
        return "模块标识须指向本地模块首页: " + href
    path = Path(unquote(url.path))
    if len(path.parts) != 2 or path.parts[0] == ".." or path.name != "index.md":
        return "模块首页路径应为 <module>/index.md: " + href
    try:
        root = file.parent.resolve()
        target = (root / path).resolve()
        if target.parent.parent != root or target.name != "index.md" or not target.is_file():
            return "模块首页不存在或超出设计目录: " + href
    except (OSError, RuntimeError):
        return "模块首页无法解析: " + href
    return None


def link_problem(found, file, anchor_cache, *, definition):
    try:
        return _check_links(found, file, anchor_cache, definition=definition)
    except (OSError, RuntimeError, ValueError) as error:
        return "无法核实链接目标: " + str(error)


def _check_links(found, file, anchor_cache, *, definition):
    if not found:
        return "名称须链接到对应文档、设计定义或证据"
    for label, href in found:
        if not label.strip():
            return "缺少链接名称"
        url = split_link(href)
        if url is None:
            return "链接地址无效: " + href
        if url.scheme or url.netloc:
            continue
        try:
            target = (file.parent / unquote(url.path)).resolve() if url.path else file
        except (OSError, RuntimeError):
            return "目标路径无法解析: " + href
        if not target.is_file():
            return "目标文件不存在: " + href
        fragment = unquote(url.fragment)
        if fragment and re.fullmatch(r"L[1-9]\d*(?:-L?[1-9]\d*)?", fragment):
            if definition:
                return "定义链接须指向设计章节: " + href
            numbers = [int(n) for n in re.findall(r"\d+", fragment)]
            if max(numbers) > len(target.read_bytes().splitlines()) or numbers[0] > numbers[-1]:
                return "行号超出范围: " + href
        elif definition and not fragment:
            return "名称须定位到具体定义: " + href
        elif fragment and target.suffix.lower() == ".md":
            if target not in anchor_cache:
                try:
                    heads = sections(target.read_text(encoding="utf-8").splitlines(keepends=True))
                    anchor_cache[target] = {a for h in heads for a in [h["anchor"], *h["aliases"]]}
                except ValueError:
                    return "需用项目 Markdown 解析器核对锚点: " + href
            if fragment not in anchor_cache[target]:
                return "目标锚点不存在: " + href
    return None


def check(path, kind, *, text=None, tokens=None):
    """A combined audit supplies its exact snapshot and parsed document."""
    issues, checked = [], []
    if text is None:
        text = path.read_text(encoding="utf-8")
    if tokens is None:
        tokens = parse_markdown(text)
    heads, tables = scan(text, tokens, issues)
    rules = rules_for(kind)
    present = {heading_key(h["title"]) for h in heads}
    if kind == "report" and "B" not in present and not any(k.startswith("B.") for k in present):
        rules.pop("B.2")
    groups = {k: [] for k in rules}
    for table in tables:
        for parent in reversed(table["section"]):
            key = heading_key(parent)
            if key in groups:
                groups[key].append(table)
                break
    anchor_cache = {}
    for section, (expected, required, labels) in rules.items():
        if not groups[section] and (required or section in present):
            if section == "6.1" and no_risk(heads, dict(visible_lines(text, tokens))):
                continue
            if section in ("A.2", "B.2") and no_modules(tokens, section):
                continue
            issues.append(dict(section=section, problem="缺少模板表格", expected=expected))
        if labels and len(groups[section]) > 1:
            issues.append(dict(section=section, line=groups[section][1]["line"], problem="代码规范须使用一张表格"))
        for table in groups[section]:
            checked.append(section)
            if table["fields"] != expected:
                issues.append(dict(section=section, line=table["line"], problem="表头不符", expected=expected, actual=table["fields"]))
                continue
            if table["separator_width"] != len(expected) or not table["rows"]:
                issues.append(dict(section=section, line=table["line"], problem="分隔行列数错误或表格无数据行"))
            if labels:
                actual = [row[0] for _, row in table["rows"]]
                if actual != labels:
                    line = next((n for i, (n, row) in enumerate(table["rows"])
                                 if i >= len(labels) or row[0] != labels[i]), table["line"])
                    issues.append(dict(section=section, line=line, column=expected[0],
                                       problem="规范项名称、数量或顺序不符", expected=labels, actual=actual))
            for index, (n, cells_in_row) in enumerate(table["rows"]):
                if len(cells_in_row) != len(expected):
                    issues.append(dict(section=section, line=n, problem="数据行列数不符"))
                    continue
                fields = dict(zip(expected, cells_in_row))
                found = table["links"][n]
                if n in table["groups"]:
                    col = table["groups"][n]
                    problem = link_problem(found[col], path, anchor_cache, definition=True)
                    if index + 1 == len(table["rows"]) or table["rows"][index + 1][0] in table["groups"]:
                        problem = "组头后缺少实际用例"
                    if problem:
                        issues.append(dict(section=section, line=n, column=expected[col], problem=problem))
                    continue
                for field, value in fields.items():
                    if not value:
                        issues.append(dict(section=section, line=n, column=field, problem="字段为空"))
                for field in ["模块标识", "共享能力", "依赖模块", "关联接口或类型", "调用接口", "验收条件", "模块", "问题", "验收项"]:
                    if field not in fields:
                        continue
                    value = fields[field]
                    if field == "问题" and value.strip("` ") in {"无", "无发现"}:
                        continue
                    if field == "验收项" and fields.get("结果", "").strip("` ") in {"FAIL", "INCOMPLETE"} and any(note in value for note in ("无设计依据", "设计依据缺失", "缺少设计依据")):
                        continue
                    definition = field in {"共享能力", "关联接口或类型", "调用接口", "验收条件", "验收项"}
                    links = found[expected.index(field)]
                    problem = (module_link_problem(links, path) if field == "模块标识" else
                               link_problem(links, path, anchor_cache, definition=definition))
                    if problem:
                        issues.append(dict(section=section, line=n, column=field, problem=problem))
                if "责任归属" in fields and fields["结果"].strip("` ") in {"FAIL", "INCOMPLETE"}:
                    for field in ("未满足项", "责任归属"):
                        if fields[field].strip("` ") in {"", "无", "—", "-"}:
                            issues.append(dict(section=section, line=n, column=field, problem="未通过项须说明缺口和归属"))
    result = dict(file=str(path), checked=checked, issues=[i for i in issues if not i.get("fallback")])
    if tokens is None:
        result["review"] = [i for i in issues if i.get("fallback")]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = [name for name in ("design-index", "design-module", "api-service")
               if (ASSETS / (name + ".md")).is_file()]
    if (ASSETS / "test-report.md").is_file():
        options.append("report")
    parser.add_argument("--kind", choices=options, required=True)
    parser.add_argument("document", type=Path)
    args = parser.parse_args()
    try:
        result = check(args.document.resolve(), args.kind)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return bool(result["issues"])


if __name__ == "__main__":
    raise SystemExit(main())
