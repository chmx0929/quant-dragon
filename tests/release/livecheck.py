"""从原始首名开始做 v4 逐日验收。无网络，不发布，不依赖线上档案。

以平移 28 年的逻辑日历选择 v4，保留交易日间距，数据与输出用历史真日期。
模拟市场字典只重放已冻结的分支和门状态，不构造新的市场数据或重排全市场。
"""

from __future__ import annotations
import numpy as np
import pandas as pd
from online.a21337 import model, portfolio as pf, sizing, checks
from .simulation import read, replay, metrics
from .search import shortlist
from .study import save
from .reconcile import quotes


def logical(day):
    return str(int(day) + 280000)


def audit(d, start, mode):
    lo = d["days"].searchsorted(start)
    book = pf.empty()
    history = sizing.empty()
    prior = None
    active = None
    rows = []
    dates = d["days"]
    for i in range(lo, len(dates)):
        actual = str(dates[i])
        day = logical(actual)
        bought = sold = win = 0
        gain = 0.0
        if prior is not None:
            old = book
            ticks = {}
            buys = []
            sells = []
            order = next(iter(prior["orders"]), None)
            holding = next(iter(old["positions"]), None)
            if holding or order:
                code = str(d["symbols"][active])
                q = d["quotes"][active, i - active + 5]
                ticks[code], buys, sells = quotes(
                    q, day, code, order, holding, mode, data_day=actual
                )
            receipt = dict(
                date=day, signal_day=prior["date"], decisions=buys, exits=sells
            )
            book, events = pf.settle(day, prior, receipt, ticks)
            history = sizing.advance(prior, day, events, book)
            for e in events:
                if e["kind"] == "模型买入":
                    bought = 1
                elif e["kind"] == "模型卖出":
                    assert e["entry_day"] < day
                    sold = 1
                    gain = e["gain"]
                    win = int(gain > pf.EPS)
        leg = d["legs"][i]
        allowed = bool(leg)
        gate = dict(
            above20=0.5 if leg != 1277 else 0.49,
            advance=0.51,
            market_vol=1.11,
            sentiment=70,
            limit_up=80,
        )
        array = d["symbols"][i : i + 1].copy()
        panel = model.Panel(
            day,
            array,
            array,
            d["features"][i : i + 1],
            np.array([allowed]),
            np.full((1, 12), -1),
            gate,
        )
        decision = model.decide(panel, {}, book, history=history)
        prior = dict(
            **decision,
            account=book,
            date=day,
            signal_day=day,
            next_day=logical(dates[i + 1])
            if i + 1 < len(dates)
            else str(int(day[:4]) + 1) + "0101",
        )
        checks.state(prior)
        if decision["has_buy"]:
            active = i
            assert allowed and decision["side"] == leg
        # 按委托时的整基点计数。0.5 的浮点除法舍入不能记成一次减仓。
        ratio = decision["budget_bp"] / 10000 if decision["has_buy"] else 0.0
        if ratio:
            assert abs(decision["orders"][0]["budget"] / book["nav"] - ratio) < 1e-12
        rows.append(
            dict(
                day=int(actual),
                nav=book["nav"],
                cash=book["cash"],
                sold=sold,
                win=win,
                gain=gain,
                bought=bought,
                held=int(bool(book["positions"])),
                order=int(decision["has_buy"]),
                fraction=ratio,
                veto=int(allowed and not book["positions"] and not decision["has_buy"]),
            )
        )
    frame = pd.DataFrame(rows).set_index("day")
    expected = replay(d, shortlist()["risk1_ma"], start, mode=mode)
    assert expected.index.equals(frame.index)
    error = np.max(np.abs((frame - expected[frame.columns]).to_numpy()))
    assert error < 2e-10, (
        start,
        mode,
        error,
        (frame - expected[frame.columns]).abs().idxmax(),
    )
    return frame, error


def verify():
    reports = []
    for old, starts in [
        (False, (20170101, 20200101, 20220101, 20240101, 20250116)),
        (True, (20110101,)),
    ]:
        d = read(old)
        for mode in ("matched", "direct_only"):
            for start in starts:
                df, err = audit(d, start, mode)
                print(start, mode, len(df), err, flush=True)
                reports.append(
                    dict(start=start, mode=mode, days=len(df), **metrics(df))
                )
    save("ledger.csv", pd.DataFrame(reports))


if __name__ == "__main__":
    verify()
