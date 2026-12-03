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
OUT = ROOT / "research/rebuild/topdown_v10.json"
COST = 0.0026


def main() -> int:
    from config import v7 as V7  # 参数单一事实源：默认值与线上完全一致

    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=V7.HISTORY_START)
    ap.add_argument("--end", default="20261127")
    ap.add_argument("--max-pos", type=int, default=V7.MAX_POS)
    ap.add_argument("--max-mv", type=float, default=V7.MAX_MV)
    ap.add_argument("--min-amt", type=float, default=V7.MIN_AMT)
    ap.add_argument("--exit-mode", default="all", choices=("all", "loose"))
    ap.add_argument("--market-buf", type=float, default=0.0)
    ap.add_argument("--types", default=V7.TYPES)
    ap.add_argument("--pct-b", type=float, default=V7.PCT_B)
    ap.add_argument("--pct-max", type=float, default=V7.PCT_MAX, help="放量突破的涨幅上限")
    ap.add_argument("--vol-b", type=float, default=V7.VOL_B)
    ap.add_argument("--stop-loss", type=float, default=V7.BACKTEST_STOP_LOSS,
                    help="单笔止损（%），0=不设")
    ap.add_argument("--market-ma28", type=int, default=0)
    ap.add_argument("--entry-ma28", type=int, default=V7.ENTRY_MA28)
    ap.add_argument("--exit-ma56", type=int, default=0)
    ap.add_argument("--max-per-sec", type=int, default=V7.MAX_PER_SEC)
    ap.add_argument("--align-mode", type=int, default=V7.ALIGN_MODE)
    ap.add_argument("--run-mode", default="bull", choices=("bull", "bear"))
    ap.add_argument("--concept-mode", type=int, default=V7.CONCEPT_MODE)
    ap.add_argument("--bear-mode", default="div", choices=("div", "bull", "both"))
    ap.add_argument("--market-off-bull", type=int, default=0)
    ap.add_argument("--mv-min", type=float, default=0.0, help="最小总市值（亿）")
    ap.add_argument("--mv-max", type=float, default=0.0, help="最大总市值（亿），0=不限")
    ap.add_argument("--concept-pool", default="ge50", choices=("all", "ge50", "turn50", "bull30", "top60"))
    ap.add_argument("--rank", default=V7.RANK, choices=("gain", "conc", "sector", "resonance", "volume", "share", "etfscore", "rel"))
    ap.add_argument("--top-sector", type=int, default=V7.TOP_SECTOR, help="只做最强的 N 个行业（0=不限）")
    ap.add_argument("--sector-rank", default=V7.SECTOR_RANK, choices=("trend", "ret1", "ret5"))
    ap.add_argument("--min-sec-ret5", type=float, default=V7.MIN_SEC_RET5, help="行业近5日涨幅下限（%）")
    ap.add_argument("--min-resonance", type=int, default=0, help="要求所属概念中至少 N 个 5 日上涨（0=不设）")
    ap.add_argument("--min-share-chg", type=float, default=-99.0, help="行业ETF份额5日变化率下限（%%），-99=不设")
    ap.add_argument("--etf-score", type=int, default=0, help="1=启用 ETF 综合评分（趋势+资金流+量能−乖离惩罚）")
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
    # 总市值面板（按交易日，单位：亿元）
    MV = {}
    try:
        for p in sorted((ROOT / "data" / "alt").glob("basic_*.pkl")):
            d = pickle.loads(p.read_bytes())
            for dd, rec in d.items():
                MV.setdefault(str(dd), {})
                for c, v in rec.items():
                    try:
                        MV[str(dd)][c] = float(v.get("total_mv") or 0) / 1e4   # 万元 → 亿元
                    except (TypeError, ValueError):
                        continue
    except Exception as _e:  # noqa: BLE001
        print(f"[市值] 面板不可用（{type(_e).__name__}）", file=sys.stderr)
    # 概念层：同花顺概念指数（60 个）+ 成员表
    ths_mem = pickle.loads((ROOT / "data" / "backtest" / "cache" / "ths_narrow_739.pkl").read_bytes())
    ths_day = pickle.loads((ROOT / "data" / "ths" / "concept_daily.pkl").read_bytes())
    concept_bull = {}
    concept_ret5 = {}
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
        # 概念 5 日涨幅（用于「共振」：所属多个概念同时上涨）
        _c5 = np.full(n_d, np.nan)
        for i in range(5, n_d):
            if np.isfinite(cl[i]) and np.isfinite(cl[i-5]) and cl[i-5] > 0:
                _c5[i] = cl[i] / cl[i-5] - 1.0
        concept_ret5[nm] = _c5
    # ★ 概念池筛选（作用于 concept_bull 与 code_concepts）
    _pool = a.concept_pool
    _keep = set(concept_bull)
    if _pool == "ge50":
        _keep = {nm for nm in concept_bull if len(ths_mem.get(nm, ())) >= 50}
    elif _pool == "turn50":
        _amt = []
        for nm in concept_bull:
            am = (ths_day.get(nm) or {}).get("amount") or []
            _amt.append((float(np.mean(am[-20:])) if len(am) >= 20 else 0.0, nm))
        _amt.sort(reverse=True)
        _keep = {nm for _, nm in _amt[:50]}
    elif _pool == "bull30":
        _ratio = []
        for nm in concept_bull:
            arr = np.array((ths_day.get(nm) or {}).get("close") or [], dtype=float)
            if len(arr) < 60:
                continue
            bull = 0; tot = 0
            for k in range(56, len(arr)):
                m7 = arr[k-7:k].mean(); m28 = arr[k-28:k].mean(); m56 = arr[k-56:k].mean()
                tot += 1
                if m7 > m28 > m56:
                    bull += 1
            _ratio.append((bull/max(tot, 1), nm))
        _ratio.sort(reverse=True)
        _keep = {nm for _, nm in _ratio[:30]}
    elif _pool == "top60":
        _keep = {nm for _, nm in sorted(((len(ths_mem.get(nm, ())), nm) for nm in concept_bull), reverse=True)[:60]}
    concept_bull = {nm: v for nm, v in concept_bull.items() if nm in _keep}
    # ★ 主题 ETF 层（精选 20 个主题，用 ETF 行情代替概念指数）
    import os as _os
    if _os.environ.get("THEME_LAYER", "") == "1":
        _td = pickle.loads((ROOT / "data" / "etf" / "theme_data.pkl").read_bytes())
        _day_idx = {d: i for i, d in enumerate(days)}
        concept_bull = {}
        code_concepts = {}
        for _th, _v in _td.items():
            _cl = np.full(n_d, np.nan)
            _m = {d: k for k, d in enumerate(_v["dates"])}
            for _i, _d in enumerate(days):
                _k = _m.get(_d)
                if _k is not None:
                    _cl[_i] = _v["close"][_k]
            _ma7 = np.full(n_d, np.nan); _ma28 = np.full(n_d, np.nan); _ma56 = np.full(n_d, np.nan)
            for _i in range(7, n_d):
                _seg = _cl[_i-7:_i]
                if np.isfinite(_seg).all(): _ma7[_i] = _seg.mean()
            for _i in range(28, n_d):
                _seg = _cl[_i-28:_i]
                if np.isfinite(_seg).all(): _ma28[_i] = _seg.mean()
            for _i in range(56, n_d):
                _seg = _cl[_i-56:_i]
                if np.isfinite(_seg).all(): _ma56[_i] = _seg.mean()
            concept_bull[_th] = (np.isfinite(_ma7) & np.isfinite(_ma28) & np.isfinite(_ma56)
                                 & (_ma7 > _ma28) & (_ma28 > _ma56))
            for _c in _v["members"]:
                code_concepts.setdefault(_c, []).append(_th)
        print(f"[theme] 已启用主题ETF层：{len(concept_bull)} 个主题，覆盖 {len(code_concepts)} 只票", file=sys.stderr)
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
    sec_vol_ratio = {}; sec_share_chg5 = {}
    sec_close = {}; sec_ma7 = {}
    etf_share = {}
    _shp = ROOT / "data" / "etf" / "industry_etf_share.pkl"
    if _shp.exists():
        try:
            etf_share = pickle.loads(_shp.read_bytes())
        except Exception as _e:  # noqa: BLE001
            print(f"[份额] 读取失败（{type(_e).__name__}），资金流指标不可用", file=sys.stderr)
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
        sec_close[s] = cl; sec_ma7[s] = ma
        up = np.where(r > 0, am, 0); dn = np.where(r < 0, am, 0)
        ratio = np.full(n_d, np.nan)
        for i in range(20, n_d):
            du = np.nansum(up[i-20:i]); dd = np.nansum(dn[i-20:i])
            ratio[i] = du/dd if dd > 0 else np.nan
        sec_updown[s] = ratio
        # 量能放大：当日成交额 / 前 20 日均额
        _vr = np.full(n_d, np.nan)
        for i in range(20, n_d):
            seg = am[i-20:i]
            if np.isfinite(seg).all() and seg.mean() > 0:
                _vr[i] = am[i] / seg.mean()
        sec_vol_ratio[s] = _vr
        # 资金流：ETF 份额 5 日变化率（净申购强度）
        _sh = etf_share.get(s)
        if _sh:
            sv = np.full(n_d, np.nan)
            _m3 = {dd: k for k, dd in enumerate(_sh["dates"])}
            for i, dd in enumerate(days):
                k = _m3.get(dd)
                if k is not None:
                    sv[i] = _sh["share"][k]
            _chg = np.full(n_d, np.nan)
            for i in range(5, n_d):
                if np.isfinite(sv[i]) and np.isfinite(sv[i-5]) and sv[i-5] > 0:
                    _chg[i] = sv[i] / sv[i-5] - 1.0
            sec_share_chg5[s] = _chg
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
    sec_strength5 = {}
    for sname in sec_ret:
        r = sec_ret[sname]
        v = np.full(n_d, np.nan)
        for i in range(5, n_d):
            seg = r[i-5:i]
            if np.isfinite(seg).all():
                v[i] = float(np.prod(1 + seg) - 1)
        sec_strength5[sname] = v
    # 行业强度（每日）：trend=MA7/MA56-1；ret1=当日涨幅；ret5=近5日涨幅
    sec_strength = {}
    for sname in sec_ret:
        r = sec_ret[sname]
        if a.sector_rank == "ret1":
            sec_strength[sname] = r
        elif a.sector_rank == "ret5":
            v = np.full(n_d, np.nan)
            for i in range(5, n_d):
                seg = r[i-5:i]
                if np.isfinite(seg).all():
                    v[i] = float(np.prod(1 + seg) - 1)
            sec_strength[sname] = v
        else:
            sec_strength[sname] = sec_trend.get(sname, np.full(n_d, np.nan))
    # ★ ETF 综合评分（自上而下第一层）：趋势 + 资金流 + 量能 − 乖离惩罚
    #   score = z(ret5) + z(share_chg5) + z(vol_ratio) − z(bias7)；bias7=收盘/MA7−1
    etf_score = {}
    if a.etf_score:
        _secs = [s for s in sec_above]
        def _stack(d):
            return np.array([d.get(s, np.full(n_d, np.nan)) for s in _secs], dtype=float)
        _R = _stack(sec_strength); _S = _stack(sec_share_chg5); _V = _stack(sec_vol_ratio)
        _B = np.array([sec_close[s] / sec_ma7[s] - 1.0 for s in _secs], dtype=float)
        def _z(mat):
            mu = np.nanmean(mat, axis=0, keepdims=True)
            sd = np.nanstd(mat, axis=0, keepdims=True)
            return (mat - mu) / (sd + 1e-9)
        _score = _z(_R) + _z(_S) + _z(_V) - _z(_B)
        for k, s in enumerate(_secs):
            etf_score[s] = _score[k]

    pos = []
    trades = []
    eq = 1.0
    yearly = defaultdict(lambda: {"n": 0, "pnl": 0.0})
    for i in range(30, n_d - 2):
        d = days[i]
        market_ok = np.isfinite(ima7[i]) and icl[i] > ima7[i]
        if a.market_ma28:
            market_ok = market_ok and np.isfinite(ima28[i]) and icl[i] > ima28[i]*(1 + a.market_buf)
        # 卖：大盘破 MA7 全清（T+1：当日买入的不能当日卖）
        if not market_ok and pos:
            for p in pos:
                if p.get("date") == d:
                    continue
                j = ci[p["code"]]
                px = C[i, j] if np.isfinite(C[i, j]) else p["entry"]
                ret = px/p["entry"] - 1 - COST
                w = 0.5 if p.get("type") == "A" else 1.0
                trades.append({"code": p["code"], "entry": p["date"], "exit": d, "ret": ret,
                               "entry_px": p["entry"], "sector": p.get("sector"),
                               "why": "大盘破MA7", "type": p.get("type"), "conc_n": p.get("conc_n", 0)})
                eq *= (1 + ret*w/a.max_pos)
                yearly[d[:4]]["pnl"] += ret*w/a.max_pos; yearly[d[:4]]["n"] += 1
            pos = []
            continue
        if not market_ok and not a.market_off_bull:
            continue
        # 卖：个股/板块
        keep = []
        for p in pos:
            if p.get("date") == d:      # T+1 约束
                keep.append(p)
                continue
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
        _top_secs = None
        if a.top_sector > 0:
            _ranked = []
            _src = etf_score if (a.etf_score and a.rank == "etfscore") else sec_strength
            for _s2 in sec_ret:
                _v2 = _src.get(_s2, np.full(n_d, np.nan))
                if np.isfinite(_v2[i]):
                    _ranked.append((_v2[i], _s2))
            _ranked.sort(reverse=True)
            _top_secs = {_s2 for _, _s2 in _ranked[:a.top_sector]}
        best = None
        for s, cs in sectors.items():
            if _top_secs is not None and s not in _top_secs:
                continue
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
                if c.startswith(("688", "689", "300", "301", "8", "4")):
                    continue
                if A[i, j] < a.min_amt:
                    continue
                if a.mv_min > 0 or a.mv_max > 0:
                    _mv = (MV.get(d) or {}).get(c)
                    if _mv is None:
                        continue
                    if a.mv_min > 0 and _mv < a.mv_min:
                        continue
                    if a.mv_max > 0 and _mv > a.mv_max:
                        continue
                # 三类买点
                btype = None
                if np.isfinite(C[i, j]) and np.isfinite(ma7[i, j]) and np.isfinite(vma5[i, j]):
                    above = C[i, j] > ma7[i, j]
                    cross = above and i > 0 and np.isfinite(ma7[i-1, j]) and C[i-1, j] <= ma7[i-1, j]
                    if cross and a.pct_b < P[i, j] <= a.pct_max and A[i, j] > a.vol_b*vma5[i, j]:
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
                _cls = code_concepts.get(c, [])
                _bull_n = sum(1 for nm in _cls if concept_bull[nm][i])
                # 共振：所属概念中 5 日上涨的个数 + 最强概念 5 日涨幅
                _strong = [nm for nm in _cls
                           if nm in concept_ret5 and np.isfinite(concept_ret5[nm][i])
                           and concept_ret5[nm][i] > 0]
                _n_strong = len(_strong)
                _c5max = max((float(concept_ret5[nm][i]) for nm in _cls
                              if nm in concept_ret5 and np.isfinite(concept_ret5[nm][i])),
                             default=np.nan)
                if a.min_resonance > 0 and _n_strong < a.min_resonance:
                    continue
                if a.concept_mode and mkt_bull[i] and _bull_n == 0:
                    continue
                if np.isfinite(up20[i, j]) and np.isfinite(dn20[i, j]) and up20[i, j] < dn20[i, j]:
                    continue
                gain_since_low = C[i, j]/C[lo, j] - 1 if np.isfinite(C[lo, j]) and C[lo, j] > 0 else -9
                # 个股相对所属行业 ETF 的 5 日超额（「从强 ETF 里选最强个股」）
                _sr5 = sec_strength.get(s, np.full(n_d, np.nan))[i]
                _st5 = C[i, j]/C[i-5, j] - 1 if i >= 5 and np.isfinite(C[i-5, j]) and C[i-5, j] > 0 else np.nan
                rel5 = (_st5 - _sr5) if (np.isfinite(_st5) and np.isfinite(_sr5)) else np.nan
                if gain_since_low < 0:
                    continue
                _r5 = sec_strength5.get(s, np.full(n_d, np.nan))[i]
                if a.min_sec_ret5 > -90 and (not np.isfinite(_r5) or _r5*100 < a.min_sec_ret5):
                    continue
                if a.min_share_chg > -90:
                    _sf = sec_share_chg5.get(s, np.full(n_d, np.nan))[i]
                    if not np.isfinite(_sf) or _sf * 100 < a.min_share_chg:
                        continue
                score = gain_since_low
                if a.rank == "conc":
                    _key = (_bull_n, gain_since_low)
                elif a.rank == "resonance":
                    _key = (_n_strong, _bull_n, gain_since_low)
                elif a.rank == "volume":
                    _v = sec_vol_ratio.get(s, np.full(n_d, np.nan))[i]
                    _key = (float(_v) if np.isfinite(_v) else -9.0, gain_since_low)
                elif a.rank == "share":
                    _f = sec_share_chg5.get(s, np.full(n_d, np.nan))[i]
                    _key = (float(_f) if np.isfinite(_f) else -9.0, gain_since_low)
                elif a.rank == "etfscore":
                    _es = etf_score.get(s, np.full(n_d, np.nan))[i]
                    _key = (float(_es) if np.isfinite(_es) else -9.0, gain_since_low)
                elif a.rank == "rel":
                    _key = (float(rel5) if np.isfinite(rel5) else -9.0, gain_since_low)
                elif a.rank == "sector":
                    _sv = sec_strength.get(s, np.full(n_d, np.nan))[i]
                    _key = (float(_sv) if np.isfinite(_sv) else -9.0, gain_since_low)
                else:
                    _key = (gain_since_low, _bull_n)
                if best is None or _key > best[0]:
                    best = (_key, c, s, btype, _bull_n)
        if best:
            _keyv, c, s, btype, _bn = best
            nxt = days[i+1]
            j = ci[c]
            px = O[i+1, j] if np.isfinite(O[i+1, j]) else C[i, j]
            if px > 0 and not (O[i+1, j] >= C[i, j]*1.095):
                pos.append({"code": c, "sector": s, "entry": px, "date": nxt, "type": btype,
                            "conc_n": _bn})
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
           "by_conc": {str(k): {"n": len([t for t in trades if int(t.get("conc_n") or 0) == k]),
                                "win": round(float(np.mean([t["ret"] > 0 for t in trades
                                                            if int(t.get("conc_n") or 0) == k]))*100, 1) if [t for t in trades if int(t.get("conc_n") or 0) == k] else None,
                                "mean": round(float(np.mean([t["ret"] for t in trades
                                                             if int(t.get("conc_n") or 0) == k]))*100, 3) if [t for t in trades if int(t.get("conc_n") or 0) == k] else None}
                        for k in range(0, 7)},
           "conc_dist": {str(k): [t["ret"] for t in trades if int(t.get("conc_n") or 0) == k] and len([t for t in trades if int(t.get("conc_n") or 0) == k]) or 0
                         for k in range(0, 7)},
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
