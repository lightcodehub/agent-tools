# validator

审查已有实现与测试是否符合设计。正式验收会执行验证并给出报告和技术结论。只需要就地复核时，明确指定范围，结果在会话中交付。

```text
/inspector:validator 按 design-doc/orders/index.md 验收订单查询
/inspector:validator 提交前只复核暂存区，确认新增文件和测试齐全
/inspector:validator 只复核订单查询的错误处理，不作正式验收
```

从设计或开发阶段[交验](references/delivery.md#跨角色交接)时，已隔离的 validator 直接核验并将结果交回原对话。仅做复核时不派生、不写报告。

审查 PR 时提供比较基线和候选版本。只要求评审时不写报告或验收状态。正式交验会在同一版本核对变更覆盖、设计契约、实际测试和报告证据。

```text
/inspector:validator 只评审本地 main 到 feature/orders 的完整变更，不执行测试
/inspector:validator 验收自 HEAD 起的整份工作树改动，包括未跟踪的新文件
```

[分批审查与复验](references/change-review.md)使用 Python 3.9+ 和 Git，本地读取差异，无需接入托管平台或外部评审服务。工具不可用时保留同等覆盖证据及未核实范围。

完整自动核查另需 designer 提供设计底表。`markdown-it-py` 由[共享工具环境](../../README.md#python-工具环境)准备。复验时提供上轮对账文件、指纹及原始发现，不能用新的首验跳过历史问题。

每次交付按[标准模板检查](references/document-gate.md)核对最终文件。报告及状态回写后须联检，模板、代码和执行证据分别判断。

[项目环境和风险盘点](references/preflight.md)仅用于定位。可按[测试执行器](references/test-run.md)记录实际结果，按[交接规则](references/handoff.md)核对候选。独立验收支持[报告草稿](references/report-draft.md)。

整体工作树首验先用[统一入口](references/verify.md)，按阶段取证、执行和核准报告。按[主动反例](references/verify.md#验证与对照)逐项核实适用的故障保护。不同功能和依赖行的同类风险分开核查。同批独立的 unittest 负向副本可选择双路执行。正常与负向同名测试须核实来源，跨模块调用由真实使用方的集成测试验证。历史回执在 C 表单列，同版开发自测回执可核实 §8 日期。读完草稿预览后可按原文和渲染变化读回，最终仍全量核验证据和状态，并逐项核对正式报告的执行信息、测试明细、历史与负向结果、审查发现和验收标准。分项验收用[合并取证](references/contract-review.md#取证步骤)一次查看交接、短编号清单和文档渲染。大项目先看摘要再按文件补读。独立执行后用[草稿工具](references/report-draft.md)复用已核实的用例映射，最终以本轮实跑证据和独立判定为准。
