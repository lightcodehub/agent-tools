"""Project prior receipts into report C only. Never use them as an independent run."""
from collections import Counter
from datetime import datetime
import re
import shlex
from urllib.parse import quote

from change_review import read
from report_draft import check_cells, literal
from review_context import compact
from snapshot import file_sha, local, project, require_ignored, verify_receipt
from test_results import check, parse
from test_run import prepare, verdict


def verified(root, run_id):
    check(re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", run_id))
    path = local(root, f"build/tests/runs/{run_id}/artifacts/receipt.json")
    require_ignored(root, path)
    check(path.is_file())
    fingerprint = file_sha(path)
    rec = read(path)
    role, phase, candidate = rec["role"], rec["phase"], rec["candidate"]
    check(rec["schema"] == 1 and rec["run_id"] == run_id and role in ("developer", "validator")
          and phase in ("normal", "negative") and re.fullmatch("[0-9a-f]{64}", candidate)
          and re.fullmatch(r"\w+(?:[.-]\w+)*", rec["module"]) and type(rec["exit_code"]) is int)
    argv = rec["argv"]
    check(isinstance(argv, list) and argv and rec["command"] == shlex.join(argv)
          and all(type(n) is int and n > 0 for n in rec["counts"].values()))
    folder = path.parent
    framework, _, source = prepare(argv, folder, folder.parent/"data"/rec["module"], folder/"junit.xml")
    check(rec["framework"] == framework and rec["cases"] and local(root, rec["events"]) == source
          and rec["events"] == source.relative_to(root).as_posix())
    log = local(root, rec["log"])
    check(rec["log"] == log.relative_to(root).as_posix()
          and (log == folder/(framework + ".log") or (framework == "junit" and log == source))
          and log.is_file() and log.stat().st_size)
    if phase == "normal":
        # A prior step may have a different candidate. Do not compare it to today's tree.
        verify_receipt(root, path, role=role, candidate=candidate, require_pass=False)
    else:
        # Normal verification deliberately rejects negatives. Check their own events separately.
        for key, file in (("log", log), ("events", source)):
            require_ignored(root, file)
            check(file.is_file() and file_sha(file) == rec[key + "_sha256"])
        check(Counter(row["status"] for row in rec["cases"]) == rec["counts"]
              and verdict(rec["exit_code"], rec["cases"])[0] == rec["status"])
    env = {}
    if phase == "negative" or framework == "unittest":
        check(parse(framework, source, env) == rec["cases"])
    if framework == "unittest":
        check(env["python"] == rec["environment"]["python"]
              and re.fullmatch(r"\d+\.\d+\.\d+[\w.+-]*", env["python"]))
    start, end = (datetime.fromisoformat(rec[k].replace("Z", "+00:00")) for k in ("started_at", "ended_at"))
    check(start.tzinfo and end.tzinfo and start <= end and fingerprint == file_sha(path))
    summary = {k: rec[k] for k in ("run_id", "role", "phase", "candidate", "command", "module",
                                  "log", "counts", "status", "ended_at")}
    return dict(summary, path=path.relative_to(root).as_posix(), sha256=fingerprint,
                verified=True, python=env.get("python"))


def collect(root):
    root = project(root)
    runs = local(root, "build/tests/runs")
    records = {}
    for folder in sorted(runs.iterdir()) if runs.is_dir() else ():
        artifacts = folder/"artifacts"
        path = artifacts/"receipt.json"
        if not (folder.is_symlink() or artifacts.is_symlink() or path.is_symlink() or path.exists()):
            continue
        try:
            record = verified(root, folder.name)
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
