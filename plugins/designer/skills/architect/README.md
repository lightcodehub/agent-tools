# architect

为新项目规划架构，为功能迭代编制详细设计，或根据已有实现补齐设计文档。交付物包括项目总设计和相关模块设计。

按原始需求逐项核对功能、测试和验收条件。局部迭代只更新受影响的设计与引用，也会核对未改动的调用方。仅要求核查时只列发现及影响。

迭代保留既有用例编号，按[影响范围](references/scoped-reading.md#设计影响定位)追踪功能、接口、用例和验收条件。遇到状态、部分失败、并发、兼容等具体问题，可单独参考[设计示例](references/conditional-design.md#按场景取例)。

在 `/designer:architect` 后说明项目目标、需求或模块范围。有相关材料时附上路径。默认在收到成稿时审核并决定是否开发。也可以预先说明“审核通过后直接开发”，或限定本次只做设计。

```text
/designer:architect 根据 requirements.md 编制项目设计
/designer:architect 为现有订单模块补齐设计文档
```

每次交付按[标准模板检查](references/document-gate.md)核对最终文件。同时核对总索引、模块定义和接口字段，保持来源可定位。

[项目环境和风险盘点](references/preflight.md)仅用于定位。检查输出包括契约反例与可定位的候选用例。
