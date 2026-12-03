# -*- coding: utf-8 -*-
"""盘中卖点 vs 收盘卖点：对每一笔已有交易，取「卖出触发日」的分钟数据，
比较「首次跌破 MA7 的分钟价」与「当日收盘价」的差异。

口径：MA7 用**前 7 个交易日收盘均值**（与回测一致），当日盘中逐分钟比较。
输出 reports/intraday_sell.json
"""
import json, pickle, sys, time
from pathlib import Path
import numpy as np
ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    d = json.loads((ROOT / "research/rebuild/gross_1202.json").read_text(encoding="utf-8"))
    tr = d["trades"]
    mkt = pickle.loads(sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(str(k) for k in mkt)
    idx = {x: i for i, x in enumerate(days)}
    rows, fails = [], 0
    for n, t in enumerate(tr, 1):
        xd, c = str(t["x"]), t["c"]
        i = idx.get(xd)
        if i is None or i < 8:
            continue
        ma7 = np.mean([float(mkt[days[k]][c]["close"]) for k in range(i - 7, i) if c in mkt.get(days[k], {})])
        try:
            df = pro.stk_mins(ts_code=c, freq="1min",
                              start_date=f"{xd[:4]}-{xd[4:6]}-{xd[6:]} 09:30:00",
                              end_date=f"{xd[:4]}-{xd[4:6]}-{xd[6:]} 15:00:00")
        except Exception:  # noqa: BLE001
            fails += 1
            continue
        if df is None or len(df) < 100:
            fails += 1
            continue
        df = df.sort_values("trade_time")
        px = df["close"].astype(float).values
        tms = [str(x)[11:16] for x in df["trade_time"]]
        hit = next((k for k, p in enumerate(px) if p < ma7), None)
        if hit is None:
            continue
        close_px = float(mkt[xd][c]["close"])
        rows.append({"d": xd, "c": c, "ma7": round(float(ma7), 3),
                     "intra_px": round(float(px[hit]), 3), "intra_time": tms[hit],
                     "close_px": round(close_px, 3), "ret": t["ret"],
                     "entry_px": t["entry_px"]})
        if n % 20 == 0:
            print(f"  {n}/{len(tr)}", flush=True)
        time.sleep(0.05)

    def cum(v):
        return (np.prod([1 + x / 100 for x in v]) - 1) * 100

    base = [t["ret"] for t in d["trades"]]
    alt = []
    m = {f"{r['d']}_{r['c']}": r for r in rows}
    for t in d["trades"]:
        r = m.get(f"{t['x']}_{t['c']}")
        if r and r["intra_px"] > 0:
            alt.append((r["intra_px"] / t["entry_px"] - 1) * 100)
        else:
            alt.append(t["ret"])
    print(f"样本 {len(rows)} / {len(tr)}；失败 {fails}")
    print(f"收盘卖（现行）累计 {cum(base):.1f}% | 盘中触发价卖 {cum(alt):.1f}%")
    out = {"n": len(rows), "cum_close": round(cum(base), 2), "cum_intraday": round(cum(alt), 2)}
    (ROOT / "reports" / "intraday_sell.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
