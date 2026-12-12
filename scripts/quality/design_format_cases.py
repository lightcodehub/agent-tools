"""In-memory positive and negative checks for rendered design-body structure."""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "shared/assets"
sys.path.insert(0, str(ROOT / "shared/scripts"))
from design_format import check_design
from table_headers import parse_markdown


def filled(kind):
    """Exercise every conditional template section, replacing the illustrative values."""
    text = (ASSETS/(kind+".md")).read_text(encoding="utf-8")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub("（按需(?:出现)?）", "", text)
    if kind == "design-module":
        text = text[:text.index("### 功能索引")] + text[text.index('<a id="{功能语义锚点}">'):]
    for key, replacement in {
        "module": "orders", "功能名称": "创建订单", "真实函数或方法签名": "create(total: int)",
        "参数名": "total", "声明类型": "int", "功能语义锚点": "create", "方法一锚点": "create-api",
        "实际功能或共享规则的锚点": "create", "正常/边界/异常": "边界", "是/否": "是"
    }.items():
        text = text.replace("{"+key+"}", replacement)
    text = re.sub(r"\{是或否[^}]*\}", "是", text)
    text = re.sub(r"\{按验收对象[^}]*\}", "⏳ 待实现", text)
    text = re.sub(r"\{[^{}]+\}", "示例", text)
    text = text.replace("METHOD /path", "POST /orders")
    text = text.replace("#### 验证关联\n\n示例", "#### 验证关联\n\n`orders-UT-001`")
    return text


def without(text, start, end=None, replacement=""):
    left = text.index(start)
    right = text.index(end, left+len(start)) if end else len(text)
    return text[:left] + replacement + text[right:]


