# 机构式系统（研究归档）

> **状态：研究归档，不参与生产。**
> 2026-11-08 从 `scripts/` 与 `docs/` 移入，目的是保持主项目整洁、避免研究代码
> 影响生产链路。生产入口仍是 `scripts/quant_system.py` + `engine/pick`。

## 这是什么

PIT 全市场股票池 + 49 维特征 + 三折 walk-forward 的机构式基线（B），
用于与线上龙头策略（A）做同口径对比。

## 最终结论（详见 `docs/FACTOR_LIBRARY.md`）

- 最好单点：**+85.1% / 回撤 34.5%**（49 维、异构、hl120、主板）；
- 但半衰期 60/120/250 = **+29.1% / +85.1% / −14.4%**，参数极不稳定；
- 三折合并后「B 信号 + A 规则」= **+15.6% / 30.6%**，低于线上 A 的 **+69.1% / 15.0%**；
- ⇒ **B 不替代线上 A**；B 仅在 2026 弱市有相对优势（+21.6% vs A −5.8%）。

## 运行方式

```bash
E:/anaconda3/python.exe research/institutional/institutional_model.py \
  --start 20220104 --end 20261106 --feature-set inst --screen relaxed \
  --hetero --half-life 120 --main-only
```

## 文件

| 文件 | 用途 |
|---|---|
| `institutional_model.py` | 主模型：PIT 池 + 49 维 + 三折 walk-forward |
| `workers/factor_lab.py` | 258 个候选因子（43 基础 × 6 变换） |
| `workers/bridge_a_to_b.py` | A 信号 → B 撮合 |
| `workers/bridge_b_to_a.py` | B 信号 → A 的 ATR 撮合 |
| `workers/alpha_report_rc.py` | 分析师预期因子（report_rc） |
| `workers/universe_quality.py` | Piotroski 质量分 |
| `workers/portfolio_opt.py` | SLSQP 组合优化器原型 |
| `WORKERS.md` | 多 worker 并行框架与首批产出 |
| `INSTITUTIONAL_PRACTICE.md` | 机构六环节对照与路线图 |

## 依赖的数据（只读，生产也在用）

- `data/backtest/cache/marketx_*.pkl`
- `data/backtest/cache/pit_stock_meta.pkl`
- `data/backtest/cache/fina_ext_panel.pkl`
- `data/backtest/cache/factor_lab.pkl`（6.6GB，可重建）
- `artifacts/workers/quality_scores.pkl`
- `artifacts/b_signals*.json`

## 纪律

- 本目录的代码、结论**不进入推送、不进入定时任务**；
- 若要重新启用，先过 `docs/FACTOR_LIBRARY.md` 的稳定性闸门，再改
  `scripts/quant_system.py` 与 `config/strategy.py`。
