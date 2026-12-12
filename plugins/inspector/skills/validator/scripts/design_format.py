"""Validate the rendered body of a design against the templates shipped with the skill."""
from datetime import date
import re

from table_headers import displayed, document_links, heading_key, parse_markdown, scan, split_link


OPTIONAL_FIELDS = {"设计约束", "模块特有约束", "模块特有条件", "已分配上限", "数据集依赖",
                   "资源与位置例外", "防护回归验证", "公共请求头"}
CASE = re.compile(r"([\w.-]+)-(UT|IT)-([0-9]{3,})(?:\[[^]\n]+\]|/[^\n]+)?")
STATUS = {"⏳ 待实现", "🔄 待迭代", "🧪 待测试"}
NO_ISSUES = re.compile(r"(?:本次|目前|当前|暂|现阶段)?(?:没有|不存在|未发现|未识别出?|无)"
                       r"(?:影响(?:实施|总体方案|跨模块实施)(?:[、和或及与](?:总体方案|跨模块实施))?的|"
                       r"阻塞实施的|已知|重大|相关|新增|跨模块|模块内|模块|需确认的|待确认的|未决|待确认|待解决)*"
                       r"(?:问题|事项|风险|待确认项)?[。.!！]?")


def _lines(inline):
    """Bold key labels must start real prose lines, never code, quotes or table cells."""
    nodes = []
    n = inline.map[0] + 1
    for node in [*inline.children, None]:
        if node is not None and node.type not in ("hardbreak", "softbreak"):
            if node.type != "text" or node.content:
                nodes.append(node)
            continue
        label = None
        if ([c.type for c in nodes[:3]] == ["strong_open", "text", "strong_close"]
                and (len(nodes) == 3 or (nodes[3].type == "text" and re.match(r"[:：\s]", nodes[3].content)))):
            label = nodes[1].content.strip()
            nodes = nodes[3:]
        text = "".join(c.content for c in nodes if c.type in ("text", "code_inline", "text_special", "image"))
        yield n, label, text.strip().lstrip(":：").strip()
        nodes = []
        n += 1


class Section:
    def __init__(self, line, title="", code=False):
        self.line, self.title, self.code = line, title, code
        self.children, self.fields, self.tables, self.prose, self.links, self.fences = [], [], [], [], [], []

    @property
    def key(self):
        return heading_key(self.title)

    def sections(self):
        yield self
        for child in self.children:
            yield from child.sections()

    def meaningful(self):
        return bool(self.tables or self.prose or self.fences or self.children)


def _tree(text, tokens, issue):
    errors = []
    _, tables = scan(text, tokens, errors)
    for error in errors:
        issue(error["line"], "Markdown 结构", error["problem"])
    by_line = {t["line"]: t for t in tables}
    stack = [Section(1)]
    quote = 0
    for i, token in enumerate(tokens):
        if token.type.startswith("blockquote_"):
            quote += token.nesting
        if quote or not token.map:
            continue
        n = token.map[0] + 1
        if token.type == "heading_open":
            depth = int(token.tag[1:])
            if depth == 1:
                continue  # Document identity and metadata are checked by the caller.
            if depth > len(stack) + 1 or token.level:
                issue(n, "标题层级", "章节须按模板逐级展开")
            stack = stack[:depth-1]
            inline = tokens[i+1]
            nodes = [x for x in inline.children if x.type != "text" or x.content.strip()]
            section = Section(n, displayed(inline), len(nodes) == 1 and nodes[0].type == "code_inline")
            stack[-1].children.append(section)
            stack.append(section)
        elif token.type == "table_open":
            stack[-1].tables.append(by_line[n])
        elif token.type == "fence" and token.content.strip():
            stack[-1].fences.append((n, token.info.strip()))
        elif token.type == "inline" and tokens[i-1].type == "paragraph_open":
            section = stack[-1]
            section.links.extend(document_links([token]))
            for line, label, value in _lines(token):
                if label:
                    section.fields.append((line, label))
                if value:
                    section.prose.append((line, value))
    return stack[0]


def _valid_status(value, column):
    if value in STATUS:
        return True
    if value == "✅ 已完成":
        return column in ("验收条件", "实施内容")
    if column == "验收条件":
        return False
    if value == "✅ 已完成 (自测日期未知)":
        return column in ("测试场景", "场景与输入")
    found = re.fullmatch(r"✅ 已完成 \(([0-9]{4}-[0-9]{2}-[0-9]{2})\)", value)
    if not found:
        return False
    try:
        date.fromisoformat(found[1])
        return True
    except ValueError:
        return False


