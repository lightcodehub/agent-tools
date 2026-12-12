#!/usr/bin/env python3
"""Coordinate a first, whole-worktree acceptance without granting authority or inferring verdicts."""
import argparse
from collections import defaultdict
from datetime import datetime
from itertools import chain
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from urllib.parse import quote

sys.dont_write_bytecode = True
import acceptance
import active_checks
import review
import review_context
import review_readback
import run_history
from change_review import read, unique
from review_snapshot import digest
from snapshot import file_sha, git, local, project, require_ignored, snapshot, verify_receipt


def chunks(lines, limit=14000):
    """Bound the displayed context, not the review scope. Retain even a single long source line."""
    remaining = []
    size = 0
    for line in lines:
        for start in range(0, max(len(line), 1), limit-16):
            piece = ("…续行 " if start else "") + line[start:start+limit-16]
            if remaining and (size + len(piece)+1 > limit or
                              (size > limit*.8 and re.match(r"文档 |b\d+ u\d+ ", piece))):
                yield "\n".join(remaining)
                remaining, size = [], 0
            remaining.append(piece)
            size += len(piece)+1
    if remaining:
        yield "\n".join(remaining)


def folder_for(root, session):
    if not re.fullmatch(r"[0-9a-f]{32}", session):
        raise ValueError("use the 32-character session returned by start")
    folder = local(root, f"build/tests/runs/{session}/artifacts")
    require_ignored(root, folder/"verification.json")
    return folder


def versioned(body):
    return dict(body, checksum=digest(body))


def checkout(root):
    return dict(head=git(root, "rev-parse", "--verify", "HEAD").decode().strip(),
                index=digest(git(root, "ls-files", "--stage", "-z")))


def git_inputs(root):
    """Summarize the actual index. The review still includes unstaged and untracked inputs."""
    def paths(*args):
        names = [os.fsdecode(name) for name in git(root, *args).split(b"\0") if name]
        return dict(count=len(names), first=names[:8]) if names else dict(count=0)

    return dict(staged=paths("diff", "--cached", "--no-ext-diff", "--name-only", "-z", "HEAD", "--"),
                tracked_build=paths("ls-files", "-z", "--", "build/"),
                previous_report=(root/"tests/test-report.md").is_file())


ONCE = ("本轮已完成对账。保留原位的回执、草稿及提交记录。仅修正表述时将草稿复制到 "
        "tests/test-report.md 后局部修改并运行 check，不要重写评审 JSON 或重复 finish。"
        "结论或依据改变时保留原记录，另起复验。")


def load(root, session):
    folder = folder_for(root, session)
    state = read(local(root, folder/"verification.json"))
    if state.pop("checksum", None) != digest(state):
        raise ValueError("invalid session checksum")
    if state["candidate"] != snapshot(root) or file_sha(local(root, folder/"review.json")) != state["checkpoint"]:
        raise ValueError("acceptance candidate changed; restart review")
    if "checkout" in state and state["checkout"] != checkout(root):
        raise ValueError("HEAD or index changed; restart review")
    return folder, state


def show(root, folder, state, number):
    pages = state["pages"]
    if not 1 <= number <= len(pages):
        raise ValueError("unknown page")
    page = read(local(folder, f"context-{number}.json"))["body"]
    if digest(page) != pages[number-1]:
        raise ValueError("context changed; restart review")
    session = folder.parent.name
    print(f"session={session} page={number}/{len(pages)}")
    print(page)
    marker = folder/f"read-{number}.json"
    require_ignored(root, marker)
    if not marker.exists():
        review.publish(marker, dict(digest=pages[number-1]))
    print(f"next: verify.py read {session} {number+1}" if number < len(pages)
          else "End of review input. Inspect all pages, then run independent checks.")


