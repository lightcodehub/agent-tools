# designer

为新项目、功能迭代和存量补档提供软件设计。按[安装说明](https://github.com/lightcodehub/agent-tools#readme)安装 designer，在项目会话中调用 architect，给出需求或需要补档的模块。

```text
/designer:architect 为订单导出功能编制设计文档
```

可预先约定“审核通过后开发并验收”。通过后由原对话协调独立开发和独立验收，无需手动切换插件。原对话等待各方交回结果，集中核实同版证据，发现缺口时追查。仅设计时止于送审。详见 [architect 用法](skills/architect/README.md)。

设计阶段会从关键行为推导反例。例如，订单导出在排队期间可能失去访问权限，设计需说明何时检查权限、拒绝后能否生成文件，以及如何验证这些行为。

按影响选择设计深度，小改动只更新受影响内容，高风险行为明确故障时点和验收依据。

多承诺、跨角色或断点恢复可按[交付追踪](skills/architect/references/delivery.md)记录尚缺的原始要求和证据。简单修改按需核对，保留审核和授权边界。

## Python 工具环境

首次需要依赖时，启动器按 `scripts/requirements.lock` 自动准备三个插件共享的独立环境，后续复用并按需修复，不改业务依赖和命令。优先用 `uv`，不可用时回退到系统 Python 3.9+ 的 `venv` 和 `pip`。缺少 Python 3.9+ 时，`uv` 可下载 Python 3.11。已有 Python 时，标准库脚本和 `--help` 无需装包。

默认目录为 `~/.local/share/agent-tools/runtime/python/`。`AGENT_TOOLS_RUNTIME_DIR` 可指定其他绝对路径，`AGENT_TOOLS_WHEELHOUSE` 可指向备齐锁定依赖的本地 wheel 目录（绝对路径）。指定 `AGENT_TOOLS_PYTHON` 时直接使用该解释器，不向其中安装依赖。

将 `skill_dir` 设为所用 skill 的绝对路径。用 `sh "$skill_dir/scripts/run" --ensure` 预先准备并查看环境，`--no-install --ensure` 仅检查。只读、禁止安装或禁止联网时，在脚本名或 `--ensure` 前加 `--no-install`，即使已备好 wheel 也不安装。Windows 无 `sh` 时将 `sh "$skill_dir/scripts/run"` 换为 `py -3 -I -B "<skill目录>/scripts/run.py"`。

查看环境和占用用 `--status`，重建用 `--rebuild`。清理先用 `--prune` 预览，核实没有直接运行环境解释器的进程后才可用 `--prune --apply`。保留各锁的当前环境和上一可用环境，跳过使用中及来源不明的目录。

## 文档格式与复用

按[随包模板检查](skills/architect/references/document-gate.md)核对每次成稿或回写的最终版本。支持只读诊断和按需提取可追溯的结构化内容。
