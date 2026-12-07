"""Opening-auction capacity, cash availability and chronological selection for 15 frozen V7 profiles.

python -m research.rebuild.auction_execution fetch
python -m research.rebuild.auction_execution run
"""
import argparse
from collections import Counter
import csv
import gzip
import json
import math
import pickle
import time

import numpy as np
import pandas as pd

from config import fees
from engine.v7_execution import PriceScale, high_open_cutoff, sell_price
from engine.v7_limits import DailyPriceBounds
from engine.v7_universe import load_master
from research.rebuild import entry_factorial as entry
from research.rebuild import exit_factorial as ex
from research.rebuild import exit_risk_factorial as risk
from research.rebuild import verify_extended_factorial as verify
from research.rebuild import v7_ma_exit as ma
from scripts.v7_nav import build_nav

OUT = ma.ROOT / "reports/v7_auction_execution"
EXACT = OUT / "opening_matches"
RAW = ma.ROOT / "data/backtest/cache/marketx_raw_20220104_20261204.pkl"
PROXY = ma.ROOT / "data/auction/auction_o.pkl"
EXACT_FIRST = "20250116"


def candidates():
    with (ma.ROOT/"reports/v7_factorial/extended_core/pareto.csv").open(encoding="utf-8-sig") as f:
        profiles={f"P{i:02d}":(r["buy"],r["sell"],int(r["risk_index"])) for i,r in enumerate(csv.DictReader(f),1)}
    profiles.update(control=(entry.CONTROL,ex.BASELINE,0),
                    simple_ma=(entry.CONTROL.replace("__any__any","__bull_7_28_56__any"),ex.BASELINE,0))
    ids,matrix,aliases=entry.load_entries()
    by_id={v:k for k,v in ids.items()}
    orders={}
    for name,(buy,_,_) in profiles.items():
        idx=next(i for i,names in enumerate(aliases) if buy in names)
        orders[name]=[by_id[n] for n in matrix[idx] if n]
    return profiles,orders


def fetch():
    """Fetch only documented supported dates, checkpointing complete filtered cross-sections."""
    from datahub.rate_limit import get_pro
    _,orders=candidates()
    codes={c for schedule in orders.values() for _,c in schedule}
    with ma.panel_path().open("rb") as f:
        days=[d for d in pickle.load(f)["days"] if d>=EXACT_FIRST]
    EXACT.mkdir(parents=True,exist_ok=True)
    pro=get_pro()
    for i,day in enumerate(days):
        path=EXACT/(day+".parquet")
        if path.exists():
            continue
        for attempt in range(3):
            try:
                frame=pro.stk_auction(trade_date=day,fields="ts_code,trade_date,vol,price,amount")
                if frame is None or frame.empty or len(frame)>=8000 or set(frame.trade_date)!={day} or frame.ts_code.duplicated().any():
                    raise ValueError(f"Invalid/incomplete auction response {day}")
                filtered=frame.loc[frame.ts_code.isin(codes),["ts_code","vol","price","amount"]]
                tmp=path.with_suffix(".tmp")
                filtered.to_parquet(tmp,index=False)
                tmp.replace(path)
                break
            except Exception:
                if attempt==2:
                    raise
                time.sleep(2+attempt)
        if i%50==0:
            print(day, i+1, len(days),flush=True)
    ma.f.save(EXACT/"manifest.json",dict(first=days[0],last=days[-1],count=len(days),codes=sorted(codes),
                                         files={day:ma.digest(EXACT/(day+".parquet")) for day in days}))


def subset_market(path,days,codes):
    with path.open("rb") as f:
        old=pickle.load(f)
    return {d:{c:q for c,q in old[d].items() if c in codes} for d in days}


