# -*- coding: utf-8 -*-
"""涨停池历史备份（Tushare limit_list_d 全量 → data/limit/limit_list.pkl）。

键：YYYYMMDD；值：list[dict]（ts_code/name/limit/pct_chg/amount/turnover 等）
支持断点续跑。
"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "limit" / "limit_list.pkl"


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(str(k) for k in mkt)
    data = pickle.loads(OUT.read_bytes()) if OUT.exists() else {}
    todo = [d for d in days if d not in data]
    print(f"总 {len(days)} 天，已有 {len(data)}，待拉 {len(todo)}", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    ok = fail = 0
    for n, d in enumerate(todo, 1):
        try:
            df = pro.limit_list_d(trade_date=d, limit_type="U")
        except Exception as exc:  # noqa: BLE001
            fail += 1
            print(f"  {d} 失败 {type(exc).__name__}", file=sys.stderr, flush=True)
            time.sleep(0.3)
            continue
        if df is None or not len(df):
            data[d] = []
            ok += 1
            continue
        recs = []
        for _, r in df.iterrows():
            recs.append({"ts_code": str(r.get("ts_code")), "name": str(r.get("name") or ""),
                         "limit": str(r.get("limit") or ""),
                         "pct_chg": float(r.get("pct_chg") or 0),
                         "amount": float(r.get("amount") or 0),
                         "turnover_ratio": float(r.get("turnover_ratio") or 0),
                         "first_time": str(r.get("first_time") or ""),
                         "last_time": str(r.get("last_time") or ""),
                         "open_times": int(r.get("open_times") or 0),
                         "limit_times": int(r.get("limit_times") or 0)})
        data[d] = recs
        ok += 1
        if n % 50 == 0:
            OUT.write_bytes(pickle.dumps(data))
            print(f"  {n}/{len(todo)}", flush=True)
        time.sleep(0.06)
    OUT.write_bytes(pickle.dumps(data))
    print(f"[done] 新增 {ok} 天，失败 {fail}，总计 {len(data)} 天 → {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
