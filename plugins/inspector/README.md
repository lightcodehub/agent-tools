# inspector

对已有实现执行代码审查、测试验证和技术验收。按[安装说明](https://github.com/lightcodehub/agent-tools#readme)安装 inspector，在项目会话中指定设计文档或待验收范围。

```text
/inspector:validator 按 design-doc/index.md 验收本次实现
```

功能开发后可直接验收工作树。从设计启动的完整流程由原对话在开发自测结束后另起独立 validator；退修后每次都用新的验收会话。只交暂存内容时单独核对索引和实际受测版本。也支持提交和 PR 的分批审查与跨模块复核。只评审时保留原报告，正式交验时核对同版覆盖和报告证据。

常规变更用[评审协调器](skills/validator/references/coordinator.md)按页获取证据，检查点绑定实际快照。只读或无法安全创建临时目录时使用原只读清单。

[validator 用法](skills/validator/README.md)

先根据原始要求独立推导反例，按[专项检查](skills/validator/references/review/index.md)审查实际风险。大型修复支持[增量复验](skills/validator/references/change-review.md#增量复验)，测试结论必须来自本轮。

## Python 工具环境

首次需要依赖时，启动器按 `scripts/requirements.lock` 自动准备三个插件共享的独立环境，后续复用并按需修复，不改业务依赖和命令。优先用 `uv`，不可用时回退到系统 Python 3.9+ 的 `venv` 和 `pip`。缺少 Python 3.9+ 时，`uv` 可下载 Python 3.11。已有 Python 时，标准库脚本和 `--help` 无需装包。

默认目录为 `~/.local/share/agent-tools/runtime/python/`。`AGENT_TOOLS_RUNTIME_DIR` 可指定其他绝对路径，`AGENT_TOOLS_WHEELHOUSE` 可指向备齐锁定依赖的本地 wheel 目录（绝对路径）。指定 `AGENT_TOOLS_PYTHON` 时直接使用该解释器，不向其中安装依赖。

将 `skill_dir` 设为所用 skill 的绝对路径。用 `sh "$skill_dir/scripts/run" --ensure` 预先准备并查看环境，`--no-install --ensure` 仅检查。只读、禁止安装或禁止联网时，在脚本名或 `--ensure` 前加 `--no-install`，即使已备好 wheel 也不安装。Windows 无 `sh` 时将 `sh "$skill_dir/scripts/run"` 换为 `py -3 -I -B "<skill目录>/scripts/run.py"`。

查看环境和占用用 `--status`，重建用 `--rebuild`。清理先用 `--prune` 预览，核实没有直接运行环境解释器的进程后才可用 `--prune --apply`。保留各锁的当前环境和上一可用环境，跳过使用中及来源不明的目录。

## 文档格式与复用

按[随包模板检查](skills/validator/references/document-gate.md)核对每次成稿或回写的最终版本。支持只读诊断和按需提取可追溯的结构化内容。
