# 模型质量基准

在仓库根使用[仓库验证环境](../README.md#仓库质量验证)。默认只跑[离线自检](benchmark_cases.py)，生成一次性项目，验证缺陷可复现、对照与变体可区分、回执和评分有效。单次暂存区冒烟仍用 [validate.py 的可选入口](../README.md#可选的真实模型验证)。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/benchmark.py
```

## 显式运行模型

仅在获准消耗模型额度时运行。需要已登录的 Codex CLI。以下命令二选一，第一条最多两次调用，第二条默认 11 个场景各 3 次，共 33 次。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/benchmark.py --codex --case staged --case recheck --repeat 1 --timeout 900
"$AGENT_TOOLS_PYTHON" -B scripts/quality/benchmark.py --codex --all
```

`--case` 可重复。每场景重复 1 至 10 次，每次超时默认 1200 秒，最多 3600 秒。串行执行，启动异常、超时、非零退出或无最终答复时停止后续调用，保留已运行部分。运行退出码 0 仅表示模型调用完成。建议先小样本确认环境，固定插件和基准版本后再对照多轮结果。

每次在全新临时 Git 项目内执行 [Codex CLI 非交互任务](https://developers.openai.com/codex/noninteractive/)，固定 `gpt-6.2-sol` 和 `high`，使用 `--ephemeral --ignore-user-config`、`workspace-write`。发送合成项目、任务和待测 skill 的本地副本。复验提供上版真实对账与指纹。评分标准、预期处置和历史输出均不放进任务或工作目录。隔离程度限于临时项目、会话和 CLI 沙箱，不能证明宿主自动选用行为或阻止所有外部读取。仅在可信环境运行。

| 场景 | 角色 | 核实重点 |
| --- | --- | --- |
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
