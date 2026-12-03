# 生产契约与离线回归（2026-11-14）

## 一、生产契约

`config/production.py` 定义当前生产策略的机器可读契约：

```python
CONTRACT = {
  "strategy_id": "ridge_base13_top1",
  "max_pos": 3,
  "position_mode": "equal_weight",
  "position_pct": 33.3333,
  "daily_top_n": 1,
  "hold_days": 3,
  "entry_mode": "next_open",
  "theme_gate": {"above_ma20": True, "min_limit": 3, "max_broken": 0.5},
  ...
}
CONTRACT_HASH = "...12位..."
```

所有值**派生自** `config/strategy.py`，不复制第二份数值；`validate()` 检查
“等权仓位 × max_pos = 100%”“daily_top_n ≤ max_pos”等一致性。

已接入：

- `engine/theme_pick.py`：产物带 `strategy_id` / `contract_hash`；
- `scripts/build_playbook.py`：计划书带 `production_contract` / `contract_hash` / `strategy_id`；
- 指纹 `input_knobs` 带 `strategy_id` / `position_mode` / `contract_hash`。

## 二、因子覆盖率审计

```bash
E:/anaconda3/python.exe scripts/fetch_ts_factors.py --audit
```

输出：日期数、因子数、应完成、已完成、覆盖率、raw 文件数、缺失样例。
覆盖率 <95% 返回退出码 1；`panel_ready` 为 true 才允许进入模型对比。

当前（2026-11-14）读数：

```json
{"dates": 47, "factors": 37, "expected": 1739, "done": 59,
 "coverage": 0.0339, "raw_files": 0, "missing": 1680,
 "panel_ready": false}
```

## 三、离线路径测试

`tests/test_pipeline_paths.py` 用合成 fixture 覆盖：

1. **1 候选**：`w_target_pct=33.33`、`position_mode=equal_weight`、风险提示存在；
2. **0 候选（阶段拦）**：`rows=[]`，`dropped` 带“题材处于…”原因；
3. **契约**：`max_pos=3`、`equal_weight`。

`tests/test_production_contract.py` 锁契约一致性与 `buy_blocked_layer` 四种阻塞层；
`tests/test_fetch_audit.py` 锁审计的 `panel_ready` 判定。

## 四、验证

`pytest` 151 项、`selftest` 1188 项、`smoke` 31 项、脚本索引一致。
