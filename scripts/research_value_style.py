#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""价值族风格归因：市值 / 波动 / 行业 / 年份 × 未来 20 日超额（2026-11-16）。

问题
----
价值族 rank IC 转正、20 日持有全窗口 +6.01%，但分年看 2024 +15.95% / 2025 -18.36% / 2026 -10.61%，
说明「有效」可能只发生在特定风格环境。本脚本把每个价值信号（每日前 5）打上特征标签，
统计它未来 20 个交易日的超额收益（相对上证），看看超额到底来自哪些票、哪些年份。

口径
----
- 信号：价值族评分（段永平/巴菲特/林奇），每日前 5；T 日收盘出信号。
- 收益：T+1 开盘买入，T+21 开盘卖出（20 个交易日）；开盘涨停视为买不进，剔除并计数。
- 超额：个股收益 - 同期上证收益。
- 分组：年份 / 流通市值 / 20 日波动分位 / 行业。

输出：data/backtest/value_style_attribution.json
"""
from __future__ import annotations

import json
import math
import pickle
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.screen.masters import (family_score, industry_momentum,  # noqa: E402
                                  percentile_map, score_masters)
from quant.screen.pit_fund import PitFund  # noqa: E402
from scripts.backtest_schemes import CACHE, hist, is_main, is_st, num  # noqa: E402

START_DATE = "20240102"
HOLD = 20
TOP_N = 5
OUT = ROOT / "data" / "backtest" / "value_style_attribution.json"
IDX = {}


def _stats(vals):
    if not vals:
        return {"n": 0, "mean_excess_pct": None, "win_pct": None}
    return {"n": len(vals),
            "mean_excess_pct": round(100 * statistics.fmean(vals), 3),
            "win_pct": round(100 * sum(1 for v in vals if v > 0) / len(vals), 2)}


def _circ_bucket(x):
    if x is None:
        return "unknown"
    if x < 100:
        return "<100"
    if x < 300:
        return "100-300"
    if x < 1000:
        return "300-1000"
    return ">1000"


def main():
    global IDX
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    days = sorted(d for d in mkt if d >= START_DATE)
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    IDX = pickle.loads(next(CACHE.glob("index_000001SH_*.pkl")).read_bytes())
    pit = PitFund()
    rows = []
    skipped = {"limit_up_entry": 0, "missing_bar": 0, "no_bench": 0}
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
            if fr:
                cand.append((fr["score"], code))
        if not cand:
            continue
        cand.sort(key=lambda x: -x[0])
        entry_i, exit_i = i + 1, i + HOLD + 1
        bench = None
        if days[entry_i] in IDX and days[exit_i] in IDX:
            bench = IDX[days[exit_i]] / IDX[days[entry_i]] - 1
        for score, code in cand[:TOP_N]:
            q, cl, am = feats[code]
            e_row = mkt[days[entry_i]].get(code)
            x_row = mkt[days[exit_i]].get(code)
            if not e_row or not x_row or not num(e_row.get("open")) or not num(x_row.get("open")):
                skipped["missing_bar"] += 1
                continue
            if num(e_row["open"]) >= num(e_row.get("pre_close")) * 1.099:
                skipped["limit_up_entry"] += 1
                continue
            if bench is None:
                skipped["no_bench"] += 1
                continue
            fwd = num(x_row["open"]) / num(e_row["open"]) - 1
            rs = [cl[k] / cl[k - 1] - 1 for k in range(1, len(cl)) if cl[k - 1]]
            mu = statistics.fmean(rs) if rs else 0.0
            vol = math.sqrt(sum((r0 - mu) ** 2 for r0 in rs) / len(rs)) if len(rs) > 5 else None
            rows.append({"date": day, "year": day[:4], "code": code, "score": score,
                         "circ_yi": round(num(q.get("circ_mv")) / 1e4, 1),
                         "vol20": (round(vol, 4) if vol is not None else None),
                         "mom20": round(100 * (cl[-1] / cl[-21] - 1), 2) if cl[-21] else None,
                         "industry": ind_of.get(code) or "unknown",
                         "excess": fwd - bench, "fwd": fwd})
    if not rows:
        print("no rows", file=sys.stderr)
        return 2
    vols = sorted(r["vol20"] for r in rows if r["vol20"] is not None)
    q1, q2, q3 = (vols[int(len(vols) * p)] for p in (0.25, 0.5, 0.75))
    for r in rows:
        v = r["vol20"]
        if v is None:
            r["vol_bucket"] = "unknown"
        elif v <= q1:
            r["vol_bucket"] = "低波"
        elif v <= q2:
            r["vol_bucket"] = "中低波"
        elif v <= q3:
            r["vol_bucket"] = "中高波"
        else:
            r["vol_bucket"] = "高波"
        r["circ_bucket"] = _circ_bucket(r["circ_yi"])

    def group(key):
        acc = {}
        for r in rows:
            acc.setdefault(r[key], []).append(r["excess"])
        items = sorted(acc.items(), key=lambda kv: -len(kv[1]))
        return {k: _stats(v) for k, v in items}

    year_circ = {}
    year_vol = {}
    for r in rows:
        year_circ.setdefault(r["year"], {}).setdefault(r["circ_bucket"], []).append(r["excess"])
        year_vol.setdefault(r["year"], {}).setdefault(r["vol_bucket"], []).append(r["excess"])
    year_circ = {y: {k: _stats(v) for k, v in d.items()} for y, d in year_circ.items()}
    year_vol = {y: {k: _stats(v) for k, v in d.items()} for y, d in year_vol.items()}
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "market": mkt_path.name, "window": [days[0], days[-1]], "hold": HOLD, "top_n": TOP_N,
           "n_signals": len(rows), "skipped": skipped,
           "vol_quartiles": {"q1": round(q1, 4), "q2": round(q2, 4), "q3": round(q3, 4)},
           "overall": _stats([r["excess"] for r in rows]),
           "by_year": group("year"), "by_circ": group("circ_bucket"),
           "by_vol": group("vol_bucket"), "by_industry": group("industry"),
           "year_circ": year_circ, "year_vol": year_vol,
           "rule": "价值族前5；T+1 开盘买、20 交易日后开盘卖；超额=个股-上证同期；开盘涨停剔除"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("样本", len(rows), "剔除", skipped)
    print("总超额", out["overall"])
    print("年份", json.dumps(out["by_year"], ensure_ascii=False))
    print("市值", json.dumps(out["by_circ"], ensure_ascii=False))
    print("波动", json.dumps(out["by_vol"], ensure_ascii=False))
    print("寒道", json.dumps(dict(list(out["by_industry"].items())[:8]), ensure_ascii=False))
    for y in sorted(year_circ):
        print("分年", y, "市值", json.dumps(year_circ[y], ensure_ascii=False))
        print("分年", y, "波动", json.dumps(year_vol.get(y, {}), ensure_ascii=False))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())