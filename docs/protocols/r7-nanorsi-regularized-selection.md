# R7 nanoRSI 风格正则化选择协议

状态：首版实现，默认不替换现有 Pareto selector；可通过 `ExperimentConfig.selection_mode="regularized"` 显式启用。

## 目标

吸收 nanoRSI/RRSI 的三项选择约束：

1. 候选不得低于历史最佳分数减去噪声带。
2. 超过噪声带的收益必须支付对应的成本增长。
3. 噪声带内的候选只能通过成本下降或结构探索获得正则化效用。

实现位于 `src/loom_evolve/regularized_selector.py`，由 `EvolutionExperiment` 在正则化模式下用于每代的 incumbent/候选筛选。默认的 `selection_mode="pareto"` 保持原有循环行为。

## 纯判定边界

`RegularizedSelector` 只接收 incumbent、候选评测、历史最佳分数、噪声带和结构组件，返回 `SelectionDecision`。

它不写 archive，不改变 workspace，不调用 `SpecBoundary.promote`，也不执行部署。通过选择判定只表示候选可以进入后续实验或人工晋升流程。

## 选择规则

历史分数门槛先于其他规则：

```text
candidate_score >= historical_best - noise_band
```

成本值必须是非负数。负的 incumbent 或 candidate 成本会被拒绝，`SelectionDecision.reason`
记录 `negative cost is rejected`。零成本采用确定性规则：incumbent 与 candidate 都为零时
`cost_delta=0`，candidate 为零且 incumbent 为正时 `cost_delta=-1`，incumbent 为零且
candidate 为正时 `cost_delta=+∞` 并拒绝。这样保留无收费的确定性运行语义，同时不会把
相对成本的未定义分母静默归零。

当候选相对 incumbent 的分数增益超过噪声带时，成本增幅必须满足：

```text
cost_delta <= beta0 + beta1 * score_delta
```

当收益处于噪声带内时，选择器计算：

```text
score_weight * score_delta
- cost_weight * cost_delta
+ novelty_weight * structural_novelty
```

正则化效用必须大于零。

## 证据边界

结构新颖性只表示候选触及了尚未尝试的组件。它不表示组件已经改善能力，也不替代 placebo、IID random、retry/best-of-N、majority-vote 和 textbook single-step 基线。

噪声带是实验协议提供的显式参数。当前选择器不声称提供统计显著性检验，也不修正多候选搜索造成的最大值偏差。真实实验必须记录噪声带的来源、seed、任务数、候选数、成本和所有候选的判定。

## 与治理层的关系

选择器属于 `loom-evolve` 的实验策略。预算、sealed evaluator、journal、mutation policy 和 promotion gate 仍由 `loom-runtime` 强制。任何候选晋升都必须继续经过 runtime boundary 和人工审批。

## 遗忘与修剪原语

`src/loom_evolve/retention.py` 提供可复用的 `RetentionPolicy`，用于需要持续自改进的
规则/记忆存储。调用方提供 `RetentionEntry` 集合和当前时间；策略把时间戳规范化到 UTC
后按真实经过时间（`now - created_at >= max_age`）淘汰过期条目，夏令时切换不偏移过期
时刻，`timedelta.max`/`datetime.max` 等合法极值不会溢出；再按最近使用时间（同值时按
key）确定性淘汰至 `max_entries`。`retained`/`evicted` 按（最近使用 UTC 时刻, key）
排序、`expired` 按 key 排序，输出与输入迭代顺序无关。标记为
`constitutional=True` 的条目永不因过期或容量被删除；若受保护条目本身超出容量，结果以
`capacity_exceeded=True` 明确报告，禁止静默破坏宪法层。该原语不修改本仓 append-only
`Archive`，也不自动连接真实自改进循环；loom-agent 等调用方须显式消费并审计返回的
`expired`/`evicted` 列表。
