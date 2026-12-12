"""Check a rendered report against its three bundled templates, without trusting prose lookalikes."""
from dataclasses import dataclass, field
from datetime import date
import re

from rendered_prose import rendered_tables
from table_headers import displayed, links_in, parse_markdown, scan


STATUS = re.compile(r"(?<![A-Za-z_])(PASS|FAIL|INCOMPLETE|不适用)(?![A-Za-z_])")
RESULTS = {"PASS", "FAIL", "SKIPPED", "NOT_IMPLEMENTED", "NOT_RUN"}
FINDING_CONFLICT = "报告审查发现与问题表矛盾"
STAMP = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})[ T](?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?!\d)")
ZONE = re.compile(r"(?<![A-Za-z])(?:[A-Z]{2,5}(?![A-Za-z])|[A-Za-z]+/[A-Za-z_]+|Z(?![A-Za-z])"
                  r"|[+-](?:[01]\d|2[0-3]):?[0-5]\d(?!\d)|北京时间|中国标准时间)")


# Check explicit claims about the current review, not incidental words like “所有问题”.
# Reasoning about the implementation and its risks remains the reviewer's job.
NUMBER = r"(?:[1-9]\d*|[一二两三四五六七八九十]+)"
QUANTITY = rf"(?:{NUMBER}(?:项|个|处|条))"
KIND = r"(?:非阻断性?|阻断性?|严重|一般|普通|轻微)"
PROBLEM = r"(?:排版|格式|代码|测试|文档|风格|行宽|接口)?(?:问题|缺陷|偏差|隐患)"
FINDING = re.compile(
    rf"(?:发现|查出|确认|存在|检出|(?<![所现既原持占])有|共|保留|记录|属于?|判为|记为|列为)"
    rf"了?{QUANTITY}?(?:新的?|新增)?{KIND}?的?{PROBLEM}"
    rf"|{QUANTITY}{KIND}(?:问题|缺陷|发现)|{KIND}{PROBLEM}(?:共计|共|为|[:：])?{QUANTITY}"
)
QUALIFIED = re.compile(
    r"未(?:发现|见|检出|确认|复现)|不存在|没有|无(?:任何|新增|已知|其他)?(?:非阻断|阻断|严重|一般|普通)?(?:问题|缺陷|发现|偏差|项)"
    r"|(?:不|未)(?:属于?|构成|算作|视为)|(?:^|[^0-9])(?:0|零)(?:项|个|处|条)|可能|疑似|待核实|尚不确定"
)
HISTORY = re.compile(r"历史|范围外|上轮|此前|已(?:经)?(?:解决|修复|关闭|消除)")
NO_FINDINGS = re.compile(r"^(?:本次|本轮)(?:审查|核查|复核|验收)?(?:未发现|无|没有)(?:任何)?(?:问题|发现|缺陷|偏差)$")
VERSION_REFERENCE = re.compile(r"(?:同|见|参见)报告信息(?:中的?)?源码版本[。.]?|同报告信息[。.]?")


def review_clauses(text):
    for sentence in re.split(r"[。！？!?；;\n]|但是?", text):
        if re.search(r"若|假设|例如|举例|一旦|如果|是否", sentence):
            continue
        for part in re.split(r"[，,]", sentence):
            clause = re.sub(r"\s+", "", part)
            if not HISTORY.search(clause):
                yield clause


def declares_finding(text):
    return any(FINDING.search(c) and not QUALIFIED.search(c) for c in review_clauses(text))


NO_PROOF = re.compile(r"无|[—–-]+|暂无|待核|待定|未提供|不适用|PASS|FAIL|INCOMPLETE|SKIPPED|NOT_RUN|N/?A", re.I)
CHECK = r"(?:检查|核实|核对|验证|测试|用例|回归|验收|实跑|命令|探针)"
NOT_CHECKED = r"(?:未执行|未运行|未验证|未检查|未核实|未核对|无法验证|无法确认|未通过)"
PROOF_GAP = re.compile(
    # An operation that did not run (e.g. a prohibited charge) can be the expected observation.
    # Require a missing check, not a bare suffix on an arbitrary business action.
    rf"(?:^|本项|本轮|此次|本次|该项|{CHECK}|版本[0-9A-Za-z_.-]*)[尚仍暂]?{NOT_CHECKED}$"
    rf"|{NOT_CHECKED}(?:该项?|本项?|这项|相关|必要)?{CHECK}$"
    rf"|(?:实跑|执行|运行|检查|验证|测试|验收)失败$|(?:无|缺少|缺乏)(?:必要|可用|验证|执行)?证据$"
)


