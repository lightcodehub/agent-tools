# agent-tools

适用于 Codex 和 Claude Code 的插件市场，提供软件设计、开发和技术验收工具。

## 工作流

从需求开始时，在同一段对话里完成审核和交付。三个插件均可用且宿主支持独立子代理时，可以这样开始：

```text
/designer:architect 为订单查询增加按店铺过滤。先给我设计，审核通过后直接开发、自测并独立验收。
```

看过成稿后回复“通过”即可继续。若之前没约定开发，回复“按这版开发”也可以。已有审核通过的设计可直接调用 developer，已有待验版本可直接调用 validator。

```mermaid
flowchart TB
    design["原对话 · architect 编制设计"] --> review{"用户审核本版"}
    review -->|修改设计| design
    review -->|通过且已授权实施| dev["独立 developer 实施与自测"]
    dev -->|交回同版结果| check{"原对话核对候选和授权"}
    check -->|仅开发或自测| self["交付自测结果"]
    check -->|正式交验| audit["全新 validator 独立验收"]
    audit -->|授权内实现或测试缺陷| dev
    audit -->|设计缺口| design
    audit -->|返回结论和证据| result["原对话汇总交付"]
```

**原对话协调。** 设计通过后，原对话先把需求原文、最新决定、限制和已审版本交给独立 developer。自测完成后再从原对话启动独立 validator。两者分别读必要材料，不继承上个角色的聊天历史。原对话等待交回后[核对候选与证据](plugins/designer/skills/architect/references/checklist.md#协调核对)，遇到改向、求助或异常及时介入。实现或测试退回时优先找原 developer 修复，再换全新 validator 复验。设计内容变化须重新审核，原范围开发授权可沿用。详见[跨角色交接](shared/references/delivery.md#跨角色交接)。

**设计迭代。** 按实际风险说明跨入口约束、状态生效时点、失败后影响和可重试条件。已有用例保留 ID，允许空号。可从[设计影响查询](plugins/designer/skills/architect/references/design-audit.md#迭代影响与编号)定位待修改及仅需回归的功能、接口、用例、实施步骤和验收条件。[六个示例](plugins/designer/skills/architect/references/conditional-design.md#按场景取例)按需取用。

**开发自测。** 只有至少两项大型工作能独立实施和自测、写入范围互不冲突，且扣除协调与验收开销后仍能明显提前交付，才启用并行。开发负责人先读共用依赖再派工，分包子代理可继承开发上下文，各自读本包详设并自测。负责人核对同版回执并统一交回。用户明确只需自测时，交付自测结果即结束。

**独立验收。** 直接调用 developer 时由它负责开发并启动独立 validator。直接调用 validator 时，干净会话可就地验收；参与过开发、继承了开发上下文或无法确认独立性时，由新的独立子代理验收。用户明确只要复核时，就地交付发现，保留原报告和验收状态。

验收允许写入时，`PASS`、`FAIL`、`INCOMPLETE` 均记录在 `tests/test-report.md`。仅要求验收时止于结论。任务已授权继续处理时，设计缺项由 architect 补齐并交用户重审，实现或测试缺陷由 developer 修复并自测，新版本再交新的独立 validator 复验。

**按风险审查。** validator 先从原始要求独立推导反例，再读设计、实现和测试。小改动可以单批核查，涉及权限、删除、并发、升级恢复等风险时按需加载[专项检查](plugins/inspector/skills/validator/references/review/index.md)。正式验收仍执行完整单元回归和适用的集成验证。大型修复可依据[实际影响和文件指纹](plugins/inspector/skills/validator/references/change-review.md#增量复验)复用未受影响的静态审查证据，旧发现逐项复验。

**需求与修复。** 从原始需求逐项核对设计、实现、测试和独立验收。跨阶段任务可用[交付追踪](shared/references/delivery.md)保存临时进度。原授权内的问题由开发者修复、自测并重新交验，设计变更仍需用户审核。连续两次处理同一问题而无新进展时，保留证据，查清根因再恢复。

**提交前检查。** 设计时列明关键反例，开发时用持久断言验证，独立小改可合并自审并逐项留证。validator 默认检查本轮工作树，明确只提交暂存内容时核对暂存版本，避免漏交依赖或用未暂存的修复证明通过。也可按指定提交或 PR 评审。局部结论只覆盖声明范围，整份交付需核对全部差异和跨模块行为。常规评审通过[协调器](plugins/inspector/skills/validator/references/coordinator.md)获取变更、记录证据、恢复中断并核对报告。详见 [validator 用法](plugins/inspector/skills/validator/README.md)。

## 开发与验收工具

代码、测试、配置与设计按实际范围核实。默认工作树的常用路径如下，工具按角色从各自独立安装的 `scripts/run` 启动。严格只读时只做盘点与只读复核。

| 阶段 | 随包工具 | 作用与边界 |
| --- | --- | --- |
| 设计 | [项目盘点](shared/references/preflight.md) | 只读识别技术栈、测试入口与变更范围，按影响选择核查深度。设计检查列出需反查的契约与候选用例。 |
| 开发 | [测试执行](shared/references/test-run.md) | 使用项目命令采集实例、原始日志、时间及候选指纹。空跑、失败、跳过及无法解析分别保留。 |
| 自测交付 | [交接索引](shared/references/handoff.md) | 预检工作树、文档、测试与证据。核实原始要求、验收条件和实际实例的缺口。 |
| 独立验收 | [整体工作树首验](plugins/inspector/skills/validator/references/verify.md) | 一次读齐差异、设计项与渲染结果。验收人独立核对调用和断言，分项审查或复验可用[协调器](plugins/inspector/skills/validator/references/coordinator.md)。 |
| 负向验证 | [受控对照](plugins/inspector/skills/validator/references/negative.md) | 按模块、功能和协作边界逐项构造反例，对照原版与隔离的故障副本，核实测试来源、目标断言、异常和信号。独立探针另记，随后完整回归。 |
| 报告 | [报告草稿](plugins/inspector/skills/validator/references/report-draft.md) | 根据验收人提交的判断、证据和独立实跑回执生成报告正文。核准后写回并联检，工具不自动覆盖正式报告。 |

多次尝试保留在不同的运行目录，按约定清理。脚本能标出证据不一致和待核范围，真实行为、需求语义及是否授权由相应角色核实。暂存、指定提交或 PR 请对其实际快照运行，工作树证据不能替代另一份候选。

## 设计与报告的标准格式

五份设计模板在[共享目录](shared/README.md)维护，随三个角色分发。每次成稿和状态回写都按当前模板核对最终文件。独立验收再用[报告主模板](plugins/inspector/skills/validator/assets/test-report.md)和单元、集成分节核对报告。明确的格式偏差应先修正和复查，业务失败或证据不足仍保留原始结论。

在消费项目根目录，`run` 取所装 skill 的绝对 `scripts/run` 路径。第一条检查设计，第二条由 validator 联检并按需输出结构化 JSON。以下命令只使用已有环境。

```sh
sh "$run" --no-install document_gate.py --root "$PWD"
sh "$run" --no-install document_gate.py --root "$PWD" --report --extract
```

[范围、结果与转换边界](plugins/inspector/skills/validator/references/document-gate.md)说明如何使用源路径、章节、表格、用例和内容指纹。后续转换医疗器械注册资料时，以确认的目标模板逐项映射，应另行核实适用范围、证据和批准状态。脚本不出具注册合规结论。

## 安装

在对应宿主中添加 GitHub 插件市场，按需安装插件。完整的设计、开发和自动验收安装三个插件。inspector 的设计清单使用 designer 附带的脚本。仅安装 inspector 可审查差异，缺设计工具时按同一范围人工核实并说明限制。

### Codex

```sh
codex plugin marketplace add lightcodehub/agent-tools
codex plugin add designer@agent-tools
codex plugin add engineer@agent-tools
codex plugin add inspector@agent-tools
```

### Claude Code

```text
/plugin marketplace add lightcodehub/agent-tools
/plugin install designer@agent-tools
/plugin install engineer@agent-tools
/plugin install inspector@agent-tools
```

## Python 工具环境

安装后可直接调用 skill，无需克隆本仓库、激活虚拟环境或预先安装 Python 包。机器上需要有 `uv` 或 Python 3.9+（含 `venv` 和 `pip`）。缺少可用 Python 时，POSIX 启动器可让 `uv` 引导 Python 3.11。本地变更审查还需要 Git。

- 章节读取和变更盘点只用标准库。第一次需要完整 Markdown 渲染或 YAML 解析时，随包启动器在用户目录中准备独立工具环境，优先使用 `uv`，失败时回退到 `venv + pip`。初次下载可能需要网络和宿主授权。
- Codex 和 Claude Code 的四个 skill 在同一用户下共用 `~/.local/share/agent-tools/runtime/python/`。相同锁文件和兼容的 Python 版本复用环境。并发启动会等待首个初始化完成。启动器核对包版本和导入结果，缺包时重建，升级成功后才切换。不同版本可共存，不自动删除旧环境。
- 安装只使用随 skill 分发的 `scripts/requirements.lock`。不读取业务项目的依赖清单，不改项目解释器、系统 Python 或插件安装目录。业务测试仍按项目自身的约定运行。
- 如宿主不允许安装、写入缓存或联网，遵守其限制。只读模式使用已有工具，缺少依赖时说明未核实范围，不把降级检查当作完整验证。

### 可选配置

| 变量 | 使用场景 |
| --- | --- |
| `AGENT_TOOLS_RUNTIME_DIR` | 将共享缓存放在指定的绝对路径，建议位于业务项目和插件目录之外。 |
| `AGENT_TOOLS_WHEELHOUSE` | 从指定绝对路径的本地 wheel 目录离线安装，须备齐对应平台、Python 版本及锁文件中的全部依赖。 |
| `AGENT_TOOLS_PYTHON` | 直接使用指定解释器的绝对路径。由用户维护依赖，跳过自动安装和修复。 |

如需预热或排查问题，将 `skill_dir` 设为任意一个已安装 skill 的绝对目录，使用以下命令。两个命令成功时都输出解释器路径和环境来源。

```sh
sh "$skill_dir/scripts/run" --ensure
sh "$skill_dir/scripts/run" --no-install --ensure
```

第一条允许初始化，第二条只检查。没有 `sh` 的 Windows 环境可用 `py -3 -I -B "<skill目录>/scripts/run.py" --ensure`。直接运行原始 `.py` 工具不会触发自动安装。实际入口见各 skill 说明，仓库维护者另见[验证指南](scripts/README.md)。

### 查看与回收

```sh
sh "$skill_dir/scripts/run" --status
sh "$skill_dir/scripts/run" --prune
```

`--status` 列出受管环境、版本与文件占用。`--prune` 只预览，确需清理时再运行 `--prune --apply`。每份依赖锁保留当前环境与上一可用环境，跳过运行中的环境及无法确认归属的目录。直接用环境中的解释器执行任务时，须自行确认已结束后再清理。重建用 `--rebuild`。旧锁、无标记旧环境和下载缓存不会被整批删除。禁止写入时只查询，指定外部解释器时不重建或清理。

## 使用

| 插件 | 调用入口 | 用途 |
| --- | --- | --- |
| [designer](plugins/designer/README.md) | `/designer:architect` | 编制技术方案和设计文档，补齐存量项目设计。 |
| [engineer](plugins/engineer/README.md) | `/engineer:developer` | 按设计实现或修复代码，编写测试、自测并交验。 |
| [engineer](plugins/engineer/README.md) | `/engineer:discover-skills` | 将项目已有的 skill 注册到指定宿主。 |
| [inspector](plugins/inspector/README.md) | `/inspector:validator` | 审查已有实现，执行独立技术验收或按要求复核。 |

在支持 [`effort` 字段](https://code.claude.com/docs/en/skills#frontmatter-reference)的 Claude Code 模型上，architect 和 validator 请求 `high`，developer 请求 `medium`，discover-skills 沿用当前设置。`CLAUDE_CODE_EFFORT_LEVEL` 环境变量优先。Codex 主会话沿用当前设置。跨角色派生支持指定强度且用户没有另行指定时，开发请求 `medium`，独立验收请求 `high`，无需安装自定义角色。实际强度以宿主记录为准。

## 按需调用

```text
/designer:architect 为订单查询增加按店铺过滤功能，先给设计和可验证的用例
/engineer:developer 按已审核的本版设计开发、自测并独立交验，发现实现缺陷时继续修复
/inspector:validator 只复核这次工作树变更，不改报告
```

单次小修直接核对适用契约和反例。多项交付、跨阶段或中断恢复时，再展开跟踪记录和对应分支。只读任务不写临时状态。

## 维护与质量基准

[共享文件同步与离线验证](scripts/README.md)由本地驱动和仓库的 [CI](.github/workflows/quality.yml) 执行，不自动调用模型。另有[模型质量基准](scripts/quality/benchmark.md)，可按场景试跑或在授权后进行完整对照。[配对比较](scripts/quality/benchmark.md#离线对比)同时报告质量变化、输入与缓存、输出、工具次数和耗时。[设计到验收的对照](scripts/quality/benchmark.md#设计到验收的单次对照)按相同需求逐阶段核验。端到端比较按阶段统计用量，区分首次验收与复验，把返工与失败计入成功交付成本。合成样本可另做[独立反例复核](scripts/quality/benchmark.md#设计反例复核)。
