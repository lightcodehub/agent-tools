---
name: discover-skills
description: 由用户显式调用，发现当前项目已有的 skill，通过相对软链接注册到所选的 Codex、Claude Code 或两者，并清理对应目录中的失效链接。适用于首次接入、新增库或项目迁移后的注册维护。
argument-hint: "[项目路径] [codex|claude|both]"
disable-model-invocation: true
---

# 发现并注册项目 skill

仅在用户主动调用或明确要求发现、注册时执行。只处理指定项目及显式附加的库，不自动重扫、监控、执行或修改发现的 skill。

## 执行

按[发现与注册用法](references/usage.md)确定参数。默认当前项目根和当前宿主（`codex` 或 `claude`），宿主不明先询问，只有用户要求两者才选 `both`。用本 skill 的真实目录作为 `skill_dir`，额外库用 `--library-root <库路径>`。例如在 Codex 下执行一次：

```sh
sh "$skill_dir/scripts/run" register_skills.py "$project_root" --agent codex
```

只读预览在脚本名前加 `--no-install`，末尾加 `--dry-run`。禁安装、禁联网或缓存不可写时也须加 `--no-install`。指定 `AGENT_TOOLS_PYTHON` 时只用该解释器。[工具环境](../../README.md#python-工具环境)缺 Python 或 PyYAML 时报告阻塞，不改业务环境，不误报无可发现项。

## 范围

正常调用让脚本直接创建相对软链接，无需逐项确认。写入仅限所选项目的 `.agents/skills/`、`.claude/skills/` 或两者共同指向的项目内 `skills` 目录。归属不明时保留并报告。只清理确认失效的直接链接本身，保护目标、普通文件和目录、有效入口、清单有误或权限不足的入口。不覆盖冲突、不猜来源，不写全局或未选宿主的独立目录。

按[输出与验证](references/usage.md#输出与验证)报告清理、新增、已有、冲突、跳过与失败数量，列出清理路径、原目标和原因。预览区分计划和实写。部分失败保留诊断及成功项，无候选也报告残留清理。非零退出说明未完成项，不循环重试。复核入口与清单，未查宿主列表不宣称当前会话已加载。
