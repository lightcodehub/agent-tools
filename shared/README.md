# 共享文件

`assets/` 中的五份设计模板为各角色的共同源，`scripts/` 与 `references/` 维护各分发副本。三份报告模板在 inspector 的 `skills/validator/assets/` 维护。插件发布时使用各自目录里的普通文件，不在运行时跳到此目录。目标清单见 [sync-shared.py](../scripts/sync-shared.py)。

修改源文件后，先运行 `python3 -B scripts/sync-shared.py --check` 查看差异，确认目标副本的改动已合并。用 `--write` 将源文件写入指定副本，再按[验证指南](../scripts/README.md#共享源码与分发)核对版本、链接和回归。引用以生成后的 skill 目录为基准。
