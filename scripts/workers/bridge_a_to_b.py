# -*- coding: utf-8 -*-
"""桥接：A 的题材池挂单计划（plan）→ B 的 3 日持有撮合（short_horizon）。

目的：把 A 的选股信号放进 B 的交易规则（持有 3 日、无止盈止损），
得到同一把尺子下的 A 收益，回答「A 的信号本身有多强」。

数据来源：
  data/backtest/cache/plan_g_3.5_4.0_pt1.pkl  A 的 plan（{idx: [code/theme/...]}）
  data/backtest/cache/marketx_20220104_20261106.pkl  行情

注意：
  - plan 的 idx 是 A 回测 days 的索引（A 从 20240102 起，共 666 天）；
  - 这里用 marketx 中 >= 20240102 的日期列表按位对齐，末尾不足则截断；
  - 输出只做研究对比，不覆盖生产。
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
PLAN = CACHE / "plan_g_3.5_4.0_pt1.pkl"
MX = CACHE / "marketx_20220104_20261106.pkl"


def main() -> int:
    plan_d = pickle.loads(PLAN.read_bytes())
    plan = plan_d["plan"]
    mx = pickle.loads(MX.read_bytes())
    all_days = sorted(mx)
    a_days = [d for d in all_days if d >= "20240102"]
    print(f"[bridge] plan {len(plan)} 天 / 行情 {len(all_days)} 天 / A 对齐 {len(a_days)} 天", flush=True)

    idx_of = {d: i for i, d in enumerate(all_days)}
    sig = {}
    for i, rows in plan.items():
        if i >= len(a_days):
            continue
        d = a_days[i]
        sig[i] = [{"code": r["code"], "theme": r.get("theme", "全市场"),
                   "signal_date": d, "amount_yuan": 1e8} for r in rows]
    print(f"[bridge] 信号 {len(sig)} 天 / {sum(len(v) for v in sig.values())} 条", flush=True)

    cfg = ShortConfig(hold_days=3, capital=1_000_000.0, max_positions=20, per_theme=1)
    out = simulate(a_days, mx, sig, cfg)
    print(f"[bridge] A 信号 + B 撮合（3 日持有）：笔数={out['n_trades']} "
          f"胜率={(out['win_pct'] or 0):.1f}% 累计={out['return_pct']:+.1f}% "
          f"回撤={-out['max_drawdown_pct']:+.1f}%", flush=True)
    print("[bridge] keys " + str(list(out)), flush=True)
    print("[bridge] rejects " + str(out.get("rejects")), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
