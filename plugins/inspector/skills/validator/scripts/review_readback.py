"""Compare freshly parsed, source-bound Markdown with a previously displayed session."""
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import re

from case_refs import CASE_LITERAL
from coverage_map import inventory, match_cases
from review_context import compact, merged_prefix, rendered
from review_snapshot import digest
from snapshot import file_sha, local, verify_receipt
from table_headers import parse_markdown, scan
from design_header import header_fields


UNKNOWN = "自测日期未知"
COMPLETION = re.compile(r"✅ 已完成 \((\d{4}-\d{2}-\d{2})\)")


def self_test_dates(root, index, history, candidate):
    """Bind each case to its own developer date, separately from the validator clock."""
    from test_origin import case_suites
    definitions, _ = inventory(root)
    declared = {key: found[1] for key, item in definitions.items()
                if (found := COMPLETION.fullmatch(item["row"].get("状态", "")))}
    selected = set(index["receipts"]) if index.get("verified") else None
    runs, evidence, completions = [], {}, defaultdict(list)
    for item in history.values():
        if (not item.get("verified") or item["role"] != "developer" or item["phase"] != "normal"
                or item["candidate"] != candidate or item["status"] != "PASS"
                or selected is not None and item["path"] not in selected):
            continue
        path = local(root, item["path"])
        run = verify_receipt(root, path, candidate=candidate)
        if file_sha(path) != item["sha256"]:
            raise ValueError("developer receipt changed during date check")
        ended = datetime.fromisoformat(run["ended_at"].replace("Z", "+00:00"))
        for case, suite in zip(run["cases"], case_suites(root, run)):
            completions[run["module"], suite, case["name"]].append(ended)
        runs.append(run)
        evidence[item["path"]] = item["sha256"]
    matches = index["matched"] if selected is not None else match_cases(root, runs, {}, definitions=definitions)
    observed = {}
    for key, names in matches.items():
        module = definitions[key]["module"]
        suite = key.rsplit("-", 2)[1]
        times = [completions[module, suite, name] or completions[module, None, name] for name in names]
        if times and all(times):
            # Several parameter instances may be split between runs. Keep the
            # timezone carried by the last actual completion, not the host date.
            prior = declared.get(key)
            if prior and all(any(t.date().isoformat() == prior for t in group) for group in times):
                observed[key] = prior
            else:
                observed[key] = max(max(group) for group in times).date().isoformat()
    return dict(declared=declared, observed=observed, receipts=evidence)


def bound_dates(root, state):
    """Recheck actual evidence; never infer a pre-review date from the edited report."""
    if not state:
        return None
    index = {}
    if state.get("handoff_sha256"):
        path = local(root, state["handoff"])
        data = path.read_bytes()
        if digest(data) != state["handoff_sha256"]:
            raise ValueError("handoff changed during date check")
        handoff = json.loads(data)
        index = dict(verified=True, matched=handoff["coverage"]["matched"], receipts=list(handoff["receipts"]))
    dates = state.get("self_test_dates")
    if dates is None:
        # Previous sessions stored the original handoff and receipt fingerprints.
        dates = self_test_dates(root, index, state.get("history", {}), state["candidate"])
        return dates["observed"]
    for name, expected in dates["receipts"].items():
        path = local(root, name)
        if file_sha(path) != expected:
            raise ValueError("developer receipt changed during date check")
        verify_receipt(root, path, candidate=state["candidate"])
    return {**dates["declared"], **dates["observed"]}


def pending_status(root, documents, state=None):
    """A whole-worktree PASS must be reflected even in modules omitted from --also."""
    dates = bound_dates(root, state)
    for name, doc in documents.items():
        if doc["kind"] != "design-module":
            continue
        text = local(root, name).read_text(encoding="utf-8")
        tokens = parse_markdown(text)
        original = (state or {}).get("documents", {}).get(name, {}).get("lines", [])
        current = None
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
                elif dates is not None and "用例编号" in cols:
                    case = CASE_LITERAL.fullmatch(row[cols.index("用例编号")].strip("` "))
                    if case:
                        key = case[1] + case[2]
                        # Older sessions retained original line digests, not
                        # explicit dates. Preserve an unchanged dated row only.
                        if key not in dates and "self_test_dates" not in state and n <= len(original):
                            if current is None:
                                from acceptance import render
                                current = capture(root, name, render(root, name))[0]["lines"]
                            if original[n-1] == current[n-1]:
                                continue
                        expected = "✅ 已完成 (" + dates.get(key, UNKNOWN) + ")"
                        if value != expected:
                            yield dict(file=name, line=n, field="自测日期", case=key, status=value, expected=expected)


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
