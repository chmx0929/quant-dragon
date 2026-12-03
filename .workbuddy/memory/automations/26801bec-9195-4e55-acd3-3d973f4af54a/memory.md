# 自动化记忆 · 策略自迭代优化器（nightly）

## 任务口径（固定）
- 命令：`E:/anaconda3/python.exe scripts/auto_optimize.py --batch 12 --seed <S> --tag nightly`，随后 `--report`
- 晋级线：IS/OOS CAGR 同号 ∧ OOS CAGR > 11.88% ∧ OOS Calmar ≥ 0.518
- seed 选择规则：先验 seed=1 的前 N 个配置是否已在 `data/optimize/trials.jsonl` 里（逐字段比对），有重复才换 7 / 13
- 禁改策略代码与线上配置，只试验+记账

## 执行历史

### 2026-11-04 22:30（第 1 次本自动化运行）
- seed=1 的前 4 个配置与台账已有 4 条记录（tag=batch1, 17:59）逐字段一致 ⇒ 按规则改用 **seed=7**
- 结果：本批 12 个配置 **0 个晋级**；台账 K=16（batch1 4 + nightly 12），全台账 0 晋级
- 最优 OOS：`small pt1/1 open n/c3 8.0:12.0:120`，OOS +10.52% / DD 21.91% / Calmar 0.48，IS +31.87%
- 观察：IS 到 OOS 普遍大幅衰减（多例 IS +30~42% → OOS 为负），本批 12 个里仅 3 个 OOS 正收益
- 耗时实测：12 配置 1 分 49 秒（约 9s/配置），远快于预期的 30–40 分钟（缓存已热的可能大）；日志 `artifacts/auto_optimize_nightly_20261104.log`
- 结论：无任何建议改动线上配置

## 下次运行注意
1. seed=7 的 12 个配置现已全部在台账里 ⇒ 下次默认直接换 **seed=13**（仍需先比对一次，别盲信）
2. K 会持续增长，K>30 后任何"新最优"都要等 2–3 批复现才提；当前 K=16 已接近该阈值
3. `--report` 只按 oos_calmar 排序打印前 10，前 3 的 IS 回撤需自行从 jsonl 取
