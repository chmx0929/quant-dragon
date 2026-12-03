# Regime 变体敏感性（2026-11-15）

对稳健低吸候选做了预指定变体测试：hold 2/3、regime 模式 breadth/mkt5/both/mkt20/none、stop 0/5/8。只测 Top1。

## 主要结果（OOS 2024-2026 / 2026）

| 变体 | OOS | OOS MDD | 2026 | 2026 MDD |
|---|---:|---:|---:|---:|
| both_h3_s0（当前候选） | **+110.97%** | −27.62% | +12.68% | −27.60% |
| breadth_h3_s0 | +84.42% | **−23.88%** | **+28.42%** | −? |
| breadth_h2_s0 | +67.23% | −27.37% | **+45.39%** | −? |
| mkt20_h3_s0 | +28.04% | −22.85% | +11.11% | −? |
| both_h2_s0 | +17.34% | −27.83% | +28.26% | −? |
| none_h3_s0 | +185.87% | −46.25% | −18.79% | −? |

stop>0 多数变体更差；hold2 的 OOS 明显弱于 hold3。

## 结论

- 当前候选仍是 **both_h3_s0**，因为它是上一轮预先指定的主规则，OOS Calmar 最高。
- breadth-only 在 2026 更好、MDD 更低，但这是看到 holdout 后的比较；不据此改主规则，避免用 holdout 选参。
- none（无 regime）OOS 最高但 2026 为负，不能要。
- stop 不采用。

## 产物

- scripts/research_regime_variants.py
- artifacts/regime_variants_report.json
