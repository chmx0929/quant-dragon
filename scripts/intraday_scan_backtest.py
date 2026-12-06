# -*- coding: utf-8 -*-
"""盘中扫描卖出 overlay（v2）：大盘 R1 + 个股 R2/R3 盘中判定；板块 R4~R6 仍收盘判定。

为什么这样切：
  · 个股分钟数据本地全量（5778 只、241 bar/日、无缺口、与日线收盘一致）；
  · 上证指数分钟已预取 1192 天（全区间）；
  · 行业 ETF 分钟接口过慢（8/391 已放弃）⇒ 板块三条规则仍按收盘价判定（等效于「盘中不提前」）。
单位警示（2026-12-06）：分钟 bar 是**原始价**，日线 MA7/entry 是**前复权价**；必须先 _px_qfq() 换算再比较（此前脚本未换算 ⇒ 结果出现 +149373% 的假象，已修）。
口径：
  · 交易集合 = 现行基准 91 笔，入场不变，只改退出时点；
  · 触发价 = 该 bar 收盘价（fill=bar）或下一根 bar 收盘（fill=next），用来衡量「看到信号后能否真成交」；
  · 未触发 → 沿用基准退出价；**不做路径重排**（提前卖出释放的资金不立刻换股）⇒ 下界估计。
"""
from __future__ import annotations
import argparse, json, pickle
from pathlib import Path

import numpy as np
import pandas as pd

import sys
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V

ROOT = Path(r"E:/quant-dragon")
MIN_DIR = ROOT / "data/minute/by_stock"
INTRA = ROOT / "data/minute/intraday_cache.pkl"
SENT = ROOT / "data/sentiment/series.pkl"
SSE = ROOT / "data/index/sse_daily.pkl"
ETF = ROOT / "data/etf/industry_etf.pkl"
BASE = ROOT / "reports/v7_base_latest.json"
ADJ = ROOT / "data/adj/adj_factor.pkl"
_ADJ = pickle.loads(ADJ.read_bytes()) if ADJ.exists() else {}
_adj_ref: dict = {}
MIN_VALID = int(getattr(V, "MIN_MA_VALID", 7))
VOL_MULT = float(V.EXIT_DUMP_VOL_MULT)
SEC_DROP = float(V.EXIT_SEC_DROP_PCT)
HOLD_MAX = float(V.SENT_HOLD_MAX)
LAG = int(V.SENT_LAG)


def load_bars(code: str, day: str):
    p = MIN_DIR / (code.replace(".", "_") + ".parquet")
    if not p.exists():
        return None
    df = pd.read_parquet(p, columns=["trade_time", "close", "amount"])
    tt = pd.to_datetime(df["trade_time"])
    sub = df[tt.dt.strftime("%Y%m%d") == day]
    if len(sub) < 200:
        return None
    sub = sub.sort_values("trade_time")
    return sub["close"].to_numpy(float), sub["amount"].fillna(0).to_numpy(float)


def _px_qfq(px, code: str, day: str):
    """分钟原始价 → 前复权价（与日线缓存同口径；等价缩放，仅影响跨日比较）。"""
    if not _ADJ:
        return px
    p = _ADJ.get(day) or {}
    f = p.get(code)
    if f is None:
        return px
    if code not in _adj_ref:
        ks = [d for d in sorted(_ADJ) if code in (_ADJ.get(d) or {})]
        _adj_ref[code] = float((_ADJ.get(ks[-1]) or {}).get(code) or f)
    ref = _adj_ref[code]
    return px * (float(f) / ref)


def grid_idx(n: int, step: int):
    idx = list(range(step - 1, n - 1, step)) + [n - 1]
    return sorted(set(idx))


