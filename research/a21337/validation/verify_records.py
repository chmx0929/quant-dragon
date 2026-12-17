"""Verify the shipped records without credentials, local research caches or third-party packages.

This tests internal integrity and accounting identities. A local manifest is not a
digital signature, a timestamp authority or proof of point-in-time availability.
"""

from __future__ import annotations

import hashlib
import json
from math import isclose, prod
import re

from config import a21337 as cfg

from . import tables

ROOT = tables.HERE.parents[2]
HTML = ROOT / "docs/A21337_REVIEW.html"


def require(condition, context):
    if not condition:
        raise ValueError(f"Inconsistent release evidence: {context}")


def read(name):
    return json.loads((tables.DATA / name).read_bytes())


def check_hash(path, expected):
    require(path.resolve().is_relative_to(ROOT), path)
    require(hashlib.sha256(path.read_bytes()).hexdigest() == expected, path)


def verify_manifest():
    guide = read("manifest.json")
    for name, expected in guide["records"].items():
        check_hash(tables.DATA / name, expected)
    check_hash(HTML, guide["review"])
    chosen = read("decisions.json")
    for version in (guide, chosen["deployed"]):
        require(version["profile"] == cfg.RULE_PROFILE, "profile")
        require(version["fingerprint"] == cfg.FINGERPRINT, "fingerprint")
    require(guide["handoff"] == cfg.HANDOFF_SHA, "handoff")
    require(guide["handoff_input"] == cfg.HANDOFF_INPUT_SHA, "handoff input")
    require(chosen["incumbent"]["sha"] == cfg.CAPITAL_SHA, "sizing")
    require(chosen["deployed"]["budget"] == cfg.BUDGET_BP, "budget")
    require(chosen["deployed"]["seeds"] == cfg.SEEDS, "seeds")
    for name, expected in cfg.SEEDS.items():
        path = ROOT / "config/a21337_data" / (name + ".json")
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        require(hashlib.sha256(raw).hexdigest() == expected, path)
    require(chosen["deployed"]["receipt_cutoff"] == cfg.MORNING_STOP, "cutoff")
    sources = set()
    for group in (
        guide["execution"],
        chosen["frozen"]["sources"],
        chosen["incumbent"]["sources"],
    ):
        for name, expected in group.items():
            check_hash(ROOT / name, expected)
            sources.add(name)
    doc = tables.DOCUMENT.read_text(encoding="utf8")
    require(tables.update(doc) == doc, "rendered tables")
    return len(sources), len(guide["records"])


def close(a, b, context, tol=3e-9):
    # The page stores daily NAV and per-trade returns rounded to nine decimals.
    require(isclose(float(a), float(b), abs_tol=tol, rel_tol=tol), (context, a, b))


def stats(days, nav, trades, ref, name):
    start = 1.0 if not days[0] else nav[days[0] - 1]
    high = start
    dd = 0.0
    for i in days:
        require(nav[i] > 0, (name, i))
        high = max(high, nav[i])
        dd = max(dd, 1 - nav[i] / high)
    wins = sum(x["portfolio_gain"] > 0 for x in trades)
    require(len(days) == int(ref["trading_days"]), name)
    require(len(trades) == int(ref["n"]) and wins == int(ref["w"]), name)
    if trades:
        close(wins / len(trades), ref["rate"], name)
    close(dd, ref["dd"], name)
    close(nav[days[-1]] / start - 1, ref["gain"], name)


def verify_path(data, mode, start, block, rows):
    days = [int(d) for d in block["days"]]
    order = {day: i for i, day in enumerate(days)}
    packet = block[mode]
    name = mode, start
    nav = packet["nav"]
    require(days == sorted(order) and len(days) == len(nav), name)
    previous = -1
    trades = []
    for raw in packet["trades"]:
        x = dict(zip(data["fields"], raw, strict=True))
        key = name, x["signal"], x["code"]
        entry = order[x["entry"]]
        require(entry == order[x["signal"]] + 1 and entry > previous, key)
        require(x["limit"] == x["morning_ref"] - 1 and x["eligible_morning"], key)
        if not x["buy"]:
            require(x["low"] >= x["limit"] and x["sell"] is None, key)
            close(nav[entry], nav[entry - 1], key)
            previous = entry
            continue
        require(0 < x["low"] <= x["buy"] <= x["limit"] and x["low"] < x["limit"], key)
        require(x["sold"] >= x["ask"] > 0, key)
        trigger, exit_index = order[x["trigger"]], order[x["sell"]]
        require(entry <= trigger < exit_index, key)
        require(exit_index - trigger - 1 == x["extra_days"], key)
        require(trigger - entry + 1 == x["holding_days"], key)
        leg = cfg.BRANCHES[x["branch"]]
        require(
            x["holding_days"] == leg.hold
            or (leg.trail and x["holding_days"] < leg.hold),
            key,
        )
        fraction = cfg.BUDGET_BP / 10_000 * x["buy"] / x["limit"]
        close(fraction, x["used_fraction"], key)
        close(fraction * x["adjusted_return"], x["portfolio_gain"], key)
        close(fraction * x["first_day_stock"], x["first_day_portfolio"], key)
        close(nav[entry] / nav[entry - 1] - 1, x["first_day_portfolio"], key)
        close(nav[exit_index] / nav[entry - 1] - 1, x["portfolio_gain"], key)
        trades.append(x)
        previous = exit_index
    close(prod(1 + x["portfolio_gain"] for x in trades), nav[-1], name, 1e-7)
    years = sorted({str(day)[:4] for day in days})
    for period in ["total", *years]:
        full = period == "total"
        indices = [i for i, d in enumerate(days) if full or str(d).startswith(period)]
        closed = [x for x in trades if full or str(x["sell"]).startswith(period)]
        key = mode, start, period
        actual = packet["total"] if full else packet["annual"][period]
        for reference in (rows[key], actual):
            stats(indices, nav, closed, reference, key)
    return len(packet["trades"]), len(trades)


