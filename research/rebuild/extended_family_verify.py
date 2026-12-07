"""Independent chronological trade and daily-NAV replay for selected family/risk accounts."""
import math
import pickle

import numpy as np

from config.fees import report_roundtrip_pct
from engine.v7_execution import PriceScale, sell_price
from engine.v7_limits import DailyPriceBounds
from engine.v7_universe import load_master, stock_name
from research.rebuild import extended_family_scan as family
from research.rebuild import factorial_detail as detail
from research.rebuild import factorial_scan as scan
from research.rebuild import v7_frontier_diagnostics as diagnostics
from research.rebuild import v7_ma_exit as ma


def verify():
    design = ma.f.read(family.OUT / "design.json")
    results = ma.f.read(family.OUT / "summary.json")
    ids, matrix, aliases, underlying, weights, grid, control = scan.read_book("families")
    by_id = {v: k for k, v in ids.items()}
    buy_index = {name: i for i, names in enumerate(aliases) for name in names}
    labels = detail.family_labels()
    fee = report_roundtrip_pct(ma.f.read(ma.BASE))
    with ma.MARKET.open("rb") as f:
        market = pickle.load(f)
    with ma.panel_path().open("rb") as f:
        panel = pickle.load(f)
    params = ma.f.read(ma.BASE)["meta"]["params"]
    prior = [panel["sentiment"].get(grid.days[max(0,i-1)],-1) for i in range(len(grid.days))]
    lock = (panel["index"] >= panel["index_ma"]) & (np.array(prior) > params["sent_hold"])
    bounds = DailyPriceBounds(grid.days[0],grid.days[-1])
    scale = PriceScale(ma.MARKET, ma.ROOT / "data/adj/adj_factor.pkl")
    master = load_master(grid.days[-1])
    roles = {"control": dict(buy=control, sell=grid.baseline, risk_index=0, **results["baseline"]),
             **results["selected"]}
    dest = family.OUT / "details"
    dest.mkdir(exist_ok=True)
    output = {}
    start = int(grid.cuts[1])+1
    draws = diagnostics.sampled_days(len(grid.days)-start)
    for role,cfg in roles.items():
        buy,sell,r = cfg["buy"],cfg["sell"],cfg["risk_index"]
        conf = dict(zip(design["levels"],design["risks"][r]))
        row = matrix[buy_index[buy]]
        tickets = [(by_id[int(underlying[v])],float(weights[v])) for v in row if v]
        regular = grid.lots(sell, {key for key, _ in tickets})
        priced = {}

        def outcome(key):
            if key in priced:
                return priced[key]
            t = regular[key].copy()
            day, code = key
            i = grid.index[day]
            reg = grid.index[t["exit_signal_date"]] if t["exit_signal_date"] else len(grid.days)
            # Evaluate each daily close from entry until the first eligible exit.
            peak = -math.inf
            for j in range(i, min(reg + 1, len(grid.days))):
                px = grid.closes[code][j]
                if np.isfinite(px):
                    peak = max(peak,px)
                gain = (px/t["entry_px"]-1)*100
                hits = []
                if conf["stop_loss"] and px <= t["entry_px"]*(1-conf["stop_loss"]/100):
                    hits.append("stop_loss")
                if not lock[j]:
                    if conf["take_profit"] and gain >= conf["take_profit"]:
                        hits.append("take_profit")
                    if conf["trail_give"] and px < peak*(1-conf["trail_give"]/100):
                        hits.append("trail_give")
                    if conf["max_hold"] and j-i >= conf["max_hold"]:
                        hits.append("max_hold")
                if not hits:
                    continue
                t["exit_signal_date"] = grid.days[j]
                t["exit_rules"] = (t["exit_rules"] if reg == j else []) + hits
                for qday in grid.days[j+1:]:
                    q = bounds.quote(code, qday, market[qday].get(code))
                    price = sell_price(q, code=code, date=qday, name=stock_name(master,code,qday),
                                       scale=scale(code,qday))
                    if price is not None:
                        t.update(x=qday, exit_px=price, exit_time="09:30",
                                 ret=round((price/t["entry_px"]-1)*100,3), why="收盘卖点")
                        t.pop("mark_date",None)
                        t.pop("mark_px",None)
                        break
                break
            priced[key] = t
            return t

        def account(same_open):
            closed, opened = [], []
            available = ""
            for key,weight in tickets:
                day,_ = key
                if day < available or (not same_open and day == available) or key not in regular:
                    continue
                t = dict(outcome(key),weight=weight)
                if "x" not in t:
                    opened.append(t)
                    break
                if not day <= t["exit_signal_date"] < t["x"]:
                    raise ValueError(f"Impossible fill: {t}")
                available = t["x"]
                closed.append(t)
            return closed,opened

        closed,opened = account(True)
        detail.annotate_families(buy,closed,opened,labels)
        curve,wins,n = detail.daily_account(grid.days,grid.closes,closed,opened,fee)
        spans = detail.segments(grid.days,curve,wins,n,grid.cuts)
        for p,record in spans.items():
            for metric in ("net","win","wins","n"):
                actual, expected = record[metric], cfg[p][metric]
                if actual != expected and not (actual is not None and expected is not None
                                               and math.isclose(actual,expected,abs_tol=.00002)):
                    raise ValueError(f"{role} {p} {metric} independent replay {actual} != {expected}")
        stats = (np.diff(np.log(np.r_[1,curve]))[start:],wins[start:],n[start:])
        if role == "control":
            base = stats
        more_cost = detail.daily_account(grid.days,grid.closes,closed,opened,fee+.2)
        delayed = detail.daily_account(grid.days,grid.closes,*account(False),fee)
        factors = sorted(1 + t["weight"]*(t["exit_px"]/t["entry_px"]*(1-fee/100)-1) for t in closed)
        output[role] = dict(buy=buy,sell=sell,risk=conf,risk_index=r,periods=spans,open_end=len(opened),
                            half_allocation=sum(t["weight"] == .5 for t in [*closed,*opened]),
                            paired_2026=diagnostics.compare(base,stats,draws),
                            stress={"plus_0_2pp": detail.segments(grid.days,*more_cost,grid.cuts),
                                    "no_same_open_rotation": detail.segments(grid.days,*delayed,grid.cuts)},
                            drop_best_closed={str(k): round(100*(math.prod(factors[:-k])-1),4)
                                              for k in (1,3,5,10) if len(factors)>k})
        ma.f.save(dest/(role+".json"),dict(**output[role],days=grid.days,net_nav=curve.tolist(),
                                          trades=closed,open_positions=opened))
    if bounds.missing:
        raise ValueError(f"Missing opening price boundaries: {bounds.missing}")
    ma.f.save(family.OUT/"verification.json",dict(paths_sha256=design["paths_sha256"],result=output))
    print(f"Verified {len(output)} family/risk accounts",flush=True)
