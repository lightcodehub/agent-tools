#!/usr/bin/env python3
"""Coordinate static review. Only reviewers supply evidence, findings and dispositions."""
import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import sys
import uuid

sys.dont_write_bytecode = True
from change_review import prepare, read, reconcile, unique
from review_snapshot import digest, git


def publish(path, body):
    """A checkpoint is either absent or complete. Never clobber an earlier run."""
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as stream:
        tmp = Path(stream.name)
        json.dump(body, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def output_path(root, name):
    path = root / name
    if (path.resolve() != path or not path.is_relative_to(root / "build")
            or path == root / "build" or path.is_symlink()):
        raise ValueError(f"expected a non-linked path under build/: {name}")
    return path


def ensure_ignored(root, paths):
    names = [str(p.relative_to(root)) for p in paths]
    # An output under version control would change the very snapshot being reviewed.
    ignored = git(root, "check-ignore", "-z", "--stdin", data=b"".join(os.fsencode(n)+b"\0" for n in names))
    if set(ignored.split(b"\0")[:-1]) != {os.fsencode(n) for n in names}:
        raise ValueError("review outputs must be untracked and ignored by Git")


def open_session(args, root):
    if args.action == "prepare":
        for option in ("base", "head", "previous", "reuse", "receipts", "result"):
            raw = getattr(args, option)
            if raw is not None and not raw.strip():
                raise ValueError("empty --" + option)
        if args.head and not args.base:
            raise ValueError("--head requires the actual --base")
        if args.reuse and not args.previous:
            raise ValueError("--reuse requires --previous")
        if not args.expect.strip():
            raise ValueError("record an independent expectation before opening the diff")
        out = Path("build/tests/runs") / uuid.uuid4().hex / "artifacts"
        path = output_path(root, out / "review.json")
        state = dict(base=args.base or "HEAD", head=args.head, index=args.index,
                     worktree=not args.index and args.head is None,
                     path=args.path, input=args.input, expect=args.expect,
                     previous=args.previous, reuse=args.reuse,
                     receipts=args.receipts or str(out / "receipts"),
                     result=args.result or str(out / "result.json"))
    else:
        path = output_path(root, args.state)
        state = read(path)
        if state.pop("checksum", None) != digest(state):
            raise ValueError("invalid checkpoint; locate the original review.json")
    receipts = output_path(root, state["receipts"])
    result = output_path(root, state["result"])
    if (result.is_relative_to(receipts) or receipts.is_relative_to(result)
            or path.is_relative_to(receipts) or result == path):
        raise ValueError("state, result and receipts must be separate")
    opts = argparse.Namespace(**state)
    opts.root = root
    for key in ("previous", "reuse"):
        if state[key]:
            setattr(opts, key, root / state[key])
    plan, contents, old, snapshot, inherited = prepare(opts)
    identity = dict(plan=plan["plan_sha256"], prior=old and old["result_sha256"])
    ensure_ignored(root, [path, result, receipts / "integration.json",
                          *(receipts / (b["id"]+".json") for b in plan["batches"])])
    if args.action == "prepare":
        if result.exists() or receipts.exists():
            raise ValueError("use fresh output paths or resume with next")
        path.parent.mkdir(parents=True)
        receipts.mkdir(parents=True)
        result.parent.mkdir(parents=True, exist_ok=True)
        state.update(identity)
        state["receipt_id"] = [receipts.stat().st_dev, receipts.stat().st_ino]
        publish(path, dict(state, checksum=digest(state)))
    elif any(state[k] != value for k, value in identity.items()):
        raise ValueError("review inputs, rules or prior result changed; prepare a fresh review")
    if state["receipt_id"] != [receipts.stat().st_dev, receipts.stat().st_ino]:
        raise ValueError("receipt directory replaced")
    if any(file.is_symlink() for file in receipts.glob("*.json")):
        raise ValueError("linked receipt")
    return path, state, receipts, result, plan, contents, old, snapshot, inherited


def decisions(body, plan):
    expected = {b["id"]: b for b in plan["batches"]}
    proposed = {}
    for bid, record in body.items():
        if bid not in expected:
            raise ValueError(f"unknown batch: {bid}")
        if isinstance(record, list):
            record = {"reviews": record}
        if set(record) - {"reviews", "findings", "followups"}:
            raise ValueError(f"{bid}: use reviews, findings and followups only")
        proposed[bid] = dict(plan_sha256=plan["plan_sha256"], batch=bid,
                             batch_sha256=expected[bid]["batch_sha256"],
                             reviews=record["reviews"], findings=record.get("findings", []),
                             followups=record.get("followups", []))
    return proposed


def page(plan, contents, ledger, start, wide=False, *, all_pending=False):
    """Return whole units. A larger batch can be read across multiple pages."""
    pending = set(ledger["missing"])
    result, used = {}, 0
    for batch in plan["batches"]:
        if batch["id"] not in pending:
            continue
        for unit in batch["units"]:
            if start and unit["id"] != start:
                continue
            start = None
            if not all_pending and used and (used + unit["bytes"] > (32000 if wide else 18000)
                                             or len(result) >= 3 and batch["id"] not in result):
                return result, unit["id"]
            result.setdefault(batch["id"], []).append(dict(
                id=unit["id"], path=unit["path"], status=unit["status"], offset=unit["offset"],
                patch=contents[unit["id"]].decode(errors="backslashreplace")))
            used += unit["bytes"]
    if start:
        raise ValueError(f"no pending unit {start}")
    return result, None


def hints(topics):
    """Expose the applicable counterexample and assertion, not the entire topic library."""
    refs = Path(__file__).resolve().parent.parent / "references/review"
    for topic in topics:
        for line in (refs / (topic + ".md")).read_text(encoding="utf-8").splitlines():
            if line.startswith(("- **反例**", "- **断言**")):
                yield line.split("**", 2)[-1].strip()


def check_artifacts(folder):
    # This directory belongs to this invocation. Fail visibly, never delete a user's files.
    extensions = {".py", ".sh", ".ps1", ".js", ".mjs", ".cjs", ".ts", ".go", ".rb", ".dart"}
    misplaced = [p.name for p in folder.iterdir() if p.is_file() and p.suffix.lower() in extensions]
    if misplaced:
        raise ValueError(f"temporary probe in artifacts: {misplaced}; move it to this run's data/ or use stdin")


def coordinate(args, root, *, payload=None, all_pending=False, verify_before_publish=None):
    writing = args.action in ("reconcile", "finalize")
    if writing and payload is None:
        payload = json.load(sys.stdin, object_pairs_hook=unique)
    path, state, folder, result, plan, contents, old, snapshot, inherited = open_session(args, root)
    inputs = plan, folder, old, snapshot, inherited
    if writing:
        if result.exists():
            raise ValueError("result already exists; use next to check a completed session")
        if not isinstance(payload, dict) or set(payload) - {"batches", "integration"}:
            raise ValueError("stdin must be an object containing batches and/or integration")
        integration = payload.get("integration")
        if args.action == "finalize":
            if not isinstance(integration, dict) or "ledger_sha256" in integration:
                raise ValueError("supply integration without ledger_sha256")
        elif integration is not None or not payload.get("batches"):
            raise ValueError("reconcile accepts non-empty batches only")
        if integration is not None:
            check_artifacts(path.parent)
            integration["independent_expectation"] = state["expect"]
        proposed = decisions(payload.get("batches", {}), plan)
        # Validate the complete submission before publishing any of it.
        ledger = reconcile(*inputs, proposed=proposed, integration=integration)
        if integration is not None and ledger["missing"]:
            raise ValueError(f"missing batches: {ledger['missing']}")
        if verify_before_publish is not None:
            verify_before_publish(ledger)
        if output_path(root, result).exists() or output_path(root, folder) != folder:
            raise ValueError("review output changed")
        if state["receipt_id"] != [folder.stat().st_dev, folder.stat().st_ino]:
            raise ValueError("receipt directory replaced")
        for bid, record in proposed.items():
            publish(folder / (bid + ".json"), record)
        if integration is not None:
            publish(folder / "integration.json", ledger["integration"])
    ledger = reconcile(*inputs)
    version = plan["version"]
    message = dict(state=str(path.relative_to(root)), base=version["base"], target=version["head"],
                   files=plan["files"], units=plan["units"], reused=len(plan.get("reuse", {}).get("units", [])),
                   batches=len(plan["batches"]), missing=len(ledger["missing"]), blocking=ledger["blocking"],
                   blocked=ledger["blocked"], questions=ledger["questions"], findings=ledger["findings"])
    if ledger["integrated"]:
        if output_path(root, result).exists():
            if read(result) != ledger:
                raise ValueError("result differs from recorded receipts")
        else:
            publish(result, ledger)
        # The complete ledger stays in result. Do not echo every old and new finding.
        message.pop("questions")
        message["findings"] = ledger["finding_ids"]
        message.update(next="done", result=str(result.relative_to(root)), result_sha256=ledger["result_sha256"],
                       coverage_complete=ledger["coverage_complete"])
        return message, int(not ledger["coverage_complete"] or ledger["blocking"] > 0)
    if result.exists():
        raise ValueError("result exists without a complete ledger")
    message.update(expect=state["expect"], risk=plan["risk"], next="finalize")
    if args.action == "prepare":
        message.update(hints=list(hints(plan["risk"]["topics"])), root=str(root), design=(root / "design-doc/index.md").is_file(),
                       artifacts=str(path.parent.relative_to(root)),
                       probe="stdin or " + str(path.parent.parent.relative_to(root) / "data/{module}/{case-id}"),
                       cleanup="remove temporary probes after use; artifacts holds evidence only")
        if "not_in_index" in version:
            message["not_in_index"] = version["not_in_index"]
    if ledger["missing"]:
        message["page"], more = page(plan, contents, ledger, getattr(args, "start", None),
                                     getattr(args, "wide", False), all_pending=all_pending)
        if more:
            message.update(next="next", from_unit=more, continue_with=["next", message["state"], "--from-unit", more])
        else:
            message.update(next="finalize with remaining batches")
    return message, 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    init = actions.add_parser("prepare")
    init.add_argument("--expect", required=True)
    init.add_argument("--wide", action="store_true", help="return up to 32000 patch bytes per page")
    init.add_argument("--base")
    candidates = init.add_mutually_exclusive_group()
    candidates.add_argument("--head")
    candidates.add_argument("--worktree", action="store_true")
    candidates.add_argument("--index", action="store_true")
    stage = init.add_mutually_exclusive_group(required=True)
    stage.add_argument("--initial", action="store_true")
    stage.add_argument("--previous")
    init.add_argument("--receipts")
    init.add_argument("--result")
    init.add_argument("--reuse")
    for name in ("--path", "--input"):
        init.add_argument(name, action="append", default=[])
    for name in ("next", "reconcile", "finalize"):
        action = actions.add_parser(name)
        action.add_argument("state")
        if name == "next":
            action.add_argument("--from-unit", dest="start")
            action.add_argument("--wide", action="store_true")
    report = actions.add_parser("report")
    report.add_argument("--proof", action="store_true", help="also return the final rendered report")
    report.add_argument("--readable", action="store_true", help="display final proof line by line")
    report.add_argument("--also", action="append", default=[], help="also render an updated design with --proof")
    for action in actions.choices.values():
        action.add_argument("--root", type=Path)
    args = parser.parse_args(argv)
    try:
        root = args.root or Path(git(Path.cwd(), "rev-parse", "--show-toplevel").decode().rstrip("\n"))
        root = root.resolve(strict=True)
        if args.action == "report":
            import document_gate
            data = document_gate.inspect_project(root, report=True)
            if (args.also or args.readable) and not args.proof:
                parser.error("--also and --readable require --proof")
            if args.proof and data["format_ok"]:
                from acceptance import render
                names = [document_gate.REPORT.as_posix(), *args.also]
                if any(name not in data["documents"] for name in names):
                    raise ValueError("--also must select a checked project-relative design")
                data["rendered"] = {name: render(root, name, data["documents"][name]["sha256"])
                                    for name in dict.fromkeys(names)}
            code = int(not data["format_ok"])
        else:
            data, code = coordinate(args, root)
        if args.action == "report" and args.readable:
            from acceptance import readable
            print("\n".join(readable(data)))
        else:
            print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        return code
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