def verify_prices(data):
    """Match the review's dates, directions and quotes with the blind reconstruction."""
    proof = read("cross_checks.json")["clocks"]["preopen"]
    require(proof["fingerprint"] == cfg.FINGERPRINT, "preopen configuration")
    require(proof["inputs"] == ["stk_limit", "stock_st", "suspend_d"], "market inputs")
    unique = {}
    total = 0
    require(len(proof["trials"]) == 2 * len(data["periods"]), "morning paths")
    for start, period in data["periods"].items():
        for mode in ("matched", "direct_only"):
            (ref,) = [
                item
                for item in proof["trials"]
                if item["start"] == start and item["mode"] == mode
            ]
            outcomes = period[mode]["trades"]
            planned = []
            for raw in outcomes:
                x = dict(zip(data["fields"], raw, strict=True))
                for side, previous, day, price in (
                    ("buy", "signal", "entry", "limit"),
                    ("sell", "trigger", "sell", "ask"),
                ):
                    if not x[day]:
                        require(side == "sell" and not x["buy"], x["signal"])
                        continue
                    key = x[day], x["code"], side
                    require(unique.setdefault(key, x[price]) == x[price], key)
                    planned.append([x[previous], *key, x["branch"], x[price]])
            require(str(period["days"][-1]) == ref["end"], start)
            require(len(outcomes) == ref["buys"], start)
            require(len(planned) == ref["buys"] + ref["sells"], start)
            encoded = json.dumps(planned, separators=(",", ":")).encode("ascii")
            require(
                hashlib.sha256(encoded).hexdigest() == ref["instructions_sha256"],
                (mode, start, "preopen"),
            )
            total += len(planned)
    require(total == proof["rows"] and len(unique) == proof["unique"], "morning rows")
    for side in ("buy", "sell"):
        require(sum(k[2] == side for k in unique) == proof[side], side)
    return len(unique)


def verify_drills(data, evidence):
    """Match the isolated production replay against the original direct-auction ledger."""
    first = evidence["handoff_drill"]
    period = data["periods"]["20250116"]
    case = evidence["book_drill"]
    for row in (first, case):
        require(
            row["profile"] == cfg.RULE_PROFILE
            and row["fingerprint"] == cfg.FINGERPRINT,
            "drill profile",
        )
    require(
        first["handoff"] == cfg.HANDOFF_SHA
        and first["prior_days"] == cfg.HISTORY_DAYS - 1,
        "drill handoff",
    )
    require(
        first["synthetic_days"] == 1
        and first["calls"]["daily"] == 1
        and sorted(first["table_width"].values()) == [10, 13, 17, 20],
        "handoff inputs",
    )
    for field in ("no_live_writes", "fixture_only", "tamper_rejected", "idempotent"):
        require(first[field] is True, field)
    for field in (
        "simulated_file_dates",
        "precomputed_features_and_vetoes",
        "labels_simulated",
        "files_unchanged",
    ):
        require(case[field] is True, field)
    require(
        case["real_dispatches"] == case["real_feishu_writes"] == 0,
        "unapproved live effects",
    )
    source = read("reconciliation.json")["20250116_matched"]["inputs"]
    for key in ("daily", "orders"):
        require(case[key + "_sha"] == source[key + ".csv"], ("drill source", key))
    plan = period["matched"]
    total = plan["total"]
    require(
        case["start"] == total["begin"] and case["end"] == total["end"], "drill dates"
    )
    n = len(period["days"])
    require(n == case["days"] == case["offline_recomputed"] == 456, "drill length")
    require(
        case["simulated_rows"] == case["idempotent_retries"] == 4 * n
        and case["simulated_annual_tabs"] == 12,
        "drill table coverage",
    )
    require(
        case["closed"] == case["buys"] == total["n"] and case["won"] == total["w"],
        "drill settlement",
    )
    require(
        case["buys"] + case["unfilled"] == len(plan["trades"])
        and case["dispatches"] == len(plan["trades"]) + case["closed"],
        "drill orders",
    )
    require(0 <= case["maximum_daily_error"] < 1e-10, "drill discrepancy")
    close(case["gain"], total["gain"], "drill gain")
    close(case["drawdown"], total["dd"], "drill drawdown")
    return n


def verify():
    sources, files = verify_manifest()
    raw = HTML.read_text(encoding="utf8")
    groups = re.findall(
        r'<script type="application/json" id="payload">(.*?)</script>', raw, re.S
    )
    require(len(groups) == 1, HTML)
    data = json.loads(groups[0])
    require(
        data["profile"] == cfg.RULE_PROFILE and data["fingerprint"] == cfg.FINGERPRINT,
        HTML,
    )
    require(sorted(data["periods"]) == list(tables.WINDOWS), "windows")
    years = {
        (x["variant"], x["window"], x["period"]): x for x in tables.rows("annual.csv")
    }
    tests = [
        verify_path(data, mode, start, block, years)
        for start, block in data["periods"].items()
        for mode in ("matched", "direct_only")
    ]
    return dict(
        profile=cfg.RULE_PROFILE,
        sources=sources,
        records=files,
        paths=len(tests),
        unique_instructions=verify_prices(data),
        simulated_days=verify_drills(data, read("cross_checks.json")["clocks"]),
        order_rows=sum(x for x, _ in tests),
        closed_rows=sum(y for _, y in tests),
    )


if __name__ == "__main__":
    print(json.dumps(verify(), sort_keys=True))
