"""Cross-check every final order and holding mark using independent symbol-range requests.

This audit only sees finished research ledgers. For data provenance it compares
a second retrieval with the original market-date retrieval, from the signal date
through the last sale. It cannot issue a trade or supply model features.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from unittest.mock import patch

import numpy as np
import pandas as pd

from engine.v7_limits import halted_at
from online.a21337 import provider as src
from . import issuer_check as ck, order_sources, settled
from .data import OUT, digest, put, read

FIELDS = {
    "daily": "open,high,low,close,pre_close",
    "stk_limit": "pre_close,up_limit,down_limit",
    "adj_factor": "adj_factor",
    "stock_st": "ts_code",
    "suspend_d": "suspend_timing,suspend_type",
}


def orders(root):
    frames = []
    for path in sorted(root.glob("*/????????_????????/orders.csv")):
        assert path.parent.parent.name in ("matched", "direct_only")
        frame = pd.read_csv(
            path, dtype={"entry": str, "signal": str, "exit": str, "trigger": str}
        )
        frame["variant"] = path.parent.parent.name
        frame["start"] = path.parent.name[:8]
        frames.append(frame)
    data = pd.concat(frames, ignore_index=True)
    data["last"] = data.exit.fillna(data.entry)
    assert ((data.buy == 0) == data.exit.isna()).all()
    return data.sort_values(["code", "signal", "last"])


def source(early):
    era = "earlier" if early else ""
    base = settled.ROOT / era
    return base, base / "independent", OUT / "verified" / era / "verification"


def instrument(loader, code, first, last, key):
    fields = "ts_code,trade_date" + ("," + FIELDS[key] if key != "stock_st" else "")
    frame = loader.fetch(
        key,
        fields,
        ts_code=code,
        start_date=first,
        end_date=last,
        **({"suspend_type": "S"} if key == "suspend_d" else {}),
    )
    assert len(frame) < 1900 and frame.ts_code.eq(code).all()
    assert frame.trade_date.between(first, last).all()
    if key != "suspend_d":
        assert not frame.trade_date.duplicated().any()
    if key in ("daily", "stk_limit", "adj_factor"):
        assert not frame.empty, (code, first, last, key)
    items = (
        frame.drop(columns=["ts_code"])
        .sort_values("trade_date")
        .fillna("")
        .to_dict("records")
    )
    return dict(code=code, name=key, first=first, last=last, rows=items)


def filings(loader, group, root, raw):
    code = group.code.iloc[0]
    first = group.entry.min()
    last = group.entry.max()
    target = raw / "issuer" / (code + ".json")
    if not target.exists():
        target = root / "issuer" / (code + ".json")
        if not target.exists() and loader:
            with (
                patch.object(ck, "ROOT", root),
                patch.object(ck, "FIRST", order_sources.FIRST),
            ):
                loader.scan(code, first, last, extended=True)
    record = read(target)
    assert record["code"] == code and record["first"] <= first <= last <= record["last"]
    return record, target


def fetch(early, loader):
    base, root, raw = source(early)
    frame = orders(base)
    symbols = frame.groupby("code")
    docs = {}
    files = {}
    for i, (code, group) in enumerate(symbols, 1):
        first = group.signal.min()
        last = group["last"].max()
        _, target = filings(loader, group, root, raw)
        docs[code] = digest(target)
        for key in FIELDS:
            file = root / "bars" / (code + "_" + key + ".json")
            if not file.exists():
                put(file, instrument(loader, code, first, last, key))
            saved = read(file)
            assert (saved["code"], saved["first"], saved["last"], saved["name"]) == (
                code,
                first,
                last,
                key,
            )
            files[file.name] = digest(file)
        if i == 1 or i % 10 == 0 or i == len(symbols):
            print(early, i, len(symbols), "requests", loader.calls, flush=True)
    put(root / "manifest.json", dict(filings=docs, bars=files))


def collect(gap):
    loader = ck.Loader(max(1.05, gap))
    for early in (False, True):
        fetch(early, loader)


def inspect(early, *, partial=False):
    """Join prices, bound references, ST, suspension and unlock data on the actual decision dates."""
    base, root, raw = source(early)
    q = orders(base)
    a, _, _, _, _, _, _ = settled.context(early)
    known = read(root / "manifest.json") if not partial else None
    symbols = q.groupby("code")
    bar_checks = []
    issue_checks = []
    bar_map = {}
    total = 0
    for code, group in symbols:
        source_files = {
            key: root / "bars" / (code + "_" + key + ".json") for key in FIELDS
        }
        if partial and not all(file.exists() for file in source_files.values()):
            continue
        material = {}
        for key, file in source_files.items():
            if known:
                assert digest(file) == known["bars"][file.name]
            record = read(file)
            assert record["code"] == code and record["name"] == key
            assert (
                record["first"] == group.signal.min()
                and record["last"] == group["last"].max()
            )
            if key == "suspend_d":
                timetable = defaultdict(list)
                for item in record["rows"]:
                    timetable[item["trade_date"]].append(item["suspend_timing"])
                material[key] = {
                    d for d, times in timetable.items() if halted_at(times, "09:30")
                }
            else:
                material[key] = {row["trade_date"]: row for row in record["rows"]}
                assert len(material[key]) == len(record["rows"])

        releases, file = filings(None, group, root, raw)
        if known:
            assert digest(file) == known["filings"][code]
        total += releases["notices"]
        events = defaultdict(set)
        j = int(a.codes.searchsorted(code))
        assert a.codes[j] == code
        for row in group.drop_duplicates(["signal", "entry", "last"]).itertuples():
            first, stop = a.days.searchsorted([row.signal, row.last])
            assert a.days[first + 1] == row.entry and a.days[stop] == row.last
            events[row.signal].add("signal")
            events[row.entry].add("buy" if row.buy else "miss")
            if row.buy:
                assert (
                    row.signal < row.entry <= row.trigger < row.exit
                    and row.exit == row.last
                )
                for day in a.days[first + 2 : stop]:
                    events[str(day)].add("hold")
                events[row.exit].add("sell")
        for day, labels in sorted(events.items()):
            t = int(a.days.searchsorted(day))
            daily = material["daily"].get(day, {})
            limits = material["stk_limit"].get(day, {})
            factor = material["adj_factor"].get(day, {}).get("adj_factor")
            suspended = day in material["suspend_d"]
            special = day in material["stock_st"]
            issues = []
            quote = {}
            last_close = (
                int(round(float(a.features[t, j, 8]) * 100))
                if np.isfinite(a.features[t, j, 8])
                else None
            )
            for blob, field, expected, title in [
                (daily, "open", a.open[t, j], "op"),
                (daily, "high", a.high[t, j], "hi"),
                (daily, "low", a.low[t, j], "lo"),
                (daily, "close", last_close, "close"),
                (daily, "pre_close", a.ref[t, j], "ref"),
                (limits, "pre_close", a.ref[t, j], "official"),
                (limits, "up_limit", a.ceil[t, j], "upper"),
                (limits, "down_limit", a.floor[t, j], "lower"),
            ]:
                value = blob.get(field)
                actual = round(float(value) * 100) if value else None
                if actual != expected:
                    issues.append(title)
                quote[title] = actual
            if not factor or not np.isclose(
                float(factor), a.factor[t, j], rtol=1.0e-7, atol=1.0e-8
            ):
                issues.append("adjustment")
            if suspended or special:
                issues.append("halt" if suspended else "st")
            bar_map[code, day] = {
                **quote,
                "factor": factor,
                "halt": suspended,
                "st": special,
            }
            bar_checks.append(
                dict(
                    code=code,
                    day=day,
                    activities=",".join(sorted(labels)),
                    st=special,
                    halt=suspended,
                    discrepancy=",".join(issues),
                )
            )
            if labels.intersection(("buy", "miss")):
                visible = [
                    (ann, unlock)
                    for ann, unlock in releases["releases"]
                    if ann <= day <= unlock <= src.add(day, 30)
                ]
                recent = [
                    item
                    for item in releases["flags"]
                    if ck.strict.morning(item[0], item[1]) <= day
                ]
                opened = [item for item in recent if item[2] == "case"]
                unlock = [
                    item
                    for item in recent
                    if item[2] == "unlock" and item[0] >= src.add(day, -60)
                ]
                issue_checks.append(
                    dict(
                        day=day,
                        code=code,
                        bought="buy" in labels,
                        announced=len(visible),
                        cases=len(opened),
                        unlock_title=len(unlock),
                    )
                )
    if partial and not bar_checks:
        print("no complete issuers yet")
        return
    bars = pd.DataFrame(bar_checks)
    bad = bars[bars.discrepancy.ne("")]
    issues = pd.DataFrame(issue_checks)
    bad_entries = issues[issues.bought & issues.announced.gt(0)]
    meta = dict(
        era="early" if early else "current",
        symbols=bars.code.nunique(),
        symbol_days=len(bars),
        days=bars.day.nunique(),
        orders=len(issues),
        bought=int(issues.bought.sum()),
        wrong_bars=len(bad),
        unlocks=len(bad_entries),
        notices=int(total),
        cases=int((issues.bought & issues.cases.gt(0)).sum()),
        flagged_unlocks=int((issues.bought & issues.unlock_title.gt(0)).sum()),
    )
    print(meta, flush=True)
    if not bad.empty:
        print(bad.head(8).to_string(index=False))
    if partial:
        return
    assert len(issues) == len(q.drop_duplicates(["code", "entry"]))
    bars.to_csv(root / "days.csv", index=False)
    issues.to_csv(root / "filings.csv", index=False)
    meta.update(
        days_sha=digest(root / "days.csv"),
        filings_sha=digest(root / "filings.csv"),
        source=digest(root / "manifest.json"),
    )
    put(root / "counts.json", meta)
    assert not len(bad_entries)
    return bar_map


def recompute(folder, quotes):
    """Reconstruct normalized capital with decimal arithmetic, without reading the panel's prices."""
    from decimal import Decimal, localcontext

    daily = pd.read_csv(folder / "daily.csv", dtype={"day": str})
    orders = pd.read_csv(
        folder / "orders.csv",
        dtype={"signal": str, "entry": str, "trigger": str, "exit": str},
    )
    signals = {row.entry: row for row in orders.itertuples()}
    assert len(signals) == len(orders)
    with localcontext() as ctx:
        ctx.prec = 40
        bank = nav = peak = Decimal(1)
        dd = Decimal(0)
        shares = allocation = top = Decimal(0)
        age = 0
        previous = None
        maximum = 0
        held = None
        closed = wins = used = 0
        trigger = None
        for d in daily.itertuples():
            today = d.day
            if held is not None and trigger:
                assert today > trigger >= held.entry
                tick = quotes[held.code, today]
                floor = tick["lower"]
                if (
                    not tick["halt"]
                    and tick["hi"] > floor
                    and (tick["op"] > floor or not tick["st"])
                ):
                    assert today == held.exit and floor == held.ask
                    price = max(floor, tick["op"] if held.exit_print else tick["lo"])
                    # The legacy CSV divided the adjusted exit mark by its factor.
                    # Assert agreement to a small fraction of one fen, keep the integer quote.
                    assert abs(price - held.exit_price) < 1.0e-8, (
                        held.code,
                        today,
                        price,
                        held.exit_price,
                    )
                    bank += shares * price * Decimal(str(tick["factor"]))
                    wins += int(bank > allocation + Decimal("1e-12"))
                    closed += 1
                    held = None
                    trigger = None
            if today in signals:
                row = signals[today]
                assert held is None and row.signal == previous and previous < today
                assert nav == bank and row.eligible_morning
                tick = quotes[row.code, today]
                bid = tick["official"] - 1
                assert bid == row.limit and not tick["halt"] and not tick["st"]
                assert tick["lower"] <= bid < tick["upper"]
                if tick["lo"] < bid:
                    paid = min(bid, tick["op"] if row.opening_supported else tick["hi"])
                    assert paid == row.buy
                    allocation = bank
                    units = allocation / (2 * bid)
                    bank -= units * paid
                    assert bank >= allocation / 2 - Decimal("1e-34")
                    age = 0
                    held = row
                    top = paid * Decimal(str(tick["factor"]))
                    shares = units / Decimal(str(tick["factor"]))
                else:
                    assert row.buy == 0
                used += 1
            nav = bank
            if held is not None:
                tick = quotes[held.code, today]
                mark = tick["close"] * Decimal(str(tick["factor"]))
                nav += shares * mark
                top = max(mark, top)
                age += 1
                if not trigger:
                    if age >= (6 if held.branch == 2903 else 4) or (
                        held.branch == 1277 and mark * 100 <= top * 97
                    ):
                        assert held.trigger == today
                        trigger = today
            assert (held is not None) == bool(d.hold)
            peak = max(peak, nav)
            drawdown = 1 - nav / peak
            dd = max(dd, drawdown)
            maximum = max(
                maximum,
                abs(float(nav) - d.nav),
                abs(float(bank) - d.cash),
                abs(float(drawdown) - d.dd),
            )
            previous = today
        assert used == len(orders) and held is None and maximum < 1.0e-9
        assert wins == daily.won.sum() and closed == daily.closed.sum()
        return dict(
            days=len(daily),
            orders=len(orders),
            closed=closed,
            wins=wins,
            nav=str(nav),
            dd=str(dd),
            error=maximum,
        )


def audit(early):
    base, root, _ = source(early)
    quotes = inspect(early)
    info = read(root / "counts.json")
    assert info["wrong_bars"] == 0, (
        "Review differences before certifying a price or reference."
    )
    result = {}
    for file in sorted(base.glob("*/????????_????????/orders.csv")):
        folder = file.parent
        result[folder.relative_to(base).as_posix()] = recompute(folder, quotes)
    put(root / "ledgers.json", result)
    print(
        "cross-account",
        early,
        len(result),
        max(row["error"] for row in result.values()),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--fetch", action="store_true")
    action.add_argument("--partial", action="store_true")
    parser.add_argument("--gap", type=float, default=1.12)
    opt = parser.parse_args()
    if opt.fetch:
        collect(opt.gap)
    else:
        for early in (False, True):
            if opt.partial:
                inspect(early, partial=True)
            else:
                audit(early)
