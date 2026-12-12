#!/usr/bin/env python3
"""Prepare and reconcile an independent semantic review from a design inventory.

The worklist is a set of leads, not verdicts. Only the reviewer can establish
whether the target, reachable implementation branches and test assertions agree.
Output goes to stdout. Only --cache-dir opts into writing parsed inputs.
"""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote

sys.dont_write_bytecode = True
from binding_review import binding_items
from case_locations import NUMBER, feature_title
from case_refs import CASE_LITERAL
from table_headers import cells, split_link


# Restrictive language makes it valuable to check both directions of a condition.
RESTRICTION = re.compile(r"只有|仅当|当且仅当|仅在|只在|才允许|仅允许|\bonly\b|\bif and only if\b", re.I)
TRANSITION = re.compile(r"重试|回退|回滚|降级|恢复|补偿|回写|切换|重连|\b(?:retry|rollback|fallback|recover)\b", re.I)


def row_signals(row, repeated):
    flags = []
    if row["line"] in repeated:
        flags.append("多个功能共用入口")
    # Contract rows retain their exact text and destinations. The reviewer
    # checks identity at the call site, including entries written in prose.
    if "binding" in row or any(term in row["section"] for term in ("依赖", "调用方", "契约归属")):
        flags.append("核对使用方式与目标契约")
    return flags


def snapshot_contents(docroot, inventory):
    docs = inventory["documents"]
    snapshot = inventory.get("snapshot")
    if not isinstance(snapshot, dict) or snapshot.get("version") != 2 or snapshot.get("scope") not in ("all", "files"):
        raise ValueError("unversioned or invalid inventory; regenerate with audit_design.py --view inventory")
    hashes = snapshot["sha256"]
    if not docs or not set(docs).issubset(hashes):
        raise ValueError("inventory lacks document fingerprints; regenerate it")
    if snapshot["scope"] == "all":
        current = {str(f.relative_to(docroot)) for f in docroot.rglob("*.md")}
        if current != set(docs):
            raise ValueError("design document set changed; regenerate the inventory")
    # A symlink can change the destination while the old target still has the
    # expected bytes. Re-resolve each link that contributed a target fingerprint.
    for name, doc in docs.items():
        for link in doc["locators"]:
            if "target" not in link:
                continue
            source = docroot / name
            url = split_link(link["href"])
            if url is None or link["target"] not in hashes:
                raise ValueError("missing link target fingerprint; regenerate the inventory")
            path = source.parent / unquote(url.path) if url.path else source
            if path.resolve() != (docroot / link["target"]).resolve():
                raise ValueError("link target changed: " + link["href"] + "; regenerate the inventory")

    contents = {}
    for name, expected in hashes.items():
        file = (docroot / name).resolve()
        if not file.is_relative_to(docroot):
            raise ValueError("inventory path outside design directory: " + name)
        data = file.read_bytes() if file.is_file() else None
        actual = hashlib.sha256(data).hexdigest() if data is not None else None
        if actual != expected or (name in docs and data is None):
            raise ValueError("document changed: " + name + "; regenerate the inventory")
        if name in docs:
            contents[name] = data.decode("utf-8")
    return contents


def feature_links(filename, doc):
    """Resolve local scenario and group links using the inventory's verified anchors."""
    chapter = feature = None
    owners = {}
    for heading in doc["headings"]:
        title, level = heading["title"], heading["level"]
        if level <= 2:
            number = NUMBER.match(title)
            chapter = number[1] if level == 2 and number else None
        if level <= 3:
            local = level == 3 and chapter == "3" and feature_title(title)
            feature = NUMBER.match(title)[1] if local else None
        if feature:
            # An API signature or a rule subsection belongs to its enclosing feature.
            owners[heading["line"]] = feature
    targets = {}
    for link in doc["locators"]:
        matches = link.get("headings") or []
        if link.get("target") == filename and len(matches) == 1 and matches[0][0] in owners:
            targets[link["href"]] = owners[matches[0][0]]
    return targets


def criterion_links(doc, lines, targets):
    """Preserve §10 row ownership without introducing new review items or copying prose."""
    from coverage_map import criterion_cases
    local = {m[1]+m[2] for case in doc.get("case_rows", [])
             if (m := CASE_LITERAL.fullmatch(case["case"]))}
    linked = defaultdict(list)
    for link in doc["locators"]:
        if link["href"] in targets:
            linked[link["line"]].append(targets[link["href"]])
    result = []
    for table in doc["tables"]:
        if not {"对应需求", "验收条件", "验证方法"} <= set(table["fields"]):
            continue
        col = table["fields"].index("验证方法")
        for n in table["rows"]:
            row = cells(lines[n-1])
            cited = criterion_cases(row[col], local) if col < len(row) else []
            result.append([n, list(dict.fromkeys(linked[n])), [k for k in cited if k in local]])
    return result


