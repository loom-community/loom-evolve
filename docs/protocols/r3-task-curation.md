# R3 协议：任务区分度治理（task curation）

状态：v1，2026-12-26。实现：`src/loom_evolve/curation.py`；测试：`tests/test_r3_curation.py`。
背景：R2 校准反复失败于 extraction 太易（>80%）、code_repair 太难（<20%），进化搜索在
无区分度的任务集上学不到信号。借鉴 GEPA-Curator（2026-12）的四分类思路。

## 输入

评估矩阵 = 行列表，与 `calibration.summarize` 同构：每行含 `task`（任务 id）、
`seed_index`（种子/候选编号）、`success`（bool）、`score`（float）。同一
`(task, seed_index)` 出现多行即"同配置重复运行"，是 Flaky 检测的唯一依据。

## 分类判据（按优先级）

1. **Flaky**：存在重复配置，且 `flip_rate ≥ flaky_flip_rate` 或
   `max_score_variance ≥ flaky_score_variance`。
   - `flip_rate` = 少数派运行数 / 重复配置总运行数（每个配置内与多数结果不一致的运行占比，
     任务级聚合）。
   - `max_score_variance` = 各配置"同结果组内"分数方差的最大值（总体方差）。组内计算使
     二值 success 噪声只走 flip 判据、部分分不稳定只走方差判据，两者正交不互相吞并。
2. **Easy**：所有候选成功率 `min_candidate_rate ≥ easy_rate`（保留但标记，不剔除）。
3. **Impossible**：所有候选成功率 `max_candidate_rate ≤ impossible_rate`。
4. **Optimizable**：其余。

Flaky 优先于 Easy/Impossible：结果不可信时成功率本身无意义。无重复运行的任务无法判
Flaky（`flip_rate = 0`），这是已知盲区而非"稳定"的证明。

## 阈值默认值与理由（先验设定）

| 阈值 | 默认 | 理由 |
|---|---|---|
| `easy_rate` | 0.8 | 与 R2 失败模式对齐：extraction >80% 即无区分度；也与 gates 类别上限 0.80 一致 |
| `impossible_rate` | 0.05 | 45 次运行里 ≤2 次成功基本无梯度信号；比 gates 下限 0.20 宽，避免把"难但可学"误杀 |
| `flaky_flip_rate` | 0.2 | ≥20% 运行与同配置多数结果矛盾时，成功率估计已不可用作选择依据 |
| `flaky_score_variance` | 0.05 | 分数在 [0,1]，组内方差 0.05 ≈ 标准差 0.22，超过即部分分不可复现 |

所有阈值可经 `CurationThresholds` 配置；非法取值（如 `impossible_rate ≥ easy_rate`）
在构造时抛 `ValueError`。

## API 与校准 gates 的关系

- `classify_tasks(rows, *, thresholds)`：每任务的类别 + 判据数值（各候选 rate、
  flip_rate、方差、重复配置数）。
- `curate_tasks(rows, *, thresholds)`：剔除 Impossible/Flaky，Easy 保留并在
  `easy_tasks` 标记；返回 `kept_rows`、各类计数、被剔除清单、阈值与判据数值，全部可审计。
- `curated_calibration(rows, *, thresholds)`：先 curate，再对 `kept_rows` 调用**原样**的
  `summarize` + `calibration_gates`（best-seed 35–60%、各类 20–80%、spread ≥ 0.05、
  完整性门）。`passed` 严格等于 `gates["passed"]`——curation 只删行、不改阈值，
  删任务会自然触发完整性门失败，因此不可能把失败校准洗成通过。测试
  `test_curation_does_not_weaken_completeness_gate` 等对此显式断言。

## 诚实局限

- 四个默认阈值是**先验拍定**，未用真实模型评估数据校准；上线前须用 R2 真实评估矩阵
  复核误杀/漏杀率，并按预注册流程版本化任何调整。
- 单次运行无法检测 Flaky；建议每配置 ≥3 次重复才有像样的 flip 估计，本协议不强制
  重复次数（预算约束），报告如实给出 `repeated_configs` 供判断证据强度。
- "所有候选都易/都难"用的是 min/max 判据，对离群候选敏感；这是有意保守（宁可标记），
  但候选数很少时统计意义有限。
- 分类基于当前候选池；池子换血后类别可能漂移，curation 需在每轮校准后重跑而非一次定终身。
