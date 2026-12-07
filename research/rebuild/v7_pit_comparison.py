"""Compare fine-industry history, ETF selection dates and observed THS members under identical execution."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import pickle
import subprocess
import sys

from config.fees import report_roundtrip_pct
from datahub import v7_pit
from research.rebuild import v7_alignment_entry as entry
from research.rebuild import v7_frontier as study
from engine import v7_members
from scripts.v7_nav import build_nav

OUT = entry.ROOT/"reports/v7_pit_history"
GROUPS = {
    "end_industries": ("fine-static","observed","legacy"),
    "daily_industries": ("fine-pit","observed","legacy"),
    "end_proxies": ("fine-pit","static","legacy"),
    "observed_all": ("fine-pit","observed","observed"),
}


def p01_coverage():
    from collections import Counter
    import numpy as np
    from research.rebuild import v7_ma_exit as ma
    report = study.read(entry.ROOT/"reports/v7_factorial/extended_core/details/full_net.json")
    tape = study.read(ma.TAPE)
    rows = {(r["buy_day"],r["code"]):r for r in tape["rows"]}
    with v7_members.CATALOG.open("rb") as f:
        catalog = pickle.load(f)
    snapshots = v7_members.observed_updates(catalog)
    stamps = sorted(snapshots)
    with ma.panel_path().open("rb") as f:
        days = pickle.load(f)["days"]
    day_idx = {d:i for i,d in enumerate(days)}
    quote = {}
    for name,v in catalog.items():
        daily = dict(zip(v["dates"],v["close"]))
        quote[name] = np.array([daily.get(d,np.nan) for d in days])
    proxies = {p.stem:v7_pit.read(p)["mapping"] for p in v7_pit.PROXIES.glob("????????.json")}
    frozen = study.read(entry.BASE)
    with open(frozen["meta"]["industry_etf_cache"],"rb") as f:
        frozen_proxy = pickle.load(f)
    count = Counter()
    audit = []
    for t in report["trades"] + report["open_positions"]:
        row = rows[t["d"],t["c"]]
        d,code = row["day"],t["c"]
        industries,_ = v7_pit.query_fine(d)
        industry = (industries or {}).get(code)
        observed = v7_members.as_of(d,stamps)
        members = snapshots.get(observed,{})
        matched = [k for k,v in members.items() if len(v)>=50 and code in v]
        i = day_idx[d]
        bulls = [k for k in matched if i>=56 and np.isfinite(quote[k][i-56:i]).all()
                 and quote[k][i-7:i].mean()>quote[k][i-28:i].mean()>quote[k][i-56:i].mean()]
        gate = bool(row["market_bull"])
        proxy_day = v7_members.as_of(d,sorted(proxies))
        archived = bool(row["sector"] in proxies.get(proxy_day,{}))
        used_etf = row["sector"] in frozen_proxy
        flags = dict(known_fine=industry is not None,same_fine=industry==row["sector"],
                     observed_any_v7_members=bool(members),observed_all_v7_members=len(members)==len(catalog),
                     observed_membership_for_stock=bool(matched),concept_gate_active=gate,
                     concept_gate_active_and_verified=gate and bool(bulls),uses_etf=used_etf,
                     mapping_available=bool(proxy_day),exact_etf_known=(used_etf and archived and
                     proxies[proxy_day][row["sector"]]==frozen_proxy[row["sector"]]["code"]))
        count.update({k:int(v) for k,v in flags.items()})
        audit.append(dict(signal=d,entry=t["d"],code=code,ledger_industry=row["sector"],
                          historical_industry=industry,concept_snapshot=observed,matched_concepts=matched,
                          verified_bull_concepts=bulls,**flags))
    study.save(OUT/"p01_entry_evidence.json",dict(n=len(audit),counts=dict(count),
               first_concept_evidence=stamps[0], first_proxy_evidence=min(proxies),entries=audit))
    return count


def run(only=None, prehistory=None):
    out = OUT / "prehistory" if prehistory else OUT
    out.mkdir(parents=True,exist_ok=True)
    source = study.read(entry.BASE)
    source["meta"]["cache"] = str(entry.CACHE)
    def replay(item):
        name,(sector,proxies,concept) = item
        params = dict(sector_source=sector,fine_proxies=proxies,concept_members=concept,warmup_mode="live")
        if prehistory:
            params["prehistory_dir"] = str(prehistory.resolve())
        args = study.kernel_args(source,params)
        with (out/(name+".log")).open("w", encoding="utf8") as log:
            subprocess.run([sys.executable,"-X","utf8","-m","research.rebuild.topdown_v9",*args,
                            "--out",str(out/(name+".json"))], cwd=entry.ROOT,
                           stdout=log,stderr=subprocess.STDOUT,check=True)
        return name
    with ThreadPoolExecutor(max_workers=1 if prehistory else 2) as pool:
        for name in pool.map(replay,[(k,v) for k,v in GROUPS.items() if only is None or k in only]):
            print(name,flush=True)
    with entry.CACHE.open("rb") as f:
        market=pickle.load(f)
    results={}
    for name in GROUPS:
        report=study.read(out/(name+".json"))
        fee=report_roundtrip_pct(report)
        nav=build_nav(report["trades"],market,open_positions=report["open_positions"],
                      cost_pct=fee,start=source["meta"]["start"],end=source["meta"]["end"],curve_decimals=None)
        results[name]=dict(net=nav["net_cum_pct"],dd=nav["mdd_net_nav_pct"],win=nav["closed_net_win_pct"],
                           closed=len(report["trades"]),open=len(report["open_positions"]),
                           net_by_year=nav["net_by_year_pct"],coverage=report["meta"]["sector_coverage"],
                           warmup=report["meta"]["warmup"],concept_coverage=report["meta"].get("concept_coverage"))
    start,end=source["meta"]["start"],source["meta"]["end"]
    days=sorted(d for d in market if start<=d<=end)
    end_map,_=v7_pit.query_fine(end)
    mismatches={}
    for d in days:
        a,_=v7_pit.query_fine(d)
        if a is not None:
            common = set(a)&set(end_map)&set(market[d])
            mismatches[d]=dict(overlap=len(common),changed=sum(a[c]!=end_map[c] for c in common))
    study.save(out/"summary.json",dict(results=results,begin=start,end=end,days=len(days),
               market_sha256=entry.CACHE_SHA,year_open_overlap=[(k,mismatches[k]) for i,k in enumerate(days)
               if k in mismatches and (i==0 or k[:4]!=days[i-1][:4])]))
    print(json.dumps(results, ensure_ascii=False), flush=True)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only",choices=list(GROUPS),nargs="+")
    parser.add_argument("--p01-evidence",action="store_true")
    parser.add_argument("--prehistory-dir", type=Path)
    args=parser.parse_args()
    if args.p01_evidence:
        print(p01_coverage())
    else:
        run(args.only, args.prehistory_dir)
