#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""价值族组合构建试验：同行业最多 1/2/3/10 只（2026-11-16）。

背景：MA60 择时闸门在邻近窗口（MA40/80/120）全部失效 ⇒ 判为过拟合，不采用。
但同一批信号里「同行业最多 1 只」在不过滤时把 +6.01%（per_theme=10）拉到 +16.24%，
这是组合构建（分散）而不是市场择时，值得单独检验是否单调、是否分年稳定。

输出：data/backtest/value_diversify.json
"""
from __future__ import annotations

import json
import pickle
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402
from quant.screen.pit_fund import PitFund  # noqa: E402
from scripts.backtest_schemes import CACHE  # noqa: E402
from scripts.research_value_filters import build_rich_signals  # noqa: E402

HOLD = 20
PER_THEME = (1, 2, 3, 10)
OUT = ROOT / "data" / "backtest" / "value_diversify.json"


def main():
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    days = sorted(d for d in mkt if d >= "20240102")
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    pit = PitFund()
    rich = build_rich_signals(days, mkt, meta, pit)
    if not rich:
        print("no signals", file=sys.stderr)
        return 2
    sig = {i: [{k: r[k] for k in ("code", "theme", "signal_date", "amount_yuan")}
               for r in rs] for i, rs in rich.items()}
    start = min(sig)
    rows = []
    for pt in PER_THEME:
        cfg = ShortConfig(hold_days=HOLD, capital=1000000, max_positions=3, per_theme=pt,
                          stop_pct=0, exit_mode="open")
        res = simulate(days, mkt, sig, cfg, start=start, end=len(days))
        yrs = {}
        for y in sorted({days[j][:4] for j in range(start, len(days))}):
            idxs = [j for j in range(start, len(days)) if days[j][:4] == y]
            if len(idxs) > HOLD + 2:
                rr = simulate(days, mkt, sig, cfg, start=idxs[0], end=idxs[-1] + 1)
                yrs[y] = rr["return_pct"]
        rows.append({"per_theme": pt, "total_pct": res["return_pct"],
                     "mdd_pct": res["max_drawdown_pct"], "win_pct": res["win_pct"],
                     "mean_trade_pct": res["mean_trade_pct"], "n_trades": res["n_trades"],
                     "by_year": yrs})
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "market": mkt_path.name, "window": [days[start], days[-1]], "hold": HOLD,
           "rule": "价值族 top5；同行业最多 N 只；20 日持有；3 仓；真实费用",
           "variants": rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("窗口", out["window"][0], "~", out["window"][1])
    for r in rows:
        yrs = " ".join("%s:%+.1f%%" % (y, v) for y, v in r["by_year"].items())
        print("per_theme=%2d  累计 %8.2f%%  回撤 %6.2f%%  胜率 %5s  均笔 %7s  笔数 %3d | %s" % (
              r["per_theme"], r["total_pct"], r["mdd_pct"], r["win_pct"],
              r["mean_trade_pct"], r["n_trades"], yrs))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())