def missing_proof(text):
    """Check rendered evidence independently of the declared verdict."""
    value = text.strip().rstrip("。.!！?？").rstrip()
    if not value or NO_PROOF.fullmatch(value):
        return True
    return any(PROOF_GAP.search(c.rstrip("."))
               and not re.search(r"不适用|非必需|无需|无须|仅供参考|可选", c)
               for c in review_clauses(text))


def dated(value):
    match = STAMP.search(value)
    if not match or not ZONE.search(value):
        return False
    try:
        date.fromisoformat(match[1])
    except ValueError:
        return False
    return True


@dataclass
class Section:
    title: str
    line: int
    children: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    items: list = field(default_factory=list)
    prose: list = field(default_factory=list)


def sections(text, tokens, issues):
    root = Section("", 1)
    stack = [(0, root)]
    _, tables = scan(text, tokens, issues)
    indexed = {t["line"]: t for t in tables}
    item = False
    for i, token in enumerate(tokens):
        current = stack[-1][1]
        if token.type == "heading_open" and token.level == 0:
            level = int(token.tag[1:])
            while stack[-1][0] >= level:
                stack.pop()
            node = Section(displayed(tokens[i+1]), token.map[0]+1)
            if level != stack[-1][0]+1 and not (level == 2 and len(stack) == 1):
                issues.append(dict(line=node.line, problem="报告标题层级跳级"))
            stack[-1][1].children.append(node)
            stack.append((level, node))
        elif token.type == "table_open" and token.level == 0:
            current.tables.append(indexed[token.map[0]+1])
        elif token.type == "list_item_open" and token.level == 1:
            item = True
        elif token.type == "list_item_close" and token.level == 1:
            item = False
        elif token.type == "inline" and token.map and tokens[i-1].type == "paragraph_open":
            if item and token.level == 3:
                current.items.append((token.map[0]+1, displayed(token), links_in(token)))
                item = False
            elif token.level == 1:
                current.prose.append(displayed(token))
    return root


def plain(cell):
    return cell.strip().strip("*` ").strip()


def labels(section):
    return [value.split("：", 1)[0].split(":", 1)[0] for _, value, _ in section.items]


