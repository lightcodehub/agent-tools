# 仓库质量验证

安装后的 skill 会自行准备[工具环境](../README.md#python-工具环境)。维护本仓库时也可用下面的命令准备专属验证环境。通过 `--ensure` 获取的现成环境同样可以使用。只有准备环境这一步可能下载依赖。离线回归不调用模型，不访问远端项目或已安装的插件缓存。

```sh
python3 -m venv "$HOME/.local/share/agent-tools/validation"
export AGENT_TOOLS_PYTHON="$HOME/.local/share/agent-tools/validation/bin/python"
"$AGENT_TOOLS_PYTHON" -m pip install -r scripts/requirements.txt
"$AGENT_TOOLS_PYTHON" -B scripts/validate.py
```

解释器需要 PyYAML 和 markdown-it-py，Git 需在 PATH 中。驱动按相对脚本路径定位仓库，可从任意目录用绝对路径调用。版本、退出码和分组日志写入启动时打印的 `build/validation/quality-*/`。Git 夹具只在临时目录建立本地测试基线，退出时回收。结果复核结束后可清理对应的本轮目录。

| 检查 | 核心反例 |
| --- | --- |
| 分发与共享规则 | 两宿主版本、市场源、公共规则和解析副本不一致 |
| 工具环境 | 四份启动器和依赖锁一致、只读无写入、外部解释器、参数和退出码、失败清理 |
| 注册 | 错误目录、清单与入口不一致、重复运行、无效 YAML、预览副作用 |
| 文档 | 合法居中表、代码中的注释标记、无风险结论、空标题、真实链接与组头 |
| 最终模板与提取 | 五类设计、功能索引别名重复与漏项、API 误指功能标题、A/B 分节、报告字段及顺序、模块与实例引用、独立插件可用性、失败时不提取 |
| 设计与影响 | 功能与 API 读取边界、规范八项、跨模块错号、退役编号复用、用例与步骤及验收定位 |
| 契约 | 依赖分组、同址不同操作、局部快照、归档约定、非法 URL、中文编号、空证据 |
| 协调与交付 | 分页、恢复、冲突、原需求漏项、候选漂移、失败重试、设计重审 |
| 风险与模型基准 | 高风险小改、场景夹具、评分、同口径成本对照、重试及未知值、首验与复验分开计量、报告与运行证据一致性、九种既有故障与拒绝后状态丢失对照 |
| 变更 | 完整差异、部分暂存、旧发现丢失、伪造行号、输入漂移、未核实候选 |
| 报告 | 定义与引用、补充实例、父子事件、模块数、通过率、错误状态 |

### 共享源码与分发

修改 [共享源目录](../shared/README.md) 中的文件后，先检查 [映射](sync-shared.py) 和目标副本的实际差异。保留或合并本地独立改动再显式同步。检查命令有漂移时退出非零；写入后运行完整回归。各插件始终带齐自己的副本，运行时无需访问仓库。

```sh
python3 -B scripts/sync-shared.py
python3 -B scripts/sync-shared.py --write
python3 -B scripts/sync-shared.py --check
```

GitHub Actions 在 push、PR 和手动触发时检查 Markdown 格式，运行 Linux 与 macOS 离线回归。驱动会校验市场、共享副本、引用与锚点，复制插件到独立目录并调用入口，还会执行风险、增量复验和模型评分的离线反例。模板中指向消费项目的位置另由样例核对。测试失败可查看打印的失败日志尾部与本轮目录。CI 不申请模型凭据，不发布插件。

### 模板交付验证

按[文档交付检查](../shared/references/document-gate.md)核对设计和报告。五份设计模板只改共享源，然后同步角色副本。报告三份模板由 validator 维护。变更字段名称、枚举、定位或可选规则时，联动检查器与三组回归 `design_format_cases.py`、`report_format_cases.py`、`document_gate_cases.py`。同时核对旧材料的适用版本。JSON 提取格式发生不向后兼容的变化时升级 `schema`，不允许默默丢弃下游依赖的字段。

[工作树首验](../plugins/inspector/skills/validator/references/verify.md)的回归包括 `verify_cases.py` 的独立运行、生成草稿与写回联检，`active_cases.py` 的风险归属与独立证据，`multi_acceptance_cases.py` 的同名测试、跨模块调用与集成验收，`negative_cases.py` 的串行、并行原版对照及目标异常，`review_context_cases.py` 的同版渲染和原始补丁比对，以及 `report_draft_cases.py` 的真实回执与验收项关联。缺页、旧版证据、漏项和篡改均需保留失败用例。

### 发布候选预检

只对已审阅的可信插件快照执行。以下三种选择分别用于本地预览、暂存候选和指定提交。只读提取 Git 内容，在临时环境执行来自所选版本的代码。默认包含未跟踪且未忽略的工作树文件，不能据此确认这些文件会入库。暂存区与提交均读取原始 blob，不借用未暂存修复。脚本不修改源仓库的 Git 索引。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/quality/release_check.py --worktree
"$AGENT_TOOLS_PYTHON" -B scripts/quality/release_check.py --index --wheelhouse "$wheelhouse"
"$AGENT_TOOLS_PYTHON" -B scripts/quality/release_check.py --commit HEAD --wheelhouse "$wheelhouse"
```

根据两宿主清单分别复制每个插件，验证脚本启动与实际任务。默认使用工具解释器。指定本地 wheel 目录会按随包锁离线初始化，并核对四个 skill 能共享同一环境。CI 使用 Python 3.9 和 3.11 并验证真实依赖锁。该检查不运行宿主 UI，也不修改已安装缓存。

### 跨技术栈对照

[多栈基准](quality/benchmark.md#多栈静态评审与原生测试)将原生工具链对照与可选模型盲评分开。离线回归只生成隔离夹具，缺少工具链不能记为跨栈通过。

### 更新随包依赖

四份 `scripts/run`、`scripts/run.py` 和 `scripts/requirements.lock` 必须逐字节一致，确保任意一个 skill 可单独分发。锁定所有直接、传递依赖和支持的 Python 分支。安装只接受 wheel，并禁用二次解析依赖。修改版本时同步核对各工具的 `requirements.txt` 范围。验证时给 `AGENT_TOOLS_RUNTIME_DIR` 指定独立的临时绝对路径，分别测试冷启动、只读复用、切换版本、损坏重建与并发；不要在已安装缓存里修改锁文件或制造故障。

## 可选的真实模型验证

调整 skill 时先把历史失误变成可复现的回归。结构和引用等可确定判断的条件由随包脚本核对，入口保留职责、触发条件、权限和可验证的交付要求。具体语言或业务的反例按需放入参考文档。评估通用规则时另选未写入 skill 的业务题，固定两版使用的题目、评分依据、模型和推理强度。逐项核实漏检、误报、越权及缺证，再比较用量。缩短入口本身不能证明调用成本下降。

[多场景质量基准](quality/benchmark.md)支持明确选择场景、重复试验、按证据评分和记录成本。另有[设计到验收的单次对照](quality/benchmark.md#设计到验收的单次对照)，按相同需求逐阶段检查成稿、持久断言和独立结论。若只改了验收流程，可用[同一开发快照复测](quality/benchmark.md#独立验收同输入复测)，无需重跑设计和开发。默认不调用模型。以下为原有的单次冒烟入口。

只有明确要求运行真实模型时才启用。需要已登录的 Codex CLI，会向所选模型发送合成项目及本地 validator 内容，消耗模型额度。保留工作区沙箱，在临时项目调用 `gpt-6.2-sol`、`high`，使用临时会话并忽略用户配置。隔离测试的目的为评估当前仓库插件，不能验证宿主已安装版本的自动选用。

```sh
"$AGENT_TOOLS_PYTHON" -B scripts/validate.py --codex
```

复核 `review.md` 和本轮回执。应在暂存副本识别缺少生产依赖、重复键仍执行策略、拒绝时计数增加及测试只覆盖基类。工作树含未暂存修正，不能将工作树结果算给提交候选。只检查工具退出码或问题数量不足以判定真实模型质量。

需要复验时，在同一临时项目中保留上轮对账 JSON，先核实项目、范围、阻断数和结果指纹。仅修正一部分问题时，仍存在的项应逐条定位到新候选。完成修复后再用干净会话复核，排除旧结论污染。对新功能另做设计、开发自测及独立验收，抽取关键保护做负向对照。