def _template_name(text):
    return re.sub(r"（(?:按需(?:出现)?|多功能必需，单功能省略)）$", "", text)


class Design:
    def __init__(self, kind):
        self.kind = kind
        self.issues = []
        self.ids = set()
        self.matched_tables = set()

    def issue(self, n, rule, detail):
        self.issues.append(dict(line=n, rule=rule, detail=detail))

    def fields(self, actual, model):
        """Match ordered fields within the direct section, before any new heading."""
        labels = [_template_name(k) for _, k in model.fields]
        if not labels:
            return
        positions = {}
        last = -1
        for i, (line, key) in enumerate(actual.fields):
            if key not in labels:
                continue
            if key in positions or labels.index(key) < last:
                self.issue(line, "字段重复或错序", key + " · 模板顺序 " + "、".join(labels))
            positions[key] = line
            last = labels.index(key)
            end = actual.fields[i+1][0] if i+1 < len(actual.fields) else float("inf")
            if not (any(line <= n < end for n, _ in actual.prose + actual.fences)
                    or any(line < t["line"] < end for t in actual.tables)):
                self.issue(line, "字段缺少内容", key)
            if key == "公共约定" and not any(
                    line <= n < end and (url := split_link(href)) and url.path.endswith("index.md") and url.fragment
                    for n, _, href in actual.links):
                self.issue(line, "缺少公共测试约定链接", "应链接总设计 §5.2")
        for name in labels:
            if name not in positions and name not in OPTIONAL_FIELDS:
                self.issue(actual.line, "设计字段缺失", f"{actual.title or self.kind} · {name}")
        return positions

    def table(self, table, expected, owner):
        self.matched_tables.add(table["line"])
        fields = expected["fields"]
        if table["fields"] != fields:
            self.issue(table["line"], "表头不符", f"{owner.title} · " + "、".join(fields))
            return
        rows = table["rows"]
        if not rows:
            self.issue(table["line"], "表格缺少数据", owner.title)
        if self.kind == "design-index" and owner.key in ("5.1", "5.2"):
            names = [row[0] for _, row in expected["rows"]]
            if [row[0].strip("*` ") for _, row in rows] != names:
                self.issue(table["line"], "固定项目缺失、重复或错序", owner.title + " · " + "、".join(names))
            for line, row in rows:
                if row[0].strip("*` ") == "规范报告" and not re.search(
                        r"(?<![\w/-])tests/test-report\.md(?![\w.-])", row[1]):
                    self.issue(line, "规范报告路径", "明确填写 tests/test-report.md")
        is_case = fields[0] == "用例编号"
        for i, (line, values) in enumerate(rows):
            links = table["links"][line]
            if is_case and line in table["groups"]:
                col = table["groups"][line]
                if (not table["links"][line][col] or i+1 == len(rows) or rows[i+1][0] in table["groups"]):
                    self.issue(line, "用例组头无效", "组头须有归属链接，且组内有用例")
                continue
            if fields == ["功能", "API 定义"]:
                if len(links[0]) != 1 or not links[1] or any(
                        not label or not (url := split_link(href)) or not url.fragment
                        for cell in links for label, href in cell):
                    self.issue(line, "功能索引定位", "功能和对应入口须分别链接到具体定义")
            if "实施内容" in fields and CASE.search(values[fields.index("完成条件")]):
                if not any(label and (url := split_link(href)) and url.fragment
                           for label, href in links[fields.index("实施内容")]):
                    self.issue(line, "实施内容定位", "业务步骤须链接功能或接口定义")
            for key, value in zip(fields, values):
                if not value.strip():
                    self.issue(line, "表格单元格为空", owner.title + " · " + key)
                elif key == "状态" and not _valid_status(value, fields[1]):
                    self.issue(line, "状态或完成日期不符", value)
                elif key == "必填" and value not in ("是", "否"):
                    self.issue(line, "必填标记不符", value)
                elif key == "类型" and is_case and not set(re.split(r"\s*[/／、]\s*", value)) <= {"正常", "边界", "异常"}:
                    self.issue(line, "用例类型不符", value)
            if is_case:
                found = CASE.fullmatch(values[0].strip("`"))
                kind = "UT" if owner.key == "8.2" else "IT"
                if not found or found[2] != kind or not found[3].strip("0"):
                    self.issue(line, "用例编号不符", f"{owner.title} · 需要 {kind} 编号")
                else:
                    identity = found[1], kind, found[3].lstrip("0")
                    if identity in self.ids:
                        self.issue(line, "用例编号重复", values[0])
                    self.ids.add(identity)

    def tables(self, actual, model, grouped=False):
        if not model.tables:
            return
        rows = [t for s in (actual.sections() if grouped else [actual]) for t in s.tables]
        if not rows:
            if ((self.kind == "design-index" and actual.key in ("6.1", "6.2"))
                    or (self.kind == "design-module" and actual.key == "11")):
                statement = "".join(value for _, value in actual.prose)
                risk = actual.key == "6.1"
                if NO_ISSUES.fullmatch(statement) and ("风险" in statement) == risk:
                    return
            self.issue(actual.line, "缺少模板表格", actual.title)
            return
        if not grouped and len(rows) > 1:
            self.issue(rows[1]["line"], "表格重复", actual.title)
        for table in rows:
            self.table(table, model.tables[0], actual)
        if model.fields:
            # §8.3 places its file list first, §8.4 starts with the prerequisite fields.
            expected_before = model.tables[0]["line"] < model.fields[0][0]
            labels = {key for _, key in model.fields}
            for line, key in actual.fields:
                if key in labels and (rows[0]["line"] < line) != expected_before:
                    self.issue(line, "字段与表格错序", key)

    def operation(self, actual, model):
        if not actual.code:
            self.issue(actual.line, "接口标题", "用代码格式给出签名或协议入口")
        if self.kind == "api-module" and not re.fullmatch(r"\S+\s+/\S*", actual.title):
            self.issue(actual.line, "接口标题", "按实际方法与路径给出操作入口")
        positions = self.fields(actual, model) or {}
        # Each parameter/response table belongs to exactly one field of one operation.
        for sample in model.tables:
            label = next(key for n, key in reversed(model.fields) if n < sample["line"])
            if label not in positions:
                continue
            start = positions[label]
            end = min((n for n in positions.values() if n > start), default=float("inf"))
            local = [t for t in actual.tables if start < t["line"] < end]
            if local:
                for table in local:
                    self.table(table, sample, actual)
                if len(local) > 1:
                    self.issue(local[1]["line"], "接口表格重复", label)
            else:
                value = "".join(t for n, t in actual.prose if start <= n < end)
                absent = re.search(r"^(?:无|没有|不接收|不返回|无需|不需要|不含|空响应|204\b)", value)
                if label == "参数" and absent:
                    args = re.fullmatch(r"[^()]+\(([^()]*)\)[^()]*", actual.title)
                    if args and args[1].strip() not in ("", "self", "cls", "void"):
                        self.issue(start, "签名参数缺失", "声明有参数的入口不能填写无参")
                elif label == "返回" and (any(start <= n < end for n, _, _ in actual.links)
                                      or re.search(r"标量|字符串|整数|布尔|二进制|文件流", value)):
                    continue
                elif not absent:
                    self.issue(start, "缺少接口表格", f"{label} · 有内容时须逐项列出，无则说明实际语义")
        for table in actual.tables:
            if table["line"] not in self.matched_tables:
                self.issue(table["line"], "接口表格归属错误", actual.title)
                self.matched_tables.add(table["line"])

    def children(self, actual, model):
        names = [_template_name(c.title) for c in model.children]
        seen, last = set(), -1
        for child in actual.children:
            if child.title not in names:
                self.issue(child.line, "非模板章节或层级错误", child.title)
                continue
            rank = names.index(child.title)
            if rank < last or child.title in seen:
                self.issue(child.line, "章节重复或错序", child.title)
            seen.add(child.title)
            last = rank
            self.section(child, model.children[rank])
        for name, child in zip(names, model.children):
            optional = "按需" in child.title or name == "表关系" or self.kind == "visual-spec"
            if not optional and name not in seen:
                self.issue(actual.line, "缺少模板章节", name)

    def functions(self, actual, model):
        index, feature = model.children
        signature, behavior, verification = feature.children
        features = [s for s in actual.children if s.title not in ("功能索引", "共享定义")]
        indices = [s for s in actual.children if s.title == "功能索引"]
        if not features:
            self.issue(actual.line, "缺少模块功能", "§3 至少定义一项编号功能")
        if len(indices) != int(len(features) > 1) or (indices and actual.children[0] != indices[0]):
            self.issue(actual.line, "功能索引不符", "多功能时在最前保留一个两列索引，单功能省略")
        for item in indices:
            self.tables(item, index)
            if item.tables and len(item.tables[0]["rows"]) != len(features):
                self.issue(item.line, "功能索引行数不符", "每个功能一行")
        for i, item in enumerate(features, 1):
            if not re.fullmatch(rf"3\.{i} \S.*", item.title):
                self.issue(item.line, "功能编号或名称不符", f"应为 3.{i} 加功能名称")
            self.fields(item, feature)
            tail = [c.title for c in item.children[-2:]]
            endings = [c.title for c in item.children if c.title in (behavior.title, verification.title)]
            if tail != [behavior.title, verification.title] or endings != tail:
                self.issue(item.line, "功能末尾结构不符", "须依次保留直属的行为规则、验证关联")
            for child in item.children:
                if child.title == behavior.title:
                    self.fields(child, behavior)
                elif child.title == verification.title:
                    if not child.links and not any(CASE.search(t) for _, t in child.prose):
                        self.issue(child.line, "缺少验证关联", item.title)
                else:
                    self.operation(child, signature)
            if len(item.children) == 2 and not item.links:
                self.issue(item.line, "缺少接口定义", "须给出签名或链接共享入口")
        for section in actual.children:
            if section.title == "共享定义":
                for child in section.children:
                    self.operation(child, signature)

    def section(self, actual, model):
        if not actual.meaningful():
            self.issue(actual.line, "空章节", actual.title or self.kind)
        if not actual.title:
            self.fields(actual, model)
            self.children(actual, model)
            if not actual.children:
                self.issue(1, "缺少设计内容", self.kind)
            return
        key = actual.key
        is_module = self.kind == "design-module"
        if is_module and key == "3":
            self.functions(actual, model)
            return
        if self.kind == "api-module" and key == "2":
            if not actual.children:
                self.issue(actual.line, "接口列表为空", "每个操作用三级标题定义")
            for op in actual.children:
                self.operation(op, model.children[0])
            return
        if is_module and key in ("4", "表结构"):
            if key == "表结构" and not actual.children:
                self.issue(actual.line, "缺少表名", actual.title)
            if key == "4" and not (actual.children or actual.fences or actual.links):
                self.issue(actual.line, "缺少结构声明", "按结构名分组，或给出类型声明、已有定义链接")
            for child in actual.children:
                if not child.code:
                    self.issue(child.line, "结构标题不符", "须用代码格式标明名称")
                if key != "4" or not (child.fences or child.links) or child.tables:
                    self.tables(child, model.children[0])
            return
        if is_module and key == "2":
            signature = self.feature_signature
            headings = [c for c in actual.children if not c.code and re.match(r"^\d+[.、 ]", c.title)]
            if headings:
                subset = Section(actual.line, actual.title)
                subset.children = headings
                self.children(subset, model)
            for child in list(actual.sections())[1:]:
                if child.code and "(" in child.title:
                    self.operation(child, signature)
            return
        if self.kind == "design-index" and key == "3.2":
            if not any(info == "mermaid" for _, info in actual.fences):
                self.issue(actual.line, "缺少依赖图", "依赖与协作须提供 Mermaid 图")
        self.fields(actual, model)
        self.tables(actual, model, grouped=is_module and key in ("8.2", "8.4"))
        if model.children:
            self.children(actual, model)


def check_design(text, tokens, assets, kind):
    """Return line-addressed format errors, without reading any consumer files."""
    check = Design(kind)
    if tokens is None:
        return [dict(line=1, rule="设计格式未核实", detail="缺少 Markdown 解析器")]
    source = (assets / (kind + ".md")).read_text(encoding="utf-8")
    model = _tree(source, parse_markdown(source), check.issue)
    if kind == "design-module":
        check.feature_signature = next(s for s in model.children if s.key == "3").children[1].children[0]
    actual = _tree(text, tokens, check.issue)
    check.section(actual, model)
    # A table for an omitted optional subsection cannot be hidden under a different parent.
    # Project-specific tables (e.g. state transitions) remain valid supplementary content.
    shapes = {tuple(t["fields"]) for section in model.sections() for t in section.tables}
    for section in actual.sections():
        for table in section.tables:
            if table["line"] not in check.matched_tables and tuple(table["fields"]) in shapes:
                check.issue(table["line"], "模板表格位置错误", "、".join(table["fields"]))
    return check.issues
