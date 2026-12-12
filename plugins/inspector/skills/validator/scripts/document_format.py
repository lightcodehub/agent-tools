"""Check repeatable design-template fields against each Markdown object."""
from collections import defaultdict
import re
from urllib.parse import unquote

from read_section import sections
from table_headers import split_link

CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
INLINE_LINK = re.compile(r"!?\[(?:\\.|[^\[\]]|\[[^\]]*\])*\]\((?:\\.|[^()]|\([^()]*\))*\)")
OPTION = re.compile(r"(?<![\w-])--[A-Za-z][A-Za-z0-9-]*(?![A-Za-z0-9_-])", re.ASCII)
SYMBOL = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[_.][A-Za-z][A-Za-z0-9_]*)+|(?:[./]|[A-Za-z])[-.A-Za-z0-9_/]*/[A-Za-z0-9_./-]+")
REFERENCE = re.compile(r"!?\[([^\]\n]+)\](?:\[([^\]\n]*)\])?")
SECTION = re.compile(r"§\s*\d+(?:\.\d+)*")
FIELD = re.compile(r"^\s*\*\*([^*]+?)\*\*(?:\s*[:：]\s*|\s+)(.*)$")
GENERIC = re.compile(r"^(?:3\.\d+\s+)?(?:函数[/／]方法接口|函数接口|方法接口)$")


PROJECT_PATH = re.compile(r"(?<![A-Za-z0-9/_.-])(?:[A-Za-z0-9_-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z][A-Za-z0-9]*(?![A-Za-z0-9_/.-])")


def project_file_references(visible, file, root, links):
    """Find concrete project files for classification by purpose, independent of stack."""
    project = root.parent
    findings = []
    linked = defaultdict(set)
    for n, _, href in links:
        url = split_link(href)
        if url and url.path and not (url.scheme or url.netloc):
            linked[n].add(file.parent / unquote(url.path))
    for n, line in visible.items():
        targets = linked[n]
        for path in PROJECT_PATH.findall(INLINE_LINK.sub(" ", line)):
            targets.add(project / path)
        identified = set()
        for target in targets:
            try:
                path = target.resolve()
                if path.is_relative_to(project) and not path.is_relative_to(root):
                    rel = path.relative_to(project)
                    if (rel.parts and rel.parts[0] not in ("tests", "build")
                            and path.suffix.lower() != ".md" and path.is_file()):
                        identified.add(str(rel))
            except (OSError, RuntimeError, ValueError):
                findings.append(dict(line=n, rule="项目文件用途", detail="路径无法解析，需核实 " + str(target)))
        if identified:
            findings.append(dict(line=n, rule="项目文件用途", detail="、".join(sorted(identified))))
    return findings


def field_issues(visible, start, end, expected):
    fields = []
    for n in range(start + 1, end + 1):
        match = FIELD.match(visible.get(n, ""))
        if match:
            fields.append((n, match[1], match[2]))
    selected = [name for _, name, _ in fields if name in expected]
    if selected != expected:
        return "字段及顺序应为 " + "、".join(expected)
    for index, (n, name, value) in enumerate(fields):
        if name not in expected or value.strip():
            continue
        until = fields[index + 1][0] if index + 1 < len(fields) else end + 1
        if not any(visible.get(i, "").strip() for i in range(n + 1, until)):
            return name + "缺少内容"
    return None


def test_policy_findings(heads, tables):
    """Look for independent leads. A reviewer still needs to read cited policies."""
    section = re.compile(r"^5\.2(?:[.、]\s*|\s+)")
    start = next((h["line"] for h in heads if section.match(h["title"])), 1)
    data, artifacts = [], []
    data_line = artifact_line = None
    for table in tables:
        if not any(section.match(s) for s in table["section"]):
            continue
        for n, row in table["rows"]:
            if not row or not re.search(r"数据|产物|归档|留存|保留|清理|日志", row[0]):
                continue
            if re.search(r"数据|运行", row[0]):
                data_line = data_line or n
            is_artifact = re.search(r"产物|归档|留存|保留|日志", row[0])
            if is_artifact:
                artifact_line = artifact_line or n
            # A link alone is a pointer, not the text of the policy. In a
            # combined row, do not reuse data cleanup as evidence expiry.
            body = INLINE_LINK.sub(" ", " ".join(row[1:]))
            group = artifacts if is_artifact else data
            for clause in re.split(r"[，,；;。]", body):
                if re.search(r"产物|归档|日志|快照|回执|证据|artifacts?", clause, re.I):
                    group = artifacts
                elif re.search(r"临时数据|用例数据|测试数据|\bdata\b", clause, re.I):
                    group = data
                group.append(clause)
    cleanup = r"回收|清理|移除|清除|删除|销毁|清空|释放|清扫|teardown|cleanup"
    if not re.search(cleanup + r"|(?:无|不产生|不创建)临时数据", " ".join(data), re.I):
        yield dict(line=data_line or start, rule="临时数据清理依据",
                   detail="核实总 §5.2 用例临时数据在各退出路径如何回收，另有约定时核对引用正文。")
    policy = " ".join(artifacts)
    scope = re.search(r"产物|归档|日志|快照|回执|证据|artifacts?", policy, re.I)
    limit = re.search(r"[0-9一二三四五六七八九十两]+\s*(?:分钟|小时|日|天|周|月|年|days?|hours?)"
                      r"|(?:保留|留存|保存|直)[至到].{0,32}(?:结束|完成|关闭|解决|通过|交接完毕)"
                      r"|(?:退出|结束|完成|关闭|解决|通过|交接)(?:时|后)|立即", policy, re.I)
    owner = re.search(r"由\s*\S+|负责|维护者|执行人|运行器|脚本|自动|流水线|\bCI\b", policy, re.I)
    if not (scope and limit and owner and re.search(cleanup, policy, re.I)):
        yield dict(line=artifact_line or data_line or start, rule="产物保留依据",
                   detail="核实总 §5.2 排错产物的范围、保留期限或结束条件、清理责任。若已另有约定，核对引用正文。")


