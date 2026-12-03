# -*- coding: utf-8 -*-
"""信号日分钟形态 → 交易结果相关性（候选池分钟确认的第一步）。

对 90 笔交易的**信号日**取分钟线，计算：
  · close_pos = (收盘-最低)/(最高-最低)    收盘在当日区间的位置
  · tail30    = 尾盘 30 分钟涨跌%
  · intraday  = 收盘/开盘-1
再看它们与最终交易收益的关系，并测试过滤效果。
"""
import json, sys, time
from pathlib import Path
import numpy as np
ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    tr = json.loads((ROOT / "research/rebuild/base_repro.json").read_text(encoding="utf-8"))["trades"]
    mkt = __import__("pickle").loads(sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(str(k) for k in mkt); idx = {d: i for i, d in enumerate(days)}
    rows = []
    for n, t in enumerate(tr, 1):
        b = idx.get(str(t["d"]))
        if b is None or b < 1:
            continue
        sd = days[b - 1]
        c = t["c"]
        try:
            df = pro.stk_mins(ts_code=c, freq="1min",
                              start_date=f"{sd[:4]}-{sd[4:6]}-{sd[6:]} 09:30:00",
                              end_date=f"{sd[:4]}-{sd[4:6]}-{sd[6:]} 15:00:00")
        except Exception:  # noqa: BLE001
            continue
        if df is None or not len(df):
            continue
        df = df.sort_values("trade_time")
        px = df["close"].astype(float).values
        if len(px) < 200:
            continue
        hi, lo = float(px.max()), float(px.min())
        cp = (px[-1] - lo) / (hi - lo) if hi > lo else 0.5
        tail = (px[-1] / px[-30] - 1) * 100 if len(px) >= 30 else 0.0
        intra = (px[-1] / px[0] - 1) * 100
        rows.append((cp, tail, intra, t["ret"]))
        if n % 20 == 0:
            print(f"  {n}/{len(tr)}", flush=True)
        time.sleep(0.05)
    a = np.array(rows)
    print("样本", len(a))
    for k, lab in ((0, "收盘位置"), (1, "尾盘30分钟%"), (2, "日内涨跌%")):
        print(f"corr({lab}, 交易收益) = {np.corrcoef(a[:,k], a[:,3])[0,1]:+.3f}")
    cp = a[:, 0]
    for lo_, hi_ in ((0, 0.3), (0.3, 0.7), (0.7, 1.01)):
        m = (cp > lo_) & (cp <= hi_)
        if m.sum() >= 3:
            print(f"  收盘位置 {lo_:.1f}~{hi_:.1f}: n={int(m.sum()):>3} 平均 {a[m,3].mean():+.2f}% 胜率 {(a[m,3]>0).mean()*100:.0f}%")
    out = {"n": len(a), "corr_close_pos": round(float(np.corrcoef(a[:,0], a[:,3])[0,1]), 3),
           "corr_tail30": round(float(np.corrcoef(a[:,1], a[:,3])[0,1]), 3)}
    (ROOT / "reports" / "minute_rows.json").write_text(json.dumps([{"cp": x[0], "tail": x[1], "intra": x[2], "ret": x[3]} for x in rows], ensure_ascii=False), encoding="utf-8")
    (ROOT / "reports" / "minute_shape.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
