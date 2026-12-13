#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Walk-forward (single-window) backtest for QuantBox schemes.

Scores daily signals for low_absorb/chase/limit_board and the three
master families (value/trend/emotion) from local marketx, simulates T+1 open /
hold 3 / open exit with config fees, and reports return/drawdown/win + rank IC +
TopK spread. Names and industry tags come from one metadata snapshot. The ST
filter and industry mapping therefore carry historical bias. News has a separate
short-window report because local news history starts 2026-09.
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

import numpy as np  # noqa: E402
from scipy.stats import spearmanr  # noqa: E402

from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402
from quant.screen.masters import (family_score, industry_momentum,  # noqa: E402
                                  percentile_map, score_masters)
from quant.screen.pit_fund import PitFund  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "data" / "plugin" / "quantbox_scheme_backtest.json"
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
START_DATE = "20240102"


def num(v, d=0.0):
    try: return float(v)
    except (TypeError, ValueError): return d


def is_main(code): return code.split(".")[0].startswith(MAIN)


def is_st(name): return "ST" in (name or "").upper()


def hist(mkt, days, code, i):
    closes, amts = [], []
    for d in days[max(0, i - 20):i + 1]:
        q = mkt[d].get(code)
        if q is None: continue
        closes.append(num(q.get("close")))
        amts.append(num(q.get("amount")))
    return closes, amts


def low_score(q, closes, amts):
    pct = num(q.get("pct_chg")); amount = num(q.get("amount")) / 1e5
    turnover = num(q.get("turnover_rate")); circ = num(q.get("circ_mv")) / 1e4
    if len(closes) < 21 or len(amts) < 6: return None
    if pct >= 9.8 or not (-1 <= pct <= 7): return None
    if not (amount >= 2 and 2 <= turnover <= 15 and circ >= 30): return None
    ma20 = sum(closes[-20:]) / 20
    dist = (closes[-1] / ma20 - 1) * 100 if ma20 else 0
    if dist < -3: return None
    prev5 = sum(amts[-6:-1]) / 5
    vr = amts[-1] / prev5 if prev5 > 0 else 0
    if vr < 1.2: return None
    mom20 = (closes[-1] / closes[-21] - 1) * 100 if closes[-21] else 0
    if mom20 > 20: return None
    score = (40 * min(vr / 3, 1) + 25 * max(0, 1 - abs(dist) / 5)
             + 20 * min(amount / 20, 1) + 15 * max(0, 1 - abs(pct - 3) / 6))
    return score


def chase_score(q, closes, amts, med5):
    pct = num(q.get("pct_chg")); amount = num(q.get("amount")) / 1e5
    turnover = num(q.get("turnover_rate")); circ = num(q.get("circ_mv")) / 1e4
    if len(closes) < 21 or len(amts) < 6: return None
    ma5 = sum(closes[-5:]) / 5; ma20 = sum(closes[-20:]) / 20
    prev5 = sum(amts[-6:-1]) / 5
    vr = amts[-1] / prev5 if prev5 > 0 else 0
    mom20 = (closes[-1] / closes[-21] - 1) * 100 if closes[-21] else 0
    if not (3 <= pct <= 8.5 and amount >= 3 and 3 <= turnover <= 20 and circ >= 30): return None
    if vr < 1.5 or closes[-1] < ma5 or closes[-1] < ma20 or not (0 <= mom20 <= 30): return None
    ret5 = closes[-1] / closes[-6] - 1 if closes[-6] else 0
    rel5 = (ret5 - med5) * 100
    if rel5 < 0: return None
    breakout = closes[-1] >= max(closes[-21:-1]) * 0.995 if len(closes) >= 21 else False
    return (30 * min(pct / 8.5, 1) + 20 * min(vr / 3, 1) + 15 * min(mom20 / 30, 1)
            + 15 * min(rel5 / 10, 1) + 10 * min(amount / 20, 1) + 10 * (1 if breakout else 0))


