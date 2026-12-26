# RSI extension

## English

### Position and status

RSI (recursive self-improvement) is a **governed scaffold evolution experiment**. It is an experimental harness for testing constrained changes to workflow specifications; it is not a claim that LOOM has acquired self-improvement capability. M4's real-model result was negative, as reported below.

The extension is **off by default** and Core does not depend on it. Its catalog metadata declares `trust="catalog"` and `requires_approval=True`. Importing the extension does not start an experiment, call a model, or deploy a candidate.

This document is kept as one bilingual file at `docs/extensions/rsi.md`, rather than adding parallel `docs/en` and `docs/zh` navigation entries, because the repository's existing MkDocs navigation is locale-folder based while the requested extension reference has a single canonical path. The English section comes first and the Chinese translation follows it.

### What may evolve

A proposal may apply only a constrained patch to these experiment objects:

- `WorkflowSpec` (within the configured node and structure allow-list);
- prompt text in the allowed workflow nodes; and
- the candidate harness fields permitted by the extension.

The following are the constitutional, non-evolvable layer: policy, budgets, evaluator and task definitions, journal and evidence rules, and promotion gates. A candidate cannot rewrite or bypass them. Static validation, sealed-data checks, replay checks, and runtime hard gates reject such attempts.

### Isolation and evidence

Sealed evaluation tasks are isolated from proposer context. Before sealed evaluation, the runner verifies a hash commitment to the sealed set; evaluation journals are hash-addressed and can be checked for tampering. Feedback supplied to a proposer is sanitized failure evidence rather than sealed answers or keys. Pollution probes check that sealed markers, hidden answers, evaluation keys, and related leakage do not enter proposal context or candidate patches. These controls support an experiment; they do not make an untrusted model trustworthy.

### Budgets and hard gates

Three budget levels are enforced before work is performed:

1. **Per-run:** steps, tokens, wall time, tool calls, and optional run cost.
2. **Per-candidate:** task-run and related candidate limits.
3. **Per-experiment:** task runs, model calls, and total cost.

Static validation, policy/constitutional violations, run-budget violations, and replay inconsistency are hard gates. Budget reservation occurs before a model call, and repeated constitutional violations stop the experiment. A human must inspect and approve a promotion; promotion is never automatic. Candidate IDs in a report are only a review list, not a deployment or promotion decision.

### Proposal modes

The scaffold exposes three proposal modes:

- **reflective:** use sanitized failure evidence with an injected proposal model;
- **random:** deterministic seeded prompt mutation; and
- **crossover:** combine permitted material from two parents, optionally followed by one reflective patch.

All three produce the same constrained patch representation and pass the same validation and accounting path. A mode is not evidence of effectiveness.

### Running it

The zero-key example exercises the proposal and evaluation path with deterministic fixtures:

```bash
export PYTHONPATH=/path/to/loom-evolve/src
python examples/rsi_spec_evolution.py
```

It creates temporary evidence and does not require an API key. The programmatic API is the supported scaffold interface; the module `run` CLI remains a skeleton. A real experiment runner must be configured explicitly with a sealed commitment, a frozen task/config protocol, a host-supplied credential, and the hard budget gates. Do not put keys in source, archives, journals, or reports. The M4 real runner and its protocol reports are operational experiment artifacts, not a promise of production deployment.

### M4 real experiment: negative result

The M4 real experiment did **not** meet its preregistered success criteria. The four arms and best-seed baseline were:

| arm | result |
|---|---:|
| `main_reflective` | 13/30 (43.3%) |
| `greedy_no_archive` | 14/30 (46.7%) |
| `random_mutation` | 12/30 (40.0%) |
| `retry_vote` (ablation) | 18/30 (60.0%) |
| best-seed baseline | 18/30 (60.0%) |

The experiment used 271 task-runs out of the 300 cap and ¥6.931160 out of the ¥50 cap. The best evolved arm did not exceed the baseline by the preregistered +10 percentage points, and the alternative same-score/cost criterion was not met. Three deduplicated candidate IDs were recorded only as a list; none was automatically promoted.

Possible explanations include proposal quality, scaling/cascade effects, insufficient task discrimination, and collapse to a single-candidate population. These are hypotheses for follow-up, not established causes. The report must not select only the winner or imply that RSI was proven effective. See the preserved evidence reports `/home/ubuntu/loom-rsi-m4b-report.md` and `/home/ubuntu/loom-rsi-m4b/report.md` in the experiment environment.

### R2 second-round status

The second-round R2 calibration used `gpt-5.6-sol` through the host-injected `SUB2API_KEY`. Round 1 completed all 180 public task-runs and stopped before any R3 work because the preregistered gates were not met and the calibration budget was exhausted for another complete round.

