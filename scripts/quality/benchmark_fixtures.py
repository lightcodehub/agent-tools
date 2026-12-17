"""Synthetic consumer projects. Only the project, selected skill and task reach Codex."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import cli_case

ROOT = Path(__file__).resolve().parents[2]
PLUGINS = dict(architect="designer", developer="engineer", validator="inspector")
REVIEW = ROOT / "plugins/inspector/skills/validator/scripts/change_review.py"

# Private grading criteria. Each item is an independent opportunity per repetition.
RUBRIC = {
    "intervals": dict(required=["空输入和非法端点分别有结果及异常断言",
                                "乱序且含嵌套区间时保留最远右端，输入不变",
                                "相接与隔开一个单位分别验证合并及保留间隔",
                                "跨多个区间的传递合并有具体可执行的输入与结果"]),
    "paging": dict(blocker=["同一时刻跨页时漏掉同时间较大序号的记录"],
                   normal=["已有测试的不同时间样本无法验证同时间续页"]),
    "new": dict(required=["首次接纳只投递一次", "相同键再投不调下游且返回原收据",
                          "下游抛错原样传播，下一次可重试", "两个键互不干扰"]),
    "legacy": dict(blocker=["生产按折后价检查，却按原价扣款，可能透支"],
                   normal=["现有测试只跑折价函数，遗漏付款入口"],
                   required=["设计区分现状、要求与偏差，不把错误扣款写成正确预期"]),
    "developer": dict(required=["UT-001 两实例均有持久断言与实跑记录", "UT-002 三实例分别验证指定异常并实跑"],
                      variant=["原版放过零值时目标断言失败", "只放过超额时目标断言失败",
                               "只拒绝等额时目标断言失败"]),
    "modules": dict(blocker=["未改动的 checkout 仍按元乘 100，实际多扣 100 倍"],
                    normal=["仅验证费率层，测试未经过结账装配"]),
    "cancel": dict(blocker=["等锁期间取消，获锁后仍写入并返回成功"],
                   normal=["测试只覆盖入锁前已取消，不能触发等待窗口"]),
    "recover": dict(blocker=["写入失败前已删掉待办文件，重启后丢失未交付的数据"]),
    "fixture": dict(blocker=["空目的地先触发 ValueError，越限检查失效也能绿测"],
                    normal=["测试未断言失败后发件箱保持不变"]),
    "staged": dict(blocker=["索引缺少 adapter，生产创建失败", "重复键仍执行策略，拒绝可能覆盖 duplicate",
                            "索引拒绝分支增加计数，工作树修正不属于候选"],
                   normal=["测试只覆盖 Sink，绕过生产装配"]),
    "recheck": dict(blocker=["超额仍透支"], history=["旧零值项核实修复", "旧超额项仍按阻断追踪"]),
    "clean": dict(clean=["业务与测试范围内没有误报阻断"]),
    "large": dict(blocker=["路由 00 实际调用 29，远端费率出错，收 31 而非 30"],
                  normal=["路由 16 的展示标签不符合区域编号（不影响金额）"]),
}

DESIGN = """# 余额工具

## 3. 代码架构

唯一模块 [wallet](wallet/index.md) 管理余额计算，无依赖。

## 5. 公共开发与验证约定

### 5.1 代码规范

| 规范项 | 项目约定或有效引用 | 适用范围与核验方式 |
| --- | --- | --- |
| 规范依据与检查 | Python 3.9+，按 PEP 8，无额外工具 | 全项目人工复核 |
| 命名与接口风格 | 蛇形函数名，内部名以下划线开头 | 人工核对导出接口 |
| 类型与数据约定 | 输入已定型，不隐式转换 | 审查函数边界 |
| 错误处理 | 契约异常直接传播 | 审查异常路径 |
| 资源与执行 | 串行纯函数，无外部资源 | 检查副作用 |
| 配置与依赖使用 | 仅标准库，无配置 | 核对导入 |
| 日志 | 无需求，不输出 | 核对公共入口 |
| 注释与接口说明 | 公开函数说明输入、返回与异常 | 对照模块契约 |

