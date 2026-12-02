# Context Compact 调研示例

以下范围、数量、分类与目录是这次调研的示例。后续 survey 按实际研究问题选择和补充。

- **问题**。TextGrad 的增量更新持续增加 token。调研怎样在固定预算下压缩或管理上下文，保留后续更新能力。用户提出的「积累、压缩、择优、继续更新」作为待考察方案，相邻的高效上下文管理方法也可纳入。
- **纳入条件**。必读 *Context Language Models*。至少选 10 篇，以通过 prompt 或 context engineering 实现的 training-free 方法为主。经典工作和参数化工作各最多 5 篇。论文同时给出冻结与参数化路径时，记录本次采用的路径及哪些组件需要训练。
- **检索和提取**。检索词可包含 `context compression`、`context compaction`、`agent memory`、`long-horizon agent` 和 `textual gradient`。可按单次任务轨迹、跨样本策略、优化器历史来区分压缩对象。可提取触发时机、信息恢复方式、更新操作、验证信号和计算代价。单次压缩效果和压缩后多轮更新的效果分别对应各自的实验证据。
- **综述写作**。用中文摘要概括问题、主要结论及证据边界。在比较分析中讨论哪些跨轮更新需求会改变压缩策略的选择。若多个方法可以按压缩对象、触发条件、预算和多轮实验证据归纳，用表格呈现并在正文解释机制差异。
- **翻译和归档**。本次在 `Context_Compact/` 保存单栏中文综述 PDF、论文索引和入选论文原版，并跟踪逐篇全文中译。节译与 brief 标注各自覆盖范围，与全文译稿分目录保存。

```text
Context_Compact/
├── 综述.pdf
├── 论文索引.md
├── papers/
└── translations/
    ├── full/
    ├── excerpts/
    └── brief/
```
