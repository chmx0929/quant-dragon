"""Compare overlapping grids and independently replay selected expanded-grid accounts."""
import argparse
import csv
import math
import pickle

import numpy as np

from config.fees import report_roundtrip_pct
from engine.v7_execution import PriceScale, sell_price
from engine.v7_exit import ExitState, prior_stock_ma, quote_price, regular_triggers
from engine.v7_limits import DailyPriceBounds
from engine.v7_universe import load_master, stock_name
from research.rebuild import exit_factorial as ex
from research.rebuild import exit_risk_factorial as risk
from research.rebuild import extended_factorial_scan as full
from research.rebuild import factorial_results as results
from research.rebuild import factorial_scan as scan
from research.rebuild import v7_ma_exit as ma
from research.rebuild import v7_ma_joint as joint


def parity():
    study = full.Study()
    old = np.load(scan.OUT/"core/scores.npy",mmap_mode="r")
    small = np.load(risk.OUT/"scores.npz")["scores"]
    buyers = [study.control, *np.random.default_rng(20261207).choice(len(study.aliases), 63, replace=False)]
    buyers = np.unique(buyers)
    schedules = np.ascontiguousarray(study.next[buyers])
    n = len(buyers)
    checked = 0
    tested_reducer = 0
    # Every no-risk sale profile on 64 buy schedules; every risk config on 32
    # previously calculated regular-exit profiles at the frozen control buys.
    jobs = [(0,np.arange(len(study.ordinary)),schedules)] + [
        (ri, np.linspace(0,len(study.ordinary)-1,32,dtype=int),study.next[study.control:study.control+1])
        for ri in range(1,len(study.risk))]
    for ri,ordinary,matrix in jobs:
        for batch in range(0,len(ordinary),16):
            sel = ordinary[batch:batch+16]
            ids = study.classes[ri,sel]
            dep,logs,packed=study.block(ids)
            won=((packed>>30)!=0).astype(np.uint8)
            phase=np.searchsorted(study.cuts,dep).astype(np.uint8)
            table=np.zeros((len(sel),len(matrix)),scan.SCORE)
            scan.replay_block(matrix,dep,logs,phase,won,table)
            if ri == 0:
                ref=old[np.ix_(sel,buyers)]
                if (not np.allclose(ref["log_nav"],table["log_nav"],atol=1e-12,rtol=0)
                        or not np.array_equal(ref["n"],table["n"])
                        or not np.array_equal(ref["wins"],table["wins"])):
                    raise ValueError("Original core grid differs")
                checked += len(sel)*n
                if batch % 160 == 0:
                    compare_reducers(study, schedules, dep, logs, packed, table, study.buymult[buyers])
                    tested_reducer += len(sel)*n
            else:
                ref=small[ri,sel,:3,:]
                observed=table[:,0]
                if (not np.allclose(ref[:,:,0].cumsum(axis=1),observed["log_nav"],atol=1e-12,rtol=0)
                        or not np.array_equal(ref[:,:,1],observed["n"])
                        or not np.array_equal(ref[:,:,2],observed["wins"])):
                    raise ValueError("Fixed-entry risk grid differs")
                checked += len(sel)
    receipt = dict(checked=checked, reducer_comparisons=tested_reducer,
                   zero_risk_buys=n, zero_risk_exit_profiles=len(study.ordinary),
                   fixed_entry_additional_risk_profiles=80, regular_profiles_per_risk=32, tolerance=1e-12,
                   source_paths=study.design["paths_sha256"], score_script=ma.digest(full.__file__),
                   path_script=ma.digest(full.paths.__file__), risk_script=ma.digest(risk.__file__),
                   entry_source=ma.digest(scan.entry.OUT/"manifest.json"))
    ma.f.save(full.OUT/"parity.json",receipt)
    print(receipt,flush=True)