class Inputs:
    def __init__(self):
        self.profiles,schedules=candidates()
        self.orders={k:dict(v) for k,v in schedules.items()}
        codes={c for book in self.orders.values() for c in book.values()}
        with ma.panel_path().open("rb") as f:
            panel=pickle.load(f)
        self.days=panel["days"]
        self.raw=subset_market(RAW,self.days,codes)
        self.adjusted=subset_market(ma.MARKET,self.days,codes)
        tape=ma.f.read(ma.TAPE)
        source={(r["d"],r["c"]):r for r in tape["closed"]+tape["open"]}
        bounds=DailyPriceBounds(self.days[0],self.days[-1])
        master=load_master(self.days[-1])
        scale=PriceScale(ma.MARKET,ma.ROOT/"data/adj/adj_factor.pkl")
        self.lots={}
        archived={}
        with (ma.ROOT/"reports/v7_factorial/extended_core/pareto.csv").open(encoding="utf-8-sig") as f:
            for i,r in enumerate(csv.DictReader(f),1):
                archived[f"P{i:02d}"]=(int(r["n"]),float(r["net_pct"]))
        for name,file in (("control","control"),("simple_ma","stock_bull_7_28_56")):
            detail=ma.f.read(ma.ROOT/f"reports/v7_factorial/core/details/{file}.json")["periods"]["full"]
            archived[name]=(detail["n"],detail["net"])
        self.original_parity={}
        fee=fees.report_roundtrip_pct(ma.f.read(ma.BASE))
        for name,(buy,sell,ri) in self.profiles.items():
            self.lots[name]=verify.simulate(schedules[name],source,self.adjusted,panel,sell,
                                            dict(zip(risk.LEVELS,risk.CONFIGS[ri])),bounds,scale,master)
            closed,opened=ma.f.replay(schedules[name],self.lots[name])
            base=build_nav(closed,self.adjusted,open_positions=opened,cost_pct=fee,
                           start=self.days[0],end=self.days[-1],curve_decimals=None)
            target_n,target_net=archived[name]
            if len(closed)!=target_n or abs(base["net_cum_pct"]-target_net)>.006:
                raise ValueError(f"Unconstrained original account differs {name}")
            self.original_parity[name]=dict(n=target_n,ref_net=target_net,replayed_net=base["net_cum_pct"])
        if bounds.missing:
            raise ValueError("Missing official limits in original independent exit paths")
        self.bounds=DailyPriceBounds(self.days[0],self.days[-1])
        self.sellable={}
        self.proxy=subset_market(PROXY,self.days,codes)
        manifest=ma.f.read(EXACT/"manifest.json")
        if set(manifest["codes"])!=codes:
            raise ValueError("Opening-match snapshot differs from candidate universe")
        self.matches={}
        for day,sha in manifest["files"].items():
            file=EXACT/(day+".parquet")
            if ma.digest(file)!=sha:
                raise ValueError(f"Opening-match file changed {day}")
            self.matches[day]={r.ts_code:(r.price,r.vol,r.amount) for r in pd.read_parquet(file).itertuples()}
        self.quote_cache={}
        self.quality=self.audit()

    def quote(self,day,code):
        key=day,code
        if key in self.quote_cache:
            return self.quote_cache[key]
        raw=self.raw[day].get(code) or {}
        q=self.proxy[day].get(code) or {}
        source="matched_0925" if day>=EXACT_FIRST else "proxy_0930"
        if source=="matched_0925":
            px,vol,amt=self.matches[day].get(code,(0,0,0))
        else:
            px,vol,amt=q.get("o",0),q.get("vol",0),q.get("amt",0)
        reason=""
        if not all(np.isfinite(v) and v>0 for v in (px,vol,amt)):
            reason="missing_or_zero_match"
        elif source=="matched_0925" and abs(amt/vol-px)>max(.011,px*.001):
            reason="amount_unit_mismatch"
        elif not raw.get("open") or abs(px-raw["open"])>.0051:
            reason="raw_open_mismatch"
        self.quote_cache[key]=(float(px),float(vol),source,reason)
        return self.quote_cache[key]

    def sell_open(self,day,code):
        key=day,code
        if key not in self.sellable:
            bar=self.bounds.quote(code,day,self.raw[day].get(code),time="09:25")
            self.sellable[key]=sell_price(bar,code=code,date=day,scale=1.)
        return self.sellable[key]

    def audit(self):
        keys=sorted({(d,c) for orders in self.orders.values() for d,c in orders.items()})
        counts=Counter()
        ratios=[]
        by_year={}
        audit_rows=[]
        for d,c in keys:
            px,v,src,reason=self.quote(d,c)
            q=self.proxy[d].get(c) or {}
            actual=self.matches.get(d,{}).get(c)
            if q.get("vol",0)>0:
                counts["proxy_positive"]+=1
                if q["h"]!=q["l"]:
                    counts["proxy_multiple_prices"]+=1
                if actual and actual[1]>0:
                    ratios.append(actual[1]/q["vol"])
            field="usable_"+src if not reason else reason
            counts[field]+=1
            by_year.setdefault(d[:4],Counter())[field]+=1
            audit_rows.append(dict(day=d,code=c,matched_source=src,reference_price=px,reference_volume_shares=v,
                                   exact_amount_yuan=(actual[2] if actual else None),proxy_shares=q.get("vol"),
                                   proxy_amount_yuan=q.get("amt"),daily_raw_open=(self.raw[d].get(c) or {}).get("open"),
                                   status=reason or "usable"))
        save_csv(OUT/"candidate_coverage.csv",audit_rows)
        fills_file=ma.ROOT/"data/live/v7_fills.jsonl"
        records=[json.loads(x) for x in fills_file.read_text(encoding="utf8").splitlines() if x] if fills_file.exists() else []
        reconciled=[]
        for r in records:
            exact=self.matches.get(r["date"],{}).get(r["code"])
            reconciled.append(dict(day=r["date"],code=r["code"],side=r["side"],manual_price=r["price"],
                                   official_match_price=(exact[0] if exact else None),
                                   difference_yuan=round(r["price"]-exact[0],4) if exact else None,
                                   filled_at=r.get("filled_at"),funds_available_at=r.get("funds_available_at")))
        return dict(unique_primary_keys=len(keys),distinct_symbols=len({c for _,c in keys}),counts=dict(counts),
                    by_year=by_year,exact_start=EXACT_FIRST,actual_source_dates=len(self.matches),
                    proxy_source_dates=len(self.proxy),matched_shares_to_proxy_shares=dict(n=len(ratios),
                        p10=float(np.percentile(ratios,10)),median=float(np.median(ratios)),p90=float(np.percentile(ratios,90))),
                    broker_ledger=dict(file="data/live/v7_fills.jsonl",rows=len(records),
                        field_counts={key:sum(bool(r.get(key)) for r in records) for key in
                                      ("fill_id","submitted_at","filled_at","funds_available_at")},
                        entry_timestamps=sum(bool(r.get("ts")) for r in records),compared=reconciled),
                    original_account_parity=self.original_parity,
                    sources=dict(auction_proxy=ma.digest(PROXY),auction_exact_manifest=ma.digest(EXACT/"manifest.json"),
                                 raw=ma.digest(RAW),adjusted=ma.digest(ma.MARKET),entry_tape=ma.digest(ma.TAPE)))


