"""从已核验的原始面板生成只含当日收盘前信息的决策表，结算行情另列。"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple
from unittest.mock import patch

import numpy as np
import pandas as pd

from research.auction_v4_20261219.exposure import scale, stock
from research.d2w_v4_20261220.defensive import local_fast
from research.d2w_v4_20261220.designs import Lab, decode
from research.ladder_v4_20261220 import minutes
from research.ladder_v4_20261220.focus import series
from research.regime_v4_20261219 import panel

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
PRIOR = HERE.parent / "d2w_v4_20261220" / "results"
START, MAIN, G, R = 20170101, 20200101, 20230410, 20250116
OLD = ("v4", "S", "D2", "W", "A", "Safety")
RISK = ("flat", "D2", "A", "Safety", "invTR", "down", "sigma", "index", "combo")
ACT = ("D2", "K", "open", "v4", "S")
PIN = "6bbE464e1a8a854922dd0fbec7c62abc02840194f417a505e757e97b2d9996f5".lower()


class Tape(NamedTuple):
    day: np.ndarray
    code: np.ndarray
    leg: np.ndarray
    calm: np.ndarray
    weak: np.ndarray
    skip: np.ndarray
    budget: np.ndarray
    corr: np.ndarray
    bars: np.ndarray
    depth: np.ndarray


@dataclass
class Source:
    tape: Tape
    names: np.ndarray
    meta: pd.DataFrame
    audit: pd.DataFrame
    raw: dict


def check_plan():
    assert __debug__
    assert (
        sha256((HERE / "PLAN.md").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        == PIN
    )


def relative(v, level):
    return scale(
        np.where(np.isfinite(v), np.clip(level / np.maximum(v, 1e-6), 0.65, 1.20), 1.0)
    )


def prepare(p, lab):
    x = lab.a.x
    n = len(x.days)
    assert np.array_equal(p.days, lab.days)
    b = lab.fixed()
    b["Safety"] = lab.make(decode(1855425))
    old = {k: b["half_steady" if k == "S" else k][1][0].p for k in OLD}
    # 老规则和成熟情绪的非空日合并。当天两者都有信号时必须落在同一证券、同一分支。
    oid = old["v4"][:, 0].astype(int)
    mid = old["D2"][:, 0].astype(int)
    sid = np.where(mid == 0, oid, mid)
    for k, y in old.items():
        z = y[:, 0] != 0
        np.testing.assert_array_equal(y[z, 0], sid[z])
    ticker = x.stocks[np.abs(sid)]
    codes = np.unique(ticker[ticker != ""])
    pos = np.where(sid != 0, codes.searchsorted(ticker), -1).astype("i4")
    leg = (sid < 0).astype("i4")
    key = p.codes.searchsorted(codes)
    np.testing.assert_array_equal(p.codes[key], codes)
    # 按证券列抽取全部交易日，长停不裁切。
    bars = np.ascontiguousarray(p.bars(np.arange(n)[:, None], key[None, :]))
    weak = lab.mask
    skip = series(lab.u, "K")
    daily = lab.a.x.frame
    # 在原情绪专有信号日仅使用 v4、S 的原预算。新风险参数只处理成熟情绪门内首名。
    z = stock(lab.a, 20)[0]
    sv = daily.sse_1.rolling(20).std()
    ratio = (sv.shift().rolling(240, min_periods=120).median() / sv).to_numpy()
    mkt = scale(np.where(np.isfinite(ratio), np.clip(ratio, 0.65, 1.2), 1.0))

    def orig(length, target, slope):
        return lab.budget((length, target, slope, 1.0), flag=np.zeros(n, bool))

    sizing = np.stack(
        [
            np.ones(n),
            orig(14, 4, 0.5),
            orig(10, 3, 0.75),
            orig(5, 2.5, 0.75),
            relative(z.atr.to_numpy(), 4),
            relative(z.down.to_numpy(), 1.6),
            relative(z["std"].to_numpy(), 2.5),
            mkt,
            scale(np.sqrt(relative(z.down.to_numpy(), 1.6) * mkt)),
        ]
    )
    budget = np.zeros((len(ACT), len(RISK), n))
    for i, row in enumerate(sizing):
        budget[0, i] = np.where(mid != 0, scale(row * np.where(weak, 0.5, 1)), 0.0)
        budget[1, i] = np.where((mid != 0) & ~skip, row, 0.0)
        budget[2, i] = np.where(mid != 0, row, 0.0)
    for h, k in enumerate(("v4", "S"), 3):
        budget[h] = np.where(old[k][:, 0] != 0, old[k][:, 5] * 2, 0.0)
    for k, act, risk in zip(OLD, [3, 4, 0, 1, 0, 0], [0, 1, 1, 2, 2, 3], strict=True):
        r = old[k]
        np.testing.assert_array_equal(r[:, 0] != 0, budget[act, risk] > 0)
        zt = r[:, 0] != 0
        np.testing.assert_allclose(
            budget[act, risk, zt] * 0.5, r[zt, 5], rtol=0, atol=1e-12
        )
        np.testing.assert_allclose(r[zt, 5], 2 * r[zt, 6])
    calm = np.asarray(lab.a.calm, dtype=bool)
    np.testing.assert_array_equal(
        calm, (daily.drop_share.rolling(3).mean() < 0.02).to_numpy()
    )
    corr = correlations(bars, pos)
    frame = pd.DataFrame(
        dict(
            day=p.days,
            symbol=ticker,
            leg=leg,
            old=oid != 0,
            gate=mid != 0,
            calm=calm,
            d2=weak,
            k=skip,
            S_cut=daily.board.where(daily.day >= 20110101).rolling(5).sum().ge(60),
            **dict(zip(RISK, sizing, strict=True)),
        )
    )
    return (
        Tape(
            p.days,
            pos,
            leg,
            calm,
            weak,
            skip,
            budget,
            corr,
            bars,
            np.zeros((0, 0, 0), np.int32),
        ),
        codes,
        frame,
    )


def correlations(bars, pos):
    """用截至信号日的 20 或 60 日重叠收盘涨跌幅。覆盖不足按完全相关，禁止低相关加仓。"""
    n, k = bars.shape[:2]
    ref = bars[:, :, 0]
    rel = np.divide(bars[:, :, 4], ref, out=np.zeros_like(ref), where=ref > 0) - 1
    valid = (ref > 0) & (bars[:, :, 4] > 0) & (bars[:, :, 1] > 0)
    out = np.ones((2, n, k))
    for t in np.flatnonzero(pos >= 0):
        for h, w in enumerate([20, 60]):
            a = slice(max(0, t - w + 1), t + 1)
            keep = valid[a] & valid[a, pos[t], None]
            count = keep.sum(axis=0).clip(1)
            x = rel[a, pos[t], None] * keep
            y = rel[a] * keep
            x -= keep * x.sum(axis=0) / count
            y -= keep * y.sum(axis=0) / count
            den = np.sqrt((x * x).sum(axis=0) * (y * y).sum(axis=0))
            ok = (count >= int(0.75 * w)) & (den > 1e-12)
            out[h, t, ok] = (x * y).sum(axis=0)[ok] / den[ok]
    return out


def proofs(p, tape, codes, cap=17):
    """既有日线之外的分钟深度只作成交证据。缺证标记为 -1，普通路径不依赖深度。"""
    book = np.full((len(p.days), len(codes), 8), -1, np.int32)
    used = {}
    with patch.object(minutes, "local", local_fast):
        proof = minutes.MinuteEvidence(p)
        for i in np.flatnonzero((tape.code >= 0) & (p.days >= 20170101)):
            c = tape.code[i]
            for t in range(i + 1, min(len(p.days), i + cap + 1)):
                key = f"{codes[c]}_{p.days[t]}"
                if key in used:
                    continue
                q = tape.bars[t, c]
                if not (q[1] > 0 and q[6] > 0):
                    continue
                raw = proof.get(key)
                used[key] = raw
                if raw is None:
                    continue
                assert raw[:, 2].max() == q[2] and raw[:, 3].min() == q[3]
                for j, v in enumerate((1, 3, 5, 8)):
                    book[t, c, 2 * j] = (
                        np.sort(raw[:, 3])[v - 1] if v <= len(raw) else 99999999
                    )
                    book[t, c, 2 * j + 1] = (
                        np.sort(raw[:, 2])[-v] if v <= len(raw) else 0
                    )
    log = pd.DataFrame(
        [
            dict(
                symbol=k.split("_")[0],
                day=int(k.split("_")[1]),
                minutes=0 if d is None else len(d),
                sha256=""
                if d is None
                else sha256(d.astype("<i8").tobytes()).hexdigest(),
            )
            for k, d in used.items()
        ]
    )
    return book, log, used


def source(early=False):
    check_plan()
    p = panel.restore(early)
    lab = Lab.from_panel(p, early)
    return build(p, lab)


def build(p, lab):
    early = p.early
    t, c, f = prepare(p, lab)
    dep, log, used = (
        proofs(p, t, c)
        if not early
        else (np.full((*t.bars.shape[:2], 8), -1, np.int32), pd.DataFrame(), {})
    )
    return Source(t._replace(depth=dep), c, f, log, used)
