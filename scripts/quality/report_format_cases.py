"""Template regression cases, using synthetic in-memory reports only."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "plugins/inspector/skills/validator/assets"
sys.path.insert(0, str(ROOT / "shared/scripts"))
from report_format import check_report
from table_headers import parse_markdown
sys.path.insert(0, str(ASSETS.parent / "scripts"))
from report_consistency import differences


def table(header, *rows):
    return "\n".join(f"| {line} |" for line in (header, " | ".join(["---"] * len(header.split(" | "))), *rows))


def fields(labels, **values):
    return "\n".join(f"- {key}：{values.get(key, '已核实')}" for key in labels.split("/"))


DOC = "[总体设计](../design-doc/index.md)"
MODULE = "[订单](../design-doc/订单/index.md)"
INFO = "项目 | 内容"
E_FIELDS = ("原需求核对/独立反例与风险/审查范围与基线/设计、调用与断言/审查完成情况/文档核验/"
            "架构粒度/跨模块契约与验证边界/功能覆盖与粒度/公共代码规范")
F_FIELDS = "技术验收结论/结论依据/文档交付/范围外历史问题/状态回写/后续处理"
DETAIL = "用例编号 | 测试用例 | 类型 | 测试文件 | 测试名称 | 结果 | 耗时 | 备注"
SUMMARY = "模块 | 总数 | 通过 | 失败 | 跳过 | 未实现 | 未运行 | 状态"


def suite(letter, category, code):
    status = category + "状态"
    detail_fields = "用例定义/测试文件/模块状态"
    prefix = []
    fifth = "### A.5 覆盖率\n\n本轮未启用覆盖率。"
    if letter == "B":
        prefix.append("盘点范围 | 全部")
        detail_fields += "/参与模块/真实调用范围/Mock 边界/运行条件"
        fifth = "### B.5 运行边界核验\n\n" + table("检查项 | 实际情况及证据", "项目内真实协作 | 订单",
                                                    "Mock 边界 | 无", "运行条件 | 齐备", "未满足条件 | 无")
    return "\n\n".join((
        f"## {letter}. {category}测试",
        f"### {letter}.0 {category}执行信息",
        table(INFO, "项目名称 | 订单", "设计文档 | "+DOC, "测试日期 | 2026-12-10 12:00:00 +08:00",
              "执行者 | `inspector:validator`", "本次实施范围 | 全项目", *prefix, "计划测试范围 | 全部",
              "实际测试范围 | 订单", "执行情况 | 已完成", "用例盘点 | 完整", f"{status} | PASS",
              "测试框架 | unittest", "运行环境 | Python 3.11", "测试命令 | 见下表", "源码版本 | main", "总执行时间 | 3 秒"),
        table("命令 | 工作目录 | 测试类别 | 测试范围 | 退出码 | 执行结果与归因",
              f"`python3 -m unittest` | `/tmp/project` | {code} | 订单 | 0 | 完成"),
        table("测试范围 | 尝试次数 | 先前失败摘要 | 最终执行记录", "无 | — | — | —"),
        f"### {letter}.1 执行摘要",
        table("指标 | 数量", "模块数 | 1", "测试实例数 | 1", "通过 | 1", "失败 | 0", "跳过 | 0",
              "未实现 | 0", "未运行 | 0", "通过率 | 100%"),
        f"### {letter}.2 模块汇总",
        table(SUMMARY, f"{MODULE} | 1 | 1 | 0 | 0 | 0 | 0 | PASS"),
        f"### {letter}.3 测试结果", f"#### {letter}.3.1 订单",
        fields(detail_fields, 用例定义=f"[订单](../design-doc/订单/index.md#cases-{code})",
               测试文件="`test_order.py`", 模块状态="`PASS`"),
        table(DETAIL, f"`订单-{code}-001` | 付款 | 正常 | `test_order.py` | `test_pay` | PASS | 2 ms | —"),
        f"### {letter}.4 失败详情", "无。", fifth, f"### {letter}.6 结论",
        fields(f"{status}/本次{category}验证结论/阻塞问题/跳过用例/未实现用例/未运行用例/盘点缺失范围",
               **{status: "`PASS`"}),
    ))


def report(integration=False):
    sections = ["# 测试报告", "## 报告信息",
                table(INFO, "项目名称 | 订单", "设计文档 | "+DOC, "执行时间与环境 | 2026-12-10 12:00:00 +08:00",
                      "执行者 | `inspector:validator`", "项目根目录 | `/tmp/project`", "本轮 run-id | `run-1`",
                      "测试命令与耗时 | 见 A.0", "源码版本 | main", "本次实施范围 | 全项目", "单元状态 | PASS",
                      "集成状态 | "+("PASS" if integration else "不适用，已确认无集成"), "技术验收 | PASS",
                      "验证执行上下文 | 独立会话", "数据位置 | 内存", "产物位置 | `build/tests/runs/run-1/artifacts/`", "数据集 | 无"),
                suite("A", "单元", "UT")]
    if integration:
        sections.append(suite("B", "集成", "IT"))
    return "\n\n".join((*sections,
                         "## C. 历史与负向验证（不计入本轮正常统计）",
                         table("类别 | 验证范围与源码版本 | 命令与预期 | 实际结果及最小诊断摘要 | 限制", "无 | — | — | — | —"),
                         "## D. 资源、文件与验证限制",
                         table("检查项 | 实际结果", "前置条件与替身 | 无", "数据隔离 | 内存", "位置例外 | 无", "资源清理 | 完成",
                               "产物保留 | 至验收后", "源码准入 | 已核对", "Git 忽略与索引 | 已核对", "拟提交内容 | 无",
                               "文档一致性 | 已核对", "验证限制 | 无"),
                         "## E. 代码与测试审查", fields(E_FIELDS, 审查完成情况="首验通过"),
                         table("问题 | 严重程度 | 触发条件 | 要求与影响 | 是否阻断 | 处理与复核", "无 | — | — | — | — | —"),
                         "## F. 本次技术验收",
                         table("验收项 | 验证方法与证据 | 结果 | 未满足项 | 责任归属",
                               "[付款](../design-doc/订单/index.md#accept) | 见明细 | PASS | 无 | —"),
                         fields(F_FIELDS, 技术验收结论="本次为 `PASS`")))+"\n"


def replace_part(text, start, end, value):
    return text[:text.index(start)] + value + "\n\n" + text[text.index(end):]


def issues(text):
    return check_report(text, parse_markdown(text), ASSETS)


class SealedEvidence(unittest.TestCase):
    def test_run_and_test_facts_cannot_move_or_change(self):
        original = report(True)
        for section, before, after in (
                ("报告信息", "run-1", "run-2"),
                ("报告信息", "源码版本 | main", "源码版本 | other"),
                ("报告信息", "12:00:00", "12:00:01"),
                ("A", "python3 -m unittest", "python3 -m unittest tests.other"),
                ("A", "UT | 订单 | 0", "UT | 订单 | 9"),
                ("A", "订单-UT-001", "订单-UT-002"),
                ("A", "test_order.py\x60 | \x60test_pay", "other.py\x60 | \x60test_pay"),
                ("A", "test_pay", "test_cancel"),
                ("B", "IT | 订单 | 0", "UT | 订单 | 0"),
                ("B", "订单-IT-001", "订单-UT-001"),
                ("B", "真实调用范围：已核实", "真实调用范围：无"),
                ("B", "项目内真实协作 | 订单", "项目内真实协作 | 无")):
            with self.subTest(section=section, before=before):
                problem, = differences(original, original.replace(before, after, 1))
                self.assertIn(section, problem["rule"])
                self.assertEqual(problem["line"], original[:original.index(before)].count("\n")+1)

    def test_manual_results_decisions_and_counters(self):
        original = (report().replace("无 | — | — | — | — |\n", "手工 | main | 重试 | PASS | 本地 |\n", 1)
                    .replace("无 | — | — | — | — | —", "F1 | 低 | 支付 | 排版 | 否 | 已复核")
                    .replace("首验通过", "首验。阻断 0 项。主动核查 8 项，受控故障检出覆盖 8 项。"))
        for section, before, after in (
                ("C", "PASS | 本地", "FAIL | 本地"),
                ("E", "阻断 0", "阻断 1"),
                ("E", "检出覆盖 8", "检出覆盖 0"),
                ("E", "支付 | 排版", "退款 | 排版"),
                ("E", "支付 | 排版", "支付 | 调用失败"),
                ("E", "已复核", "尚未复核"),
                ("F", "付款](", "退款]("),
                ("F", "PASS | 无 | —", "PASS | 未生效 | 开发")):
            with self.subTest(before=before):
                problem, = differences(original, original.replace(before, after, 1))
                self.assertIn(section, problem["rule"])

    def test_formatting_and_narrative_corrections(self):
        original = report(True)
        after = (original.replace("已核实", "已核实。", 1)
                 .replace("技术验收结论：本次为", "技术验收结论：本轮为")
                 .replace(" | main |\n| 总执行时间", " | 同报告信息 |\n| 总执行时间")
                 .replace("\x60test_pay\x60", "**test_pay**"))
        self.assertEqual(differences(original, after), [])

    def test_scope_conclusions_and_limitations_stay_bound_to_review(self):
        original = report(True)
        for section, old, new in (
                ("报告信息", "本次实施范围 | 全项目", "本次实施范围 | 仅文档"),
                ("报告信息", "验证执行上下文 | 独立会话", "验证执行上下文 | 未独立执行"),
                ("报告信息", "数据位置 | 内存", "数据位置 | /tmp/project"),
                ("A", "本次单元验证结论：已核实", "本次单元验证结论：0 个通过，1 个失败"),
                ("A", "跳过用例：已核实", "跳过用例：订单-UT-001"),
                ("B", "本次集成验证结论：已核实", "本次集成验证结论：未执行"),
                ("D", "Git 忽略与索引 | 已核对", "Git 忽略与索引 | 已跟踪原始记录"),
                ("D", "验证限制 | 无", "验证限制 | 订单模块未执行"),
                ("F", "结论依据：已核实", "结论依据：全部失败"),
                ("F", "状态回写：已核实", "状态回写：未回写")):
            with self.subTest(old=old):
                problem, = differences(original, original.replace(old, new, 1))
                self.assertIn(section, problem["rule"])
                self.assertEqual(problem["line"], original[:original.index(old)].count("\n")+1)

    def test_manual_proof_and_links_cannot_be_substituted(self):
        for prefix in ("", "`订单-UT-001` PASS，"):
            with self.subTest(prefix=prefix):
                evidence = prefix+"检查[实现](../order.py#L1)，金额单位为元。"
                original = report().replace("见明细", evidence)
                for before, after in (("单位为元", "单位为分"), ("#L1", "#L2"), (evidence, prefix+"无。")):
                    problem, = differences(original, original.replace(before, after))
                    self.assertIn("F", problem["rule"])
                polished = evidence.replace("金额单位为元。", "金额单位为**元**")
                self.assertEqual(differences(original, original.replace(evidence, polished)), [])


class Format(unittest.TestCase):
    def test_review_cannot_declare_a_current_finding_and_report_none(self):
        def note(value):
            return report().replace("公共代码规范：已核实", "公共代码规范："+value)

        for value in ("说明文字超出建议行宽，属非阻断排版问题。", "存在 1 个非阻断的格式问题。",
                      "本次非阻断问题 1 项。", "发现一处行宽问题。", "历史缺陷已修复，本轮发现一个新问题。",
                      "本轮发现两项缺陷。", "未发现阻断问题，但有普通问题。", "这是**非阻断问题**，已记录问题。"):
            with self.subTest(value=value):
                self.bad(note(value), "发现与问题表矛盾")
        for value in ("未发现问题。", "本轮无非阻断问题，阻断 0 项。", "不存在排版问题。",
                      "本轮未发现问题，所有问题场景均已覆盖。", "已避免出现上述问题。",
                      "若发现问题，请核对调用入口。", "没有发现阻断缺陷。", "可能存在问题，尚未确认。",
                      "历史上发现 1 项缺陷，已修复。", "旧项已关闭。该处不属于阻断问题。"):
            with self.subTest(value=value):
                self.assertEqual(issues(note(value)), [])
        self.bad(note("本轮未发现问题。").replace("无 | — | — | — | — | —", "F1 | 低 | 键 | 排版 | 否 | 已复核"),
                 "发现与问题表矛盾")

    def bad(self, text, rule):
        findings = issues(text)
        self.assertTrue(any(rule in x["rule"] for x in findings), findings)
        self.assertTrue(all(x["line"] >= 1 and x["detail"] for x in findings))

    def test_complete_and_unavailable_parser(self):
        self.assertEqual(issues(report()), [])
        self.assertEqual(issues(report(True)), [])
        self.assertTrue(check_report(report(), None, ASSETS))

    def test_execution_time_and_identity(self):
        text = report()
        original = "2026-12-10 12:00:00 +08:00"
        for wrong in ("2026-02-29 12:00:00 +08:00", "2026-12-10 25:20:30Z", "2026-12-10 12:00:00"):
            self.bad(text.replace(original, wrong), "时间格式")
        for good in ("2024-02-29T12:00:00Z", "2026-12-10 12:00:00.123 Asia/Shanghai"):
            self.assertEqual(issues(text.replace(original, good)), [])
        self.bad(text.replace("inspector:validator", "developer", 1), "执行者错误")

    def test_heading_sequence_and_conditions(self):
        ref = report()
        self.bad("---\nname: bad\n---\n"+ref, "首行")
        for bad in (ref.replace("### A.5 覆盖率", "## A.5 覆盖率"),
                    ref.replace("不适用，已确认无集成", "INCOMPLETE"),
                    ref.replace("### A.2 模块汇总", "### A.2 模块汇总\n\n### A.2 模块汇总"),
                    ref.replace("## 报告信息", "> ## 报告信息"),
                    ref.replace("### A.1 执行摘要", "~~~md\n### A.1 执行摘要\n~~~"),
                    ref.replace("### A.4 失败详情", "<!-- ### A.4 失败详情 -->"),
                    report(True).replace("集成状态 | PASS", "集成状态 | 不适用", 1)):
            self.bad(bad, "报告章节")

    def test_rows_tables_and_position(self):
        ref = report()
        self.bad(ref.replace("源码版本 |", "代码版本 |"), "固定行")
        self.bad(ref.replace("| 文档一致性 | 已核对 |\n", ""), "固定行")
        self.bad(report(True).replace("项目内真实协作 |", "真实 |"), "固定行")
        for row in ("工作目录", "尝试次数", "触发条件", "验证范围与源码版本", "执行结果与归因", "验证方法与证据"):
            self.bad(ref.replace(f"| {row} |", "| 列 |"), "表头")
        moved = ref.replace("### A.1 执行摘要", "").replace("| 测试范围 | 尝试次数", "### A.1 执行摘要\n\n| 测试范围 | 尝试次数")
        self.bad(moved, "表格数量")
        self.bad(ref.replace("#### A.3.1 订单", "#### A.3.1 其他"), "分组不符")
        self.bad(ref.replace("#### A.3.1 订单", "#### A.3.2 订单"), "模块标题")
        self.bad(ref.replace("本轮未启用覆盖率。", "完成。"), "覆盖率")

    def test_prose_cannot_replace_mandatory_labels(self):
        ref = report(True)
        for field in ("原需求核对", "测试文件", "Mock 边界", "本次单元验证结论", "范围外历史问题"):
            self.bad(ref.replace("- "+field+"：", "> "+field+"："), "列表字段")
        self.bad(ref.replace("- 原需求核对：已核实", "- 原需求核对："), "字段为空")
        self.bad(ref.replace("- 审查完成情况：首验通过", "- 审查完成情况：复验通过"), "列表字段")
        recheck = ref.replace("- 审查范围与基线", "- 复验范围：本次变更\n- 审查范围与基线")
        self.assertEqual(issues(recheck.replace("首验通过", "复验通过")), [])
        self.assertEqual(issues(ref.replace("原需求核对：", "**原需求核对** ").replace("后续处理：", "后续处理: ")), [])

    def test_states(self):
        ref = report()
        self.bad(ref.replace("单元状态 | PASS", "单元状态 | INCOMPLETE", 1), "状态不一致")
        self.bad(ref.replace("本次为 `PASS`", "本次为 FAIL"), "状态不一致")
        self.bad(ref.replace("本次为 `PASS`", "PASS / FAIL"), "状态无效")
        self.bad(ref.replace("PASS | 无 | —", "FAIL | 无 | —"), "验收结果不一致")
        for value in ("未执行 | PASS | 无 | —", "见明细 | PASS | 重试无效 | —", "见明细 | PASS | 无 | 开发"):
            self.bad(ref.replace("见明细 | PASS | 无 | —", value), "验收结果不一致")
        self.assertEqual(issues(ref.replace("见明细", "可选检查未执行，必测均通过")), [])
        for value in ("最低版本实跑失败。", "最低版本未执行该项检查。", "无证据。", "—"):
            self.bad(ref.replace("见明细", value), "验收结果不一致")
        for value in ("若运行失败，请重试。", "历史检查失败，本次已通过。", "验证失败后重试，符合预期。"):
            self.assertEqual(issues(ref.replace("见明细", value)), [])
        self.bad(ref.replace("PASS | 2 ms", "跳过 | 2 ms"), "用例结果无效")
        self.bad(ref.replace("PASS | 2 ms", "SKIPPED | 2 ms"), "模块状态与实例")
        self.bad(ref.replace("无 | — | — | — | — | —", "发现 | 高 | 键 | 重复 | 是 | 修复"), "阻断项")

    def test_missing_evidence_is_not_a_prohibited_business_action(self):
        for value in ("FAIL", "无。", "未检查，无法确认。", "本轮未执行检查。", "未核对。",
                      "**FAIL**", "[无。](../source.py)", "INCOMPLETE", "尚未确认，验收未通过。"):
            with self.subTest(value=value):
                self.bad(report().replace("见明细", value), "验收结果不一致")
        for value in ("已核实源码第 1 行仅声明常量，确认扣款操作未执行。",
                      "通过测试，确认扣款未执行。", "断言验证退款被拒绝，回调未运行。",
                      "检查后确认，错误输入没有触发扣款。"):
            with self.subTest(value=value):
                self.assertEqual(issues(report().replace("见明细", value)), [])

    def test_incomplete_and_no_modules(self):
        ref = report().replace("PASS", "INCOMPLETE").replace("用例盘点 | 完整", "用例盘点 | 不完整，收集受阻")
        ref = ref.replace("执行情况 | 已完成", "执行情况 | 未启动").replace("通过 | 1", "通过 | 0（已知）")
        ref = ref.replace("测试实例数 | 1", "测试实例数 | 未知").replace("通过率 | 100%", "通过率 | 未知")
        ref = ref.replace("模块数 | 1", "模块数 | 未知").replace("INCOMPLETE | 无 | —", "INCOMPLETE | 未运行 | 测试方")
        missing = replace_part(ref, "| 模块 | 总数", "### A.4", "模块未知，收集受阻。\n\n### A.3 测试结果\n\n模块未知，无法枚举。")
        self.assertEqual(issues(missing), [])
        self.bad(missing.replace("模块未知，收集受阻。", "模块未知"), "表头")
        self.bad(missing.replace("测试实例数 | 未知", "测试实例数 | 0"), "盘点不完整")
        self.bad(ref.replace("用例盘点 | 不完整，收集受阻", "用例盘点 | 完整"), "用例结果无效")

    def test_actual_failure_and_execution_error(self):
        ref = report().replace("PASS", "FAIL").replace("FAIL | 无 | —", "FAIL | 付款结果错误 | 开发")
        self.bad(ref, "失败详情缺失")
        failure = fields("测试文件/测试名称/失败位置/错误摘要/预期结果/实际结果/建议处理")
        ref = ref.replace("\n无。\n", "\n#### `订单-UT-001`\n\n"+failure+"\n")
        self.assertEqual(issues(ref), [])
        self.bad(ref.replace("- 实际结果：已核实\n", ""), "列表字段")
        err = replace_part(ref, "#### `订单-UT-001`", "### A.5",
                           "#### 执行错误\n\n- 命令：test\n- 退出码：2\n- 原因：收集失败")
        self.assertEqual(issues(err), [])


if __name__ == "__main__":
    unittest.main()