def compare_reducers(study,schedules,dep,logs,packed,table,mult):
    n_threads=2
    size=int(table["n"].sum(axis=2).max())+1
    sentinel=np.iinfo(np.int64).max
    frontier=np.full((size,size),-np.inf)
    ids=np.full((size,size),-1,dtype=np.int64)
    leaders=np.full((6,2),-1,np.int64)
    criteria=np.full((6,2),-np.inf)
    counters=np.zeros(5,np.int64)
    lengths=(study.cuts[0]+1,study.cuts[1]-study.cuts[0])
    results.process(table,study.base,lengths,mult,leaders,criteria,frontier,ids,counters)
    counts=np.zeros((n_threads,5),np.int64)
    new_leaders=np.full((n_threads,6),sentinel,np.int64)
    new_criteria=np.full((n_threads,6,2),-np.inf)
    new_front=np.full((n_threads,size,size),-np.inf)
    new_ids=np.full((n_threads,size,size),sentinel,np.int64)
    full.stream(schedules,dep,logs,packed,0,np.ones(len(dep),np.int64),mult,study.base_numbers,
                counts,new_leaders,new_criteria,new_front,new_ids)
    if (not np.array_equal(counters,counts.sum(axis=0))
            or not np.allclose(frontier,new_front.max(axis=0),atol=1e-12,rtol=0)):
        raise ValueError("Streamed counts or Pareto cells differ from materialized score table")
    for i,(s,b) in enumerate(leaders):
        pos=sorted(range(n_threads),key=lambda t:(-new_criteria[t,i,0],-new_criteria[t,i,1],new_leaders[t,i]))[0]
        coord=new_leaders[pos,i]
        if ((s<0)!=(coord==sentinel)
                or not np.allclose(new_criteria[pos,i],criteria[i],atol=1e-12,rtol=0)):
            raise ValueError(f"Independent streamed leader criteria differ for {i}")


def simulate(orders, source, market, panel, name, controls, bounds, scale, master):
    """Walk forward from each entry using regular_triggers, date-specific bars and open matching."""
    policy=ex.OfficialExit(name)
    days=panel["days"]
    n=len(days)
    day_index={d:i for i,d in enumerate(days)}
    prices={}
    lots={}
    for key in orders:
        trade=source.get(key)
        if trade is None:
            continue
        entry_day,code=key
        sec=trade["sector"]
        if code not in prices:
            bars=[market[d].get(code) or {} for d in days]
            raw=np.array([b.get("close") for b in bars],dtype=float)
            amount=np.array([float(b.get("amount") or np.nan)*1000 for b in bars])
            prices[code]=bars,raw,np.array([quote_price(b) for b in bars]),amount
        bars,raw,closes,amount=prices[code]
        start=day_index[entry_day]
        entry=trade["entry_px"]
        peak=-np.inf
        result={k:trade[k] for k in ("c","d","t","entry_px","sector")}
        result.update(exit_rules=[],exit_signal_date=None)
        for i in range(start,n):
            date=days[i]
            if result["exit_signal_date"] is not None:
                px=sell_price(bounds.quote(code,date,bars[i]),code=code,date=date,
                              name=stock_name(master,code,date),scale=scale(code,date))
                if px is None:
                    continue
                hits=result["exit_rules"]
                reason=("大盘破MA7" if "market_break" in hits else
                        "止损" if "stop_loss" in hits else policy.reason(hits))
                result.update(x=date,exit_px=px,exit_time="09:30",weight=1.,rr=trade.get("rr"),
                              ret=round((px/entry-1)*100,3),why=reason)
                break
            c=closes[i]
            sample=amount[max(0,i-5):i]
            finite=sample[np.isfinite(sample)]
            st=ExitState(code=code,sector=sec,close=c,pct=(bars[i].get("pct_chg") if np.isfinite(c) else None),
                         stock_exit_ma=prior_stock_ma(closes[max(0,i-5):i],5),stock_exit_ma_period=5,
                         amt=amount[i],vma5=finite.mean() if len(finite) and i>=5 else None,
                         sec_weak=panel["sec_weak"][sec][i] if sec in panel["sec_weak"] else 0,
                         sec_ret=panel["sec_ret"][sec][i] if sec in panel["sec_ret"] else None,
                         sec_dump=panel["sec_dump"][sec][i] if sec in panel["sec_dump"] else False)
            common=[r for r,_ in regular_triggers(st,vol_mult=1.5,weak_days=policy.required_overrides["sec_weak_days"],
                                                drop_pct=-2.5,ma_valid_need=7)]
            market_hit=bool(panel["index"][i]<panel["index_ma"][i])
            lag=panel["sentiment"].get(days[max(0,i-1)], -1)
            hold=bool(panel["index"][i]>=panel["index_ma"][i] and lag>95)
            triggers=policy.decide(i,code,sec,raw,panel["sec_close"].get(sec),common,market_hit,hold)
            close=raw[i]
            if np.isfinite(close):
                peak=max(peak,close)
            sl,tp,trail,timeout=[controls[r] for r in risk.LEVELS]
            if sl and close<=entry*(1-sl/100):
                triggers.append("stop_loss")
            if not hold:
                if tp and (close/entry-1)*100>=tp:
                    triggers.append("take_profit")
                if trail and close<peak*(1-trail/100):
                    triggers.append("trail_give")
                if timeout and i-start>=timeout:
                    triggers.append("max_hold")
            if triggers:
                result.update(exit_signal_date=date,exit_rules=triggers)
        if "x" not in result:
            valid=np.flatnonzero(np.isfinite(raw[start:]) & (raw[start:]>0))
            result.update(mark_date=days[start+valid[-1]] if len(valid) else entry_day,
                          mark_px=float(raw[start+valid[-1]]) if len(valid) else entry)
        lots[key]=result
    return lots


