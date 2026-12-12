#!/usr/bin/env python3
"""Read-only overview for whole-worktree acceptance. No test, approval or disposition is inferred."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
from contract_review import make_bundle
from document_gate import sha
from handoff import run as verify_handoff
from rendered_prose import review_rendering
from snapshot import file_sha, local, project, snapshot
from table_headers import parse_markdown, scan


def handoff_info(root, selection):
    if not selection:
        return None
    if selection == "auto":
        candidates = sorted(p.relative_to(root).as_posix()
                            for p in (root/"build/tests/runs").glob("*/artifacts/handoff*.json")
                            if p.resolve() == p and p.is_file())
        if len(candidates) != 1:
            return dict(verified=False, candidates=candidates,
                        reason="select the actual handoff explicitly" if candidates else "no handoff found")
        selection = candidates[0]
    path = local(root, selection)
    fingerprint = file_sha(path)
    verified, _ = verify_handoff(argparse.Namespace(root=root, verify=selection, file=[], receipt=[],
                                                     request=None, map=None))
    record = json.loads(path.read_text(encoding="utf-8"))
    if file_sha(path) != fingerprint:
        raise ValueError("handoff changed during verification")
    info = record["coverage"]
    return dict(**verified, path=str(path.relative_to(root)), sha256=fingerprint,
                request=record["request"], requests=info["requests"], matched=info["matched"],
                receipts=list(record["receipts"]))


def pending_steps(name, table):
    """Read developer-owned §9 steps without making them writable by the reviewer."""
    cols = table["fields"]
    if {"状态", "步骤", "实施内容"} <= set(cols):
        for n, row in table["rows"]:
            if n in table["groups"]:
                continue
            value = row[cols.index("状态")]
            if not value.startswith("✅ 已完成"):
                yield dict(file=name, line=n, field="§9 实施步骤", status=value, owner="developer",
                           step=row[cols.index("步骤")], expected="由 developer 核实并完成实施步骤")


def render(root, name, expected=None):
    """Compact lossless projection of every inline node, grouped by source span and table column."""
    path = local(root, name)
    if path.suffix.lower() != ".md" or not path.is_file():
        raise ValueError(f"expected a Markdown file within the project: {name}")
    content = path.read_bytes()
    fingerprint = sha(content)
    if expected and fingerprint != expected:
        raise ValueError(f"document changed since inventory: {name}")
    text = content.decode("utf-8")
    tokens = parse_markdown(text)
    info, hints, blocks = review_rendering(text, include_nodes=True, tokens=tokens)
    if not info["parser"] or info["blocks"] != len(blocks):
        raise ValueError(f"incomplete rendering for {name}")
    # Use the same rendered tables as final readback. No second Markdown parse.
    if name.startswith("design-doc/") and name.endswith("/index.md") and name.count("/") == 2:
        gaps = [gap for table in scan(text, tokens)[1] for gap in pending_steps(name, table)]
        if gaps:
            info["pending_steps"] = gaps
    grouped = {}
    for block in blocks:
        # Only literal text is encoded as a bare string. Other types keep their explicit names.
        span = block["line"], block["end"]
        nodes = [value if kind == "text" else [kind, value] for kind, value in block["nodes"]]
        grouped.setdefault(span, []).append([block["column"], *nodes])
    return dict(sha256=fingerprint, **info, review=hints,
                rows=[[start, end, *cells] for (start, end), cells in grouped.items()])


def readable(data):
    """Display the same checks line by line without requiring a JSON postprocessor."""
    def compact(obj):
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

    def escape(text):
        # Keep control characters, literal delimiters and actual token boundaries distinct.
        return compact(text)[1:-1].replace("⟨", r"\u27e8").replace("⟩", r"\u27e9")

    def show(node):
        if isinstance(node, str):
            return escape(node)
        kind, value = node
        if kind == "code_inline":
            return "⟨=" + escape(value) + "⟩"
        return "⟨" + kind + (":" + escape(value) if value else "") + "⟩"

    yield compact({k: v for k, v in data.items() if k not in ("groups", "rendered")})
    for group in data.get("groups", ()):
        yield compact(group)
    for name, doc in data.get("rendered", {}).items():
        yield compact(dict(document=name, **{k: v for k, v in doc.items() if k != "rows"}))
        for start, end, *blocks in doc["rows"]:
            location = str(start) if start == end else f"{start}-{end}"
            cells = []
            for column, *nodes in blocks:
                prefix = f"{column}:" if column is not None else ""
                cells.append(prefix + "".join(map(show, nodes)))
            yield location + "\t" + "\t".join(cells)


def inspect(root, handoff=None, consumers=(), extra=(), decisions=None, outline=False):
    info = handoff_info(root, handoff)
    binding = (info["path"], info["sha256"]) if info and info.get("verified") else None
    data, inventory = make_bundle(root/"design-doc", consumers, decisions=decisions, handoff=binding)
    version = data.get("candidate")
    if info and info.get("verified"):
        if version and version != info["candidate"]:
            raise ValueError("candidate changed after handoff verification")
        if decisions is None:
            data["handoff"] = info
        else:
            data["handoff_verified"] = True
    elif info:
        data["handoff"] = info
    if decisions is None:
        names = {"design-doc/"+name: inventory["snapshot"]["sha256"][name] for name in inventory["documents"]}
        for name in extra:
            names.setdefault(name, None)
        if outline:
            for name in extra:
                path = local(root, name)
                if not path.is_file() or path.suffix.lower() != ".md":
                    raise ValueError(f"invalid Markdown file: {name}")
            data["readback_required"] = list(names)
        else:
            data["rendered"] = {name: render(root, name, digest) for name, digest in names.items()}
        if snapshot(root) != version:
            raise ValueError("candidate changed during inspection")
    elif snapshot(root) != version:
        raise ValueError("candidate changed during reconciliation")
    if binding and file_sha(local(root, info["path"])) != info["sha256"]:
        raise ValueError("handoff changed during review")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--handoff", help="project-relative developer handoff, or auto for a single record")
    parser.add_argument("--consumer", action="append", default=[], metavar="MODULE=PATH")
    parser.add_argument("--also", action="append", default=[], help="include related Markdown in the readback")
    parser.add_argument("--decisions", type=Path, help="fresh reconciliation of the original inventory fingerprint")
    parser.add_argument("--render-only", action="append", help="reread individual Markdown files without a new bundle")
    parser.add_argument("--outline", action="store_true", help="omit rendered blocks, use --render-only separately")
    parser.add_argument("--readable", action="store_true", help="display groups and annotated source lines directly")
    args = parser.parse_args()
    try:
        root = project(args.root)
        if args.render_only:
            if args.decisions or args.consumer or args.also or args.handoff or args.outline:
                parser.error("--render-only takes no other scope or review arguments")
            data = dict(rendered={name: render(root, name) for name in args.render_only})
        else:
            if (args.also or args.outline) and args.decisions:
                parser.error("use --also and --outline only for the initial inspection")
            decisions = None
            if args.decisions:
                decisions = json.loads(local(root, args.decisions).read_text(encoding="utf-8"))
                if not isinstance(decisions, dict):
                    raise ValueError("expected a decision object")
            data = inspect(root, args.handoff, args.consumer, args.also, decisions, args.outline)
        if args.readable:
            print("\n".join(readable(data)))
        else:
            print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        return int(bool(data.get("unaccounted")) or data.get("handoff", {}).get("verified") is False)
    except (OSError, ImportError, ValueError, KeyError, TypeError, RuntimeError, AttributeError,
            subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
