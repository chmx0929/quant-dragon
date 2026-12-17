"""Rank only development results. After locking, this command cannot change the winner."""

from __future__ import annotations
import numpy as np
import pandas as pd

from . import lock, shortlist
from .data import read, put


def rank():
    root = shortlist.ROOT
    candidates = pd.read_csv(root / "stress.csv")
    surface = pd.read_csv(root / "neighborhood.csv")
    policies = read(root / "policies.json")
    assert len(policies) == len(candidates) == len(surface)
    u = candidates.merge(surface, on="id", validate="one_to_one")
    # Stress includes the development rank and the risk in the two earliest, short-history runs.
    # Reward a broad neighbourhood of annual gains and a lower drawdown under stressed execution.
    score = 0.55 * u.stress + 0.35 * u.neighbor_score + 0.10 * u.selection
    downside = np.maximum(0.0, u.full_dd - 0.25) + 0.6 * np.maximum(0.0, u.loss75 - 0.25)
    downside += 0.40 * np.maximum(0.0, -np.minimum(u.y2018, u.y2019))
    downside += 0.35 * np.maximum(0.0, 0.9 - u.all_positive) + 0.40 * np.maximum(
        0.0, u.ann - u.model_ann - 0.08
    )
    u["final_score"] = score - downside
    u["engine_count"] = [len(lock.models(policies[i])) for i in u.id]
    u["final_score"] -= np.maximum(0, u.engine_count - 4) * 0.006
    u.sort_values(["final_score", "id"], ascending=[False, True], inplace=True)
    return u


def save():
    if lock.FILE.exists():
        raise FileExistsError("A policy is locked")
    u = rank()
    best = int(u.id.iloc[0])
    root = shortlist.ROOT
    u.to_csv(root / "results.csv", index=False, float_format="%.9g")
    policy = read(root / "policies.json")[best]
    put(root / "selected.json", dict(id=best, decision=policy, models=lock.models(policy)))
    print(best, policy, flush=True)
    print(
        u.drop_duplicates(["family", "signal", "mask", "switch"])
        .head(12)[
            "id family mask signal switch gate entry ask final_score full_ann full_dd full_wr model_ann guard_ann replace_ann second_ann loss75".split()
        ]
        .round(3)
        .to_string(index=False)
    )


if __name__ == "__main__":
    save()