def pareto_accounts():
    study=full.Study()
    selected={}
    with (full.OUT/"pareto.csv").open(encoding="utf-8-sig",newline="") as f:
        for idx,record in enumerate(csv.DictReader(f),1):
            buy,sell,ri=record["buy"],record["sell"],int(record["risk_index"])
            b=next(i for i,names in enumerate(study.aliases) if buy in names)
            s=study.classes[ri,study.design["ordinary"].index(sell)]
            item=study.item(int(s)*len(study.aliases)+b)
            r=item["full"]
            if (r["n"]!=int(record["n"]) or r["wins"]!=int(record["wins"])
                    or abs(r["win"]-float(record["win"]))>0.00001
                    or abs(r["net"]-float(record["net_pct"]))>0.00001):
                raise ValueError(f"Pareto score differs from its original coordinates at row {idx}")
            item.update(buy=buy,sell=sell,risk_index=ri,risk=dict(zip(risk.LEVELS,risk.CONFIGS[ri])))
            selected[str(idx)]=item
    return selected


def frontier_line(idx, item, detail):
    row=dict(序号=idx,买点配置=item["buy"],卖点配置=item["sell"],风控编号=item["risk_index"])
    labels=dict(no_stock_ma28="个股高于MA28",no_concept="概念多头",no_sector_align="行业多头",
                no_sector_ret5="行业五日强度",no_tail="尾盘涨幅",no_limit="涨停家数",no_sent="情绪",
                no_turnover_cap="换手倍数上限")
    buy=scan.entry.decode_profile(item["buy"])
    row["关闭的买点门槛"]="、".join(labels[r] for r in buy["disabled"]) or "无"
    row["突破涨幅门槛%"]=buy["params"]["pct_b"]
    row["成交额相对前五日均额门槛倍数"]=buy["params"]["vol_b"]
    row["最低成交额亿元"]=buy["params"]["min_amt"]/1e8
    for scope,label in (("stock","买点个股均线"),("industry","买点行业均线")):
        state=buy[scope].split("_")
        row[label]=("不限" if state==["any"] else "/".join(state[1:])+
                    {"bull":"多头","bear":"空头","nonbear":"非空头"}[state[0]])
    names=dict(market_break="大盘破MA7",stock_break_ma5="个股破MA5",stock_dump="个股放量跌",
               sector_weak="行业连弱2日",sector_weak_3="行业连弱3日",sector_dump="行业放量跌",
               sector_drop="行业单日跌逾2.5%")
    for scope,atoms in ex.ALIGN.items():
        for atom,(window,kind) in atoms.items():
            names[atom]=("个股" if scope=="stock" else "行业")+"/".join(map(str,window))+(
                "空头排列" if kind=="bear" else "多头失序")
    row["启用的普通及均线卖点"]="、".join(names[k] for k in ex.profiles()[item["sell"]]) or "无"
    for atom,label in zip(risk.LEVELS,("收盘止损%","收盘止盈%","移动回撤%","最长持仓日")):
        row[label]=item["risk"][atom]
    for p,label in (("full","全期"),("train","2022至2024"),("2025","2025"),("2026","2026截至12月4日")):
        for metric,suffix in (("n","平仓笔数"),("wins","净盈利笔数"),("win","净胜率%"),("net","净收益率%"),
                              ("dd","最大回撤%")):
            row[label+suffix]=detail["periods"][p][metric]
    row["1%均额上限全期净收益率%"]=detail["capacity_scenarios"]["1pct"]["periods"]["full"]["net"]
    row["5%均额上限全期净收益率%"]=detail["capacity_scenarios"]["5pct"]["periods"]["full"]["net"]
    return row


