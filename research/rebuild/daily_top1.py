#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""组合打分 + 每日 Top1（用户约束：1 只/天、≤3 仓、持 <=4 天、含成本）。

打分 = 各因子截面 rank 的等权平均（方向取 IC 符号）。
因子：-ret20、-ret5、-换手、-波动、-ln成交额、-winner_rate、-margin_chg5、-lg
用法：python research/rebuild/daily_top1.py --hold 3 --start 20240101
输出：research/rebuild/daily_top1.json
"""
from __future__ import annotations
import argparse, json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/daily_top1.json"
COST = 0.0026
SLOTS = 3


def load(pre):
    """合并同一数据集的多个分片（按结束日排序，后面的覆盖前面的）。"""
    files = []
    for p in (ROOT / "data" / "alt").glob(pre + "_*.pkl"):
        m = re.fullmatch(pre + r"_(\d{8})-(\d{8})\.pkl", p.name)
        if m:
            files.append((m.group(2), p))
    out = {}
    for _, p in sorted(files):
        try:
            out.update(pickle.loads(p.read_bytes()))
        except Exception:  # noqa: BLE001
            continue
    return out


def rank01(x):
    n = int(np.isfinite(x).sum())
    out = np.full_like(x, np.nan, dtype=float)
    if n < 100:
        return out
    order = np.argsort(np.where(np.isfinite(x), x, np.inf))
    out[order[:n]] = np.arange(n) / max(n - 1, 1)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default="20261127")
    ap.add_argument("--hold", type=int, default=3)
    ap.add_argument("--min-amt", type=float, default=5e7)
    ap.add_argument("--regime", default="none", choices=("none", "idx_ma20", "idx_below_ma20", "breadth", "csi2000_ma20", "csi2000_ma60"))
    ap.add_argument("--regime-thr", type=float, default=0.5)
    ap.add_argument("--entry", default="open", choices=("open", "close"))
    ap.add_argument("--exit", default="open", choices=("open", "close"))
    ap.add_argument("--size", default="amt", choices=("amt", "mv"))
    ap.add_argument("--style-filter", type=int, default=0)
    ap.add_argument("--index-timing", type=int, default=0)
    a = ap.parse_args()
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = [d for d in sorted(mkt) if a.start <= d <= a.end]
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    O = np.full((n_d, n_c), np.nan); C = np.full((n_d, n_c), np.nan)
    A = np.full((n_d, n_c), np.nan); T = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            O[i, j] = float(q.get("open") or np.nan); C[i, j] = float(q.get("close") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            T[i, j] = float(q.get("turnover_rate") or np.nan)
    ret1 = np.full_like(C, np.nan); ret1[1:] = C[1:]/C[:-1] - 1
    vol20 = np.full_like(C, np.nan)
    for i in range(20, n_d):
        vol20[i] = np.nanstd(ret1[i-20:i], axis=0)
    ret5 = np.full_like(C, np.nan); ret20 = np.full_like(C, np.nan)
    ret5[5:] = C[5:]/C[:-5] - 1; ret20[20:] = C[20:]/C[:-20] - 1
    cyq = load("cyq"); flow = load("flow"); margin = load("margin")
    hn = load("holdernumber")
    IND = pickle.loads((ROOT / "research" / "selection_lab" / "industry_map.pkl").read_bytes())
    DIVS = {"银行", "保险", "煤炭开采", "火力发电", "水力发电", "新型电力", "石油开采",
            "石油加工", "全国地产", "区域地产", "房产服务", "建筑工程", "水运", "白酒"}
    TECHS = {"半导体", "元器件", "通信设备", "软件服务", "互联网", "IT设备", "电气设备",
             "电信运营", "影视音像", "专用机械"}
    # 每日 10:00 风格差（红利 − 科技，单位 %）
    spread = {}
    try:
        aggp = ROOT / "data" / "mins" / "agg5_20240102_20261127.pkl"
        if aggp.exists():
            agg = pickle.loads(aggp.read_bytes())
            for d, rec in agg.items():
                if d == "_done":
                    continue
                dv, tc = [], []
                for c, v in rec.items():
                    sct = IND.get(c)
                    if not sct or v["o"] <= 0:
                        continue
                    r = v["c10"]/v["o"] - 1
                    if sct in DIVS:
                        dv.append(r)
                    elif sct in TECHS:
                        tc.append(r)
                if len(dv) >= 5 and len(tc) >= 20:
                    spread[d] = (float(np.mean(dv)) - float(np.mean(tc))) * 100
    except Exception:  # noqa: BLE001
        spread = {}
    MV = np.full((n_d, n_c), np.nan)
    if a.size == "mv":
        best_b = None
        for p in (ROOT / "data" / "alt").glob("basic_*.pkl"):
            m = re.fullmatch(r"basic_(\d{8})-(\d{8})\.pkl", p.name)
            if m and (best_b is None or m.group(2) > best_b[0]):
                best_b = (m.group(2), p)
        basic = pickle.loads(best_b[1].read_bytes())
        lastmv = np.full(n_c, np.nan)
        for i, d in enumerate(days):
            for c, v in (basic.get(d) or {}).items():
                j = ci.get(c)
                if j is not None:
                    try: lastmv[j] = float(v.get("total_mv") or 0) * 1e4
                    except (TypeError, ValueError): pass
            MV[i] = lastmv
    # 股东户数变化（筹码集中）：按披露日 as-of 前向填充
    hchg = {}
    _hist = {}
    for d in sorted(hn):
        for c, v in hn[d].items():
            _hist.setdefault(c, []).append((d, float(v.get("holder_num") or 0)))
    for c, seq in _hist.items():
        seq.sort()
        for k in range(1, len(seq)):
            d, cur = seq[k]; prev = seq[k-1][1]
            if prev > 0 and cur > 0:
                hchg.setdefault(d, {})[c] = cur/prev - 1
    holder = np.full((n_d, n_c), np.nan)
    last = np.full(n_c, np.nan)
    for i, d in enumerate(days):
        for c, v in (hchg.get(d) or {}).items():
            j = ci.get(c)
            if j is not None:
                last[j] = float(v)
        holder[i] = last
    mdays = sorted(margin)
    mchg = {}
    for i, d in enumerate(mdays):
        if i < 5:
            continue
        prev = margin[mdays[i-5]]; cur = margin[d]
        row = {}
        for c, v in cur.items():
            p0 = (prev.get(c) or {}).get("rzye")
            if p0 and v.get("rzye"):
                row[c] = float(v["rzye"])/float(p0) - 1
        mchg[d] = row

    def panel(table, key):
        M = np.full((n_d, n_c), np.nan)
        for i, d in enumerate(days):
            for c, v in (table.get(d) or {}).items():
                j = ci.get(c)
                if j is None:
                    continue
                try:
                    M[i, j] = float(v.get(key)) if isinstance(v, dict) else float(v)
                except (TypeError, ValueError):
                    continue
        return M

    winner = panel(cyq, "winner_rate")
    mch = panel(mchg, "x") if False else np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, v in (mchg.get(d) or {}).items():
            j = ci.get(c)
            if j is not None:
                mch[i, j] = float(v)
    lg = panel(flow, "lg")

    # 市场状态
    regime_ok = np.ones(n_d, dtype=bool)
    if a.regime.startswith("csi2000"):
        import scripts.backtest_plan_portfolio as B0
        pro0 = B0.TX._pro()
        small = pro0.index_daily(ts_code="932000.CSI", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
        smap = {str(r["trade_date"]): float(r["close"]) for _, r in small.iterrows()}
        sclose = np.array([smap.get(d, np.nan) for d in days])
        win = 20 if a.regime.endswith("ma20") else 60
        ma = np.full(n_d, np.nan)
        for k in range(win, n_d):
            seg = sclose[k-win:k]
            if np.isfinite(seg).sum() == win:
                ma[k] = seg.mean()
        regime_ok = np.isfinite(ma) & (sclose > ma)
    elif a.regime != "none":
        import scripts.backtest_plan_portfolio as B0
        pro0 = B0.TX._pro()
        idx0 = pro0.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
        iclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx0.iterrows()}
        closes = np.array([iclose.get(d, np.nan) for d in days])
        if a.regime in ("idx_ma20", "idx_below_ma20"):
            ma20 = np.full(n_d, np.nan)
            for k in range(20, n_d):
                seg = closes[k-20:k]
                if np.isfinite(seg).sum() == 20:
                    ma20[k] = seg.mean()
            regime_ok = np.isfinite(ma20) & ((closes > ma20) if a.regime == "idx_ma20" else (closes < ma20))
        else:
            pct = np.full((n_d, n_c), np.nan)
            for k in range(1, n_d):
                pct[k] = C[k]/C[k-1] - 1
            for k in range(1, n_d):
                v = pct[k][np.isfinite(pct[k])]
                regime_ok[k] = (np.mean(v > 0) >= a.regime_thr) if len(v) else False
    # 上证择时状态（entry: pct>2.3 且 >MA7；exit: 破MA7 或 跌超2.3% 或 破MA28 或 放量下跌）
    idx_long = np.ones(n_d, dtype=bool)
    if a.index_timing:
        try:
            import scripts.backtest_plan_portfolio as B2
            pro2 = B2.TX._pro()
            idf = pro2.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
            mp_ = {str(r["trade_date"]): r for _, r in idf.iterrows()}
            cl = np.array([float(mp_[d]["close"]) if d in mp_ else np.nan for d in days])
            pc = np.array([float(mp_[d]["pct_chg"]) if d in mp_ else np.nan for d in days])
            vl = np.array([float(mp_[d]["vol"]) if d in mp_ else np.nan for d in days])
            ma7 = np.full(n_d, np.nan); ma28 = np.full(n_d, np.nan); vma5 = np.full(n_d, np.nan)
            for k in range(7, n_d):
                if np.isfinite(cl[k-7:k]).all():
                    ma7[k] = cl[k-7:k].mean()
            for k in range(28, n_d):
                if np.isfinite(cl[k-28:k]).all():
                    ma28[k] = cl[k-28:k].mean()
            for k in range(5, n_d):
                if np.isfinite(vl[k-5:k]).all():
                    vma5[k] = vl[k-5:k].mean()
            state = False
            for k in range(30, n_d):
                import os as _os
                _ent = float(_os.environ.get("IDX_ENTRY", "2.3"))
                _exitset = _os.environ.get("IDX_EXIT", "all")
                if not state:
                    if np.isfinite(pc[k]) and pc[k] > _ent and np.isfinite(ma7[k]) and cl[k] > ma7[k]:
                        state = True
                else:
                    if _exitset == "ma7":
                        _ex = np.isfinite(ma7[k]) and cl[k] < ma7[k]
                    elif _exitset == "ma28":
                        _ex = ((np.isfinite(pc[k]) and pc[k] < -_ent) or (np.isfinite(ma28[k]) and cl[k] < ma28[k]))
                    else:
                        _ex = ((np.isfinite(pc[k]) and pc[k] < -_ent) or (np.isfinite(ma7[k]) and cl[k] < ma7[k])
                               or (np.isfinite(ma28[k]) and cl[k] < ma28[k])
                               or (np.isfinite(pc[k]) and pc[k] < 0 and np.isfinite(vma5[k]) and vl[k] > 1.2*vma5[k]))
                    if _ex:
                        state = False
                idx_long[k] = state
        except Exception:  # noqa: BLE001
            idx_long = np.ones(n_d, dtype=bool)
    eq = 1.0; trades = []; active = []
    for i in range(25, n_d - a.hold - 1):
        active = [t for t in active if t["exit_i"] > i]
        if len(active) >= SLOTS or not regime_ok[i] or not idx_long[i]:
            continue
        ok = np.isfinite(C[i]) & np.isfinite(ret20[i]) & np.isfinite(T[i]) & np.isfinite(vol20[i]) & np.isfinite(A[i])
        ok &= (A[i] > a.min_amt) & (C[i] > 2)
        ok &= np.isfinite(O[i+1]) & (O[i+1] < C[i] * 1.095)
        if ok.sum() < 200:
            continue
        import os
        _fac = (os.environ.get("FACTORS") or "rev20,rev5,turn,vol,small,winner,margin,lg").split(",")
        parts = []
        for _f in _fac:
            if _f == "rev20":
                parts.append(1 - rank01(np.where(ok, ret20[i], np.nan)))
            elif _f == "rev5":
                parts.append(1 - rank01(np.where(ok, ret5[i], np.nan)))
            elif _f == "turn":
                parts.append(1 - rank01(np.where(ok, T[i], np.nan)))
            elif _f == "vol":
                parts.append(1 - rank01(np.where(ok, vol20[i], np.nan)))
            elif _f == "small":
                if a.size == "mv":
                    parts.append(1 - rank01(np.where(ok, MV[i], np.nan)))
                else:
                    parts.append(1 - rank01(np.where(ok, np.log1p(A[i]/1e8), np.nan)))
            elif _f == "winner":
                parts.append(1 - rank01(np.where(ok, winner[i], np.nan)))
            elif _f == "margin":
                parts.append(1 - rank01(np.where(ok, mch[i], np.nan)))
            elif _f == "lg":
                parts.append(1 - rank01(np.where(ok, lg[i], np.nan)))
            elif _f == "holder":
                parts.append(1 - rank01(np.where(ok, holder[i], np.nan)))
        score = np.nanmean(np.vstack(parts), axis=0)
        score = np.where(ok, score, np.nan)
        order = np.argsort(-np.nan_to_num(score, nan=-1))
        j = None
        for cand in order[:10]:
            sct = IND.get(codes[int(cand)])
            sp = spread.get(days[i])
            if a.style_filter and sp is not None and sct:
                if sct in TECHS and sp > 0.4:
                    continue
                if sct in DIVS and sp < -0.4:
                    continue
            j = int(cand)
            break
        if j is None or not ok[j]:
            continue
        e = (O if a.entry == "open" else C)[i+1, j]
        x = (O if a.exit == "open" else C)[i+1+a.hold, j]
        if not (np.isfinite(e) and np.isfinite(x)) or e <= 0:
            continue
        r = x/e - 1 - COST
        eq *= (1 + r/SLOTS)
        trades.append({"date": days[i], "code": codes[j], "net": r})
        active.append({"code": codes[j], "exit_i": i + 1 + a.hold})
    if not trades:
        print("no trades"); return 2
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    bh = float(idx.iloc[-1]["close"])/float(idx.iloc[0]["open"]) - 1
    by = {}
    for t in trades:
        by.setdefault(t["date"][:4], []).append(t)
    yearly = {}
    for y, ts in sorted(by.items()):
        e = 1.0
        for t in ts:
            e *= (1 + t["net"]/SLOTS)
        yearly[y] = {"n": len(ts), "cum": round((e-1)*100, 2)}
    res = {"start": a.start, "end": a.end, "hold": a.hold, "min_amt": a.min_amt,
           "regime": a.regime, "n": len(trades),
           "cum_pct": round((eq-1)*100, 2), "sse_bh_pct": round(bh*100, 2),
           "excess_pp": round((eq-1-bh)*100, 2), "by_year": yearly,
           "trades": [{"d": t["date"], "c": t["code"], "net": round(t["net"]*100, 3)} for t in trades]}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
