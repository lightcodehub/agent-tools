"""Reuse reviewed static evidence only after an explicit, snapshot-bound impact check."""
from collections import defaultdict
from pathlib import Path

from review_snapshot import digest, git, relative


def rule_digest():
    """Bind the installed validator, including topics, templates and executable rules."""
    root = Path(__file__).resolve().parent.parent
    files = [root / "SKILL.md"]
    for name in ("scripts", "references", "assets"):
        files.extend(p for p in (root / name).rglob("*") if p.is_file()
                     and "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"})
    return digest({p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in files})


def candidate_kind(version):
    return version["head"] if version["head"] in ("INDEX", "WORKTREE") else "tree"


def identities(snapshot, version):
    """Identify the actual side being reviewed, excluding links and submodules."""
    kind = candidate_kind(version)
    if kind == "WORKTREE":
        return snapshot.work_ids
    if kind == "INDEX":
        return snapshot.index_ids
    listing = git(snapshot.root, "ls-tree", "-r", "-z", version["head"])
    entries = {}
    for row in listing.split(b"\0")[:-1]:
        meta, name = row.split(b"\t", 1)
        if meta.startswith(b"100"):
            entries[name.decode()] = meta.decode()
    return entries


def file_patches(batches):
    """One identity for every slice of a file, independent of batch numbering."""
    paths = defaultdict(list)
    for batch in batches:
        for unit in batch["units"]:
            paths[unit["path"]].append((batch["method"], unit["status"], unit["offset"], unit["sha256"]))
    return {name: digest(rows) for name, rows in paths.items()
            if all(row[1] in ("M", "A", "?") for row in rows)}


def check_dependencies(row):
    if "dependencies" in row or "dependency_basis" in row:
        deps = row.get("dependencies")
        if (not isinstance(deps, list) or not all(isinstance(p, str) and relative(p) for p in deps)
                or not isinstance(row.get("dependency_basis"), str) or not row["dependency_basis"].strip()):
            raise ValueError("dependencies require relative paths and a dependency_basis")


def reusable_evidence(plan, receipts, result, snapshot, inherited):
    """Only checks with a reviewed dependency boundary may be offered next time."""
    if not result["coverage_complete"]:
        return {}
    out = dict(inherited)
    skip = {item["path"] for item in result["findings"]}
    records = defaultdict(list)
    for batch in plan["batches"]:
        receipt = receipts[batch["id"]]
        paths = {u["id"]: u["path"] for u in batch["units"]}
        if receipt["followups"] or receipt["findings"]:
            skip.update(paths.values())
            continue
        for row in receipt["reviews"]:
            names = {paths[uid] for uid in row["units"]}
            if "dependencies" not in row:
                skip.update(names)
                continue
            deps = row["dependencies"]
            for name in names:
                records[name].append(dict(basis=row["basis"], evidence=row["evidence"],
                                          boundary=row["dependency_basis"],
                                          inputs=sorted(names.union(deps))))
    if records:
        ids = identities(snapshot, plan["version"])
        patches = file_patches(plan["batches"])
        for name, reviews in records.items():
            deps = sorted({p for row in reviews for p in row["inputs"]})
            if name in patches and all(p in ids for p in deps):
                out[name] = dict(patch=patches[name], dependencies={p: ids[p] for p in deps},
                                 reviews=reviews, origin=plan["plan_sha256"])
    return {p: record for p, record in out.items() if p not in skip}


def select(plan, previous, impact, snapshot):
    """Return all eligible files or none. Missing evidence never implies coverage."""
    if (impact["plan_sha256"] != plan["plan_sha256"]
            or impact["previous_sha256"] != previous["result_sha256"]):
        raise ValueError("impact does not match this full plan and prior result")
    if not isinstance(impact["basis"], str) or not impact["basis"].strip():
        raise ValueError("missing impact basis")
    affected = impact["recheck"]
    if not isinstance(affected, list) or not all(isinstance(p, str) and relative(p) for p in affected):
        raise ValueError("recheck must list repository-relative files or directories")
    old, new = previous["version"], plan["version"]
    for key in ("base", "rules_sha256", "extra_sha256", "inputs"):
        if not old.get("rules_sha256") or old.get(key) != new.get(key):
            return {}, "baseline, validation rules or additional inputs changed"
    if candidate_kind(old) != candidate_kind(new):
        return {}, "candidate kind changed"
    saved = previous.get("static_evidence", {})
    if not saved:
        return {}, "no reusable evidence"
    ids = identities(snapshot, new)
    patches = file_patches(plan["batches"])
    excluded = {finding["path"] for finding in previous["findings"]}
    selected = {}
    for name, entry in saved.items():
        deps = entry["dependencies"]
        if not entry["reviews"] or name not in deps or entry["patch"] != patches.get(name):
            continue
        if any(p in excluded or p not in ids or ids[p] != value
               or any(Path(p).is_relative_to(prefix) for prefix in affected)
               for p, value in deps.items()):
            continue
        selected[name] = entry
    # Invalidate downstream entries even when an intermediate consumer's own
    # bytes did not change but its recorded evidence became stale.
    while True:
        invalid = saved.keys() - selected.keys()
        stale = [p for p, e in selected.items() if invalid.intersection(e["dependencies"])]
        if not stale:
            break
        for path in stale:
            del selected[path]
    return selected, None if selected else "all evidence requires review"


def apply(plan, contents, previous, impact, snapshot):
    selected, fallback = select(plan, previous, impact, snapshot)
    remaining, reused = [], []
    for batch in plan["batches"]:
        units = []
        for unit in batch["units"]:
            if unit["path"] in selected:
                reused.append(unit["id"])
            else:
                units.append(unit)
        if units:
            data = b"".join(contents[u["id"]] for u in units)
            remaining.append(dict(batch, units=units, bytes=len(data), batch_sha256=digest(data)))
    plan["reuse"] = dict(full_plan_sha256=plan["plan_sha256"], impact=impact, files=sorted(selected),
                         units=reused, original_batches=len(plan["batches"]), fallback=fallback)
    plan["batches"] = remaining
    plan["plan_sha256"] = digest({k: v for k, v in plan.items() if k != "plan_sha256"})
    return selected
