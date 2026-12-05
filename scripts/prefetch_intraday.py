# -*- coding: utf-8 -*-
"""预取盘中扫描所需分钟数据：上证指数 + 持仓期各行业 ETF（按 (code, day) 抓，跳过已有缓存）。

输出 data/minute/intraday_cache.pkl：{"code": {"YYYYMMDD": [(HHMM, close, amount), ...]}}
指数抓全区间（1191 天），行业 ETF 只抓「基准交易持仓窗口内出现的 (sector, day)」。
"""
from __future__ import annotations
import json, pickle, sys, time
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
ROOT = Path(r"E:/quant-dragon")
OUT = ROOT / "data" / "minute" / "intraday_cache.pkl"
IND = ROOT / "research" / "selection_lab" / "industry_map.pkl"
ETFDIR = ROOT / "data" / "etf" / "industry_etf.pkl"

def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    cache = pickle.loads(OUT.read_bytes()) if OUT.exists() else {}
    mkt = pickle.loads(sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(mkt)
    base = json.loads((ROOT / "reports/v7_base_latest.json").read_text(encoding="utf-8"))
    trades = base["trades"]
    # 持仓窗口内所有 (sector, day)
    import pickle as pk
    ind = pk.loads(IND.read_bytes())
    etf = pk.loads(ETFDIR.read_bytes())
    sec_etf = {}
    for s, d in etf.items():
        cd = d.get("code") or d.get("ts_code")
        if cd:
            sec_etf[s] = cd
    need = set()
    for t in trades:
        sec = t.get("sector")
        code = sec_etf.get(sec)
        if not code:
            continue
        for d in days:
            if str(t["d"]) <= d <= str(t["x"]):
                need.add((code, d))
    index_days = set((code, d) for code, d in need)
    targets = [(("000001.SH"), d) for d in days] + sorted(need)
    targets = list(dict.fromkeys(targets))
    todo = [(c, d) for c, d in targets if d not in (cache.get(c) or {})]
    print(f"目标 (code,day) {len(targets)} 待抓 {len(todo)} 已有 {sum(len(v) for v in cache.values())}", flush=True)
    ok = fail = 0
    for n, (code, d) in enumerate(todo, 1):
        try:
            df = pro.stk_mins(ts_code=code, freq="1min",
                              start_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 09:30:00",
                              end_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 15:00:00")
        except Exception:
            fail += 1; time.sleep(0.3); continue
        if df is None or len(df) < 200:
            fail += 1; time.sleep(0.2); continue
        df = df.sort_values("trade_time")
        rows = [(str(x)[11:16], float(c), float(a or 0))
                for x, c, a in zip(df["trade_time"], df["close"], df.get("amount", [0]*len(df)))]
        cache.setdefault(code, {})[d] = rows
        ok += 1
        if n % 50 == 0:
            OUT.write_bytes(pickle.dumps(cache))
            print(f"  {n}/{len(todo)} ok={ok} fail={fail}", flush=True)
        time.sleep(0.05)
    OUT.write_bytes(pickle.dumps(cache))
    print(f"[done] ok={ok} fail={fail} codes={len(cache)} 文件 {OUT.stat().st_size/1048576:.1f} MB")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
