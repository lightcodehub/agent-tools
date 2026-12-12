"""Compare freshly parsed, source-bound Markdown with a previously displayed session."""
from collections import defaultdict
from pathlib import Path
import re

from review_context import compact, merged_prefix, rendered
from review_snapshot import digest
from snapshot import local
from table_headers import parse_markdown, scan
from design_header import header_fields


def pending_status(root, documents):
    """A whole-worktree PASS must be reflected even in modules omitted from --also."""
    for name, doc in documents.items():
        if doc["kind"] != "design-module":
            continue
        text = local(root, name).read_text(encoding="utf-8")
        tokens = parse_markdown(text)
        for n, label, value, _ in header_fields(tokens):
            if label == "模块状态" and value != "✅ 已完成":
                yield dict(file=name, line=n, field=label, status=value)
        for table in scan(text, tokens)[1]:
            cols = table["fields"]
            if "状态" not in cols or not {"验收条件", "测试场景", "场景与输入"}.intersection(cols):
                continue
            for n, row in table["rows"]:
                if n in table["groups"]:
                    continue
                value = row[cols.index("状态")]
                if not value.startswith("✅ 已完成"):
                    yield dict(file=name, line=n, field=cols[0], status=value)


def capture(root, name, doc):
    """Fingerprint raw lines and rendered spans independently, including line endings and destinations."""
    raw = local(root, name).read_bytes()
    if digest(raw) != doc["sha256"]:
        raise ValueError(f"document changed during readback: {name}")
    lines = raw.decode("utf-8").split("\n")
    blocks = defaultdict(list)
    for row in doc["rows"]:
        start, end = row[:2]
        if not 1 <= start <= end <= len(lines):
            raise ValueError(f"invalid rendered span in {name}")
        blocks[start].append(row)
    if sum(len(row)-2 for row in doc["rows"]) != doc["blocks"]:
        raise ValueError(f"missing rendered blocks in {name}")
    hashes = [digest([line, blocks.get(n, [])]) for n, line in enumerate(lines, 1)]
    result = dict(sha256=doc["sha256"], lines=hashes)
    if re.fullmatch(r"design-doc/[^/]+/index\.md", Path(name).as_posix()):
        # The general candidate identity permits developer updates to the implementation plan.
        # An independent validator must leave the plan and the implementation date untouched.
        plan, inside = [], False
        for line in lines:
            if line.startswith("## "):
                inside = bool(re.match(r"## 9(?:[.、]|\s|$)", line))
            if inside or re.match(r"^> 实施时间[:：]", line):
                plan.append(line)
        result["plan"] = digest(plan)
    return result, lines, blocks


def display(root, name, doc, prior=None):
    """Always show new content and diagnostics. A shifted document gets full readback."""
    state, lines, blocks = capture(root, name, doc)
    before = prior.get("lines", []) if prior else []
    if prior and prior.get("plan") != state.get("plan"):
        raise ValueError(f"implementation date or §9 changed during acceptance: {name}")
    # split("\n") retains the empty sentinel after a terminating LF. Keep it in
    # the bound snapshot, but don't treat it as a shifted Markdown source row.
    had_lf = len(before) > 1 and before[-1] == digest(["", []])
    has_lf = len(lines) > 1 and lines[-1] == ""
    if had_lf:
        before = before[:-1]
    if has_lf:
        lines = lines[:-1]
    same_size = len(before) == len(lines)
    changed = {n for n in range(1, len(lines)+1) if not same_size or before[n-1] != state["lines"][n-1]}
    if prior and had_lf != has_lf:
        changed.add(len(lines))
    # A change on a continuation line must also expose the block that started above it.
    for start, end, *_ in doc["rows"]:
        if end > start and any(n in changed for n in range(start, end + 1)):
            changed.add(start)
    summary = dict(document=name, sha256=doc["sha256"], blocks=doc["blocks"], lines=len(lines),
                   shown=len(changed), final_newline=has_lf, review=doc["review"])
    if before and not same_size:
        summary.update(previous_lines=len(before), full=True)
    output = [compact(summary)]
    for n in sorted(changed):
        raw = lines[n-1]
        rows = blocks.get(n, [])
        if len(rows) == 1 and rows[0][1] == n:
            prefix = merged_prefix(raw, rows[0][2:])
            if raw.startswith("- ") and merged_prefix(raw[2:], rows[0][2:]) == "":
                prefix = "- "
            if prefix is not None:
                output.append("+" + prefix + "R" + rendered(rows[0]))
                continue
        output.append(str(n) + "\t" + compact(raw))
        output.extend("R" + rendered(row) for row in rows)
    return state, output
