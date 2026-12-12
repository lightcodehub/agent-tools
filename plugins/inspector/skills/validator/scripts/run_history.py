"""Verify prior receipts for history and developer dates, never as an independent run."""
import re
from urllib.parse import quote

from change_review import read
from report_draft import check_cells, literal
from review_context import compact
from snapshot import file_sha, local, project, snapshot, verify_run
from test_origin import case_suites
from test_results import check


def verified(root, run_id, *, current=None):
    check(re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", run_id))
    path = local(root, f"build/tests/runs/{run_id}/artifacts/receipt.json")
    check(path.is_file())
    fingerprint = file_sha(path)
    rec = read(path)
    role, phase, candidate = rec["role"], rec["phase"], rec["candidate"]
    check(role in ("developer", "validator") and phase in ("normal", "negative")
          and re.fullmatch("[0-9a-f]{64}", candidate) and rec["cases"])
    # Preserve prior versions. Only current normal runs can be compared to
    # the source files in this checkout, including ownership of their tests.
    check(verify_run(root, path, role=role, phase=phase, candidate=candidate, require_pass=False) == rec)
    check(local(root, rec["log"]).stat().st_size)
    if current == candidate and phase == "normal":
        case_suites(root, rec)
    check(fingerprint == file_sha(path))
    summary = {k: rec[k] for k in ("run_id", "role", "phase", "candidate", "command", "module",
                                  "log", "counts", "status", "ended_at")}
    return dict(summary, path=path.relative_to(root).as_posix(), sha256=fingerprint,
                verified=True, python=rec["environment"].get("python"))


def collect(root, *, candidate=None):
    root = project(root)
    if candidate is None:
        candidate = snapshot(root)
    runs = local(root, "build/tests/runs")
    records = {}
    for folder in sorted(runs.iterdir()) if runs.is_dir() else ():
        artifacts = folder/"artifacts"
        path = artifacts/"receipt.json"
        if not (folder.is_symlink() or artifacts.is_symlink() or path.is_symlink() or path.exists()):
            continue
        try:
            record = verified(root, folder.name, current=candidate)
        except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError, RuntimeError):
            record = dict(verified=False, run_id=folder.name)
        records[str(len(records)+1)] = record
    return records


def counts(rec):
    prefix = "" if set(rec["counts"]) == {rec["status"]} else rec["status"] + " "
    return prefix + " ".join(f"{key}={n}" for key, n in sorted(rec["counts"].items()))


def lines(records):
    if records:
        yield "历史 H 仅用于 C 表。有效项已核对日志与事件，负向失败须另核实原因。"
    commands = {}
    for key, rec in records.items():
        if not rec["verified"]:
            yield f'H{key} {compact(rec["run_id"])} 未核实，不能用短号'
            continue
        version = " py" + rec["python"] if rec["python"] else ""
        origin = commands.setdefault(rec["command"], key)
        command = compact(rec["command"]) if origin == key else f"命令同 H{origin}"
        yield (f'H{key} {rec["run_id"]} {rec["role"]}/{rec["phase"]} {rec["module"]} '
               f'{rec["candidate"][:12]} {rec["ended_at"]}{version} {counts(rec)} {command}')


def expand(root, records, rows):
    """Materialize only reviewed, explicitly selected history rows from this session."""
    check(isinstance(rows, list), "expected history rows")
    output, seen = [], set()
    for row in rows:
        if isinstance(row, list) and len(row) == 5:
            check_cells(row, (5,))
            output.append(row)
            continue
        check(isinstance(row, list) and len(row) == 3 and type(row[0]) is int,
              "history requires [H number, stage, expectation and limits] or five cells")
        number, label, note = row
        check_cells(row[1:], (2,))
        rec = records.get(str(number))
        check(rec and rec["verified"] and number not in seen, f"unknown, invalid or repeated history H{number}")
        seen.add(number)
        check(verified(root, rec["run_id"]) == rec, f"history H{number} changed")
        python = "Python " + literal(rec["python"]) + "，" if rec["python"] else ""
        output.append([label, literal(rec["module"]) + "，" + literal(rec["candidate"][:12]),
                       literal(rec["command"]) + "，" + note,
                       python + counts(rec) + f' [日志](../{quote(rec["log"])})',
                       f'历史 {rec["role"]}/{rec["phase"]}，不计入本轮'])
    return output