def check_objects(text, visible, template, tables, heads):
    findings = []

    def flag(line, rule, detail):
        findings.append(dict(line=line, rule=rule, detail=detail))

    # Repeated, distinctive literals are recognizable without a language-specific dictionary.
    declared = {code[2] for line in visible.values() for code in CODE.finditer(line)
                if SYMBOL.fullmatch(code[2])}
    token = re.compile(r"(?<![A-Za-z0-9_./-])(?:" +
                       "|".join(map(re.escape, sorted(declared, key=len, reverse=True))) +
                       r")(?![A-Za-z0-9_/.-])") if declared else None
    reference_ids = {m[1].casefold() for line in visible.values()
                     if (m := re.match(r"^ {0,3}\[([^\]]+)\]:\s*\S", line))}
    for n, line in visible.items():
        if re.match(r"^\s*(?:<a\s|\[[^\]]+\]:)", line):
            continue
        prose = INLINE_LINK.sub(" ", line)
        prose = REFERENCE.sub(lambda m: " " if (m[2] or m[1]).casefold() in reference_ids else m[0], prose)
        prose = CODE.sub(" ", prose)
        literals = set(OPTION.findall(prose))
        if token:
            literals.update(token.findall(prose))
        for literal in sorted(literals):
            flag(n, "字面值", literal)
        for match in SECTION.finditer(prose):
            suffix = prose[match.end():].lstrip()
            prefix = prose[:match.start()].rstrip()
            if (not suffix or suffix[0] in "。，；、|）)") and not prefix.endswith(("》", "」", "”")):
                flag(n, "章节引用", match[0] + " 缺少章节标题")

    if template == "design-index.md":
        findings.extend(test_policy_findings(heads, tables))

    if template not in ("design-module.md", "api-module.md"):
        return findings
    try:
        heads = sections(text.splitlines(keepends=True))
    except ValueError as error:
        flag(1, "需解析器核实", str(error))
        return findings

    level = "3" if template == "design-module.md" else "2"
    section = next((h for h in heads if h["level"] == 2 and
                    re.match(rf"^{level}(?:[.、]\s*|\s+)", h["heading"])), None)
    if section is None:
        flag(1, "缺失章节", "第 " + level + " 节")
        return findings
    children = [h for h in heads if section["start"] < h["start"] <= section["end"]]
    direct = [h for h in children if h["level"] == 3]
    if template == "api-module.md":
        if not direct:
            flag(section["start"], "接口定义", "未定位到逐操作的接口定义")
        for op in direct:
            issue = field_issues(visible, op["start"], op["end"], ["描述", "请求参数", "返回", "错误码"])
            if issue:
                flag(op["start"], "接口字段", op["heading"] + " · " + issue)
        return findings

    indexes = [t for t in tables if section["start"] < t["line"] <= section["end"]
               and t["fields"] == ["功能", "API 定义"]]
    features = [h for h in direct if h["heading"] not in ("功能索引", "共享定义")]
    if not features:
        flag(section["start"], "功能层级", "缺少编号的功能小节")
    feature_targets = {}
    for i, feature in enumerate(features, 1):
        title, n = feature["heading"], feature["start"]
        if not re.match(rf"^3\.{i}\s+\S", title) or GENERIC.fullmatch(title):
            flag(n, "功能层级", f"第 {i} 项应为 3.{i} 加行为名称，实际为 " + title)
        for anchor in [feature["anchor"], *feature["aliases"]]:
            feature_targets[anchor] = n
        sub = [h for h in children if n < h["start"] <= feature["end"] and h["level"] == 4]
        if [h["heading"] for h in sub].count("验证关联") != 1 or sub[-1]["heading"] != "验证关联":
            flag(n, "验证关联", title + " 末尾须有一个直属验证关联子节")
    indexed = set()
    for table in indexes:
        for n, _ in table["rows"]:
            cells = table["links"][n]
            feature = cells[0] if cells else []
            href = feature[0][1] if len(feature) == 1 and feature[0][0] else ""
            target = feature_targets.get(unquote(href[1:])) if href.startswith("#") else None
            if target is None or target in indexed:
                flag(n, "功能索引", "功能名称须链接到对应的唯一功能小节")
            indexed.add(target)
            if len(cells) < 2 or not any(label and href for label, href in cells[1]):
                flag(n, "API 定义", "缺少具体定义链接")
    if len(features) > 1:
        for f in features:
            if f["start"] not in indexed:
                flag(f["start"], "功能索引", "多功能索引未覆盖 " + f["heading"])
    return findings