class Report:
    def __init__(self, assets):
        self.findings = []

        def model(name):
            text = (assets / (name + ".md")).read_text(encoding="utf-8")
            parsed = parse_markdown(text)
            if parsed is None:
                raise ValueError("无法解析报告模板")
            return sections(text, parsed, []).children[0]

        self.main = model("test-report")
        self.unit = model("unit-test-report")
        self.integration = model("integration-test-report")

    def issue(self, line, rule, detail):
        self.findings.append(dict(line=line, rule=rule, detail=detail or "缺少有效值"))

    def order(self, section, what, observed, expected):
        actual = [name for _, name in observed]
        if actual == expected:
            return
        index = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                     min(len(actual), len(expected)))
        line = observed[index][0] if index < len(actual) else section.line
        self.issue(line, what, f"{section.title} 第 {index+1} 项应为 "
                   f"{expected[index] if index < len(expected) else '结束'}，实际为 "
                   f"{actual[index] if index < len(actual) else '缺失'}。标准顺序：{'、'.join(expected)}")

    def items(self, section, expected, before=None, after=None):
        """Recognise only top-level list fields with a value, not table cells, comments or paragraphs."""
        values, actual = {}, []
        for line, shown, links in section.items:
            match = next((name for name in expected if re.match(re.escape(name)+r"(?:\s*[:：]|\s+)", shown)), None)
            actual.append((line, match or shown[:32]))
            if not match:
                continue
            value = shown[len(match):].strip().lstrip("：:").strip()
            if not value:
                self.issue(line, "报告字段为空", match)
            if (before and line >= before) or (after and line <= after):
                self.issue(line, "报告字段位置错误", f"{section.title} · {match}")
            values[match] = line, value, links
        if "复验范围" in expected and "复验范围" not in values:
            description = values.get("审查完成情况", (0, ""))[1]
            if not re.match(r"^(?:本轮|本次)?\s*(?:为|是)?\s*复验", description):
                expected = [key for key in expected if key != "复验范围"]
        self.order(section, "报告列表字段缺失、重复或顺序错误", actual, expected)
        return values

    def tables(self, section, models, fixed=()):
        """A table belongs to its immediate heading. A similar table elsewhere cannot fill its slot."""
        if len(section.tables) != len(models):
            self.issue(section.line, "报告表格数量不符",
                       f"{section.title} 应有 {len(models)} 张表，实际 {len(section.tables)} 张")
        checked = []
        for i, model in enumerate(models):
            table = section.tables[i] if i < len(section.tables) else None
            fields = model["fields"]
            if not table or table["fields"] != fields:
                self.issue(table["line"] if table else section.line, "报告表头或位置错误",
                           f"{section.title} 第 {i+1} 张表应为 {' | '.join(fields)}")
                checked.append([])
                continue
            if not table["rows"]:
                self.issue(table["line"], "报告空表", section.title)
            rows = [(line, [plain(v) for v in cells]) for line, cells in table["rows"] if len(cells) == len(fields)]
            for line, cells in rows:
                if not all(cells):
                    self.issue(line, "报告单元格为空", section.title)
            if i in fixed:
                self.order(section, "报告固定行缺失、重复或顺序错误", [(n, row[0]) for n, row in rows],
                           [row[0] for _, row in model["rows"]])
            checked.append(rows)
        return checked

    def status(self, values, key, expected=None, optional=False):
        if key not in values:
            return None
        line, value = values[key][:2]
        matches = [m for m in STATUS.findall(value) if optional or m != "不适用"]
        if len(matches) != 1:
            self.issue(line, "报告状态无效", f"{key} 须有唯一适用的状态，实际为 {value}")
            return None
        if expected and matches[0] != expected:
            self.issue(line, "报告状态不一致", f"{key} 应与 {expected} 一致，实际为 {matches[0]}")
        return matches[0]

    def metadata(self, values, clock, status):
        if clock in values:
            line, value = values[clock]
            unknown = re.match(r"^(?:未启动|未执行|未知|未核实|无法取得)[，。；、:：\s]\S+", value)
            if not dated(value) and (status == "PASS" or not unknown):
                self.issue(line, "报告时间格式错误", f"{clock} 需有真实日期、时分秒和时区")
        if "执行者" in values and values["执行者"][1] != "inspector:validator":
            self.issue(values["执行者"][0], "报告执行者错误", "执行者字段应为 inspector:validator")

    def headings(self, section, expected):
        self.order(section, "报告章节缺失、重复或顺序错误",
                   [(h.line, h.title) for h in section.children], [h.title for h in expected])
        return {node.title: node for node in section.children}

    def details(self, summary, section, model, category, no_modules):
        self.tables(section, [])
        if not section.children and no_modules and absent(section):
            return
        if not section.children:
            self.issue(section.line, "报告缺少模块明细", section.title)
        names = []
        for i, child in enumerate(section.children, 1):
            prefix = f"{category}.3.{i} "
            if not child.title.startswith(prefix) or not child.title[len(prefix):].strip():
                self.issue(child.line, "报告模块标题错误", f"应为 {prefix}模块名称")
            name = child.title[len(prefix):].strip()
            names.append(name)
            self.headings(child, [])
            rows, = self.tables(child, model.tables)
            fields = self.items(child, labels(model), before=child.tables[0]["line"] if child.tables else None)
            status = self.status(fields, "模块状态", summary.get(name))
            for line, row in rows:
                if row[5] not in RESULTS:
                    self.issue(line, "报告用例结果无效", row[5])
                if row[2] not in ("正常", "边界", "异常"):
                    self.issue(line, "报告用例类型无效", row[2])
                if (row[5] == "FAIL" and status != "FAIL") or (status == "PASS" and row[5] != "PASS"):
                    self.issue(line, "报告模块状态与实例不符", name)
            if "用例定义" in fields and not fields["用例定义"][2] and any("设计外补充" not in r[-1] for _, r in rows):
                self.issue(fields["用例定义"][0], "报告用例定义缺少链接", name)
        if len(set(names)) != len(names) or set(names) != set(summary):
            self.issue(section.line, "报告汇总与模块分组不符", f"汇总 {list(summary)}，明细 {names}")

    def suite(self, section, model, category, state):
        kind = "单元" if category == "A" else "集成"
        docs = self.headings(section, model.children)
        self.tables(section, [])
        summary = {}
        module_count, no_modules, incomplete = None, False, False
        for i, canonical in enumerate(model.children):
            part = docs.get(canonical.title)
            if part is None:
                continue
            if i not in (3, 4):
                self.headings(part, [])
            if i == 0:
                info, commands, _ = self.tables(part, canonical.tables, (0,))
                metadata = {r[0]: (n, r[1]) for n, r in info}
                if "源码版本" in metadata and self.version:
                    n, version = metadata["源码版本"]
                    if (version != self.version and not VERSION_REFERENCE.fullmatch(version)):
                        self.issue(n, "报告源码版本不一致", "各测试分节应与报告信息使用相同版本或明确引用主表源码版本")
                self.status(metadata, kind+"状态", state)
                self.metadata(metadata, "测试日期", state)
                incomplete = metadata.get("用例盘点", (0, ""))[1].startswith("不完整")
                for field, choices in (("用例盘点", ("完整", "不完整")), ("执行情况", ("已完成", "失败", "中断", "未启动"))):
                    if field in metadata:
                        line, value = metadata[field]
                        if not value.startswith(choices) or (state == "PASS" and not value.startswith(choices[0])):
                            self.issue(line, "报告执行情况或盘点无效", f"{field} · {value}")
                for line, row in commands:
                    tag = "UT" if category == "A" else "IT"
                    if not re.search(r"(?<![A-Za-z])"+tag+r"(?![A-Za-z])", row[2]):
                        self.issue(line, "报告测试类别无效", f"{part.title} 需注明 {tag}")
            elif i == 1:
                rows, = self.tables(part, canonical.tables, (0,))
                for line, row in rows:
                    if row[0] == "模块数":
                        module_count = row[1]
                    if row[0] in ("测试实例数", "通过率") and incomplete and row[1] != "未知":
                        self.issue(line, "盘点不完整", row[0] + "须写未知")
                    if row[0] == "测试实例数" and state == "PASS" and not re.fullmatch(r"[1-9]\d*", row[1]):
                        self.issue(line, "报告通过状态缺少有效实例", row[1])
            elif i == 2:
                if not part.tables and state != "PASS" and (module_count == "0" or incomplete) and absent(part):
                    no_modules = True
                    continue
                rows, = self.tables(part, canonical.tables)
                for line, row in rows:
                    links = part.tables[0]["links"][line][0]
                    name = links[0][0] if links else row[0]
                    if name in summary or row[-1] not in ("PASS", "FAIL", "INCOMPLETE"):
                        self.issue(line, "报告模块重复或状态无效", name)
                    summary[name] = row[-1]
                    if (state == "PASS" and row[-1] != "PASS") or (row[-1] == "FAIL" and state != "FAIL"):
                        self.issue(line, "报告分类状态与模块不符", name)
            elif i == 3:
                self.details(summary, part, canonical.children[0], category, no_modules)
            elif i == 4:
                self.tables(part, [])
                if not part.children and (state == "FAIL" or not re.fullmatch(r"无[。.]?", "".join(part.prose))):
                    self.issue(part.line, "报告失败详情缺失", "无失败及执行错误时写无，有失败时按模板逐项说明")
                if part.children and state == "PASS":
                    self.issue(part.line, "报告失败详情与状态不符", "重试归入执行信息，历史与负向验证归入 C 节")
                for error in part.children:
                    self.headings(error, [])
                    self.tables(error, [])
                    expected = ["命令", "退出码", "原因"] if error.title.startswith("执行错误") else labels(canonical.children[0])
                    self.items(error, expected)
            elif i == 5:
                if category == "A" and not part.tables:
                    if not re.search(r"未(?:启用|开启|采集|统计|运行|执行|配置|收集|生成|提供|获取|测量)|不(?:支持|可用|适用)|无法", "".join(part.prose)):
                        self.issue(part.line, "报告覆盖率说明缺失", "填写覆盖率表或明确未启用及不可用原因")
                else:
                    self.tables(part, canonical.tables, (0,) if category == "B" else ())
            elif i == 6:
                self.tables(part, [])
                self.status(self.items(part, labels(canonical)), kind+"状态", state)

    def check(self, text, tokens):
        problems = []
        root = sections(text, tokens, problems)
        for item in problems:
            self.issue(item["line"], "报告 Markdown 结构错误", item["problem"])
        if not text.splitlines() or text.splitlines()[0] != "# "+self.main.title:
            self.issue(1, "报告首行错误", "首行应为 # "+self.main.title)
        if not root.children or root.children[0].title != self.main.title or len(root.children) != 1:
            self.issue(1, "报告主标题错误", self.main.title)
            if not root.children:
                return self.findings
        report = root.children[0]
        self.tables(report, [])
        header, c, d, e, f = self.main.children
        info = next((h for h in report.children if h.title == header.title), None)
        fields = {}
        if info:
            records, = self.tables(info, header.tables, (0,))
            fields = {r[0]: (n, r[1]) for n, r in records}
            self.headings(info, [])
        unit = self.status(fields, "单元状态")
        self.version = fields.get("源码版本", (0, ""))[1]
        integration = self.status(fields, "集成状态", optional=True)
        decision = self.status(fields, "技术验收")
        self.metadata(fields, "执行时间与环境", decision)
        expected = [header, self.unit]
        if integration != "不适用":
            expected.append(self.integration)
        docs = self.headings(report, [*expected, c, d, e, f])
        for key, model, state in (("A", self.unit, unit), ("B", self.integration, integration)):
            if model.title in docs:
                self.suite(docs[model.title], model, key, state)
        for model in (c, d, e, f):
            section = docs.get(model.title)
            if not section:
                continue
            self.headings(section, [])
            rows, = self.tables(section, model.tables, (0,) if model is d else ())
            first = section.tables[0]["line"] if section.tables else None
            if model is e:
                review = self.items(section, labels(model), before=first)
                if rows and rows[0][1][0] != "无":
                    for field_name, (line, value, _) in review.items():
                        if any(NO_FINDINGS.fullmatch(c) for c in review_clauses(value)):
                            self.issue(line, FINDING_CONFLICT, f"E 节“{field_name}”声明无发现，但问题表已有记录")
                elif len(rows) == 1:
                    for field_name, (line, value, _) in review.items():
                        if declares_finding(value):
                            self.issue(line, FINDING_CONFLICT,
                                       f"E 节“{field_name}”声明存在问题，问题表却为无。核实后补录 findings 或更正表述")
                for line, row in rows:
                    if row[0] == "无":
                        if len(rows) != 1 or any(v != "—" for v in row[1:]):
                            self.issue(line, "报告无问题行无效", "无发现时只有一行，问题列写无，其余列写 —")
                    elif row[1] not in ("高", "中", "低") or not row[4].startswith(("是", "否")):
                        self.issue(line, "报告问题判定无效", "严重程度及是否阻断须按模板填写")
                    elif row[4].startswith("是") and decision != "FAIL":
                        self.issue(line, "阻断项与技术验收不符", "存在确认阻断时技术验收应为 FAIL")
            if model is f:
                self.status(self.items(section, labels(model), after=first), "技术验收结论", decision)
                # Read the same visible values as the final evidence comparison, including link labels.
                cells = next((t["rows"][1:] for t in rendered_tables(tokens) if t["line"] == first), [])
                for (line, row), rendered in zip(rows, cells):
                    if row[2] == "PASS" and (row[3:] != ["无", "—"] or missing_proof(displayed(rendered[1]))):
                        self.issue(line, "报告验收结果不一致", "PASS 项须有验证证据，未满足项填无，责任归属填 —")
                    if row[2] not in ("PASS", "FAIL", "INCOMPLETE"):
                        self.issue(line, "报告验收结果无效", row[2])
                    elif (row[2] == "FAIL" and decision != "FAIL") or (decision == "PASS" and row[2] != "PASS"):
                        self.issue(line, "报告验收结果不一致", f"本项 {row[2]}，技术验收 {decision}")
        return self.findings


def absent(section):
    return bool(section.prose and re.match(r"^(?:无可枚举模块|模块未知)\s*[，。；、:：]\s*\S+", section.prose[0]))


def check_report(text, tokens, assets):
    """Only check the declared structure. Scope, run records and cross-file evidence are checked separately."""
    if tokens is None:
        return [dict(line=1, rule="报告解析受阻", detail="缺少 markdown-it-py")]
    return Report(assets).check(text, tokens)
