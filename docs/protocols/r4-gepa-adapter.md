# R4 — GEPA adapter 协议兼容层

状态：协议兼容实现（2026-12-26）。对应 `docs/roadmap.md` R4。
模块：`src/loom_evolve/gepa_adapter.py`；测试：`tests/test_r4_gepa_adapter.py`。

## 目标与定位

让外部 GEPA 风格优化器（gepa-ai/gepa，被 DSPy/ADK/MLflow 等复用）通过两方法
adapter 驱动本仓候选评估，数据源为 loom journal/trace 与脱敏 dev 失败证据。
duck-typed 兼容，**不新增对 gepa 的硬依赖**；治理红线（boundary 提交、密封隔离、
脱敏白名单）不随优化器外置而放松。

## 接口

```python
from loom_evolve.gepa_adapter import LoomEvolveGEPAAdapter, EvaluationBatch

adapter = LoomEvolveGEPAAdapter(executor, boundary=gate, seed=0)

eval_batch = adapter.evaluate(batch, candidate, capture_traces=False)
# -> EvaluationBatch(outputs, scores, trajectories, objective_scores=None)

dataset = adapter.make_reflective_dataset(candidate, eval_batch, components_to_update)
# -> {component: [record, ...]}
```

- `batch`：`EvaluationTask` 形状的任务序列（`id`/`split`/`build_input(seed)`/`check(output)`），
  与 `CascadeEvaluator` 共用同一 executor 契约
  `executor(candidate, task, seed, inputs) -> TaskRun`。
- `evaluate` 对 batch 逐任务运行候选，`outputs`/`scores` 按 batch 顺序对齐，
  score 取 `task.check(...).score`（部分分为一等指标）。
- `capture_traces=True` 时 `trajectories` 为逐任务字典：
  `task_id`/`split`/`seed`/`success`/`journal_ref`（来自 `TaskRun.journal_ref`，
  指向落盘 journal 的引用而非内容）/`failure`。`failure` 仅在 **dev split 且失败**
  时由 `SealedEval.sanitized_failure` 构造；sealed/validation 恒为 `None`。
  未请求捕获时 `trajectories is None`。
- `make_reflective_dataset` 只输出白名单字段：
  `task_id`/`input_sha256`/`output`/`success`/`score`/`error_categories`。
  输入只以 sha256 摘要出现；sealed 答案、凭据、评估器内部对象一律不进入。
  trajectories 中出现任何非 dev split 记录即抛 `ValueError`（整批拒绝，不做静默过滤）；
  未捕获 traces 时抛 `ValueError`。
- 组件名映射到候选字段：llm/agent 节点 id → 该节点 prompt；`harness:<key>` →
  harness 参数（如 `harness:max_steps`）。未知组件名抛 `ValueError`。
  可用集合见 `adapter.component_names(candidate)`。
- attach `GovernedBoundary` 时，`evaluate` 在**任何 executor 调用之前**执行
  `boundary.submit(candidate)`；运行时拒绝（宪法违规、policy deny、预算超限、
  重复候选）以 `GateRejected`/`BudgetExceeded` 原样抛出，事件落
  `boundary.journal.jsonl`。

## 与真实 gepa 库对接

真实 gepa 的候选是 `dict[str, str]`（组件名 → 文本），而本仓候选是带
`candidate_id` 哈希的冻结 `Candidate`。`candidate_from_components` 提供受限翻译：
llm/agent 节点 id 映射为 `SetPrompt`，`harness:<key>` 映射为受边界约束的
`SetHarnessParam`（数值字符串会先解析为数值，非法值拒绝）。最多三个组件修改仍由
`apply_patch` 强制，未知组件与非文本 prompt 都拒绝。

```python
from loom_evolve.gepa_adapter import LoomEvolveGEPAAdapter

adapter = LoomEvolveGEPAAdapter(
    executor,
    boundary=gate,
    seed=0,
    base_candidate=base_candidate,
)
eval_batch = adapter.evaluate(
    trainset,
    {"n0": "GEPA's current prompt", "harness:max_steps": "12"},
    capture_traces=True,
)
dataset = adapter.make_reflective_dataset(
    {"n0": "GEPA's current prompt", "harness:max_steps": "12"},
    eval_batch,
    ["n0"],
)
```

将 `base_candidate` 传给 adapter 后，`evaluate` 和 `make_reflective_dataset` 都接受
GEPA 的组件映射；映射会先转换为新的 `Candidate`，再沿用同一受治理评估路径。
晋升仍走人工审批，gepa 的“接受新候选”不等于本仓晋升。
## 已做验证与诚实局限

- `uv run --with gepa` 导入级 smoke（2026-12-26，gepa 自 PyPI 临时安装，
  未加入依赖）：真实 `gepa.core.adapter.EvaluationBatch` 字段为
  `outputs/scores/trajectories/objective_scores/num_metric_calls`；本仓
  `EvaluationBatch` 提供前四者，缺 `num_metric_calls`。检查其引擎源码
  （`gepa.core.engine`）只读取 `outputs/scores/objective_scores`，不读取
  `num_metric_calls`，故属性级兼容成立。
- 未做真实 `gepa.optimize` 端到端验证（需要 reflection LLM key 与真实预算）；本仓
  已用零 key 确定性测试验证 `dict[str, str]` → `Candidate` 翻译及 adapter 两方法的
  评估/反思路径。R4 的真实外部优化器运行仍待后续环境验证。
- 反思记录不做逐节点归因：所有 dev 失败记录共享给每个被更新组件（与 GEPA
  默认 adapter 的粗粒度归因一致）；更细的 per-node credit assignment 未实现。
- `evaluate` 不内嵌 governor 预算记账；预算/记账仍由调用方经
  `CascadeEvaluator`/`Governor` 或 boundary 的 BudgetLedger 强制。
- scores 为纯 float，不含 GEPA 可选的 feedback 文本对象；反馈信息经
  trajectories → reflective dataset 传递。
