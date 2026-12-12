"""Turn explicit contract cues into review questions, never into automatic findings."""
from collections import Counter, defaultdict
from pathlib import Path
import re

from change_review import method
from case_locations import NUMBER, feature_title
from review_context import compact
from snapshot import file_sha, local, require_ignored


# Match visible promises, including verification and acceptance rows. Avoid using an
# implementation language, a specific test name or a minimum number of mutations.
RULES = (
    ("拒绝时点", r"拒绝|非法输入|校验失败|空值检查|无效输入|\breject(?:ed|s)?\b", "无效输入能否在拒绝前产生副作用"),
    ("旧状态", r"保持原状|已有.{0,10}(?:保留|不变)|保留(?:原|已有)|旧(?:键|值|记录|状态)|不清空|不丢失|仍可取回",
     "从非空初态触发失败后旧值是否仍可读"),
    ("重复副作用", r"幂等|去重|仅一次|只发送一次|命中.{0,8}(?:不再|不调|不重复|复用)|重复.{0,8}(?:禁止|不再|不重复)|\bidempoten",
     "重复调用能否多执行一次"),
    ("输入区分", r"(?:不同|区分|不同的)(?:键|输入|标识|参数)|大小写|首尾空白|字符序列分别|\bcase.sensitive\b",
     "不同合法输入会否被错误合并"),
    ("作用域隔离", r"(?:实例|租户|用户|会话|进程|请求|线程).{0,8}(?:隔离|互不影响|独立)|(?:跨|不同)(?:实例|租户|用户|会话)|\bper.(?:instance|tenant|session)\b",
     "同一输入跨实例或作用域会否串用状态"),
    ("失败恢复", r"重试|回滚|补偿|部分成功|失败.{0,10}(?:恢复|再次)|\b(?:retry|rollback)\b",
     "失败会否提前提交或破坏重试"),
    ("对象身份", r"原(?:始)?(?:对象|实参|异常)|(?:同一|同一个|原样|原始|传播该|直接传播).{0,10}(?:对象|异常)|(?:异常|对象)本身|对象身份|\bobject identity\b",
     "按契约核实原参数、结果或异常能否被等值副本替换"),
    ("输入表示", r"不可哈希|子类|序列化|精度|溢出|编码转换|截断|\b(?:overflow|subclass)\b",
     "合法的替代表示会否导致不同结果"),
    ("取消与并发", r"超时|取消|并发|竞态|互斥|\b(?:timeout|cancel|concurrent)\b", "取消或竞争后会否晚写、重入或遗漏清理"),
    ("权限边界", r"鉴权|越权|授权失败|拒绝访问|权限校验|\b(?:forbidden|authorization)\b", "缺少授权时是否仍发生受限操作"),
)
RULES = [(title, re.compile(pattern, re.I), question) for title, pattern, question in RULES]
TAG = re.compile(r"^(R[0-9]+)(?=\s|[:：]|$)")


def clauses(doc, headings, owners):
    section = ""
    for start, _, *cells in doc["rows"]:
        # Omit link targets, Markdown punctuation and HTML. Retain visible code.
        text = " ".join("".join(n if isinstance(n, str) else n[1] if n[0] == "code_inline" else ""
                                for n in values) for _, *values in cells)
        heading = NUMBER.match(text)
        if heading and start in headings and cells[0][0] is None:
            section = heading[1]
        if section in ("1.1", "1.2", "1.3"):
            # Different rows may describe distinct providers or consumer obligations.
            if cells[0][0] is not None:
                yield start, text, (f"{section}@{start}",)
        elif section == "8.4":
            yield start, text, tuple("8.4/"+k for k in owners.get(start, ())) or ("8.4",)
        elif section.startswith("3."):
            yield start, text, (section,)
        elif section.split(".")[0] in ("2", "3", "7", "10") or section == "8.2":
            yield start, text, owners.get(start, ())


def plan(inventory, patches):
    if not any(method(unit["path"]) in ("source", "test", "config")
               for batch in patches.values() for unit in batch):
        return {}
    risks = {}
    headings = defaultdict(set)
    owners = defaultdict(dict)
    for group in inventory["groups"]:
        name = "design-doc/"+group["file"]
        if group["kind"] == "章节":
            headings[name].update(row[1] for row in group["rows"])
        elif group["kind"] == "用例归属":
            for _, line, *values in group["rows"]:
                fields = dict(group["shared"])
                fields.update(zip(group["columns"][2:], values))
                owners[name][line] = tuple(dict.fromkeys(
                    NUMBER.match(label)[1] for label in fields.get("reverse", ()) if feature_title(label)))
    for name, doc in sorted(inventory["rendered"].items()):
        if not re.fullmatch(r"design-doc/(?!external-service/)[^/]+/index\.md", name):
            continue
        rows = list(clauses(doc, headings[name], owners[name]))
        for title, pattern, question in RULES:
            groups = defaultdict(list)
            for n, text, scopes in rows:
                if pattern.search(text):
                    for scope in scopes or ("",):
                        groups[scope].append(n)
            if not groups:
                continue
            shared = groups.pop("", [])
            # Repeated general wording is supporting context, not another fault.
            for scope, hits in (groups or {"": []}).items():
                risks[f"R{len(risks)+1}"] = dict(module=Path(name).parent.name, topic=title,
                    scope=scope, lines=sorted(set(shared + hits)), check=question,
                    focus=hits[0] if hits else shared[0])
    return risks