def worklist(docs, contents):
    result = []
    for filename, doc in docs.items():
        lines = contents[filename].splitlines()
        issues = doc["format"]
        result.append(dict(file=filename, line=1, kind="文件", template=doc["template"],
                           format=issues, cues=["核对文档结构与模板适用项"] if any(issues.values()) else []))
        for hint in doc.get("counterexamples", []):
            result.append(dict(file=filename, line=hint["lines"][0], kind="反例·"+hint["topic"],
                               text=hint["feature"], case_lines=hint["case_lines"], cues=[hint["check"]]))
        for finding in doc.get("template_issues", []):
            result.append(dict(file=filename, line=finding["line"], kind="模板·" + finding["rule"],
                               text=finding["detail"], cues=["核对强制模板要求及影响范围"]))
        for finding in doc["object_findings"]:
            result.append(dict(file=filename, line=finding["line"], kind="格式·" + finding["rule"],
                               text=finding["detail"], cues=["逐项核实成稿格式"]))
        targets = feature_links(filename, doc) if doc["template"] == "design-module.md" else {}
        for case in doc.get("case_rows", []):
            item = dict(file=filename, kind="用例归属", cues=[], **case)
            reverse = {NUMBER.match(label)[1] for label in case["reverse"] if feature_title(label)}
            linked = [targets[href] for href in case["targets"] if href in targets and targets[href] not in reverse]
            if linked:
                item["linked_features"] = list(dict.fromkeys(linked))
            result.append(item)
        heads = doc["headings"]
        repeated = {n for rows in doc["shared_entries"].values() for n, _ in rows}
        # One row can carry several targets: retain all cells and destinations.
        for row in doc["contracts"]:
            result.append(dict(file=filename, line=row["line"], kind="契约行",
                               section=row["section"], cues=row_signals(row, repeated),
                               text=" | ".join(row["fields"]), links=row["links"]))
        # Every concrete section has a review unit, even with no extracted rows or trigger words.
        for h in heads:
            if h["level"] >= 2:
                cues = []
                if doc["template"] == "design-index.md" and re.match(r"^5\.2(?:[.、]\s*|\s+)", h["title"]):
                    cues.append("分别核实用例数据清理与排错产物范围、保留期限或结束条件、清理责任，追到实际约定")
                item = dict(file=filename, line=h["line"], kind="章节", section=h["title"], cues=cues)
                if doc["template"] == "design-module.md" and h["level"] == 2 and re.match(r"^10[.、\s]", h["title"]):
                    item["criteria"] = criterion_links(doc, lines, targets)
                result.append(item)
        positions = [h["line"] for h in heads]
        for n, original in enumerate(lines, 1):
            line = doc["prose_overrides"].get(str(n), original)
            if not RESTRICTION.search(line):
                continue
            i = bisect_right(positions, n) - 1
            cues = ["核实限定条件是否与实际分支双向对应"]
            if TRANSITION.search(line):
                cues.append("追溯状态转换的触发来源及全部分类")
            result.append(dict(file=filename, line=n, kind="条件", section=heads[i]["title"] if i >= 0 else "",
                               cues=cues, text=line.strip()))
    # Group same-line findings under one decision, retaining every affected literal.
    grouped = {}
    for item in result:
        k = key(item)
        if k in grouped and item["kind"].startswith(("格式·", "模板·")):
            grouped[k]["text"] += "、" + item["text"]
        else:
            grouped[k] = item
    return list(grouped.values())


def key(entry):
    return f"{entry['file']}:{entry['line']}:{entry['kind']}"


def numbered(items):
    # The digest binds the order of each document's lists, but not JSON object
    # key order. Use canonical file order even when loading a reordered cache.
    return enumerate(sorted(items, key=lambda item: item["file"]), 1)


