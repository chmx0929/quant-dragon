# -*- coding: utf-8 -*-
"""「每日 1 只 + 次日开盘买 + T+3 收盘卖」净值序列（持仓槽位 + 现金账户）。

与线上口径对齐：
- 信号日 T 从 plan 取 1 只（优先 excess_score 最高）
- T+1 开盘价买入，T+3 收盘价卖出
- 3 个槽位（持有 3 天 ⇒ 最多 3 只并发），每只占用 1/3 净值
- 满槽时新信号丢弃（与线上 MAX_POS 一致）
- 买入扣现金、卖出回现金；净值 = 现金 + 持仓市值

输出 artifacts/health_equity.json（equity_monthly 供 strategy_health 读）
"""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "artifacts" / "health_equity.json"
SLOTS = 5
COST = 0.0013  # 单边约 13bp（佣金+印花+滑点近似）


def main() -> int:
    plan_pkl = CACHE / "plan_g_3.5_4.0_pt1.pkl"
    mkt_pkl = CACHE / "marketx_20240102_20261109.pkl"
    if not plan_pkl.exists() or not mkt_pkl.exists():
        print("[he] 缺 plan 或行情缓存", file=sys.stderr)
        return 2

    plan = pickle.loads(plan_pkl.read_bytes())["plan"]
    mkt = pickle.loads(mkt_pkl.read_bytes())
    days = sorted(mkt)
    idx = {d: i for i, d in enumerate(days)}
    a_days = [d for d in days if d >= "20240102"]

    # 构造 buy_day -> [code] 的信号表
    buy_map: dict[str, list[str]] = {}
    for i, rows in sorted(plan.items()):
        if not rows or i >= len(a_days):
            continue
        d0 = a_days[i]
        j = idx[d0]
        if j + 3 >= len(days):
            continue
        best = sorted(rows, key=lambda r: -(r.get("excess_score") or -9e9))[0]
        buy_map.setdefault(days[j + 1], []).append(best.get("code"))

    # 槽位净值模型：3 个独立槽，每槽 1/3 资金，按收益率滚动（不模拟股数）
    slots = [{"eq": 1 / SLOTS, "code": None, "buy_px": None, "sell_day": None}
             for _ in range(SLOTS)]
    curve: list[tuple[str, float]] = []
    n_trades = 0
    trade_rets: list[float] = []
    for d in days:
        # 1) 卖出到期
        for s in slots:
            if s["sell_day"] == d and s["code"]:
                q = mkt[d].get(s["code"])
                if q and q.get("close") and s["buy_px"]:
                    _r = q["close"] / s["buy_px"] - 1
                    trade_rets.append(_r)
                    s["eq"] *= (1 + _r) * (1 - COST * 2)
                s.update(code=None, buy_px=None, sell_day=None)
        # 2) 买入当日信号（空槽才接）
        for code in buy_map.get(d, []):
            free = [s for s in slots if s["code"] is None]
            if not free:
                break
            q = mkt[d].get(code)
            px = q.get("open") if q else None
            if not px:
                continue
            free[0].update(code=code, buy_px=px, sell_day=days[idx[d] + 3])
            n_trades += 1
        curve.append((d, sum(s["eq"] for s in slots)))

    if not curve:
        print("[he] 无有效净值", file=sys.stderr)
        return 3

    monthly: dict[str, float] = {}
    for d, v in curve:
        monthly[d[:6]] = v
    eq_monthly = [[f"{ym}28", v] for ym, v in sorted(monthly.items())]
    eq_monthly[-1][0] = curve[-1][0]

    total = (curve[-1][1] - 1.0) * 100
    peak, mdd = 0.0, 0.0
    for _, v in curve:
        peak = max(peak, v)
        mdd = max(mdd, (peak - v) / peak * 100 if peak else 0)
    res = {
        "window": {"start": days[0], "end": days[-1],
                   "n_trades": n_trades, "slots": SLOTS},
        "nav_final": round(curve[-1][1], 4),
        "total_return_pct": round(total, 2),
        "max_drawdown_pct": round(mdd, 2),
        "equity_monthly": eq_monthly,
        "n_closed": len(trade_rets),
        "win_rate_pct": round(sum(1 for x in trade_rets if x > 0) / len(trade_rets) * 100, 1) if trade_rets else None,
        "mean_ret_pct": round(sum(trade_rets) / len(trade_rets) * 100, 2) if trade_rets else None,
        "median_ret_pct": round(sorted(trade_rets)[len(trade_rets)//2] * 100, 2) if trade_rets else None,
        "rule": "T+1 开盘买 / T+3 收盘卖 / 3 槽位 / 单边成本 13bp",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[he] 累计 {total:+.2f}%  回撤 {mdd:.2f}%  笔数 {n_trades} → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
