"""Resolve explicitly cited design case IDs and intervals against their owning definitions."""
from collections import defaultdict
import re

from table_headers import links_in


# Match the complete module (including Unicode), independently of parameter labels.
CASE = r"(\w+(?:[-.]\w+)*?-(?:UT|IT)-)([0-9]{3,})"
CASE_ID = re.compile(r"(?<![\w.-])" + CASE + r"(?!\w)")
CASE_RANGE = re.compile(r"(?<![\w.-])" + CASE + r"\s*(?:至|到|[~～–—-]|\.\.)\s*" + CASE + r"(?!\w)")
CASE_LITERAL = re.compile(CASE + r"(?:\[[^]\n]+\]|/[^\n]+)?")


def blocks(tokens):
    """Citations may share a locator only within a paragraph or one table row."""
    row = None
    for token in tokens:
        if token.type == "tr_open":
            row = []
        elif token.type == "tr_close":
            if row:
                yield row
            row = None
        elif token.type == "inline" and token.map and token.children:
            if row is None:
                yield [token]
            else:
                row.append(token)


SHORT_RANGE = re.compile(r"(?<![\w.-])" + CASE + r"\s*(?:至|到|[~～–—-]|\.\.)\s*([0-9]{3,})(?![\w.-])")


def citations(cell, issues, line):
    """Keep range separators across code spans, ignore commands and preserve explicit link bindings."""
    pieces = []
    links = []
    size = 0
    href = None
    for node in cell.children:
        if node.type == "link_open":
            href = node.attrGet("href")
            continue
        elif node.type == "link_close":
            href = None
            continue
        elif node.type == "code_inline":
            value = node.content
            # Commas inside a parameter label are not case separators.
            plain = re.sub(r"\[[^]\n]+\]", "[_]", value)
            items = re.split(r"[、,，;；]\s*", plain)
            literal = all(CASE_LITERAL.fullmatch(item) or CASE_RANGE.fullmatch(item)
                          or SHORT_RANGE.fullmatch(item) for item in items)
            piece = f" {plain} " if literal else " ; "
        else:
            piece = (" " if node.type in ("softbreak", "hardbreak")
                     else "" if node.type == "html_inline" else node.content)
        if href:
            links.append((size, size+len(piece), href))
        pieces.append(piece)
        size += len(piece)

    def bound(pos):
        return next((href for start, end, href in links if start <= pos < end), None)

    text = "".join(pieces)
    for span in SHORT_RANGE.finditer(text):
        issues.append(dict(line=line, rule="用例区间须写完整两端编号", detail=span[0]))
    for span in CASE_RANGE.finditer(text):
        start, end = bound(span.start(1)), bound(span.start(3))
        if start != end:
            # Each endpoint can carry a more specific anchor than the group.
            for i, target in ((1, start), (3, end)):
                if target:
                    yield span[i], span[i+1], None, None, target
        yield span[1], span[2], span[3], span[4], start if start == end else None
    for match in CASE_ID.finditer(CASE_RANGE.sub(lambda span: " "*len(span[0]), text)):
        yield match[1], match[2], None, None, bound(match.start())


def references(module, tokens, local, case_source):
    """Check each ID and explicit range, allowing holes between independent definitions."""
    ids, cells, issues = local
    issues = list(issues)
    refs = defaultdict(set)
    for block in blocks(tokens):
        line = block[0].map[0]+1
        targets = {href for cell in block for label, href in links_in(cell) if label}
        for cell in block:
            if id(cell) in cells:
                continue
            for prefix, first, other, last, href in citations(cell, issues, line):
                name = prefix+first
                owner, kind = prefix.rstrip("-").rsplit("-", 1)
                refs[line].add(name)
                if other:
                    refs[line].add(other+last)
                    if other != prefix or max(len(first), len(last)) > 15 or int(first) > int(last):
                        issues.append(dict(line=line, rule="用例区间待核实", detail=f"{name} 至 {other}{last}"))
                        continue
                # Use only explicit locators. Never open a filename constructed from a prose ID.
                if owner == module and not href:
                    available, scopes = ids, None
                else:
                    sources = [source for link in sorted([href] if href else targets)
                               if (source := case_source(link)) and source[:2] == (owner, kind)]
                    if not sources:
                        rule = "跨模块用例定义待核实" if owner != module else "用例链接待核实"
                        issues.append(dict(line=line, rule=rule,
                                           detail=f"{owner}-{kind}：{name} 应定位到定义方的用例小节"))
                        continue
                    available = sources[0][2]
                    scopes = [item[3] for item in sources]
                if other:
                    # Bound work by actual definitions, even for very large or sparse ranges.
                    selected = {key for key in available if key.startswith(prefix)
                                and key[len(prefix):].isdigit() and len(key[len(prefix):]) <= 15
                                and int(first) <= int(key[len(prefix):]) <= int(last)}
                    refs[line].update(selected)
                    if (len({int(key[len(prefix):]) for key in selected}) != int(last)-int(first)+1
                            or name not in selected or prefix+last not in selected):
                        issues.append(dict(line=line, rule="用例区间缺号", detail=f"{name} 至 {prefix}{last}"))
                else:
                    selected = {name}
                for key in sorted(selected):
                    positions = available.get(key, [])
                    if len(positions) != 1 or (scopes and not any(start <= positions[0] <= end for start, end in scopes)):
                        issues.append(dict(line=line, rule="用例定义位置待核实",
                                           detail=f"{key} · 需定位唯一有效定义，实际定义行 {positions}"))
    return {n: sorted(values) for n, values in refs.items()}, issues