def compact_groups(items, bindings):
    """Factor identical fields, retaining one numbered row per full worklist ID."""
    groups = {}
    for n, item in numbered(items):
        fields = {k: v for k, v in item.items() if k not in ("file", "kind", "line")}
        if key(item) in bindings:
            fields["binding"] = {k: v for k, v in bindings[key(item)].items() if k != "id"}
        # Repeated ranges in reverse case links can dwarf the case IDs.
        group = item["file"], item["kind"], tuple(fields), tuple(fields.get("reverse", []))
        groups.setdefault(group, []).append((n, item["line"], fields))
    for (file, kind, names, _), rows in groups.items():
        first = rows[0][2]
        shared = {k: first[k] for k in names if all(fields[k] == first[k] for _, _, fields in rows)}
        columns = [k for k in names if k not in shared]
        if shared.get("cues") == []:
            del shared["cues"]
        yield dict(file=file, kind=kind, shared=shared, columns=["n", "line", *columns],
                   rows=[[n, line, *(fields[k] for k in columns)] for n, line, fields in rows])


def bundle_decisions(items, decisions):
    """Resolve only explicit, positive JSON integers against this freshly verified bundle."""
    if not isinstance(decisions, list):
        raise ValueError("decisions must be an array")
    ids = {n: key(item) for n, item in numbered(items)}
    result = []
    for record in decisions:
        if isinstance(record, list):
            if len(record) not in (3, 4):
                raise ValueError("expected [n or [n,...], status, basis, optional evidence]")
            refs, status, basis = record[:3]
            record = dict(items=refs if isinstance(refs, list) else [refs], status=status,
                          basis=basis, evidence=record[3] if len(record) == 4 else None)
        if not isinstance(record, dict) or not isinstance(record.get("items"), list) or not record["items"]:
            raise ValueError("expected a nonempty array of review items")
        resolved = []
        for ref in record["items"]:
            if isinstance(ref, str):
                resolved.append(ref)
            elif type(ref) is int and ref in ids:
                resolved.append(ids[ref])
            else:
                raise ValueError(f"invalid review item number: {ref!r}")
        result.append(dict(record, items=resolved))
    return result


def reconcile(items, decisions):
    """A group of units can share evidence only when all refer to the same assertion."""
    if not isinstance(decisions, list):
        raise ValueError("decisions must be an array")
    known = {key(item) for item in items}
    covered = set()
    totals = Counter()
    for record in decisions:
        status = record["status"]
        if status not in ("符合", "偏差", "未核实", "不适用"):
            raise ValueError("unknown status: " + status)
        if not isinstance(record.get("basis"), str) or not record["basis"].strip():
            raise ValueError("missing basis for review decision")
        if status in ("符合", "偏差"):
            locations = record.get("evidence")
            if isinstance(locations, str):
                locations = [locations]
            if not isinstance(locations, list) or not locations or any(
                    not isinstance(location, str) or not location.strip() for location in locations):
                raise ValueError("verified decisions require nonblank evidence locations (string or string array)")
        for k in record["items"]:
            if k not in known or k in covered:
                raise ValueError("unknown or repeated review item: " + k)
            covered.add(k)
            totals[status] += 1
    return dict(total=len(known), reviewed=dict(totals), unaccounted=sorted(known - covered))


