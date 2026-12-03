# -*- coding: utf-8 -*-
"""复权因子全量备份（Tushare adj_factor，按日拉全市场）。

落盘 data/adj/adj_factor.pkl：{trade_date: {ts_code: adj_factor}}
用途：分钟/日线数据本身是**原始价**，读取时用 adj_factor 做前复权/后复权，
      避免分红送股造成的价格跳空被误判为涨跌。
"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "adj" / "adj_factor.pkl"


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
            df = pro.adj_factor(trade_date=d)
        except Exception:  # noqa: BLE001
            fail += 1
            time.sleep(0.2)
            continue
        if df is None or not len(df):
            fail += 1
            continue
        data[d] = {str(r["ts_code"]): float(r["adj_factor"]) for _, r in df.iterrows()}
        ok += 1
        if n % 100 == 0:
            OUT.write_bytes(pickle.dumps(data))
            print(f"  {n}/{len(todo)}", flush=True)
        time.sleep(0.05)
    OUT.write_bytes(pickle.dumps(data))
    print(f"[done] 新增 {ok}，失败 {fail}，共 {len(data)} 天 → {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
