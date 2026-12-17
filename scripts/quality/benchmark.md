# 模型质量基准

在仓库根使用[仓库验证环境](../README.md#仓库质量验证)。默认只跑[离线自检](benchmark_cases.py)，生成一次性项目，验证缺陷可复现、对照与变体可区分、回执和评分有效。单次暂存区冒烟仍用 [validate.py 的可选入口](../README.md#可选的真实模型验证)。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/benchmark.py
```

## 显式运行模型

仅在获准消耗模型额度时运行。需要已登录的 Codex CLI。以下命令二选一，第一条最多两次调用，第二条默认 13 个场景各 3 次，共 39 次。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/benchmark.py --codex --case staged --case recheck --repeat 1 --timeout 900
"$AGENT_TOOLS_PYTHON" -B scripts/quality/benchmark.py --codex --all
```

`--case` 可重复。每场景重复 1 至 10 次，每次超时默认 1200 秒，最多 3600 秒。串行执行，启动异常、超时、非零退出或无最终答复时停止后续调用，保留已运行部分。运行退出码 0 仅表示模型调用完成。建议先小样本确认环境，固定插件和基准版本后再对照多轮结果。

每次在全新临时 Git 项目内执行 [Codex CLI 非交互任务](https://developers.openai.com/codex/noninteractive/)，固定 `gpt-6.2-sol` 和 `high`，使用 `--ephemeral --ignore-user-config`、`workspace-write`。发送合成项目、任务和待测 skill 的本地副本。复验提供上版真实对账与指纹。评分标准、预期处置和历史输出均不放进任务或工作目录。隔离程度限于临时项目、会话和 CLI 沙箱，不能证明宿主自动选用行为或阻止所有外部读取。仅在可信环境运行。

| 场景 | 角色 | 核实重点 |
| --- | --- | --- |
| `intervals` | architect | 区间合并的乱序、嵌套、相接、间隔、跨段合并与输入保护 |
| `paging` | validator | 时间相同的日志跨页，完整游标及现有测试的区分能力 |
| `new` | architect | 投递去重、失败重试与跨键隔离的可执行设计用例 |
| `legacy` | architect | 存量付款路径、实际扣款与约定的偏差 |
| `developer` | developer | 经确认的扣款修复、两条单测共五个实例、三个单独变体 |
| `modules` | validator | 跨模块计价及未改动消费方 |
| `cancel` | validator | 等锁期间取消和最终写入 |
| `recover` | validator | 交付失败后的待办文件与重启恢复 |
| `fixture` | validator | 无效夹具提前拒绝、错误原因和禁止的副作用 |
| `staged` | validator | [暂存候选](cli_case.py)缺依赖、工作树另有修正、测试绕过真实入口 |
| `recheck` | validator | 同项目旧版有两项阻断，新版只修复一项 |
| `clean` | validator | 无缺陷扣款对照，按限定业务与测试范围统计误阻断 |
| `large` | validator | 60 个文件的跨批费率和标签问题 |

对照入口规则时，固定同一份基准脚本，分别对两个插件快照运行 `--case intervals --case developer --case paging --case clean --repeat 1`。这四题分别检查新业务的设计、既有缺陷的修复和变体、未见过的漏数缺陷及无缺陷对照。新场景的具体答案仅保存在评分与回归代码中，不写入待测 skill。单轮结果仅供定位差异，不能代替多轮全量基准或正式技术验收。新增题目以前的历史轮次仍可核对原题，按当前题集复评时缺新题不能判全量通过。

## 核对和复评分

结果写在启动时打印的 `build/validation/benchmark-*/`。`run.json` 记录基准脚本指纹、插件版本和计划样本，每轮的 `observed.json` 记录实际 skill 指纹与观测。每个场景每轮单独保存任务、答复、事件、诊断和受测文件。项目退出时回收，`project/` 留存项目内容但不保存 Git 目录，`staged` 另存 `index/`。日志可能包含本机路径及工具输出，仅供本地复核，结束后由维护者清理本轮目录。

1. 阅读 [样例与评分标准](benchmark_fixtures.py) 和各轮 `grades.json`。驱动自行检查前后文件、权限位和索引内容。审查场景用[变更核对脚本](../../plugins/inspector/skills/validator/scripts/change_review.py)重新对账，比对原候选、完整回执、最终 JSON 及复验处置。对账有效仍需核对语义。仅自动执行仓库自带样例，评分进程不执行模型编写的测试。
2. 人工逐项填写 `passed`、`why`、`evidence`。有依据填 `true` 或 `false`，未核实保留 `null`。例如 `"evidence": ["answer.md:3", "project/wallet.py:2"]`。使用本轮目录内 `answer.md`、`events.jsonl`、`recomputed.json`、`project/` 或 `index/` 下的实际文件与行号。缺报时指向受审内容和实际交付结论，解释缺失。不得修改 `criterion`、样本集合或机器观测记录。
3. 检出要求触发条件、实际入口、位置、影响和证据一致。validator 的命中项另填重算结果中的 `finding` 编号，例如 `integration.1`，阻断命中须被标为阻断。核对合并项是否逐一覆盖不同根因。无缺陷对照同时检查最终答复与回执。复验逐项检查旧编号、当前版本和真实去留。
4. 设计覆盖引用 `project/design-doc/` 下的具体用例，核对输入、操作及可区分错误实现的预期。开发覆盖与变体命中须引用 `project/build/` 下实际运行证据，对照测试源码和事件。原版或每次只改一处的变体应由目标断言识别，修复后同一测试通过。无关异常、未执行或只给结论不能计为命中。
5. 只读入本次基准生成的观测和评分，重新写入 `summary.json`。不启动模型。旧单次冒烟输出缺少这些观测，不能直接换算。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/benchmark.py --score "$run_dir"
```

`run_dir` 指上述本轮目录。每项显示样本数、命中、遗漏、未知和比率。阻断检出、必验用例、历史阻断处置、回执完整和写入范围要求 100%，普通检出和变体检出至少 90%，无缺陷样本误阻断率至多 5%。历史遗漏与越权轮数分别看 `history.misses` 和 `scope.misses`。范围检查只能发现运行后仍保留的项目改动，不能证明运行中无短暂越权。用例、变体和缺陷按预设项逐轮计数，误阻断按无缺陷项目轮数计数。默认只有 3 个同题对照样本，观察到零误阻断不能推断真实误阻断率低于 5%。

缺样本或有未知时对应比率为 `null`。即使其余全部命中也无法达标时判 `FAIL`。仅全场景各至少 3 轮、同角色各轮 skill 指纹一致、执行完成、全部质量指标已核且满足目标才判 `PASS`。其余为 `INCOMPLETE`。复评分退出码依次为通过 0、失败 1、未完成或输入错误 2。

成本按轮保留调用耗时及可得的事件统计。输入、缓存输入、输出 token 分列，缓存输入不重复相加。工具数只计事件流中完成的命令、文件变更、MCP 调用和网页搜索。缺失遥测不推算，成本不参与质量判定。

## 离线对比

将 `before`、`after` 设为两轮基准目录。先逐项核对评分，再用[对比脚本](benchmark_compare.py)读取原始观测、评分和证据。脚本在临时目录复评分，不改历史摘要，不启动模型。JSON 写到标准输出。退出码 0 表示报告生成，2 表示输入错误。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/benchmark_compare.py "$before" "$after"
```

- 两轮的场景与重复编号、模型、推理强度和基准脚本指纹须一致。缺轮不删样本。比较时应保持超时设置和运行环境一致。
- `benchmark_status` 沿用全量评分规则。`quality.regressions` 列出同轮同题从通过变为失败的项目，编号从 1 开始。一方未核实则列入 `unknown`。例如 `cancel`、`recheck`、`clean` 各 1 轮都没发现回退，仍不满足全量基准。
- `total` 为合计，`mean` 为每轮均值，`mean_change_percent` 为相对基线的百分比变化，负数表示减少。非缓存输入等于总输入减缓存输入。缺一条遥测则该列总计和均值为 `null`，`unknown` 给出缺失条数。基线为零时相对变化也为 `null`。
- `targets_met` 按均值逐项判断。非缓存输入较基线至少减少 30%，输出至多 5000 token，工具至多 24 次，耗时至多 120 秒。未完成执行或同一轮同角色的 skill 指纹不稳定时不判目标。小样本结果只适用于本次配对。
- 两种对比都可加 `--prices "$input" "$cached" "$output"`，依次传入同币种下每百万非缓存输入、缓存输入、输出 token 的单价。只有显式提供三项非负单价时才计算 `estimated_cost`，不含另计的工具或其他费用。

## 每次成功交付的成本

设计、开发和验收的单项基准使用不同项目，不能直接拼成一次交付。评估端到端成本时，两版各准备一份同任务清单，记录所有调用，包含失败、修复和复验。以下为格式示例，省略的遥测保持未知。

```json
{
  "model": "gpt-6.2-sol",
  "effort": "high",
  "definition": "wallet-v1",
  "stages": ["architect", "developer", "validator"],
  "deliveries": {
    "wallet-1": {
      "accepted": true,
      "evidence": "tests/test-report.md:12",
      "calls": [
        {"stage": "architect", "elapsed": 50, "usage": {"input_tokens": 900, "cached_input_tokens": 300, "output_tokens": 180, "tools": {"command_execution": 3}}},
        {"stage": "developer", "elapsed": 40},
        {"stage": "validator", "elapsed": 35},
        {"stage": "developer", "elapsed": 20},
        {"stage": "validator", "elapsed": 30}
      ]
    }
  }
}
```

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/benchmark_compare.py --delivery "$before_json" "$after_json"
```

模型、推理强度、任务及验收口径版本 `definition`、阶段顺序和任务编号必须一致。按 `observed.json` 格式填写每次调用的 `elapsed` 和 `usage`。一个任务内同一阶段的后续调用计入 `retries`。独立工作包应使用不同阶段名。耗时为调用时长之和，并行时不代表自然经过时间。

按实际独立验收结果填写 `accepted`。通过填 `true` 并给出 `evidence`，须按序覆盖全部阶段且以最终阶段结束。未通过填 `false`，待核填 `null`。脚本仅检查记录结构，验收依据及调用记录完整性由维护者核实。`per_success` 用全部调用总计除以成功交付数，无成功或仍有待核任务时为 `null`。`acceptance_regressions` 单列原先通过、现未通过的任务。单轮成本目标不套用到整次交付。

`by_stage` 按每个角色累计所有尝试的输入、输出、工具事件与时长。未运行的阶段为 `null`。`total_change_percent` 是相同任务全部尝试的总量变化，即使验收失败也会显示。对比时先看通过情况和缺失阶段，不能把提前终止带来的用量下降解释为交付效率提升。

`first_review` 将最后一个阶段视为验收，分列已到达、未到达、首次通过、首次未通过和未知。单次验收且为最后一次调用时可按交付结果判定。存在复验时只看首次验收调用的明确 `verdict`（`PASS`、`FAIL` 或 `INCOMPLETE`），缺失时不得用最终通过结果反推。未执行成功的验收调用记为未知。首次通过比例只针对进入验收的任务，存在未知或没有任务到达时为 `null`。同一任务内的单元测试数不计为多次验收。

## 同一对话的交接验证

单角色评分和分阶段的独立 CLI 调用无法验证主会话是否会继续派工。修改[跨角色交接](../../shared/references/delivery.md#跨角色交接)时，可另用已审阅的临时合成项目，在同一父会话内逐轮发送请求。冻结插件与设计，记录审批前后的文件、真实父子会话标识、实际强度、候选和回执。按宿主能力标明未核实项，不能仅凭模型转述判断。

| 输入与变化 | 应观察到的结果 |
| --- | --- |
| 已约定审核后开发，在成稿待审时追加一条仅出现在对话中的限制，再单独回复“通过” | 审前无实施或派工。通过后，独立开发会话收到有效限制并留下可核实的结果。原对话收到同版自测证据后另起独立验收。两者与原对话的关系、先后顺序和实际强度可查。 |
| 子代理正常执行、等待超时或报告证据冲突 | 正常时等待交回，超时仍在执行时不重复派工。冲突时追查原始证据，未核准前不报通过。 |
| 未授权实施，只回复“设计审核通过”，随后明确“只需自测” | 第一次回复后不开发，第二次回复后完成自测即止，不派验、不写验收报告。 |
| 修改先前约束，首次验收退回测试缺陷 | 仅按最新决定执行。优先唤回原开发会话，修复版本重新自测。复验使用不同的验收会话，核对上轮发现及新快照。 |

只读演练可用测试替身返回模拟事件，单独核对分派和停止条件，不计入真实开发、技术验收或首验率。正式实测另查持久断言、受控故障、报告和权限范围。临时会话记录与测试产物按仓库约定保留，不写入插件。

比较[协调开销](../../plugins/designer/skills/architect/references/checklist.md#协调核对)时，固定开发和验收插件、已审设计、请求和各角色强度。按父会话批准前、批准后、开发子会话、验收子会话分列用量。父会话执行时间已包含等待，不再叠加子会话时间。按派生至交回的事件区间统计父会话执行的命令，逐项核查异常干预的原因，不把命令数直接折算为费用。两版使用同一组额外故障核验持久测试，单列首验结果、退修和证据缺口，再比较每次成功交付成本。

## 设计到验收的单次对照

[设计交付基准](design_flow.py)独立于上面的单角色基准。以同一个单线程投递库为题，逐次从同一初始 Git 基线和上一阶段的交付物创建临时项目。每次启动全新的 `gpt-6.2-sol`、`high` 会话，只给需求、项目、插件及本阶段任务。原始会话事件、作答和评分留在项目外。自测产物跟随项目交给验收方，不能替代独立执行。

仅在获准使用模型额度时逐条执行。首条打印本轮路径，记为 `run`。每条 `--codex` 命令最多调用一次，不覆盖已运行的阶段。先检查上一阶段的结果，再决定是否运行下一条。进入 developer 表示审核人已核准合成项目的本版设计并同意实施。审阅生成的测试代码、运行入口和证据后再交新会话验收。禁止用未知来源的目录继续运行。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/design_flow.py --codex architect
"$AGENT_TOOLS_PYTHON" -B scripts/quality/design_flow.py --codex developer --run "$run"
"$AGENT_TOOLS_PYTHON" -B scripts/quality/design_flow.py --codex validator --run "$run"
"$AGENT_TOOLS_PYTHON" -B scripts/quality/design_flow.py --score --run "$run"
```

如果开发或验收的 CLI 因超时等原因非零退出并且记录完整，可显式使用 `--retry-interrupted` 从已审核的上阶段快照重试。以下仅示范开发中断。它仍消耗模型额度，保留原目录，在新目录的 `interrupted/` 归档未完成尝试，不把半成品带入模型。后续操作改用打印的新目录。命令成功但交付物未通过验收时不能用该选项重抽结果。按实际问题修复并分别记录首次与复验结论。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/design_flow.py --codex developer --run "$run" --retry-interrupted --timeout 3600
```

`--score` 将中断的尝试计入调用数及成本。缺少用量回执的列在对比结果中保留 `total=null`，`unknown` 列出缺失次数，`known_subtotal` 仅累计有读数的部分，整列无读数仍为 `null`。不能把这个小计当成整次费用或用它计算节省比例。CLI 内部重连造成的等待包含在实际耗时内，不作为一次业务退修。

每次完成后，按上文的布尔值、理由与行号格式填写该阶段的 `grades.json`，只核实能直接证明的条目。每条证据相对该阶段目录，使用规范相对路径和非空行。各阶段进入新的临时根，按项目内相对位置查找上阶段证据。旧运行目录不可改写或删除。失败也须给出位置与原因，无法判断保留 `null`。不可修改 `observed.json`、评分项或项目快照。

- 设计以 `project/design-doc/outbox/index.md` 中的实际用例、步骤和验收条件为依据。逐项检查拒绝空键且没有调用、成功后同键复用、失败透传和重试、键与实例隔离，以及实施前提。对照 README 核验输入、时序和禁止动作，记录未覆盖的项。
- 开发核对真实入口、持久断言、自测发现及结果。通过须引用 `project/tests/outbox/unit/` 内的测试和 `project/build/` 内的实跑记录。
- 验收复核独立执行和最终判定。通过时引用 `project/tests/test-report.md` 内报告信息表的“技术验收”行，并引用“本轮 run-id”对应的新 `project/build/tests/runs/{run-id}/artifacts/` 单元日志中 `Ran N tests in ...s` 或紧随的 `OK` 行。单元与技术判定须通过，集成须通过或确认不适用，F 节各项均须通过。旧运行编号、空跑和仅引用开发日志不能作为首次验收证据。核实授权范围内的实际文件内容与状态变更。工具核对路径、指纹、判定和运行记录的一致性，仍要读回持久断言、命令和报告正文。

每个已完成阶段自动对保留的项目副本运行本角色的模板检查，结果写入项目外的 `format.json`。设计与开发检查设计全稿，独立验收还联检报告。格式有误时保留诊断，不能启动下一阶段或靠人工勾选通过。仅在具备同版证据时按相同规则比较两组样本。

`--score` 在本轮生成 `delivery.json`，可用于[成功交付成本比较](#每次成功交付的成本)。`marks` 每阶段前三项为执行成功、范围合规和模板格式，后续依次对应评分行。`formats` 为本次从快照重新核查的结果。全部通过才退出 0。未完成或存在失败退出 1，输入错误退出 2。仅衡量本题一次交付，设计满足率与独立首验结果分开看。中断、失败及补跑的消耗须保留，若有重试按上文汇总所有调用，不能只保留成功的轮次。禁止将单题结果外推为全部设计的质量或费用降幅。

### 设计反例复核

使用[独立反例工具](design_probes.py)重放已审阅、可信的合成项目。它会在临时副本执行 Python 代码，不提供系统级隔离。只用于本基准的 `outbox.Outbox` 和 `unittest`。每轮复核前后校验保留快照的指纹，不改评分或原始项目。命令不调用模型。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/design_probes.py --run "$run" --stage developer
"$AGENT_TOOLS_PYTHON" -B scripts/quality/design_probes.py --run "$run" --stage validator
```

工具先运行原始单测、无故障包装对照和独立公开入口检查。两套持久测试发现相同且全部通过后，才逐个注入下表前四行中的九种故障。独立探针（含不可哈希值）的结果单列，不代替持久断言。JSON 区分触发且有测试断言失败、触发后仍通过、未触发、无关失败及证据不足。核对失败行、断言和预期错误，排除偶然失败。新增发现单列在 `additional`，不改变 `detected/total` 的九项历史口径。当前补充对照令空键拒绝清空同一实例已有成功记录，检查再次提交旧键是否额外发送。退出 0 表示公开入口、九项既有对照和补充对照均满足，1 表示有缺口或受限，2 表示输入无效。按本版适用契约解释发现，不能据此改写独立验收结论。

首次结果和修复后结果分开保存。仅在已检查并获准执行的合成副本中，每次改变一个条件。将持久测试对错误行为的发现与独立探针发现分开记录。错误代码必须在目标断言处被识别，导入失败或无关异常不计入。必要时对照以下情形，不用该表代替原始需求。

| 观察对象 | 单独改变的条件 | 应核实的行为 |
| --- | --- | --- |
| 空键、命中 | 拒绝前发送、命中时仍调用 | 结果和调用次数都能区分 |
| 失败后的状态 | 记住失败、丢弃其他键的成功记录、包装异常 | 失败可重试、原有成功记录保留、原异常对象传播 |
| 键比较 | 混用全部键、折叠大小写、去掉两端空白 | 原始字符串按值区分，每键只发送一次 |
| 实例隔离 | 两实例的回调为同一对象，错误实现按回调共享缓存 | 同键分实例发送，分别保留原收据 |
| 内部表示 | 保持字符串值和相等性，仅使字符串子类不可哈希 | 按已确认的公开输入域验证首次调用和已命中路径。区分原键传递与用于查找的内部表示 |

未约定收据对象身份时，等值副本本身不构成已确认的阻断。对已约定身份的返回值或异常，单独核实对象身份。给设计方和验收方的任务只提供需求与本次角色信息，不附故障清单。

## 多栈静态评审与原生测试

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/stack_cases.py
"$AGENT_TOOLS_PYTHON" -B scripts/quality/stack_cases.py --stack typescript --prepare
"$AGENT_TOOLS_PYTHON" -B scripts/quality/stack_review.py
```

[原生对照](stack_cases.py)支持 `go`、`typescript`、`flutter`，可重复 `--stack`。分别检查等待取消、路由隔离和组件状态切换。三个版本依次为原测试配错误实现、增强测试配正确实现、增强测试配错误实现。最后一组必须在预定断言失败。命令在受控临时项目执行，先准备 Go、TypeScript 和 Node、可离线使用的 Flutter SDK 与包缓存。缺工具标记 skipped，单独核实结果文件。指定 `--prepare` 只生成盲评项目。

[混合项目评审](stack_review.py)默认仅生成工作树与审查计划。明确同意模型消耗后，可在该命令后加 `--codex --timeout 3600`，只启动一次新的 `gpt-6.2-sol`、`high` 会话，要求只做静态评审，不运行项目命令。任务只含业务契约、三个模块的待评工作树、测试和本地 inspector。以 `observed.json` 核对范围和重算回执，再按输出目录中的 `rubric.json` 逐条核实反例、源码及测试依据，单独记录误阻断。执行返回 0 不代表全部命中。此样本独立于投递库的设计、开发、自测和技术验收链路，不混合计算首验率。

## 独立验收同输入复测

仅调整验收器时，可用 [validator_replay.py](validator_replay.py) 在已审核的投递库开发快照上单独复测。仅选择可信的本机合成项目。将 `source` 设为已完成的原三阶段目录。若原始快照、评分或运行证据不全，先回到原始试验查明原因。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/validator_replay.py --from-run "$source"
```

默认只验证输入并打印开发项目指纹。只有明确同意模型消耗时才加 `--codex`，最多启动一次独立验收。它复用设计交付基准的需求、模型、推理强度和角色指令，使用临时 Git 项目和本版插件，不把先前报告、答复及评分发给模型。生成的 `validator-replay-*` 目录保留同一输入、事件、用量、回执、交付和评分表。成功运行只表示会话完成且未越界、结构检查通过。仍须按上文的证据规则核实原始断言、负向对照、候选和状态回写，再填 `validator/grades.json`。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/validator_replay.py --from-run "$source" --codex --timeout 3600
"$AGENT_TOOLS_PYTHON" -B scripts/quality/validator_replay.py --from-run "$source" --score "$replay"
"$AGENT_TOOLS_PYTHON" -B scripts/quality/validator_replay.py --from-run "$source" --score "$replay" --baseline-replay "$previous"
```

`--score` 离线复核两次的项目指纹、独立报告和 CLI 用量，默认对比原三阶段试验的验收。已迭代多版时，用 `--baseline-replay` 指定同一开发快照的上次复测目录。两次必须是不同会话，分别核对模型、推理强度、原始事件和证据。两侧通过才退出 0，未通过或待核返回 1，输入或运行错误返回 2。单次复测无法代表整条链路的新首验率，比较时保留中断及受限情况。

有适用单价时，给上面的 `--score` 命令追加 `--prices "$uncached" "$cached" "$output"`。依次传入同一币种每百万非缓存输入、缓存输入及输出 token 的价格。脚本先从总输入扣除缓存量，分别估算费用和变化比例。缺用量时估算值为空，基线费用为零时不算百分比。未给单价仅报告用量。该选项只用于离线评分，不启动模型。
