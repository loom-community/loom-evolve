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

## 与真实 gepa 库对接（示例，未做端到端验证）

真实 gepa 的候选是 `dict[str, str]`（组件名 → 文本），而本仓候选是带
`candidate_id` 哈希的冻结 `Candidate`。直接跑 `gepa.optimize` 需要一个翻译 shim：
把 GEPA 提出的组件文本经 `apply_patch`（`SetPrompt`/`SetHarnessParam`）落回
`Candidate`，再走本 adapter 的受治理评估。以下片段示意该 shim 的接法：

```python
import gepa
from loom_evolve.genotype import SetPrompt, apply_patch
from loom_evolve.gepa_adapter import LoomEvolveGEPAAdapter

class GovernedGEPAAdapter(LoomEvolveGEPAAdapter):
    """把 gepa 的 dict 候选翻译回 Candidate，评估路径不变。"""

    def __init__(self, base_candidate, executor, **kwargs):
        super().__init__(executor, **kwargs)
        self.base_candidate = base_candidate

    def _to_candidate(self, components):
        ops = [SetPrompt(node_id=name, text=text)
               for name, text in components.items() if not name.startswith("harness:")]
        spec, harness = apply_patch(self.base_candidate.spec, self.base_candidate.harness, ops)
        from loom_evolve import Candidate
        return Candidate(spec, harness, parent_ids=(self.base_candidate.candidate_id,))

    def evaluate(self, batch, candidate, capture_traces=False):
        components = candidate if isinstance(candidate, dict) else {"n0": candidate}
        return super().evaluate(batch, self._to_candidate(components), capture_traces)

    def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
        components = candidate if isinstance(candidate, dict) else {"n0": candidate}
        return super().make_reflective_dataset(
            self._to_candidate(components), eval_batch, components_to_update)

# result = gepa.optimize(
#     seed_candidate={"n0": "<初始 prompt>"},
#     trainset=dev_tasks, valset=validation_tasks,
#     adapter=GovernedGEPAAdapter(base_candidate, executor, boundary=gate),
#     reflection_lm=...,            # 需真实 LLM key，本仓测试不依赖
#     max_metric_calls=...,
# )
```

注意：`apply_patch` 上限 3 个操作、harness 分量需另行映射为 `SetHarnessParam`；
validation split 可用于 gepa 的 valset 打分，但其 traces 不得进入反思数据
（本 adapter 已强制）。晋升仍走人工审批，gepa 的"接受新候选"不等于本仓晋升。

## 已做验证与诚实局限

- `uv run --with gepa` 导入级 smoke（2026-12-26，gepa 自 PyPI 临时安装，
  未加入依赖）：真实 `gepa.core.adapter.EvaluationBatch` 字段为
  `outputs/scores/trajectories/objective_scores/num_metric_calls`；本仓
  `EvaluationBatch` 提供前四者，缺 `num_metric_calls`。检查其引擎源码
  （`gepa.core.engine`）只读取 `outputs/scores/objective_scores`，不读取
  `num_metric_calls`，故属性级兼容成立。
- **未做真实 `gepa.optimize` 端到端验证**（需 reflection LLM key 与翻译 shim
  的完整实现），上述片段属协议示意。R4 判据"能用外部 gepa 驱动本仓候选评估"
  目前在 adapter 协议层成立，端到端留待后续以真实预算与 key 验证。
- 反思记录不做逐节点归因：所有 dev 失败记录共享给每个被更新组件（与 GEPA
  默认 adapter 的粗粒度归因一致）；更细的 per-node credit assignment 未实现。
- `evaluate` 不内嵌 governor 预算记账；预算/记账仍由调用方经
  `CascadeEvaluator`/`Governor` 或 boundary 的 BudgetLedger 强制。
- scores 为纯 float，不含 GEPA 可选的 feedback 文本对象；反馈信息经
  trajectories → reflective dataset 传递。