def review_inputs(root, inventory):
    contents = snapshot_contents(root.resolve(), inventory)
    canonical = json.dumps(inventory, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest(), worklist(inventory["documents"], contents)


def check_record(record, digest):
    if not isinstance(record, dict) or record.get("inventory_sha256") != digest:
        raise ValueError("decisions do not match this inventory; review the current snapshot")
    return record["decisions"]


def make_bundle(root, consumers=(), *, files=(), cache_dir=None, compact=True, decisions=None, handoff=None):
    """Return the worklist or reconciliation and its single underlying design inventory."""
    from inventory_cache import checksum, inventory as load_inventory
    from snapshot import snapshot
    args = argparse.Namespace(root=root, file=files, cache_dir=cache_dir, decisions=decisions is not None)
    inventory, cache, policy = load_inventory(args, snapshot_contents)
    digest, items = review_inputs(root, inventory)
    docs = inventory["documents"]
    if any(not doc.get("rendering", {}).get("parser") for doc in docs.values()):
        raise ValueError("template and contract review requires markdown-it-py")
    project = root.resolve().parent
    bindings = {b["id"]: b for b in binding_items(docs, project, consumers)}
    candidate = snapshot(project)
    digest = checksum([digest, policy, candidate, bindings, sorted(consumers)])
    if handoff is not None:
        digest = checksum([digest, handoff])
    if decisions is not None:
        records = check_record(decisions, digest)
        if decisions.get("candidate", candidate) != candidate:
            raise ValueError("candidate changed; review the current snapshot")
        report = reconcile(items, bundle_decisions(items, records))
        return dict(inventory_sha256=digest, candidate=candidate, **report), inventory
    bundle = dict(inventory_sha256=digest, candidate=candidate, cache=cache,
                  counts=Counter(i["kind"] for i in items))
    if compact:
        bundle["groups"] = list(compact_groups(items, bindings))
    else:
        bundle["items"] = []
        for item in items:
            k = key(item)
            row = dict(id=k, **item)
            if k in bindings:
                row["binding"] = bindings[k]
            bundle["items"].append(row)
    return bundle, inventory


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True, type=Path, help="design directory used for the inventory")
    scope = ap.add_mutually_exclusive_group(required=True)
    scope.add_argument("--inventory", type=Path, help="audit_design.py --view inventory JSON")
    scope.add_argument("--all", action="store_true", help="extract all design documents locally")
    scope.add_argument("--file", action="append", help="extract a relative design path, repeatable")
    ap.add_argument("--cache-dir", type=Path, help="explicit ignored path under the project build directory")
    ap.add_argument("--view", choices=("all", "priority", "summary", "bindings", "cases", "bundle"), default="all")
    ap.add_argument("--compact", action="store_true", help="group bundle rows by file and kind, numbered from 1")
    ap.add_argument("--consumer", action="append", default=[], metavar="MODULE=PATH",
                    help="limit binding source lookup to this consumer’s actual production path; repeatable")
    ap.add_argument("--decisions", type=Path, help="reconcile JSON containing inventory_sha256 and decisions")
    args = ap.parse_args()
    if args.compact and args.view != "bundle":
        ap.error("--compact requires --view bundle")
    try:
        if args.view == "bundle":
            if args.inventory:
                raise ValueError("use --all or --file for a self-contained bundle")
            record = json.loads(args.decisions.read_text(encoding="utf-8")) if args.decisions else None
            if args.decisions and not isinstance(record, dict):
                raise ValueError("expected a decision object")
            bundle, _ = make_bundle(args.root, args.consumer, files=args.file, cache_dir=args.cache_dir,
                                    compact=args.compact, decisions=record)
            if args.decisions:
                del bundle["candidate"]  # Keep the original CLI reconciliation schema.
            print(json.dumps(bundle, ensure_ascii=False, separators=None if args.decisions else (",", ":")))
            return int(bool(bundle.get("unaccounted")))
        if args.inventory:
            if args.cache_dir:
                raise ValueError("use --cache-dir only with --all or --file")
            inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
        else:
            from inventory_cache import inventory as load_inventory
            inventory, _, _ = load_inventory(args, snapshot_contents)
        docs = inventory["documents"]
        digest, items = review_inputs(args.root, inventory)
        if args.consumer and args.view != "bindings":
            raise ValueError("--consumer applies to --view bindings or bundle")
        if args.view == "bindings":
            bindings = list(binding_items(docs, args.root.resolve().parent, args.consumer))
            if not args.decisions:
                for binding in bindings:
                    print(json.dumps(binding, ensure_ascii=False))
                return 0
        if args.view == "cases":
            if any(doc["template"] == "design-module.md" and "case_rows" not in doc for doc in docs.values()):
                raise ValueError("inventory lacks scenario rows; regenerate it with the current architect")
            if any(doc["template"] == "design-module.md" and not doc.get("rendering", {}).get("parser") for doc in docs.values()):
                raise ValueError("scenario links were not rendered; use an available renderer before reconciliation")
            case_items = [item for item in items if item["kind"] == "用例归属"]
            if not args.decisions:
                for item in case_items:
                    print(json.dumps(dict(id=key(item), **item), ensure_ascii=False))
                return 0
        if args.decisions:
            record = json.loads(args.decisions.read_text(encoding="utf-8"))
            records = check_record(record, digest)
            if args.view in ("bindings", "cases"):
                required = ({b["id"] for b in bindings} if args.view == "bindings"
                            else {key(item) for item in case_items})
                decisions = []
                for decision in records:
                    relevant = [i for i in decision["items"] if i in required]
                    if relevant:
                        decisions.append(dict(decision, items=relevant))
                items = [i for i in items if key(i) in required]
                report = reconcile(items, decisions)
            else:
                report = reconcile(items, records)
            print(json.dumps(dict(inventory_sha256=digest, **report), ensure_ascii=False))
            return int(bool(report["unaccounted"]))
        if args.view == "summary":
            report = dict(inventory_sha256=digest, documents=len(docs), items=dict(Counter(i["kind"] for i in items)),
                          priority=dict(Counter(cue for i in items for cue in i["cues"])))
            print(json.dumps(report, ensure_ascii=False))
        else:
            for item in items:
                if args.view == "all" or item["cues"]:
                    print(json.dumps(dict(id=key(item), **item), ensure_ascii=False))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, ImportError) as exc:
        ap.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