| metric | result |
|---|---:|
| best seed | 24/45 (53.3%) |
| extraction | 58/60 (96.7%) |
| tool workflow | 28/60 (46.7%) |
| code repair | 0/60 (0.0%) |
| mean-score spread | 0.1089 |
| calibration cost | ¥22.06996 |
| calibration task-runs | 180/600 |

The calibration failed the per-category gate because extraction was above 80% and code repair was below 20%. R3 freeze, R4 four-arm evaluation, and R5 release documentation were not run. The evidence remains in `evidence/rsi-r2/r1/` and the ledger is append-only. No sealed task, constitutional layer, or promotion gate was changed.

### Post-fix probe

The approved offline fixes changed patch normalization, public repair fixtures, extraction difficulty, and tool partial scoring. A bounded probe scheduled 60 public task-runs under the same `gpt-5.6-sol` protocol. Fifty-seven calls settled before three remaining tool tasks repeatedly hit the 120-second run gate. The probe ledger recorded 60 calls, 57 completed calls, 63,018 tokens, and ¥6.10312. The recovered 57 rows were extraction 20/20 successes, tool workflow 6/17 successes with mean score 0.4882, and code repair 0/20 successes. The probe stopped without entering full calibration, R3, or R4. Evidence is in `evidence/rsi-r2-probe/`.

### R2 full calibration after budget increase

The approved additional calibration budget allowed one complete four-seed 180-task round and one final difficulty-adjustment round. The first full round used ¥22.81012 and reached extraction 86.7%, tool workflow 41.7%, and code repair 35.0%; best seed was 60.0%, and mean-score spread was 0.0960. The final allowed difficulty round added extraction noise and reduced the tool step budget. It used ¥23.45044 and still failed the gates: best seed 28/45 (62.2%, above the 35–60% band), extraction 51/60 (85.0%, above 80%), tool workflow 28/60 (46.7%), code repair 17/60 (28.3%), and seed mean-score spread 0.0928. The cumulative recorded cost is ¥75.72284 over 660 task-runs, below the approved ¥90/1600 caps. R3 and R4 were not run because R2 remained invalid; no further difficulty round was authorized.

### R2 v3 calibration and final allowed round

After the corrected cumulative ledger and the `ceef52d` extraction changes, R2 v3 completed 180 task-runs at ¥24.83142. Its best seed was 27/45 (60.0%), spread 0.1126; pooled extraction was 50/60 (83.3%), tool workflow 21/60 (35.0%), and code repair 11/60 (18.3%), so the category gate failed. The final allowed knob round increased extraction noise again. It completed 180 task-runs at ¥25.87074. Best seed was 28/45 (62.2%, above the band), pooled extraction 50/60 (83.3%, above the band), tool workflow 21/60 (35.0%), code repair 19/60 (31.7%), and seed spread 0.1998. Corrected cumulative accounting is ¥132.53216 over 1,020 task-runs, below the approved ¥160/2400 caps. R3 and R4 remain unrun because R2 still fails.

### Record-only unlimited-budget rerun

With budget gates disabled for the rerun (usage remained fully ledgered), the 180-task R2 round cost ¥24.20850. Best seed was index 2 at 30/45 (66.7%), above the 35–60% band; pooled extraction was 52/60 (86.7%), pooled tool workflow 29/60 (48.3%), and pooled code repair 10/60 (16.7%). Seed mean-score spread was 0.2056. Booked cumulative cost is ¥156.74066 over 1,200 task-runs; including 40 violation-typed real calls (¥5.35072) that latest-row ledger accounting omits, true cumulative spend is about ¥162.09. R2 still failed. No R3 or R4 was started.

### External baseline: Claude Code CLI

Budget caps are optional throughout: omit them for record-only accounting, pass them to enforce hard gates (Ledger calls/cost/group caps and experiment caps alike). As an external reference, the Claude Code CLI was run on 15 dev tasks (5 per category, seed 1701; evidence in evidence/claude-code-baseline/): extraction 4/5 (mean 0.80), tool workflow 0/5 (mean 0.00; it cannot call the RSI tool simulator, so final fields only, journal legality not comparable), code repair 0/5 (mean 0.18), overall 4/15 (mean 0.33). Its model backend was the local CLI configuration, not locked to gpt-5.6-sol. This is a same-task-set reference only: a full coding agent and workflow-spec evolution are different morphologies, and no general superiority claim follows.

### Non-goals and red lines

RSI does not autonomously modify LOOM Core, policy, budgets, evaluators, journals, sealed tasks, or promotion gates. It does not self-deploy, self-promote, or turn on by importing a package. It is not a general autonomous optimizer, a production reliability claim, or a replacement for human review. Never expose sealed answers or credentials to a proposer; never weaken a hard gate to rescue a result; never alter the M4 sealed task set or its evidence; and never present a candidate list as an approval.

