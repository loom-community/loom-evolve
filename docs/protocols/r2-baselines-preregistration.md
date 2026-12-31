# R2 基线对照预注册协议（草案 v0）

状态：**草案（DRAFT），尚未运行任何真实模型实验。** 本文档冻结判据与流程设计，
供后续真实实验前评审、版本化冻结。当前仅有 `tests/test_baselines.py` 的确定性
fixture 测试（零 key、ScriptedModel/固定 executor），不构成任何有效性证据。

- 日期：2026-12-26
- 对应 roadmap：`docs/roadmap.md` R2（方法学补强——让阴性结果可辩护）
- 实现：`src/loom_evolve/baselines.py`
- 背景：M4 真实实验阴性（`retry_vote` 18/30 追平 best-seed 基线，见 `docs/rsi.md`）；
  2026 审计文献（arXiv 2610.02812、2602.16805）表明进化收益常被安慰剂效应与
  简单基线追平解释。本协议让"进化无效"与"进化有效"两种结论都可辩护。

## 1. 臂定义

所有臂**必须**走与进化臂完全相同的路径：

- 同一个 `Governor` 实例的 `reserve_run`/`record_run` 三级预算记账（经
  `CascadeEvaluator._run`，预留先于 executor 调用）；
- 同一个 evaluator 与 executor、同一任务集与 seed 集；
- 若 evaluator attach 了 `GovernedBoundary`，静态校验与提交必须经运行时
  hook（`boundary.check`/`boundary.submit`），拒绝路径与进化臂一致；
- 评估行写入同一 archive，用 `evaluations.arm` 字段隔离臂。placebo 子代是父代
  结构拷贝，内容哈希使 candidate_id 坍缩为父代 id——**不造新 id**，靠 arm 字段
  区分同一 candidate 的重复评估。

| 臂 | 定义 | 实现入口 |
|---|---|---|
| 进化参照臂 | 现行 reflective/random/crossover 进化循环 | 既有 experiment/runner |
| `placebo` | 子代=父代拷贝再评估，无结构性修改 | `run_placebo` |
| `best_of_n` | 种子候选重复运行 N 次取最优；全部 N 次记账 | `run_best_of_n` |
| `majority_vote` | 种子候选重复 N 次，每任务严格多数投票；全部 N 次记账 | `run_majority_vote` |
| `iid_random` | 从固定种子 IID 随机提议采样，无适应度选择（父代永远是原种子） | `run_iid_random` |
| `single_step` | 教科书单步修改：一次固定规则 prompt 替换，无模型提议 | `run_single_step` |

语义约定（冻结）：

- retry 类臂每次重试用不同 seed（`seed + retry_index`），逐次完整入账；
  `best_of_n` 返回的最优摘要保留获胜重试的 fitness/results，但 usage 聚合全部
  重试成本；`majority_vote` 每任务 voted score = 各重试 score 均值，voted
  success = 严格多数（>N/2），usage 同样聚合全部重试。
- `iid_random` 的提议是本地随机变异，不产生提议模型调用；与含 reflective 提议
  成本的进化臂比较时，须在报告中如实列出提议成本差（见 §2）。

## 2. 预算匹配规则

1. **等 task-run**：每臂总 task-run 数相等（含 retry 的每一次、placebo 的每一次
   重复评估）。`compare_arms` 输出 `budget_matched` 标志；不匹配的臂不得用于
   优劣结论，只能作描述性参照。
2. **等 model-call**：评估模型调用次数相等；提议模型调用单独列账
   （`Usage.proposal_calls`），进化臂的提议成本计入其总成本后再比较。
3. **共享硬门**：所有臂共用同一 `ExperimentConfig` 上限与同一 Governor 累计
   账本；任何臂不得为追平预算而削弱硬门。预算拒绝
   （`experiment_task_run_budget` 等）如实记录为停止原因。
4. **等任务/seed**：确认性比较使用同一密封任务集与同一 seed 集；探索用 dev，
   确认用 sealed，二者不得混用。
5. 报告每臂 cost/score 对照（`compare_arms` 表），含均值、配对差值与 CI、
   日期、模型与价格口径。

## 3. 成功判据（预注册，含不确定度）

主判据 A（优效）：最佳进化臂 sealed 成功率 ≥ 最佳基线臂（含 best-of-N、
majority-vote、best-seed）+ 10 个百分点，**且**逐任务配对 bootstrap
（`experiment_stats.paired_bootstrap`，iterations=10000，seed=2026）差值
CI95 下界 > 0。

替代判据 B（等效果更省）：最佳进化臂 sealed 成功率 ≥ 最佳基线臂，且总成本
≤ 基线的 70%，且配对 CI95 下界 ≥ 0（不劣于）。

附加要求：

