# 固定经济先验组合（2026-11-15）

## 目的

避免 walk-forward 选择过程失败，改用固定经济先验组合：

- dist60 低（超跌）
- turnover 低
- vol20 低
- amount_trend 低

等权 rank，regime 固定 breadth≥50% 且 5 日>0，Top1/Top3，持 3 日。

## 结果

| 组合 | OOS Top1 | 2024 | 2025 | 2026 | 2026 Top3 |
|---|---:|---:|---:|---:|---:|
| dist60 | **+110.97%** | +12.24% | +66.37% | +12.68% | +6.44% |
| dist60+turnover | +6.12% | +9.84% | **−13.69%** | +12.23% | +2.25% |
| dist60+turnover+vol20 | −37.77% | −19.87% | −0.43% | −22.00% | −21.44% |
| dist60+turnover+amount_trend | +57.99% | +43.48% | **−9.05%** | +20.97% | −10.88% |
| dist60+turnover+vol20+amount_trend | −36.12% | −12.36% | −7.59% | −21.03% | −23.22% |

## 结论

- 没有组合在所有年份为正；加入低换手/低波/量能后，2025 转负。
- dist60 单独仍是唯一全为正的，但它是同段 OOS 事后选择，存在选择偏差。
- 固定经济先验没有解决稳健性问题。
- 当前数据/因子下，未找到通过 walk-forward 的稳健策略。

## 产物

- scripts/research_fixed_composite.py
- artifacts/fixed_composite_report.json
