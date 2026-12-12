# 从独立执行回执起草报告

仅正式验收且获准暂存时，用本角色启动器从三份模板组装一次。可沿用本轮审查的 `artifacts/` 目录和已核对的交接索引。仅复核时不创建报告。

```sh
sh "$run" --no-install report_draft.py --root . --ut "$ut_receipt" --map "$handoff" --no-it --output "$artifacts/report-draft.md"
sh "$run" --no-install report_draft.py --root . --ut "$ut_receipt" --it "$it_receipt" --map "$mapping"
```

- `--output` 仅在已有、获准且受 Git 忽略的 `build/tests/runs/{run-id}/artifacts/` 下新建一个 `.md` 文件，拒绝覆盖及符号链接。标准输出的 JSON 按节列出待核、未知和未完成的行号范围（`pending_lines`），以及未关联实例数、缺少匹配的设计用例数和前十个编号。按行定位补写，复用已生成的表格和明细。省略该选项则向标准输出写完整 Markdown，禁止直接重定向到正式报告。
- `--ut` 必填，`--it` 按执行情况提供，均可重复。每个范围只传 validator 同版正常阶段的最终尝试，先前失败另补重试摘要。模块取自回执，核实命令只覆盖对应类别及模块。混跑无法拆分时人工处理。重复 run-id、同类同模块同名实例或证据不符时拒绝生成。
- 没有集成回执仍保留 B 节。只有完整盘点确认既无设计也无实际集成用例时才传 `--no-it` 省略 B 节。该选项与 `--it` 互斥，识别到 IT 定义或非空的 `tests/{module}/integration/` 时拒绝，其他位置仍须核实。
- `--map` 可直接传同版交接索引，仅借用 `coverage.matched` 中的关联，核对索引摘要、候选及本轮独立回执中的实例，不继承交接方的结果。也可传项目内已核对的 JSON，如 `{"cases":{"orders-UT-001":["test_order.Order.test_total"]}}`。实例全名须精确匹配，参数实例逐个列出，多编号关联同一实例只统计一次。部分运行或名称变化时按本轮范围另给映射。未传时仍尝试设计编号和测试名匹配。
- 核对映射、实际断言、文件与锚点。标准 `unittest discover -s` 命令可按模块名和目录中的现有文件预填路径。未匹配项核实后补正确引用或标注设计外补充用例。总数和通过率默认未知，技术结论保留待核。

按[报告规则](reporting.md)补齐执行边界、隔离、诊断、漏跑和独立审查依据，按事实重算统计与状态。检查敏感值，移除草稿提示和占位内容。仅获准的独立 validator 写入唯一成稿 `tests/test-report.md`，再做[最终文档联检](document-gate.md)。退出码 0 仅表示已生成草稿，2 表示参数、证据或写入受阻。
