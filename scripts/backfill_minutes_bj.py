# -*- coding: utf-8 -*-
"""补拉北交所 920/8x/4x 段分钟数据（此前误判「Tushare 不提供」，实测有）。

2026-12-05 核实：920418.BJ 2022-01 与 2025-01 均有数据 ⇒ 77 只可补。
输出同一目录 data/minute/by_stock/<code>.parquet（与其他股票一致）。
"""
from __future__ import annotations
import pickle, sys, time
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "minute" / "by_stock"
START, END = "20220104", "20261203"
CHUNK = 33


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    codes = set()
    for d in mkt:
        codes.update(mkt[d])
    bj = sorted(c for c in codes if c.startswith(("920", "8", "4")) and c.endswith(".BJ"))
    todo = [c for c in bj if not (OUT / (c.replace(".", "_") + ".parquet")).exists()]
    print(f"北交所 {len(bj)} 只，待补 {len(todo)}", flush=True)
    import pandas as pd
    ok = fail = 0
    for n, code in enumerate(todo, 1):
        frames = []
        cur = START
        try:
            while cur <= END:
                d0 = datetime(int(cur[:4]), int(cur[4:6]), int(cur[6:]))
                seg_end = min(d0.fromtimestamp(d0.timestamp() + CHUNK * 86400).strftime("%Y%m%d"), END)
                df = pro.stk_mins(ts_code=code, freq="1min",
                                  start_date=f"{cur[:4]}-{cur[4:6]}-{cur[6:]} 09:30:00",
                                  end_date=f"{seg_end[:4]}-{seg_end[4:6]}-{seg_end[6:]} 15:00:00")
                if df is not None and len(df):
                    frames.append(df)
                if seg_end >= END:
                    break
                cur = (datetime.strptime(seg_end, "%Y%m%d").fromtimestamp(
                    datetime.strptime(seg_end, "%Y%m%d").timestamp() + 86400)).strftime("%Y%m%d")
                time.sleep(0.05)
            if frames:
                allf = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["trade_time"]).sort_values("trade_time")
                for c in ("open", "high", "low", "close"):
                    if c in allf.columns:
                        allf[c] = allf[c].astype("float32")
                allf.to_parquet(OUT / (code.replace(".", "_") + ".parquet"), index=False)
                ok += 1
                print(f"  [{n}/{len(todo)}] {code} {len(allf)} 行", flush=True)
            else:
                fail += 1
                print(f"  [{n}/{len(todo)}] {code} 无数据", flush=True)
        except Exception as exc:  # noqa: BLE001
            fail += 1
            print(f"  [{n}/{len(todo)}] {code} 失败 {type(exc).__name__}", flush=True)
    print(f"[done] ok {ok} fail {fail}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
