# loom-evolve 改进路线：对标主流，吸收优点

状态：活文档（living doc），2026-12-25 起。目的：把本 RSI 方案与主流自改进系统持续对照，
吸收其优点、规避其已暴露的坑，逐步优化设计。每项改动须带可验证判据，阴性结果如实记录。

## 1. 主流坐标（我们站在哪里）

| 类别 | 代表 | 进化对象 | 可借鉴 | 已暴露的坑 |
|---|---|---|---|---|
| 独立优化器库 | GEPA/DSPy、OpenEvolve、ShinkaEvolve | prompt/程序 | 两方法 adapter（evaluate+reflective dataset）、级联评估、Pareto 合并、生态复用 | 小验证集高方差→选中噪声 |
| 科研 harness | DGM、HGM、SICA | agent 代码 | 开放式 archive/stepping stones、CMP 元生产力、跨模型迁移 | 评估器篡改/伪造日志、课程=考卷、无独立复现 |
| 权重自训练 | SEAL、R-Zero、Absolute Zero | 模型权重 | self-edit+拒绝采样过滤 | 灾难性遗忘、伪标签衰减（与本仓无关，仅坐标） |
| 应用层记忆 | Letta、LangMem、Mem0 | 记忆/上下文 | sleep-time 旁路、namespace 隔离、确定性增量合并 | 记忆投毒（SpAIware/Sleeper）、收益偏阴性 |

本仓定位：**受治理的 scaffold 进化引擎**（进化 WorkflowSpec/prompt/harness），宪法层不可进化、
人工晋升、密封评测、硬预算。这与主流"门禁由运行时强制、算法外置"的收敛方向一致。

## 2. 优先级 backlog

### R1（高）治理边界 hook 集成 —— 已实现（loom-runtime 0.0.13 起）
- 把引擎内 governor/archive/ledger 的*强制*部分迁到 loom `workflow.governance`（SpecBoundary/SealedEval），
  引擎只经 hook 提交候选。对应 ADR §5.2。判据：绕过 hook 的候选被运行时拒绝；hook 有确定性测试。
- 进展（2026-12-26）：`loom_evolve.boundary.GovernedBoundary` 适配 `SpecBoundary`（check/submit/promote，
  boundary journal 落盘 `boundary.journal.jsonl`）；`CascadeEvaluator(boundary=...)` 时静态校验与提交
  全部走运行时 hook，违规候选在 executor 调用前被拒绝；密封助手委托 `SealedEval`。
  `tests/test_boundary.py` 11 项确定性测试通过（含预算先预留、policy deny、具名人工晋升、篡改检测）。
  依赖下限已提升至 `loom-runtime>=0.0.13`。

### R2（高）方法学补强——让阴性结果可辩护 —— 基线已实现（真实实验待跑）
- 加**安慰剂循环臂**（子代=父代拷贝）、**预算匹配 retry/best-of-N/majority-vote 基线**、**IID 随机采样臂**、
  教科书单步修改臂。借鉴 2026 审计文献（arXiv 2610.02812 / 2602.16805）。
- 先排查 harness 缺陷（输出 token 上限空转、pytest 缓存泄漏隐藏测试名）再下"进化无效"结论。
- 判据：预注册成功判据 + 配对 bootstrap CI（已有 `experiment_stats.paired_bootstrap`）+ task-cluster 敏感性。
- 背景：本仓 M4 的 retry_vote 已追平 best-seed 基线（18/30），与外部"简单基线追平进化"一致。
- 进展（2026-12-26）：`baselines.py` 五臂（placebo/best-of-N/majority-vote/IID/单步）+ `compare_arms`
  等成本对照；全部走共享记账与 boundary 提交路径，arm 标签隔离重复评估。10 项确定性测试。
  预注册协议草案 `docs/protocols/r2-baselines-preregistration.md`（DRAFT，未跑真实实验）。
- 进展（2026-12-31）：task-cluster 敏感性已实现——`experiment_stats.cluster_sensitivity`
  按类别分层重算配对差值/CI，方向翻转输出 `verdict="uncertain"`；`compare_arms(clusters=...)`
  接受 task_id→category 标签，未提供标签时如实输出 `cluster_sensitivity=None`。
- 进展（2027-01-01）：新增 `experiment_stats.cluster_bootstrap`，以完整类别簇有放回重采样并保留
  簇内全部 run，`cluster_sensitivity` 同时报告分层结果与簇级 CI、簇数和样本量；主判据仍是逐 run
  配对 bootstrap，真实实验待跑。同日按审查修复：非有限分数 fail-closed 抛 `ValueError`；簇标签
  与簇内差值采样前规范化排序，等价行重排结果不变；上分位索引改为 `ceil(0.975*iterations)-1`，
  小 iterations 不再取到最小值。`paired_bootstrap` 与预注册判据未动。

### R3（高）任务区分度治理（修 R2 校准失败）—— 分类器已实现（阈值待真实数据复核）
- 借鉴 GEPA-Curator：把任务分 Easy/Optimizable/Impossible/Flaky，剔除 Impossible/Flaky。
- 本仓 R2 反复失败于 extraction>80%（太易）、code_repair<20%（太难）。判据：best-seed 35–60%、
  各类 20–80%、种子 spread≥0.05（`calibration.calibration_gates`）。