def start(root, args):
    # Independent expectation must be registered before any design or handoff is read.
    before = snapshot(root)
    original = checkout(root)
    started = datetime.now().astimezone().isoformat(timespec="microseconds")
    initial = argparse.Namespace(action="prepare", base=None, head=None, index=False, path=[], input=[],
                                 previous=None, reuse=None, receipts=None, result=None, expect=args.expect)
    prepared, _ = review.coordinate(initial, root, all_pending=True)
    patches = prepared.pop("page", {})
    work = folder_for(root, Path(prepared["artifacts"]).parent.name)
    prepared["git"] = dict(**git_inputs(root), ignored_artifacts=True)
    handoff = args.handoff
    if handoff == "auto":
        inputs = [p for p in (root/"build/tests/runs").glob("*/artifacts/handoff*.json")
                  if p.resolve() == p and p.is_file()]
        if len(inputs) > 1:
            raise ValueError("multiple handoffs; select the reviewed path with --handoff")
        handoff = str(inputs[0].relative_to(root)) if inputs else None
    also = set(args.also)
    for units in patches.values():
        for item in units:
            path = item["path"]
            if path.lower().endswith(".md") and not path.startswith("design-doc/") and (root/path).is_file():
                also.add(path)
    inventory = acceptance.inspect(root, handoff, args.consumer, sorted(also))
    index = inventory.get("handoff", {})
    if not handoff:
        prepared["handoff"] = "缺开发交接，独立核对需求、快照及自测证据"
    history = run_history.collect(root, candidate=before)
    self_test_dates = review_readback.self_test_dates(root, index, history, before,
                                                     as_of=datetime.fromisoformat(started))
    risks = active_checks.plan(inventory, patches)
    documents = {name: review_readback.capture(root, name, doc)[0]
                 for name, doc in inventory["rendered"].items()}
    pending = [gap for doc in inventory["rendered"].values() for gap in doc.get("pending_steps", ())]
    pages = []
    warnings = (f"§9 未完成，交 developer 核实 {gap['file']}:{gap['line']} {gap['status']}" for gap in pending)
    context = chain(review_context.lines(prepared, patches, inventory), warnings, run_history.lines(history),
                    active_checks.lines(risks))
    for i, body in enumerate(chunks(context), 1):
        out = work/f"context-{i}.json"
        require_ignored(root, out)
        review.publish(out, dict(body=body))
        pages.append(digest(body))
    state = dict(candidate=inventory["candidate"], inventory_sha256=inventory["inventory_sha256"], started=started,
                 handoff_sha256=index.get("sha256") if index.get("verified") else None,
                 documents=documents, history=history, self_test_dates=self_test_dates, pending_steps=pending,
                 risks=risks, checkout=original, single_submission=True,
                 checkpoint=file_sha(work/"review.json"), handoff=handoff, consumers=args.consumer,
                 prior_runs=sorted(p.name for p in work.parent.parent.iterdir()),
                 pages=pages, batches={bid:[u["id"] for u in units] for bid,units in patches.items()})
    if before != state["candidate"] or snapshot(root) != state["candidate"] or original != checkout(root):
        raise ValueError("inputs changed during inspection")
    review.publish(work/"verification.json", versioned(state))
    show(root, work, state, 1)
    return 0


def handoff_matches(root, state):
    """Read the exact case index reviewed at start, also used by negative --session."""
    if not state.get("handoff_sha256"):
        return {}
    raw = local(root, state["handoff"]).read_bytes()
    if digest(raw) != state["handoff_sha256"]:
        raise ValueError("handoff changed since start")
    return json.loads(raw, object_pairs_hook=unique)["coverage"]["matched"]


def negative_targets(root, session, module):
    """Use the reviewed handoff only as a name index, never as test evidence."""
    from coverage_map import inventory
    folder, state = load(root, session)
    if (folder/"closed.json").exists() or not state.get("handoff_sha256"):
        raise ValueError("--session requires an open review with a verified handoff")
    matches = handoff_matches(root, state)
    definitions, _ = inventory(root)
    if file_sha(local(root, state["handoff"])) != state["handoff_sha256"] or snapshot(root) != state["candidate"]:
        raise ValueError("candidate or handoff changed during target selection")
    return {case: tests for case, tests in matches.items() if definitions[case]["module"] == module}


