"""Compare allocated case IDs in two explicit, same-path design snapshots."""
import re

from design_impact import definitions
from rendered_literals import node_text, rendered_text
from rendered_prose import parse_tokens


def allocation(tokens, ids, issues):
    """A retired highest ID is only recoverable if its owner preserves the high-water mark."""
    high = {"UT": 0, "IT": 0}
    for name, lines in ids.items():
        _, kind, digits = name.rsplit("-", 2)
        if len(digits) > 15:
            issues.append(dict(line=lines[0], rule="编号过长，需人工核实", detail=name))
            continue
        high[kind] = max(high[kind], int(digits))
    seen = set()
    strategy = False
    for i, token in enumerate(tokens):
        if token.type == "heading_open" and token.tag in ("h1", "h2", "h3"):
            strategy = bool(re.match(r"^8\.1(?:\s|[.、])", rendered_text(tokens[i+1])))
        if not strategy or token.type != "inline" or not token.map:
            continue
        text = "".join("\n" if n.type in ("softbreak", "hardbreak") else node_text(n) for n in token.children)
        for line_no, line in enumerate(text.split("\n"), token.map[0]+1):
            line = line.strip()
            if not line.startswith("已分配上限"):
                continue
            entries = re.findall(r"(UT|IT)\s+([0-9]{3,15})(?!\d)", line)
            if (not re.fullmatch(r"已分配上限\s*[:：]\s*(?:UT|IT)\s+[0-9]{3,15}"
                                 r"(?:\s*[,，、]\s*(?:UT|IT)\s+[0-9]{3,15})?[。.]?", line)
                    or len({k for k, _ in entries} - seen) != len(entries)):
                issues.append(dict(line=line_no, rule="已分配上限格式或重复项待核实", detail=line))
                continue
            for kind, digits in entries:
                high[kind] = max(high[kind], int(digits))
                seen.add(kind)
    return high


def compare(previous, name, tokens, ids):
    module = (previous / name).parent.name
    path = (previous / name).resolve()
    if not path.is_relative_to(previous) or not path.is_file():
        raise ValueError(f"旧版缺少同路径模块或指向范围外，须单独核对新增、改名或移动的模块：{name}")
    old = parse_tokens(path.read_text(encoding="utf-8"))
    if old is None:
        raise ValueError("无法解析旧版设计")
    before, _, issues = definitions(module, old)
    original = allocation(old, before, issues)
    for issue in issues:
        issue["rule"] = "旧版：" + issue["rule"]
    if not before and not any(original.values()):
        issues.append(dict(line=1, rule="旧版无法确定已分配的编号", detail=name))
    current = allocation(tokens, ids, issues)
    added = sorted(ids.keys() - before.keys())
    removed = sorted(before.keys() - ids.keys())
    for case in added:
        _, kind, digits = case.rsplit("-", 2)
        if len(digits) <= 15 and int(digits) <= original[kind]:
            issues.append(dict(line=ids[case][0], rule="新增用例占用旧号段", detail=case))
    for kind, end in original.items():
        if current[kind] < end:
            issues.append(dict(line=1, rule="已分配上限回退", detail=f"§8.1 保留 {kind} {end:03d}"))
    limits = {kind: f"{max(end, current[kind])+1:03d}" for kind, end in original.items()}
    return dict(added=added, retired=removed, next_number=limits if not issues else None), issues
