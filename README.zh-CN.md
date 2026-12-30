# loom-evolve

[English](README.md) | [简体中文](README.zh-CN.md)

[LOOM](https://github.com/loom-community/loom) 的受治理 scaffold 进化引擎——把递归自我改进
（RSI）实验 harness 抽成独立优化器库。

**状态：实验性研究基础设施，不是框架稳定 API。** 真实模型实验（M4 / R2）为**阴性结果**，
如实保存在 `evidence/`。本包与框架分仓维护，以便独立迭代、对标主流方案、吸收其优点，
而不拖累稳定运行时。

包版本为 `0.0.1`，尚未发布到 PyPI，只能从源码安装；需要 Python 3.11+ 与
`loom-runtime>=0.0.13,<0.1`（该版本线提供 `loom.workflow.governance`），另依赖
`httpx>=0.27` 与 `pydantic>=2.5`。

## 架构：机制 / 引擎 / 决策

| 层 | 仓库 | 许可证 | 职责 |
|---|---|---|---|
| 机制 | `loom`（loom-runtime） | Apache-2.0 | 可重放 journal、policy 审批、硬预算、自修改边界 |
| 引擎 | `loom-evolve`（本仓） | Apache-2.0 | patch 代数、proposer、级联评测、Pareto/新颖性选择、谱系、实验协议 |
| 决策 | `loom-agent` | GPL-3.0 | 何时/进化什么、用户数据、opt-in、晋升 UX、遗忘 |

宪法层（policy、预算、评估器、journal、密封集、晋升门禁）**不可进化**，由运行时强制。
晋升必须具名人工审批，绝不自动晋升/自动部署。架构决策记录见框架仓
`docs/design/loom-rsi-three-layer-split-20261225.md`。

`loom_evolve.boundary.GovernedBoundary` 是引擎接入该机制的适配器：候选准入、提交
journal 记录与晋升全部经过 `loom.workflow.governance.SpecBoundary`，密封评测辅助函数
委托给 `loom.workflow.SealedEval`。`CascadeEvaluator` 挂上 boundary 后，违宪候选会在
任何 executor 调用之前被运行时拒绝。

## 安装（本地开发）

```bash
git clone https://github.com/loom-community/loom-evolve.git
cd loom-evolve
uv sync --extra dev          # 经 [tool.uv.sources] 从 ../loom 以 editable 安装 loom-runtime
```

`[tool.uv.sources]` 需要同级的 `../loom` 检出用于框架开发；正式安装时 `loom-runtime`
从 PyPI 解析。

## 快速开始（零 key，确定性）

```bash
LOOM_REAL_MODEL=0 PYTHONPATH=src uv run --no-sync python examples/rsi_spec_evolution.py
```

用 `ScriptedModel` 把三种提案模式（reflective / random / crossover）跑过真实级联，无需 API key。
配了 `LOOM_MODEL_API_KEY` / `OPENAI_API_KEY`（可选 `LOOM_MODEL_BASE_URL` / `LOOM_MODEL`）才用真实
模型；`LOOM_REAL_MODEL=1` 强制真实模式。凭据永不进入 spec/state/journal/代码/日志。

## CLI

运行配置仍是代码 API，CLI 负责查看与人工晋升决策：

```bash
uv run --no-sync python -m loom_evolve report EXPERIMENT_DIR
uv run --no-sync python -m loom_evolve replay EXPERIMENT_DIR CANDIDATE_ID TASK_ID
uv run --no-sync python -m loom_evolve promote EXPERIMENT_DIR CANDIDATE_ID --by "具名审批人"
```

安装后也可以直接用 `loom-evolve` 命令，参数相同。`promote` 支持可选的 `--note`，只记录审批，
绝不部署；`run --config` 是骨架，会显式报错退出，请在代码中构造 `EvolutionExperiment`。如需确定性恢复，
可显式使用 `CascadeEvaluator(..., resume=True)` 复用 archive 中完全匹配的评测 checkpoint，执行器不会
再次调用，且带引用的 journal 会在记账缓存用量前重新校验。默认 `resume=False` 保持全新运行语义。

## 测试

```bash
uv run --no-sync pytest -q
uv run --no-sync ruff check .
```

沙箱（code-repair）测试为 Linux-only，在无 unprivileged user namespaces 的主机上自动 skip。
在 macOS 上配合同级 `../loom` 检出，当前测试结果为 `183 passed, 3 skipped`。

## 目录

- `src/loom_evolve/` — 引擎（genotype、proposer、governor、evaluator、selector、archive、ledger…）
- `src/loom_evolve/suites/` — 确定性任务集 + 隔离 code-repair 沙箱
- `src/loom_evolve/boundary.py` — 接入运行时自修改边界的适配器
- `src/loom_evolve/baselines.py`、`curation.py`、`gepa_adapter.py`、`selection_ablation.py`、`integrity.py` — 等预算基线、任务分档、GEPA 兼容适配、选择消融、评测完整性原语
- `examples/` — 可执行零 key 规格
- `tests/` — 契约测试（断言语义终值，非实现快照）
- `scripts/` — 预注册真实模型实验 runner（M4、R2 含 full/probe 变体、R3、R4）、Claude Code
  基线 runner，以及 checker/verify 辅助脚本
- `evidence/` — 保留的阴性证据（移出核心≠删除），含 `claude-code-baseline/` 与各 `rsi-*` 运行
- `docs/` — [RSI 参考](docs/rsi.md)、对标主流的[改进路线](docs/roadmap.md)，以及
  `docs/protocols/` 下的预注册协议（R2–R6）

## 文档与生态

- [双语教程站](https://loom-community.github.io/docs/) —— RSI 与 loom-evolve 指南在
  *Extensions* 下，中文版见[中文文档](https://loom-community.github.io/docs/zh/)。
- [`loom`](https://github.com/loom-community/loom) —— 强制治理的运行时
  （`pip install loom-runtime`）。
- [`loom-agent`](https://github.com/loom-community/loom-agent) —— 决策层：opt-in、
  用户数据、晋升 UX。
- [`loom-code`](https://github.com/loom-community/loom-code) —— 治理型 Rust coding agent。
- [CHANGELOG.md](CHANGELOG.md) —— 发布记录与当前未发布的研究模块。

## 许可证

Apache-2.0。单向兼容进 GPL-3.0 应用（如 `loom-agent`）；本包保持宽松，便于 `loom-code`
与外部用户复用。
