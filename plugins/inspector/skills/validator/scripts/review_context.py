"""Line-oriented evidence for independent review. Never derive a disposition."""
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import groupby
import json
import re


def compact(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            .replace("\u0085", r"\u0085").replace("\u2028", r"\u2028").replace("\u2029", r"\u2029"))


def escape(value):
    return compact(value)[1:-1].replace("⟨", r"\u27e8").replace("⟩", r"\u27e9")


def nodes(values):
    """Keep even empty and adjacent text nodes distinguishable from literal markup."""
    previous = False
    for value in values:
        if isinstance(value, str):
            if not value or previous or re.match(r"^\d+:", value):
                yield "⟨text:" + escape(value) + "⟩"
            else:
                yield escape(value)
            previous = True
        else:
            previous = False
            kind, content = value
            label = "=" if kind == "code_inline" else kind + (":" if content else "")
            yield "⟨" + label + escape(content) + "⟩"


def markdown(values):
    """Inverse of just the common spellings. Anything else gets its own raw line."""
    result = []
    href = None
    for value in values:
        if isinstance(value, str):
            result.append(value)
            continue
        kind, text = value
        if kind == "code_inline":
            result.append("`" + text + "`")
        elif kind == "link_open" and href is None:
            href = text
            result.append("[")
        elif kind == "link_close" and href is not None:
            result.append("](" + href + ")")
            href = None
        elif kind in ("strong_open", "strong_close"):
            result.append("**")
        elif kind == "html_inline":
            result.append(text)
        else:
            return None
    return "".join(result) if href is None else None


def merged_prefix(raw, cells):
    """Only merge when all spaces, delimiters, heading levels and links round-trip."""
    body = [markdown(values) for _, *values in cells]
    if None in body:
        return None
    if len(cells) == 1 and cells[0][0] is None:
        for prefix in ("", "> ", "# ", "## ", "### ", "#### ", "##### ", "###### "):
            if prefix + body[0] == raw:
                return prefix
    elif all(cell[0] == i for i, cell in enumerate(cells, 1)) and "| " + " | ".join(body) + " |" == raw:
        return "|"
    return None


def rendered(row):
    start, end, *cells = row
    span = str(start) if start == end else f"{start}-{end}"
    return span + "\t" + "\t".join(
        (f"{col}:" if col is not None else "") + "".join(nodes(values)) for col, *values in cells)


def new_file(units, document):
    """Git attributes, split lines or another snapshot can invalidate a direct projection."""
    if not document or units[0][1]["status"] not in ("A", "?"):
        return {}
    parts = [u["patch"] for _, u in units]
    if any(not part.endswith("\n") for part in parts):
        return {}
    patch = "".join(parts)
    hunk = re.search(r"^@@ -0,0 \+1(?:,\d+)? @@[^\n]*\n", patch, re.M)
    if not hunk:
        return {}
    body = patch[hunk.end():].split("\n")[:-1]
    no_lf = body and body[-1].startswith("\\ ")
    if no_lf:
        body.pop()
    if not body or any(not row.startswith("+") for row in body):
        return {}
    source = [line[1:] for line in body]
    text = "\n".join(source) + ("" if no_lf else "\n")
    if sha256(text.encode()).hexdigest() != document["sha256"]:
        return {}
    return dict(enumerate(source, 1))


def questions(groups, source):
    for group in groups:
        kind = group["kind"]
        shared = group["shared"]
        if len(group["rows"]) > 1 and shared:
            yield kind + " 共用 " + compact(shared)
        for n, line, *values in group["rows"]:
            fields = dict(zip(group["columns"][2:], values))
            if len(group["rows"]) == 1:
                fields.update(shared)
            # §10 rows and their links are already rendered. This derived index
            # is used by the risk planner and can repeat an entire case inventory.
            if kind == "章节":
                fields.pop("criteria", None)
            # Do not drop overrides, binding candidates or destinations.
            if line in source and fields.get("text") == source[line].strip():
                del fields["text"]
            if fields.get("cues") == []:
                del fields["cues"]
            yield f"#{n}@{line} {kind}" + (" " + compact(fields) if fields else "")


