"""Compare rendered evidence, not Markdown source bytes, with the authenticated draft."""
import re
from urllib.parse import unquote

from case_refs import CASE_ID
from rendered_prose import rendered_tables
from report_format import VERSION_REFERENCE, sections
from table_headers import displayed, links_in, parse_markdown


OUTCOME = re.compile(r"\s+([A-Z_]+(?:、[A-Z_]+)*)(?![A-Za-z_])")
LOG = re.compile(r"build/tests/runs/[^/\s]+/artifacts/variant-\d+/test\.log(?![\w./-])")
HEADERS = {"报告信息": "执行信息", "A": "单元测试", "B": "集成测试", "C": "历史或负向验证",
           "D": "资源与限制", "E": "问题", "F": "验收项"}
# Older submissions explicitly allowed edits to the execution context and D notes.
LEGACY_RUN_FIELDS = {"项目名称", "设计文档", "执行时间与环境", "执行者", "项目根目录", "本轮 run-id",
                     "测试命令与耗时", "源码版本", "单元状态", "集成状态", "技术验收", "产物位置"}


def statement(text):
    """Compare rendered claims, allowing sentence punctuation but preserving numbers, units and paths."""
    return text.rstrip("。.").translate(str.maketrans({"；": "。", "，": ","}))


def row_identity(section, cells, *, legacy=False):
    values = tuple(displayed(cell) for cell in cells)
    links = tuple(tuple(links_in(cell)) for cell in cells)
    if section == "E":
        # The generated impact is followed by editable supporting references.
        # Earlier sessions explicitly allowed rewording this combined cell.
        impact = None if legacy else values[3].partition("，依据 ")[0].rstrip("。.")
        return (values[0], links[0], values[1], values[2].rstrip("。."), impact,
                values[4], values[5].rstrip("。."))
    if section == "F":
        if legacy:
            results = tuple((case[0], status[1]) for case in CASE_ID.finditer(values[1])
                            if (status := OUTCOME.match(values[1], case.end())))
            if results:
                return values[0], links[0], values[2:], results
        # A criterion may be entirely manual. Its observation and evidence links
        # are part of the decision, even when there is no automated result pair.
        return values[0], statement(values[1]), values[2:], links
    if section == "D" or (section == "报告信息" and values[0] not in LEGACY_RUN_FIELDS):
        return values[0], statement(values[1]), links
    if section == "C" and values[0] == "本轮负向":
        visible = tuple(LOG.findall(values[4]))
        destinations = tuple(unquote(href).removeprefix("../") for _, href in links[4])
        logs = destinations or visible
        if visible and destinations and visible != destinations:
            logs = (visible, destinations)
        return values[:4], logs
    if section == "C" and values[4].startswith("历史 ") and links[3]:
        # H rows have an editable stage label and a reviewer note after the command.
        command = next((n.content for n in cells[2].children if n.type == "code_inline"), None)
        result = values[3].removesuffix(links[3][-1][0]).strip()
        return "历史", values[1], command, result, tuple(href for _, href in links[3]), values[4]
    # Manual history has no backing receipt. Preserve the full declared result.
    return values, links


def review_summary(value):
    # Keep the counters distinct even where two of them currently have the same
    # value. The heading of the risk count changed between validator versions.
    value = re.sub(r"\s+", "", value).replace("R风险核查", "主动核查")
    return tuple(re.findall(r"\d+个文件|\d+批|\d+个变更单元|"
                            r"(?:受阻|设计清单|未对账|阻断|主动核查|受控故障检出覆盖|独立探针|不适用)\d+项?"
                            r"|build/tests/runs/[^/]+/artifacts/result\.json|[0-9a-f]{64}", value))


def inventory(text, *, legacy=False):
    """Preserve each fact's section, table, module and line. Ignore examples in prose."""
    tokens = parse_markdown(text)
    if tokens is None:
        raise ValueError("cannot parse report evidence")
    report = sections(text, tokens, []).children[0]
    tables = {t["line"]: t["rows"][1:] for t in rendered_tables(tokens)}
    result = {}
    version = None

    def collect(section, part, rows):
        nonlocal version
        for i, table in enumerate(part.tables):
            records = tables[table["line"]]
            if len(records) != len(table["rows"]):
                raise ValueError(f"ambiguous {section} evidence rows")
            for (n, _), cells in zip(table["rows"], records):
                identity = row_identity(section, cells, legacy=legacy)
                if section == "报告信息":
                    label = displayed(cells[0])
                    if legacy and label not in LEGACY_RUN_FIELDS:
                        continue
                    if label == "源码版本":
                        version = identity
                elif section == "D" and legacy:
                    continue
                elif section in ("A", "B") and displayed(cells[0]) == "源码版本":
                    if VERSION_REFERENCE.fullmatch(displayed(cells[1])):
                        identity = version
                rows.append((n, (part.title, i, identity)))
        for line, shown, links in part.items:
            if section == "E" and shown.startswith("审查完成情况"):
                rows.append((line, ("审查完成情况", review_summary(shown))))
            elif section in ("A", "B") and part.title.startswith(f"{section}.3."):
                # Includes the executed file, module, actual IT call and mock boundary.
                rows.append((line, (part.title, shown, links)))
            elif section == "F" or section in ("A", "B") and part.title.startswith(f"{section}.6 "):
                # Status labels alone cannot identify contradictory counts,
                # skipped cases, scope or the actual basis of the approval.
                claim = re.sub(r"^技术验收结论[:：]\s*(?:本次|本轮)(?:为|是)?\s*", "技术验收结论：", shown)
                rows.append((line, (part.title, statement(claim), links)))
        for child in part.children:
            collect(section, child, rows)

    for part in report.children:
        key = part.title.partition(".")[0]
        if key not in HEADERS:
            continue
        if key in result:
            raise ValueError(f"ambiguous {key} evidence section")
        rows = []
        collect(key, part, rows)
        result[key] = part.line, rows
    if not (HEADERS.keys()-{"B"}) <= result.keys():
        raise ValueError("missing report evidence section")
    return result


def differences(draft, final, *, legacy=False):
    """Check both full and incremental readback after ordinary format and link checks."""
    if draft == final:
        return []
    expected, actual = inventory(draft, legacy=legacy), inventory(final, legacy=legacy)
    issues = []
    for key, label in HEADERS.items():
        _, before = expected.get(key, (1, []))
        header, after = actual.get(key, (1, []))
        mismatch = next((i for i, (a, b) in enumerate(zip(before, after)) if a[1] != b[1]), None)
        if mismatch is None and len(before) == len(after):
            continue
        i = mismatch if mismatch is not None else min(len(before), len(after))
        line = after[i][0] if i < len(after) else header
        detail = f"{label}第 {i+1} 项与封存事实不同，请核对内容、顺序及证据"
        if len(before) != len(after):
            detail += f"（应有 {len(before)} 项，实际 {len(after)} 项）"
        if i < len(before):
            detail += f"，见 report-draft.md 第 {before[i][0]} 行"
        section = key if key == "报告信息" else f"报告 {key} 节"
        issues.append(dict(line=line, rule=f"{section}与已封存的验收记录不一致", detail=detail))
    return issues
