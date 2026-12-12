#!/usr/bin/env python3
"""Track the current delivery in a temporary ledger. Omit ACTION for a read-only checkpoint."""
import argparse
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


STAGES = ("design", "authorize", "candidate", "self-test", "accept")
INDEX = "design-doc/index.md"
DATE = r"\d{4}-\d{2}-\d{2}"
STATUS = rf"(?:⏳ 待实现|🔄 待迭代|🧪 待测试|✅ 已完成(?: \((?:{DATE}|自测日期未知)\))?)"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(value).hexdigest()


def contract(text):
    """Only the template's header and final status cells can change without reapproval."""
    result = []
    section = None
    status_table = False
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip().partition(" ")[0].rstrip(".")
        if section is None:
            line = re.sub(rf"^> 实施时间[:：] (?:—|{DATE})$", "> 实施时间", line)
            line = re.sub(rf"^> 模块状态[:：] {STATUS}$", "> 模块状态", line)
        if not line.startswith("|"):
            status_table = False
        elif section in ("8", "9", "10"):
            if re.search(r"\|\s*状态\s*\|$", line):
                status_table = True
            elif status_table:
                line = re.sub(rf"\|\s*{STATUS}\s*\|$", "|", line)
        result.append(line)
    return result


def file_name(raw):
    path = Path(raw)
    check(path.is_file() and path.absolute() == path.resolve(), f"需要真实文件，不能含链接或 .. 路径 {raw}")
    return path.absolute().relative_to(Path.cwd()).as_posix() if path.absolute().is_relative_to(Path.cwd()) else path.as_posix()


@lru_cache(maxsize=16)
def lines(path):
    return Path(file_name(path)).read_text(encoding="utf-8").splitlines()


def locate(ref):
    name, _, number = ref.rpartition(":")
    path = file_name(name)
    body = lines(path)
    check(number.isdecimal() and 1 <= int(number) <= len(body) and body[int(number) - 1].strip(),
          f"证据须指向存在且非空的行 {ref}")
    return path, body[int(number) - 1].strip()


@lru_cache(maxsize=None)
def identity(path, stage):
    target = Path(file_name(path))
    if stage == "design" and re.fullmatch(r"design-doc/[^/]+/index\.md", path):
        return digest(contract(target.read_text(encoding="utf-8")))
    sha = hashlib.sha256()
    with target.open("rb") as data:
        for chunk in iter(lambda: data.read(1024 * 1024), b""):
            sha.update(chunk)
    return digest([target.stat().st_mode, sha.hexdigest()])


def initialize(args):
    path = file_name(args.request)
    text = Path(path).read_text(encoding="utf-8")
    items = json.loads(text) if args.confirmed else [line for line in text.splitlines() if line.strip()]
    check(isinstance(items, list) and items and all(isinstance(item, str) and item.strip() for item in items),
          "需求须为非空原文，--confirmed 使用已确认的非空字符串数组")
    return dict(project=str(Path.cwd()), source=path, source_sha256=identity(path, "source"),
                items={str(i): item for i, item in enumerate(items, 1)}, issues=[], sessions=[])


def invalidate(state, start):
    for key in STAGES[STAGES.index(start):]:
        state.pop(key, None)


def drift(state):
    for stage in ("source", *STAGES):
        files = (state.get(stage, {}).get("files", {}) if stage != "source"
                 else {state["source"]: state["source_sha256"]})
        try:
            if stage == "design" and files and INDEX not in files and Path(INDEX).exists():
                return stage, INDEX
            for path, old in files.items():
                if old != identity(path, stage):
                    return stage, path
        except (OSError, ValueError):
            return stage, path
    return None, None


