# -*- coding: utf-8 -*-
import json, sys, pickle
from pathlib import Path
import numpy as np
ROOT = Path("E:/quant-dragon")
sys.path.insert(0, str(ROOT))
from scripts.backtest_ab_tx import _pro
watch = json.loads((ROOT / "data" / "etf" / "theme_watch.json").read_text(encoding="utf-8"))
pro = _pro()
rows = []
for kw, v in watch.items():
    try:
        df = pro.fund_daily(ts_code=v["code"], start_date="20260801", end_date="20261202")
    except Exception as e:
        print(f"[warn] {kw} 拉取失败 {e}", file=sys.stderr); continue
    if df is None or len(df) < 20:
        continue
    df = df.sort_values("trade_date")
    cl = df["close"].astype(float).values
    pct = df["pct_chg"].astype(float).values
    ma7 = float(np.mean(cl[-7:]))
    s5 = cl[-1] / cl[-6] - 1 if len(cl) >= 6 else np.nan
    rows.append({"theme": kw, "etf": v["name"], "code": v["code"], "date": str(df["trade_date"].iloc[-1]),
                 "pct": round(float(pct[-1]), 2), "s5": round(float(s5*100), 2),
                 "above_ma7": bool(cl[-1] > ma7)})
rows.sort(key=lambda r: -r["s5"])
out = ROOT / "reports" / "theme_watch.json"
out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("=== 主题ETF强弱（" + (rows[0]["date"] if rows else "-") + "，仅监控不参与选股）===")
for r in rows:
    flag = "站上MA7" if r["above_ma7"] else "跌破MA7"
    print(f'  {r["theme"]:<6} 今日 {r["pct"]:+.2f}%  5日 {r["s5"]:+.2f}%  {flag}  {r["etf"]}({r["code"]})')