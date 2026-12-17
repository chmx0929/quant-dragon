"""Check prices against a restricted projection of completed historical ledgers.

The prior choice, risk clearance and exit triggers are inputs. This does not
certify historical availability of an exchange publication, issuer notice or
broker acknowledgement. No execution-day bars, volume, model execution masks
or auction result are arguments to issue().
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json

import pandas as pd

from config import a21337 as cfg
from online.a21337 import preopen, provider, risk
from .data import ROOT, OUT, digest, put, read

RELEASE = OUT / "release_results"
MASTER = ROOT / "data/alt/v7_security_master.pkl"
SOURCES = {
    "stk_limit": {"trade_date", "pre_close", "down_limit", "up_limit"},
    "stock_st": {"trade_date"},
    "suspend_d": {"trade_date", "suspend_type", "suspend_timing"},
}


@dataclass(frozen=True)
class Instruction:
    asof: str
    day: str
    symbol: str
    branch: int
    budget: float = 0.0
    entry_day: str = ""
    reason: str = ""


def integer(value):
    """Independent exact calculation, never round a non-tick quotation."""
    scaled = 100 * Decimal(str(value))
    if not scaled.is_finite() or scaled <= 0 or scaled != int(scaled):
        raise ValueError(value)
    return int(scaled)


def issue(job, listing, data, announced):
    """Only clipped security status, the official price bands and disclosed unlocks."""
    code, day = job.symbol, job.day
    assert set(data) == set(SOURCES)
    assert job.asof < day and risk.MAIN.fullmatch(code)
    assert listing[0] == "主板" and listing[1] < job.asof
    assert not listing[2] or listing[2] <= day
    for name, fields in SOURCES.items():
        assert all(
            set(row) == fields and row["trade_date"] == day for row in data[name]
        )
    assert all(ann <= day for ann, target in announced)
    assert len(data["stk_limit"]) == 1
    limits = pd.DataFrame(data["stk_limit"], index=[code])
    floor, ref, cap = (
        integer(limits.at[code, k]) for k in ("down_limit", "pre_close", "up_limit")
    )
    assert 0 < floor < ref < cap < 9999900
    halt = pd.DataFrame(data["suspend_d"], index=[code] * len(data["suspend_d"]))
    assert all(row["suspend_type"] == "S" for row in data["suspend_d"])
    if job.reason:
        assert job.entry_day <= job.asof and job.budget == 0
        pos = dict(
            code=code,
            name=code,
            entry_day=job.entry_day,
            exit_reason=job.reason,
            failed_exits=0,
            offer=cfg.OFFER,
        )
        (result,) = preopen.exit_checks([pos], limits, halt)
        assert result["submit"] and result["limit_fen"] == floor
        action = "sell"
    else:
        assert job.budget > 0 and not job.entry_day
        # A code is a placeholder for a name. Never use a most-recent ST name.
        master = pd.DataFrame(
            [dict(name=code, list_date=listing[1], delist_date=listing[2])],
            index=[code],
        )
        st = pd.DataFrame(index=[code] * len(data["stock_st"]))
        end = provider.add(day, cfg.UNLOCK_DAYS)
        blocked = (
            {code: ["临近解禁"]}
            if any(day <= target <= end for ann, target in announced)
            else {}
        )
        order = dict(
            code=code, name=code, cap_bp=cfg.BRANCHES[job.branch].cap, budget=job.budget
        )
        result = preopen.order_check(order, day, master, st, limits, halt, blocked)
        assert result["approved"] and not result["reasons"], (job, result)
        assert result["limit_fen"] == ref - 1 and result["budget"] == job.budget
        action = "buy"
    assert (result["reference_fen"], result["floor_fen"], result["ceiling_fen"]) == (
        ref,
        floor,
        cap,
    )
    return dict(
        day=day,
        asof=job.asof,
        code=code,
        side=action,
        branch=job.branch,
        reference=ref,
        bid_or_ask=result["limit_fen"],
        budget=job.budget,
    )


def instructions(folder):
    """Generate the next date via the session sequence. Ignore execution results."""
    dates = pd.read_csv(folder / "daily.csv", usecols=["day"], dtype=str).day.tolist()
    assert dates == sorted(set(dates))
    following = dict(zip(dates[:-1], dates[1:], strict=True))
    path = folder / "orders.csv"
    buys = pd.read_csv(path, usecols=["signal", "code", "branch", "budget"], dtype=str)
    for row in buys.itertuples():
        yield Instruction(
            row.signal,
            following[row.signal],
            row.code,
            int(row.branch),
            float(row.budget),
        )
    sells = pd.read_csv(
        path,
        usecols=["signal", "code", "branch", "trigger", "reason"],
        dtype=str,
        keep_default_na=False,
    )
    for row in sells.itertuples():
        if row.trigger:
            entry = following[row.signal]
            yield Instruction(
                row.trigger,
                following[row.trigger],
                row.code,
                int(row.branch),
                entry_day=entry,
                reason={"1": "持有到期", "2": "收盘回撤"}[row.reason],
            )
        else:
            assert row.reason == "0"


def clipped(folder, manifest, master, job):
    """Read only the three by-security tables listed above and the release dates."""
    day, code = job.day, job.symbol
    data = {}
    for key in SOURCES:
        file = folder / "independent/bars" / (code + "_" + key + ".json")
        assert digest(file) == manifest["bars"][file.name]
        raw = read(file)
        assert raw["code"] == code and raw["name"] == key
        assert raw["first"] <= day <= raw["last"]
        data[key] = [v for v in raw["rows"] if v["trade_date"] == day]
    announcements = []
    if not job.reason:
        base = OUT / "verified"
        if folder.name == "earlier":
            base /= "earlier"
        name = code + ".json"
        source = base / "verification/issuer" / name
        if not source.is_file():
            source = folder / "independent/issuer" / name
        assert digest(source) == manifest["filings"][code]
        raw = read(source)
        assert raw["code"] == code and raw["first"] <= day <= raw["last"]
        announcements = [(ann, date) for ann, date in raw["releases"] if ann <= day]
    market, begin, end = master[code]
    return (market, begin, end if end and end <= day else ""), data, announcements


def compare(folder, actual):
    """Read held-back dates and prices only after all proposed prices are fixed."""
    source = pd.read_csv(folder / "orders.csv", dtype=str, keep_default_na=False)
    assert len(actual) == len(source) + source.exit.ne("").sum()
    assert not actual.day.duplicated().any()
    prices = actual.set_index("day")
    prior = pd.read_csv(
        folder / "daily.csv", usecols=["day", "cash", "nav", "hold"], dtype={"day": str}
    ).set_index("day")
    for row in source.itertuples():
        buy = prices.loc[row.entry]
        assert buy.side == "buy" and buy.code == row.code and buy["asof"] == row.signal
        assert buy.reference == int(row.morning_ref) and buy.bid_or_ask == int(
            row.limit
        )
        assert row.eligible_morning == "True"
        close = prior.loc[buy["asof"]]
        assert close.hold == 0 and abs(close.cash - close.nav) < 1e-11
        assert abs(buy.budget - close.cash * cfg.BUDGET_BP / 10000) < 1e-11
        if row.exit:
            sell = prices.loc[row.exit]
            assert sell.side == "sell" and sell.code == row.code
            assert row.entry <= sell["asof"] == row.trigger < row.exit
            assert sell.bid_or_ask == Decimal(row.ask)
    return len(source), int(source.exit.ne("").sum())


def run():
    blocks = []
    windows = []
    master = pd.read_pickle(MASTER)["stocks"]
    for root in (RELEASE / "earlier", RELEASE):
        account = read(root / "independent/manifest.json")
        for folder in sorted(root.glob("*/????????_????????")):
            if not (folder / "orders.csv").is_file():
                continue
            label = folder.parent.name
            assert label in ("matched", "direct_only")
            group = [
                issue(job, *clipped(root, account, master, job))
                for job in instructions(folder)
            ]
            table = pd.DataFrame(group).sort_values("day").reset_index(drop=True)
            start, end = folder.name.split("_")
            blocks.append(table.assign(mode=label, start=start, end=end))
            windows.append(folder)
    all_orders = pd.concat(blocks, ignore_index=True)
    path = RELEASE / "preopen_quotes.csv"
    all_orders.to_csv(path, index=False, float_format="%.17g", lineterminator="\n")
    frozen = digest(path)
    comparisons = []
    for frame, folder in zip(blocks, windows, strict=True):
        projected = [
            [int(r.asof), int(r.day), r.code, r.side, int(r.branch), int(r.bid_or_ask)]
            for r in frame.itertuples(index=False)
        ]
        prices = sha256(
            json.dumps(projected, separators=(",", ":")).encode("ascii")
        ).hexdigest()
        buys, sells = compare(folder, frame)
        comparisons.append(
            dict(
                mode=folder.parent.name,
                start=folder.name[:8],
                end=folder.name[-8:],
                buys=buys,
                sells=sells,
                instructions_sha256=prices,
            )
        )
    assert digest(path) == frozen and len(comparisons) == 12
    common = ["day", "code", "side"]
    overlap = all_orders.groupby(common)
    for key in ("reference", "bid_or_ask"):
        assert overlap[key].nunique().max() == 1
    distinct = all_orders.drop_duplicates(common)
    totals = dict(
        source=frozen,
        securities=digest(MASTER),
        trials=comparisons,
        rows=int(len(all_orders)),
        unique=int(len(distinct)),
        buy=int((distinct.side == "buy").sum()),
        sell=int((distinct.side == "sell").sum()),
        modes=sorted(all_orders["mode"].unique()),
        fingerprint=cfg.FINGERPRINT,
        inputs=sorted(SOURCES),
    )
    put(RELEASE / "preopen_quotes.json", totals)
    print({key: val for key, val in totals.items() if key != "trials"})


if __name__ == "__main__":
    run()
