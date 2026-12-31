# sfmp-std

联邦记忆池治理算子包：把《SFMP 联邦记忆池仿真报告》（zr-sfmp-memory-pool）中的语义去重、冲突消解、记忆分层、联邦汇聚四类机制收编为纯标准库、可独立运行的 Python 包。

- 收编：元极恒一 / 火斗云智AIOS · Ω₀⊂⊙∞⊂Ω
- 许可：Apache-2.0（白皮书未述许可，按产线惯例选定）
- 依赖：无（纯标准库，Python ≥ 3.8）

## 算子一览

| 算子 | 能力 | 说明 |
| --- | --- | --- |
| DEDUP-01 | 语义去重 | 剥离「（补充说明N）」「【冲突版本N】」修饰后缀后归一比对，同内容异 key 合并为主条目＋dup 别名 |
| DEDUP-02 | 跨节点重复合并 | 同 key 同内容异源按白皮书口径视为独立冲突而非重复 |
| CONFLICT-01 | 同 key 冲突消解 | 置信度最高者为主值；并列时按来源节点历史采纳数决胜；再并列保持现状不静默换主 |
| CONFLICT-02 | 冲突版本链 | 被消解版本入 append-only 审计层，不丢失任何一版 |
| LAYER-01 | 记忆分层 | short / long / truth 三层；long 晋级线可配（默认 0.85），access 计数触发 short→long |
| CONF-01 | 置信度评分 | 条目级置信度贯穿消解与分层，权重可配 |
| FED-01 | 联邦汇聚 | 入池→去重→消解→分层→报告，产出 MergeReport（节点贡献度、层级分布、冲突链） |
| FED-02 | 跨节点传输 | 占位 `NotImplementedError`（依赖真实联邦网络通道，未收编） |

## 安装与使用

```bash
pip install sfmp-std
```

```python
from sfmp_std import MemoryPool, MemoryEntry, run_demo

pool = MemoryPool()
report = pool.federate([
    MemoryEntry("rule.zero_cost", "默认零成本，付费需审批", "node-a", 0.9),
    MemoryEntry("rule.zero_cost.dup1", "默认零成本，付费需审批（补充说明1）", "node-b", 0.9),
])
print(report.as_dict())
```

CLI：

```bash
sfmp-std run       # 对内置白皮书仿真数据集跑一轮汇聚
sfmp-std status    # 池状态与层级分布
sfmp-std demo      # 同 run，复现白皮书报告口径
sfmp-std selftest  # 内置自检
```

## 边界声明

本包收编的是联邦记忆池的治理算子本身，不复刻体系内部基础设施（真实多节点网络、Merkle 主链存储、记忆网关 V3.1 上报协议）。内置 demo 数据集为白皮书仿真报告的浓缩口径，用于验证算子行为可对账。
