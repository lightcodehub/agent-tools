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

先读用户原始要求、适用仓库指令和项目约定，独立列出每项承诺的失败输入、成功对照和禁止的副作用，之后再看设计、代码和测试。缺原文说明边界。材料被截断时补读原文。所有范围均查真实入口、未修改的消费方和具体断言。只审查时不运行项目。

## 正式验收工具

**整体工作树第一次独立验收**（HEAD 为基线，有设计且允许写临时证据）优先用 `verify.py`。本插件已含设计核查、交接、逐行渲染、测试、负向验证、两份对账和报告模板。只需先读[统一入口](references/verify.md)与[核查清单](references/checklist.md)中的共同和独立验收项。不要预读其他插件、模板全集、参考目录或工具实现。清单和报告由工具生成，直接阅读每页，不重复解析回执或编写同类脚本。

在项目根使用当前 skill 的绝对 `scripts/run`。先运行 `sh "$run" --no-install verify.py start --expect "从原始需求推导的具体反例及预期"`，按 next 读齐。依次用 `negative` 做适用的受控负向验证、`test` 跑同版完整单元回归和适用的真实集成、`finish` 提交独立审读结论和内容依据。补查工具未覆盖的路径和事实。核准生成的草稿后按权限写入唯一报告及状态，再用 `check` 联检读回。原始证据可复用定位，开发自测不能冒充验收。

确认阻断、适用强制偏差或交付事实矛盾优先 FAIL，无阻断但缺必要证据 INCOMPLETE，全部满足才 PASS。技术验收不代替产品验收。仅验证止于结论。设计缺口交 architect，实施或测试缺陷交 developer，获准完成修复后另起独立复验。

其他范围（指定提交、暂存候选、复验、局部、只读）或统一工具受限时，按[验收分支](references/acceptance.md)及下方协调器核验，保留同等检查范围。普通复核只核对适用[检查项](references/checklist.md)，不写正式报告。按实际风险和工具提示补查所需专项，不因文件少忽略故障时序与状态保持。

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
