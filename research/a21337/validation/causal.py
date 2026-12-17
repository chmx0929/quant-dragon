"""Independent daily reconstruction of lagged market indicators, fund flows and group members."""

from __future__ import annotations

import argparse
from functools import lru_cache
import numpy as np
import pandas as pd

from engine import a21337_flow as formula
from . import funds, observations
from . import extra, factors, flow, independent
from .data import DEV, OUT, load, put, read, digest, tape


class Audit:
    def __init__(self, a, with_flow=True):
        self.a = a
        self.market = factors.daily(a)
        self.flow = flow.get(a) if with_flow else None
        self.members = load("recent", "members")
        self.start = a.days.searchsorted("20220101")
        self.refs = read(extra.PATH / "fingerprints.json")
        self.keys = formula.BASIC + formula.FUNDS
        self.slices = [extra.C.index(k) for k in self.keys]
        self.n = 0
        self.disagreements = []
        self.missing = {}
        self.limit = 0.0
        self.flow_error = np.zeros(len(formula.COLUMNS), np.int64)
        self.peer_error = 0
        self.prior_error = 0
        self.evaluated = 0

    @lru_cache(maxsize=22)
    def source(self, idx):
        day = self.a.days[idx]
        path = extra.PATH / (day + ".npz")
        assert self.refs[day] == digest(path)
        with np.load(path) as z:
            assert z["day"].item() == day
            arr = z["frame"][:, self.slices]
        result = pd.DataFrame(arr, columns=self.keys, index=self.a.codes)
        return result

    def observe(self, a, t, panel, hist, z, market, eligible, codepos):
        recent = observations.recent_market(panel, hist, market)
        difference = {}
        for name, v in recent.items():
            target = self.market[t - 4 : t + 1, independent.MARKET.index(name)]
            d = float(np.max(np.abs(target - v)))
            if d > 1.0e-8:
                difference[name] = d
                self.prior_error += 1
        same = np.all(self.members[t - self.start] == panel.members, axis=1)
        peer_difference = int(np.sum(~same & panel.valid))
        self.peer_error += peer_difference
        m = self.a.valid[t, codepos]
        self.evaluated += int(m.sum())
        values = None
        if self.flow is not None:
            raw = {a.days[i]: self.source(i) for i in range(t - 19, t + 1)}
            values = funds.features(raw, panel, hist)
            old = self.flow[t - 60, codepos][m]
            new = values[m]
            bad = ~np.isclose(old, new, equal_nan=True, rtol=1.0e-6, atol=1.0e-6)
            with np.errstate(invalid="ignore"):
                self.limit = max(self.limit, float(np.nanmax(abs(old - new))))
            self.flow_error += bad.sum(axis=0)
            if bad.any():
                difference["different_flow_fields"] = int(bad.sum())
            miss = int(np.sum(np.isnan(new[:, 4])))
            self.missing[a.days[t]] = miss / len(new)
        if difference or peer_difference:
            self.disagreements.append(
                dict(day=a.days[t], peer_difference=peer_difference, details=difference)
            )
        self.n += 1
        return recent, values

    def report(self):
        return dict(
            n=self.n,
            days=len(self.disagreements),
            stocks=self.evaluated,
            peers=self.peer_error,
            market=self.prior_error,
            flow={k: v for k, v in zip(formula.COLUMNS, self.flow_error) if v},
            max_flow_difference=self.limit,
            maximum_missing=max(self.missing.values(), default=0.0),
            examples=self.disagreements[:8],
        )


def run(start, end, step):
    a = tape(end)
    audit = Audit(a)
    base = independent.audit(step, start, end, supplement=True, callback=audit.observe)
    findings = audit.report()
    put(
        OUT / f"raw_features_{start}_{end}_{step}.json", dict(main=base, extra=findings)
    )
    print(findings, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="20220101")
    parser.add_argument("--end", default=DEV)
    parser.add_argument("--step", type=int, default=1)
    args = parser.parse_args()
    run(args.start, args.end, args.step)
