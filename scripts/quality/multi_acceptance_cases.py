"""Two real modules, colliding unittest names and an independent integration boundary."""
import json
import re
import sys
import unittest

import preflight_cases
import verify_cases


# Both modules validate their inputs, but the tests exercise different entry points.
# Keeping the exact same file basename, class and method catches name-only attribution.
TARGET = "test_order.Order.test_total"
ENTRY = "test_entry.Entry.test_entry"
MODULES = ("订单", "计价")
SOURCE = {"订单": "src/订单/order.py", "计价": "src/计价/price.py"}
DEPENDENCY = """### 1.1 依赖说明

| 依赖模块 | 预期用途 | 关联接口或类型 |
| --- | --- | --- |
| [计价](../计价/index.md) | 金额为正时调用计价 | [`quote`](../计价/index.md#create-api) |

"""


def command(module, suite="unit"):
    return ["--module", module, "--", sys.executable, "-B", "-m", "unittest",
            "discover", "-s", f"tests/{module}/{suite}", "-v"]


def complete(path, dates=None):
    before, step = path.read_text().split("## 9. ", 1)
    plan, criteria = step.split("## 10. ", 1)
    before = before.replace("模块状态: ⏳ 待实现", "模块状态: ✅ 已完成")
    for key, day in (dates or {}).items():
        before = re.sub(rf"(?m)^(\| `{re.escape(key)}` \|.*)⏳ 待实现", rf"\g<1>✅ 已完成 ({day})", before)
    before = before.replace("⏳ 待实现", "✅ 已完成 (自测日期未知)")
    path.write_text(before + "## 9. " + plan + "## 10. " + criteria.replace("⏳ 待实现", "✅ 已完成"))