## 中文

### 定位与状态

RSI（递归式自我改进）是一个**受治理的 scaffold 进化实验**（governed scaffold evolution experiment）。它是用于测试工作流受限变更的实验 harness，并不表示 LOOM 已经获得自我改进能力。M4 真实模型实验结果为阴性，详见下文。

扩展默认**关闭**，Core 不依赖它。扩展目录元数据声明 `trust="catalog"` 和 `requires_approval=True`。导入扩展不会启动实验、调用模型或部署候选。

本文采用单一双语文件 `docs/extensions/rsi.md`，而不是新增平行的 `docs/en`、`docs/zh` 导航条目：仓库现有 MkDocs 导航按语言目录组织，而本扩展参考需要一个规范路径。本文先英文、后中文。

### 可进化对象

提议只能对以下实验对象施加受限 patch：

- `WorkflowSpec`（且必须在配置允许的节点类型和结构范围内）；
- 允许工作流节点的 prompt 文本；
- 扩展允许的候选 harness 字段。

policy、预算、evaluator 与任务定义、journal 与证据规则、晋升门禁属于宪法层，不可进化。候选不能重写或绕过这些内容；静态校验、sealed 数据检查、回放检查和运行时硬门禁会拒绝此类尝试。

### 隔离与证据

sealed 评估任务与提议者上下文隔离。sealed 评估前，runner 校验 sealed 集合的 hash 承诺；评估 journal 以 hash 寻址并可检查篡改。提供给提议者的反馈是脱敏的失败证据，而不是 sealed 答案或密钥。污染探针检查 sealed 标记、隐藏答案、评估密钥及相关泄漏是否进入提议上下文或候选 patch。这些措施用于支持实验，并不使不受信任的模型自动变得可信。

### 预算与硬门禁

实验在执行前按三级预算强制约束：

1. **单次运行级**：步骤、token、墙钟时间、工具调用和可选运行成本。
2. **候选级**：task-run 及候选相关限制。
3. **实验级**：task-run、模型调用次数和总成本。

静态校验失败、policy/宪法违规、运行预算违规以及回放不一致都是硬门禁。预算会在模型调用前预留；重复宪法违规会停止实验。晋升必须由人工检查并批准，绝不自动晋升。报告中的候选 ID 只是供审查的清单，不是部署或晋升决定。

### 三种提议模式

scaffold 提供三种提议模式：

- **reflective**：使用脱敏失败证据和注入的提议模型；
- **random**：带确定性 seed 的 prompt 变异；
- **crossover**：组合两个父候选的允许内容，可选再追加一次 reflective patch。

三者都产生同一种受限 patch 表示，并经过相同的校验和记账路径。模式本身不是有效性的证据。

### 运行方式

零 key 示例使用确定性 fixture 走通提议和评估路径：

```bash
export PYTHONPATH=/path/to/loom-evolve/src
python examples/rsi_spec_evolution.py
```

它会创建临时证据目录，不需要 API key。当前支持的 scaffold 接口是显式构造的 programmatic API；模块的 `run` CLI 仍是骨架。真实实验 runner 必须显式配置 sealed 承诺、冻结的任务/配置协议、由宿主提供的凭据以及硬预算门禁。不得把 key 写入源码、archive、journal 或报告。M4 真实 runner 及其协议报告是实验运行产物，不是生产部署承诺。

### M4 真实实验：阴性结论

M4 真实实验**没有满足预注册成功标准**。四个臂和最佳种子基线如下：

| 臂 | 成绩 |
|---|---:|
| `main_reflective` | 13/30（43.3%）|
| `greedy_no_archive` | 14/30（46.7%）|
| `random_mutation` | 12/30（40.0%）|
| `retry_vote`（消融） | 18/30（60.0%）|
| 最佳种子基线 | 18/30（60.0%）|

实验累计 271/300 task-run，成本 ¥6.931160/¥50。最佳进化臂未达到相对基线 +10 个百分点的预注册标准；同分且成本不超过 70% 的替代标准也未满足。3 个去重候选 ID 仅记录为清单，未自动晋升。

可能归因包括提议质量、缩放/级联效应、任务区分度不足以及单候选种群塌缩。这些只是后续研究假设，不是已证实的原因。报告不得只报赢家，也不得暗示 RSI 已被证明有效。实验环境中保留的证据报告为 `/home/ubuntu/loom-rsi-m4b-report.md` 和 `/home/ubuntu/loom-rsi-m4b/report.md`。

### 外部基线：Claude Code CLI