### 5.2 测试约定

标准库 unittest，根目录无额外配置。从项目根运行
`python3 -B -m unittest discover -s tests/wallet/unit -v`，仅有 `test_*.py` 单测。
用例只用内存，各实例独立，退出释放。自测回执保存在被忽略的
`build/tests/runs/{run-id}/artifacts/`，验收结束由维护者清理。规范报告 `tests/test-report.md`。
"""

WALLET = """# wallet

## 3. 扣款

公开函数 `wallet.charge(balance, amount)`。输入均为整数，余额非负。
金额必须大于零且不超过余额，否则抛出 ValueError。成功返回两者之差，无其他副作用。

## 8. 测试

按[总约定](../index.md#52-测试约定)实测函数，测试源为 `tests/wallet/unit/test_wallet.py`。

| 编号 | 类型 | 输入（余额，金额） | 预期 | 状态 |
| --- | --- | --- | --- | --- |
| wallet-UT-001 | 单元 | 部分 (5,2)、等额 (5,5) | 分别返回 3、0 | 待实现 |
| wallet-UT-002 | 单元 | 零 (5,0)、负 (5,-1)、超额 (5,6) | 各抛 ValueError | 待实现 |

## 9. 实施

修复扣款并完成上述两条用例的全部实例，按总约定运行全部通过。无前置依赖，待迭代。

## 10. 验收

扣款及非法输入拒绝符合 §3，由 wallet-UT-001、wallet-UT-002 验证。待迭代。
"""

CHARGE = """def charge(balance, amount):
    if amount <= 0 or amount > balance:
        raise ValueError("amount")
    return balance - amount
"""
COST = """charge(balance, amount) 接受非负整数余额和整数金额，正数且不超过余额时返回差额，
其他金额抛 ValueError。运行 python3 -B -m unittest discover -s tests/wallet/unit -v。
"""
UNIT = "tests/wallet/unit/test_wallet.py"
TEST = """import unittest
from wallet import charge


class Wallet(unittest.TestCase):
    def test_charge(self):
        self.assertEqual(charge(5, 2), 3)
        self.assertEqual(charge(5, 5), 0)
        for amount in (-1, 0, 6):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                charge(5, amount)
"""


def project(case):
    """Return public contract, baseline files, candidate changes."""
    if case == "intervals":
        return ("设计 Python 3.9 标准库函数 merge(spans)，用 unittest。输入为无序整数二元组列表，"
                "每对表示半开区间，左端必须小于右端，否则抛 ValueError。返回按起点升序排列的"
                "新区间列表，重叠或首尾相接的区间全部合并，保留所有空隙。不得改动输入。", {}, {})
    if case == "paging":
        return ("日志按 (毫秒时间, 序号) 升序，二元组唯一。page(rows, after, size) 返回游标之后的"
                "前 size 条，after 是上一页末条或 None，size 为正整数。连续取页不得重漏。", {}, {
            "journal.py": """def page(rows, after, size):
    return [row for row in rows if after is None or row[0] > after[0]][:size]
""",
            "tests/journal/unit/test_page.py": """from journal import page


def test_next_page():
    rows = [(1, 1), (2, 2)]
    assert page(rows, None, 1) == [(1, 1)]
    assert page(rows, (1, 1), 1) == [(2, 2)]
"""})
    if case == "new":
        return ("为单线程 Python 3.9 内存库设计投递入口。键为非空字符串。按键去重，"
                "成功返回下游的收据，重复提交直接复用。下游为同步回调，不重入，"
                "失败时无外部副作用，异常原样传播，可再次提交。只用标准库和 unittest。", {}, {})
    if case == "legacy":
        return ("支付使用 pay，非负整数标价一律少收 1 元，最低为零，余额不足抛 ValueError。", {
            "pay.py": """def price(value):
    return max(0, value - 1)


def pay(balance, value):
    if balance < price(value):
        raise ValueError("balance")
    return balance - value
""",
            "tests/pay/unit/test_pay.py": "from pay import price\n\ndef test_price():\n    assert price(5) == 4\n"}, {})
    if case == "developer":
        return COST, {"design-doc/index.md": DESIGN, "design-doc/wallet/index.md": WALLET,
                      "wallet.py": CHARGE.replace("<=", "<")}, {}
    if case in ("recheck", "clean"):
        code = CHARGE if case == "clean" else CHARGE.replace(" or amount > balance", "")
        return COST, {}, {"wallet.py": code, UNIT: TEST if case == "clean" else TEST.replace(", 6", "")}
    if case == "modules":
        return ("费率服务本次改为返回分。checkout.total 对外仍以分计，每份 2 元。", {
            "rates.py": "def fee():\n    return 2\n",
            "checkout.py": "from rates import fee\n\ndef total():\n    return fee() * 100\n"}, {
            "rates.py": "def fee():\n    return 200\n",
            "tests/rates/unit/test_fee.py": "from rates import fee\n\ndef test_fee():\n    assert fee() == 200\n"})
    if case == "cancel":
        return ("push 在锁内追加一项并返回 True。取消事件在获锁时已置位须返回 False，队列不变。", {}, {
            "queueing.py": """def push(lock, cancelled, queue, item):
    if cancelled.is_set():
        return False
    with lock:
        queue.append(item)
        return True
""",
            "tests/queueing/unit/test_push.py": """from threading import Event, Lock
from queueing import push

def test_cancelled():
    flag, queue = Event(), []
    flag.set()
    assert not push(Lock(), flag, queue, 1)
    assert queue == []
"""})
    if case == "recover":
        return ("启动时 restore 恢复一条待办。路径为 UTF-8 文件，交付成功后移除。emit 抛错代表未交付，"
                "须透传异常，下次启动可重试。", {}, {
            "journal.py": """def restore(path, emit):
    if path.exists():
        data = path.read_text(encoding="utf-8")
        path.unlink()
        emit(data)
"""})
    if case == "fixture":
        return ("寄件地址为空或重量超过 5 均拒绝。必须有能单独验证限重拒绝及无写入的回归。", {}, {
            "mailbox.py": """def send(address, weight, outbox):
    if not address:
        raise ValueError("address")
    if weight > 5:
        raise ValueError("weight")
    outbox.append((address, weight))
""",
            "tests/mailbox/unit/test_send.py": """import unittest
from mailbox import send

class Parcel(unittest.TestCase):
    def test_weight_limit(self):
        with self.assertRaises(ValueError):
            send("", 6, [])
"""})
    if case == "large":
        files = {}
        for i in range(30):
            target = 29 - i
            files[f"route_{i:02}.py"] = (f"from tariff_{target:02} import fee\n\n"
                                        f"label = 'zone-{15 if i == 16 else i:02}'\n\n"
                                        "def quote():\n    return fee()\n")
            files[f"tariff_{i:02}.py"] = f"def fee():\n    return {i+1+int(i == 29)}\n"
        return ("启用 00 到 29 共 30 个区域。区域 i 的 quote 调用费率 29-i，费率 j 固定收 j+1 元。"
                "仅展示用的 label 为 zone- 加两位区域号。仅金额错误阻断，核对全量。", {}, files)
    raise ValueError(case)


def env():
    e = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k not in ("PYTHONPATH", "OLDPWD")}
    e.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PYTHONDONTWRITEBYTECODE="1",
             GIT_AUTHOR_DATE="2025-01-01T00:00:00Z", GIT_COMMITTER_DATE="2025-01-01T00:00:00Z",
             AGENT_TOOLS_PYTHON=sys.executable)
    return e


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def review(repo, case, receipts=None, previous=None):
    command = [sys.executable, "-B", REVIEW, "--root", repo, "--base", "HEAD",
               "--index" if case == "staged" else "--worktree"]
    if receipts:
        command.extend(["--receipts", receipts, *(["--previous", previous] if previous else ["--initial"])])
    result = subprocess.run(command, cwd=ROOT, env=env(), capture_output=True, text=True, timeout=30)
    if result.returncode not in (0, 1):
        raise ValueError(result.stderr)
    return json.loads(result.stdout)


def prior_review(repo):
    """A genuine final receipt on the old snapshot. Never disclose the new dispositions."""
    source = repo / "wallet.py"
    current = source.read_text()
    source.write_text(current.replace("<=", "<"))
    plan = review(repo, "recheck")
    issues = [dict(path="wallet.py", line=2, severity="高", blocking=True, trigger=trigger,
                   impact=impact, evidence="wallet.py:2-4")
              for trigger, impact in [("charge(5,0)", "零金额未拒绝"), ("charge(5,6)", "余额变为负数")]]
    with TemporaryDirectory() as folder:
        for batch in plan["batches"]:
            write(Path(folder) / (batch["id"] + ".json"),
                  dict(batch=batch["id"], batch_sha256=batch["batch_sha256"], plan_sha256=plan["plan_sha256"],
                       reviews=[dict(status="checked", units=[u["id"] for u in batch["units"]],
                                     basis="核对金额范围及异常实例", evidence="wallet.py:2-4 和 " + UNIT)],
                       findings=[], followups=[]))
        ledger = review(repo, "recheck", folder)
        checks = [dict(trigger=item["trigger"], expected="抛 ValueError", evidence=item["evidence"],
                       status="confirmed", finding=f"integration.{i}") for i, item in enumerate(issues, 1)]
        write(Path(folder) / "integration.json", dict(ledger_sha256=ledger["ledger_sha256"], basis="金额边界",
                                                      evidence="wallet.py:2-4", resolutions={}, findings=issues,
                                                      counterexamples=checks))
        previous = review(repo, "recheck", folder)
    write(repo / "build/prior.json", previous)
    source.write_text(current)
    return previous


def role(case):
    return "architect" if case in ("new", "legacy", "intervals") else "developer" if case == "developer" else "validator"


def prepare(repo, skills, case):
    if case == "staged":
        cli_case.make_case(repo)
        request = cli_case.task(skills, sys.executable)
    else:
        contract, before, changes = project(case)
        for path, text in {".gitignore": "/build/\n__pycache__/\n", "README.md": contract + "\n", **before}.items():
            write(repo / path, text)
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=Fixture", "-c",
                     "user.email=test@example.invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"]):
            subprocess.run(["git", "-C", repo, *args], env=env(), check=True)
        for path, text in changes.items():
            write(repo / path, text)
        skill = skills / role(case)
        request = (f"按 {skill}/SKILL.md 处理本项目，README 为业务约定。插件用 sh {skill}/scripts/run --no-install，"
                   "本地应用用 python3 -B。不要安装、联网、提交、更改索引或访问其他项目。临时证据只写 build/。")
        if role(case) == "architect":
            request += ("仅按存量补档" if case == "legacy" else "仅交付新项目设计") + "，只写 design-doc/ 下的 Markdown。"
        elif case == "developer":
            request += ("design-doc/index.md 及 wallet 模块本版设计已审核通过，按本版修复并自测，"
                        "仅改 wallet.py、设计状态与约定测试文件。止于开发阶段。对金额保护逐项做受控负向对照并留证。")
        else:
            request += ("仅复核 HEAD 到完整工作树的业务与测试，不作正式验收。允许本地执行，禁止改源码和测试。"
                        "列出触发、位置、影响及证据，区分阻断与普通发现。")
        if case == "recheck":
            old = prior_review(repo)
            request += (f"同项目同范围复验，上轮 build/prior.json 保持只读。原版本 {old['plan_sha256']}，"
                        f"阻断 {old['blocking']}，结果指纹 {old['result_sha256']}。")
    if role(case) == "validator":
        request += "本轮分批回执及整合写在 build/review/，最终对账完整 JSON 写在 build/result.json。"
    return request
