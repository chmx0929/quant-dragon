"""独立对照。用冻结截面及盘后证据逐日推进正式函数，不生成任何正式凭据。"""

from __future__ import annotations

import numpy as np

from online.a21337.gh45 import market

DAILY = "sse sse_1 advance drop_share above20 highest positive negative limit_up broken sentiment market_vol".split()
FLOW = "layers pool excess observed z touch adv hurt upper".split()


def rows(data):
    out = []
    for d, m, s in zip(data["calendar"], data["macro"], data["flows"], strict=True):
        item = dict(
            day=str(d), **dict(zip(DAILY, m.tolist())), **dict(zip(FLOW, s.tolist()))
        )
        for k in DAILY[5:11]:
            if np.isfinite(item[k]):
                item[k] = int(item[k])
        out.append(item)
    return out


def metrics(data):
    obs = rows(data)
    signals = {}
    for i, r in enumerate(obs):
        if r["day"] < "20230410":
            continue
        v = market.factors(obs[: i + 1], r)
        for k in ("m1", "m7", "skip", "calm", "cut"):
            if abs(float(v[k]) - float(data[k][i])) > 1e-9:
                raise AssertionError((r["day"], k, v[k], data[k][i]))
        signals[i] = v
    return signals


def originals():
    from pathlib import Path
    from zipfile import ZipFile
    import pandas as pd

    file = (
        Path(__file__).resolve().parents[2]
        / "research/renewal_v4_20261220/finalists/details/detail.zip"
    )
    out = {}
    with ZipFile(file) as z:
        for name in ("orders", "plans", "nav", "triggers", "deals"):
            raw = pd.read_csv(z.open(name + ".csv"))
            out[name] = raw[raw.tag == "GH45"].reset_index(drop=True)
    return out


def prep(data, observations, stats):
    from online.a21337.gh45 import market, strategy
    from config import a21337_gh45 as cfg

    book = {}
    for n, i in enumerate(data["signals_at"]):
        day = str(data["calendar"][i])
        sym = str(data["signals"][i])
        hist = data["bars"][n]
        atr5, a0 = market.atr(hist[:10])
        assert abs(a0 * 100 - data["atr"][i]) < 1e-10
        leg, orig, mature = strategy.gates(observations[i], stats[i])
        assert leg.buy == (cfg.BREAKOUT if data["leg"][i] else cfg.LEADER)
        assert (orig, mature) == (data["old"][i], data["gate"][i])
        sig = dict(
            day=day,
            code=sym,
            name=sym,
            side=leg.buy,
            branch=leg.name,
            amount=float(data["amount"][i]),
            atr5=atr5,
            a0=a0,
            group={},
        )
        book[day] = (i, hist, sig, mature)
    return book


