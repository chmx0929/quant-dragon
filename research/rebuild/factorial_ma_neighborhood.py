"""Sensitivity of the stock-only 7/28/56 bullish candidate at frozen production gates."""
import csv
import itertools
import pickle

import numpy as np

from config.fees import report_roundtrip_pct
from research.rebuild import v7_alignment_entry as entry
from research.rebuild import v7_frontier as study
from research.rebuild import v7_ma_exit as ma
from research.rebuild import v7_ma_joint as joint
from scripts.v7_nav import build_nav

OUT = entry.ROOT / "reports/v7_factorial"
FAST = (5, 6, 7, 8, 9)
MIDDLE = (21, 24, 28, 32, 35)
SLOW = (48, 52, 56, 60, 64)


def run():
    base = study.read(entry.BASE)
    tape = study.read(ma.TAPE)
    if ma.digest(ma.MARKET) != tape["cache_sha256"]:
        raise ValueError("Market snapshot changed")
    rows = sorted((r for r in tape["rows"] if entry.qualifies(r,base["meta"]["params"])),
                  key=lambda r:r["rank"], reverse=True)
    lots = {(t["d"],t["c"]):t for t in tape["closed"]+tape["open"]}
    with ma.MARKET.open("rb") as f:
        market = pickle.load(f)
    days = sorted(market)
    codes = {r["code"] for r in rows}
    marks = {d:{c:market[d][c] for c in codes if c in market[d]} for d in days}
    del market
    close = {c:np.array([(marks[d].get(c) or {}).get("close", np.nan) for d in days],float) for c in codes}
    di = {d:i for i,d in enumerate(days)}
    means = np.full((len(rows), max(SLOW)+1), np.nan)
    for i,r in enumerate(rows):
        end = di[r["day"]]
        for window in (*FAST,*MIDDLE,*SLOW):
            prior = close[r["code"]][end-window:end] if end >= window else []
            if len(prior) == window and np.all(np.isfinite(prior) & (prior > 0)):
                means[i,window] = np.mean(prior)
    fee = report_roundtrip_pct(base)
    records = []
    baseline = study.read(joint.OUT / "summary.json")["baseline"]
    for s,m,l in itertools.product(FAST,MIDDLE,SLOW):
        buy = {}
        for i in np.flatnonzero((means[:,s] > means[:,m]) & (means[:,m] > means[:,l])):
            r = rows[i]
            buy.setdefault(r["buy_day"],r["code"])
        closed,opened = study.replay(sorted(buy.items()),lots)
        nav = build_nav(closed,marks,open_positions=opened,cost_pct=fee,start=days[0],end=days[-1],curve_decimals=None)
        p = study.periods(nav,closed,fee,ma.PERIODS)
        records.append({"short":s,"middle":m,"long":l,**{
            f"{k}_{f}":v.item() if isinstance(v,np.generic) else v
            for k,stat in p.items() for f,v in stat.items()}})
    folder = OUT / "neighborhood"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder/"stock_bull.csv").open("w",newline="",encoding="utf-8-sig") as f:
        w = csv.DictWriter(f,fieldnames=records[0])
        w.writeheader()
        w.writerows(records)
    def double(r,p):
        return r[p+"_win"] > baseline[p]["win"] and r[p+"_net"] > baseline[p]["net"]
    anchor = next(r for r in records if (r["short"],r["middle"],r["long"]) == (7,28,56))
    known = study.read(entry.OUT/"results.json")["results"]["base__bull_7_28_56__any"]
    if any(anchor[k+"_"+f] != known[k][f] for k in ma.PERIODS for f in ("net","n","win","dd")):
        raise ValueError("Anchor does not match the frozen study")
    summary = dict(windows=[FAST,MIDDLE,SLOW], n=len(records), anchor=anchor,
                   double={p:sum(double(r,p) for r in records) for p in ma.PERIODS},
                   double_all_periods=sum(all(double(r,p) for p in ma.PERIODS) for r in records),
                   medians={f:float(np.median([r[f] for r in records]))
                            for f in records[0] if f not in ("short","middle","long")})
    study.save(folder / "summary.json",summary)
    print(summary)


if __name__ == "__main__":
    run()
