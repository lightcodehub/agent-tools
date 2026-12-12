#!/usr/bin/env python3
"""Inventory a Git delta, read bounded batches and reconcile reviewer evidence.

Read-only. Recompute the plan on every invocation, including the final check.
A valid ledger accounts for units. It cannot prove a human or model read them.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from review_snapshot import Snapshot, digest, git, revision
from review_risk import assess
from review_reuse import apply, check_dependencies, reusable_evidence, rule_digest


UNIT_BYTES = 16384
BATCH_BYTES = 49152
DIFF = ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
        "--full-index", "--no-relative", "--submodule=short", "--unified=3"]


def tracked(root, revisions, paths):
    raw = git(root, *DIFF, "--raw", "-z", "--no-abbrev", "--patch",
              "--ignore-submodules=none", *revisions, "--", *paths)
    if not raw:
        return
    # With rename detection disabled the raw header has one NUL-delimited
    # path per record. A file type change has two patch sections.
    records, patch = raw.split(b"\0\0", 1)
    fields = records.split(b"\0")
    sections = re.split(rb"(?m)(?=^diff --git )", patch)
    if sections.pop(0) or len(fields) % 2:
        raise ValueError("unrecognized Git patch header")
    pos = 0
    for header, name in zip(fields[::2], fields[1::2]):
        status = header.split()[-1].decode()
        if status not in {"A", "D", "M", "T"}:
            raise ValueError(f"unresolved or unsupported change: {name!r}")
        count = 2 if status == "T" else 1
        body = b"".join(sections[pos:pos + count])
        pos += count
        if not body:
            raise ValueError(f"no patch for {name!r}")
        if len(revisions) == 1 and b"160000" in header[:14] and b"-dirty" in body:
            raise ValueError(f"review dirty submodule separately: {name!r}")
        yield name.decode(), status, body
    if pos != len(sections):
        raise ValueError("Git paths and patches do not correspond")


def local_delta(root, paths):
    index = os.environ.get("GIT_INDEX_FILE")
    if index:
        default = git(root, "rev-parse", "--git-path", "index").decode().rstrip("\n")
        if Path(index).resolve() != (root / default).resolve():
            raise ValueError("alternate GIT_INDEX_FILE: verify the intended index before reviewing")
    for entry in git(root, "ls-files", "-v", "-z", "--", *paths).split(b"\0"):
        if entry and entry[:1] != b"H":
            raise ValueError(f"unmerged or hidden index entry; inspect manually: {entry!r}")
    changed = git(root, "diff", "--no-renames", "--name-only", "-z", "--ignore-submodules=none", "--", *paths)
    others = git(root, "ls-files", "--others", "--exclude-standard", "-z", "--", *paths)
    return dict(unstaged=changed.decode().split("\0")[:-1], untracked=others.decode().split("\0")[:-1])


def changes(root, revisions, paths, delta):
    yield from tracked(root, revisions, paths)
    if len(revisions) == 1:
        # A later edit can even undo a staged change in the working copy.
        unstaged = set(delta["unstaged"])
        for path, status, body in tracked(root, ["--cached", *revisions], paths):
            if path in unstaged:
                yield path, "index-" + status, body
        for path in delta["untracked"]:
            entry = root / path
            if not entry.is_symlink() and not entry.is_file():
                raise ValueError(f"review nested repository or special file separately: {path}")
            body = git(root, *DIFF, "--no-index", "--", "/dev/null", path, no_index=True)
            if not body:
                raise ValueError(f"no untracked patch for {path}")
            yield path, "?", body


def method(path):
    p = Path(path.lower())
    if p.name == "test-report.md":
        return "report"
    if p.suffix in {".md", ".rst", ".adoc"}:
        return "document"
    if (set(p.parts) & {"tests", "test", "__tests__", "spec"}
            or re.search(r"(^test_|[._](tests?|spec)\.|Tests?\.[a-z]+$)", Path(path).name)):
        return "test"
    if p.suffix in {".yaml", ".yml", ".json", ".toml", ".ini", ".sh", ".ps1"} or p.name in {
        "dockerfile", "jenkinsfile", "makefile", ".gitmodules"
    }:
        return "config"
    return "source"


def chunks(body):
    """Preserve every patch byte. Prefer line boundaries, even for a single huge hunk."""
    start = 0
    while start < len(body):
        end = min(start + UNIT_BYTES, len(body))
        if end < len(body):
            newline = body.rfind(b"\n", start, end)
            if newline >= start:
                end = newline + 1
            else:
                while end > start and body[end] & 0xc0 == 0x80:
                    end -= 1
                if end == start:  # invalid UTF-8, still cover the original bytes
                    end = start + UNIT_BYTES
        yield start, body[start:end]
        start = end


def inventory(args, snapshot=None):
    root = args.root.resolve(strict=True)
    if git(root, "rev-parse", "--show-prefix").strip():
        raise ValueError("--root must be the repository root")
    local = args.worktree or args.index
    checkout = git(root, "rev-parse", "--revs-only", "HEAD").decode().strip() if local else None
    if local and not checkout and args.base == "HEAD":
        # No commits yet. Compute the empty tree ID without writing a Git object.
        revisions = [git(root, "hash-object", "-t", "tree", "--stdin").decode().strip()]
    else:
        revisions = [revision(root, args.base)]
    if args.head is not None:
        revisions.append(revision(root, args.head))
    paths = sorted(set(args.path))
    if any(not p or Path(p).is_absolute() or ".." in Path(p).parts for p in paths):
        raise ValueError("use literal repository-relative paths")
    version = dict(base=revisions[0], head=revisions[-1] if args.head else "WORKTREE",
                   paths=paths, scope="focused" if paths else "full")
    delta = {}
    if local:
        version["checkout"] = checkout or "UNBORN"
        delta = local_delta(root, [])
        if args.index:
            # checkout-index can export empty placeholders that a commit would omit.
            flags = ["diff", "--cached", "--raw", "-z", "--no-renames", "--no-abbrev"]
            if (git(root, *flags, "--ita-visible-in-index", revisions[0], "--") !=
                    git(root, *flags, "--ita-invisible-in-index", revisions[0], "--")):
                raise ValueError("intent-to-add placeholders: verify the staged snapshot separately; do not export placeholders")
            revisions.insert(0, "--cached")
            version["head"] = "INDEX"
            version["not_in_index"] = delta
    batches, contents = [], {}
    version["rules_sha256"] = rule_digest()
    (snapshot or Snapshot(root)).bind(version, args.input, delta)
    if args.worktree and paths:
        delta = local_delta(root, paths)
    files = list(changes(root, revisions, paths, delta))
    if args.index and not files:
        raise ValueError("no staged delta against this base; check HEAD and the intended candidate")
    names = {f[0] for f in files}
    for selector in paths:
        if not any(Path(name).is_relative_to(selector) for name in names):
            raise ValueError(f"no changed file under {selector!r}; verify scope and baseline")
    for path, status, body in sorted(files, key=lambda f: (method(f[0]), f[0])):
        kind = method(path)
        for offset, part in chunks(body):
            if (not batches or batches[-1]["method"] != kind or len(batches[-1]["units"]) >= 12
                    or batches[-1]["bytes"] + len(part) > BATCH_BYTES):
                batches.append(dict(id=f"b{len(batches)+1:04d}", method=kind, bytes=0, units=[]))
            batch = batches[-1]
            uid = f"u{len(contents)+1:05d}"
            unit = dict(id=uid, path=path, status=status, offset=offset, bytes=len(part), sha256=digest(part))
            batch["units"].append(unit)
            batch["bytes"] += len(part)
            contents[uid] = part
    risk = assess(batches, contents)
    if (risk["level"] == "small" and len(batches) > 1 and len(contents) <= 12
            and sum(b["bytes"] for b in batches) <= BATCH_BYTES):
        batches = [dict(id="b0001", method="mixed", bytes=sum(b["bytes"] for b in batches),
                        units=[u for b in batches for u in b["units"]])]
    plan = dict(version=version, files=len(names), units=len(contents), batches=batches, risk=risk)
    plan["plan_sha256"] = digest(plan)
    for batch in batches:
        batch["batch_sha256"] = digest(b"".join(contents[u["id"]] for u in batch["units"]))
    return plan, contents


def show_lines(plan, contents, batch):
    """Keep hunk position across unit and batch boundaries, including a split long line."""
    print(json.dumps(dict(plan_sha256=plan["plan_sha256"], batch=batch["id"],
                          batch_sha256=batch["batch_sha256"], method=batch["method"])))
    wanted = {u["id"] for u in batch["units"]}
    paths = {u["path"] for u in batch["units"]}
    for group in plan["batches"]:
        for unit in group["units"]:
            if unit["path"] not in paths:
                continue
            uid = unit["id"]
            if not unit["offset"]:
                old = new = prefix = None
            if uid in wanted:
                print(uid, unit["status"], json.dumps(unit["path"], ensure_ascii=False), "base | candidate")
            for line in contents[uid].splitlines(keepends=True):
                if prefix is None:
                    prefix = line[:1]
                    hunk = re.match(rb"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
                    if hunk:
                        old, new = map(int, hunk.groups())
                    elif line.startswith(b"diff --git "):
                        old = new = None
                left = old is not None and prefix in (b"-", b" ")
                right = new is not None and prefix in (b"+", b" ")
                if uid in wanted:
                    text = line.removesuffix(b"\n").decode("utf-8", errors="backslashreplace")
                    print(f"{old if left else '':>6} | {new if right else '':>6}", json.dumps(text, ensure_ascii=False))
                if line.endswith(b"\n"):
                    if left:
                        old += 1
                    if right:
                        new += 1
                    prefix = None
        if group is batch:
            break


def unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate JSON key: " + k)
        result[k] = v
    return result


def read(path):
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError(f"expected JSON object: {path}")
    return data


def require_text(item, *keys):
    for key in keys:
        if not isinstance(item[key], str) or not item[key].strip():
            raise ValueError("missing text: " + key)


def findings(record, prefix, snapshot, version, allowed=None):
    if not isinstance(record["findings"], list):
        raise ValueError("findings must be an array")
    for n, item in enumerate(record["findings"], 1):
        require_text(item, "path", "trigger", "impact", "evidence")
        if allowed is not None and item["path"] not in allowed:
            raise ValueError(f"{prefix}: location outside batch; use followups")
        if type(item["blocking"]) is not bool or item["severity"] not in ("高", "中", "低"):
            raise ValueError(f"{prefix}: invalid blocking or severity")
        snapshot.locate(item, version)
        yield dict(item, id=f"{prefix}.{n}")


def check_batch(batch, record, result, snapshot):
    bid = batch["id"]
    if (record["plan_sha256"] != result["plan_sha256"] or record["batch"] != bid
            or record["batch_sha256"] != batch["batch_sha256"]):
        raise ValueError(f"{bid}: wrong snapshot or batch")
    pending = {u["id"] for u in batch["units"]}
    for review in record["reviews"]:
        require_text(review, "basis", "evidence")
        check_dependencies(review)
        ids = review["units"]
        if not isinstance(ids, list) or not ids or review["status"] not in ("checked", "blocked"):
            raise ValueError(f"{bid}: invalid review")
        for uid in ids:
            if uid not in pending:
                raise ValueError(f"{bid}: duplicate or unknown unit {uid}")
            pending.remove(uid)
            if review["status"] == "blocked":
                result["blocked"].append(uid)
    if pending:
        raise ValueError(f"{bid}: missing units {sorted(pending)}")
    result["findings"].extend(findings(record, bid, snapshot, result["version"], {u["path"] for u in batch["units"]}))
    if not isinstance(record["followups"], list):
        raise ValueError("followups must be an array")
    for i, question in enumerate(record["followups"], 1):
        if not isinstance(question, str) or not question.strip():
            raise ValueError(f"{bid}: empty followup")
        result["questions"][f"{bid}.q{i}"] = question


def verify_prior(old, current):
    # A checksum catches partial copies and edited summaries, not a trusted signature.
    body = {k: v for k, v in old.items() if k != "result_sha256"}
    if old.get("result_sha256") != digest(body):
        raise ValueError("incomplete or changed prior result; obtain the original final record")
    prior = old["version"]
    if (prior["project"] != current["project"] or prior["paths"] != current["paths"]
            or prior["scope"] != current["scope"]):
        raise ValueError("different project or scope; reconcile prior findings explicitly")
    if (not old["integrated"] or not old["coverage_complete"] or old["missing"] or old["blocked"]
            or old["integration"]["ledger_sha256"] != old["ledger_sha256"]
            or old["questions"].keys() != old["integration"]["resolutions"].keys()):
        raise ValueError("prior review incomplete; verify all unresolved issues manually")
    items = {f["id"]: f for f in old["findings"]}
    if (len(items) != len(old["findings"]) or list(items) != old["finding_ids"]
            or sum(f["blocking"] for f in items.values()) != old["blocking"]):
        raise ValueError("prior finding set or blocking count is inconsistent")
    integrated = [dict(f, id=f"integration.{n}") for n, f in enumerate(old["integration"]["findings"], 1)]
    if integrated != [f for f in items.values() if f["id"].startswith("integration.")]:
        raise ValueError("prior integration findings are inconsistent")


def check_examples(item, by_id, result):
    examples = item.get("counterexamples")
    if not isinstance(examples, list) or not examples:
        raise ValueError("integration requires counterexamples with expectations and evidence")
    for n, example in enumerate(examples, 1):
        require_text(example, "trigger", "expected", "evidence")
        status = example["status"]
        if status == "blocked":
            result["blocked"].append(f"counterexample.{n}")
        elif status == "confirmed":
            if example["finding"] not in by_id:
                raise ValueError("confirmed counterexample needs a current finding")
        elif status not in ("checked", "question", "not_applicable"):
            raise ValueError("invalid counterexample status")


def reconcile(plan, directory, old, snapshot, inherited, *, proposed=None, integration=None):
    expected = {b["id"]: b for b in plan["batches"]}
    if not directory.is_dir():
        raise ValueError("missing receipt directory")
    result = dict(version=plan["version"], plan_sha256=plan["plan_sha256"], files=plan["files"],
                  units=plan["units"], batches=len(expected), blocked=[], findings=[], questions={})
    result["risk"] = plan["risk"]
    result["reviewed_units_required"] = sum(len(b["units"]) for b in expected.values())
    if "reuse" in plan:
        result["reuse"] = plan["reuse"]
    if old is not None:
        result["previous_version"] = old["version"]
        for f in old["findings"]:
            key = "prior." + f["id"]
            if key in result["questions"]:
                raise ValueError("duplicate prior finding")
            result["questions"][key] = f
        result["previous_sha256"] = old["result_sha256"]
    receipts = {}
    for file in sorted(directory.glob("*.json")):
        if file.name == "integration.json":
            continue
        if file.stem not in expected:
            raise ValueError(f"unexpected receipt: {file.name}")
        receipts[file.stem] = read(file)
    for bid, record in (proposed or {}).items():
        if bid in receipts or bid not in expected:
            raise ValueError(f"duplicate or unexpected receipt: {bid}")
        receipts[bid] = record
    for bid in sorted(receipts):
        check_batch(expected[bid], receipts[bid], result, snapshot)
    result["missing"] = sorted(expected.keys() - receipts.keys())
    result["next_batch"] = result["missing"][0] if result["missing"] else None
    result["integrated"] = False
    if not result["missing"]:
        result["ledger_sha256"] = digest([result["plan_sha256"], receipts, result.get("previous_sha256")])
        final = directory / "integration.json"
        if integration is not None or final.exists():
            if integration is not None and final.exists():
                raise ValueError("integration already recorded")
            item = read(final) if integration is None else dict(integration, ledger_sha256=result["ledger_sha256"])
            if item["ledger_sha256"] != result["ledger_sha256"]:
                raise ValueError("stale integration; recheck receipts and snapshot")
            require_text(item, "basis", "evidence")
            if plan["version"]["head"] == "INDEX":
                require_text(item, "candidate_evidence")
                if item["candidate_status"] not in ("tested", "static", "blocked"):
                    raise ValueError("candidate_status must be tested, static or blocked")
                if item["candidate_status"] == "blocked":
                    result["blocked"].append("candidate")
            resolutions = item["resolutions"]
            if not isinstance(resolutions, dict) or resolutions.keys() != result["questions"].keys():
                raise ValueError("integration must resolve each followup and prior finding exactly once")
            result["findings"].extend(findings(item, "integration", snapshot, result["version"]))
            by_id = {f["id"]: f for f in result["findings"]}
            check_examples(item, by_id, result)
            for key, resolution in resolutions.items():
                require_text(resolution, "evidence")
                status = resolution["status"]
                if status == "confirmed":
                    current = by_id.get(resolution["finding"])
                    if current is None:
                        raise ValueError(f"{key}: missing current finding")
                    if (key.startswith("prior.") and result["questions"][key]["blocking"]
                            and not current["blocking"]):
                        require_text(resolution, "downgrade_reason")
                elif status == "blocked":
                    result["blocked"].append(key)
                elif status not in ("dismissed", "fixed"):
                    raise ValueError(f"{key}: invalid disposition")
            result["integration"] = item
            result["integrated"] = True
    result["blocking"] = sum(f["blocking"] for f in result["findings"])
    result["coverage_complete"] = result["integrated"] and not result["blocked"]
    result["finding_ids"] = [f["id"] for f in result["findings"]]
    result["static_evidence"] = reusable_evidence(plan, receipts, result, snapshot, inherited)
    snapshot.verify_index(plan["version"])
    result["result_sha256"] = digest(result)
    return result


def prepare(args):
    snapshot = Snapshot(args.root)
    plan, contents = inventory(args, snapshot)
    old = read(args.previous) if args.previous else None
    if old is not None:
        verify_prior(old, plan["version"])
    inherited = apply(plan, contents, old, read(args.reuse), snapshot) if args.reuse else {}
    return plan, contents, old, snapshot, inherited


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--base", required=True, help="actual comparison commit")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--head", help="candidate commit or tree")
    target.add_argument("--worktree", action="store_true", help="include non-ignored untracked files")
    target.add_argument("--index", action="store_true", help="review only the staged snapshot; list worktree differences")
    parser.add_argument("--path", action="append", default=[], help="focused review only; repeatable")
    view = parser.add_mutually_exclusive_group()
    view.add_argument("--summary", action="store_true", help="compact scope, risk and remaining batch IDs")
    view.add_argument("--batch", help="read all patches for one batch")
    parser.add_argument("--lines", action="store_true", help="print batch with base and candidate line numbers")
    view.add_argument("--receipts", type=Path, help="check a directory of batch and integration JSON")
    parser.add_argument("--input", action="append", default=[], help="additional local input file, relative to root")
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument("--initial", action="store_true", help="first review only")
    stage.add_argument("--previous", type=Path, help="original complete reconciliation JSON for re-review")
    parser.add_argument("--reuse", type=Path, help="explicit impact JSON bound to --previous and the full plan")
    args = parser.parse_args()
    if args.reuse and not args.previous:
        parser.error("--reuse requires --previous FILE")
    if not args.reuse and bool(args.receipts) != bool(args.previous or args.initial):
        parser.error("--receipts requires an explicit --initial or --previous FILE, and vice versa")
    if args.lines and not args.batch:
        parser.error("--lines requires --batch")
    try:
        plan, contents, old, snapshot, inherited = prepare(args)
        output, code = plan, 0
        if args.summary:
            output = {k: v for k, v in plan.items() if k not in ("batches", "reuse")}
            output["batches"] = [b["id"] for b in plan["batches"]]
            output["reused_units"] = len(plan.get("reuse", {}).get("units", []))
            output["reuse_fallback"] = plan.get("reuse", {}).get("fallback")
        elif args.batch is not None:
            batch = next((b for b in plan["batches"] if b["id"] == args.batch), None)
            if not batch:
                raise ValueError("unknown batch: " + args.batch)
            if args.lines:
                show_lines(plan, contents, batch)
                return 0
            output = dict(plan_sha256=plan["plan_sha256"], version=plan["version"], **batch)
            for unit in batch["units"]:
                unit["patch"] = contents[unit["id"]].decode("utf-8", errors="backslashreplace")
        elif args.receipts:
            output = reconcile(plan, args.receipts, old, snapshot, inherited)
            code = int(not output["coverage_complete"] or output["blocking"] > 0)
        print(json.dumps(output, ensure_ascii=False))
        return code
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
