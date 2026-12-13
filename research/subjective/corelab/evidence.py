"""核心票库、归属、市场条件、筛选次序和订单回执的可读导出。只读固定回测账本。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .census import evidence
from .common import END, EVENT, NAMES, OUT, PRIMARY, START, read, save
from .grid import cache, compact, init


def account_dir(label, source, w):
    root = OUT / "winner" if label == "frozen" else OUT / "descriptive" / label
    return root / source / w


def role_names(flags):
    return "+".join(name for i, name in enumerate(NAMES) if flags & (1 << i))


def export_pool(p, src, arch):
    _, claims, index, meta = arch
    rows = []
    for k, (ev, g, a, b, t, j, bits, repeat) in enumerate(claims):
        code, name = meta["groups"][g]
        if not (a < b <= t and bits and p.valid[t, j]):
            raise ValueError("角色时点或资格无效")
        gain = index[b, g] / index[a, g] - 1
        market = p.market[b] / p.market[a] - 1
        move = p.adj[b, j] / p.adj[a, j] - 1
        if ev < 3:
            if (
                b != t
                or b - a != (3, 10, 30)[ev]
                or gain + 1e-12 < (0.05, 0.08, 0.15)[ev]
                or gain - market + 1e-12 < (0.02, 0.03, 0.04)[ev]
            ):
                raise AssertionError("段涨幅门槛被破坏")
        elif b >= t or index[t, g] / index[b, g] > 0.95 + 1e-10 or gain < 0.12 - 1e-10:
            raise AssertionError("回撤确认前出现角色")
        rows.append(
            dict(
                record=k,
                kind=EVENT[ev],
                sector=code,
                name=name,
                start=p.days[a],
                peak_or_end=p.days[b],
                confirmed=p.days[t],
                days=b - a,
                sector_gain=100 * gain,
                market_gain=100 * market,
                stock_gain=100 * move,
                code=p.codes[j],
                roles=role_names(bits),
                multi=int(int(bits).bit_count() > 1),
                repeat_120=int(repeat),
            )
        )
    tab = pd.DataFrame(rows).sort_values(["confirmed", "sector", "kind", "code"])
    tab.to_csv(OUT / f"roles_{src}.csv", encoding="utf-8-sig", index=False)
    return dict(
        claims=len(tab),
        multi=int(tab.multi.sum()),
        stocks=int(tab.code.nunique()),
        first=tab.confirmed.min(),
        last=tab.confirmed.max(),
        themes=int(tab.sector.nunique()),
    )


def record_book(p, arch, rule, folder, depth, rel_amount):
    """独立重算五个重点组合的候选、市场过滤与订单。日股成交结果不得反向影响信号。"""
    rows, claims, index, meta = arch
    ev, role, entry, market = map(rule.get, ("event", "role", "entry", "market"))
    if (ev, role, entry, market) not in ((1, 1, 10, 2), (1, 0, 10, 0), (0, 3, 12, 1)):
        raise ValueError("仅检查本次重点组合")
    exact = compact(p, rows, index, rule)[0]
    mask = (rows[:, 3] == ev) & (rows[:, 4] >= 61) & (rows[:, 4] <= 250)
    if role:
        mask &= (rows[:, 5] & (1 << (role - 1))) > 0
    r = rows[mask]
    t, j = r[:, 0], r[:, 1]
    last5 = p.adj[t, j] / p.adj[t - 5, j] - 1
    if entry == 10:
        ok = (t - p.listed[j] >= 250) & (depth[t, j] <= 0.5 + 1e-12)
    else:
        ok = (np.abs(last5) <= 0.03 + 1e-12) & (rel_amount[t, j] < 0.7 - 1e-12)
    r = r[ok]
    t, j = r[:, 0], r[:, 1]
    windows = p.adj[t[:, None] - np.arange(20, -1, -1), j[:, None]]
    sigma = np.round(np.std(windows[:, 1:] / windows[:, :-1] - 1, axis=1, ddof=1), 12)
    # 同分按代码，行业成员互斥时无需选第二归属。
    ii = np.lexsort((r[:, 2], r[:, 4], j, sigma, t))
    np.testing.assert_array_equal(r[ii], exact)
    sigma = sigma[ii]
    df = pd.read_csv(
        folder / "orders.csv",
        dtype={
            "signal": str,
            "target": str,
            "code": str,
            "group": str,
            "confirmed": str,
        },
    )
    trades = pd.read_csv(
        folder / "trades.csv", dtype={"entry": str, "exit": str, "code": str}
    )
    nav = pd.read_csv(folder / "nav.csv", dtype={"date": str}).set_index("date")
    submitted = set(zip(df.signal, df.code))
    fills = set(zip(trades.entry, trades.code))
    prior = {}
    locked = {}
    for r0 in trades.itertuples():
        begin = p.pos[r0.entry]
        j = p.col[r0.code]
        end = p.pos[r0.exit] if isinstance(r0.exit, str) else len(p.days)
        if not begin < end or not p.valid[begin, j] or not p.buy[begin, j]:
            raise ValueError("不符合 T+1 或开盘资格")
        for d in range(begin, end):
            locked.setdefault(d, {})[j] = str(r0.sector)
        if end < len(p.days):
            prior.setdefault(end, set()).add(j)
    retired = {}
    table = []
    decisions = []
    for d in range(p.pos[START], len(p.days) - 1):
        for j in prior.get(d, []):
            retired[j] = d
        weekday = pd.Timestamp(str(p.days[d])).isoweekday()
        if rule["day"] and weekday != rule["day"]:
            continue
        valid = p.valid[d] & np.isfinite(p.close[d]) & np.isfinite(p.pre_close[d])
        share = (p.close[d, valid] > p.pre_close[d, valid]).mean()
        trend = p.sse[d - 19 : d + 1].mean()
        if (market == 2 and share > 0.25) or (market == 1 and p.sse[d] < trend - 1e-10):
            continue
        day = p.days[d]
        before = locked.get(d, {})
        free = int(rule["slots"]) - len(before)
        available = free
        used = set(before.values())
        a, b = np.searchsorted(exact[:, 0], [d, d + 1])
        for rid in range(a, b):
            _, j, g, mode, age, bits, again, cid = exact[rid]
            sec = meta["groups"][g][0]
            if not p.available[d, j] or claims[cid, 4] > d or d - claims[cid, 4] != age:
                raise ValueError("信号日角色不可用")
            reason = "拟单"
            if j in before:
                reason = "在仓"
            elif rule["cool"] == 1 and d - retired.get(j, -999) < 20:
                reason = "冷却"
            elif sec in used:
                reason = "同行业"
            elif available <= 0:
                reason = "无空位"
            elif nav.loc[day, "cash"] <= 1e-12:
                reason = "无现金"
            else:
                decisions.append(
                    (
                        day,
                        p.days[d + 1],
                        p.codes[j],
                        sec,
                        p.days[claims[cid, 4]],
                        nav.loc[day, "cash"] / free,
                    )
                )
                used.add(sec)
                available -= 1
            placed = (day, p.codes[j]) in submitted
            if placed != (reason == "拟单"):
                raise ValueError(f"计划不一致 {day} {p.codes[j]}")
            table.append(
                dict(
                    signal=day,
                    rank=rid - a + 1,
                    code=p.codes[j],
                    sector=sec,
                    confirmed=p.days[claims[cid, 4]],
                    age=age,
                    role=role_names(bits),
                    record=cid,
                    position_250_pct=100 * depth[d, j],
                    return_5_pct=(p.adj[d, j] / p.adj[d - 5, j] - 1) * 100,
                    amount_ratio=rel_amount[d, j],
                    volatility_pct=sigma[rid] * 100,
                    market_up_pct=100 * share,
                    sse=p.sse[d],
                    sse_ma20=trend,
                    free=free,
                    decision=reason,
                    target=p.days[d + 1] if placed else "",
                    executed=int((p.days[d + 1], p.codes[j]) in fills)
                    if placed
                    else "",
                )
            )
    if len(df) != len(decisions):
        raise ValueError("订单计数不符")
    for order, check in zip(decisions, df.itertuples(), strict=True):
        if order[:5] != (
            check.signal,
            check.target,
            check.code,
            check.group,
            check.confirmed,
        ):
            raise AssertionError("证券代码或归属时点不一致")
        np.testing.assert_allclose(order[5], check.budget, atol=1e-9, rtol=0)
    pd.DataFrame(table).to_csv(
        folder / "candidates.csv", encoding="utf-8-sig", index=False
    )
    return dict(
        before_gate=len(exact), after_gate=len(table), orders=len(df), fills=len(trades)
    )


def export(threads=8):
    evidence()
    p, _ = init(END, threads)
    profiles = read(OUT / "leaders.json")["paths"]
    profiles.update(read(OUT / "consistency.json")["paths"])
    profiles["wave"] = read(OUT / "wave_leader.json")
    high = (
        pd.DataFrame(p.high * p.factor)
        .rolling(250, min_periods=220)
        .max()
        .shift(1)
        .to_numpy()
    )
    depth = p.adj / high
    amt = pd.DataFrame(p.amount)
    rel_amount = (amt / amt.rolling(20).mean().shift(1)).to_numpy()
    report = {}
    for src in (*PRIMARY, "ths"):
        arch = cache(p, src)
        report[src] = export_pool(p, src, arch)
        if src in PRIMARY:
            for tag in ("frozen", "balanced", "annual", "friday", "wave"):
                path = account_dir(tag, src, "long")
                chk = record_book(
                    p, arch, profiles[tag]["rule"], path, depth, rel_amount
                )
                report[src][tag] = chk
                print(src, tag, chk, flush=True)
    save(OUT / "evidence.json", report)
