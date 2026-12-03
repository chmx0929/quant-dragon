# Tushare 37 因子诊断（2026-11-16）

## 结论

- 覆盖率 94.6%~99.6%，无低覆盖断档。
- 37 因子高度冗余：16 个主成分解释 80%，最大相关 0.956。
- 2024-01~2026-09（33 个月）没有显著正多空。
- MACD、fcf_to_market 显著负多空（q=0.043/0.005）；不能事后翻符号当 alpha。
- small_cap_reversal_21d 多空 19.7%、t=1.53、q=0.47；与 size 相关 0.748，可能是小市值暴露。
- alpha101_2 IC 显著（q=0.045），但多空扣成本约 0，经济意义弱。
- 与 stk_factor_pro：技术类因子 R² 0.54~0.91，已高度重叠；财务/alpha 类更独立但 IC 弱。

## 产物

- research/factor_lab/run_factor_diagnostics.py
- research/factor_lab/report.md
- research/factor_lab/coverage.json
- research/factor_lab/correlation.json
- research/factor_lab/backtest.json
- research/factor_lab/complementarity.json

## 决策

不加入生产。下一步做市值/行业中性、2018-2023 历史补充、正交化 walk-forward。


## 后续验证（2026-11-16）

- 市值中性后 small_cap 多空 10.61%、t=1.24，long-only 超额 0.20%；
  原始 19.71%/9.70% 主要来自小市值暴露。
- 37 因子按 |corr|>=0.8 聚成 6 个多因子簇，代表：earnings_to_price、
  yoy_net_profit、avg_turnover_5d、return_63d、return_std_21d、size。
- walk-forward Top5/Top10 复合多空 1.00%/5.34%，t=0.27/0.51，不显著。
- MACD/fcf 在 2022-12~2023-12 仍为负多空（t=-4.47/-4.16），但负显著不等于可做多；
  不反向、不进生产。
- 下一步：补 2018-2023 历史、先验假设、正交化复合。
