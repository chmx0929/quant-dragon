"""复用封存首名和行情。发展期的窄表放在一次性目录，正式复核用原始面板重建。"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import design as d
from research.multi_v4_20261220.universe import Tape
from research.regime_v4_20261219 import inputs

ROOT = Path(__file__).resolve().parent
BASE = ROOT.parents[1]
FIRST = 20230410
END = 20261204
DIRECT = 20250116
PINS = {
    "PLAN.md": "cdcf7ad72a84430e4e10b5fe726156a3a4016be3a7da8f4c4a684972082e3354",
    "GRID_PLAN.md": "8ee7f1a2812c21658927e0aee050d8ebba1b66fe5741edf5beee8650f16ab4fa",
}

PINS["EARLY_NOTE.md"] = (
    "70a50e33750bfd82fcff36ece87fcd59ceef608753e31c59121515b6ed509eb5"
)

PINS["CROSS_PLAN.md"] = (
    "0d815bd61d65ea7d30504fd57a61c69fae22ae4dec6472a6dfc461cc43f5f8a8"
)

PINS["WIDE_PLAN.md"] = (
    "c406eb0300d2cb7d24b20317db65da90167ddf6c143f3c5747dbaae5ce4ea72d"
)

PINS["LOCAL_PLAN.md"] = (
    "9287388331001896c085b13efc745d529fae646577a5ba2f9efb0abc36216544"
)

PINS["EXTENSION_PLAN.md"] = (
    "101a96ca3cc8c71925c6e1d86fbdea8f64e1e71832eec1fb805fecdbc37ce9f4"
)

PINS["CHECK_PLAN.md"] = (
    "46ff305f2ead2a20917aec3bc8e508d8556a56e389856a5ce1b8995410b99aac"
)

PINS["RESILIENCE_PLAN.md"] = (
    "8da7e582811af535d409ffdae5d253a2cb61eab11c7ecd623e69c83380b0f756"
)

PINS["RESELECT.md"] = "d5e796eb1b66687bc7bcad067720aa3f8fa0d936db6df5c425b2552c24087dd2"

PINS["MATCHED_PLAN.md"] = (
    "72def03b7884dc3e9e0f915e03ab258e123622df67830fcfe4a76cf0239a6ba2"
)

PINS["TIERS.md"] = "daea7f58b9877195dd2ca03e093d47c2103037b595fc87cfb0dfe3b76a184ce3"

PINS["BLOCKED_PLAN.md"] = (
    "6af70a6ed40e7a8929612f6f91d0ada7603b77b28528639969e65bfe6f9be02e"
)

PINS["FINAL_PLAN.md"] = (
    "7e724e49e2751f11f0a025715fc4ac89eea80034ab10131c7205eaef3fb51e20"
)


PINS["NOISE_PLAN.md"] = (
    "3c8477aeecbb9bb408781dfc3cb3a7e17c53bb197e156b32b36520b2d75db7ea"
)

PINS["TIMING_PLAN.md"] = (
    "34c333b284ddfec46bea9b955b4d1295b772c573e3e20bddfb19580081aa013c"
)


PINS["CAPITAL_PLAN.md"] = (
    "05c8e07a24fef754fcd6e62d8b643d85a2141742a53ddf3bdd8088dab2a9ffc1"
)


PINS["GRADIENT_NOTE.md"] = (
    "96db256911e13fa9c2dc943a9932e69405639e3bb905d1138b7d39685a0ecb69"
)


PINS["SELL_PLAN.md"] = (
    "90d8960dc0da8fc593f2c4abae1e0718cac1e7b94ce2af5c14c4a9297b8f9208"
)


PINS["BRIDGE_NOTE.md"] = (
    "bb103d676843e5089be7722710690b547d17252e7902cec71271bc1f1ed75090"
)


PINS["PROOF_NOTE.md"] = (
    "c3f5bde90b6ce82001477b57c3ca0b10c6b5827d06b10a21d072c264b412b830"
)


PINS["CREDIBLE_NOTE.md"] = (
    "baca33524696b964fae09acca07bf141589a49d20430dd84325f490051ec0f7b"
)


PINS["MINUTE_NOTE.md"] = (
    "9e8e8f86f999c018e4d53292d6fcebac1314b630e70db257d9945aa37d9d5a01"
)


PINS["TAIL_NOTE.md"] = (
    "3f886fe1bd4599da9e47770ad868adbfe124b899c44a12566e151ecb609cc366"
)


PINS["CLOCK_NOTE.md"] = (
    "732df0cb768f416184cabf41e9a5c58385f1006441882b3dced69a70aed6bc35"
)


PINS["OVERLAP_NOTE.md"] = (
    "636bee4fc8cce676ecb622dfcc2bdf5c13a6d4d1ac88e99ed617c6df1f08e1e0"
)


PINS["CYCLES_NOTE.md"] = (
    "95811a2e729a0dd9d5ef408db1ba5fbc23d3768f2fb51553c79c5e01d13c0284"
)


PINS["GATES_NOTE.md"] = (
    "93d435b63caabb8baabf0b492427f7d6c4ad781fc5a762cf230143c6c1c6c67b"
)


PINS["HOLD_NOTE.md"] = (
    "86b5b9ba54c1a1e2ff460fc5ac3ad854bba39b8425ca9d5b25138b4cd9493208"
)


def check():
    if not __debug__:
        raise ValueError("请勿关闭断言")
    for name, pin in PINS.items():
        assert (
            sha256((ROOT / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            == pin
        ), name


class Feed(NamedTuple):
    t: Tape
    atr: np.ndarray
    sse: np.ndarray  # 收盘点位
    q: np.ndarray
    m: np.ndarray
    hist: np.ndarray  # 前 n 天是否有合格首名，不含当天


def features(t, f, m, cut):
    """正数代表候选较强或市况较好。先沿时间计算原始分位数，再逐日合成，不按全期标准化。"""
    q1 = f.peer_mix
    q2 = f["shape"]
    q3 = (f.amount + f.gapmin40 + f.risk_mix) / 3
    q4 = (f.r3 + f.ma5 + f.peer3) / 3
    q5 = (q1 + q2 + f.amount + f.risk_mix) * 0.25
    q6 = (f.peerup + f.peer1 - f.r5 + f["loc"]) * 0.25
    q7 = (f.rho + f.amount + f.gapmin40 + f.peerup - f.semi10) / 5
    q = np.column_stack([np.zeros(len(t.day)), q1, q2, q3, q4, q5, q6, q7])
    # 跨市场的涨跌、市场宽度和金额只比较各自的历史。缺历史时分位归零。
    m1 = f.market_mix
    m2 = (
        f.market_advance + f.market_above20 + f.market_sse_1 - f.market_drop_share
    ) / 4
    m3 = (
        f.marketUpper5 + f.marketAmt5 + f.marketRise5 - f.marketDrop5 - f.marketVol20
    ) / 5
    m4 = (t.calm.astype(float) - cut - t.skip.astype(float)).clip(-1, 1)
    m5 = (m1 + m2 + m4) / 3
    m6 = (f.market_above20 - f.market_broken + f.market_count - f.marketVol5) / 4
    market = np.column_stack([np.zeros(len(t.day)), m1, m2, m3, m4, m5, m6])
    q[t.code < 0] = 0
    hist = np.column_stack([d.history(t, j) for j in range(1, 21)])
    assert np.isfinite(q).all() and np.isfinite(market).all()
    sse = m.sse.to_numpy(float)
    assert (
        np.all(np.isfinite(sse[t.day >= 20110101]))
        and (sse[t.day >= 20110101] > 0).all()
    )
    # 2010 年预热缺指数值，仅置缺测标志，不回填未来价格。
    sse = np.nan_to_num(sse, nan=0.0)
    return Feed(t, d.atr(t), np.ascontiguousarray(sse), q, market, hist.astype(np.int8))


@dataclass
class Data:
    feed: Feed
    names: np.ndarray
    factors: pd.DataFrame
    macro: pd.DataFrame
    cut: np.ndarray

    @property
    def t(self):
        return self.feed.t

    @property
    def days(self):
        return self.t.day

    def lo(self, start=FIRST):
        return int(self.t.day.searchsorted(start))

    def trim(self, stop):
        end = self.lo(stop)
        return Data(
            short(self.feed, end),
            self.names,
            self.factors.iloc[:end],
            self.macro.iloc[:end],
            self.cut[:end],
        )

    def quality(self):
        t = self.t
        k = t.code >= 0
        out = pd.DataFrame(
            dict(
                day=t.day[k],
                symbol=self.names[t.code[k]],
                leg=t.leg[k],
                hk=t.budget[0, 0, k],
                hk15=t.budget[0, 1, k],
                g=t.budget[0, 2, k],
                atr=self.feed.atr[k],
                calm=t.calm[k],
                skip=t.skip[k],
            )
        )
        for label, values in (("q", self.feed.q), ("m", self.feed.m)):
            for j in range(1, values.shape[1]):
                out[label + str(j)] = values[k, j]
        return out


def short(x, end):
    t = x.t
    tt = Tape(
        t.day[:end],
        t.code[:end],
        t.leg[:end],
        t.calm[:end],
        t.weak[:end],
        t.skip[:end],
        np.ascontiguousarray(t.budget[:, :, :end]),
        np.ascontiguousarray(t.corr[:, :end]),
        t.bars[:end],
        t.depth[:end],
    )
    return Feed(tt, *(a[:end] for a in x[1:]))


def construct(t, names, f, m, cut):
    assert t.budget.shape == (1, len(d.ARMS), len(t.day))
    np.testing.assert_array_equal(t.day, m.day)
    assert np.all(np.diff(t.day) > 0) and t.bars.shape[1] == len(names)
    return Data(features(t, f, m, cut), names, f, m, cut)


def rebuild(early=False):
    check()
    from research.exit_v4_20261220.accounts import Env

    a, f = d.b.rebuild(early)
    t, data, q, opts = d.prepare(a, f)
    m = inputs.load(early).frame
    return construct(
        t,
        data.names.astype(str),
        f.reset_index(drop=True),
        m.reset_index(drop=True),
        data.meta.S_cut.to_numpy(bool),
    ), Env(t, data, f, q, opts)


def saved(folder, early=False):
    path = Path(folder) / ("early.npz" if early else "main.npz")
    with np.load(path, allow_pickle=False) as z:
        return construct(
            Tape(*(z[k] for k in Tape._fields)),
            z["names"],
            pd.DataFrame(z["f"], columns=z["fc"]),
            pd.DataFrame(z["m"], columns=z["mc"]),
            z["cut"],
        )