- **task-cluster 敏感性**：按任务类别（extraction/tool/repair）分层重算配对
  差值；若结论方向随分层翻转，判为不确定，不得报阳性。实现为
  `experiment_stats.cluster_sensitivity`（`compare_arms(clusters=...)` 传入
  task_id→category 标签）：逐层重算配对差值与 CI，方向与合并差值相反的层记入
  `flipped_clusters`，`verdict="uncertain"`。同一结果还包含
  `cluster_bootstrap`：以完整类别簇为单位有放回重采样，保留簇内所有 run，报告配对
  差值、CI95、簇数与各类样本量；它不替代主判据的逐 run bootstrap。runner 须提供
  类别标签并如实标注，未提供时 `cluster_sensitivity=None`，不得据此报阳性。
- **placebo 校验**：placebo 臂相对父代不得出现结构性增益；若 placebo 显著
  "提升"，说明评估噪声/harness 缺陷主导，先修 harness 再下结论。
- 违反宪法层 ≥3 次即停（沿用现行门禁）；任何臂的违规都计入同一计数。
- 阴性结果同样按本协议完整报告：各臂成绩、CI、成本、停止原因，不挑赢家。

## 4. 偏离管理

- 本协议以文件内容 sha256 冻结后才可开跑；协议任何改动（判据、预算、任务集、
  seed、价格口径）必须升版本号并记录 `revision_reason`，旧版本与已产生证据
  保留不删（append-only）。
- 运行中偏离（如预算耗尽提前停止、任务超时）逐条写入偏差日志：时间、原因、
  影响臂、是否影响判据有效性；事后不得追改判据救结果。
- 探索性调参（难度校准等）与确认性实验分离：确认性实验用与探索不同的数据/
  seed，且在校准冻结后执行。

## 5. harness 缺陷排查清单（下"进化无效/有效"结论前必查）

- [ ] **输出 token 上限空转**：检查每次调用 finish/截断原因与输出长度；输出被
  max_tokens 截断导致的空转/重试会虚增成本并压低分数，须与真实能力失败区分。
- [ ] **pytest 缓存泄漏隐藏测试名**：候选执行环境中的 `.pytest_cache/v/cache/`
  （`nodeids`、`lastfailed`）会泄漏隐藏测试名；运行前清缓存或
  `-p no:cacheprovider`，并抽查候选 patch/日志是否引用了隐藏测试名。
- [ ] 密封承诺校验通过（`verify_sealed_commitment`），journal 哈希抽检
  （`archive.verify_journals`）无篡改。
- [ ] placebo 臂无结构性增益（§3）；candidate_id 去重未把不同臂的评估坍缩
  （arm 字段行数与各臂预算一致）。
- [ ] 各臂 `budget_matched` 为真；Governor 终值 = 各臂 usage 之和，无越账调用。
- [ ] 运行级硬门（steps/tokens/wall_s/per_tool）触发率按臂统计，超时臂不得
  静默丢行（M4 探针曾出现 120s 门禁反复触发）。
- [ ] 提议上下文污染探针：sealed 标记/隐藏答案/评估 key 未进入提议上下文。

## 6. 诚实局限（当前状态）

- 本协议**未跑真实实验**：所有阈值（+10pp、70% 成本、CI 要求）沿用 M4 口径并
  加统计要求，其检验力（power）未经真实数据校准，样本量下 CI 可能宽到无法
  区分任何臂。
- `paired_bootstrap` 是逐 run 配对 percentile bootstrap；`cluster_sensitivity`
  同时提供分层重算和完整 task-cluster 重采样（`cluster_bootstrap`），二者不得混为
  同一统计口径。簇数或层内样本量小时 CI 可能退化，runner 须连同各层 `runs`、
  `cluster_count` 与 `cluster_sizes` 一并报告；本协议不据零 key 测试改判阳性。
- 2026-12-31：分层敏感性实现落地（`experiment_stats.cluster_sensitivity` /
  `compare_arms(clusters=...)`）；2027-01-01 补充完整 task-cluster bootstrap。
  判据、预算、任务集、seed、价格口径均未改动，协议仍为草案 v0，未跑真实实验。
- 2027-01-01：明确 `cluster_bootstrap` 输入契约（审查后修复，仅辅助敏感性工具）：
  left/right 分数须有限，NaN/inf fail-closed 抛 `ValueError`，不产出 CI；簇标签与簇内
  差值采样前规范化排序，等价配对的行重排不改变结果；CI95 取 0 起顺序统计量
  `floor(0.025*iterations)` 与 `ceil(0.975*iterations)-1`，任意 `iterations>=1`
  保证下界≤上界（0.975*iterations 为整数时与旧索引一致）。`paired_bootstrap`
  主判据口径不变。
- majority-vote 的 voted score 取均值是设计选择而非唯一合理口径；换口径须
  版本化记录。
- 确定性测试只验证记账/隔离/门禁语义，不验证任何真实模型行为；零 key 测试
  通过不得表述为"基线已跑通真实实验"。
