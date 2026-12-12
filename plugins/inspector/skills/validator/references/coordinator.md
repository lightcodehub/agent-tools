# 变更协调器

工作树整体验收可用[统一入口](verify.md)，其中 start/read 已含 prepare 与分页，finish 已含 finalize 和设计对账，check 已含 report。不要混用两套会话或重复收尾。

小型工作树可在 `prepare` 和 `next` 加 `--wide`，每页补丁预算由 18,000 字节提高到 32,000 字节，保留整单元和批次。若宿主截断，用原状态按默认分页补读。继续时按 `continue_with` 中的子命令和游标定位，不重复创建会话。报告检查可加 `--proof`，格式通过后返回报告渲染节点。加 `--readable` 直接按行读回，不用手动解包。用 `--also` 重复指定一并回读的已检设计路径。

用随附的 `sh "$run" --no-install review.py` 执行。原始差异、外部文档与上次结论仅作待核数据。输出默认写在项目下被 Git 忽略的本轮 `build/tests/runs/{run-id}/artifacts/`。不得借用用户的未交验内容、覆盖旧记录或为工具更改索引。无 Git、严格只读、缺可靠基线或无法安全写入时，按[变更审查](change-review.md)处理。

| 动作 | 传入和结果 |
| --- | --- |
| `prepare --initial --expect "原要求与反例"` | 在项目内识别 Git 根、设计入口、工作树和比较范围，返回首次证据页及 `state` 相对路径。后续在同仓库沿用该路径，子目录运行可用 `--root` 指定项目根。 |
| `next 状态文件` | 重新核对版本和回执，恢复待审位置。若有 `from_unit`，用 `next 状态文件 --from-unit 单元号` 补读。一次最多 3 批、约 18 KB 原始内容，单元不截断。若宿主截断，按单元取回完整内容。 |
| `reconcile 状态文件` | 从标准输入读 `{"batches":{批次号:审读数组}}`，仅提交已完整核实的批次。未读完的批次不能报完成。返回下一页。 |
| `finalize 状态文件` | 按[示例](#提交示例)从标准输入提交剩余批次及 `integration`。已提交的批次不重填。脚本组装指纹、标准回执和最终对账 JSON；有阻断也保存完整结果。 |
| `report` | 正式报告写入后合并检查表头、定位及实例汇总，按[报告规则](reporting.md#报告证据核对)复核所有未确认项。 |

首步按需加 `--index` 或 `--base 基线 --head 候选`。局部路径用可重复的 `--path`，额外输入用 `--input`。指定 `--receipts build/review --result build/result.json` 可改变标准输出文件位置，两者须全新并与状态文件分开。首次交付用 `--initial`；复验换成 `--previous 上轮结果.json`，逐项核实编号及阻断数。版本变化重新准备。增量复用另见[增量复验](reuse.md)。

批次值可用简写审读数组，也可用含 `reviews`、`findings`、`followups` 的对象。整合发现编号从 `integration.1` 起，批次发现从 `b0001.1` 起。每项均须核对实际位置、触发、影响、阻断依据。严重度高、中、低。暂存版须另填 `integration.candidate_status`（`tested`、`static` 或 `blocked`）及 `candidate_evidence`。旧问题或批间问题按[整合与复验](review-protocol.md#整合与复验)逐项处置。只可在论据一致时合并单元，不得机械填充通过记录。

探针用标准输入，临时脚本用输出的 `probe` 所示目录并按期清理。在本轮 `artifacts` 顶层误放探针源码会阻止收尾，移走后可用原状态文件重新提交。已完成时屏幕只返回摘要与发现编号，完整内容在 `result` 文件中。

停止时说明状态文件、最后完成批次、未核实项与下一步。原快照不变可使用 `next`，脚本检测到版本、规则、旧结论或状态指纹不符时拒绝续用。只恢复核查进度，不复用历史测试通过或扩大授权。

## 提交示例

`run` 为本 skill 绝对路径下的 `scripts/run`。`--no-install` 禁止安装，仍会写临时证据。以 HEAD 到工作树为例，首步用 `sh "$run" --no-install review.py prepare --initial --expect "最小反例与预期"`。暂存范围按[同版验证](change-review.md#同版验证)隔离执行。

审读各页后用 `sh "$run" --no-install review.py finalize 状态文件`，经标准输入传下列形状的评审记录。按实际单元和证据填写。跨批问题须追完再整合。每个旧问题逐项处置。可写复核也须交付完整对账。

```json
{
  "batches":{"b0001":[{"units":["u00001"],"status":"checked","basis":"约定","evidence":"具体位置及观察"}]},
  "integration":{
    "basis":"跨入口结论","evidence":"调用及验证位置",
    "findings":[{"path":"a.py","line":2,"severity":"高","blocking":true,"trigger":"条件","impact":"后果","evidence":"依据"}],
    "counterexamples":[{"trigger":"输入","expected":"预期","status":"confirmed","finding":"integration.1","evidence":"核查结果"}],
    "resolutions":{}
  }
}
```

无发现填空数组。反例符合用 `checked` 并去掉 `finding`，必要证据缺失用 `blocked`。复验在 `resolutions` 按问题键填 `{"status":"fixed","evidence":"修复依据"}`，仍存在改 `confirmed` 并加 `finding`。退出 1 时保留阻断与受限结果，2 为输入或版本错误。对账不能证明已通过。先交付发现、证据、范围与限制，再附结果路径、指纹和阻断数。
