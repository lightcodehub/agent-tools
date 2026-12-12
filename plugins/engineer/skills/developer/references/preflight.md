# 项目盘点与交付预检

在消费项目根运行，`run` 指向当前角色实际的 `scripts/run`。命令只读项目并输出 JSON，不运行项目脚本、不改索引、不创建测试目录。禁止安装时保留 `--no-install`。盘点仅需标准库，交付预检还需模板检查环境。

## 实施前盘点

```sh
sh "$run" --no-install preflight.py --root . --plan
sh "$run" --no-install preflight.py --root . --plan --file src/orders/create.py --file tests/orders/unit/test_create.py
```

无 `--file` 时按工作树差异估计范围。按项目相对路径重复传入计划修改的文件，可包含尚未创建的文件。盘点不申请开发授权。结合原始需求、设计、真实调用方和失败后果复核以下线索。

- `stacks`、`configs`、`test_entries`、`test_examples` 根据文件名与常见配置推测语言和测试入口。按项目实际命令与总设计 §5.2 核实配置、收集范围、运行时、数据与集成依赖。不直接执行探测到的脚本。
- `git` 区分已暂存、未暂存、未跟踪、删除、冲突与同一文件部分暂存。改名按删除和新增核对。`scope` 列出请求文件、实际变更、检查范围、请求外差异和可能涉及的模块。无 Git 时仅按现有文件盘点，另以原始基线和文件校验值核实增删。
- `risk` 给出路径线索、建议等级和优先检查项。小修先测最小反例，常规变更覆盖模块边界，跨模块变更追踪真实装配和调用链，高风险变更核实失败时序、状态保留与恢复。即使只改一行，涉及权限、数据迁移、删除、并发或取消等行为也按真实风险加深验证。建议只影响顺序与深度，不缩小约定的完整回归、适用集成或独立验收范围。

## 交付预检

```sh
sh "$run" --no-install preflight.py --root . --receipt "$receipt"
sh "$run" --no-install preflight.py --root . --docs-only
sh "$run" --no-install preflight.py --root . --review-only --file src/orders/create.py
```

- 默认检查当前工作树。可重复传 `--receipt`，指向本轮 developer 正常自测产生的 `build/tests/runs/{run-id}/artifacts/receipt.json`。有实现、测试、配置或未识别的输入变更时须核对同版回执。不能用旧版、负向、失败或 validator 回执代替。仅文档可显式用 `--docs-only`，混入其他输入会报错。其他工具产生的证据按原约定人工复核，说明未由本工具核实的项目。
- 声明交付清单时逐文件传 `--file`，工具合并全部工作树差异，另列清单外变更并提示核对。不要把他人改动纳入自己的交付。没有工作树差异时提供约定的文件清单，另查提交基线、删除项及历史。仅局部复核用 `--review-only`，可选文件，无须执行回执。全局 Git、测试布局和最终设计检查仍会显示既有问题，按实际归属处理。
- `candidate` 标识当前受测工作树，索引、提交或 PR 合并候选需另行核实。特别核查部分暂存、遗漏新增文件、忽略的外部依赖、链接与同一文件的未暂存修复。候选变化后按原范围补验。最终设计经[模板检查](document-gate.md)核对，报告另由 validator 联检。
- 对照[测试管理](test-management.md)核实 `tests`、`documents`、`receipts`、`issues` 和 `review`。逐文件核对用途、后缀、命名、辅助源码调用、数据嵌入、文档与断言缺口。工具检查根忽略规则、探针、现有测试产物和索引，另检查计划写入路径。按设计逐实例核对回执与原始证据，单次成功不能证明完整回归。

退出码 0 表示已完成盘点或未检出所查范围内的明确问题，1 表示有待处理的 `issues`，2 表示参数或运行条件受阻。任何结果均不授予实施、技术验收通过或提交权限。
