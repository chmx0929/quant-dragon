"""Capital-policy comparison on fixed signal dates and a fresh-start subperiod audit."""

from __future__ import annotations

import argparse
from pathlib import Path
from datetime import datetime, timezone
import numpy as np
import pandas as pd

from . import baseline as b, offers, evidence as ev, resilience as res, lock
from .data import END, tape, put, read, digest, ROOT as PROJECT

HOME = b.ROOT / "capital"
FILE = HOME / "approved_method.json"
PARTS = [
    ("20180101", "20191231"),
    ("20200101", "20211231"),
    ("20220101", "20231231"),
    ("20180101", "20231231"),
]
ALL = PARTS + [("20240101", END), ("20220101", END), ("20200101", END), ("20180101", END)]
BASE = "fixed_5000"
VOL = "vol_20_300"


def fraction(values, hold, period, bps):
    """values are daily percentage returns, ending at T. Missing history never increases exposure."""
    returns = values[-period:]
    returns = returns[np.isfinite(returns)]
    if len(returns) < period * 0.8:
        return 2500
    scale = float(np.std(returns.astype(float), ddof=1)) * np.sqrt(hold)
    return int(np.floor(min(5000.0, bps * 100.0 / max(1.0e-8, scale))))


def adjust(a, signal, method):
    if method.startswith("fixed_"):
        return res.prefund(signal, int(method.split("_")[1]))
    _, n, k = method.split("_")
    n, k = int(n), int(k)
    p, g, c = signal[:3]
    c = c.copy()
    c[:, :, 9] = 2500
    for t in np.flatnonzero(p[0, :, 0] >= 0):
        j = int(p[0, t, 0])
        v = a.features[max(0, t - n + 1) : t + 1, j, 0]
        c[0, t, 9] = fraction(v, c[0, t, 4], n, k)
    return p, g, c, *signal[3:]


def test(a, s, periods, variants):
    output = {}
    for method in variants:
        current = adjust(a, s, method)
        item = {}
        for t0, t1 in periods:
            df, rows = b.run(a, current, t0, t1)
            tag = t0 + "_" + t1
            idx = rows[rows[:, 7] > 0, 0].astype(int)
            shares = current[2][0, idx, 9]
            item[tag] = dict(
                **ev.summary(df),
                budget_min=shares.min() / 10000,
                budget_mean=shares.mean() / 10000,
                budget_max=shares.max() / 10000,
            )
        output[method] = item
    return output


def decided(result):
    half = list(result[BASE].values())
    variable = list(result[VOL].values())
    checks = dict(
        smaller=sum(y["dd"] <= x["dd"] for x, y in zip(half[:3], variable[:3])) == 3,
        profit=sum(y["gain"] >= x["gain"] for x, y in zip(half[:3], variable[:3])) >= 2,
        reduction=variable[3]["dd"] <= half[3]["dd"] * 0.85,
        efficiency=variable[3]["log_cagr_242"] >= 0.90 * half[3]["log_cagr_242"],
    )
    return dict(selected=VOL if all(checks.values()) else BASE, checks=checks)


def seal():
    if FILE.exists():
        raise FileExistsError("The capital and execution rules have already been decided")
    assert not (b.ROOT / "distant").exists()
    a = offers.proxy(tape(END), earlier=True)
    s = b.inputs(a)
    prelim = test(a, s, PARTS, [BASE, VOL])
    decision = decided(prelim)
    print(decision, flush=True)
    choice = lock.verified()
    assert (
        choice["selection_id"] == 1408
        and not read(ev.DEST / ev.TRIAL / "controls/decision.json")["passed"]
    )
    versions = []
    for name in (
        "CAPITAL.md",
        "EXECUTION_REVIEW.md",
        "sizing.py",
        "baseline.py",
        "resilience.py",
        "timing.py",
        "execution.py",
        "ladder.py",
        "incumbent.py",
        "../tuned2026/spec.py",
        "../tuned2026/model.py",
    ):
        versions.append((Path(__file__).parent / name).resolve())
    versions.append(PROJECT / "engine/a21337_peer.py")
    content = dict(
        utc=datetime.now(timezone.utc).isoformat(),
        source="a21337_tuned2026",
        source_fingerprint="68a2bb917a40d24f",
        prior_lock=digest(lock.FILE),
        rejected_candidate=1408,
        entry="one_fen_below_official_reference_all_day",
        exit="precommitted_floor_after_close_trigger",
        pricing="strict_through_and_adverse_missing_auction",
        selection=decision,
        development=prelim,
        sources={p.relative_to(PROJECT).as_posix(): digest(p) for p in versions},
    )
    put(FILE, content)
    FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n", encoding="ascii")
    print(digest(FILE), flush=True)


def method():
    assert digest(FILE) == FILE.with_suffix(".sha256").read_text().strip()
    contract = read(FILE)
    assert contract["prior_lock"] == digest(lock.FILE)
    for path, sig in contract["sources"].items():
        assert digest(PROJECT / path) == sig, path
    assert contract["selection"] == decided(contract["development"])
    return contract["selection"]["selected"]


def report():
    selected = method()
    a = offers.proxy(tape(END), earlier=True)
    s = b.inputs(a)
    opts = [f"fixed_{v}" for v in (2500, 3333, 5000, 7500, 10000)] + [
        f"vol_{n}_{k}" for n in (20, 60) for k in (200, 300, 400)
    ]
    values = test(a, s, ALL, opts)
    rows = []
    for name, summary in values.items():
        rows.extend(
            dict(method=name, selected=name == selected, range=k, **v) for k, v in summary.items()
        )
    table = pd.DataFrame(rows)
    table.to_csv(HOME / "comparison.csv", index=False)
    print(
        table[table.range.eq("20200101_" + END)]["method n rate gain dd budget_mean".split()]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--lock", action="store_true")
    opts = cli.parse_args()
    if opts.lock:
        seal()
    report()