def changes(record, state):
    """Only expand explicit review evidence; let the existing ledger check every batch."""
    owners = {uid:bid for bid, units in state["batches"].items() for uid in units}
    batches = defaultdict(list)
    for row in record["units"]:
        if not isinstance(row, list) or len(row) not in (3, 4):
            raise ValueError("unit: [id or ids,basis,evidence,optional status]")
        ids, basis, evidence = row[:3]
        grouped = defaultdict(list)
        for uid in ids if isinstance(ids, list) else [ids]:
            if uid not in owners:
                raise ValueError(f"unknown change unit: {uid}")
            grouped[owners[uid]].append(uid)
        if not grouped:
            raise ValueError("empty change unit list")
        for bid, units in grouped.items():
            batches[bid].append(dict(units=units, basis=basis, evidence=evidence,
                                     status=row[3] if len(row) == 4 else "checked"))
    examples = []
    for item in record["counterexamples"]:
        if isinstance(item, list) and len(item) in (4, 5):
            item = dict(zip(("trigger", "expected", "status", "evidence", "finding"), item))
        if not isinstance(item, dict):
            raise ValueError("counterexample: [trigger,expected,status,evidence,optional finding]")
        examples.append(item)
    findings = []
    for finding in record["findings"]:
        if isinstance(finding, list) and len(finding) == 8:
            finding = dict(zip(("path","line","severity","blocking","trigger","impact","evidence","handling"), finding))
        if not isinstance(finding, dict) or not isinstance(finding.get("handling"), str) or not finding["handling"].strip():
            raise ValueError("findings require a treatment and owner")
        findings.append(finding)
    return dict(batches=batches, integration=dict(basis=record["basis"], evidence=record["evidence"],
                findings=findings, counterexamples=examples, resolutions={}))


def report_facts(body, design, ledger, negatives, session, active=None):
    """Derive only mechanical report fields. The independent reviewer supplies all decisions."""
    from report_draft import literal
    facts = dict(body)
    fields = dict(facts.get("fields", {}))
    if any(k in fields for k in ("审查完成情况", "基线")) or "issues" in facts:
        raise ValueError("baseline, review summary and issues are derived from the ledger")
    fields["基线"] = ledger["version"]["base"]
    fields["审查完成情况"] = (f"首验。{ledger['files']} 个文件，{ledger['batches']} 批，"
        f"{ledger['reviewed_units_required']} 个变更单元，受阻 {len(ledger['blocked'])}。"
        f"设计清单 {design['total']} 项，未对账 {len(design['unaccounted'])}。"
        f"阻断 {ledger['blocking']} 项。见 `build/tests/runs/{session}/artifacts/result.json`，"
        f"指纹 {literal(ledger['result_sha256'])}。")
    if active and active["summary"]["total"]:
        counts = active["summary"]["dispositions"]
        fields["审查完成情况"] += (f"主动核查 {active['summary']['total']} 项，"
            f"受控故障检出覆盖 {counts.get('variant', 0)} 项，"
            f"独立探针 {counts.get('probe', 0)} 项，不适用 {counts.get('na', 0)} 项，"
            f"受阻 {counts.get('blocked', 0)} 项。")
    if fields.get("技术验收") == "PASS" and (not ledger["coverage_complete"] or ledger["blocking"]
            or design["reviewed"].get("未核实") or not fields.get("独立反例与风险")
            or any(item["status"] == "question" for item in ledger["integration"]["counterexamples"])):
        raise ValueError("cannot claim PASS with unresolved checks or missing risk assessment")
    facts["fields"] = fields
    facts["issues"] = []
    for item in ledger["findings"]:
        href = "../" + quote(item["path"], safe="/") + (f"#L{item['line']}" if item["line"] else "")
        facts["issues"].append([f"[{item['id']}]({href})", item["severity"], literal(item["trigger"]),
                             literal(item["impact"])+"，依据 "+literal(item["evidence"]),
                             "是" if item["blocking"] else "否", literal(item["handling"])])
    if negatives:
        history = list(facts.get("history", []))
        for rec in negatives:
            for case in rec["results"]:
                command = literal(shlex.join(case["argv"]))
                if case["test"] not in case["argv"]:
                    command += "，目标 "+literal(case["test"])
                history.append(["本轮负向", literal(case["path"])+" · "+literal(case["label"]),
                                command,
                                literal(case["exception"])+" · "+literal(case["signal"])+"，原版对照通过",
                                "隔离变体，见 "+literal(case["log"])])
        facts["history"] = history
    return facts


