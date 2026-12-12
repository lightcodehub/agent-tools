# 执行测试并采集回执

已获准执行测试、写临时证据，且项目是 Git 根目录、`/build/` 已忽略时，用本角色的 `scripts/run`。仅传已核实的项目测试命令。测试进程拥有当前权限，先检查项目配置和钩子。命令行、实例名和日志会落盘，避免传入密钥。严格只读、已有运行器自建目录或框架不兼容时，沿用[测试管理](test-management.md)的证据要求，按实际权限和能力记录限制。

```sh
sh "$run" test_run.py --root "$project_root" --role developer --module outbox -- python3 -B -m unittest discover -s tests/outbox/unit -v
sh "$run" test_run.py --root "$project_root" --role validator --module outbox -- python3 -B -m unittest discover -s tests/outbox/unit -v
```

分别由开发者和独立验收者按职责运行。替换模块、项目解释器与参数。运行器在项目根目录执行 `--` 后的单条命令，不解释 shell 语法。默认 `--timeout 600` 秒。负向对照在 `--` 前加 `--phase negative`，自行准备与核实变体，恢复后重新跑正常测试。该标志只区分记录，失败仍须检查实际触发原因。

| 项目命令 | 采集方式 |
| --- | --- |
| `python3 -B -m unittest …` | 同一解释器用 `-c` 调用 `unittest.main`，观察逐例及 `subTest` 事件，成功父方法不重复计数。保留 `events.jsonl` 与 `unittest.log`，日志方法数可小于实例数。事件的 `source` 标明测试类所在文件，子测试沿用父测试文件。跨模块同名实例须分别核对来源。 |
| `pytest …` 或 `python3 -B -m pytest …` | 自动指定本轮 JUnit XML、缓存与临时目录，不另传 `--junitxml` 或 `--basetemp`。其他支持 JUnit 的命令可在其输出路径参数使用字面量 `{junit}`。 |
| `go test -json -count=1 …` | 核对包和测试的结束事件，成功父级与子测试分开处理。 |
| `dart test --reporter json …` 或 `flutter test --machine …` | 按事件 ID 关联，排除隐藏的成功事件，核对延迟错误和完成标志。 |

每次创建唯一的 `build/tests/runs/{run-id}/`。子进程可读 `TEST_RUN_ID`、`TEST_DATA`（本轮 `data/{module}` 绝对路径）、`TEST_ARTIFACTS`（本轮 `artifacts` 绝对路径）。项目按用例及参数隔离数据，配置其他缓存、覆盖率等输出并回收进程及外部资源。运行器在结束时清理本轮模块临时数据。中断后核实残留，按设计保留和清理证据。

Go、Dart 与 Flutter 的标准错误单独保存在本轮 `stderr.log`。Python 运行时使用本轮独立字节码缓存，避免同秒改动读到旧版本。标准输出只给 JSON 摘要。`receipt` 指向同轮 `artifacts/receipt.json`，包含命令、环境、带时区起止时间、退出码、候选指纹、实例 `cases` 和统计 `counts`。交接时保留原始日志 `log` 与结构化事件 `events`，用于校验摘要和重算实例。当前与历史回执均须核对命令、原参数、执行参数和事件中的运行环境。保留错填或失效的旧回执，另跑正确命令，交接时明确选择有效记录。按需读取失败片段。退出 0 仅表示本次命令有可识别实例、全部通过且执行前后快照一致。退出 1 检查 `status` 和 `reason`，区分失败、错误、跳过、未运行、证据不明。退出 2 先排查参数或落盘条件。未识别的命令即使退出 0 也不能据此判通过。

将实例按真实测试名称、参数与断言映射到设计用例。嵌套、重复名称、框架合并结果及父级异常要逐项核实，无法区分则补充取证。另核对计划范围、依赖版本、外部服务、断言充分性和实际隔离，回执本身不能证明覆盖完整或独立验收成立。
