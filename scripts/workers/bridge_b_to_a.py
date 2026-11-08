# -*- coding: utf-8 -*-
"""反向桥接：B 的选股信号 → A 的 ATR 止盈止损撮合。

输入：
  artifacts/b_signals.json      B 的 ens 信号 {day_index: [{code, theme}]}
  data/backtest/cache/marketx_20220104_20261106.pkl

做法：
  1. 用 marketx 构造 mkt / hist（hist[code] = {idx, rows}）；
  2. 对每个信号日的 code，用 A 的 compute_levels 生成买区/止损/止盈；
  3. 调 A 的 simulate（ATR 止盈止损 + 买区挂单），得到"B 信号 + A 规则"的收益。

注意：只做研究对比，不覆盖生产。
"""
from __future__ import annotations

import json
import pickle
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as BP  # noqa: E402
from quant.screen.levels import compute_levels  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
MX = CACHE / "marketx_20220104_20261106.pkl"
SIG = ROOT / "artifacts" / "b_signals_all.json"
if not SIG.exists():
    SIG = ROOT / "artifacts" / "b_signals.json"


def main() -> int:
    mx = pickle.loads(MX.read_bytes())
    days = sorted(mx)
    sig = json.loads(SIG.read_text(encoding="utf-8"))
    sig = {int(k): v for k, v in sig.items()}
    print(f"[bridge] 信号 {len(sig)} 天 / {sum(len(v) for v in sig.values())} 条", flush=True)

    # hist：每只股票按日序列
    hist = {}
    for i, d in enumerate(days):
        for code, row in mx[d].items():
            h = hist.setdefault(code, {"idx": [], "rows": []})
            h["idx"].append(i)
            h["rows"].append(row)

    plan = defaultdict(list)
    miss = 0
    for i, sigs in sig.items():
        if i >= len(days):
            continue
        for s in sigs:
            code = s["code"]
            h = hist.get(code)
            if not h:
                miss += 1
                continue
            p = h["idx"].index(i) if i in h["idx"] else -1
            if p < 30:
                miss += 1
                continue
            lv = compute_levels(h["rows"][:p + 1])
            if lv is None or lv.is_limit_up or lv.buy_high <= 0 or lv.atr <= 0:
                miss += 1
                continue
            plan[i].append({
                "code": code, "theme": s.get("theme", "B"),
                "buy_high": lv.buy_high, "buy_low": lv.buy_low,
                "stop": lv.stop_loss, "tp": lv.take_profit_1,
                "atr": lv.atr, "entry_mid": lv.entry_mid,
            })
    print(f"[bridge] plan {sum(len(v) for v in plan.values())} 条 / 跳过 {miss}", flush=True)

    cfg = {"source": "B2", "per_theme": 3, "allowed_regimes": ("up", "down", "range", "unknown"),
           "max_hold": BP.MAX_HOLD, "init_cash": BP.INIT_CASH, "max_pos": 20}
    regime = {d: "up" for d in days}
    out = BP.simulate(cfg, days, mx, hist, dict(plan), regime)
    print(f"[bridge] B 信号 + A 规则：累计={out['total_return_pct']:+.1f}% "
          f"回撤={out['max_drawdown_pct']:.1f}% 笔数={out.get('n_trades')}", flush=True)
    print("[bridge] keys " + str(list(out))[:300], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