def save_csv(path,rows):
    if not rows:
        raise ValueError(f"No evidence to save {path}")
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def sell_cash(amount,code,day):
    # Historical sell stamp duty before its 2023-08-28 cut. The user-provided
    # commission schedule and 15bp/side impact assumption otherwise stay fixed.
    old_tax=.0005*amount if day<"20230828" else 0.
    return fees.sell_cash(amount,code)-old_tax-old_transfer(amount,code,day)


def old_transfer(amount,code,day):
    return amount*.00001 if day<"20220429" and code.endswith(".SH") else 0.


def buy_cash(amount,code,day):
    return fees.buy_cash(amount,code)+old_transfer(amount,code,day)


def affordable_lot_shares(cash,limit,code,day="99999999"):
    if not limit or limit<=0 or cash<=0:
        return 0
    lots=int(cash/limit/100)
    while lots and buy_cash(lots*100*limit,code,day)>cash:
        lots-=1
    return lots*100


def pre_match_bid(inputs,day,code,available):
    """Return the limit and reserved share count using only pre-call reference fields."""
    raw=inputs.raw[day].get(code) or {}
    metadata={k:raw[k] for k in ("pre_close","up_limit","down_limit","no_price_limit") if k in raw}
    prev=metadata.get("pre_close")
    if not prev or not np.isfinite(prev) or prev<=0:
        return 0.,0,"no_reference_price"
    official=inputs.bounds.quote(code,day,metadata,time="09:25")
    if not official:
        return 0.,0,"unavailable_at_call"
    # Original data reserve cash conservatively, including one cent extra
    # when the forbidden +9.5% threshold falls exactly on a quoted tick.
    reserve=math.floor(float(prev)*1.095*100+1e-7)/100
    executable=round(float(high_open_cutoff(prev,9.5))-.01,2)
    if official.get("up_limit"):
        reserve=min(reserve,official["up_limit"])
        executable=min(executable,official["up_limit"])
    return executable,affordable_lot_shares(available,reserve,code,day),""