def reviewed_mapping(root, state, normal, integration, requested, positive):
    """Allow filling gaps, never a silent replacement of an already reviewed test."""
    from coverage_map import inventory
    from report_draft import read_mapping
    known = handoff_matches(root, state)
    extra = read_mapping(root, requested, state["candidate"]).get("cases", {})
    for case, names in extra.items():
        if case not in known:
            continue
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
            raise ValueError(f"invalid test list for {case}")
        proposed, previous = set(names), set(known[case])
        if proposed - previous or (positive and previous - proposed):
            raise ValueError(f"--map conflicts with reviewed handoff for {case}: "
                             f"{known[case]!r} -> {names!r}. Reconcile the changed mapping before a new review.")
    if known and not positive:
        # Negative verdicts can use incomplete runs. Keep only the actually
        # observed subset of the reviewed bindings, even without an explicit map.
        definitions, _ = inventory(root)
        seen = defaultdict(set)
        for run in normal:
            tag = "IT" if run["run_id"] in integration else "UT"
            seen[run["module"], tag].update(c["name"] for c in run["cases"])
        known = {case: found for case, names in known.items()
                 if (found := sorted(seen[definitions[case]["module"], case.rsplit("-", 2)[1]].intersection(names)))}
    return {"cases": {**known, **extra}}


def verified_checks(root, folder, state, proofs, normal, integration, record, positive, *, mapping=None, matches=None):
    """Require the same test origin, including for supplemental, unnumbered negatives."""
    import negative
    from coverage_map import match_cases
    risks = state.get("risks", {})
    active = active_checks.resolve(root, folder, risks, proofs, normal, record.get("risks", []), positive)
    targets = negative.check_targets(root, proofs, normal, integration=integration) if positive else {}
    if mapping is not None:
        matches = match_cases(root, normal, mapping)
    if positive:
        for key, items in active["evidence"].items():
            if not risks[key].get("scope", "").startswith("8.4"):
                continue
            for item in items:
                if item["kind"] == "variant" and not (integration or set()).intersection(targets[item["log"]]):
                    raise ValueError(f"{key}: §8.4 must match a passing integration test from --it")
        active_checks.verify_targets(risks, active, targets, integration or set(), matches)
    return active, matches


