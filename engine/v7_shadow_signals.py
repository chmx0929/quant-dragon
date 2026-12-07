"""Two forward paper signals from the full production breakout candidate pool."""
from __future__ import annotations

import numpy as np


def shadow_signals(date, prior_close_date, candidates, closes_before_signal):
    """Filter before picking either winner. Equal official ranks retain visitation order."""
    rows = []
    for candidate in candidates:
        code = candidate["code"]
        prior = np.asarray(closes_before_signal[code][-56:], dtype=float)
        valid = len(prior) == 56 and np.all(np.isfinite(prior) & (prior > 0))
        averages = [float(prior[-w:].mean()) for w in (7, 28, 56)] if valid else [None] * 3
        bull = bool(valid and averages[0] > averages[1] > averages[2])
        rows.append(dict(candidate={k: v for k, v in candidate.items() if k != "_rank"},
                         rank=list(candidate["_rank"]), prior_ma=averages, bull=bull))
    groups = {}
    for name, eligible in (("train_net", rows), ("stock_bull_7_28_56", [row for row in rows if row["bull"]])):
        first = max(eligible, key=lambda row: row["rank"], default=None)
        groups[name] = dict(candidate=first["candidate"] if first else None, eligible_count=len(eligible))
    return dict(date=date, prior_close_date=prior_close_date, ma_windows=[7, 28, 56],
                groups=groups, complete_pool=rows)