def segment(nav,calendar,trades,lo,hi):
    ix=[i for i,d in enumerate(calendar) if lo<=d<=hi]
    if not ix:
        return None
    prev=nav[ix[0]-1] if ix[0] else 1.
    curve=np.r_[prev,nav[ix[0]:ix[-1]+1]]
    closed=[t for t in trades if lo<=t["exit"]<=hi]
    n=len(closed)
    wins=sum(t["pnl"]>0 for t in closed)
    return dict(n=n,wins=wins,win=round(100*wins/n,5) if n else None,
                net=round(100*(curve[-1]/prev-1),5),dd=round(100*np.max(1-curve/np.maximum.accumulate(curve)),5),
                sessions=len(ix))


def replay(inputs,name,policy,participation,proxy_fraction,initial,exact_only,writer=None):
    if policy not in ("prefunded","cash_only","netting"):
        raise ValueError(policy)
    days=[d for d in inputs.days if not exact_only or d>=EXACT_FIRST]
    cash=initial
    pos=None
    trades,nav=[],[]
    counts=Counter()
    def log(day,code,side,source,status,wanted,volume,filled,price,pre_cash):
        counts[side+"_"+status]+=1
        if filled>0:
            counts[side+"_fill_"+source]+=1
        if writer is not None:
            writer.writerow((name,policy,day,code,side,source,status,round(wanted,5),volume,round(filled,5),
                             price,round(pre_cash,2),round(cash,2)))
    for day in days:
        held_at_call=pos is not None
        opening_cash=cash
        sold_today=None
        sold_shares=0.
        if pos and pos["signal"] and pos["signal"]<day:
            code=pos["code"]
            px,volume,source,reason=inputs.quote(day,code)
            adj=(inputs.adjusted[day].get(code) or {}).get("open")
            allowed=inputs.sell_open(day,code)
            remaining=pos["units"]*adj/px if not reason and adj else 0.
            cap=max(0.,volume*participation*(proxy_fraction if source=="proxy_0930" else 1.)) if not reason else 0.
            if reason or not allowed or remaining<=0:
                log(day,code,"sell",source,reason or "blocked",remaining,volume,0,px,cash)
            else:
                # Regular partial sales use whole board lots. The final remainder
                # can contain odd shares / total-return equivalent units after a corporate action.
                qty=remaining if remaining<=cap+1e-8 else math.floor(cap/100)*100
                if qty<=0:
                    log(day,code,"sell",source,"below_lot",remaining,volume,0,px,cash)
                else:
                    gross=qty*px
                    receipt=sell_cash(gross,code,day)
                    before=cash
                    cash+=receipt
                    pos["proceeds"]+=receipt
                    filled=qty>=remaining-1e-8
                    log(day,code,"sell",source,"complete" if filled else "partial",remaining,volume,qty,px,before)
                    sold_today,sold_shares=code,qty
                    if filled:
                        trades.append(dict(entry=pos["date"],exit=day,c=code,pnl=pos["proceeds"]-pos["cost"]))
                        pos=None
                    else:
                        pos["units"]-=gross/adj
        code=inputs.orders[name].get(day)
        if code:
            source="matched_0925" if day>=EXACT_FIRST else "proxy_0930"
            lot=inputs.lots[name].get((day,code))
            if pos:
                counts["buy_position_occupied"]+=1
            elif held_at_call and policy=="prefunded":
                log(day,code,"buy",source,"rotation_deferred",0,0,0,0,opening_cash)
            else:
                available=opening_cash if held_at_call and policy=="cash_only" else cash
                bid,wanted,status=pre_match_bid(inputs,day,code,available)
                px,volume,source,reason=inputs.quote(day,code)
                status=status or reason
                if not lot:
                    status="original_unfilled"
                elif not status and px>bid+1e-8:
                    status="price_exceeds_bid"
                cap=volume*participation*(proxy_fraction if source=="proxy_0930" else 1.) if not reason else 0.
                if sold_today==code:
                    cap=max(0.,cap-sold_shares)
                qty=min(wanted,max(0,math.floor(cap/100)*100)) if not status else 0
                if qty:
                    gross=qty*px
                    cost=buy_cash(gross,code,day)
                    cash-=cost
                    if cash<-.001:
                        raise ValueError("Auction budget exceeded")
                    pos=dict(code=code,date=day,units=gross/lot["entry_px"],signal=lot["exit_signal_date"],
                             cost=cost,proceeds=0.,mark=lot["entry_px"])
                    status="partial" if qty<wanted else "complete"
                log(day,code,"buy",source,status or ("insufficient_cash" if wanted<100 else "below_lot"),
                    wanted,volume,qty,px,available)
        if pos:
            close=(inputs.adjusted[day].get(pos["code"]) or {}).get("close")
            if close and np.isfinite(close) and close>0:
                pos["mark"]=close
        nav.append((cash+(pos["units"]*pos["mark"] if pos else 0.))/initial)
    periods={p:segment(nav,days,trades,lo,hi) for p,(lo,hi) in ma.PERIODS.items()}
    if exact_only:
        periods["train"]=segment(nav,days,trades,EXACT_FIRST,"20250630")
        periods["validation"]=segment(nav,days,trades,"20250701","20251231")
    else:
        periods["validation"]=periods["2025"]
    return dict(periods=periods,counts=dict(counts),open_end=int(pos is not None),
                open_value_end=(pos["units"]*pos["mark"] if pos else 0.),
                terminal_cash=cash,capital=initial,closed=len(trades))


