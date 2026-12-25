# loom-evolve

[LOOM](https://github.com/loom-community/loom) 的受治理 scaffold 进化引擎——把递归自我改进
（RSI）实验 harness 抽成独立优化器库。

**状态：实验性研究基础设施，不是框架稳定 API。** 真实模型实验（M4 / R2）为**阴性结果**，
如实保存在 `evidence/`。本包与框架分仓维护，以便独立迭代、对标主流方案、吸收其优点，
而不拖累稳定运行时。

## 架构：机制 / 引擎 / 决策

| 层 | 仓库 | 许可证 | 职责 |
|---|---|---|---|
| 机制 | `loom`（loom-runtime） | Apache-2.0 | 可重放 journal、policy 审批、硬预算、自修改边界 |
| 引擎 | `loom-evolve`（本仓） | Apache-2.0 | patch 代数、proposer、级联评测、Pareto/新颖性选择、谱系、实验协议 |
| 决策 | `loom-agent` | GPL-3.0 | 何时/进化什么、用户数据、opt-in、晋升 UX、遗忘 |

宪法层（policy、预算、评估器、journal、密封集、晋升门禁）**不可进化**，由运行时强制。
晋升必须具名人工审批，绝不自动晋升/自动部署。架构决策记录见框架仓
`docs/design/loom-rsi-three-layer-split-20261225.md`。

## 安装（本地开发）

```bash
uv sync --extra dev          # 经 [tool.uv.sources] 从 ../loom 以 editable 安装 loom-runtime
```

## 快速开始（零 key，确定性）

```bash
LOOM_REAL_MODEL=0 PYTHONPATH=src uv run --no-sync python examples/rsi_spec_evolution.py
```

用 `ScriptedModel` 把三种提案模式（reflective / random / crossover）跑过真实级联，无需 API key。
配了 `LOOM_MODEL_API_KEY` / `OPENAI_API_KEY`（可选 `LOOM_MODEL_BASE_URL` / `LOOM_MODEL`）才用真实
模型；`LOOM_REAL_MODEL=1` 强制真实模式。凭据永不进入 spec/state/journal/代码/日志。

## 测试

```bash
uv run --no-sync pytest -q
uv run --no-sync ruff check .
```

沙箱（code-repair）测试为 Linux-only，在无 unprivileged user namespaces 的主机上自动 skip。

## 目录

- `src/loom_evolve/` — 引擎（genotype、proposer、governor、evaluator、selector、archive、ledger…）
- `src/loom_evolve/suites/` — 确定性任务集 + 隔离 code-repair 沙箱
- `examples/` — 可执行零 key 规格
- `tests/` — 契约测试（断言语义终值，非实现快照）
- `scripts/` — 预注册真实模型实验 runner（M4 / R2）
- `evidence/` — 保留的阴性证据（移出核心≠删除）
- `docs/` — 参考 + 对标主流的改进路线

## 许可证

Apache-2.0。单向兼容进 GPL-3.0 应用（如 `loom-agent`）；本包保持宽松，便于 `loom-code`
与外部用户复用。
