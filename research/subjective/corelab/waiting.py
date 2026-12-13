"""仅作退出归因。账户重跑和冻结买点后独立跟踪分表，等不到行情的股票也入分母。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import ledger
from .census import evidence
from .common import END, FOCUS, OUT, PERIODS, PRIMARY, period, read
from .evidence import account_dir
from .grid import cache, compact, init
from .robust import summarize
from .sectors import episodes


def confirmations(p, index):
    events = np.zeros((4, *index.shape), dtype=bool)
    for g, col in enumerate(index.T):
        for kind, _, _, t in episodes(col, p.market):
            events[kind, t, g] = True
    return events


def watch(p, indices, wave, trade, end, days=120):
    """个股独立持有，第一次新行情确认后次日开盘退出。退市归零，失资格先行，最长到期后继续尝试卖。"""
    j, g, a = trade["stock"], trade["group"], trade["entry"]
    basis = p.aopen[a, j]
    pending = ""
    hit = -1
    worst = peak = 0.0
    value = None
    for d in range(a, end):
        if p.delisted[d, j]:
            value = 0.0
            pending = "writeoff"
            break
        if pending and not ledger.tradable(p, d, j, False)[0]:
            value = p.aopen[d, j]
            break
        mark = p.mark[d, j] / basis - 1
        worst = min(worst, mark)
        peak = max(peak, mark)
        if pending:
            continue
        if not p.valid[d, j]:
            pending = "eligibility"
        elif d + 1 - a >= days:
            pending = "expiry"
        elif wave[d, g]:
            pending = "wave"
            hit = d
    if value is None:
        reason = "mark"
        value = p.mark[end - 1, j]
    else:
        reason = pending
    return dict(
        entry=p.days[a],
        code=p.codes[j],
        group=g,
        confirm=p.days[hit] if hit >= 0 else "",
        triggered=int(hit >= 0),
        asof=p.days[d],
        reason=reason,
        held=d - a,
        ret=100 * (value / basis - 1),
        worst_close=100 * worst,
        best_close=100 * peak,
        sector_change=100 * (indices[hit, g] / indices[trade["signal"], g] - 1)
        if hit >= 0
        else None,
    )


def compare(p, arch, rule, flags, tag, src, period_key):
    idx = arch[2]
    window = period(p.days, *PERIODS[period_key])
    base = compact(p, arch[0], idx, rule)[0]
    wave = flags[rule["event"]]
    results = []
    rows = []
    key = dict(source=src, strategy=tag, period=period_key)
    for label, mode, limit in [
        ("原退出", rule["exit"], 0),
        ("固定1日", 0, 0),
        ("固定10日", 3, 0),
        ("固定60日", 5, 0),
        ("固定120日", 11, 0),
        ("固定250日", 12, 0),
        ("板块涨10或120日", 15, 0),
        ("板块涨15或250日", 16, 0),
        ("下一轮或120日", 11, 120),
        ("下一轮或250日", 12, 250),
        ("只等下一轮", 17, -1),
        ("不主动退出", 17, 0),
    ]:
        trace, tr, _, _ = ledger.replay(
            p, idx, base, dict(rule, exit=mode), window, wave=wave if limit else None
        )
        if label == "原退出":
            original = pd.read_csv(account_dir(tag, src, period_key) / "nav.csv")
            np.testing.assert_allclose(trace[:, 0], original.nav, rtol=0, atol=1e-9)
            for h in tr:
                rows.append({**key, **watch(p, idx, wave, h, window[1])})
        vals = summarize(trace[:, 0], tr)
        results.append(
            dict(
                **key,
                policy=label,
                **vals,
                exit_on_sector=sum(h["reason"] in ("wave", "sector") for h in tr),
                all_wins=sum(h["ret"] > 1e-8 for h in tr),
                all_win=100 * sum(h["ret"] > 1e-8 for h in tr) / len(tr)
                if tr
                else None,
                mean_days=np.mean([h["age"] for h in tr]) if tr else None,
            )
        )
    return results, rows


def waiting(threads=8):
    evidence()
    p, _ = init(END, threads)
    paths = {
        **read(OUT / "leaders.json")["paths"],
        **read(OUT / "consistency.json")["paths"],
    }
    accounts = []
    trades = []
    for src in PRIMARY:
        arch = cache(p, src)
        flags = confirmations(p, arch[2])
        for k, g, _, __, t, *rest in arch[1]:
            if not flags[k, t, g]:
                raise ValueError("历史确认时间不一致")
        for tag in FOCUS:
            rule = paths[tag]["rule"]
            for when in ("long", "review", "short"):
                a, t = compare(p, arch, rule, flags, tag, src, when)
                accounts.extend(a)
                trades.extend(t)
    pd.DataFrame(accounts).to_csv(
        OUT / "wait_accounts.csv", index=False, encoding="utf-8-sig"
    )
    details = pd.DataFrame(trades)
    details.to_csv(OUT / "wait_entries.csv", index=False, encoding="utf-8-sig")
    output = []
    for (src, tag, w), subset in details.groupby(["source", "strategy", "period"]):
        for label, g in [
            ("all", subset),
            ("wave", subset[subset.triggered == 1]),
            ("no_wave", subset[subset.triggered == 0]),
        ]:
            output.append(
                dict(
                    source=src,
                    strategy=tag,
                    period=w,
                    scope=label,
                    n=len(g),
                    open=(g.reason == "mark").sum(),
                    hit=g.triggered.sum(),
                    avg=g.ret.mean(),
                    median=g.ret.median(),
                    positive=(g.ret > 1e-8).mean() * 100,
                    above10=(g.ret >= 10 - 1e-8).mean() * 100,
                    above20=(g.ret >= 20 - 1e-8).mean() * 100,
                    draw20=(g.worst_close <= -20 + 1e-8).mean() * 100,
                    days=g.held.mean(),
                )
            )
    pd.DataFrame(output).to_csv(
        OUT / "wait_summary.csv", index=False, encoding="utf-8-sig"
    )
    print("同样买点独立跟踪", len(details), "独立资金账户", len(accounts), flush=True)