def finish(root, args, record):
    import negative
    from report_draft import draft, has_pending
    from report_format import FINDING_CONFLICT, check_report
    from table_headers import parse_markdown
    folder, state = load(root, args.session)
    seal = local(root, folder/"closed.json")
    require_ignored(root, seal)
    if seal.exists() or (folder/"submission.json").exists():
        raise ValueError(ONCE)
    if not isinstance(record, dict) or record.keys()-{"risks"} != {
            "units", "findings", "basis", "evidence", "counterexamples", "decisions", "report"}:
        raise ValueError("provide units, findings, basis, evidence, counterexamples, decisions and report")
    if not all(isinstance(record[k], list) for k in ("units", "findings", "counterexamples", "decisions")):
        raise ValueError("units, findings, counterexamples and decisions must be arrays")
    if not isinstance(record["report"], dict):
        raise ValueError("report must be an object")
    for i in range(1, len(state["pages"])+1):
        paragraph = read(local(root, folder/f"context-{i}.json"))["body"]
        if digest(paragraph) != state["pages"][i-1]:
            raise ValueError("context changed")
        marker = local(root, folder/f"read-{i}.json")
        if not marker.is_file() or read(marker) != {"digest": state["pages"][i-1]}:
            raise ValueError(f"read page {i} before finalizing")
    design_input = dict(inventory_sha256=state["inventory_sha256"], candidate=state["candidate"],
                        decisions=record["decisions"])
    design = acceptance.inspect(root, state["handoff"], state["consumers"], decisions=design_input)
    if design.get("unaccounted"):
        raise ValueError("missing design decisions: " + str(design["unaccounted"][:10]))
    receipts = [*args.ut, *args.it, *args.negative]
    positive = record["report"].get("fields", {}).get("技术验收") == "PASS"
    if positive and state.get("pending_steps"):
        gap = state["pending_steps"][0]
        raise ValueError(f"§9 未完成，无法核准 PASS。请 developer 核实 {gap['file']}:{gap['line']} "
                         f"步骤 {gap['step']}（{gap['status']}）")
    if positive and set(record["report"].get("complete", [])) != ({"UT", "IT"} if args.it else {"UT"}):
        raise ValueError("full PASS requires explicit complete test inventory")
    if positive and not args.negative and not (args.no_negative or "").strip():
        raise ValueError("supply the checked negative receipts or explain why none apply with --no-negative")
    for name in receipts:
        path = local(root, name)
        if path.parent.parent.name in state["prior_runs"] or (
                datetime.fromisoformat(read(path)["started_at"]) < datetime.fromisoformat(state["started"])):
            raise ValueError(f"expected a new validator execution after start: {name}")
    normal = [verify_receipt(root, name, role="validator", candidate=state["candidate"], require_pass=positive)
              for name in args.ut + args.it]
    proofs = [negative.verify_negative(root, name, state["candidate"]) for name in args.negative]
    if len({p["run_id"] for p in proofs}) != len(proofs):
        raise ValueError("duplicate negative run")
    integration = {rec["run_id"] for rec in normal[len(args.ut):]}
    # Resolve the reviewed associations once. The fault check and the report must
    # refer to the same instances, even when --map lives outside the Git snapshot.
    mapping = reviewed_mapping(root, state, normal, integration, args.mapping, positive)
    active, matches = verified_checks(root, folder, state, proofs, normal, integration, record, positive,
                                      mapping=mapping)
    plan = changes(record, state)
    plan["integration"]["counterexamples"].extend(active["examples"])
    path = folder/"report-draft.md"
    decisions = folder/"design-decisions.json"
    result = folder/"design-result.json"
    submission = folder/"submission.json"
    for output in (path, decisions, result, submission):
        require_ignored(root, output)
        if output.exists():
            raise ValueError(f"existing output: {output.name}")
    report = {}

    reviewed = dict(record["report"])
    if "history" in reviewed:
        reviewed["history"] = run_history.expand(root, state.get("history", {}), reviewed["history"])

    def prepare_report(ledger):
        facts = report_facts(reviewed, design, ledger, proofs, args.session, active)
        body = draft(root, args.ut, args.it, no_it=args.no_it,
                     facts=facts, require_pass=positive, resolved_matches=matches)
        issues = check_report(body, parse_markdown(body), Path(__file__).resolve().parent.parent/"assets")
        conflict = next((item for item in issues if item["rule"] == FINDING_CONFLICT), None)
        if conflict:
            raise ValueError(conflict["detail"])
        pending = [i for i, line in enumerate(body.splitlines(), 1) if has_pending(line)]
        if positive and (issues or pending):
            raise ValueError(f"complete the report before PASS: pending lines {pending}; issues {issues[:6]}")
        report.update(text=body, issues=issues, pending=pending)
        if snapshot(root) != state["candidate"]:
            raise ValueError("candidate changed while generating report")
        if any(file_sha(local(root, name)) != expected for name, expected in active["logs"].items()):
            raise ValueError("probe log changed during review")

    action = argparse.Namespace(action="finalize", state=str(folder/"review.json"))
    change, code = review.coordinate(action, root, payload=plan, verify_before_publish=prepare_report)
    review.publish(decisions, design_input)
    review.publish(result, design)
    with path.open("x", encoding="utf-8", newline="") as stream:
        stream.write(report["text"])
    draft_name = path.relative_to(root).as_posix()
    bound = [str(p.relative_to(root)) for p in (decisions, result, folder/"result.json", path,
                                               folder/"verification.json")]
    bound.extend(str(local(root, p).relative_to(root)) for p in receipts)
    bound.extend(str((folder/"receipts"/f"{name}.json").relative_to(root))
                 for name in (*state["batches"], "integration"))
    preview = None
    if args.preview:
        rendered = acceptance.render(root, draft_name, digest(report["text"].encode()))
        preview, lines = review_readback.display(root, draft_name, rendered)
        preview["key"] = digest([args.session, lines])[:16]
    hashes = {p:file_sha(local(root, p)) for p in bound}
    hashes.update(active["logs"])
    review.publish(submission, versioned(dict(input=record, normal=args.ut+args.it, negative=args.negative,
                 integration=sorted(integration), matches=matches,
                 active=active, preview=preview, no_negative=args.no_negative, hashes=hashes)))
    review.publish(seal, dict(session=args.session, submission_sha256=file_sha(submission)))
    output = dict(changes=change, design=design, active=active["summary"],
                  negative_checks=sum(len(r["results"]) for r in proofs),
                  draft=draft_name, pending_lines=report["pending"],
                  issues=report["issues"], next="对账已固定。核准草稿，获准后写报告和状态，再运行 check。"
                  "文字勘误只改正式副本，禁止重写 JSON、移动证据或再次 finish。")
    print(review_context.compact(output))
    if preview:
        print("\n".join(lines))
        print(f"仅在正式副本修订文字，保留原始证据。写回后运行 verify.py check {args.session} --since {preview['key']}")
    return int(bool(code or report["pending"] or report["issues"] or not positive))


