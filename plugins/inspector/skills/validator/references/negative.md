# 受控负向验证

只在已审阅的可信项目中执行获准的命令。副本用于隔离文件改动，不是安全沙箱。先明确设计要求、目标断言、唯一故障点和预期失败消息。默认 Python unittest 或有明确异常类型和消息的 JUnit XML（命令参数中用 `{junit}`），支持的命令边界见[执行器](test-run.md)。

```sh
sh "$run" --no-install verify.py negative --root . --module calc -- python3 -B -m unittest discover -s tests/calc/unit -v -k '{test}' <<'JSON'
[["错误运算符","calc.py","x + 2","x - 2","test_calc.Contract.test_sum","-1 != 3"]]
JSON
```

示例假定原测试断言 `add(1)` 返回 `3`。对象格式可使用 `label,path,old,new,test,signal,exception`。每项只替换一次生产源码文本，不能改测试。默认异常类名为 `AssertionError`，明确核实其他预期异常时写真实类型。信号是异常消息内的非空连续文本，选能区分目标错误的片段，不能用通用异常或退出码替代。只有目标测试被破坏且同组其他结果没有异常时才算检出。变更前后必须用同一组命令与实例。每组原版对照及每个变体都在新副本运行。

`DETECTED` 表示此次指定错误能被检出。超时、夹具问题、原版未过、无法判定或变体未被检出都不能算成功，逐项查看 `reason` 和日志。按同版候选核对回执与原始事件，随后在正常候选上独立回归。只在报告 C 节记录故障对照，不混入正常结果。支持范围以外的语义故障继续用审阅过的受控副本或注入点，保留实际边界和证据，不能降低必要的验收范围。