class DesignFormat(unittest.TestCase):
    def check(self, text, kind="design-module", want=None):
        actual = check_design(text, parse_markdown(text), ASSETS, kind)
        if want:
            self.assertTrue(any(want in item["rule"] or want in item["detail"] for item in actual), actual)
            self.assertTrue(all(1 <= x["line"] <= len(text.splitlines()) for x in actual))
        else:
            self.assertEqual(actual, [])

    def test_shipped_shapes(self):
        for kind in ("design-index", "design-module", "api-module", "api-service", "visual-spec"):
            with self.subTest(kind=kind):
                self.check(filled(kind), kind)

    def test_required_heading_order_duplicates_and_wrong_depth(self):
        index = filled("design-index")
        for bad in (index.replace("## 4. 项目约束", "## 4. 项目要求"),
                    index.replace("### 2.1 整体实现思路", "#### 2.1 整体实现思路"),
                    without(index, "### 3.4", "## 4."),
                    index.replace("## 4. 项目约束", "## 4. 项目约束\n\n## 4. 项目约束"),
                    index.replace("### 2.2 主要处理链路", "### 2.1 整体实现思路")):
            self.check(bad, "design-index", "章节")

    def test_index_fixed_rows_and_flexible_endings(self):
        index = filled("design-index")
        for field in ("运行与数据管理", "规范报告", "注释与接口说明", "根目录与运行入口"):
            self.check(index.replace("| "+field+" |", "| 丢失 |"), "design-index", "固定项目")
        self.check(without(index, "### 6.1", "### 6.2", "### 6.1 风险与应对\n\n无风险。\n\n"),
                   "design-index")
        self.check(without(index, "### 6.2", replacement="### 6.2 跨模块未决问题\n\n无跨模块未决问题。"),
                   "design-index")
        self.check(without(index, "### 6.2", replacement="### 6.2 跨模块未决问题\n\n待定。"),
                   "design-index", "缺少模板表格")
        self.check(index.replace("```mermaid", "```text"), "design-index", "缺少依赖图")

    def test_bold_fields_cannot_be_faked_by_inline_code_or_notes(self):
        module = filled("design-module")
        for label in ("目的与触发", "前置条件与输入", "处理规则", "结果与副作用", "失败行为", "参数", "数据准备"):
            for fake in ("`**%s**`", "> **%s**", "<!-- **%s**: 内容 -->", "~~**%s**~~"):
                with self.subTest(label=label, fake=fake):
                    self.check(module.replace("**"+label+"**", fake % label), want="设计字段缺失")
        self.check(module.replace("**目的与触发**: 示例", "**目的与触发**:"), want="字段缺少内容")
        self.check(module.replace("**失败行为**", "**处理规则**"), want="字段重复或错序")
        self.check(module.replace("**简介**: ", "**简介**　").replace("**参数**:", "**参数**："))

    def test_feature_index_and_sibling_boundaries(self):
        module = filled("design-module")
        self.check(module.replace("#### 行为规则", "##### 行为规则"), want="功能末尾")
        self.check(module.replace("### 3.1 创建订单", "### 3.2 创建订单"), want="功能编号")
        self.check(module.replace("#### 验证关联", "#### 验证关联\n\n\n#### 验证关联"), want="功能末尾")
        self.check(module.replace("#### `create(total: int)`", "#### create(total: int)"), want="接口标题")
        feature = module[module.index("### 3.1"):module.index("## 4.")]
        second = feature.replace("3.1 创建订单", "3.2 修改订单").replace("create", "change")
        multi = module.replace("## 4.", second+"## 4.")
        self.check(multi, want="功能索引")
        index = """### 功能索引

| 功能 | API 定义 |
| --- | --- |
| [创建](#create) | [创建入口](#create-api) |
| [修改](#change) | [修改入口](#change-api) |

"""
        self.check(multi.replace("### 3.1", index+"### 3.1"))
        self.check(module.replace("### 3.1", index+"### 3.1"), want="功能索引")

    def test_no_parameter_and_api_table_position(self):
        module = filled("design-module")
        no_args = without(module.replace("create(total: int)", "create()"), "**参数**:", "**返回**:",
                          "**参数**: 无。\n\n")
        self.check(no_args)
        self.check(no_args.replace("create()", "create(total)"), want="签名参数缺失")
        self.check(no_args.replace("**参数**: 无。", "**参数**: total。"), want="缺少接口表格")
        self.check(module.replace("| 参数 | 类型 |", "| 类型 | 参数 |"), want="表头不符")

    def test_table_ownership_and_required_references(self):
        module = filled("design-module")
        self.check(module.replace("[项目测试约定](../index.md#52-测试约定)", "总 §5.2"), want="缺少公共测试约定")
        secondary = module.replace("| 1 | 示例 | 示例 | 示例 |", "| 1 | 计算 | 无 | `orders-UT-001` |")
        self.check(secondary, want="实施内容定位")
        self.check(secondary.replace("| 计算 |", "| [计算](#create) |"))
        table = "| 调用方 | 调用约束 |\n| --- | --- |\n| 订单 | 只读 |\n\n"
        self.check(module.replace("## 8. 测试设计", table + "## 8. 测试设计"), want="位置错误")
        self.check(module.replace("## 8. 测试设计",
                                  table.replace("调用方 | 调用约束", "原状态 | 目标状态") + "## 8. 测试设计"))
        self.check(filled("design-index").replace("tests/test-report.md", "abc.md"),
                   "design-index", "规范报告路径")

    def test_simple_module_and_grouped_case_rows(self):
        module = filled("design-module")
        module = without(module, "### 1.1", "## 2.")
        module = without(module, "### 2.1", "## 3.", "本模块只维护内存状态。\n\n")
        module = without(module, "## 4.", "## 7.")
        module = without(module, "### 8.4", "## 9.")
        module = without(module, "## 11.", replacement="## 11. 未决问题\n\n无影响实施的未决问题。")
        self.check(module)
        group = "| | [创建](#create) | | | | |\n"
        self.check(module.replace("| `orders-UT-001`", group+"| `orders-UT-001`"))
        self.check(module.replace("| `orders-UT-001`", group+group+"| `orders-UT-001`"), want="组头无效")

    def test_case_types_status_dates(self):
        module = filled("design-module")
        for bad in ("✅ 已完成", "✅ 已完成 (2026-02-29)", "已通过", "PASS"):
            self.check(module.replace("⏳ 待实现 |", bad+" |", 1), want="状态或完成日期")
        for good in ("✅ 已完成 (2024-02-29)", "✅ 已完成 (自测日期未知)", "🔄 待迭代", "🧪 待测试"):
            self.check(module.replace("⏳ 待实现 |", good+" |", 1))
        self.check(module.replace("orders-UT-001", "orders-IT-001"), want="用例编号不符")
        self.check(module.replace("| 边界 |", "| 其他 |"), want="用例类型不符")
        self.check(module.replace("| 边界 |", "| 正常/边界 |"))

    def test_conditional_and_service_templates(self):
        module = filled("design-module")
        self.check(without(module, "### 表关系", "### 表结构"))
        self.check(module.replace("### 界面与状态", "### 界面"), want="章节")
        api = filled("api-module")
        self.check(api.replace("**请求参数**:", "**返回**:"), "api-module", "字段")
        self.check(api.replace("| 位置 | 类型 |", "| 类型 | 位置 |"), "api-module", "表头不符")
        self.check(without(api, "**请求参数**:", "**错误码**:",
                           "**请求参数**: 无。\n\n**返回**: 无返回值。\n\n"), "api-module")
        self.check(filled("api-service").replace("**认证方式**", "认证方式"), "api-service", "设计字段缺失")
        visual = filled("visual-spec")
        self.check(without(visual,"## 字体"), "visual-spec")
        self.check(visual.replace("| 色名 | 色值 |", "| 色名 | 数值 |"), "visual-spec", "表头不符")
        self.check(visual.replace("**设计依据**","设计依据"), "visual-spec", "设计字段缺失")


if __name__ == "__main__":
    unittest.main()
