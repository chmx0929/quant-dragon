#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自上而下 v1（用户口径）：大盘 → 板块 → 个股，三类买点 + 对应卖点。

大盘：上证收盘 > MA7 才允许开仓；跌破 MA7 全部清仓。
板块：用行业（申万式 110 个）等权指数近似行业 ETF；板块需站上自身 MA7，
      且最近 20 日「上涨日成交量 > 下跌日成交量」（量能结构）。
个股：排除 ST/科创/创业/北交、成交额过小、市值过大（>800 亿）；
      近 20 日上涨日量能 > 下跌日量能；
      涨幅（自板块 1 年低点起）在本板块前 50%。
买点 B：今日收盘上穿 MA7、涨幅 > 2%、量 > 1.3×前5日均量。
买点 C：昨日收盘 < MA7、今日收盘 > MA7（回踩再站上），量 > 1.0×均量。
卖点：个股破 MA7 / 板块破 MA7 / 大盘破 MA7 / 个股或板块放量下跌。
输出：research/rebuild/topdown_v1.json
"""
from __future__ import annotations
import argparse, json, pickle, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
IND = ROOT / "research/selection_lab/industry_map.pkl"
OUT = ROOT / "research/rebuild/topdown_v8.json"
COST = 0.0026


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20220104")
    ap.add_argument("--end", default="20261127")
    ap.add_argument("--max-pos", type=int, default=3)
    ap.add_argument("--max-mv", type=float, default=800e8)
    ap.add_argument("--min-amt", type=float, default=5e7)
    ap.add_argument("--exit-mode", default="all", choices=("all", "loose"))
    ap.add_argument("--market-buf", type=float, default=0.0)
    ap.add_argument("--types", default="ABC")
    ap.add_argument("--pct-b", type=float, default=2.0)
    ap.add_argument("--vol-b", type=float, default=1.3)
    ap.add_argument("--stop-loss", type=float, default=0.0, help="单笔止损（%），0=不设")
    ap.add_argument("--market-ma28", type=int, default=0)
    ap.add_argument("--entry-ma28", type=int, default=0)
    ap.add_argument("--exit-ma56", type=int, default=0)
    ap.add_argument("--max-per-sec", type=int, default=9)
    ap.add_argument("--align-mode", type=int, default=0)
    ap.add_argument("--run-mode", default="bull", choices=("bull", "bear"))
    ap.add_argument("--concept-mode", type=int, default=0)
    ap.add_argument("--bear-mode", default="div", choices=("div", "bull", "both"))
    ap.add_argument("--market-off-bull", type=int, default=0)
    ap.add_argument("--cache", default="", help="行情缓存路径；默认用写死的 20261127 快照")
    ap.add_argument("--out", default="", help="结果 JSON 路径；默认 research/rebuild/topdown_v8.json")
    a = ap.parse_args()
    cache_path = Path(a.cache) if a.cache else CACHE
    out_path = Path(a.out) if a.out else OUT
    mkt = {str(k): v for k, v in pickle.loads(cache_path.read_bytes()).items()}
    ind = pickle.loads(IND.read_bytes())
    days = [d for d in sorted(mkt) if a.start <= d <= a.end]
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    O = np.full((n_d, n_c), np.nan); C = np.full((n_d, n_c), np.nan)
    A = np.full((n_d, n_c), np.nan); P = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            O[i, j] = float(q.get("open") or np.nan); C[i, j] = float(q.get("close") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            P[i, j] = float(q.get("pct_chg") or np.nan)
    ma7 = np.full((n_d, n_c), np.nan)
    for i in range(7, n_d):
        ma7[i] = np.nanmean(C[i-7:i], axis=0)
    ma28 = np.full((n_d, n_c), np.nan)
    for i in range(28, n_d):
        ma28[i] = np.nanmean(C[i-28:i], axis=0)
    ma56 = np.full((n_d, n_c), np.nan)
    for i in range(56, n_d):
        ma56[i] = np.nanmean(C[i-56:i], axis=0)
    # 概念层：同花顺概念指数（60 个）+ 成员表
    ths_mem = pickle.loads((ROOT / "data" / "backtest" / "cache" / "ths_narrow_739.pkl").read_bytes())
    ths_day = pickle.loads((ROOT / "data" / "ths" / "concept_daily.pkl").read_bytes())
    concept_bull = {}
    _day_i = {}
    for nm, v in ths_day.items():
        cl = np.full(n_d, np.nan)
        for k, dd in enumerate(v["dates"]):
            _day_i.setdefault(dd, None)
        # 对齐到 days
        m2 = {d: i for i, d in enumerate(v["dates"])}
        for i, d in enumerate(days):
            j = m2.get(d)
            if j is not None:
                cl[i] = v["close"][j]
        ma7c = np.full(n_d, np.nan); ma28c = np.full(n_d, np.nan); ma56c = np.full(n_d, np.nan)
        for i in range(7, n_d):
            seg = cl[i-7:i]
            if np.isfinite(seg).all(): ma7c[i] = seg.mean()
        for i in range(28, n_d):
            seg = cl[i-28:i]
            if np.isfinite(seg).all(): ma28c[i] = seg.mean()
        for i in range(56, n_d):
            seg = cl[i-56:i]
            if np.isfinite(seg).all(): ma56c[i] = seg.mean()
        concept_bull[nm] = np.isfinite(ma7c) & np.isfinite(ma28c) & np.isfinite(ma56c) & (ma7c > ma28c) & (ma28c > ma56c)
    code_concepts = {}
    for nm, cs in ths_mem.items():
        if nm not in concept_bull:
            continue
        for c in cs:
            code_concepts.setdefault(c, []).append(nm)
    # 板块：优先用细分行业 ETF（成交额最大的那只），无 ETF 的行业退回等权
    etf = pickle.loads((ROOT / "data" / "etf" / "industry_etf.pkl").read_bytes())
    sectors = defaultdict(list)
    for c in codes:
        s = ind.get(c)
        if s:
            sectors[s].append(c)
    day_i = {d: i for i, d in enumerate(days)}
    sec_ret = {}; sec_above = {}; sec_updown = {}
    sec_amt = {}; sec_bull = {}; sec_bear = {}; sec_trend = {}
    for s, cs in sectors.items():
        if len(cs) < 5:
            continue
        e = etf.get(s)
        if e:
            cl = np.full(n_d, np.nan); r = np.full(n_d, np.nan); am = np.full(n_d, np.nan)
            for k, d in enumerate(e["dates"]):
                i = day_i.get(d)
                if i is None:
                    continue
                cl[i] = e["close"][k]; r[i] = e["pct"][k]/100.0; am[i] = e["amount"][k]
        else:
            js = [ci[c] for c in cs]
            r = np.nanmean(P[:, js], axis=1)
            cl = np.cumprod(1 + np.nan_to_num(r))
            am = np.nansum(A[:, js], axis=1)
        sec_ret[s] = r
        sec_amt[s] = am
        ma = np.full(n_d, np.nan)
        for i in range(7, n_d):
            seg = cl[i-7:i]
            if np.isfinite(seg).all():
                ma[i] = seg.mean()
        ma28e = np.full(n_d, np.nan); ma56e = np.full(n_d, np.nan)
        for i in range(28, n_d):
            seg = cl[i-28:i]
            if np.isfinite(seg).all():
                ma28e[i] = seg.mean()
        for i in range(56, n_d):
            seg = cl[i-56:i]
            if np.isfinite(seg).all():
                ma56e[i] = seg.mean()
        sec_bull[s] = np.isfinite(ma) & np.isfinite(ma28e) & np.isfinite(ma56e) & (ma > ma28e) & (ma28e > ma56e)
        sec_bear[s] = np.isfinite(ma) & np.isfinite(ma28e) & np.isfinite(ma56e) & (ma < ma28e) & (ma28e < ma56e)
        sec_trend[s] = (ma/ma56e - 1)
        sec_above[s] = np.isfinite(cl) & np.isfinite(ma) & (cl > ma)
        up = np.where(r > 0, am, 0); dn = np.where(r < 0, am, 0)
        ratio = np.full(n_d, np.nan)
        for i in range(20, n_d):
            du = np.nansum(up[i-20:i]); dd = np.nansum(dn[i-20:i])
            ratio[i] = du/dd if dd > 0 else np.nan
        sec_updown[s] = ratio
    # 个股量能结构
    up = np.zeros((n_d, n_c)); dn = np.zeros((n_d, n_c))
    up = np.where(P > 0, A, 0); dn = np.where(P < 0, A, 0)
    up20 = np.full((n_d, n_c), np.nan); dn20 = np.full((n_d, n_c), np.nan)
    for i in range(20, n_d):
        up20[i] = up[i-20:i].sum(axis=0); dn20[i] = dn[i-20:i].sum(axis=0)
    vma5 = np.full((n_d, n_c), np.nan)
    for i in range(5, n_d):
        vma5[i] = np.nanmean(A[i-5:i], axis=0)
    # 上证
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idf = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    imap = {str(r["trade_date"]): r for _, r in idf.iterrows()}
    icl = np.array([float(imap[d]["close"]) if d in imap else np.nan for d in days])
    ima7 = np.full(n_d, np.nan)
    for i in range(7, n_d):
        ima7[i] = np.nanmean(icl[i-7:i])
    ima28 = np.full(n_d, np.nan)
    for i in range(28, n_d):
        ima28[i] = np.nanmean(icl[i-28:i])
    ima56 = np.full(n_d, np.nan)
    for i in range(56, n_d):
        ima56[i] = np.nanmean(icl[i-56:i])
    mkt_bull = np.isfinite(ima7) & np.isfinite(ima28) & np.isfinite(ima56) & (ima7 > ima28) & (ima28 > ima56)
    mkt_bear = np.isfinite(ima7) & np.isfinite(ima28) & np.isfinite(ima56) & (ima7 < ima28) & (ima28 < ima56)

    # 板块近一年低点日期（滚动）
    sec_low_i = {}
    for s in sec_ret:
        am = sec_amt[s]
        r = np.nan_to_num(sec_ret[s])
        idxv = np.cumprod(1 + r)
        low_i = np.zeros(n_d, dtype=int)
        for i in range(n_d):
            lo = max(0, i-250)
            low_i[i] = lo + int(np.argmin(idxv[lo:i+1]))
        sec_low_i[s] = low_i

    # 板块连续走弱计数
    sec_weak = {k: np.zeros(n_d, dtype=int) for k in sec_above}
    for k in sec_above:
        for i in range(1, n_d):
            sec_weak[k][i] = (sec_weak[k][i-1] + 1) if (not sec_above[k][i]) else 0
    # 板块放量下跌
    sec_dump = {}
    for k in sec_ret:
        amt = sec_amt[k]
        vma = np.full(n_d, np.nan)
        for i in range(5, n_d):
            seg = amt[i-5:i]
            if np.isfinite(seg).all():
                vma[i] = seg.mean()
        sec_dump[k] = (sec_ret[k] < 0) & np.isfinite(vma) & (amt > 1.3*vma)
    pos = []
    trades = []
    eq = 1.0
    yearly = defaultdict(lambda: {"n": 0, "pnl": 0.0})
    for i in range(30, n_d - 2):
        d = days[i]
        market_ok = np.isfinite(ima7[i]) and icl[i] > ima7[i]
        if a.market_ma28:
            market_ok = market_ok and np.isfinite(ima28[i]) and icl[i] > ima28[i]*(1 + a.market_buf)
        # 卖：大盘破 MA7 全清
        if not market_ok and pos:
            for p in pos:
                j = ci[p["code"]]
                px = C[i, j] if np.isfinite(C[i, j]) else p["entry"]
                ret = px/p["entry"] - 1 - COST
                w = 0.5 if p.get("type") == "A" else 1.0
                trades.append({"code": p["code"], "entry": p["date"], "exit": d, "ret": ret,
                               "entry_px": p["entry"], "sector": p.get("sector"),
                               "why": "大盘破MA7", "type": p.get("type")})
                eq *= (1 + ret*w/a.max_pos)
                yearly[d[:4]]["pnl"] += ret*w/a.max_pos; yearly[d[:4]]["n"] += 1
            pos = []
            continue
        if not market_ok and not a.market_off_bull:
            continue
        # 卖：个股/板块
        keep = []
        for p in pos:
            j = ci[p["code"]]
            s = p["sector"]
            bad_stock = (np.isfinite(C[i, j]) and np.isfinite(ma7[i, j]) and C[i, j] < ma7[i, j]) or \
                        (np.isfinite(P[i, j]) and P[i, j] < 0 and np.isfinite(vma5[i, j]) and A[i, j] > 1.3*vma5[i, j])
            if a.stop_loss > 0 and np.isfinite(C[i, j]) and C[i, j] < p["entry"]*(1 - a.stop_loss/100):
                bad_stock = True
            if a.exit_ma56 and np.isfinite(ma56[i, j]) and np.isfinite(C[i, j]) and C[i, j] < ma56[i, j]:
                bad_stock = True
            if a.exit_mode == "loose":
                bad_sec = (s in sec_ret and np.isfinite(sec_ret[s][i]) and sec_ret[s][i] < -2.0)
            else:
                bad_sec = ((s in sec_weak and sec_weak[s][i] >= 2)
                           or (s in sec_dump and bool(sec_dump[s][i]))
                           or (s in sec_ret and np.isfinite(sec_ret[s][i]) and sec_ret[s][i] < -2.5))
            if bad_stock or bad_sec:
                px = C[i, j] if np.isfinite(C[i, j]) else p["entry"]
                ret = px/p["entry"] - 1 - COST
                w = 0.5 if p.get("type") == "A" else 1.0
                trades.append({"code": p["code"], "entry": p["date"], "exit": d, "ret": ret,
                               "entry_px": p["entry"], "sector": p.get("sector"),
                               "why": "板块卖点" if bad_sec else "个股卖点", "type": p.get("type")})
                eq *= (1 + ret*w/a.max_pos)
                yearly[d[:4]]["pnl"] += ret*w/a.max_pos; yearly[d[:4]]["n"] += 1
            else:
                keep.append(p)
        pos = keep
        if len(pos) >= a.max_pos:
            continue
        _sec_count = defaultdict(int)
        for _p in pos:
            _sec_count[_p["sector"]] += 1
        # 买：找候选
        best = None
        for s, cs in sectors.items():
            if _sec_count[s] >= a.max_per_sec:
                continue
            if len(cs) < 5 or s not in sec_above:
                continue
            if not sec_above[s][i]:
                continue
            if not market_ok:
                # 大盘破 MA7 时只允许做「多头排列」的板块
                if not (s in sec_bull and bool(sec_bull[s][i])):
                    continue
            if s in sec_updown and np.isfinite(sec_updown[s][i]) and sec_updown[s][i] < 1.0:
                continue
            if a.align_mode:
                if a.run_mode == "bull" and mkt_bull[i]:
                    if not (s in sec_bull and bool(sec_bull[s][i])):
                        continue
                elif a.run_mode == "bear" and mkt_bear[i]:
                    _is_bull = s in sec_bull and bool(sec_bull[s][i])
                    if a.bear_mode == "div":
                        if s not in DIVETFS:
                            continue
                    elif a.bear_mode == "bull":
                        if not _is_bull:
                            continue
                    else:
                        if not (_is_bull or s in DIVETFS):
                            continue
            lo = sec_low_i[s][i]
            for c in cs:
                j = ci[c]
                if not np.isfinite(C[i, j]) or not np.isfinite(ma7[i, j]):
                    continue
                if c.startswith("688") or c.startswith("300") or c.startswith("8") or c.startswith("4"):
                    continue
                if A[i, j] < a.min_amt:
                    continue
                # 三类买点
                btype = None
                if np.isfinite(C[i, j]) and np.isfinite(ma7[i, j]) and np.isfinite(vma5[i, j]):
                    above = C[i, j] > ma7[i, j]
                    cross = above and i > 0 and np.isfinite(ma7[i-1, j]) and C[i-1, j] <= ma7[i-1, j]
                    if cross and P[i, j] > a.pct_b and A[i, j] > a.vol_b*vma5[i, j]:
                        btype = "B"
                    elif cross and A[i, j] > 1.0*vma5[i, j]:
                        btype = "C"
                    elif (C[i, j] <= ma7[i, j] and C[i, j] > ma7[i, j]*0.97
                          and A[i, j] < 0.8*vma5[i, j]):
                        btype = "A"
                if btype is None or btype not in a.types:
                    continue
                if a.entry_ma28 and not (np.isfinite(ma28[i, j]) and C[i, j] > ma28[i, j]):
                    continue
                if a.concept_mode and mkt_bull[i]:
                    cls = code_concepts.get(c, [])
                    if not any(concept_bull[nm][i] for nm in cls):
                        continue
                if np.isfinite(up20[i, j]) and np.isfinite(dn20[i, j]) and up20[i, j] < dn20[i, j]:
                    continue
                gain_since_low = C[i, j]/C[lo, j] - 1 if np.isfinite(C[lo, j]) and C[lo, j] > 0 else -9
                if gain_since_low < 0:
                    continue
                score = gain_since_low
                if best is None or score > best[0]:
                    best = (score, c, s, btype)
        if best:
            _, c, s, btype = best
            nxt = days[i+1]
            j = ci[c]
            px = O[i+1, j] if np.isfinite(O[i+1, j]) else C[i, j]
            if px > 0 and not (O[i+1, j] >= C[i, j]*1.095):
                pos.append({"code": c, "sector": s, "entry": px, "date": nxt, "type": btype})
    # 收尾平仓
    for p in pos:
        j = ci[p["code"]]
        px = C[-1, j] if np.isfinite(C[-1, j]) else p["entry"]
        ret = px/p["entry"] - 1 - COST
        w = 0.5 if p.get("type") == "A" else 1.0
        trades.append({"code": p["code"], "entry": p["date"], "exit": days[-1], "ret": ret,
                       "entry_px": p["entry"], "sector": p.get("sector"),
                       "why": "期末", "type": p.get("type")})
        eq *= (1 + ret*w/a.max_pos)
        yearly[days[-1][:4]]["pnl"] += ret/a.max_pos; yearly[days[-1][:4]]["n"] += 1
    rets = np.array([t["ret"] for t in trades])
    if len(rets) == 0:
        print("no trades"); return 2
    # 回撤
    curve = [1.0]
    for t in trades:
        curve.append(curve[-1]*(1 + t["ret"]/a.max_pos))
    curve = np.array(curve); peak = np.maximum.accumulate(curve)
    mdd = float(((peak-curve)/peak).max())
    bh = float(icl[-1]/icl[30] - 1)
    res = {"n": len(trades), "win": round(float((rets > 0).mean())*100, 1),
           "mean": round(float(rets.mean())*100, 3),
           "cum": round((eq-1)*100, 2), "mdd": round(mdd*100, 2),
           "buy_hold": round(bh*100, 2),
           "by_year": {y: {"n": v["n"], "pnl_pct": round(v["pnl"]*100, 2)} for y, v in sorted(yearly.items())},
           "exits": {k: sum(1 for t in trades if t["why"] == k) for k in set(t["why"] for t in trades)},
           "trades": [{"d": t["entry"], "x": t["exit"], "c": t["code"], "ret": round(t["ret"]*100,3),
                       "t": t.get("type"), "why": t.get("why"), "sector": t.get("sector"),
                       "entry_px": round(float(t.get("entry_px") or 0), 3)} for t in trades],
           "last_date": days[-1],
           "by_type": {tp: {"n": sum(1 for t in trades if t.get("type") == tp),
                            "win": round(float(np.mean([t["ret"] > 0 for t in trades if t.get("type") == tp]))*100, 1) if any(t.get("type") == tp for t in trades) else None,
                            "mean": round(float(np.mean([t["ret"] for t in trades if t.get("type") == tp]))*100, 3) if any(t.get("type") == tp for t in trades) else None}
                       for tp in ("A", "B", "C")}}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print(f"\n[backtest] → {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