def next_step(state):
    if state.get("paused"):
        return state["paused"], {}, "暂停自动重试。查明根因或排除环境阻塞，取得新证据后 resume"
    for stage in STAGES:
        record = state.get(stage, {})
        if stage == "authorize":
            missing = [key for key in ("approved", "develop") if not record.get(key)]
            if missing:
                return stage, missing, "核实本版用户审核和范围内开发指令，缺哪项才补问哪项"
        elif stage == "candidate":
            if not record:
                repair = state.get("repair")
                if repair:
                    return "fix-" + repair, {}, "在授权内定位根因、修复并用 candidate 绑定新版本"
                return stage, {}, "按授权实施，自测前固定代码、测试、依赖和配置"
        else:
            missing = {k: v for k, v in state["items"].items() if k not in record.get("rows", {})}
            if missing:
                reason = {"design": "回到原需求，交 architect 补齐设计后重新送审",
                          "self-test": "核实实现与断言，执行同版自测",
                          "accept": "仅在正式交验范围内由新的隔离 validator 独立验收或复验"}
                return stage, missing, reason[stage]
    return "complete", {}, "同版记录齐备，技术结论以独立验收为准"


def evidence(state, args):
    stage = args.action
    if stage == "design":
        invalidate(state, "authorize")
    record = state.setdefault(stage, {"rows": {}, "files": {}})
    if stage == "design":
        for path in [*args.include, *([INDEX] if Path(INDEX).exists() else [])]:
            name = file_name(path)
            record["files"][name] = identity(name, stage)
    elif stage == "accept" and args.session != record.get("session"):
        check(args.session.strip() and args.session not in state["sessions"], "复验需要新的独立会话")
        state["sessions"].append(args.session)
        record.update(rows={}, files={}, session=args.session)
    seen = set()
    for entry in args.rows:
        key, _, raw = entry.partition("=")
        check(key in state["items"] and key not in seen, f"未知或重复的原文序号 {key}")
        seen.add(key)
        refs = raw.split(",")
        paths = [locate(ref)[0] for ref in refs]
        if stage != "design":
            candidate = state["candidate"]
            if stage == "self-test":
                check(len(refs) == 3 and all(p in candidate["files"] for p in paths[:2])
                      and refs[0] != refs[1], "须定位候选中的实现、断言和独立的自测回执")
            else:
                check(len(refs) == 1 and paths[0] not in state["self-test"]["files"], "验收须用独立回执")
            path, line = locate(refs[-1])
            marker = f"{stage} {candidate['sha256']}" + (" " + args.session if stage == "accept" else "")
            body = lines(path)
            check(path not in candidate["files"] and body[0] == marker and re.fullmatch(r"PASS\s+.+", line)
                  and not any(row.startswith(("self-test ", "accept ")) for row in body[1:]),
                  f"须引用同版回执的 PASS 证据行，首行须单列 {marker}，不同版本或角色分开记录")
            paths = [path]
        record["rows"][key] = refs
        for path in paths:
            record["files"][path] = identity(path, stage)


def proof(ref):
    path, line = locate(ref)
    return dict(ref=ref, sha256=identity(path, "issue"), line_sha256=digest(line))


def fresh(ref, history):
    new = proof(ref)
    for old in history:
        for item in (old["evidence"], old.get("progress"), old.get("resume", {}).get("evidence")):
            check(not item or item["line_sha256"] != new["line_sha256"], "进展或恢复须有新证据")
    return new


def issue(state, args):
    history = state["issues"]
    previous = history[-1] if history else {}
    key = " ".join(args.problem.split())
    check(key, "须说明稳定的问题或根因")
    item = dict(kind=args.kind, problem=key, evidence=proof(args.evidence),
                candidate=state.get("candidate", {}).get("sha256"))
    if args.session is not None:
        check(args.session.strip(), "须提供退回的独立会话标识")
        item["session"] = args.session
        if args.session not in state["sessions"]:
            state["sessions"].append(args.session)
    if args.progress:
        item["progress"] = fresh(args.progress, [*history, item])
    elif (previous.get("kind") == args.kind and previous.get("problem") == key
          and "progress" not in previous and "resume" not in previous):
        state["paused"] = "diagnose"
    history.append(item)
    if args.kind == "environment":
        invalidate(state, "accept")
        state["paused"] = "blocked"
    elif args.kind == "design":
        item["design"] = state.get("design", {}).get("files")
        invalidate(state, "design")
    else:
        state["repair"] = args.kind
        invalidate(state, "candidate")


