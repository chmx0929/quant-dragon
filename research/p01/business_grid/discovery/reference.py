"""把按正式顺序筛完的每日首选接入同一逐日模拟器，核对 P01 12/4/19。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
from .common import ROOT
from . import manual, metrics
from ..settings import require


def set_control(account, pool="all", mode="online", source=None):
    a = account.a
    labels = (
        pd.read_parquet(ROOT / "fixed/selections.parquet") if source is None else source
    )
    x = labels[(labels.algo == mode) & (labels.book == "base")].copy()
    ix = x.t.to_numpy(int)
    col = x.j.to_numpy(int)
    x = x[~getattr(a.risk, pool)[ix, col]].drop_duplicates("t", keep="first")
    t = x.t.to_numpy(int)
    j = x.j.to_numpy(int)
    account.mode = mode
    account.kind = "fixed"
    account.scope = pool
    account.series = np.full((1, a.stop - a.begin), -1, np.int16)
    account.series[0, t - a.begin] = j
    shape = (a.stop, len(a.p.codes))
    account.wave = np.full(shape, -1, np.int16)
    account.theme = np.full(shape, -1, np.int16)
    account.quality = np.zeros(shape, np.uint8)
    account.wave[t, j] = x.wave.to_numpy(np.int16)
    account.theme[t, j] = x.k.fillna(-1).to_numpy(np.int16)
    clear = x.clear.eq(True).to_numpy(np.uint8)
    proof = x.audited.eq(True).to_numpy(np.uint8)
    account.quality[t, j] = (
        2 * clear
        + proof
        + 4 * x.strong.to_numpy(np.uint8)
        + 8 * x.weak.to_numpy(np.uint8)
    )
    sale = next(
        i
        for i, s in enumerate(account.sells)
        if s.hold == 4 and s.trail == 5 and s.protect == 1 and s.signals == 1
    )
    return manual.Rule(0, 0, 2, sale)


def control(account, pool, mode="online", source=None):
    rule = set_control(account, pool, mode, source)
    h, o = account.run(rule)
    v = metrics.split(h, o)
    q = pd.read_csv(ROOT / "fixed/summary.csv")
    q = q[
        (q.algo == mode)
        & (q["pool"] == pool)
        & (q.book == "base")
        & (q.market == "full")
    ].iloc[0]
    for k in ["n", "win", "equity", "dd", "late_equity", "late_dd"]:
        require(
            abs(q[k] - v[k]) < 1.0e-10,
            f"固定规则转换不符 {mode} {pool} {k} {q[k]} {v[k]}",
        )
    return SimpleNamespace(h=h, orders=o, rule=rule, stats=v)
