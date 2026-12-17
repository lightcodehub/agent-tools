# engineer

按设计实现功能、修复缺陷并编写测试，也提供项目 skill 的注册工具。按[安装说明](https://github.com/lightcodehub/agent-tools#readme)安装插件。

| 入口 | 用法 |
| --- | --- |
| [developer](skills/developer/README.md) | `/engineer:developer 按 design-doc/index.md 实现并交验` |
| [discover-skills](skills/discover-skills/SKILL.md) | `/engineer:discover-skills /path/to/project both`，最后一个参数可选 `codex`、`claude` 或 `both`。 |

developer 在 Claude Code 中通过 [`effort`](https://code.claude.com/docs/en/skills#frontmatter-reference) 请求 `medium`，实际强度取决于模型支持和环境变量。Codex 主会话沿用当前设置。由 architect 派生的开发会话默认请求 `medium`，新建的独立验收会话默认请求 `high`，以用户指定和宿主支持为准。discover-skills 不指定强度。

developer 按依赖和风险安排实现、自测与[阶段自审](skills/developer/references/self-test.md#阶段自审)，核实接入点和关键断言。独立小改可合并检查，保留各步及修前与修后结果。提交前核对拟提交内容与受测版本，按交验范围提供同版[自测回执](skills/developer/references/self-test.md)。不自动提交。

多承诺、跨角色或断点恢复可按[交付追踪](skills/developer/references/delivery.md)记录尚缺的原始要求和证据。简单修改按需核对，保留审核和授权边界。

## Python 工具环境

首次需要依赖时，启动器按 `scripts/requirements.lock` 自动准备三个插件共享的独立环境，后续复用并按需修复，不改业务依赖和命令。优先用 `uv`，不可用时回退到系统 Python 3.9+ 的 `venv` 和 `pip`。缺少 Python 3.9+ 时，`uv` 可下载 Python 3.11。已有 Python 时，标准库脚本和 `--help` 无需装包。

默认目录为 `~/.local/share/agent-tools/runtime/python/`。`AGENT_TOOLS_RUNTIME_DIR` 可指定其他绝对路径，`AGENT_TOOLS_WHEELHOUSE` 可指向备齐锁定依赖的本地 wheel 目录（绝对路径）。指定 `AGENT_TOOLS_PYTHON` 时直接使用该解释器，不向其中安装依赖。

将 `skill_dir` 设为所用 skill 的绝对路径。用 `sh "$skill_dir/scripts/run" --ensure` 预先准备并查看环境，`--no-install --ensure` 仅检查。只读、禁止安装或禁止联网时，在脚本名或 `--ensure` 前加 `--no-install`，即使已备好 wheel 也不安装。Windows 无 `sh` 时将 `sh "$skill_dir/scripts/run"` 换为 `py -3 -I -B "<skill目录>/scripts/run.py"`。

查看环境和占用用 `--status`，重建用 `--rebuild`。清理先用 `--prune` 预览，核实没有直接运行环境解释器的进程后才可用 `--prune --apply`。保留各锁的当前环境和上一可用环境，跳过使用中及来源不明的目录。

## 文档格式与复用

按[随包模板检查](skills/developer/references/document-gate.md)核对每次成稿或回写的最终版本。支持只读诊断和按需提取可追溯的结构化内容。
