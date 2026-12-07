"""Summarize all registered accounts, preserving Pareto trade-offs and time selection."""
import argparse
import csv
import gzip
import json
import math

import numpy as np
from numba import njit

from research.rebuild import factorial_scan as scan
from research.rebuild import v7_frontier as study
from research.rebuild import v7_ma_joint as original

ROLES = ("unrestricted_net", "unrestricted_win", "full_net", "full_win", "full_double", "time_selected")


@njit(cache=True)
def better(a, b, x, y):
    return a > x + 1e-12 or (abs(a-x) <= 1e-12 and b > y + 1e-12)


@njit(cache=True)
def process(table, base, lengths, mult, leader, criteria, frontier, frontier_ids, counts):
    required = (2 * base["n"] + 2) // 3
    min_full = math.ceil(2 * int(base["n"].sum()) / 3)
    base_full = base["log_nav"][2]
    base_wr = base["wins"].sum() / base["n"].sum()
    for sell in range(table.shape[0]):
        for buy in range(table.shape[1]):
            r = table[sell,buy]
            n = int(r["n"].sum())
            if n == 0:
                # A buy-and-never-sell profile can still win on marked total return.
                win = -1.
            else:
                win = r["wins"].sum() / n
            full = r["log_nav"][2]
            covered = n >= min_full
            double = full > base_full + 1e-12 and win > base_wr + 1e-12
            counts[0] += mult[buy]
            counts[1] += mult[buy]*int(covered)
            counts[2] += mult[buy]*int(double)
            counts[3] += mult[buy]*int(double and covered)
            if covered:
                w = int(r["wins"].sum())
                if full > frontier[n,w] + 1e-12:
                    frontier[n,w], frontier_ids[n,w] = full, sell*table.shape[1]+buy
            valid = True
            ret_edge = 1e20
            win_edge = 1e20
            for p in range(2):
                count = r["n"][p]
                if count < required[p]:
                    valid = False
                    break
                wrdiff = r["wins"][p]/count - base["wins"][p]/base["n"][p]
                diff = r["log_nav"][p] - base["log_nav"][p]
                if p:
                    diff -= r["log_nav"][p-1] - base["log_nav"][p-1]
                if wrdiff < -1e-12 or diff < -1e-12:
                    valid = False
                    break
                win_edge = min(win_edge, wrdiff)
                ret_edge = min(ret_edge, diff*244/lengths[p])
            counts[4] += mult[buy]*int(valid)
            for k in range(6):
                if ((k == 1 and n == 0) or (k in (2,3,4) and not covered)
                        or (k == 4 and not double) or (k == 5 and not valid)):
                    continue
                a,b = full,win
                if k == 1 or k == 3:
                    a,b = win,full
                elif k == 5:
                    a,b = ret_edge,win_edge
                if better(a,b,criteria[k,0],criteria[k,1]):
                    criteria[k,0],criteria[k,1] = a,b
                    leader[k,0],leader[k,1] = sell,buy


def periods(row):
    logs = np.diff(np.r_[0.,row["log_nav"]]).tolist() + [row["log_nav"][-1]]
    n = [*row["n"],sum(map(int,row["n"]))]
    w = [*row["wins"],sum(map(int,row["wins"]))]
    return {p:dict(net=round(100*math.expm1(log),5), n=int(count), wins=int(won),
                   win=round(100*int(won)/int(count),5) if count else None)
            for p,log,count,won in zip(original.FIELDS,logs,n,w,strict=True)}