- 进展（2026-12-26）：`curation.py`（classify_tasks/curate_tasks/curated_calibration），
  Flaky>Easy>Impossible>Optimizable 优先级，flip-rate 与组内分数方差双判据；不弱化既有 gates。
  21 项确定性测试；协议 `docs/protocols/r3-task-curation.md`（阈值为先验，需真实评估矩阵复核）。

### R4（中）adapter 生态对齐 —— 协议兼容实现已落地（端到端待验证）
- 提供 GEPAAdapter 兼容接口（`evaluate` + `make_reflective_dataset`），数据源=loom journal/trace。
  日后可换用/对接 gepa、OpenEvolve 而不重写。判据：能用外部 gepa 驱动本仓候选评估。
- 进展（2026-12-26）：`gepa_adapter.py`（LoomEvolveGEPAAdapter，duck-typed 无硬依赖），
  反思数据仅六字段白名单、dev-only、boundary 提交前置。16 项确定性测试；真实 gepa 导入级 smoke
  属性兼容（其 EvaluationBatch 多 num_metric_calls 字段）；`dict[str, str]`↔Candidate shim
  已实现并沿用受治理评估路径。`gepa.optimize` 端到端仍待真实 reflection LLM 与预算验证，
  见 `docs/protocols/r4-gepa-adapter.md`。

### R5（中）选择策略改进（带匹配消融）
- 借鉴 HGM CMP（clade metaproductivity，用后代统计估自改潜力）与 quality-diversity archive。
- 任何组件（岛模型/新颖性过滤/bandit 选模）须做**匹配消融**归因，避免"不清楚哪个组件承重"。
  判据：组件优势在匹配选择规则后仍成立。
- 进展（2026-12-26）：`selection_ablation.py` 提供 greedy/random/MAP-Elites/island
  四个策略臂，固定候选池指纹、预算、选择数量与 seed；3 项确定性测试通过，真实实验待跑。

### R6（中）评测完整性与防污染
- 密封集哈希承诺 + 运行时篡改告警（不仅防训练污染，也防运行时评估器篡改，METR 43× 教训）。
- 借鉴 SWE-bench-Live 轨迹审计、SEMP"注册模型再上持出集"。判据：journal 篡改可检、sealed 承诺校验。
- 进展（2026-12-26）：`integrity.py` 提供稳定 manifest/commitment、文件完整性校验、journal digest
  校验、路径逃逸拒绝与 proposer context 污染探针；8 项针对性测试通过。尚未自动插入 evaluator 主路径。

### R7（中）正则化选择与遗忘/修剪机制
- 借鉴 nanoRSI/RRSI 的历史最佳门槛、噪声带、收益对应成本上限和结构新颖性。
- `regularized_selector.py` 已提供纯选择判定，不执行 `SpecBoundary.promote`，避免实验策略取得运行时权限。
- `ExperimentConfig.selection_mode="regularized"` 已接入 `EvolutionExperiment`，默认仍为 `"pareto"`；正则化模式只筛选下一代的单个 incumbent/候选，不取得运行时晋升权限。与 Pareto selector 的预算匹配消融仍待独立实验。
- 持续自改进必须带遗忘（Claude Code 规则只增不减→膨胀 1200% 教训）。判据：规则/记忆有条目上限、
  过期与淘汰，且修剪不破坏宪法层。
- 进展（2026-12-31）：`retention.py` 提供确定性的 `RetentionPolicy`/`RetentionEntry` 原语，
  支持 `max_entries`、可选 `max_age`、最近使用顺序淘汰和 `constitutional=True` 保护；5 项
  零 key 测试覆盖过期、容量、稳定 tie-break、宪法条目与参数校验。它不修改 append-only archive，
  也不声称已接入 loom-agent 持久化循环。
- 修复（2027-01-01）：retention 过期与淘汰改为 UTC 真实经过时间（夏令时切换不偏移、
  `timedelta.max`/`datetime.max` 极值不溢出），`retained`/`expired` 输出与输入迭代顺序无关，
  `now`/`last_used_at` 显式 `is None` 判空；retention 零 key 测试增至 15 项。

### R8（后续）loom-agent 应用层循环
- 在 loom-agent 用本引擎 + 其治理内核搭反思/固化循环；默认关闭、用户 opt-in、用户数据隔离、
  晋升走 approvals。个人化收益未证实（MemPABench），故不默认开。判据：opt-in + 可审计可回滚。

## 3. 评测纪律（贯穿所有项）
- 预注册协议 + 成功判据（含指标与不确定度），偏离须版本化记录。
- 等成本比基线；报均值±误差、日期、成本；确认性实验用与探索不同的数据。
- 区分"论文声称"与"独立复现"；不夸大、不只挑赢家。

## 4. 红线（不做）
- 不自动晋升/自动部署；不弱化硬门救结果；不改 M4 密封集与证据。
- 不向 proposer 暴露密封答案/凭据；候选清单≠审批。
- 框架层评测只用合成/脱敏任务；用户数据只进 loom-agent 应用侧。
- 严禁 GPL 片段混入本 Apache 包；AI 重写须人类审查+溯源。

## 5. 参考来源
- 小助手"RSI 前沿情报汇总"与"RSI 架构归属深检报告"（2026-12-25，含各系统 arXiv/仓库链接）。
- 本仓 `docs/rsi.md`、`evidence/`、`scripts/`（M4/R2 预注册协议与阴性记录）。
