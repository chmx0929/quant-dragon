# -*- coding: utf-8 -*-
import json, pickle
from pathlib import Path
ROOT = Path(r"E:/quant-dragon")
base = json.loads((ROOT/"reports/v7_base_latest.json").read_text(encoding="utf-8"))
nav = json.loads((ROOT/"reports/v7_nav.json").read_text(encoding="utf-8"))
sse = pickle.loads((ROOT/"data/index/sse_daily.pkl").read_bytes())
days = sorted(d for d in sse if "close" in (sse[d] or {}))
close = {d: float(sse[d]["close"]) for d in days}
print("sse range:", days[0], days[-1], close[days[0]], close[days[-1]])
# 年末收盘（每年最后一个交易日）
years = sorted({d[:4] for d in days})
year_end = {}
for y in years:
    ds = [d for d in days if d[:4] == y]
    if ds: year_end[y] = (ds[-1], close[ds[-1]])
print("year_end:", year_end)
# 年度收益：以上一年最后交易日收盘为基准
bench = {}
for idx, y in enumerate(years):
    if idx == 0: continue
    prev_d, prev_c = year_end[years[idx-1]]
    last_d, last_c = year_end[y]
    bench[y] = (last_c/prev_c - 1)*100
print("bench:", {k: round(v,2) for k,v in bench.items()})
# 策略年度：扣费盯市净收益
net_by_year = nav["net_by_year_pct"]
print("nav net_by_year:", net_by_year)
# 交易分年（按退出年份），毛/净胜率
COST = 0.36908
from collections import defaultdict
stats = defaultdict(lambda: {"n":0,"win_g":0,"win_n":0,"sum":0.0})
for t in base["trades"]:
    y = str(t.get("x") or t.get("exit"))[:4]
    ret = float(t["ret"])
    net = ((1+ret/100)*(1-COST/100)-1)*100
    s = stats[y]
    s["n"] += 1; s["win_g"] += ret > 0; s["win_n"] += net > 0; s["sum"] += ret
rows = []
for y in sorted(bench):
    s = stats.get(y, {"n":0,"win_g":0,"win_n":0,"sum":0.0})
    bn = bench[y]
    st = net_by_year.get(y)
    rows.append({"year": y, "n": s["n"],
                 "win_gross_pct": round(s["win_g"]/s["n"]*100,1) if s["n"] else None,
                 "win_net_pct": round(s["win_n"]/s["n"]*100,1) if s["n"] else None,
                 "strat_net_pct": round(st,2) if st is not None else None,
                 "bench_pct": round(bn,2),
                 "excess_pp": round(st-bn,2) if st is not None else None})
print(json.dumps(rows, ensure_ascii=False, indent=1))
# 全期
total_bench = (close[days[-1]]/close[days[0]]-1)*100
print("bench total", round(total_bench,2), "| strat nav net", nav["net_cum_pct"], "| excess pp", round(nav["net_cum_pct"]-total_bench,2))
# 已平仓毛累计与全期基准
print("closed gross cum", base["cum"], "| closed net", base["net_cum"])
json.dump({"rows": rows, "bench_total_pct": round(total_bench,2),
           "strat_nav_net_pct": nav["net_cum_pct"], "cost_pct": COST,
           "bench_year_end": {k: v[0] for k,v in year_end.items()}},
          open(ROOT/"reports/v7_annual_vs_sse.json","w",encoding="utf-8"), ensure_ascii=False, indent=1)