def summarize(group):
    folder = scan.OUT / group
    design = study.read(folder / "design.json")
    with gzip.open(folder / "aliases.json.gz", "rt", encoding="utf8") as f:
        aliases = json.load(f)
    names = [a[0] for a in aliases]
    mult = np.array([len(a) for a in aliases], dtype=np.int64)
    sell = design["sell"]
    table = np.load(folder / "scores.npy", mmap_mode="r")
    if table.shape != (len(sell),len(aliases)) or table.dtype != scan.SCORE:
        raise ValueError("Incomplete score table")
    bs = sell.index(design["baseline_sell"])
    bb = next(i for i,a in enumerate(aliases) if design["baseline_buy"] in a)
    base = table[bs,bb]
    metrics = periods(base)
    expected = study.read(original.OUT / "summary.json")["baseline"]
    if metrics != expected:
        raise ValueError(f"Control mismatch: {metrics} != {expected}")
    days = design["days"]
    a,b,_ = design["cutoffs"]
    lengths = (sum(d <= a for d in days),sum(a < d <= b for d in days))
    size = len(days) + 1
    frontier = np.full((size,size), -np.inf)
    fid = np.full((size,size), -1, dtype=np.int64)
    leaders = np.full((len(ROLES),2),-1,dtype=np.int64)
    criteria = np.full((len(ROLES),2),-np.inf)
    counts = np.zeros(5,dtype=np.int64)
    process(table,base,lengths,mult,leaders,criteria,frontier,fid,counts)
    if int(counts[0]) != design["entries"]*len(sell):
        raise ValueError("Incomplete grid coverage")
    def item(s,b):
        return dict(buy=names[b], sell=sell[s], **periods(table[s,b]))
    selected = {r:item(s,b) for r,(s,b) in zip(ROLES,leaders,strict=True) if s >= 0}
    points = [(frontier[n,w],w/n,n,w,int(fid[n,w])) for n,w in zip(*np.nonzero(fid >= 0), strict=True)]
    front = []
    last_win = -1.
    for profit,win,n,w,i in sorted(points,reverse=True):
        if win <= last_win + 1e-12:
            continue
        s,b = divmod(i,len(aliases))
        front.append(dict(buy=names[b],sell=sell[s], net=round(100*math.expm1(profit),5),
                          win=round(100*win,5),wins=int(w),n=int(n)))
        last_win = win
    with (folder / "pareto.csv").open("w",newline="",encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f,fieldnames=list(front[0]))
        writer.writeheader()
        writer.writerows(front)
    result = dict(group=group, baseline=metrics, selected=selected, pareto_points=len(front),
                  unique_pairs=int(np.prod(table.shape)), counts=dict(zip(
                      ("total","min_n","double","double_min_n","time_eligible"),map(int,counts),strict=True)))
    if group == "families":
        with (folder / "baseline_exits.csv").open("w",newline="",encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["families","n_full","win_full","net_full","n_2026","win_2026","net_2026"])
            for i,tags in enumerate(aliases):
                rows = [t for t in tags if t.endswith("__any__any")]
                if rows:
                    p = periods(table[bs,i])
                    for tag in rows:
                        writer.writerow([tag.split("__")[0],*[p[s][k] for s in ("full","2026")
                                         for k in ("n","win","net")]])
    study.save(folder / "summary.json",result)
    print(json.dumps(result, ensure_ascii=False), flush=True)


def lookup(group, buy, sell):
    folder = scan.OUT / group
    design = study.read(folder / "design.json")
    with gzip.open(folder / "aliases.json.gz", "rt", encoding="utf8") as f:
        aliases = json.load(f)
    b = next((i for i,names in enumerate(aliases) if buy in names), None)
    if b is None or sell not in design["sell"]:
        raise ValueError("Unknown buy or sell profile")
    table = np.load(folder / "scores.npy", mmap_mode="r")
    result = dict(buy=buy, sell=sell, exit_rules=design["exits"][sell],
                  **periods(table[design["sell"].index(sell),b]))
    if group == "core":
        result["entry_rules"] = scan.entry.decode_profile(buy)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group",choices=("core","families"))
    parser.add_argument("--buy")
    parser.add_argument("--sell")
    args = parser.parse_args()
    if (args.buy is None) != (args.sell is None):
        parser.error("--buy and --sell must be given together")
    if args.buy is None:
        summarize(args.group)
    else:
        print(json.dumps(lookup(args.group,args.buy,args.sell),ensure_ascii=False,indent=2))