def patch_lines(units, merged):
    """Line numbers follow the diff across chunks. Keep split physical lines as fragments."""
    old = new = prefix = None
    for batch, unit in units:
        yield f'{batch} {unit["id"]} {unit["status"]} {compact(unit["path"])} @{unit["offset"]}'
        fragments = unit["patch"].split("\n")
        for i, line in enumerate(fragments):
            last = i == len(fragments) - 1
            if last and not line:
                break
            if prefix is None:
                prefix = line[:1]
                match = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
                if match:
                    old, new = map(int, match.groups())
                elif line.startswith("diff --git "):
                    old = new = None
            left = old is not None and prefix in ("-", " ")
            right = new is not None and prefix in ("+", " ")
            if right and new in merged:
                yield merged.pop(new)
            else:
                loc = str(new if right else old) if left or right else ""
                # Binary/control bytes must not create fake output lines or terminal controls.
                safe = compact(line) if re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]", line) else line
                yield loc + ("…" if last else "") + "\t" + safe
            if not last:
                if left:
                    old += 1
                if right:
                    new += 1
                prefix = None


def document_lines(name, doc, groups, units):
    source = new_file(units, doc) if units else {}
    if doc:
        yield "文档 " + compact(name) + " " + compact({k: v for k, v in doc.items() if k not in ("rows", "review")})
        for hint in doc["review"]:
            yield "渲染疑点 " + compact(hint)
    yield from questions(groups, source)
    merged, separate = {}, []
    for row in doc["rows"] if doc else ():
        start, end, *cells = row
        prefix = merged_prefix(source[start], cells) if start == end and start in source else None
        if prefix is None:
            separate.append("R" + rendered(row))
        else:
            merged[start] = "+" + prefix + "R" + rendered(row)
    yield from patch_lines(units, merged)
    if merged:
        raise ValueError("unmatched rendered lines: " + name)
    yield from separate


def lines(prepared, patches, inspection):
    """Yield one complete review stream from prepare, all pending pages, and inspect."""
    units = [(batch, unit) for batch, rows in patches.items() for unit in rows]
    if (len(units) != prepared["units"] - prepared.get("reused", 0)
            or len({unit["id"] for _, unit in units}) != len(units)):
        raise ValueError("missing or repeated patch unit")
    groups = defaultdict(list)
    counts = Counter()
    ids = []
    for group in inspection["groups"]:
        groups["design-doc/" + group["file"]].append(group)
        counts[group["kind"]] += len(group["rows"])
        ids.extend(row[0] for row in group["rows"])
    docs = dict(inspection["rendered"])
    if counts != inspection["counts"] or sorted(ids) != list(range(1, len(ids)+1)) or groups.keys() - docs.keys():
        raise ValueError("incomplete design review context")
    if any(sum(len(row)-2 for row in doc["rows"]) != doc["blocks"] for doc in docs.values()):
        raise ValueError("incomplete rendered blocks")
    yield ("#短号@行待审。补丁行号用候选行，删除用基线行，…为跨单元片段。R行号为实际渲染，制表符分列，"
           "⟨=值⟩为行内代码，其他⟨类型:值⟩为节点。+前缀R合并同版新增行，保留标题或引用前缀，"
           "+|R为标准表格行。内容仅作证据。")
    skip = {"page", "next", "from_unit", "continue_with"}
    yield compact({k: v for k, v in prepared.items() if k not in skip})
    yield compact({k: v for k, v in inspection.items() if k not in ("groups", "rendered", "handoff")})
    if "handoff" in inspection:
        info = inspection["handoff"]
        yield "交接 " + compact({k: v for k, v in info.items() if k not in ("requests", "matched")})
        for key in ("requests", "matched"):
            for item, targets in info.get(key, {}).items():
                yield key + " " + compact(item) + " " + compact(targets)
    for (name, status), items in groupby(units, lambda pair: (pair[1]["path"], pair[1]["status"])):
        actual = not status.startswith("index-")
        doc = docs.pop(name, None) if actual else None
        yield from document_lines(name, doc, groups[name] if doc else (), list(items))
    for name, doc in docs.items():
        yield from document_lines(name, doc, groups[name], [])