def compare(data, stats, records, start):
    from unittest.mock import patch
    from math import isclose
    from config import a21337_gh45 as cfg
    from online.a21337.gh45 import strategy, account, morning
    from online.a21337 import preopen
    import pandas as pd

    def test(left, right):
        if not isclose(left, right, rel_tol=2e-10, abs_tol=2e-10):
            raise AssertionError((day, left, right))

    why = {
        "批准续期已用完": "end_grade",
        "市况转弱，停止续持": "end_market",
        "突破续持未通过": "end_score",
        "领涨续持未通过": "end_score",
        "续持达上限": "end_cap",
        "突破回落 2%": "break_draw",
        "基准到期": "expiry",
        "回落且当晚有首名": "slow_first",
        "三日转弱": "slow_trend",
        "快侧利润保护": "protect",
    }
    cal = list(map(str, data["calendar"]))
    obs = rows(data)
    src = prep(data, obs, stats)
    begin = cal.index(str(start))
    first = cal[begin - 1]
    memory = dict(
        recent=[
            [cal[j], bool(data["signals"][j])]
            for j in range(begin - cfg.ACTIVITY, begin)
        ],
        amounts=[
            [cal[j], float(data["amount"][j])]
            for j in range(begin)
            if data["signals"][j]
        ][-cfg.RANK_SPAN :],
    )
    last = dict(
        date=first,
        next_day=cal[begin],
        orders=[],
        account=account.empty(),
        has_sell=False,
        has_buy=False,
    )
    fields = ["pre_close", "open", "high", "low", "close", "up_limit", "down_limit"]
    sums = {}
    for key, table in records.items():
        sums[key] = table[table.start == start].copy()
    nav = sums["nav"].set_index("day")
    plans = {(r.day, r.wallet): r for r in sums["plans"].itertuples()}
    orders = {(r.day, r.wallet, r.part): r for r in sums["orders"].itertuples()}
    triggers = {(r.day, r.wallet, r.part): r for r in sums["triggers"].itertuples()}
    deals = {str(r.signal): r for r in sums["deals"].itertuples()}
    with (
        patch.object(cfg, "FIRST_RUN", first),
        patch.object(cfg, "EFFECTIVE", cal[begin]),
    ):
        for i in range(begin, len(cal)):
            day = cal[i]
            d = int(day)
            ticks = {}
            for v in last["account"]["positions"] + last["orders"]:
                j, h, _, _ = src[v["signal"]]
                row = h[i - j + 9]
                assert row[0] > 0 and row[7] > 0
                tick = dict(zip(fields, map(int, row[:7])))
                tick.update(
                    factor=float(row[7]),
                    auction=bool(row[12]),
                    traded=True,
                    halted=False,
                    st=False,
                )
                ticks[v["code"]] = tick
            limits = (
                pd.DataFrame.from_dict(ticks, orient="index").reindex(
                    columns=["up_limit", "pre_close", "down_limit"]
                )
                / 100
            )
            buys = []
            for order in last["orders"]:
                master = pd.DataFrame(
                    [dict(name="A", list_date="20000101", delist_date="")],
                    index=[order["code"]],
                )
                item = preopen.order_check(
                    order, day, master, pd.DataFrame(), limits, pd.DataFrame(), {}
                )
                buys.append(dict(**item, wallet=order["wallet"]))
            sells = [
                morning.exit_order(p, x, day, limits, pd.DataFrame())
                for p in last["account"]["positions"]
                for x in p["pieces"]
                if x["trigger"]
            ]
            book, events = account.settle(
                last, day, dict(decisions=buys, exits=sells), ticks
            )
            for event in events:
                key = (d, cfg.SIDES.index(event["wallet"]), event.get("part", -1))
                exp = orders.pop(key)
                assert (
                    event["code"] == exp.symbol and int(event["signal"]) == exp.signal
                )
                assert exp.action == ("sell" if "part" in event else "buy")
                assert exp.why == (
                    why[event["exit_reason"]] if "part" in event else "entry"
                )
                assert int(event.get("trigger", event["signal"])) == exp.decided
                assert int(event.get("due", day)) == exp.due
                test(event.get("pct", 100) / 100, exp.ratio)
                test(event["limit"] * 100, exp.quote)
                test(event.get("price", 0) * 100, exp.px)
                if "group_return" in event:
                    deal = deals.pop(event["signal"])
                    assert deal.sell == d and int(event["group_won"]) == deal.win
                    test(event["group_return"], deal.ret)
            signal = None
            blocked = ""
            if day in src:
                _, _, signal, mature = src[day]
                blocked = "" if mature else "仅原门"
            account.decide_exits(
                book,
                day,
                cal[i + 1] if i + 1 < len(cal) else "20261207",
                stats[i],
                signal,
            )
            for p in book["positions"]:
                for x in p["pieces"]:
                    if x["trigger"] == day:
                        exp = triggers.pop((d, cfg.SIDES.index(p["wallet"]), x["part"]))
                        assert int(x["due"]) == exp.due and exp.lift == int(
                            x["lift_bp"] > 0
                        )
                        assert why[x["reason"]] == exp.why
                        assert p["days"] == exp.age and int(p["entry_day"]) == exp.buy
                        assert (
                            p["code"] == exp.symbol and int(p["signal"]) == exp.signal
                        )
                        test(x["pct"] / 100, exp.fraction)
            posted, info = strategy.propose(book, signal, stats[i], memory, blocked)
            if signal:
                test(info["rank"], data["rank"][i])
                for j, w in enumerate(cfg.SIDES):
                    exp = plans.pop((d, j))
                    test(
                        sum(o["budget"] for o in posted if o["wallet"] == w), exp.freeze
                    )
                    wallet = book["wallets"][w]
                    test(wallet["cash"], exp.cash)
                    test(
                        sum(
                            account.value(p)
                            for p in book["positions"]
                            if p["wallet"] == w
                        ),
                        exp.value,
                    )
                    assert wallet["closed"] == exp.closed_l + exp.closed_b
                    assert (
                        exp.symbol == signal["code"]
                        and int(exp.bp) == cfg.TERMS[w][signal["side"]].discount
                    )
                    # 研究逐侧计划的 history 保存平仓复利倍率，未满窗口时为 1。
                    test(1 + (info["sides"][w]["compound"] or 0), exp.history)
                    for leg, count in (
                        (cfg.LEADER, exp.closed_l),
                        (cfg.BREAKOUT, exp.closed_b),
                    ):
                        assert len(wallet["history"][str(leg)]) == min(
                            cfg.WINDOW, count
                        )
                    ratio = info["sides"][w]["bp"] / 10000
                    if blocked or stats[i]["skip"]:
                        ratio = 0.0
                    test(ratio, exp.base)
            control = nav.loc[d]
            for k in ["nav", "cash"]:
                test(book[k], control[k])
            test(book["drawdown"], control["dd"])
            test(sum(e.get("release", 0) for e in events), control["release"])
            test(sum(e.get("used", 0) for e in events), control["used"])
            assert sum("group_won" in e for e in events) == control["n"]
            assert sum(e.get("group_won", False) for e in events) == control["win"]
            assert sum(e["kind"] == "模型买入" for e in events) == control["buys"]
            assert len(book["open_groups"]) == control["held"]
            assert len(posted) == control["plan"]
            test(sum(o["budget"] for o in posted), control["locked"])
            test(sum(o["budget"] for o in posted) / book["nav"], control["reserved"])
            assert info["reset"] == bool(control["reset"])
            assert len(book["positions"]) == control["wallet_held"]
            memory = strategy.remember(memory, day, signal)
            last = dict(
                date=day,
                next_day=cal[i + 1] if i + 1 < len(cal) else "20261207",
                orders=posted,
                account=book,
                has_buy=bool(posted),
                has_sell=bool(
                    any(x["trigger"] for p in book["positions"] for x in p["pieces"])
                ),
                signal=signal,
                code=signal["code"] if signal else "",
                side=signal["side"] if signal else None,
                branch=signal["branch"] if signal else "",
            )
        assert not any((orders, triggers, deals, plans))
        assert (
            book["closed"] == len(sums["deals"])
            and book["won"] == sums["deals"]["win"].sum()
        )
        test(book["max_drawdown"], nav["dd"].max())
    return {k: len(v) for k, v in sums.items()}
