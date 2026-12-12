# 从独立执行回执起草报告

仅正式验收且获准暂存时，用本角色启动器从三份模板组装一次。可沿用本轮审查的 `artifacts/` 目录和已核对的交接索引。仅复核时不创建报告。

```sh
sh "$run" --no-install report_draft.py --root . --ut "$ut_receipt" --map "$handoff" --no-it --output "$artifacts/report-draft.md"
sh "$run" --no-install report_draft.py --root . --ut "$ut_receipt" --it "$it_receipt" --map "$mapping"
sh "$run" --no-install report_draft.py --root . --ut "$ut_receipt" --map "$handoff" --no-it --facts "$artifacts/facts.json" --output "$artifacts/reviewed.md"
```

- `--output` 仅在已有、获准且受 Git 忽略的 `build/tests/runs/{run-id}/artifacts/` 下新建一个 `.md` 文件，拒绝覆盖及符号链接。标准输出的 JSON 按节列出待核、未知和未完成的行号范围（`pending_lines`），以及未关联实例数、缺少匹配的设计用例数和前十个编号。按行定位补写，复用已生成的表格和明细。省略该选项则向标准输出写完整 Markdown，禁止直接重定向到正式报告。
- `--ut` 必填，`--it` 按执行情况提供，均可重复。每个范围只传 validator 同版正常阶段的最终尝试，先前失败另补重试摘要。模块取自回执，核实命令只覆盖对应类别及模块。混跑无法拆分时人工处理。重复 run-id、同类同模块同名实例或证据不符时拒绝生成。
- 没有集成回执仍保留 B 节。只有完整盘点确认既无设计也无实际集成用例时才传 `--no-it` 省略 B 节。该选项与 `--it` 互斥，识别到 IT 定义或非空的 `tests/{module}/integration/` 时拒绝，其他位置仍须核实。
- `--map` 可直接传同版交接索引，仅借用 `coverage.matched` 中的关联，核对索引摘要、候选及本轮独立回执中的实例，不继承交接方的结果。也可传项目内已核对的 JSON，如 `{"cases":{"orders-UT-001":["test_order.Order.test_total"]}}`。实例全名须精确匹配，参数实例逐个列出，多编号关联同一实例只统计一次。部分运行或名称变化时按本轮范围另给映射。未传时仍尝试设计编号和测试名匹配。
- 核对映射、实际断言、文件与锚点。根据 unittest 或 JUnit 的实际事件预填测试文件，旧版 unittest 回执可按发现命令和实例定位。起止时间统一显示为 UTC。未匹配项核实后补正确引用或标注设计外补充用例。总数和通过率默认未知，技术结论保留待核。

## 用已审事实填表

可选的 `--facts` 读取项目内 JSON。只写独立核实的事实，示例仅展示部分字段，其余保留待核。

```json
{
  "complete": ["UT"],
  "no_retries": true,
  "history": [],
  "issues": [],
  "criteria": {
    "orders": [["PASS"], ["INCOMPLETE", "缺少外部环境记录", "未核实实际回调", "环境维护者"]]
  },
  "fields": {
    "项目名称": "订单",
    "本次实施范围": "整体验收，HEAD 到工作树",
    "技术验收": "INCOMPLETE",
    "结论依据": "单元测试通过，实际回调仍缺外部环境记录"
  }
}
```

- `complete` 按类别声明已逐项核对设计、实际发现、参数、末级计数及执行边界。只有声明且所有设计用例和实跑实例双向匹配、结果可统计时才按实数填总数、通过率及模块汇总。明确核实无重试才传 `no_retries: true`。有重试时改用 `retries`，按 `UT`、`IT` 分别提供 .0 重试表的四列字符串行，确认无重试的类别传空数组。
- `fields` 使用[主模板](../assets/test-report.md)的原字段名。填写项目名称、本次实施范围、验证执行上下文、数据集、技术验收，D 表全部实际结果，E 节列表（仅复验填复验范围），F 节除技术验收结论外的列表。可补 `基线`、`覆盖率` 和实际 `数据位置`，例如纯内存用例可写“内存”。技术验收由验收人独立填写 `PASS`、`FAIL` 或 `INCOMPLETE`，主表和 F 节共用。回执链接以正式报告所在的 `tests/` 为基准生成。回执状态与统计、命令及候选指纹不能手填覆盖。
- `history` 和 `issues` 依次按 C 表五列、E 表六列提供字符串行，只有确认没有对应记录时才传空数组。问题列写指向证据位置的 Markdown 链接。表格内容为单行 Markdown，竖线在 JSON 字符串中写作 `\\|`。
- `criteria` 按模块和 §10「验收标准」原表行序逐项填写。自动链接设计章节并列出验证方法里引用的用例及本轮实测结果。每行给 `["PASS", "补充证据"]` 或 `["FAIL", "证据", "未满足项", "责任归属"]`，未完成时用 `INCOMPLETE`。已列实测足以证明该项时可只填 `["PASS"]`。跳过某行留 `[]`，该行继续待核。设计状态、映射和测试通过均不代替逐行判定。
- 有 IT 时，在 `fields` 补计划测试范围和[集成模板](../assets/integration-test-report.md) B.5 四项。另用 `integration` 按模块给出 B.3 的四个值，如 `{"orders":["订单和库存","真实扣减库存","仅替换外部支付","使用本地库存"]}`。按编号补设计未列的 `types`，如 `{"orders-IT-001":"正常"}`。无法定位测试文件时可用 `files` 按编号补充项目内相对路径，不得覆盖已核实的测试来源。
- `diagnostics` 每行为 `["run-id", "完整测试名称", "跳过原因"]`，失败则在前两项后依次给出失败位置、错误摘要、预期结果、实际结果、建议处理。只填最终回执中对应实例的最小诊断。

有缺项时保留草稿提示。按[报告规则](reporting.md)补齐执行边界、隔离、诊断、漏跑和独立审查依据，复核统计与状态并检查敏感值。仅获准的独立 validator 写入唯一成稿 `tests/test-report.md`，再做[最终文档联检](document-gate.md)。退出码 0 仅表示已生成草稿，2 表示参数、证据或写入受阻。
