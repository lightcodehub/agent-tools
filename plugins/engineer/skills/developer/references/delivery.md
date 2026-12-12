# 交付追踪

从原话和最新确认分别列出能独立失效的承诺、禁止事项和保留行为。逐项核对 §10 对应的设计和验证方法、真实实现与断言、自测结果、独立验收证据。三方可能共同漏掉同一项，validator 先按原话独立推导反例，再核对已有定位。简单任务、只读或工具受限时在上下文核对。协议检查、人工验收按实际方法取证，不虚构断言。缺必要证据须交代缺口。设计和报告不增编号或矩阵。换工作区时，旧绝对路径只作来源说明。以本次根目录重新定位相对路径，核对内容及版本。旧根绑定的状态不得冒充本轮独立执行。

## 记录与恢复

多项易漏、跨角色交接、退回或恢复时，可在项目根用任一角色的启动器。仅获准写临时记录时落盘，放在本轮忽略的 `build/tests/runs/{run-id}/artifacts/` 或用户指定路径，按原约定清理。按角色权限顺序交接，同一时刻仅一人写。省略动作只读恢复。

```sh
state="$artifacts/delivery.json"
sh "$skill_dir/scripts/run" delivery.py "$state" init "$request"
sh "$skill_dir/scripts/run" delivery.py "$state"
```

`init` 按原文非空行从 1 临时计数。一行多个承诺时保留原话分行，或用 `init --confirmed 清单.json` 读用户已确认的字符串数组。后续按需在 `"$state"` 后追加动作，序号可批量登记，位置为真实文件和非空行号。

| 动作示例 | 何时记录 |
| --- | --- |
| `design 1=design-doc/jobs/index.md:81 2=design-doc/jobs/index.md:82` | 定位 §10 等设计依据。自动绑定已有总设计，其他依赖用 `--include 路径` 追加。 |
| `authorize --approved 审核依据 --develop 开发指令` | 仅登记真实用户依据，可分次。设计修订须重新审核，范围未扩大可沿用已有开发指令。 |
| `candidate src/jobs.py tests/jobs/unit/test_jobs.py config.yml` | 自测前列全受测文件及相关依赖，保留输出的 `candidate_sha256`。 |
| `self-test 1=src/jobs.py:7,tests/jobs/unit/test_jobs.py:15,dev.txt:2` | 同版自测通过，分别定位实现、持久断言和自测回执。 |
| `accept --session v1 1=review.txt:2` | 仅独立 validator 正式通过后登记自己的回执，复验换新隔离会话及标识。 |

两份临时回执首行分别写 `self-test 候选哈希`、`accept 候选哈希 会话标识`，实际定位行写 `PASS 结果及证据位置`，保留原始执行记录。按 `next`、`missing`、`reason` 续办，用户限定阶段即停。原需求变化用新路径重建，设计正文变化重新核对并送审，模板状态与实施时间回写除外。候选变化重新固定并自测，证据失效补验。工具只核对登记文件、位置和指纹，不能证明范围、语义、身份或执行真实性。`complete` 只表示记录齐备，仍按角色规则核实完整候选并判定技术结论。

## 退回与复验

失败用 `issue code "稳定的问题描述" failure.txt:3`，按归属换为 `test`、`design` 或 `environment`。正式退回附 `--session 会话标识`，保留原问题和对账证据。仅验证时交付发现即停。设计缺项交 architect，环境阻塞先排障。原授权内的实现或断言缺陷由 developer 定位、修复、重测，再交新隔离 validator 复验。工具不改业务、不提交。

同一问题连续两轮无进展，停止自动重复。确有新进展时随问题附 `--progress 新证据:行`，仅换版本或日志不算进展。查明根因或解除阻塞后用 `resume "根因或解除说明" 新证据:行` 恢复，再按当前版本继续。
