"""Build a compact chronological research tape. No order files or network access."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from ..common import ROOT, SRC, OLD, OUT as PREV, assets, load

ARTIFACTS = ROOT / "artifacts/a21337_validation_20261217"
OUT = ARTIFACTS / "confirmed"
STORE = ARTIFACTS / "tape"
DEV = "20231231"
END = "20261204"
YEARS = tuple(range(2020, 2027))
DAYS = ("past", "recent")
NAMES = "r1 r3 r5 r10 r20 body loc amount price vol5 vol10 vol20 ma5 ma10 ma20 high10 high20 low10 low20 prev5 prev10 prev20 votes gap n strength stable core g1 g3 g5 g10 g20 breadth lead dispersion".split()
FIELDS = {
    "open": "i4",
    "low": "i4",
    "high": "i4",
    "ref": "i4",
    "ceil": "i4",
    "floor": "i4",
    "cap": "f4",
    "valid": "?",
    "eligible": "?",
    "buy": "?",
    "allowed": "?",
    "sale": "?",
    "auction": "?",
    "opening": "f8",
    "mark": "f8",
    "factor": "f8",
    "features": "f4",
}


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def put(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False, default=lambda v: v.item())
        + "\n",
        encoding="utf8",
    )
    tmp.replace(path)


def read(path):
    return json.loads(Path(path).read_bytes())


def cents(a):
    return np.rint(100 * np.where(np.isfinite(a), a, 0)).astype(np.int32)


def make():
    from research.p01.business_grid.discovery import prior_features as prior, month_shuffle as ms
    from research.p01.verify_online import PRICE, HASH

    assert digest(PRICE) == HASH
    STORE.mkdir(parents=True, exist_ok=True)
    codes = np.unique(np.concatenate([load(tag, "graph_codes") for tag in DAYS]))
    days = np.concatenate([load(tag, "graph_days") for tag in DAYS])
    assert (days[1:] > days[:-1]).all() and days[-1] == END and len(codes) < 32760
    np.save(STORE / "days.npy", days)
    np.save(STORE / "codes.npy", codes)
    fields = {}
    for key, dtype in FIELDS.items():
        shape = (len(days), len(codes)) + ((len(NAMES),) if key == "features" else ())
        fields[key] = np.lib.format.open_memmap(
            STORE / (key + ".npy"), mode="w+", dtype=dtype, shape=shape
        )
        if dtype[0] == "f":
            fields[key][:] = np.nan
        else:
            fields[key][:] = 0
    markets = []
    for tag in DAYS:
        dates = load(tag, "graph_days")
        tickers = load(tag, "graph_codes")
        hist = assets(tag)
        p = hist.p
        first = p.pos[dates[0]]
        span = slice(first, first + len(dates))
        assert np.array_equal(np.array(p.days)[span], dates)
        assert np.array_equal(tickers, np.array(p.codes))
        i = days.searchsorted(dates[0])
        ix = slice(i, i + len(dates)), codes.searchsorted(tickers)
        q = pd.read_csv(PREV / tag / "market.csv", dtype={"day": str})
        assert np.array_equal(q.day, dates)
        markets.append(q)
        cap = np.load((prior.STORE if tag == "past" else SRC) / "daily_cap.npy", mmap_mode="r")
        mapping = [p.all_col.get(c, -1) for c in tickers]
        total = cap[span][:, mapping].copy()
        total[:, np.asarray(mapping) < 0] = np.nan
        fields["cap"][ix] = total
        assert np.array_equal(p.open[span], load(tag, "raw_open"), equal_nan=True)
        for name in ("valid", "eligible", "sale", "mark", "opening"):
            fields[name][ix] = load(tag, name)
        fields["buy"][ix] = np.isfinite(load(tag, "gap"))
        close, pre = ms.eligibility(hist)[1]
        # 竞价涨停后可能下探到当日挂单价，不能用开盘涨停来事后撤销这类交易。
        with np.load(OLD / "announced/basis" / tag / "base.npz", allow_pickle=False) as base:
            assert np.array_equal(base["codes"], tickers) and np.array_equal(base["days"][span], dates)
            permitted = (
                base["valid"]
                & ~base["open"]
                & ~hist.risk.morning
                & ~pre
                & p.seasoned
                & ~p.halted
                & p.bounded
            )
            assert np.array_equal(
                load(tag, "eligible"),
                (p.available & p.bounded & ~p.halted & np.isfinite(p.ret) & ~hist.risk.all & ~close)[
                    span
                ],
            )
        assert np.array_equal(
            np.isfinite(load(tag, "gap")),
            (
                permitted
                & (p.open > 0)
                & (p.open >= p.floor - 1e-8)
                & (p.open < p.ceiling - 1e-8)
                & (p.pre_close > 0)
            )[span],
        )
        fields["allowed"][ix] = permitted[span]
        fields["factor"][ix] = p.factor[span]
        for field, key in (
            ("open", "open"),
            ("high", "high"),
            ("ref", "pre_close"),
            ("floor", "floor"),
            ("ceil", "ceiling"),
        ):
            fields[field][ix] = cents(getattr(p, key)[span])
        if tag == "recent":
            with np.load(PRICE, allow_pickle=False) as z:
                assert np.array_equal(z["codes"], tickers) and np.array_equal(z["days"][span], dates)
                low = z["low"][span]
            match = np.load(SRC / "opening/shares.npy", mmap_mode="r")
            assert match.shape == p.open.shape
            fields["auction"][ix] = match[span] > 0
        else:
            low = p.low[span]
        fields["low"][ix] = cents(low)
        x = load(tag, "features")
        assert np.allclose(p.close[span], x[:, :, 8], equal_nan=True, rtol=1e-6)
        for j in range(0, len(dates), 64):
            n = min(64, len(dates) - j)
            fields["features"][i + j : i + j + n, ix[1], :] = x[j : j + n]
        if tag == "past":
            common_dates = np.array(p.days)[-200:]
            oldcodes = np.array(p.codes)
            oldfactor = p.factor[-200:].copy()
            oldclose = p.close[-200:].copy()
        else:
            assert np.array_equal(np.array(p.days)[first - 200 : first], common_dates)
            common, a, b = np.intersect1d(oldcodes, tickers, return_indices=True)
            now = p.factor[first - 200 : first, b]
            both = np.isfinite(now) & np.isfinite(oldfactor[:, a])
            assert np.allclose(now[both], oldfactor[:, a][both], rtol=1e-6)
            px = p.close[first - 200 : first, b]
            both = np.isfinite(px) & np.isfinite(oldclose[:, a])
            assert np.allclose(px[both], oldclose[:, a][both], rtol=1e-6)
        print(tag, "days", len(dates), "tickers", len(tickers), flush=True)
        del p, low, total, hist, permitted, pre, close
    frame = pd.concat(markets, ignore_index=True)
    frame.to_csv(STORE / "market.csv", index=False)
    a = SimpleNamespace(**fields)
    assert not (a.eligible & ~a.valid).any()
    valid = a.buy
    assert np.all(a.ref[valid] > 0) and np.all(a.factor[valid] > 0)
    assert np.all(a.low[valid] <= a.open[valid]) and np.all(a.low[valid] > 0)
    assert np.all(a.high[valid] >= a.open[valid])
    for field in fields.values():
        field.flush()
    report = dict(
        n_days=len(days),
        n_codes=len(codes),
        eligible=int(a.eligible.sum()),
        cols=NAMES,
        begin=str(days[0]),
        end=str(days[-1]),
        files={p.name: digest(p) for p in sorted(STORE.glob("*.npy"))},
    )
    report["files"]["market.csv"] = digest(STORE / "market.csv")
    put(STORE / "index.json", report)
    print("stored", report["n_days"], report["n_codes"], report["eligible"], flush=True)


def tape(until=DEV):
    if until > DEV:
        identity = OUT / "freeze.json"
        if (
            not identity.exists()
            or not identity.with_suffix(".sha256").exists()
            or digest(identity) != identity.with_suffix(".sha256").read_text(encoding="ascii").strip()
        ):
            raise ValueError("先锁定候选和评估，再取后续年份")
    info = read(STORE / "index.json")
    assert info["cols"] == NAMES

    def get(name):
        return np.load(STORE / (name + ".npy"), mmap_mode="r", allow_pickle=False)

    d = get("days")
    n = int(d.searchsorted(until, "right"))
    m = pd.read_csv(STORE / "market.csv", dtype={"day": str}, nrows=n)
    assert np.array_equal(m.day, d[:n])
    data = SimpleNamespace(
        days=d[:n], codes=get("codes"), market=m, n=n, **{key: get(key)[:n] for key in FIELDS}
    )
    policy = read(STORE / "continuity.json")
    assert policy["checksum"] == digest(STORE / "continuity.npz")
    assert policy["calendar"] == digest(STORE / "days.npy") and policy["codes"] == digest(
        STORE / "codes.npy"
    )
    with np.load(STORE / "continuity.npz") as extra:
        data.eligible = data.eligible & ~extra["close"][:n]
        data.allowed = data.allowed & ~extra["morning"][:n]
        data.buy = data.buy & data.allowed
    data.risk_revision = policy["checksum"]
    # This veto only concerns orders already pinned at the prior close. It cannot change the signal.
    evidence = STORE / "preopen.json"
    if evidence.exists():
        contract = read(evidence)
        assert contract["dates"] == policy["calendar"] and contract["codes"] == policy["codes"]
        assert contract["rejected"] == digest(STORE / "preopen.npz")
        with np.load(STORE / "preopen.npz") as archive:
            matched = ~archive["rejected"][:n]
        data.references = matched
        data.allowed = data.allowed & matched
        data.buy = data.buy & matched
        data.sale = data.sale & matched
        data.executable = data.valid & matched
    elif until > DEV:
        raise RuntimeError("missing morning reference audit")
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--check", action="store_true")
    if cli.parse_args().check:
        for k, h in read(STORE / "index.json")["files"].items():
            assert digest(STORE / k) == h, k
        print("input hashes verified")
    else:
        make()
