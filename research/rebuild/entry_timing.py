# -*- coding: utf-8 -*-
"""入场时点检验：用分钟数据比较「开盘买 / 10:00 / 14:30 / VWAP」的收益差异。

口径：取回测 trades（信号日收盘出信号，次日开盘买），对每笔取买入日的分钟线，
      分别用 open、10:00 价、14:30 价、当日 VWAP 作为入场价；
      卖出价由原始 ret 反推（exit_px = entry_px_orig * (1+ret/100)），保持不变。
输出：reports/entry_timing.json
"""
import json, sys, time
from pathlib import Path
ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
import numpy as np


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    tr = json.loads((ROOT / "research/rebuild/base_repro.json").read_text(encoding="utf-8"))["trades"]
    rows = []
    fails = 0
    for n, t in enumerate(tr, 1):
        d = str(t["d"]); c = t["c"]
        try:
            df = pro.stk_mins(ts_code=c, freq="1min",
                              start_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 09:30:00",
                              end_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 15:00:00")
        except Exception:  # noqa: BLE001
            fails += 1
            continue
        if df is None or not len(df):
            fails += 1
            continue
        df = df.sort_values("trade_time")
        px = df["close"].astype(float).values
        vols = df["vol"].astype(float).values if "vol" in df.columns else np.ones(len(px))
        times = [str(x)[11:16] for x in df["trade_time"]]
        def at(hhmm):
            for k, tm in enumerate(times):
                if tm >= hhmm:
                    return px[k]
            return px[-1]
        o = px[0]
        p10, p1430 = at("10:00"), at("14:30")
        vwap = float(np.sum(px * vols) / np.sum(vols)) if np.sum(vols) > 0 else float(px.mean())
        exit_px = float(t["entry_px"]) * (1 + t["ret"] / 100.0)
        rows.append({"d": d, "c": c, "exit_px": exit_px, "orig_entry": float(t["entry_px"]),
                     "ret_open": t["ret"],
                     "ret_1000": (exit_px / p10 - 1) * 100 if p10 > 0 else None,
                     "ret_1430": (exit_px / p1430 - 1) * 100 if p1430 > 0 else None,
                     "ret_vwap": (exit_px / vwap - 1) * 100 if vwap > 0 else None,
                     "ret_orig": t["ret"]})
        if n % 20 == 0:
            print(f"  {n}/{len(tr)}", flush=True)
        time.sleep(0.05)
    def cum(key):
        v = [r[key] / 100 for r in rows if r.get(key) is not None]
        return (np.prod([1 + x for x in v]) - 1) * 100, len(v)
    out = {"n": len(rows), "fails": fails}
    for k, lab in (("ret_orig", "开盘价(现行)"), ("ret_1000", "10:00"), ("ret_1430", "14:30"), ("ret_vwap", "当日VWAP")):
        c_, n_ = cum(k)
        out[lab] = round(c_, 2)
        print(f"{lab:<12} n={n_} 累计 {c_:.2f}%")
    (ROOT / "reports" / "entry_timing.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