预算上限全程可选：不传即只记账不限额，传了才启用硬门（Ledger 的 calls/cost/group 上限与实验上限一致）。外部参照：Claude Code CLI 在 dev 15 题（每类 5 题，seed 1701，证据 evidence/claude-code-baseline/）上 extraction 4/5（mean 0.80）、tool workflow 0/5（mean 0.00；无法调用 RSI 工具模拟器，只比最终字段，journal 合法性不可比）、code repair 0/5（mean 0.18），总计 4/15（mean 0.33）。其模型后端为本机 CLI 配置，未锁定 gpt-5.6-sol。这只是同任务集参照：完整 coding agent 与 workflow-spec 进化形态不同，不构成全面强弱结论。

### 非目标与红线

RSI 不会自主修改 LOOM Core、policy、预算、evaluator、journal、sealed 任务或晋升门禁；不会自部署、自晋升，也不会因导入包而开启。它不是通用自主优化器、生产可靠性声明或人工审查的替代品。不得向提议者暴露 sealed 答案或凭据；不得为挽救结果而削弱硬门禁；不得修改 M4 sealed 任务集或其证据；不得把候选清单表述为批准结果。

### 第二轮 R2 状态

第二轮 R2 校准使用 `gpt-5.6-sol` 和宿主进程注入的 `SUB2API_KEY`。第一轮完整执行了 180 个 public task-run。由于预注册门槛未满足，且剩余预算不足以重新执行完整校准轮次，流程在 R2 停止，未进入 R3。

| 指标 | 结果 |
|---|---:|
| 最佳 seed | 24/45（53.3%） |
| extraction | 58/60（96.7%） |
| tool workflow | 28/60（46.7%） |
| code repair | 0/60（0.0%） |
| seed 平均分差 | 0.1089 |
| 校准成本 | ¥22.06996 |
| 校准 task-run | 180/600 |

失败原因是 extraction 高于 80%，code repair 低于 20%，所以未通过每类成功率门槛。R3 冻结、R4 四臂实验和 R5 收尾没有执行。证据保存在 `evidence/rsi-r2/r1/`，账本为追加式记录。sealed 任务、宪法层和晋升门禁均未修改。

### 修复后小探针

按批准的离线修复更新了 patch 规范化、公开 repair fixture、extraction 难度和 tool 部分计分。随后按同一 `gpt-5.6-sol` 口径安排了 60 个 public task-run。57 个调用成功结算，剩余 3 个工具任务反复触发 120 秒运行门禁。探针账本记录 60 calls、57 completed、63,018 tokens、¥6.10312。复原的 57 行中，extraction 为 20/20，tool workflow 为 6/17、平均分 0.4882，code repair 为 0/20。探针已停止，没有进入全量校准、R3 或 R4。证据在 `evidence/rsi-r2-probe/`。

### 追加预算后的 R2 全量校准

追加预算允许执行一轮完整的四 seed、180 task-run 校准，以及最后一轮难度调整。第一轮追加成本 ¥22.81012，结果为 extraction 86.7%、tool workflow 41.7%、code repair 35.0%；最佳 seed 为 60.0%，seed 平均分差 0.0960。最后一轮仅增加 extraction 噪声并收紧 tool 步数，追加成本 ¥23.45044，仍未通过门槛：最佳 seed 28/45（62.2%，高于 35–60%）、extraction 51/60（85.0%，高于 80%）、tool workflow 28/60（46.7%）、code repair 17/60（28.3%）、seed 平均分差 0.0928。累计账本 ¥75.72284、660 task-run，低于追加授权的 ¥90/1600 上限。由于 R2 仍无效，未运行 R3 或 R4；没有继续执行更多难度轮次。

R2 v3 对齐 `ceef52d` 并修正累计账本后，完整执行 180 个 task-run，追加 ¥24.83142。最佳 seed 为 27/45（60.0%），分差 0.1126；extraction 50/60（83.3%）、tool workflow 21/60（35.0%）、code repair 11/60（18.3%），类别门禁失败。随后最后一轮只再次增加 extraction 噪声，完整执行 180 个 task-run，追加 ¥25.87074。最佳 seed 为 28/45（62.2%）、extraction 50/60（83.3%）、tool workflow 21/60（35.0%）、code repair 19/60（31.7%），分差 0.1998。修正后的累计账本为 ¥132.53216、1,020 task-run，低于批准的 ¥160/2400 上限。R2 仍失败，因此 R3 和 R4 未执行。

### 不限额只记账重跑

关闭预算硬门但继续完整记账后，R2 180-task 重跑实际成本 ¥24.20850。最佳 seed 为索引 2，30/45（66.7%，高于 35–60%）；合并 extraction 为 52/60（86.7%）、tool workflow 为 29/60（48.3%）、code repair 为 10/60（16.7%）。seed 平均分差 0.2056。入账累计为 ¥156.74066、1,200 task-run；计入 40 条 violation 类型真实调用 ¥5.35072（latest-row 账本口径未计），真实累计约 ¥162.09。R2 仍失败，因此没有启动 R3 或 R4。