def limit_score(q):
    pct = num(q.get("pct_chg")); amount = num(q.get("amount")) / 1e5
    if pct < 9.8 or amount < 1: return None
    return min(pct / 10, 1) * 50 + min(amount / 10, 1) * 50


def metrics(curve, trades):
    if not curve: return {}
    total = curve[-1] / curve[0] - 1
    n = len(curve)
    rets = [curve[i] / curve[i-1] - 1 for i in range(1, n) if curve[i-1] > 0]
    ann = (1 + total) ** (252 / n) - 1 if n and total > -1 else None
    vol = statistics.stdev(rets) * math.sqrt(252) if len(rets) > 1 else None
    return {"total_pct": round(total * 100, 2),
            "ann_pct": round(ann * 100, 2) if ann is not None else None,
            "mdd_pct": round(min([v / max(curve[:i+1]) - 1 for i, v in enumerate(curve)] or [0]) * 100, 2),
            "sharpe": round((statistics.fmean(rets) * 252 - 0.02) / vol, 2) if vol else None,
            "win_pct": round(100 * sum(1 for t in trades if t["ret"] > 0) / len(trades), 2) if trades else None,
            "mean_trade_pct": round(100 * statistics.fmean(t["ret"] for t in trades), 3) if trades else None,
            "n_trades": len(trades)}


def main() -> int:
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    idx = pickle.loads(next(CACHE.glob("index_000001SH_*.pkl")).read_bytes())
    out, _ = replay(mkt, meta, idx, mkt_path.name)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:4000])
    return 0