def verify_selected(pareto=False):
    selected=pareto_accounts() if pareto else ma.f.read(full.OUT/"summary.json")["selected"]
    baseline=ma.f.read(ma.BASE)
    fee=report_roundtrip_pct(baseline)
    tape=ma.f.read(ma.TAPE)
    source={(r["d"],r["c"]):r for r in tape["closed"]+tape["open"]}
    turnover={(r["buy_day"],r["code"]):r["mean_amount"] for r in tape["rows"]}
    for row in tape["rows"]:
        trade=source.get((row["buy_day"],row["code"]))
        if trade is not None:
            trade.setdefault("rr",row.get("rr"))
    with ma.panel_path().open("rb") as f:
        panel=pickle.load(f)
    ids,matrix,aliases=scan.entry.load_entries()
    orders={}
    for r in selected.values():
        buy=r["buy"]
        num=next(i for i,v in enumerate(aliases) if buy in v)
        keys={v:k for k,v in ids.items()}
        orders[buy]=[keys[x] for x in matrix[num] if x]
    del matrix,aliases
    with ma.MARKET.open("rb") as f:
        market=pickle.load(f)
    bounds=DailyPriceBounds(panel["days"][0],panel["days"][-1])
    scale=PriceScale(ma.MARKET,ma.ROOT/"data/adj/adj_factor.pkl")
    master=load_master(panel["days"][-1])
    results={}
    lines=[]
    for role,row in selected.items():
        schedule=orders[row["buy"]]
        lots=simulate(schedule,source,market,panel,row["sell"],row["risk"],bounds,scale,master)
        detail=joint.detail(schedule,lots,market,fee,baseline,ma.PERIODS)
        detail["capacity"]=capacity(detail["trades"],detail["open_positions"],turnover,fee)
        detail["capacity_scenarios"]=capacity_scenarios(detail["trades"],detail["open_positions"],
                                                       turnover,fee,market,panel["days"],detail["periods"])
        for p in joint.FIELDS:
            for k in ("net","n","wins","win"):
                a,b=row[p][k],detail["periods"][p][k]
                if a!=b and (a is None or b is None or not math.isclose(a,b,rel_tol=0,abs_tol=0.00012)):
                    raise ValueError(f"{role}/{p}/{k} differs: {a} versus {b}")
        if pareto:
            lines.append(frontier_line(role,row,detail))
        else:
            ma.f.save(full.OUT/"details"/(role+".json"),detail)
        results[role]=dict(periods=detail["periods"],checked_independent_lots=len(lots),stress=detail["stress"],
                           capacity=detail["capacity"],capacity_scenarios=detail["capacity_scenarios"])
        print(role,"OK",flush=True)
    if bounds.missing:
        raise ValueError(f"Missing official prices {bounds.missing}")
    if pareto:
        path=full.OUT/"pareto_periods.csv"
        tmp=path.with_suffix(".tmp")
        with tmp.open("w",newline="",encoding="utf-8-sig") as f:
            writer=csv.DictWriter(f,fieldnames=list(lines[0]))
            writer.writeheader()
            writer.writerows(lines)
        tmp.replace(path)
        return
    base_capacity=capacity(baseline["trades"],baseline["open_positions"],turnover,fee)
    base_nav=joint.build_nav(baseline["trades"],market,open_positions=baseline["open_positions"],cost_pct=fee,
                             start=panel["days"][0],end=panel["days"][-1],curve_decimals=None)
    base_periods=ma.f.periods(base_nav,baseline["trades"],fee,ma.PERIODS)
    base_stress=capacity_scenarios(baseline["trades"],baseline["open_positions"],turnover,fee,
                                   market,panel["days"],base_periods)
    ma.f.save(full.OUT/"verification.json",dict(results=results,summary_sha=ma.digest(full.OUT/"summary.json"),
                                               baseline_capacity=base_capacity,baseline_capacity_scenarios=base_stress,
                                               missing_price_bounds=[],fee_pct=fee))