class MultiAcceptance(unittest.TestCase):
    cli = verify_cases.Verify.cli

    def setUp(self):
        self.project = preflight_cases.Preflight()
        self.project.setUp()
        self.addCleanup(self.project.doCleanups)
        self.root = self.project.root
        write = self.project.write
        write("README.md", "订单和计价分别拒绝非正金额。订单调用实际计价，按分返回双倍金额。\n")
        write(SOURCE["订单"], """from src.计价.price import quote

def create(total: int):
    if total <= 0:
        raise ValueError("订单金额须为正")
    return quote(total)
""")
        write(SOURCE["计价"], """def quote(total: int):
    if total <= 0:
        raise ValueError("计价金额须为正")
    return total * 2
""")
        for module, api in (("订单", "src.订单.order import create"), ("计价", "src.计价.price import quote")):
            write(f"tests/{module}/unit/test_order.py", f"""import unittest
from {api} as submit

class Order(unittest.TestCase):
    def test_total(self):
        with self.assertRaises(ValueError, msg="未拒绝零值") as error:
            submit(0)
        self.assertEqual(str(error.exception), "{module}金额须为正", "错误来源不符")
""")
        write("tests/订单/integration/test_entry.py", """import unittest
from src.订单.order import create

class Entry(unittest.TestCase):
    def test_entry(self):
        self.assertEqual(create(103), 206)
""")
        template = self.project.fixture
        pricing = template.module.read_text().replace("订单", "计价").replace("create(total:", "quote(total:")
        template.write(it=True)
        order = template.module.read_text().replace("## 2.", DEPENDENCY + "## 2.", 1)
        order = order.replace("[示例](#create)：示例 | 示例 |", "[按分计价](#create)：103 分 | 保留分位精度，返回 206 分 |")
        template.index.write_text(template.index.read_text().replace(
            "| [订单](./订单/index.md) | 示例 |", "| [订单](./订单/index.md) | 创建订单 |\n| [计价](./计价/index.md) | 计算金额 |"
        ).replace('caller["示例"] --> dependency["示例"]', 'order["订单"] --> price["计价"]'))
        self.designs = {}
        for module, text in zip(MODULES, (order, pricing)):
            criteria = f"| 非正金额 | [零元](#create)须拒绝 | `{module}-UT-001` | ⏳ 待实现 |"
            if module == "订单":
                criteria += "\n| 订单计价 | [按分计价](#create)输入 103 分返回 206 分 | `订单-IT-001` | ⏳ 待实现 |"
            text = text.replace("**处理规则**: 示例", "**处理规则**: 拒绝非正金额。")
            text = text.replace("[示例](#create) | 示例 | 示例 | 边界", "[零元](#create) | 0 | 明确本模块的错误 | 边界")
            text = text.replace("| 示例 | [示例](#create)示例 | 示例 | ⏳ 待实现 |", criteria)
            text = text.replace("unit/示例", "unit/test_order.py").replace("integration/示例", "integration/test_entry.py")
            self.designs[module] = write(f"design-doc/{module}/index.md", verify_cases.implemented(text))
        cases = {f"{module}-UT-001": [TARGET] for module in MODULES}
        cases["订单-IT-001"] = [ENTRY]
        self.mapping = write("build/map.json", json.dumps(dict(cases=cases)))

    def begin(self):
        first = self.cli("start", "--expect", "零值均须被各自入口拒绝，103 分经计价得到 206 分",
                         "--consumer", "订单=" + SOURCE["订单"])
        session, n = re.match(r"session=([0-9a-f]{32}) page=1/(\d+)", first).groups()
        pages = first + "".join(self.cli("read", session, str(i)) for i in range(2, int(n)+1))
        self.assertIn("src/订单/order.py:6", pages)
        risks = {m: key for key, m in re.findall(r'(?m)^(R\d+) "([^"]+)":.*拒绝时点', pages)}
        self.assertEqual(risks.keys(), set(MODULES))
        integration = re.findall(r'(?m)^(R\d+) "订单":.*§8\.4.*输入表示', pages)
        self.assertEqual(len(integration), 1)
        self.assertEqual(len(set([*risks.values(), *integration])), 3)
        units = re.findall(r"(?m)^b\d+ (u\d+)", pages)
        ids = [int(num) for num in re.findall(r"(?m)^#(\d+)@", pages)]
        self.assertTrue(units and ids)
        fields = {"项目名称": "订单计价", "本次实施范围": "整体验收，工作树", "验证执行上下文": "独立会话",
                  "数据集": "无", "技术验收": "PASS", "前置条件与替身": "真实导入", "数据隔离": "进程内",
                  "位置例外": "无", "资源清理": "进程退出", "产物保留": "随本轮清理", "源码准入": "实际导入",
                  "Git 忽略与索引": "已核对", "拟提交内容": "两个模块和测试", "文档一致性": "已核对",
                  "验证限制": "仅进程内", "原需求核对": "正数双倍，零元报错", "独立反例与风险": "逐入口放开零元",
                  "审查范围与基线": "HEAD 到工作树", "设计、调用与断言": "订单向计价传入 103 分并返回 206 分",
                  "文档核验": "核对两个模块", "架构粒度": "订单和计价", "跨模块契约与验证边界": "真实导入",
                  "功能覆盖与粒度": "各模块独立拒绝", "公共代码规范": "已复核", "结论依据": "独立实测",
                  "文档交付": "两份模块说明", "范围外历史问题": "无", "状态回写": "据实更新", "后续处理": "无",
                  "计划测试范围": "订单", "项目内真实协作": "订单调用计价", "Mock 边界": "无",
                  "运行条件": "进程内", "未满足条件": "无"}
        report = dict(complete=["UT", "IT"], no_retries=True, history=[], fields=fields,
                      criteria={"订单": [["PASS"], ["PASS"]], "计价": [["PASS"]]}, types={"订单-IT-001": "正常"},
                      integration={"订单": ["订单和计价", "订单调用计价", "无", "进程内"]})
        body = dict(units=[[units, "验证入参和计价调用", "订单和计价各自的测试"]], basis="正额校验",
                    evidence="两个零元断言及双倍计价", findings=[], counterexamples=[], report=report,
                    decisions=[[ids, "符合", "入参及调用链已核实", "独立用例与真实集成"]])
        return session, risks, integration[0], body

    def test_with_developer_handoff(self):
        args = []
        self.dates = {}
        for module, kind in (("订单", "unit"), ("计价", "unit"), ("订单", "integration")):
            rec = self.project.cli("--role", "developer", *command(module, kind), command="test_run.py")
            args.extend(["--receipt", rec["receipt"]])
            tag = "IT" if kind == "integration" else "UT"
            self.dates[f"{module}-{tag}-001"] = json.loads((self.root/rec["receipt"]).read_text())["ended_at"][:10]
        index = self.project.cli(*args, "--request", "README.md", "--map", self.mapping, command="handoff.py")
        self.assertEqual(index["matched_cases"], 3)
        self.accept(MODULES, handoff=True)

    def test_reversed_receipts_and_missing_risks(self):
        self.accept(MODULES[::-1], handoff=False)

    def accept(self, order, handoff):
        session, risks, precision, body = self.begin()
        negative, normal = {}, {}
        selector = ["--session", session] if handoff else []
        for module in order:
            # Without the caller's guard the provider would still raise. Checking
            # whose message was received distinguishes these two failure paths.
            message = "错误来源不符" if module == "订单" else "未拒绝零值"
            target = f"{module}-UT-001" if handoff else TARGET
            fault = [risks[module] + " 放开零元", SOURCE[module], "total <= 0", "total < 0", target, message]
            negative[module] = json.loads(self.cli("negative", *selector, *command(module), data=[fault]))["receipt"]
            if not handoff and module == "订单":
                other = [risks["计价"] + " 借用订单测试", *fault[1:]]
                borrowed = json.loads(self.cli("negative", *command(module), data=[other]))["receipt"]
                bad = [precision + " 用订单单测冒充集成", SOURCE[module], "total <= 0", "total < -1", target, message]
                wrong_suite = json.loads(self.cli("negative", *command(module), data=[bad]))["receipt"]
        # This mutation must be accepted even though the changed production path
        # belongs to the provider and the test belongs to the consumer.
        target = "订单-IT-001" if handoff else ENTRY
        fault = [precision + " 抹去分位", SOURCE["计价"], "total * 2", "total // 100 * 200", target, "200 != 206"]
        it_command = command("订单", "integration")
        price = json.loads(self.cli("negative", *selector, *it_command, data=[fault]))["receipt"]
        for module in order:
            normal[module] = json.loads(self.cli("test", *command(module)))["receipt"]
        it = json.loads(self.cli("test", *it_command))["receipt"]
        finish = ["finish", session, "--ut", normal[order[0]], "--ut", normal[order[1]], "--it", it]
        if not handoff:
            finish.extend(["--map", str(self.mapping)])
            fake_it = json.loads(self.cli("test", *command("订单")))["receipt"]
            mislabeled = [fake_it if value == it else value for value in finish]
            self.assertIn("expected integration test source", self.cli(
                *mislabeled, "--negative", negative["订单"], "--negative", negative["计价"],
                "--negative", wrong_suite, data=body, code=2))
            for module in order:
                self.assertIn("unresolved active checks", self.cli(
                    *finish, "--negative", price, "--negative", negative[module], data=body, code=2))
            self.assertIn("wrong module", self.cli(
                *finish, "--negative", negative["订单"], "--negative", borrowed, data=body, code=2))
        finish.extend(["--negative", negative[order[0]], "--negative", negative[order[1]]])
        if not handoff:
            self.assertIn("unresolved active checks", self.cli(*finish, data=body, code=2))
            self.assertRegex(self.cli(*finish, "--negative", wrong_suite, data=body, code=2), r"integration|8\.4")
        else:
            override = self.project.write("build/override.json", json.dumps({"cases": {"订单-IT-001": [ENTRY, TARGET]}}))
            self.assertIn("conflicts with reviewed handoff for 订单-IT-001",
                          self.cli(*finish, "--negative", price, "--map", override, data=body, code=2))
            self.assertFalse((self.root/"build/tests/runs"/session/"artifacts/closed.json").exists())
            # A redundant entry must not discard either module's existing unit bindings.
            override.write_text(json.dumps({"cases": {"订单-IT-001": [ENTRY]}}))
            finish.extend(["--map", str(override)])
        result = json.loads(self.cli(*finish, "--negative", price, data=body))
        self.assertEqual(result["active"]["dispositions"], {"variant": 3})
        self.assertEqual(result["negative_checks"], 3)
        draft = (self.root/result["draft"]).read_text()
        self.project.fixture.report.write_text(draft)
        for path in self.designs.values():
            complete(path, self.dates if handoff else None)
        summary = json.loads(self.cli("check", session).splitlines()[0])
        self.assertEqual(summary["evidence"]["rows"], {"A": {"PASS": 2}, "B": {"PASS": 1}})
        self.assertEqual(summary["active"], result["active"])
        self.assertFalse(summary["status_gaps"])
        if handoff:
            path = self.designs["订单"]
            original = path.read_text()
            dates = self.dates["订单-IT-001"]
            for replacement in ("2099-01-01", "自测日期未知"):
                path.write_text(original.replace(f"({dates})", f"({replacement})"))
                gaps = json.loads(self.cli("check", session, code=1).splitlines()[0])["status_gaps"]
                self.assertIn("订单-IT-001", {g["case"] for g in gaps})
            path.write_text(original)
        self.assertIn("](../design-doc/订单/index.md#10-验收标准) | `订单-IT-001` PASS | PASS", draft)
        for module in order:
            self.assertIn(f"`tests/{module}/unit/test_order.py` | `{TARGET}` | PASS", draft)
        self.assertIn(f"`tests/订单/integration/test_entry.py` | `{ENTRY}` | PASS", draft)


if __name__ == "__main__":
    unittest.main()
