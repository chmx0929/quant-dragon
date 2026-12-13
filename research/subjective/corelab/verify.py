"""对同一参数按独立数量账本核对。包括未成交、待卖、日净值、退出原因和逐笔持有期。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import account, ledger
from .common import OUT, PERIODS, PRIMARY, RULE, TRAIN_END, period, save
from .grid import cache, compact, frame, init, single_params
from .pipeline import check_stage


def one(
    rule,
    p,
    z,
    archive,
    window,
    folder=None,
    market=None,
    book=None,
    compare=None,
    *,
    wave=None,
):
    rows, claims, index, meta = archive
    bounds = (
        period(p.days, *PERIODS[window])
        if isinstance(window, str)
        else period(p.days, *window)
    )
    if book is None:
        book = compact(p, rows, index, rule)
    candidates = book[0]
    fast = account.run(
        single_params(rule),
        p,
        bounds,
        market or (z, account.segments(index)),
        index,
        book,
        True,
        wave=wave,
    )
    result, trace, tr = fast
    slow, detail, plans, issues = ledger.replay(
        p, index, candidates, rule, bounds, wave=wave
    )
    np.testing.assert_allclose(trace, slow, atol=1e-8, rtol=0)
    closed = [h for h in detail if h["reason"] != "mark"]
    if len(tr) != len(detail) or len(closed) != result[3]:
        raise AssertionError("交易笔数差异")
    if len(tr):
        manual = np.asarray(
            [
                [
                    h["candidate"],
                    h["entry"],
                    h["exit"],
                    account.REASONS.index(h["reason"]),
                    h["spent"],
                    h["value"],
                    h["age"],
                    h["exit_signal"],
                    h["nav_before"],
                    h["quantity"],
                ]
                for h in detail
            ]
        )
        np.testing.assert_allclose(tr, manual, atol=1e-8, rtol=0)
    nav = trace[:, 0]
    years = p.years[bounds[0] : bounds[1]]
    annual = np.array([nav[years == y][-1] for y in np.unique(years)])
    annual = annual / np.r_[1, annual[:-1]] - 1
    daily = nav / np.r_[1, nav[:-1]] - 1
    returns = [h["ret"] for h in closed]
    manual = np.array(
        [
            (nav[-1] - 1) * 100,
            (nav[-1] ** (1 / bounds[2]) - 1) * 100,
            (1 - nav / np.maximum.accumulate(nav)).max() * 100,
            len(closed),
            sum(x > 1e-8 for x in returns),
            len({h["entry"] for h in closed}),
            (annual > 1e-10).sum(),
            annual.min() * 100,
            (nav[-1] / (1 + daily.max()) - 1) * 100,
            len(detail) - len(closed),
            sum(h["ret"] > 1e-8 for h in detail if h["reason"] == "mark"),
            sum(h["reason"] == "writeoff" for h in closed),
            100
            * np.divide(trace[:, 7], nav, out=np.zeros(len(nav)), where=nav > 0).mean(),
            sum(q[2] == "买" for q in issues),
            sum(q[2] == "卖" for q in issues),
            np.mean(returns) if returns else 0,
            np.mean([h["age"] for h in closed]) if closed else 0,
            daily.max() * 100,
            daily.min() * 100,
            sum(h["profit"] for h in closed) * 100,
            sum(h["profit"] for h in detail if h["reason"] == "mark") * 100,
        ]
    )
    np.testing.assert_allclose(result, manual, atol=1e-7, rtol=0)
    if compare is not None:
        cols = [k for k in account.FIELDS if k in compare]
        np.testing.assert_allclose(
            [result[account.FIELDS.index(k)] for k in cols],
            [compare[k] for k in cols],
            atol=1e-7,
            rtol=0,
        )
    metrics = frame(
        rule["event"], np.array([[rule[k] for k in RULE[1:]]]), result[None, :]
    )
    summary = metrics.iloc[0].to_dict()
    summary.update(
        days=len(nav), count=len(detail), error=float(abs(trace - slow).max())
    )
    if folder:
        folder.mkdir(exist_ok=True, parents=True)

        def write(df, filename):
            df.to_csv(folder / filename, index=False, encoding="utf-8-sig")

        ticks = pd.DataFrame(trace, columns=account.TRACE)
        ticks.insert(0, "date", p.days[bounds[0] : bounds[1]])
        ticks["daily_return"] = daily * 100
        ticks["drawdown"] = (1 - nav / np.maximum.accumulate(nav)) * 100
        write(ticks, "nav.csv")
        write(ledger.translated(p, candidates, claims, meta, detail), "trades.csv")
        write(
            pd.DataFrame(
                [
                    (p.days[d], p.codes[j], side, reason)
                    for d, j, side, reason in issues
                ],
                columns=["date", "stock", "side", "reason"],
            ),
            "missed.csv",
        )
        cols = ["signal", "target", "code", "group", "budget", "role_bits", "confirmed"]
        write(
            pd.DataFrame(
                [
                    (
                        p.days[d],
                        p.days[e],
                        p.codes[j],
                        meta["groups"][g][0],
                        budget,
                        candidates[r, 5],
                        p.days[claims[candidates[r, 7], 4]],
                    )
                    for d, e, r, j, g, budget in plans
                ],
                columns=cols,
            ),
            "orders.csv",
        )
    return summary, trace, detail


def audit_development():
    """按退出类别、市场筛选和执行条件抽取确定样本，同时覆盖无交易和被阻塞情形。"""
    check_stage()
    p, z = init(TRAIN_END)
    checks = []
    for src in PRIMARY:
        inp = cache(p, src)
        market = z, account.segments(inp[2])
        for ev in range(4):
            path = OUT / f"refine_{src}_train_{ev}.parquet"
            if not path.exists():
                continue
            df = pd.read_parquet(path)
            # 每种卖法各取一行轮换的实际参数，另取成交多与受阻多的两行。
            ids = [(ev * 67 + 13 * i) % (len(df) // 18) * 18 + i for i in range(18)]
            ids += [
                df.closed.idxmax(),
                df.blocked_sells.idxmax(),
                df.writeoffs.idxmax(),
            ]
            for i in ids:
                ref = df.iloc[i]
                rule = {k: int(ref[k]) for k in RULE}
                result, _, _ = one(rule, p, z, inp, "train", market=market, compare=ref)
                checks.append(dict(source=src, id=int(i), **result))
            print("开发账本复核", src, ev, len(ids), flush=True)
    pd.DataFrame(checks).to_csv(
        OUT / "audit_development.csv", index=False, encoding="utf-8-sig"
    )
    save(
        OUT / "audit_development.json",
        dict(
            count=len(checks),
            sessions=sum(x["days"] for x in checks),
            trades=int(sum(x["count"] for x in checks)),
            max_error=max(x["error"] for x in checks),
        ),
    )