def capacity(closed,opened,turnover,fee):
    """Approximate entry notional / previous five-day mean turnover at the archived 1M reference."""
    cash=1_000_000.
    percentages=[]
    keys=[]
    for lot in sorted([*closed,*opened],key=lambda r:r["d"]):
        key=lot["d"],lot["c"]
        weight=lot.get("weight",.5 if lot.get("t")=="A" else 1.)
        avg=turnover[key]
        if avg and avg>0:
            percentages.append(100*cash*weight*math.sqrt(1-fee/100)/avg)
            keys.append(key)
        if "x" in lot:
            cash*=1+weight*(lot["exit_px"]/lot["entry_px"]*(1-fee/100)-1)
    return dict(initial_yuan=1_000_000,known=len(keys),total=len(closed)+len(opened),
                p90_pct=float(np.percentile(percentages,90)) if keys else None,
                max_pct=max(percentages,default=None),
                max_order=keys[int(np.argmax(percentages))] if keys else None,
                above_five_pct=sum(x>5 for x in percentages),above_ten_pct=sum(x>10 for x in percentages))


def capacity_scenarios(closed,opened,turnover,fee,market,days,original_periods):
    """Cash unspent by the turnover cap remains in the one-position account at zero interest."""
    entries={r["d"]:r for r in [*closed,*opened]}
    exits={r["x"]:r for r in closed}
    side=math.sqrt(1-fee/100)
    result={}
    for cap in (math.inf,.01,.05):
        cash=1_000_000.
        shares=0.
        mark=0.
        code=None
        nav=[]
        clipped=0
        for day in days:
            if day in exits:
                lot=exits[day]
                if lot["c"]!=code:
                    raise ValueError("Capacity replay sells an unheld security")
                cash+=shares*lot["exit_px"]*side
                code,shares=None,0.
            if day in entries:
                lot=entries[day]
                if code is not None:
                    raise ValueError("Capacity replay exceeds single-position limit")
                code=lot["c"]
                desired=cash*lot.get("weight",.5 if lot.get("t")=="A" else 1.)
                budget=min(desired,turnover[day,code]*cap/side)
                clipped+=int(budget<desired)
                shares=budget*side/lot["entry_px"]
                cash-=budget
                mark=lot["entry_px"]
            if code:
                quote=(market[day].get(code) or {}).get("close")
                if quote and np.isfinite(quote) and quote>0:
                    mark=quote
            nav.append((cash+shares*mark)/1_000_000)
        periods=ma.f.periods(dict(days=days,net_nav=nav),closed,fee,ma.PERIODS)
        if math.isinf(cap):
            if periods!=original_periods:
                raise ValueError("Unlimited capacity replay differs from original NAV")
        else:
            result[f"{int(100*cap)}pct"]=dict(clipped_entries=clipped,periods=periods)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group",choices=("parity","selected","pareto"))
    args=parser.parse_args()
    if args.group=="parity":
        full.set_num_threads(2)
        parity()
    else:
        verify_selected(pareto=args.group=="pareto")
