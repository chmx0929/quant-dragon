"""How many profiles meeting both pre-2026 requirements repeated both improvements?"""
import argparse
import gzip
import json

import numpy as np
from numba import njit

from research.rebuild import factorial_scan as scan
from research.rebuild import v7_frontier as study


@njit(cache=True)
def collect(table,base,mult,buffer):
    i = 0
    for s in range(len(table)):
        for b in range(table.shape[1]):
            row = table[s,b]
            both = True
            for p in range(2):
                n = row["n"][p]
                wealth = row["log_nav"][p] - base["log_nav"][p]
                if p:
                    wealth -= row["log_nav"][p-1] - base["log_nav"][p-1]
                if (n*3 < 2*base["n"][p] or row["wins"][p]/max(1,n)
                        < base["wins"][p]/base["n"][p] - 1e-12 or wealth < -1e-12):
                    both = False
                    break
            if both:
                if i >= len(buffer):
                    raise ValueError("Pre-2026 population exceeds recorded count")
                buffer[i,0] = row["log_nav"][2] - row["log_nav"][1]
                buffer[i,1] = row["wins"][2]
                buffer[i,2] = row["n"][2]
                buffer[i,3] = mult[b]
                i += 1
    return i


def run(group):
    folder = scan.OUT / group
    cfg = study.read(folder / "design.json")
    frozen = study.read(folder / "summary.json")
    table = np.load(folder / "scores.npy", mmap_mode="r")
    with gzip.open(folder / "aliases.json.gz", "rt", encoding="utf8") as f:
        labels = json.load(f)
    weights = np.array(list(map(len,labels)), dtype=np.int64)
    ib = next(i for i,a in enumerate(labels) if cfg["baseline_buy"] in a)
    base = table[cfg["sell"].index(cfg["baseline_sell"]),ib]
    size = frozen["counts"]["time_eligible"]
    found = np.empty((size,4))
    n = collect(table,base,weights,found)
    gain,wins,trades,mul = found[:n].T
    mul = mul.astype(int)
    if int(sum(mul)) != size:
        raise ValueError("Validation population differs from selection")
    control = frozen["baseline"]["2026"]
    rate = np.divide(100*wins,trades,where=trades>0,out=np.full(n,np.nan))
    net = 100*np.expm1(gain)
    ret_ok = gain > base["log_nav"][2]-base["log_nav"][1]+1e-12
    win_ok = rate > 100*base["wins"][2]/base["n"][2]+1e-12
    results = {}
    for label,w in (("parameter_profiles",mul),("different_buy_schedules_by_sell",np.ones(n,dtype=int))):
        results[label] = dict(n=int(sum(w)),return_above=int(sum(w[ret_ok])),
                              win_above=int(sum(w[win_ok])),both_above=int(sum(w[ret_ok & win_ok])),
                              median_net_2026=float(np.median(np.repeat(net,w))),
                              median_win_2026=float(np.nanmedian(np.repeat(rate,w))))
    study.save(folder / "validation_population.json",dict(control=control,results=results))
    print(results)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("group",choices=("core","families"))
    run(p.parse_args().group)
