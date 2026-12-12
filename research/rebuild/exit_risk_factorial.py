"""At frozen train_net entry orders, cross four dormant risk controls with the V7 exit grid.

Run: python -m research.rebuild.exit_risk_factorial
"""
import itertools
import json
import math
import pickle

import numpy as np

from config.fees import report_roundtrip_pct
from engine.v7_execution import PriceScale, sell_price
from engine.v7_limits import DailyPriceBounds
from engine.v7_universe import load_master, stock_name
from research.rebuild import exit_factorial as ex
from research.rebuild import v7_ma_exit as ma
from research.rebuild import v7_ma_joint as joint

OUT = ma.ROOT / "reports/v7_factorial/fixed_entry_risk"
LEVELS = dict(stop_loss=(0, 5, 10), take_profit=(0, 8, 15), trail_give=(0, 5, 10), max_hold=(0, 3, 6))
CONFIGS = list(itertools.product(*LEVELS.values()))


def risk_flags(close, entry, lock, levels=None):
    """levels 可传自定义阈值表（形如 LEVELS），用于在固定网格外做加密扫描。

    阈值 0 一律表示「该规则关闭」，靠 `if not threshold` 判断而不靠切片，
    这样调用方不必保证 0 排在首位。
    """
    levels = LEVELS if levels is None else levels
    high = np.fmax.accumulate(close)
    changes = (close/entry - 1)*100
    age = np.arange(len(close))
    for sl in levels["stop_loss"]:
        if not sl:
            continue
        yield ("stop_loss", sl), close <= entry*(1-sl/100)
    for tp in levels["take_profit"]:
        if not tp:
            continue
        yield ("take_profit", tp), (changes >= tp) & ~lock
    for tr in levels["trail_give"]:
        if not tr:
            continue
        yield ("trail_give", tr), (close <= high*(1-tr/100) + 1e-12) & ~lock
    for hold in levels["max_hold"]:
        if not hold:
            continue
        yield ("max_hold", hold), (age >= hold) & ~lock


def risk_tables(grid, market):
    n = len(grid.days)
    with ma.panel_path().open("rb") as f:
        panel = pickle.load(f)
    params = ma.f.read(ma.BASE)["meta"]["params"]
    prior = [panel["sentiment"].get(grid.days[max(0, i-1)], -1) for i in range(n)]
    lock = (panel["index"] >= panel["index_ma"]) & (np.array(prior) > params["sent_hold"])
    bounds = DailyPriceBounds(grid.days[0], grid.days[-1])
    scale = PriceScale(ma.MARKET, ma.ROOT / "data/adj/adj_factor.pkl")
    master = load_master(grid.days[-1])
    shape = (len(CONFIGS), len(grid.source))
    signal = np.full(shape, n, np.int32)
    departure = signal.copy()
    sell_px = np.full(shape, np.nan)
    for col, lot in enumerate(grid.source):
        code, start = lot["c"], grid.entry_days[col]
        states = {}
        for atom, flags in risk_flags(grid.closes[code][start:], lot["entry_px"], lock[start:]):
            hits = np.flatnonzero(flags)
            states[atom] = start + hits[0] if len(hits) else n
        for k, cfg in enumerate(CONFIGS):
            signal[k, col] = min((states[(r,v)] for r, v in zip(LEVELS, cfg) if v), default=n)
        for day in np.unique(signal[:, col]):
            for j in range(day + 1, n):
                date = grid.days[j]
                q = bounds.quote(code, date, market[date].get(code))
                px = sell_price(q, code=code, date=date, name=stock_name(master, code, date),
                                scale=scale(code, date))
                if px is not None:
                    same = signal[:, col] == day
                    departure[same, col], sell_px[same, col] = j, px
                    break
    if bounds.missing:
        raise ValueError(f"Missing official price bounds {sorted(bounds.missing)[:10]}")
    return signal, departure, sell_px


