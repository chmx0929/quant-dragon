# -*- coding: utf-8 -*-
"""策略参数单一源 —— 回测 / 线上 / 报告都必须从这里取，不许各自写死。

为什么需要（2026-11-05 审计 P1-2）
  同一批几何参数散落多处，已经漂移：
    · 线上 `quant/screen/levels.py` 的 `STOP_ATR_MULT = 12.0`
    · 但 `backtest_theme_geometry.py` / `_multilabel.py` / `_source.py` 三处
      仍写死 `TP_MULT, STOP_MULT = 6.0, 6.0`
  ⇒ 那 3 份回测报告描述的止损宽度是线上的**一半**，数字自洽、无人报警。
  改一处忘另一处就会让回测与线上分叉，且分叉是静默的。

★ 重要说明：把 STOP 从 6.0 对齐到 12.0 会**改变**上述脚本未来重跑的结果。
  已归档的那几份报告是按 6.0 生成的，读它们时要记得这一点。
  如需复现旧数字，显式传 `--stop-mult 6.0`（各脚本均支持覆盖）。

改动纪律
  新增/调整参数只改这里；改完必须重跑 selftest（其中有"A股策略常量单一源"断言）。
"""
from __future__ import annotations

# ---- 交易几何（ATR 倍数）----
TP_ATR_MULT = 6.0        # 止盈：入场 − / + 6×ATR（低吸路径）
STOP_ATR_MULT = 12.0     # 止损：灾难刹车（**勿再调窄**，回测证明更窄更差）
MAX_HOLD_DAYS = 120      # 兜底最长持有（交易日）

# ---- 组合与并发 ----
PLAN_PER_THEME = 1       # 每题材挂单数（定稿 = 1；每题材 3 只实测 -37.7pp）
MAX_POS = 20             # 最大并发持仓
MIN_LIMIT_UP = 3         # 题材进池的最小涨停家数

# ---- 挂单池排序口径 ----
# ★★ 2026-11-06 变更：由 "stop_dist"（止损距离升序）改为 "ma20_dist"（距 MA20 升序）。
#   依据 scripts/rank_ability.py（585 天全窗口 + 273 天样本外，12 个排序键对比）：
#     · 现行 stop_dist 样本外第 1 名 **-0.92%**，是 12 个键里最差的（低于随机 +0.82%）
#     · ma20_dist 全窗口 +2.54% / 样本外 +1.68%，vs 现行 +2.60pp（1.7σ）
#     · 注意：1.7σ **未达显著**（项目纪律 <2σ 视为不可分辨）⇒ 属方向性修正，
#       不要据此认为"排第一的就会涨"。
#   可选值：ma20_dist | stop_dist | amt_desc | pct_desc
POOL_SORT = "ma20_dist"

# ---- 震荡市不买（2026-11-06 新增）----
# 依据 scripts/regime_test.py（开盘价买入口径，T 日收盘可知、T+1 开盘买，无前视）：
#   按上证 vs MA20 + MA20 方向分三档，排序第 1 只的 20 日收益：
#     · down（空头排列）：全窗 +5.02% / 样本外 +4.09%（胜率 59.5%）
#     · up（多头排列）  ：全窗 +1.09% / 样本外 +0.52%
#     · range（震荡）   ：全窗 -1.54% / 样本外 -1.78%   ← 两窗口都亏
#   反事实：排除 range 后，全窗 +1.50%→+2.48%、样本外 +0.87%→+1.82%（两窗口一致 +1pp）
# ⚠ 单窗口显著性不足（down vs 全部 1.85σ、排除 range 0.69σ），主要依据是**两窗口复制**。
#   开关只影响「买不买」，不改仓位与选股逻辑，可随时回退。
RANGE_SKIP_BUY = True

# ---- 环境档位策略（原住 scripts/build_playbook.py::ENV_POLICY）----
# tier -> (最多新开笔数, 总仓位上限%)
ENV_POLICY = {
    "attack": (20, 100.0),
    "balance": (14, 70.0),
    "defend": (10, 50.0),
}

__all__ = [
    "TP_ATR_MULT", "STOP_ATR_MULT", "MAX_HOLD_DAYS",
    "PLAN_PER_THEME", "MAX_POS", "MIN_LIMIT_UP", "ENV_POLICY", "POOL_SORT", "RANGE_SKIP_BUY",
]
