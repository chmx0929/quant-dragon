# 产物身份与配置指纹（2026-11-17）

## 一、preopen / intraday / close 分离

`engine.pick` 新增 `latest_html_name(moment)`：

| moment | 最新页 |
|:--|:--|
| preopen | `reports/pick-latest.html`（**执行权威版**） |
| auction / intraday / closing | `reports/pick-intraday-latest.html` |
| closed | `reports/pick-close-latest.html` |

`daily_panorama` 的所有 HTML 注入（梯队/首选/热门/降级横幅）改为按同一 moment 选择目标文件；盘中重算不再覆盖 preopen。

pick JSON 新增 `artifact_role` 字段。

## 二、配置指纹补全

`config/production.py` 的 `CONTRACT` 新增：

- `theme_gate_enabled`
- `stage_gate_enabled`
- `market_theme_top_k`
- `exec_stop_pct`
- `exec_exit_mode`

`CONTRACT_HASH` 当前 = `42e3aca3773c`。health 产物也写入 `contract_hash` / `live_stop_atr_mult` / `live_stop_note`。

## 三、健康与执行止损

health 产物显式记录：

```json
{
  "contract_hash": "42e3aca3773c",
  "live_stop_atr_mult": 12.0,
  "live_stop_note": "实盘计划另含 12ATR 灾难止损；本回测只按时间退出"
}
```

避免把“无灾难止损的健康曲线”误读成实盘收益。

## 四、计划书 capital 保护

`build_playbook` 复用 `action.orders` 时：

- 若 CLI `--capital` 与 action 生成时不一致 ⇒ 按 action 的标的代码重算股数；
- 若重算后无法复现 action 标的 ⇒ 退出码 4，拒绝混用。

## 五、当前遗留

- 2026-11-17 10:52 的 `reports/pick-latest.html` 是**修复前**的盘中版，尚未回填；
  下一次 preopen 运行会重新写 `pick-latest.html`，盘中版写 `pick-intraday-latest.html`。
- 10:52 的旧 pick JSON 中 `funnel.buy_recommendations=3` 是执行前候选数；
  `engine.pick` 已同步为 execution 数，下一次运行生效。

## 六、验证

`pytest` 151 项、`selftest` 1187 项、`smoke` 31 项、脚本索引一致。
