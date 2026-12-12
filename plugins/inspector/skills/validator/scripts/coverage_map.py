"""Join explicit requirements, design rows and observed instances. References are not proof of assertions."""
from collections import defaultdict
from pathlib import Path
import re

from case_refs import CASE_ID, CASE_LITERAL, CASE_RANGE
from table_headers import scan
from snapshot import local


def stated_ids(text, ids):
    """Expand only explicit same-owner ranges, without iterating through missing numbers."""
    found = {m[0] for m in CASE_ID.finditer(text)}
    for a, start, b, end in CASE_RANGE.findall(text):
        if a == b and max(len(start), len(end)) <= 15:
            found.update(k for k in ids if k.startswith(a) and k[len(a):].isdigit()
                         and len(k[len(a):]) <= 15 and int(start) <= int(k[len(a):]) <= int(end))
    return sorted(found)


def inventory(root):
    definitions, criteria = {}, {}
    for path in sorted((root/"design-doc").glob("*/index.md")):
        doc = local(root, path)
        text = doc.read_text(encoding="utf-8")
        for table in scan(text)[1]:
            for n, values in table["rows"]:
                if n in table["groups"]:
                    continue
                row = dict(zip(table["fields"], values))
                where = doc.relative_to(root).as_posix()+":"+str(n)
                if "用例编号" in row and ("测试场景" in row or "场景与输入" in row):
                    label = CASE_LITERAL.fullmatch(row["用例编号"].strip("` "))
                    if label:
                        key = label[1]+label[2]
                        if key in definitions:
                            raise ValueError(f"duplicate case: {key}")
                        definitions[key] = dict(ref=where, module=doc.parent.name, row=row)
                if {"对应需求", "验收条件", "验证方法"} <= row.keys():
                    criteria[where] = dict(request=row["对应需求"], method=row["验证方法"])
    for entry in criteria.values():
        entry["cases"] = stated_ids(entry["method"], definitions)
    return definitions, criteria


def match_cases(root, receipts, mapping, *, definitions=None):
    """Exact IDs, unambiguous test names stated in the design, or a reviewed explicit map."""
    if definitions is None:
        definitions = inventory(root)[0]
    names = defaultdict(set)
    for receipt in receipts:
        for item in receipt["cases"]:
            names[receipt["module"]].add(item["name"])
    matches = {k: set() for k in definitions}
    hints = defaultdict(set)
    for case, info in definitions.items():
        row = info["row"]
        scenario = row.get("测试场景", row.get("场景与输入", ""))
        for hint in re.findall(r"`([^`]+)`", scenario):
            hints[info["module"], hint].add(case)
    for module, tests in names.items():
        for test in tests:
            explicit = {m[0] for m in CASE_ID.finditer(test) if m[0] in definitions}
            if explicit:
                for case in explicit:
                    if definitions[case]["module"] == module:
                        matches[case].add(test)
                continue
            base = re.split(r" (?:\(|\[)|\[|/", test, maxsplit=1)[0]
            options = set(hints.get((module, test), ()))
            for hint in (base, base.split(".")[-1]):
                if hint.startswith(("test", "Test")):
                    options.update(hints.get((module, hint), ()))
            if len(options) == 1:
                matches[options.pop()].add(test)
    for key, tests in mapping.get("cases", {}).items():
        if (key not in definitions or not isinstance(tests, list) or not tests
                or not all(isinstance(t, str) and t in names[definitions[key]["module"]] for t in tests)):
            raise ValueError(f"unknown case or instance in map: {key}")
        matches[key] = set(tests)
    return {key: sorted(values) for key, values in matches.items() if values}


def coverage(root, receipts, request, mapping):
    defs, criteria = inventory(root)
    matches = match_cases(root, receipts, mapping, definitions=defs)
    lines = {str(n): s.strip() for n, s in enumerate(request.splitlines(), 1) if s.strip()}
    if not lines or set(mapping.get("requests", {}))-lines.keys():
        raise ValueError("need a request and valid nonblank source line numbers")
    linked = {}
    for key, line in lines.items():
        refs = mapping.get("requests", {}).get(key, [where for where, c in criteria.items() if c["request"] == line])
        if not isinstance(refs, list) or not all(isinstance(ref, str) and ref in criteria for ref in refs):
            raise ValueError(f"request line {key} must refer to exact design acceptance rows")
        linked[key] = refs
    return dict(requests=linked, criteria=criteria, matched=matches,
                missing_request_lines=[k for k, refs in linked.items() if not refs],
                missing_criteria=sorted(set(criteria)-{r for refs in linked.values() for r in refs}),
                manual=[r for r,c in criteria.items() if not c["cases"]],
                missing_cases=sorted(set(defs)-set(matches)),
                unmapped_tests=sorted({t["name"] for rec in receipts for t in rec["cases"]}
                                      -{t for tests in matches.values() for t in tests}))


# These are review prompts. Absence of a lexical cue does not prove a missing test.
RISKS = (
    ("拒绝后状态", r"保持原状|旧值|保持不变|不改变|不清空|不影响|保留已有|不变更|不丢失",
     r"已有|先.*再|保留|旧值|原记录", "从非空初态触发每条拒绝或异常，再读旧值并核实禁止动作"),
    ("输入表示", r"键|哈希|序列化|编码|截断|精度", r"子类|编码|精度|溢出|截断|等值|字节",
     "从真实容器和转换反推合法输入，检查首次、已有值和原始参数"),
    ("隔离", r"共享|隔离|独立|去重", r"共用|同一|不同实例|隔离|重复", "保持其他条件相同，只改变隔离维度"),
    ("时序", r"超时|取消|并发|异步|等锁", r"等待|暂停|期间|先后|时点|完成前", "控制等待时点，复查生效边界和最终状态"),
    ("失败恢复", r"重试|回滚|补偿|恢复|部分成功", r"重试|回滚|补偿|恢复|再次", "先确认已生效动作，再验证重试与重复副作用"),
)


def leads(doc, text):
    """Join risk-bearing clauses to a feature's own cited examples, including grouped ranges."""
    if doc["template"] != "design-module.md":
        return []
    lines = text.splitlines()
    heads = doc["headings"]
    examples = {}
    for table in doc["tables"]:
        if table["fields"][:1] == ["用例编号"]:
            for n in table["rows"]:
                case = CASE_ID.search(lines[n-1])
                if case:
                    examples[case[0]] = (n, lines[n-1])
    warnings = []
    for i, head in enumerate(heads):
        if head["level"] != 3 or not re.match(r"3\.\d+\s", head["title"]):
            continue
        start = head["line"]
        end = next((h["line"] for h in heads[i+1:] if h["level"] <= 3), len(lines)+1)
        cut = next((h["line"] for h in heads[i+1:] if h["line"] < end and h["title"] == "验证关联"), end)
        ids = stated_ids("\n".join(lines[cut-1:end-1]), examples)
        for topic, signal, cue, question in RISKS:
            hits = [n for n in range(start, cut) if re.search(signal, lines[n-1])]
            if hits:
                candidates = [examples[k][0] for k in ids if k in examples and re.search(cue, examples[k][1])]
                warnings.append(dict(feature=head["title"], topic=topic, lines=hits,
                                     case_lines=candidates, check=question))
    return warnings