def replay(mkt, meta, idx, market_name, *, require_fund=False):
    """复用面板研究的原始评分和撮合。返回汇总和逐笔回放，调用方决定是否写面板文件。

    meta 仍为旧版名称与行业快照，不能据此声称逐日排除了历史 ST。
    """
    days = sorted(d for d in mkt if d >= START_DATE)
    details = {}

    MASTER_SCHEMES = ("masters_value", "masters_trend", "masters_emotion")
    schemes = {"low_absorb": [], "chase": [], "limit_board": [],
               **{k: [] for k in MASTER_SCHEMES}}
    pit = None
    if any(k in schemes for k in MASTER_SCHEMES):
        try:
            pit = PitFund()
        except Exception as e:  # noqa: BLE001
            if require_fund:
                raise
            print(f"[bt] PIT 财报不可用（{type(e).__name__}），价值三规则退回价格代理",
                  file=sys.stderr)
    ics = {"low_absorb": [], "chase": [], **{k: [] for k in MASTER_SCHEMES}}
    spreads = {"low_absorb": [], "chase": [], **{k: [] for k in MASTER_SCHEMES}}
    signals = {k: {} for k in schemes}

    for i, day in enumerate(days):
        if i < 21 or i + 4 >= len(days): continue
        # 六个日线方案共用每只股票当日的 21 日窗口。未来三日收益只用于下方的分数诊断。
        ret5s = []
        feats = {}
        for code, q in mkt[day].items():
            if not is_main(code): continue
            closes, amts = hist(mkt, days, code, i)
            feats[code] = (q, closes, amts)
            if len(closes) >= 6 and closes[-6]:
                ret5s.append(closes[-1] / closes[-6] - 1)
        med5 = sorted(ret5s)[len(ret5s) // 2] if ret5s else 0.0
        moms = {c: (cl[-1] / cl[-21] - 1) for c, (q, cl, am) in feats.items()
                if len(cl) >= 21 and cl[-21]}
        mom_pct = percentile_map(moms)
        ind_of = {c: str((meta.get(c) or {}).get("industry") or "") for c in feats}
        ind_mom = industry_momentum(moms, ind_of)
        _qs = [f[0] for f in feats.values()]
        _n = len(_qs) or 1
        mctx = {"limit_up": sum(1 for x in _qs if num(x.get("pct_chg")) >= 9.8),
                "up_ratio": sum(1 for x in _qs if num(x.get("pct_chg")) > 0) / _n}
        fund_snap = pit.snapshot_with_pct(day) if pit is not None else {}
        # 大佬三族共用一次打分：score_masters 只算一次，族分从 detail 里切
        mdet = {}
        if any(s.startswith("masters_") for s in schemes):
            for code, (q, cl, am) in feats.items():
                _r = score_masters(q, cl, am, mom20_pct=mom_pct.get(code),
                                   industry_mom=ind_mom.get(ind_of.get(code)),
                                   market_ctx=mctx, fund=fund_snap.get(code))
                if _r:
                    mdet[code] = _r["detail"]
        for scheme in schemes:
            cand = []
            for code, (q, closes, amts) in feats.items():
                name = str((meta.get(code) or {}).get("name") or "")
                if is_st(name): continue
                if scheme == "low_absorb": score = low_score(q, closes, amts)
                elif scheme == "chase": score = chase_score(q, closes, amts, med5)
                elif scheme.startswith("masters_"):
                    _det = mdet.get(code)
                    _fr = family_score(_det, scheme[len("masters_"):]) if _det else None
                    score = _fr["score"] if _fr else None
                else: score = limit_score(q)
                if score is not None:
                    cand.append((score, code, q))
            cand.sort(key=lambda x: -x[0])
            top = cand[:5]
            if top:
                signals[scheme][i] = [{"code": c, "theme": c, "signal_date": day,
                                       "amount_yuan": num(q.get("amount")) * 1000}
                                      for _, c, q in top]
            # forward 3d excess for IC / top-bottom spread
            if scheme in ics and len(cand) >= 10 and days[i+3] in mkt:
                d0, d3 = day, days[i+3]
                if d0 in idx and d3 in idx:
                    ex = []
                    for score, code, q in cand:
                        c0 = mkt[d0].get(code); c3 = mkt[d3].get(code)
                        if not c0 or not c3 or not c0.get("close"): continue
                        fwd = num(c3.get("close")) / num(c0.get("close")) - 1
                        ex.append((score, fwd - (idx[d3] / idx[d0] - 1)))
                    if len(ex) >= 10:
                        ss = [x[0] for x in ex]; rr = [x[1] for x in ex]
                        rho = spearmanr(ss, rr).correlation
                        if rho == rho: ics[scheme].append(float(rho))
                        ex.sort(key=lambda x: -x[0])
                        k = min(5, len(ex) // 2)
                        spreads[scheme].append(statistics.fmean(x[1] for x in ex[:k])
                                               - statistics.fmean(x[1] for x in ex[-k:]))

    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "period": [days[0], days[-1]], "market": market_name,
           "proxy_note": "limit_board 历史回测用 pct>=9.8 代理涨停，非 limit_list_d 板数",
           "schemes": {}}
    for scheme, sig in signals.items():
        if not sig:
            out["schemes"][scheme] = {"ok": False, "reason": "no signals"}
            continue
        start = min(sig)
        cfg = ShortConfig(hold_days=3, capital=1_000_000, max_positions=3, per_theme=10,
                          stop_pct=EXEC_STOP_PCT, exit_mode=EXEC_EXIT_MODE)
        res = simulate(days, mkt, sig, cfg, start=start, end=len(days))
        details[scheme] = res
        m = metrics(res["equity_curve"], res["trades"])
        m["top1_ic"] = round(statistics.fmean(ics[scheme]), 4) if scheme in ics and ics[scheme] else None
        m["top_minus_bottom_pct"] = round(statistics.fmean(spreads[scheme]) * 100, 3) if scheme in spreads and spreads[scheme] else None
        m["ic_days"] = len(ics[scheme]) if scheme in ics else 0
        out["schemes"][scheme] = {"ok": True, **m}
    out["schemes"]["news"] = {"ok": False, "reason": "本地 news 历史仅 2026-09 起，不足覆盖回测区间"}
    return out, details


if __name__ == "__main__":
    raise SystemExit(main())