def account_batch(grid, sequence, day, price, fee):
    """All columns are independent lots. Each row owns exactly one cash account."""
    totals = np.zeros((len(day), 3, 3))
    release = np.zeros(len(day), np.int32)
    factor = 1-fee/100
    for k in sequence:
        entry = grid.entry_days[k]
        taking = np.flatnonzero(release <= entry)
        if not len(taking):
            continue
        sell = day[taking, k]
        release[taking] = sell
        closed_net = price[taking, k] / grid.entry_px[k] * factor
        for ci, cut in enumerate(grid.cuts):
            if entry > cut:
                continue
            done = sell <= cut
            booked = taking[done]
            totals[booked, ci, 0] += np.log(closed_net[done])
            totals[booked, ci, 1] += 1
            totals[booked, ci, 2] += closed_net[done] > 1
            marked = grid.mark_px[ci, k] / grid.entry_px[k] * math.sqrt(factor)
            totals[taking[~done], ci, 0] += math.log(marked)
    return np.concatenate((totals[:, :1], np.diff(totals, axis=1), totals[:, -1:]), axis=1)


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    params = ma.f.read(ma.BASE)
    fee = report_roundtrip_pct(params)
    manifest = ma.f.read(ma.TAPE.parent / "orders.json")
    if manifest["tape_sha256"] != ma.digest(ma.TAPE):
        raise ValueError("Entry orders and source tape differ")
    orders = list(map(tuple, manifest["orders"]["base__any__any"]))
    with ma.MARKET.open("rb") as f:
        market = pickle.load(f)
    g = ex.ExitGrid(market=market, keys=orders)
    if not all(orders[k][0] < orders[k+1][0] for k in range(len(orders)-1)):
        raise ValueError("Expected at most one first choice per trading day")
    sequence = [g.row_for_key[key] for key in orders if key in g.row_for_key]
    risk_signal, risk_day, risk_px = risk_tables(g, market)
    del market
    ordinary = list(g.specs)
    collected = [g._outcomes(name)[1:] for name in ordinary]
    base_signal, base_day, base_px = [np.array(v) for v in zip(*collected)]
    results = []
    for ri in range(len(CONFIGS)):
        early = risk_signal[ri] < base_signal
        results.append(account_batch(g, sequence, np.where(early, risk_day[ri], base_day),
                                     np.where(early, risk_px[ri], base_px), fee))
    results = np.array(results)
    np.savez_compressed(OUT/"scores.npz", scores=results, regular_profiles=ordinary, risk_configs=CONFIGS,
                        periods=joint.FIELDS, metrics=["net_log_return", "closed", "wins"])
    base_idx = (0, ordinary.index(g.baseline))
    ret = 100*np.expm1(results[:, :, :, 0])
    count = results[:, :, :, 1]
    wins = np.divide(100*results[:, :, :, 2], count, where=count>0, out=np.full_like(count,np.nan))
    # Round at the same precision as the score table for the eligibility/ranking comparisons.
    ret, wins = np.round(ret, 5), np.round(wins, 5)
    base_r, base_w, base_n = ret[base_idx], wins[base_idx], count[base_idx]
    enough = count >= np.ceil(2*base_n/3)
    valid = np.all((ret[:, :, :2] >= base_r[:2]) & (wins[:, :, :2] >= base_w[:2]) & enough[:, :, :2], axis=2)
    length = np.array([g.cuts[0]+1, g.cuts[1]-g.cuts[0]])
    gain = np.min(np.log((100+ret[:, :, :2])/(100+base_r[:2]))*244/length, axis=2)
    gain_w = np.min(wins[:, :, :2]-base_w[:2], axis=2)

    def best(mask, primary, second):
        indices = np.flatnonzero(mask)
        idx = indices[np.lexsort((indices, -second.ravel()[indices], -primary.ravel()[indices]))[0]]
        return tuple(map(int, np.unravel_index(idx, mask.shape)))

    roles = {"baseline": base_idx, "chronological": best(valid, gain, gain_w),
             "full_net_min91": best(enough[:, :, -1], ret[:, :, -1], wins[:, :, -1]),
             "full_win_min91": best(enough[:, :, -1], wins[:, :, -1], ret[:, :, -1])}
    base_only = np.zeros_like(valid)
    base_only[:, base_idx[1]] = True
    roles["risk_on_baseline_chronological"] = best(base_only & valid, gain, gain_w)
    roles["risk_on_baseline_full_net_min91"] = best(base_only & enough[:, :, -1], ret[:, :, -1], wins[:, :, -1])
    roles["risk_on_baseline_full_win_min91"] = best(base_only & enough[:, :, -1], wins[:, :, -1], ret[:, :, -1])

    checks = {}
    for name, (ri, oi) in roles.items():
        lots = g.lots(ordinary[oi])
        for key, idx in g.row_for_key.items():
            if risk_signal[ri, idx] >= base_signal[oi, idx]:
                continue
            sig = int(risk_signal[ri, idx])
            lot = g.source[idx].copy()
            lot.update(exit_signal_date=g.days[sig], exit_rules=["research_exit"])
            sell = int(risk_day[ri, idx])
            if sell == len(g.days):
                lot.pop("rr")
                lot.update(mark_date=g.days[g.last_mark[idx]], mark_px=g.mark_px[-1, idx])
            else:
                px = float(risk_px[ri, idx])
                lot.update(x=g.days[sell], exit_time="09:30", exit_px=px, weight=1.,
                           ret=round((px/lot["entry_px"]-1)*100, 3), why="持仓风控")
            lots[key] = lot
        closed, opened = ma.f.replay(orders, lots)
        nav = joint.build_nav(closed, g.marks, open_positions=opened, cost_pct=fee,
                              start=g.days[0], end=g.days[-1], curve_decimals=None)
        periods = ma.f.periods(nav, closed, fee, ma.PERIODS)
        scoring = joint.profile(results[ri, oi])
        for p in joint.FIELDS:
            for metric in ("n", "net", "win"):
                a, b = periods[p][metric], scoring[p][metric]
                if a != b and (a is None or b is None or abs(a-b)>0.00012):
                    raise ValueError(f"Replay differs for {name}/{p}/{metric}: {a} != {b}")
        if name == "baseline" and (closed, opened) != (params["trades"], params["open_positions"]):
            raise ValueError("Baseline differs from frozen account")
        checks[name] = dict(ordinary=ordinary[oi], risk=dict(zip(LEVELS,CONFIGS[ri])), periods=periods,
                            open_at_end=len(opened))
    summary = dict(buy="base__any__any", order_count=len(orders), filled_candidates=len(sequence),
                   source_tape=manifest["tape_sha256"], market_sha=ma.MARKET_SHA, levels=LEVELS,
                   num_configs=int(valid.size), num_qualified=int(valid.sum()), fee_pct=fee,
                   risk_on_baseline_double_better_full=int(np.sum((ret[:,base_idx[1],-1]>base_r[-1]) &
                                                         (wins[:,base_idx[1],-1]>base_w[-1]))),
                   roles=checks)
    ma.f.save(OUT/"summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    run()
