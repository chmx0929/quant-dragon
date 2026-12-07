"""Reprice the two original accounts across capital and auction participation, with no opening rotation."""
import pickle

from research.rebuild import auction_execution as auction


def main():
    data=auction.Inputs()
    rows=[]
    for exact in (False,True):
        for capital in (100_000.,1_000_000.,5_000_000.):
            for fraction in (.01,.05,.10):
                for name in ("P01","control"):
                    result=auction.replay(data,name,"prefunded",fraction,.25,capital,exact)
                    row=dict(liquidity="exact" if exact else "hybrid",profile=name,initial_yuan=capital,
                             participation=fraction,funding="no_same_open_rotation",pre20250116_proxy_fraction=.25)
                    for p in ("full","2026"):
                        for metric in ("n","wins","win","net","dd"):
                            row[p+"_"+metric]=result["periods"][p][metric]
                    rows.append(row)
    reference=auction.ma.f.read(auction.OUT/"results.json")["scenarios"]
    parity=0
    for row in rows:
        role=row["profile"]
        key=f"{row['liquidity']}_prefunded_{row['initial_yuan']:.0f}_{row['participation']:g}_0.25"
        if key in reference:
            for p in ("full","2026"):
                for metric in ("n","wins","win","net","dd"):
                    if row[p+"_"+metric]!=reference[key]["accounts"][role]["periods"][p][metric]:
                        raise ValueError(f"Overlapping frozen result differs {key}/{role}/{p}/{metric}")
            parity+=1
    auction.save_csv(auction.OUT/"p01_capital_participation.csv",rows)
    timing_audit(data)
    print(f"{len(rows)} accounts, {parity} overlap checks passed",flush=True)


def timing_audit(data):
    tape=auction.ma.f.read(auction.ma.TAPE)
    known={(r["buy_day"],r["code"]):r["day"] for r in tape["rows"]}
    prev={d:y for y,d in zip(data.days,data.days[1:])}
    total=0
    for name in ("P01","control"):
        for d,c in data.orders[name].items():
            if known[d,c]!=prev[d]:
                raise ValueError("Signal was not dated to the prior close")
            original=auction.pre_match_bid(data,d,c,100_000.)
            # Perturb actual outcomes; leave the ex-right reference and the
            # exchange-published limits intact. The pre-call instructions must agree.
            raw=data.raw[d].get(c)
            if raw is not None:
                data.raw[d][c]={**raw,"open":1e8,"close":1.,"high":1e10,"low":.01,"vol":0.,"amount":0.}
                try:
                    if original!=auction.pre_match_bid(data,d,c,100_000.):
                        raise ValueError("Pre-call bid or share count reads a same-day market outcome")
                finally:
                    data.raw[d][c]=raw
            total+=1
    with auction.ma.panel_path().open("rb") as f:
        panel=pickle.load(f)
    source={(r["d"],r["c"]):r for r in tape["closed"]+tape["open"]}
    master=auction.load_master(data.days[-1])
    scale=auction.PriceScale(auction.ma.MARKET,auction.ma.ROOT/"data/adj/adj_factor.pkl")
    checks={}
    for cut in ("20241231","20251231"):
        end=data.days.index(cut)+1
        p={**panel,"days":data.days[:end],"index":panel["index"][:end],"index_ma":panel["index_ma"][:end],
           "sentiment":{d:v for d,v in panel["sentiment"].items() if d<=cut}}
        for k in ("sec_weak","sec_close","sec_ret","sec_dump"):
            p[k]={s:v[:end] for s,v in panel[k].items()}
        for name in ("P01","control"):
            _,sell,ri=data.profiles[name]
            orders=[(d,c) for d,c in data.orders[name].items() if d<=cut]
            dated=auction.verify.simulate(orders,source,{d:data.adjusted[d] for d in p["days"]},p,sell,
                                         dict(zip(auction.risk.LEVELS,auction.risk.CONFIGS[ri])),data.bounds,scale,master)
            for key,r in dated.items():
                expected=data.lots[name][key]
                for field in ("exit_signal_date","x"):
                    when=expected.get(field)
                    if r.get(field)!=(when if when and when<=cut else None):
                        raise ValueError(f"Future bars changed an earlier sell {cut}/{name}/{key}")
            checks[cut+"_"+name]=len(dated)
    auction.ma.f.save(auction.OUT/"p01_timing_checks.json",dict(prior_signal_closes=total,
            pre_call_inputs="Previous close or published ex-right reference, official price limits and suspension status, available cash.",
            perturbed="Same-day open, high, low, close, volume and amount",
            truncated_candidates=checks,auction_max_gain=auction.ma.f.read(auction.ma.BASE)["meta"]["params"]["auction_max_gain"],
            birth_times_of_external_factors="Not established by date truncation or by replay against the same frozen tape"))


if __name__=="__main__":
    main()