def rank(accounts):
    base=accounts["control"]["periods"]
    ranking=[]
    for label,report in accounts.items():
        edge,win_edge=[],[]
        eligible=True
        for p in ("train","validation"):
            r,b=report["periods"][p],base[p]
            ret=math.log((100+r["net"])/(100+b["net"]))*244/r["sessions"]
            wr=(r["win"]-b["win"]) if r["win"] is not None and b["win"] is not None else -100.
            eligible &= r["n"]>=max(1,math.ceil(b["n"]*2/3)) and ret>=-1e-10 and wr>=-1e-10
            edge.append(ret)
            win_edge.append(wr)
        ranking.append(dict(profile=label,qualified=eligible,min_annualized_log_gain=min(edge),
                            min_win_edge_pp=min(win_edge)))
    return sorted(ranking,key=lambda r:(not r["qualified"],-r["min_annualized_log_gain"],-r["min_win_edge_pp"],r["profile"]))


def verify_journal(inputs,results):
    """Recompute the daily NAV and each round trip from recorded partial executions alone."""
    from collections import defaultdict
    journals=defaultdict(lambda:defaultdict(list))
    with gzip.open(OUT/"primary_attempts.csv.gz","rt",encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            if float(r["matched_raw_shares"])>0:
                journals[r["cash_policy"],r["profile"]][r["day"]].append(r)
    checked=0
    max_diff=0.
    for (policy,profile),book in journals.items():
        expected=results[f"hybrid_{policy}_1000000_0.05_0.25"]["accounts"][profile]
        initial=expected["capital"]
        cash=initial
        pos=None
        trades=[]
        curve=[]
        for d in inputs.days:
            for r in book[d]:
                code=r["code"]
                qty=float(r["matched_raw_shares"])
                value=qty*float(r["raw_match_price"])
                if qty>float(r["observed_market_volume"])*.05*(.25 if r["liquidity_source"]=="proxy_0930" else 1.)+.0001:
                    raise AssertionError("Matched quantity exceeds recorded market capacity")
                q=inputs.adjusted[d][code]
                if r["side"]=="buy":
                    if pos or qty%100!=0:
                        raise AssertionError("Buy violates single-position or board-lot rule")
                    cost=buy_cash(value,code,d)
                    pos=dict(c=code,d=d,units=value/q["open"],cost=cost,receipts=0.,mark=q["open"])
                    cash-=cost
                else:
                    if not pos or pos["d"]>=d or pos["c"]!=code:
                        raise AssertionError("Ineligible sale in fill journal")
                    receipt=sell_cash(value,code,d)
                    pos["receipts"]+=receipt
                    pos["units"]-=value/q["open"]
                    cash+=receipt
                    if r["result"]=="complete":
                        if abs(pos["units"]*q["open"])>.02:
                            raise AssertionError("Unclosed shares at reported exit")
                        trades.append(dict(exit=d,pnl=pos["receipts"]-pos["cost"]))
                        pos=None
                if abs(cash-float(r["cash_after"]))>.15 or cash<-.01:
                    raise AssertionError("Cash ledger mismatch")
            if pos:
                close=(inputs.adjusted[d].get(pos["c"]) or {}).get("close")
                if close and np.isfinite(close) and close>0:
                    pos["mark"]=close
            curve.append((cash+(pos["units"]*pos["mark"] if pos else 0))/initial)
        for p,(lo,hi) in ma.PERIODS.items():
            actual=segment(curve,inputs.days,trades,lo,hi)
            for k in ("win","wins","n","dd","net"):
                a,b=actual[k],expected["periods"][p][k]
                if a!=b:
                    if a is None or b is None or abs(a-b)>.0001:
                        raise AssertionError(f"Daily NAV reconstruction differs {policy}/{profile}/{p}/{k}")
                    max_diff=max(max_diff,abs(a-b))
        checked+=1
    if checked!=len(inputs.profiles)*3:
        raise ValueError("Incomplete primary fill journals")
    ma.f.save(OUT/"execution_verification.json",dict(primary_accounts=checked,periods_per_account=4,
              max_metric_error_pp=max_diff,checks=["cash","positive_budget","100-share buys","single position",
              "T+1","partial-sale reconciliation","capacity per fill","daily marked NAV","win counts"],
              source_journal=ma.digest(OUT/"primary_attempts.csv.gz")))


def champion_audit():
    """Compare implied original orders with the matching date/security's published auction turnover."""
    portfolio=ma.f.read(ma.ROOT/"reports/v7_factorial/extended_core/details/full_net.json")
    baseline=ma.f.read(ma.BASE)
    fee=fees.report_roundtrip_pct(baseline)
    side=math.sqrt(1-fee/100)
    accounts={"P01":(portfolio["trades"],portfolio["open_positions"]),
              "control":(baseline["trades"],baseline["open_positions"])}
    matches={}
    for file in EXACT.glob("*.parquet"):
        matches[file.stem]={r.ts_code:(r.price,r.vol,r.amount) for r in pd.read_parquet(file).itertuples()}
    output,overview=[],{}
    for label,(closed,opened) in accounts.items():
        cash=1_000_000.
        prior_sale=None
        rotations=0
        own=[]
        for lot in sorted([*closed,*opened],key=lambda r:r["d"]):
            entry=lot["d"]
            rotation=prior_sale==entry
            rotations+=int(rotation)
            entry_notional=cash*side
            legs=[("buy",entry,entry_notional)]
            if "x" in lot:
                sale=entry_notional*lot["exit_px"]/lot["entry_px"]
                legs.append(("sell",lot["x"],sale))
                cash=sale*side
                prior_sale=lot["x"]
            for direction,day,notional in legs:
                exact=matches.get(day,{}).get(lot["c"])
                px,volume,amount=exact if exact else (None,None,None)
                row=dict(profile=label,day=day,code=lot["c"],side=direction,
                         same_open_rotation=rotation if direction=="buy" else None,
                         original_theoretical_notional=notional,exact_auction_price=px,exact_auction_shares=volume,
                         exact_auction_amount=amount,theoretical_shares_at_match=notional/px if px else None,
                         order_to_entire_match_pct=100*notional/amount if amount else None,
                         five_pct_match_capacity_yuan=amount*.05 if amount else None)
                output.append(row)
                if amount:
                    own.append(row)
        overview[label]=dict(original_buys=len(closed)+len(opened),original_same_open_rotations=rotations,
                             buys_with_exact=sum(r["side"]=="buy" for r in own),
                             sells_with_exact=sum(r["side"]=="sell" for r in own),
                             above_entire_auction=sum(r["order_to_entire_match_pct"]>100 for r in own),
                             above_five_percent=sum(r["order_to_entire_match_pct"]>5 for r in own),
                             largest_buy=max((r for r in own if r["side"]=="buy"),key=lambda r:r["order_to_entire_match_pct"]),
                             largest_sell=max((r for r in own if r["side"]=="sell"),key=lambda r:r["order_to_entire_match_pct"]))
    save_csv(OUT/"original_orders_vs_true_auctions.csv",output)
    raw=ma.f.read(OUT/"results.json")["scenarios"]
    metrics={}
    for mode in ("hybrid","exact"):
        source=raw[f"{mode}_prefunded_1000000_0.05_0.25"]["accounts"]
        metrics[mode]={k:source[k] for k in accounts}
    august=[r.copy() for r in output if r["profile"]=="P01" and r["day"]=="20260811"]
    with PROXY.open("rb") as file:
        bars=pickle.load(file)["20260811"]
    for r in august:
        bar=bars.get(r["code"]) or {}
        r["bar_0930"]=bar
        r["notional_to_full_0930_bar_pct"]=100*r["original_theoretical_notional"]/bar["amt"] if bar.get("amt") else None
    ma.f.save(OUT/"champion_operability.json",dict(
        reported_initial_yuan=1_000_000.,original=overview,measured=metrics,
        august_11=august,
        source_auction_manifest=ma.digest(EXACT/"manifest.json"),source_results=ma.digest(OUT/"results.json")))


def run():
    data=Inputs()
    ma.f.save(OUT/"quality.json",data.quality)
    results,table={},[]
    scenarios=[(1_000_000.,p,.25,False) for p in (.01,.05,.10)]
    scenarios += [(n,.05,.25,False) for n in (100_000.,5_000_000.)]
    scenarios += [(1_000_000.,.05,f,False) for f in (.10,1.)]
    scenarios += [(1_000_000.,p,.25,True) for p in (.01,.05,.10)]
    with gzip.open(OUT/"primary_attempts.csv.gz","wt",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(("profile","cash_policy","day","code","side","liquidity_source","result","desired_raw_shares",
                    "observed_market_volume","matched_raw_shares","raw_match_price","available_before","cash_after"))
        for initial,part,fraction,exact in scenarios:
            for policy in ("prefunded","cash_only","netting"):
                label=f"{'exact' if exact else 'hybrid'}_{policy}_{initial:.0f}_{part:g}_{fraction:g}"
                accounts={k:replay(data,k,policy,part,fraction,initial,exact,
                                   writer=w if not exact and (initial,part,fraction)==(1e6,.05,.25) else None)
                          for k in data.profiles}
                rows=rank(accounts)
                results[label]=dict(ranking=rows,accounts=accounts)
                for idx,x in enumerate(rows,1):
                    r=accounts[x["profile"]]
                    line=dict(scenario=label,rank=idx,**x)
                    for p in ("train","validation","2025","2026","full"):
                        for metric in ("n","wins","win","net","dd"):
                            line[p+"_"+metric]=r["periods"][p][metric]
                    line.update(open_end=r["open_end"])
                    table.append(line)
    if data.bounds.missing:
        raise ValueError(f"Unresolved official limits: {sorted(data.bounds.missing)[:5]}")
    save_csv(OUT/"ranked_profiles.csv",table)
    verify_journal(data,results)
    ma.f.save(OUT/"results.json",dict(profiles=data.profiles,scenarios=results,
                                      quality=ma.digest(OUT/"quality.json")))
    champion_audit()
    print("Completed",len(results),"scenarios x",len(data.profiles),"profiles",flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action",choices=("fetch","run","champion"))
    args=ap.parse_args()
    if args.action=="fetch":
        fetch()
    elif args.action=="champion":
        champion_audit()
    else:
        run()
