# -*- coding: utf-8 -*-
"""炸板池历史备份（Tushare limit_list_d limit_type='Z' → data/limit/limit_list_z.pkl）。"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "limit" / "limit_list_z.pkl"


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
            df = pro.limit_list_d(trade_date=d, limit_type="Z")
        except Exception:  # noqa: BLE001
            fail += 1
            time.sleep(0.2)
            continue
        data[d] = [] if df is None else [{"ts_code": str(r["ts_code"]), "name": str(r.get("name") or ""),
                                          "open_times": int(r.get("open_times") or 0)} for _, r in df.iterrows()]
        ok += 1
        if n % 100 == 0:
            OUT.write_bytes(pickle.dumps(data))
            print(f"  {n}/{len(todo)}", flush=True)
        time.sleep(0.05)
    OUT.write_bytes(pickle.dumps(data))
    print(f"[done] 新增 {ok} 失败 {fail} 共 {len(data)} 天", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