def main(step: int, fill: str, buffer_pct: float = 0.0, only: str = "") -> dict:
    base = json.loads(BASE.read_text(encoding="utf-8"))
    trades = base["trades"]
    mkt = pickle.loads(sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())

    days = sorted(mkt)
    idx_of = {d: i for i, d in enumerate(days)}
    sse = pickle.loads(SSE.read_bytes())
    etf = pickle.loads(ETF.read_bytes())
    sent = pickle.loads(SENT.read_bytes()) if SENT.exists() else {}
    intra = pickle.loads(INTRA.read_bytes()) if INTRA.exists() else {}
    etf_c = {s: {str(dd): float(vv) for dd, vv in zip(d["dates"], d["close"])} for s, d in etf.items()}
    etf_a = {s: {str(dd): float(vv) for dd, vv in zip(d["dates"], d["amount"])} for s, d in etf.items()}
    icl = np.array([float(sse.get(d, {}).get("close") or np.nan) for d in days])
    Cc, Ac = {}, {}
    PROF: dict = {}

    def profile(code: str, day: str, n: int):
        """该股「盘中累计成交额占全天比例」的近 20 日中位（U 型），用于把盘中累计额反推为全天额。"""
        key = (code, n)
        if key in PROF:
            return PROF[key]
        p = MIN_DIR / (code.replace(".", "_") + ".parquet")
        frac = None
        if p.exists():
            df = pd.read_parquet(p, columns=["trade_time", "amount"])
            df["trade_time"] = pd.to_datetime(df["trade_time"])
            df["day"] = df["trade_time"].dt.strftime("%Y%m%d")
            hist = [d for d in sorted(df["day"].unique()) if d < day][-20:]
            acc = []
            for hd in hist:
                sub = df[df["day"] == hd]
                if len(sub) < n:
                    continue
                v = sub["amount"].fillna(0).to_numpy(float)
                tot = v.sum()
                if tot <= 0:
                    continue
                cs = np.cumsum(v)
                row = np.interp(np.arange(n), np.arange(len(cs)) * (n / len(cs)), cs)
                acc.append(row / tot)
            if acc:
                frac = np.median(np.vstack(acc), axis=0)
        PROF[key] = frac
        return frac

    def C_of(code):
        if code not in Cc:
            Cc[code] = np.array([float((mkt.get(d) or {}).get(code, {}).get("close") or np.nan) for d in days])
        return Cc[code]

    def A_of(code):
        if code not in Ac:
            Ac[code] = np.array([float((mkt.get(d) or {}).get(code, {}).get("amount") or np.nan) for d in days])
        return Ac[code]

    results = []
    hit_count = {"R1": 0, "R2": 0, "R3": 0, "R4": 0, "R5": 0, "R6": 0}
    for t in trades:
        code, sec = t["c"], t.get("sector")
        entry_day, entry_px = str(t["d"]), float(t["entry_px"])
        exit_day, base_ret = str(t["x"]), float(t["ret"]) / 100.0
        C, A = C_of(code), A_of(code)
        sec_c, sec_a = etf_c.get(sec, {}), etf_a.get(sec, {})
        new_px, new_day, why_hit = None, None, None
        for d in days:
            if d <= entry_day or d > exit_day:
                continue
            i = idx_of[d]
            if i < 30:
                continue
            sent_prev = sent.get(days[i - LAG]) if i - LAG >= 0 else None
            suppress = (sent_prev is not None and sent_prev > HOLD_MAX)
            ma7 = np.nanmean(C[i - 7:i])
            ma7_cnt = int(np.isfinite(C[i - 7:i]).sum())
            ima7 = np.nanmean(icl[i - 7:i])
            vma5 = np.nanmean(A[i - 5:i])
            bars = load_bars(code, d)
            if bars is None:
                continue
            px, amt = bars
            px = _px_qfq(px, code, d)   # ★ 单位修复：raw 分钟价 → qfq
            n = len(px)
            # 板块三条规则（收盘判定，只在最后 bar 生效）
            sec_weak = 0
            for k in range(i - 1, max(0, i - 10), -1):
                dd = days[k]
                if dd not in sec_c:
                    break
                prior = [sec_c[x] for x in days[max(0, k - 7):k] if x in sec_c]
                if not prior:
                    break
                if sec_c[dd] < float(np.nanmean(prior)):
                    sec_weak += 1
                else:
                    break
            sec_i = i - 1
            sec_dd = days[sec_i] if sec_i >= 0 else d
            sec_pct = (sec_c[sec_dd] / sec_c[days[sec_i - 1]] - 1) if sec_i >= 1 and days[sec_i - 1] in sec_c and sec_dd in sec_c else 0.0
            sec_va = [sec_a[x] for x in days[max(0, i - 5):i] if x in sec_a]
            sec_vma5 = float(np.nanmean(sec_va)) if sec_va else np.nan
            sec_amt = sec_a.get(sec_dd, np.nan)
            hit4 = sec_weak >= 2
            hit5 = bool(np.isfinite(sec_vma5) and sec_vma5 > 0 and np.isfinite(sec_amt) and sec_amt > VOL_MULT * sec_vma5 and sec_pct < 0)
            hit6 = bool(np.isfinite(sec_pct) and sec_pct * 100 < SEC_DROP)
            for b in grid_idx(n, step):
                price = px[b]
                cum_amt = amt[:b + 1].sum() / 1000.0   # 元 → 千元（与日线 amount 单位一致）
                proj = cum_amt * n / (b + 1)
                pct = price / C[i - 1] - 1 if np.isfinite(C[i - 1]) else 0.0
                ip = None
                rows = (intra.get("000001.SH") or {}).get(d)
                if rows and len(rows) >= n:
                    ip = rows[min(b, len(rows) - 1)][1]
                hit1 = ip is not None and np.isfinite(ima7) and ip < ima7 * (1 - buffer_pct / 100.0)
                hit2 = (not suppress) and np.isfinite(ma7) and ma7_cnt >= MIN_VALID and price < ma7 * (1 - buffer_pct / 100.0)
                fr = profile(code, d, n) if not suppress else None
                est_total = (cum_amt / fr[b]) if (fr is not None and b < len(fr) and fr[b] > 0.02) else proj
                hit3 = (not suppress) and pct < 0 and np.isfinite(vma5) and vma5 > 0 and est_total > VOL_MULT * vma5
                last = (b == n - 1)
                hit4b = (not suppress) and last and hit4
                hit5b = (not suppress) and last and hit5
                hit6b = (not suppress) and last and hit6
                if only:
                    allow = {x.strip().upper() for x in only.split(",")}
                    hit1 = hit1 and "R1" in allow
                    hit2 = hit2 and "R2" in allow
                    hit3 = hit3 and "R3" in allow
                    hit4b = hit4b and "R4" in allow
                    hit5b = hit5b and "R5" in allow
                    hit6b = hit6b and "R6" in allow
                if hit1 or hit2 or hit3 or hit4b or hit5b or hit6b:
                    why_hit = ("R1大盘破MA7" if hit1 else "R2个股破MA7" if hit2 else
                               "R3个股放量跌" if hit3 else "R4板块连弱" if hit4b else
                               "R5板块放量跌" if hit5b else "R6板块跌>2.5%")
                    new_px = px[min(b + 1, n - 1)] if fill == "next" else px[b]
                    new_day = d
                    hit_count[why_hit.split(" ")[0][:2]] += 1
                    break
            if new_px is not None:
                break
        if new_px is None:
            ret, xday, why = base_ret, exit_day, t.get("why")
        else:
            ret, xday, why = new_px / entry_px - 1.0, new_day, why_hit
        results.append({"code": code, "entry": entry_day, "base_exit": exit_day, "new_exit": xday,
                        "base_ret": round(base_ret * 100, 3), "ret": round(ret * 100, 3),
                        "why": why, "changed": new_px is not None})
    results.sort(key=lambda r: (r["new_exit"], r["entry"]))
    eq = 1.0
    curve = []
    for r in results:
        eq *= 1 + r["ret"] / 100.0
        curve.append(eq)
    curve = np.array(curve)
    peak = np.maximum.accumulate(curve)
    mdd = float(((peak - curve) / peak).max() * 100)
    changed = [r for r in results if r["changed"]]
    return {"step": step, "fill": fill, "buffer": buffer_pct, "only": only, "n": len(results), "cum": round((eq - 1) * 100, 2),
            "mdd": round(mdd, 2), "changed": len(changed),
            "improved": sum(1 for r in changed if r["ret"] > r["base_ret"]),
            "worsened": sum(1 for r in changed if r["ret"] < r["base_ret"]),
            "hit_count": hit_count, "trades": results}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=10)
    ap.add_argument("--fill", default="bar", choices=("bar", "next"))
    ap.add_argument("--buffer", type=float, default=0.0, help="破位缓冲 %%：价格需低于 MA×(1-buffer%%) 才触发")
    ap.add_argument("--only", default="", help="只启用部分规则，如 R1 或 R2,R3")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    res = main(a.step, a.fill, a.buffer, a.only)
    _tag = f"{a.step}m_{a.fill}" + (f"_buf{a.buffer:g}" if a.buffer else "") + (f"_{a.only.replace(chr(44), chr(43))}" if a.only else "")
    out = Path(a.out) if a.out else ROOT / "reports" / f"intraday_stop_{_tag}.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"step={a.step}min fill={a.fill} buf={a.buffer} only={a.only or 'all'}: n={res['n']} cum={res['cum']}% mdd={res['mdd']}% "
          f"改判 {res['changed']} 笔（改善 {res['improved']} / 变差 {res['worsened']}）| 命中 {res['hit_count']}")
    print("产物:", out)