def check(root, args):
    """Check the report that was actually saved, including the sources of the decision."""
    import negative
    import document_gate
    import report_consistency
    folder, state = load(root, args.session)
    submission = local(root, folder/"submission.json")
    if state.get("single_submission"):
        seal = read(local(root, folder/"closed.json"))
        if seal != dict(session=args.session, submission_sha256=file_sha(submission)):
            raise ValueError("review submission changed")
    sub = read(submission)
    if sub.pop("checksum", None) != digest(sub):
        raise ValueError("review submission changed")
    if args.since is not None and (not sub.get("preview") or args.since != sub["preview"]["key"]):
        raise ValueError("expected the key at the end of this session's --preview, or omit --since for full output")
    for key, expected in sub["hashes"].items():
        path = local(root, key)
        require_ignored(root, path)
        if file_sha(path) != expected:
            raise ValueError("review evidence changed: " + key)
    proofs = [negative.verify_negative(root, receipt, state["candidate"]) for receipt in sub["negative"]]
    run_history.expand(root, state.get("history", {}), sub["input"]["report"].get("history", []))
    data = document_gate.inspect_project(root, report=True)
    verdict = (data.get("recorded_verdict") or {}).get("value")
    report = document_gate.REPORT.as_posix()
    output = []
    documents_checked = data["format_ok"]
    if documents_checked:
        draft = local(root, folder/"report-draft.md")
        raw = draft.read_bytes()
        if digest(raw) != sub["hashes"].get(draft.relative_to(root).as_posix()):
            raise ValueError("draft is not bound to this submission")
        saved = local(root, report).read_bytes()
        if digest(saved) != data["documents"][report]["sha256"]:
            raise ValueError("report changed during verification")
        text = saved.decode("utf-8")
        if verdict != sub["input"]["report"]["fields"]["技术验收"]:
            raise ValueError("report verdict differs from submitted decision")
        if state["candidate"] not in text or read(folder/"result.json")["result_sha256"] not in text:
            raise ValueError("report lacks the verified candidate or result fingerprint")
        normal = []
        for name in sub["normal"]:
            rec = verify_receipt(root, name, role="validator", candidate=state["candidate"],
                                 require_pass=verdict == "PASS")
            normal.append(rec)
            if rec["run_id"] not in text:
                raise ValueError("missing independent run ID: " + rec["run_id"])
        if "risks" in state:
            integration = set(sub["integration"]) if "integration" in sub else None
            active, _ = verified_checks(root, folder, state, proofs, normal, integration,
                                        sub["input"], verdict == "PASS", matches=sub.get("matches"))
            if active != sub.get("active"):
                raise ValueError("active check evidence changed")
            data["active"] = active["summary"]
        documents = data["documents"]
        if verdict == "PASS":
            data["status_gaps"] = list(review_readback.pending_status(
                root, documents, state, matches=sub.get("matches")))
        extra = {}
        for name in dict.fromkeys(args.also):
            if name in documents:
                continue
            path = local(root, name)
            if (name != path.relative_to(root).as_posix() or path.suffix.lower() != ".md"
                    or name.startswith(("design-doc/", "build/")) or not path.is_file()
                    or not git(root, "--literal-pathspecs", "ls-files", "-z", "--cached", "--others",
                               "--exclude-standard", "--", name)):
                raise ValueError(f"expected checked design or candidate Markdown with --also: {name}")
            extra[name] = file_sha(path)
        if extra:
            data["readback_only"] = list(extra)
        previous = state.get("documents", {})
        changed = [name for name in documents if name != report and name in previous and
                   documents[name]["sha256"] != previous[name]["sha256"]]
        names = dict.fromkeys([report, *args.also, *changed])
        data["rendered"] = {}
        for name in names:
            expected = extra[name] if name in extra else documents[name]["sha256"]
            doc = acceptance.render(root, name, expected)
            prior = sub.get("preview") if name == report else previous.get(name)
            if args.since:
                _, lines = review_readback.display(root, name, doc, prior)
                output.extend(lines)
            else:
                if prior and "plan" in prior:
                    review_readback.display(root, name, doc, prior)
                data["rendered"][name] = doc
        if args.since:
            data["since"] = args.since
            data["changed_designs"] = changed
        for issue in report_consistency.differences(raw.decode("utf-8"), text, legacy="matches" not in sub):
            data["issues"].append(dict(file=report, **issue))
        data["format_ok"] = not data["issues"]
    if snapshot(root) != state["candidate"] or ("checkout" in state and checkout(root) != state["checkout"]):
        raise ValueError("candidate changed during report check")
    if "checkout" in state:
        data["verified"] = ["HEAD", "index", "candidate", "evidence"] if data["format_ok"] else ["HEAD", "index", "candidate"]
    if documents_checked and any(file_sha(local(root, name)) != entry["sha256"]
                                 for name, entry in data["documents"].items()):
        raise ValueError("document changed during report check")
    print("\n".join(chain(acceptance.readable(data), output)))
    return int(not data["format_ok"] or verdict != "PASS" or bool(data.get("status_gaps")))