def lines(risks):
    if risks:
        yield ("主动反例。逐项核实适用性。优先在一个 negative 批次分别破坏各项保护，"
               "标签以对应 R 号和空格开头。剩余项通过 risks 给出探针或例外依据。")
    for key, item in risks.items():
        refs = item["lines"]
        positions = list(dict.fromkeys([item["focus"], refs[0], refs[-1]]))
        scope = " §"+item["scope"] if item["scope"] else ""
        yield f'{key} {compact(item["module"])}:{",".join(map(str, positions))}{scope} {item["topic"]} · {item["check"]}'


def resolve(root, folder, risks, proofs, normal, rows, positive):
    """Bind explicit reviewer assignments to checked evidence. Do not infer semantic coverage."""
    by_risk = {key: [] for key in risks}
    examples, logs, faults, observations = [], {}, {}, set()
    tests = {(r["module"], c["name"]) for r in normal for c in r["cases"] if c["status"] == "PASS"}
    for proof in proofs:
        for case in proof["results"]:
            tag = TAG.match(case["label"]) if risks else None
            if not tag:
                continue
            key = tag[1]
            if key not in risks or risks[key]["module"] != proof["module"]:
                raise ValueError(f"unknown risk or wrong module: {key}")
            if positive and (proof["module"], case["test"]) not in tests:
                raise ValueError(f"{key}: negative target absent from passing independent tests")
            fault = case["path"], case["variant_sha256"]
            if fault in faults and faults[fault] != key:
                raise ValueError(f"{key}: same fault already used for {faults[fault]}")
            faults[fault] = key
            detail = case["label"][tag.end():].lstrip(" ：:").strip()
            if not detail:
                raise ValueError(f"{key}: describe the injected fault in the label")
            by_risk[key].append(dict(kind="variant", test=case["test"], log=case["log"],
                                     variant_sha256=case["variant_sha256"], path=case["path"]))
            examples.append(dict(trigger=case["label"], expected=risks[key]["check"]+"，故障应被目标断言检出",
                                 status="checked", evidence=f'{case["test"]} · {case["signal"]} · {case["log"]}'))
    if not isinstance(rows, list):
        raise ValueError("risks must be an array")
    for row in rows:
        if not isinstance(row, list) or len(row) not in (3, 4) or not all(
                isinstance(x, str) and x.strip() for x in row):
            raise ValueError("risk: [R number, probe, log file, observation] or [R number, na/blocked, reason]")
        key, kind, *_, reason = row
        if key not in risks or by_risk[key]:
            raise ValueError("unknown or already covered risk: " + key)
        item = dict(kind=kind, reason=reason)
        if kind == "probe" and len(row) == 4:
            name = row[2]
            if Path(name).name != name or not name.endswith((".log", ".txt")):
                raise ValueError(f"{key}: use a local probe log from this session")
            path = local(root, folder/name)
            require_ignored(root, path)
            if not path.is_file() or not path.read_bytes().strip():
                raise ValueError(f"{key}: empty probe log")
            item["log"] = path.relative_to(root).as_posix()
            logs[item["log"]] = file_sha(path)
            identity = logs[item["log"]], reason.strip()
            if identity in observations:
                raise ValueError(f"{key}: cite a distinct observation for each risk")
            observations.add(identity)
        elif len(row) != 3 or kind not in ("blocked", "na"):
            raise ValueError(f"{key}: choose probe, blocked or na")
        by_risk[key].append(item)
    missing = [k for k, values in by_risk.items() if not values]
    blocked = [k for k, values in by_risk.items() if values and values[0]["kind"] == "blocked"]
    if positive and (missing or blocked):
        raise ValueError(f"unresolved active checks: {missing+blocked}; cite a separate variant, probe or justified exclusion")
    for key in missing:
        by_risk[key].append(dict(kind="blocked", reason="缺少本轮反例证据"))
    kinds = Counter()
    for key, values in by_risk.items():
        item = values[0]
        kind = item["kind"]
        kinds[kind] += 1
        if kind != "variant":
            risk = risks[key]
            examples.append(dict(trigger=f'{key} {risk["module"]} {risk["topic"]}', expected=risk["check"],
                                 status={"na":"not_applicable","blocked":"blocked","probe":"checked"}[kind],
                                 evidence=(item["log"]+" · " if "log" in item else "")+item["reason"]))
    summary = dict(total=len(risks), dispositions=dict(kinds), distinct_faults=len(faults))
    return dict(summary=summary, evidence=by_risk, logs=logs, examples=examples)
