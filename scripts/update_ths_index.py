# -*- coding: utf-8 -*-
"""把 THS 指数日线（idx_daily / strong_index）增量更新到最新交易日。"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path
ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))

def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    p = ROOT / "data" / "ths" / "idx_daily.pkl"
    daily = pickle.loads(p.read_bytes())
    last = max(max(v) for v in daily.values() if v)
    print("现有最新", last)
    n_ok = 0
    for code in list(daily):
        try:
            df = pro.ths_daily(ts_code=code, start_date="20261201", end_date="20261231")
        except Exception:  # noqa: BLE001
            continue
        if df is None or not len(df):
            continue
        for _, r in df.iterrows():
            daily[code][str(r["trade_date"])] = {"close": float(r["close"]),
                                                 "pct_chg": float(r.get("pct_change") or 0),
                                                 "vol": float(r.get("vol") or 0)}
        n_ok += 1
        if n_ok % 200 == 0:
            p.write_bytes(pickle.dumps(daily))
            print("  ", n_ok, flush=True)
        time.sleep(0.08)
    p.write_bytes(pickle.dumps(daily))
    print("更新指数", n_ok, "个；最新", max(max(v) for v in daily.values() if v))
    # strong_index 单独更新
    sp = ROOT / "data" / "ths" / "strong_index.pkl"
    s = pickle.loads(sp.read_bytes())
    df = pro.ths_daily(ts_code="883409.TI", start_date="20261201", end_date="20261231")
    if df is not None and len(df):
        for _, r in df.iterrows():
            s[str(r["trade_date"])] = {"close": float(r["close"]), "pct_chg": float(r.get("pct_change") or 0)}
        sp.write_bytes(pickle.dumps(s))
    print("strong_index 最新", max(s))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())