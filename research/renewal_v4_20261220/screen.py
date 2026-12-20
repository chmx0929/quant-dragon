"""分块回放。保存每组择优点、全串摘要和交叉检验所需参数，避免重复存每笔每日净值。"""

from __future__ import annotations

from hashlib import sha256
from time import monotonic

import numpy as np
import pandas as pd

from . import account as a
from . import rules as r
from . import score, storage

S = len(r.FAST)
W = S * 2
KEYS = "score stable clean simple reg auc reg_gain auc_gain efficiency".split()


def checked(A):
    # 可行性不以回测表现为条件。
    for b in (A[:, :S], A[:, S:W]):
        assert (b[:, 0] >= 0).all() and (b[:, 0] < 7).all()
        assert (b[:, 21] > b[:, 22]).all() and (b[:, 22] > 0).all()
        assert b[:, 10].min() >= 0 and b[:, 10].max() <= 10
        assert b[:, 9].min() >= 0 and b[:, 9].max() <= 12
        assert b[:, 20].min() > 0 and b[:, 3:5].min() > 0
        assert b[:, 25].min() > 0 and b[:, 19].max() < 100
    assert (A[:, 19] == 0).all() and (A[:, S + 19] > 0).all()
    assert A[:, W].min() >= 1 and A[:, W].max() <= 22 and abs(A[:, W + 1]).max() <= 45


def fingerprint(x, y):
    f = np.rint(np.column_stack([x[:, :6], y[:, :6]]) * 1.0e8).astype(np.int64)
    return pd.util.hash_pandas_object(pd.DataFrame(f), index=False).to_numpy()


def ranks(X, x, y):
    one = score.value(x, 887)
    two = score.value(y, 456)
    both = 0.4 * one + 0.6 * two
    regular = (
        (x[:, 3] >= 42)
        & (y[:, 3] >= 20)
        & (x[:, 16] > 0)
        & (y[:, 16] > 0)
        & (x[:, 21] > 0)
        & (y[:, 21] > 0)
    )
    stable = (
        both
        - 0.30 * abs(two - one - 0.5)
        - 0.4 * np.maximum(y[:, 9] - 0.37, 0)
        - 0.3 * np.maximum(x[:, 9] - 0.30, 0)
    )
    stable -= np.maximum(y[:, 1] - 0.06, 0) + np.maximum(x[:, 1] - 0.09, 0)
    simple = (
        (X[:, 8] <= 3)
        & (X[:, S + 8] == 0)
        & (X[:, W + 4] == 0)
        & (X[:, 26] == 0)
        & (X[:, S + 26] == 0)
        & (X[:, W + 1] != 0)
    )
    clean = (X[:, S + 23] != 1) & (X[:, W + 1] != 0)
    return dict(
        score=both,
        stable=np.where(regular, stable, -np.inf),
        clean=np.where(regular & clean, stable, -np.inf),
        simple=np.where(regular & simple, stable, -np.inf),
        reg=one,
        auc=two,
        reg_gain=x[:, 0],
        auc_gain=y[:, 0],
        efficiency=0.4 * x[:, 4] + 0.6 * y[:, 4],
    )


def leaders(f, values, n):
    k = np.flatnonzero(np.isfinite(values))
    if len(k) == 0:
        return k
    z = k[np.argsort(-values[k], kind="stable")]
    m = np.minimum(len(z), 8 * n)
    while True:
        t = z[:m]
        keep = np.sort(np.unique(f[t], return_index=True)[1])[:n]
        if len(keep) >= n or m == len(z):
            return t[keep]
        m = min(len(z), m * 8)


def compare(name, X, x, y, ids, n):
    f = fingerprint(x, y)
    rs = ranks(X, x, y)
    saved = {}
    wins = []
    for k, ord in rs.items():
        best = leaders(f, ord, n if k in KEYS[:4] else max(2, n // 4))
        for z in best:
            i = ids[z]
            wins.append(dict(family=name, by=k, idx=i, rank_value=ord[z]))
            if i not in saved:
                saved[i] = dict(
                    family=name,
                    idx=i,
                    **dict(zip(r.COLUMNS, X[z], strict=True)),
                    **score.pair(x[z], y[z]),
                    stable=rs["stable"][z] if np.isfinite(rs["stable"][z]) else -100.0,
                )
    return list(saved.values()), wins, f, rs["score"]


def analyze(src, blocks, keep=12, note=10):
    begin = monotonic()
    results = []
    leaders0 = []
    summary = []
    hashes = []
    digest = sha256()
    k = 0
    old = storage.get("reference", "summary").set_index(["sample", "tag"])

    def z(t):
        return np.vstack([old.loc[t, x].to_numpy(float) for x in ("L35", "L45_U")])

    v = score.points(z("strict"), z("recent"))
    for j, (name, arr) in enumerate(blocks):
        X = np.ascontiguousarray(arr, np.int32)
        checked(X)
        digest.update(X.tobytes())
        x, y = score.duo(src, X)
        rows, peak, f, rank = compare(name, X, x, y, np.arange(k, k + len(X)), keep)
        hashes.append(f)
        results.extend(rows)
        leaders0.extend(peak)
        summary.append(
            dict(
                family=name,
                begin=k,
                end=k + len(X),
                count=len(X),
                moment_keys=len(np.unique(f)),
                best=rank.max(),
                median=np.median(rank),
                q95=np.quantile(rank, 0.95),
                avg=rank.mean(),
                reg_best=x[:, 0].max(),
                auc_best=y[:, 0].max(),
                reg_avg=x[:, 0].mean(),
                auc_avg=y[:, 0].mean(),
                vs35=(rank > v[0]).sum(),
                vs45=(rank > v[1]).sum(),
                new=(X[:, S + 23] != 1).sum(),
            )
        )
        k += len(X)
        if j % note == 0:
            print(name, k, round(monotonic() - begin, 2), flush=True)
    assert np.isfinite(np.concatenate(hashes)).all()
    u = len(np.unique(np.concatenate(hashes)))
    print("完成", k, u, round(monotonic() - begin, 2), flush=True)
    z = pd.DataFrame(results)
    assert z.idx.is_unique
    top = pd.DataFrame(leaders0)
    top["rank"] = top.groupby(["family", "by"], sort=False).cumcount() + 1
    return dict(
        groups=pd.DataFrame(summary),
        settings=z,
        leaders=top,
        summary=pd.DataFrame(
            [
                dict(
                    count=k,
                    parameter_sha=digest.hexdigest(),
                    moments=u,
                    vs35=v[0],
                    vs45=v[1],
                )
            ]
        ),
    )


def top(table, key="stable", n=1, family=None):
    peaks = table["leaders"]
    rows = peaks[peaks["by"] == key]
    if family:
        rows = rows[rows.family.str.startswith(family)]
    z = (
        table["settings"]
        .set_index("idx")
        .loc[rows.sort_values("rank_value", ascending=False, kind="stable").idx]
    )
    return z.loc[
        ~pd.Series(
            fingerprint(
                z[["reg_" + k for k in a.FIELDS[:6]]].to_numpy(),
                z[["auc_" + k for k in a.FIELDS[:6]]].to_numpy(),
            ),
            index=z.index,
        ).duplicated()
    ].head(n)


def read(name):
    return {k: storage.get(name, k) for k in ("leaders", "settings")}


def champion(name, key="stable", family=None):
    return r.parse(top(read(name), key, 1, family)[r.COLUMNS].iloc[0])
