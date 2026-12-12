"""Prepare or revalidate a portable, unprivileged pre-acceptance evidence index."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from coverage_map import coverage, inventory, stated_ids
from preflight import inspect_project
from delivery import digest
from snapshot import file_sha, local, project, require_ignored, snapshot, verify_receipt


def relative(root, path):
    return local(root, path).relative_to(root).as_posix()


def bundle(root, request, paths, mapping, files):
    if not isinstance(files, list) or not all(isinstance(p, str) and not Path(p).is_absolute()
                                               and relative(root, p) == p for p in files):
        raise ValueError("invalid handoff file list")
    if not isinstance(request, str) or Path(request).is_absolute() or any(Path(p).is_absolute() for p in paths):
        raise ValueError("handoff inputs must be project-relative")
    version = snapshot(root)
    receipts = [verify_receipt(root, p, candidate=version) for p in paths]
    if len({r["run_id"] for r in receipts}) != len(receipts):
        raise ValueError("duplicate run")
    req = local(root, request)
    if not req.is_file() or not isinstance(mapping, dict) or mapping.keys() - {"cases", "requests"}:
        raise ValueError("need request file and mapping with cases/requests")
    joined = coverage(root, receipts, req.read_text(encoding="utf-8"), mapping)
    if snapshot(root) != version:
        raise ValueError("candidate changed during handoff")
    return dict(schema=1, candidate=version, request=request, request_sha256=file_sha(req), files=files,
                receipts={p: file_sha(root/p) for p in paths}, mapping=mapping, coverage=joined)


def summarize(record):
    data = record["coverage"]
    return dict(candidate=record["candidate"], runs=len(record["receipts"]), matched_cases=len(data["matched"]),
                **{k: data[k] for k in ("missing_request_lines", "missing_criteria", "missing_cases", "manual",
                                        "unmapped_tests")})


def legacy_criteria(root, record):
    """Recreate only the older raw Markdown citation lists, never the old matching rules."""
    definitions = inventory(root)[0]
    criteria = {key: dict(row, cases=stated_ids(row["method"], definitions))
                for key, row in record["coverage"]["criteria"].items()}
    manual = [key for key, row in criteria.items() if not row["cases"]]
    return dict(record, coverage=dict(record["coverage"], criteria=criteria, manual=manual))


def run(args):
    root = project(args.root)
    if args.verify:
        if args.receipt or args.request or args.map or args.file:
            raise ValueError("verification reads a single existing record")
        path = local(root, args.verify)
        require_ignored(root, path)
        old = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(old, dict) or not old.get("receipts"):
            raise ValueError("invalid handoff")
        if old.pop("index_sha256", None) != digest(old):
            raise ValueError("handoff content changed")
        record = bundle(root, old["request"], list(old["receipts"]), old["mapping"], old["files"])
        if old != record and old != legacy_criteria(root, record):
            raise ValueError("handoff changed or stale; recover from current inputs")
        return dict(verified=True, **summarize(record)), 0
    if not args.request or not args.receipt:
        raise ValueError("provide --request and at least one developer --receipt")
    paths = [relative(root, p) for p in args.receipt]
    pre = inspect_project(root, files=args.file, receipts=paths)
    if pre["issues"]:
        return dict(issues=pre["issues"], review=pre["review"]), 1
    mapping = json.loads(local(root, args.map).read_text(encoding="utf-8")) if args.map else {}
    record = bundle(root, relative(root, args.request), paths, mapping, args.file)
    if record["candidate"] != pre["candidate"]:
        raise ValueError("candidate changed after preflight")
    record["index_sha256"] = digest(record)
    filename = "handoff.json"
    if args.map:
        filename = "handoff-" + file_sha(local(root, args.map))[:16] + ".json"
    path = local(root, paths[0]).with_name(filename)
    require_ignored(root, path)
    if path.exists():
        if json.loads(path.read_text(encoding="utf-8")) != record:
            raise ValueError("different handoff exists; retain the prior run and use a fresh receipt")
    else:
        with path.open("x", encoding="utf-8") as out:
            json.dump(record, out, ensure_ascii=False, indent=2)
            out.write("\n")
    return dict(handoff=relative(root, path), review=pre["review"], risk=pre["risk"], **summarize(record)), 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--request")
    parser.add_argument("--receipt", action="append", default=[])
    parser.add_argument("--file", action="append", default=[])
    parser.add_argument("--map", help="reviewed JSON mapping under this project")
    parser.add_argument("--verify", help="verify an existing developer handoff without writing")
    try:
        result, code = run(parser.parse_args())
    except (OSError, ValueError, RuntimeError, KeyError, IndexError, TypeError, AttributeError,
            subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
