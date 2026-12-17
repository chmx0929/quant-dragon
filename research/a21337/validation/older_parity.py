"""Use the original dated quote files to audit earlier decisions and quote history length.

This replay includes suspended securities and historical delistings. File coverage
checks for today's national market size must not discard a smaller early market.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from time import perf_counter

import numpy as np
import pandas as pd
from numba import set_num_threads

from research.p01.business_grid.discovery import prior_input as earlier
from ..tuned2026 import model as fixed
from . import baseline as b, distant_panel, distant_risk, exact_inputs
from .data import OUT, tape, put, END, digest


def sources():
    p, _ = earlier.reference()
    codes = np.asarray(p.codes)
    days = np.asarray(p.days)
    keys = "open high low close pre_close amount pct_chg adj_factor up_limit down_limit".split()

    def load_day(day):
        def read(name):
            z = distant_risk.verified(earlier.SRC / name / (day + ".parquet"))
            assert z.ts_code.is_unique and z.trade_date.eq(day).all()
            return z.set_index("ts_code")

        df = read("daily").reindex(codes)
        df["adj_factor"] = read("adj_factor").adj_factor
        limits = read("stk_limit")
        df["up_limit"] = limits.up_limit
        df["down_limit"] = limits.down_limit
        return df[keys].to_numpy(float)

    m = np.empty((len(days), len(codes), len(keys)))
    tic = perf_counter()
    with ThreadPoolExecutor(4) as pool:
        for t, x in enumerate(pool.map(load_day, days)):
            m[t] = x
            if t % 280 == 0:
                print(
                    "reconstruct", days[t], round(perf_counter() - tic, 1), flush=True
                )
    q = SimpleNamespace(**{k: m[:, :, i] for i, k in enumerate(keys)})
    return p, days, codes, q


def reconstruct(p, days, codes, q):
    adj = q.close * q.adj_factor
    priced = (
        np.isfinite(adj)
        & (q.amount > 0)
        & (q.low > 0)
        & (q.high >= q.close)
        & (q.low <= q.close)
    )
    mark = pd.DataFrame(np.where(priced, adj, np.nan)).ffill().to_numpy()
    suitable = p.valid & p.seasoned
    available = suitable & priced
    bounded = (
        np.isfinite(q.down_limit + q.up_limit)
        & (q.up_limit > q.down_limit)
        & (q.down_limit > 0)
        & (q.up_limit < 99999)
    )
    ret = np.full_like(adj, np.nan)
    ret[1:] = mark[1:] / mark[:-1] - 1
    ret[p.delisted] = -1.0
    prior = np.zeros_like(suitable)
    prior[1:] = suitable[:-1] & np.isfinite(mark[:-1]) & np.isfinite(ret[1:])
    avg = np.where(prior, ret, 0.0).sum(axis=1) / np.maximum(1, prior.sum(axis=1))
    excess = np.where(available, 100 * (ret - avg[:, None]), np.nan)
    usable = available & bounded & np.isfinite(ret)
    valid = usable & ~p.halted
    a = SimpleNamespace(
        n=len(days),
        codes=codes,
        days=days,
        valid=valid,
        market=pd.DataFrame(dict(day=days)),
    )
    s = int(days.searchsorted(earlier.FIRST))
    seen = np.maximum.accumulate(
        np.where(priced, np.arange(len(days))[:, None], -1), axis=0
    )
    idx = np.arange(s, len(days))
    base = idx - 41
    gaps = suitable[base] & (seen[base] < idx[:, None] - 95)
    assert gaps.shape == (len(idx), len(codes))
    returning = gaps & (seen[idx] >= idx[:, None] - 95)
    audit = dict(
        missing_anchor_dates=int(gaps.any(axis=1).sum()),
        missing_anchor_cases=int(gaps.sum()),
        resumed_within_window=int(returning.sum()),
        smaller_base=int((valid[s:].sum(axis=1) < 2300).sum()),
    )
    assert gaps.shape[0] == len(days[s:])
    qid, qj = np.nonzero(gaps)
    pd.DataFrame(
        dict(
            day=days[idx[qid]],
            code=codes[qj],
            anchor=days[base[qid]],
            prior=np.where(seen[base[qid], qj] >= 0, days[seen[base[qid], qj]], ""),
        )
    ).to_csv(OUT / "anchors_past.csv", index=False)
    print("anchors", audit, flush=True)
    checks = pd.DataFrame(
        dict(
            day=days,
            base=usable.sum(axis=1),
            valid=valid.sum(axis=1),
            halted=(usable & p.halted).sum(axis=1),
        )
    )
    for name, mask in [("active", valid), ("quotes", usable), ("priced", available)]:
        total = np.where(mask, q.amount, 0.0).sum(axis=1)
        checks[name + "_volume"] = total / pd.Series(total).shift(1).rolling(10).mean()
        checks[name + "_advance"] = (mask & (q.pct_chg > 0)).sum(axis=1) / np.maximum(
            1, mask.sum(axis=1)
        )
    z = distant_panel.features(a, q, excess, usable, adj, start_date=earlier.FIRST)
    return z, s, audit, checks


def run():
    set_num_threads(6)
    p, days, codes, q = sources()
    y, s, coverage, checks = reconstruct(p, days, codes, q)
    a = tape(END)
    locations = a.codes.searchsorted(codes)
    assert np.array_equal(a.codes[locations], codes)
    ix = a.days.searchsorted(days[s:])
    assert np.array_equal(a.days[ix], days[s:])
    frame = b.history(a)
    cols = [0, 2, 4, 5, 6, 7, 8, 9, 12, 14, 15, 19, 24, 25, 28, 29, 30, 32, 33]
    same = trials = total = errors = 0
    differences = []
    divergent = []
    patches = []
    counts = []
    exclusions = []
    records = []
    worst = np.zeros(3)
    for t, u in enumerate(ix, s):
        good = a.eligible[u, locations]
        valid = a.valid[u, locations]
        old = a.features[u, locations]
        new = y.features[t]
        patches.append(exact_inputs.differences(a, u, locations, new))
        for j in np.flatnonzero(valid != y.valid[t]):
            # The historical adapter matched just two exact sentinel constants.
            # A rounded upper sentinel on a relisting day is not a tradable band.
            assert (
                valid[j]
                and not y.valid[t, j]
                and q.up_limit[t, j] >= 99999
                and q.down_limit[t, j] <= 0.01
            )
            exclusions.append(
                dict(
                    day=str(days[t]),
                    code=str(codes[j]),
                    pct=float(q.pct_chg[t, j]),
                    upper=float(q.up_limit[t, j]),
                    lower=float(q.down_limit[t, j]),
                )
            )
        accepted = good & y.valid[t]
        changes = ~np.isclose(
            new[good][:, cols],
            old[good][:, cols],
            rtol=1.0e-6,
            atol=1.0e-5,
            equal_nan=True,
        )
        row = frame.iloc[u]
        leg, active = fixed.branch(
            dict(
                above20=row.above20,
                advance=row.advance,
                market_vol=row.market_vol,
                sentiment=int(row.score),
                limit_up=int(row["count"]),
            )
        )
        diff = abs(
            row[["above20", "advance", "market_vol"]].to_numpy(float)
            - y.market.iloc[t][["above20", "advance", "market_vol"]].to_numpy(float)
        )
        worst = np.maximum(worst, diff)
        actual_m = dict(
            above20=y.market.iloc[t].above20,
            advance=y.market.iloc[t].advance,
            market_vol=y.market.iloc[t].market_vol,
            sentiment=int(row.score),
            limit_up=int(row["count"]),
        )
        alt, active_now = fixed.branch(actual_m)
        changed = bool((leg, active) != (alt, active_now))
        if changed:
            divergent.append(
                dict(
                    day=days[t],
                    past=leg.buy,
                    rebuild=alt.buy,
                    old_gate=active,
                    new_gate=active_now,
                )
            )
        records.append(
            dict(
                **checks.iloc[t].to_dict(),
                **actual_m,
                old_above20=row.above20,
                old_advance=row.advance,
                old_vol=row.market_vol,
                branch=alt.buy,
                gate=active_now,
                changed=changed,
            )
        )
        mismatches = 0
        for leg in fixed.cfg.BRANCHES.values():
            r1 = fixed.rank(new, accepted, leg)
            r2 = fixed.rank(old, good, leg)
            if r1[2] != r2[2]:
                counts.append([days[t], leg.name, r1[2], r2[2]])
            same += int(r1[0] == r2[0])
            mismatches += int(r1[0] != r2[0])
            trials += 1
        total += int(good.sum())
        errors += int(changes.sum())
        if (
            changes.any()
            or mismatches
            or (valid != y.valid[t]).any()
            or (diff > 1.0e-7).any()
        ):
            differences.append(
                dict(
                    day=days[t],
                    fields=changes.sum(),
                    valid=(valid != y.valid[t]).sum(),
                    rank=mismatches,
                    market=diff.tolist(),
                )
            )
    export = pd.DataFrame(records)
    export.to_csv(OUT / "market_past.csv", index=False)
    precision = exact_inputs.store("past", a, patches)
    result = dict(
        precision=precision,
        funnel=counts,
        market_sha=digest(OUT / "market_past.csv"),
        switches=divergent,
        uncapped=exclusions,
        first=days[s],
        last=days[-1],
        days=len(ix),
        eligible=total,
        feature_errors=errors,
        trials=trials,
        ranks_equal=same,
        coverage=coverage,
        disputed_days=len(differences),
        max_market_diff=worst.tolist(),
        details=differences[:20],
    )
    put(OUT / "reconstruction_past.json", result)
    print({k: v for k, v in result.items() if k != "details"}, flush=True)
    assert (
        same == trials
        and errors == 0
        and sum(row["valid"] for row in differences) == len(exclusions)
    )


if __name__ == "__main__":
    run()
