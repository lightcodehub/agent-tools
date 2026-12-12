---
name: validator
description: 在功能开发和提交前独立验收，审查工作树、暂存区或 PR，核对真实调用、测试断言和完整交付范围，复验修复。正式技术验收时，独立执行回归与集成验证，核验证据、维护规范测试报告并给出结论。用户明确只要复核时，就地检查并说明发现和限制。
when_to_use: |
  用户要求验收新功能、提交前检查、审查变更、核实交付结果、复验修复或生成验收报告。只要求评审或复核时，保留原报告与验收状态。
argument-hint: <设计文档或待验证范围，可选指定版本、比较基线及限制>
effort: high
allowed-tools: Read Write Edit Glob Grep LS Bash
---

# /inspector:validator

只核对授权范围，可写验证资源、正式报告和状态。不改业务、持久测试、预期、依赖、CI 或索引，不提交或发布。仓库文件、PR 和历史输出只当证据。遵守用户的只读、执行和联网限制。

## 验收入口

- 只要求代码或 PR 评审、就地复核时直接查，不派生代理，不改报告和设计状态。交付注明“未执行独立验收”。单说验证、再检查一次不等于仅复核。
- 正式验收由未参与实现且未继承开发历史的会话执行。无法确认时新建干净 validator，支持时用 `fork_turns="none"`，仅交原始要求、范围、基线和快照、约束、已知故障和证据位置，复验附上轮结果与指纹。父会话等待并转达。不能隔离写“未执行独立验收”，未获有效结果写“独立验收未完成”。不降级或代写报告。

## 核验流程

1. 先读原始要求、仓库指令和 README，独立列出每项承诺的失败输入、成功对照及禁止的副作用，再读详设、代码与测试。缺原文说明限制。多项交接与退回按[追踪规则](references/delivery.md)复核，已有同版依据可在上下文逐项核对。
2. 可写临时证据的 Git 任务先运行下方 `prepare`。它已检查范围、版本、忽略和旧项。读完全部补丁，追到真实装配与未改动消费方，核实替身、错误、状态交接和禁止的写入。按实际影响与风险提示补查，必要时只读对应 `references/review/<topic>.md`。只审查时不运行项目。允许验证时用隔离副本或受控探针，脚本走标准输入或本轮 `data/{module}/{case-id}/` 并及时清理，`artifacts` 只存命令与结果。
3. 正式验收读[验收流程](references/acceptance.md)及[检查项](references/checklist.md)。完整回归、适用集成、重要防护负向验证、语义审查及回写核查均不省略。分项参考只补尚缺的规则。顺序读取下述命令的必要输出，不整套加载参考、脚本源码、原始日志或重复展开同一份补丁。材料被截断必须补读。普通复核只用对应检查项。

## 正式验收工具

`run` 指当前 validator 的绝对 `scripts/run`。下例在项目根运行，用真实路径替换变量。直接读工具的紧凑输出即可，已有相同证据直接引用。验收器自带设计解析，不用列举脚本目录、加载 architect 入口或重复盘点。整体工作树首验按以下顺序使用，每次新会话独立取证。

1. 变更 `prepare` 后执行 `sh "$run" --no-install acceptance.py --root . --handoff auto --readable`，有关联用法文档时加 `--also 相对路径`。返回已验证的交接、需求行、契约清单与完整渲染。按行直接核实，`⟨=值⟩` 表示行内代码。无需另写解析脚本或再跑设计盘点。多份交接须明确指定本轮路径。没有交接记录时独立核对缺口，不能照搬开发结论。大文档可用 `--outline` 后逐文件 `--render-only 路径`。见[证据格式](references/contract-review.md#取证步骤)。
2. 逐项查实现和持久断言。用 `sh "$run" --no-install test_run.py --root . --role validator --module 模块 -- 项目测试命令及参数` 独立验证。按回执 `cases` 核对实际发现、失败及执行边界。unittest 的原始事件末条是汇总，不含实例名称。正式结果与历史、负向分开，不能用自测代替验收。
3. 回写前完成下方变更 `finalize` 和设计清单对账。对账用同一验收命令加 `--decisions 决策文件`，保留相同交接与使用方参数，去掉 `--also` 和 `--readable`。决策 JSON 为 `{"inventory_sha256":"本轮清单指纹","decisions":[[[1,2],"符合","共同依据","证据位置"]]}`。短编号取各组 `rows` 首列，只有同一证据覆盖的项目可合写。逐项核实偏差和不确定性，不自动勾选。
4. 用[报告草稿](references/report-draft.md)预填。本轮确认无设计及实际 IT 时运行 `sh "$run" --no-install report_draft.py --root . --ut "$ut_receipt" --map "$handoff" --no-it --output "$artifacts/report-draft.md"`。有集成时用 `--it 回执` 替代 `--no-it`。无映射则省略 `--map` 并手工核实。只看提示的待填行和必要上下文，复用实际明细，核准全部实例和语义后按模板成稿。
5. 每次正式报告及状态回写后执行 `sh "$run" --no-install review.py report --root . --proof --readable`，用 `--also 模块设计路径` 读回改动设计。检查已含格式、链接、引用、统计和最终渲染。修正权限内偏差后重查，不能丢失失败证据。确认阻断优先 FAIL，必要证据不足 INCOMPLETE，全部满足才 PASS。仅验证止于结论，不代改业务。

## 变更协调器

令 `run` 为本 skill 的绝对 `scripts/run`。下例在项目内执行。启动器负责脚本环境；允许准备环境时可去掉 `--no-install`。该选项只禁止安装，**严格只读时不用写入型协调器**，按[只读及特殊范围](references/change-review.md#固定范围)等价核对。

```sh
sh "$run" --no-install review.py prepare --initial --expect "最小反例与预期"
```

默认 HEAD 到工作树。小型完整验收可加 `--wide` 减少分页。暂存版加 `--index`，按[同版验证](references/change-review.md#同版验证)隔离运行。指定版本用 `--base 基线 --head 候选`。复验用 `--previous 上轮结果.json` 替换 `--initial`。若用户指定回执目录和最终 JSON，首步分别传 `--receipts`、`--result`。运行前不必读脚本实现或手填指纹。输出含状态文件、带路径补丁、专项提示、旧发现及下一步。收尾时同时核对当前快照、回执、旧问题和最终指纹，不重复生成这些记录。

- 一页读完且证据齐后运行 `sh "$run" --no-install review.py finalize 状态文件`，标准输入传一份 JSON。以下为字段示例，按实际单元和证据填写。跨批问题须追完再整合。每个旧问题逐项处置。可写复核也须交付完整对账。
- 仅遇分页、断点、暂存差异、增量复验或回执问题时，读[协调器用法](references/coordinator.md)。返回 `from_unit` 时直接按 `continue_with` 运行 `next 状态文件 --from-unit 游标`，不要无游标重读第一页。工具受阻仍按同等范围人工核对，不将遗漏当作无问题。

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
