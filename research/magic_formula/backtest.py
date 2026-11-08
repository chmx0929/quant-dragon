# -*- coding: utf-8 -*-
"""神奇公式（Magic Formula）A 股回测：ROIC + EV/EBITDA 双排序 Top30。

口径（对齐 Greenblatt 原版，按 A 股可得数据做近似）：
- ROIC = operate_profit / (total_assets - money_cap)
- EV   = total_mv(万元) × 10000 + total_liab - money_cap
- EV/EBIT = EV / operate_profit（MCP 无折旧摊销，用营业利润代理 EBIT）
- 过滤：ROIC ∈ [-50%, 100%]、EV/EBIT ∈ (0, 100]、operate_profit > 0
- 排序：ROIC 降序 + EV/EBIT 升序，composite = 两序位之和，取 Top30
- 调仓：每年 5 月第一个交易日（年报披露后），等权 30 只，持有 1 年
- 收益：marketx 后复权收盘，调仓日收盘买入、下一年调仓日收盘卖出
- 基准：上证指数（marketx 的 sh000001 或独立拉取）

输出：artifacts/magic_formula_backtest.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "artifacts" / "magic_formula_backtest.json"


def _pro():
    import scripts.backtest_plan_portfolio as BP
    return BP.TX._pro()


def _annual(pro, period: str) -> pd.DataFrame:
    inc = pro.income_vip(period=period,
                         fields="ts_code,operate_profit,ann_date,f_ann_date")
    bal = pro.balancesheet_vip(period=period,
                               fields="ts_code,total_assets,money_cap,total_liab")
    if inc is None or bal is None or inc.empty or bal.empty:
        return pd.DataFrame()
    inc = inc.drop_duplicates("ts_code")
    bal = bal.drop_duplicates("ts_code")
    m = inc.merge(bal, on="ts_code", how="inner")
    m = m[m["operate_profit"] > 0]
    m["invested"] = m["total_assets"] - m["money_cap"]
    m = m[m["invested"] > 0]
    m["roic"] = 100.0 * m["operate_profit"] / m["invested"]
    m = m[(m["roic"] >= -50) & (m["roic"] <= 100)]
    return m


def _rebalance_days(days: list[str], years: list[int]) -> dict[int, str]:
    out = {}
    for y in years:
        cand = [d for d in days if d.startswith(str(y)) and d[4:6] == "05"]
        if cand:
            out[y] = cand[0]
    return out


def main() -> int:
    mx = pd.read_pickle(CACHE / "marketx_20220104_20261106.pkl")
    days = sorted(mx)
    close = pd.DataFrame({d: {c: r.get("close") for c, r in mx[d].items()} for d in days}).T
    close.index.name = "date"
    pro = _pro()

    years = [2022, 2023, 2024, 2025, 2026]
    rebal = _rebalance_days(days, years)
    print("[mf] 调仓日", rebal, flush=True)

    equity = [1.0]
    rows = []
    for y in years[:-1]:
        d = rebal.get(y)
        if not d:
            continue
        period = f"{y-1}1231"
        m = _annual(pro, period)
        if m.empty:
            print(f"[mf] {period} 无数据", flush=True)
            continue
        # 估值：调仓日收盘市值
        try:
            db = pro.daily_basic(trade_date=d, fields="ts_code,total_mv")
            db = db.drop_duplicates("ts_code")
        except Exception as e:  # noqa: BLE001
            print(f"[mf] daily_basic {d} 失败 {e}", flush=True)
            continue
        m = m.merge(db, on="ts_code", how="inner")
        m["ev"] = m["total_mv"] * 10000 + m["total_liab"] - m["money_cap"]
        m = m[m["ev"] > 0]
        m["ev_ebit"] = m["ev"] / m["operate_profit"]
        m = m[(m["ev_ebit"] > 0) & (m["ev_ebit"] <= 100)]
        if len(m) < 30:
            print(f"[mf] {period} 合格 {len(m)} 只，不足 30", flush=True)
            continue
        m["roic_rank"] = m["roic"].rank(ascending=False, method="first")
        m["ev_rank"] = m["ev_ebit"].rank(ascending=True, method="first")
        m["score"] = m["roic_rank"] + m["ev_rank"]
        top = m.nsmallest(30, "score")
        codes = [c for c in top["ts_code"] if c in close.columns]
        if not codes:
            continue
        d_next = rebal.get(y + 1)
        if not d_next:
            continue
        r = (close.loc[d_next, codes] / close.loc[d, codes] - 1).mean()
        equity.append(equity[-1] * (1 + r))
        rows.append({"rebalance": d, "period": period, "n": len(codes),
                     "ret": round(float(r) * 100, 2),
                     "equity": round(equity[-1], 4)})
        print(f"[mf] {d} 买 {len(codes)} 只 → {d_next} 收益 {r*100:+.1f}%", flush=True)

    total = (equity[-1] - 1) * 100
    # 基准：上证同期
    sh = None
    for code in ("000001.SH", "sh000001"):
        if code in close.columns:
            sh = close[code]
            break
    bench = None
    if sh is not None and rows:
        d0, d1 = rows[0]["rebalance"], rebal.get(years[-1])
        if d1:
            bench = round(float(sh.loc[d1] / sh.loc[d0] - 1) * 100, 2)
    res = {"total": round(total, 2), "bench_sh": bench, "rows": rows,
           "note": "Top30 等权、年度调仓、收盘价买卖；未扣交易成本"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[mf] 累计 {total:+.1f}% | 上证 {bench}% | → {OUT.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
