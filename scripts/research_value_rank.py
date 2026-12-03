#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""价值族排序键试验：综合分 / ROE 分位 / 低 PE（2026-11-16）。

目的：判断「价值族无效」是不是排序键选错了 —— 如果换成纯质量（ROE）或纯便宜（低 PE）
就能分年稳定，那还有救；如果都不行，就停止在这个方向继续优化。

口径：价值族候选池不变（同日通过三巨头规则的票），只改取前 5 的排序键；
20 日持有、3 仓、同行业 1 只、真实费用。输出 data/backtest/value_rank_variants.json
"""
from __future__ import annotations

import json
import pickle
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402
from quant.screen.masters import (family_score, industry_momentum,  # noqa: E402
                                  percentile_map, score_masters)
from quant.screen.pit_fund import PitFund  # noqa: E402
from scripts.backtest_schemes import CACHE, hist, is_main, is_st, num  # noqa: E402

HOLD = 20
TOP_N = 5
OUT = ROOT / "data" / "backtest" / "value_rank_variants.json"


def build(days, mkt, meta, pit):
    pools = {}
    for i, day in enumerate(days):
        if i < 21 or i + HOLD + 1 >= len(days):
            continue
        feats = {}
        for code, q in mkt[day].items():
            if not is_main(code):
                continue
            name = str((meta.get(code) or {}).get("name") or "")
            if is_st(name):
                continue
            cl, am = hist(mkt, days, code, i)
            feats[code] = (q, cl, am)
        if not feats:
            continue
        moms = {c: (cl[-1] / cl[-21] - 1) for c, (q, cl, am) in feats.items()
                if len(cl) >= 21 and cl[-21]}
        pm = percentile_map(moms)
        ind_of = {c: str((meta.get(c) or {}).get("industry") or "") for c in feats}
        ind_mom = industry_momentum(moms, ind_of)
        qs = [f[0] for f in feats.values()]
        n = len(qs) or 1
        mctx = {"limit_up": sum(1 for x in qs if num(x.get("pct_chg")) >= 9.8),
                "up_ratio": sum(1 for x in qs if num(x.get("pct_chg")) > 0) / n}
        fund = pit.snapshot_with_pct(day)
        cand = []
        for code, (q, cl, am) in feats.items():
            r = score_masters(q, cl, am, mom20_pct=pm.get(code),
                              industry_mom=ind_mom.get(ind_of.get(code)),
                              market_ctx=mctx, fund=fund.get(code))
            if not r:
                continue
            fr = family_score(r["detail"], "value")
            if not fr:
                continue
            f = fund.get(code) or {}
            cand.append({"code": code, "theme": ind_of.get(code) or code, "signal_date": day,
                         "amount_yuan": num(q.get("amount")) * 1000,
                         "score": fr["score"], "roe": f.get("roe_pct"), "pe": f.get("pe")})
        if cand:
            pools[i] = cand
    return pools


def pick(pool, key):
    if key == "score":
        rows = sorted(pool, key=lambda r: -r["score"])
    elif key == "roe":
        rows = sorted([r for r in pool if r["roe"] is not None], key=lambda r: -r["roe"])
    else:
        rows = sorted([r for r in pool if r["pe"] and r["pe"] > 0], key=lambda r: r["pe"])
    return [{k: r[k] for k in ("code", "theme", "signal_date", "amount_yuan")} for r in rows[:TOP_N]]


def main():
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    days = sorted(d for d in mkt if d >= "20240102")
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    pit = PitFund()
    pools = build(days, mkt, meta, pit)
    if not pools:
        print("no pools", file=sys.stderr)
        return 2
    start = min(pools)
    rows = []
    for key, label in (("score", "综合分"), ("roe", "ROE分位"), ("pe", "低PE")):
        sig = {}
        for i, pool in pools.items():
            got = pick(pool, key)
            if got:
                sig[i] = got
        if not sig:
            continue
        cfg = ShortConfig(hold_days=HOLD, capital=1000000, max_positions=3, per_theme=1,
                          stop_pct=0, exit_mode="open")
        res = simulate(days, mkt, sig, cfg, start=start, end=len(days))
        yrs = {}
        for y in sorted({days[j][:4] for j in range(start, len(days))}):
            idxs = [j for j in range(start, len(days)) if days[j][:4] == y]
            if len(idxs) > HOLD + 2:
                rr = simulate(days, mkt, sig, cfg, start=idxs[0], end=idxs[-1] + 1)
                yrs[y] = rr["return_pct"]
        rows.append({"key": key, "label": label, "total_pct": res["return_pct"],
                     "mdd_pct": res["max_drawdown_pct"], "win_pct": res["win_pct"],
                     "mean_trade_pct": res["mean_trade_pct"], "n_trades": res["n_trades"],
                     "by_year": yrs})
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "market": mkt_path.name, "window": [days[start], days[-1]], "hold": HOLD,
           "rule": "价值族候选池不变，只改排序键；20 日持有、3 仓、同行业1只",
           "variants": rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("窗口", out["window"][0], "~", out["window"][1])
    for r in rows:
        yrs = " ".join("%s:%+.1f%%" % (y, v) for y, v in r["by_year"].items())
        print("%-8s 累计 %8.2f%% 回撤 %6.2f%% 胜率 %5s 均笔 %7s 笔数 %3d | %s" % (
              r["label"], r["total_pct"], r["mdd_pct"], r["win_pct"],
              r["mean_trade_pct"], r["n_trades"], yrs))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())