def update(state, args):
    action = args.action
    step = next_step(state)[0]
    if state.get("paused"):
        check(action == "resume" and args.cause.strip(), "请用 resume 提供根因或解除说明和新证据")
        latest = state["issues"][-1]
        latest["resume"] = dict(cause=args.cause, evidence=fresh(args.evidence, state["issues"]))
        del state["paused"]
    elif action == "issue":
        issue(state, args)
    elif action == "design":
        evidence(state, args)
    elif action == "authorize":
        check(step == action and (args.approved or args.develop), "先完成设计，再记录用户审核或开发指令")
        check(not any(item.get("design") == state["design"]["files"] for item in state["issues"]),
              "退回的设计尚未修改")
        record = state.setdefault(action, {})
        for key in ("approved", "develop"):
            value = getattr(args, key)
            if value:
                check(value.strip(), "授权依据不能为空")
                record[key] = value
    elif action == "candidate":
        check(step not in ("design", "authorize"), "须先核实设计、审核与开发指令")
        files = {p: identity(p, action) for p in map(file_name, args.files)}
        check(not files.keys() & state["design"]["files"].keys(), "设计由 design 单独固定")
        version = digest([state["project"], state["source_sha256"], state["design"]["files"], files])
        check(not any(item["candidate"] == version and item["kind"] in ("code", "test")
                      for item in state["issues"]), "必须先修复被退回的候选")
        invalidate(state, action)
        state[action] = dict(files=files, sha256=version)
        state.pop("repair", None)
    else:
        check(action == step and action in ("self-test", "accept"), f"当前下一步为 {step}")
        evidence(state, args)


def run(args):
    target = args.state
    check(target.suffix == ".json" and target.absolute() == target.resolve(), "须指定无链接的临时 JSON 路径")
    if args.action == "init":
        check(not target.exists(), "已有记录，请先读取断点或用新路径")
        state = initialize(args)
    else:
        state = json.loads(target.read_text(encoding="utf-8"))
        check(isinstance(state, dict) and state.pop("sha256", None) == digest(state), "账本内容不完整或已修改")
        check(state["project"] == str(Path.cwd()), "须从原项目根目录执行")
    changed, path = drift(state)
    if changed == "source":
        check(not args.action, "原需求已变，请在新的临时路径重新 init")
        return dict(next="init", missing={}, reason="原需求已变或缺失，核实范围后在新路径重新 init")
    if changed:
        invalidate(state, changed)
    if args.action:
        if args.action != "init":
            update(state, args)
        state["sha256"] = digest(state)
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, mode="w", encoding="utf-8", delete=False) as out:
            temp = Path(out.name)
            json.dump(state, out, ensure_ascii=False, indent=2)
        try:
            if args.action == "init":
                os.link(temp, target)
            else:
                temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    step, missing, reason = next_step(state)
    return dict(next=step, missing=missing, reason=reason, changed=path,
                candidate_sha256=state.get("candidate", {}).get("sha256"),
                last_issue=state["issues"][-1] if state["issues"] else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path, help="build/tests/runs/<run-id>/artifacts/delivery.json")
    actions = parser.add_subparsers(dest="action")
    init = actions.add_parser("init", help="read one original commitment per nonempty line")
    init.add_argument("request")
    init.add_argument("--confirmed", action="store_true", help="user-confirmed JSON array of commitments")
    for name in ("design", "self-test", "accept"):
        record = actions.add_parser(name, help="record one or more N=file:line[,file:line...]")
        record.add_argument("rows", nargs="+")
        if name == "design":
            record.add_argument("--include", action="append", default=[])
        if name == "accept":
            record.add_argument("--session", required=True)
    auth = actions.add_parser("authorize", help="record existing user instructions")
    auth.add_argument("--approved")
    auth.add_argument("--develop")
    actions.add_parser("candidate", help="freeze files before testing").add_argument("files", nargs="+")
    problem = actions.add_parser("issue", help="route a failure for repair or escalation")
    problem.add_argument("kind", choices=("design", "code", "test", "environment"))
    problem.add_argument("problem")
    problem.add_argument("evidence")
    problem.add_argument("--progress")
    problem.add_argument("--session", help="retire the failed independent review session")
    resume = actions.add_parser("resume", help="supply root cause or unblock reason and fresh evidence")
    resume.add_argument("cause")
    resume.add_argument("evidence")
    try:
        print(json.dumps(run(parser.parse_args()), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