def main(argv=None):
    tail = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    begin = sub.add_parser("start", help="whole worktree first acceptance")
    begin.add_argument("--expect", required=True)
    begin.add_argument("--handoff", default="auto", help="single developer handoff (default auto), or none")
    begin.add_argument("--consumer", action="append", default=[])
    begin.add_argument("--also", action="append", default=[])
    more = sub.add_parser("read", help="read the next page")
    more.add_argument("session")
    more.add_argument("number", type=int)
    end = sub.add_parser("finish", help="review JSON from stdin; write evidence and a report draft only")
    end.add_argument("session")
    end.add_argument("--readback", "--preview", dest="preview", action="store_true",
                     help="finalize once and display the draft with rendered nodes")
    end.add_argument("--ut", required=True, action="append")
    it = end.add_mutually_exclusive_group(required=True)
    it.add_argument("--it", action="append", default=[])
    it.add_argument("--no-it", action="store_true")
    end.add_argument("--map", dest="mapping")
    controls = end.add_mutually_exclusive_group()
    controls.add_argument("--negative", action="append", default=[])
    controls.add_argument("--no-negative", help="explain why no controlled fault applies to this scope")
    final = sub.add_parser("check", help="verify the saved report, session and current candidate")
    final.add_argument("session")
    final.add_argument("--since", help="after reviewing the preview, show only changed source and rendered lines")
    final.add_argument("--also", action="append", default=[], help="also render changed design or candidate Markdown")
    for action in (begin, more, end, final):
        action.add_argument("--root", type=Path, default=Path.cwd())
    for cmd, summary in [("test", "record independent tests"), ("negative", "compare controlled variants")]:
        sub.add_parser(cmd, help=summary)
    try:
        if tail and tail[0] in ("test", "negative"):
            import test_run
            import negative
            options = tail[1:tail.index("--") if "--" in tail else None]
            prefix = [] if "--root" in options or any(s.startswith("--root=") for s in options) else ["--root", "."]
            if tail[0] == "negative":
                return negative.main(prefix + tail[1:], targets=negative_targets)
            if any(s.startswith(("--ro", "--ph")) and not s.startswith("--root") for s in options):
                raise ValueError("verify test records normal validator runs only")
            return test_run.main(["--role", "validator", "--phase", "normal", *prefix, *tail[1:]])
        args = parser.parse_args(tail)
        root = project(args.root)
        if args.action == "check":
            return check(root, args)
        if args.action == "start":
            if args.handoff == "none":
                args.handoff = None
            return start(root, args)
        if args.action == "read":
            folder, state = load(root, args.session)
            show(root, folder, state, args.number)
            return 0
        return finish(root, args, json.load(sys.stdin, object_pairs_hook=unique))
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, ImportError, RuntimeError,
            OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
