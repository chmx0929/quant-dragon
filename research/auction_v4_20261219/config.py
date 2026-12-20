"""封存样本与结果读写。新文件均留在本目录，重算由 reproduce 指定临时目录。"""

import hashlib
from pathlib import Path
import json

import numpy as np
import pandas as pd

from research.regime_v4_20261219 import inputs, policies, panel
from research.regime_v4_20261219.engine import metrics

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
PIN = "4f3acca49b4079052784b8fef99ff8d815695707b27ee19396ba59f1fa461170"
CUT = 20240101
DIRECT = inputs.DIRECT
STARTS = (20170101, 20200101, 20220101, CUT, DIRECT, 20110101)
MODES = (
    "matched",
    "open",
    "direct",
    "tick",
    "late",
    "miss",
    "locked",
    "adverse",
    "strict_tick",
    "firstbar",
)
PRIMARY = ("matched", "open", "direct")


def filehash(p):
    return hashlib.sha256(p.read_text(encoding="utf-8").encode()).hexdigest()


def canonical(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def write(name, data):
    OUT.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(data)
    df.to_csv(
        OUT / f"{name}.csv",
        index=False,
        float_format="%.12g",
        lineterminator="\n",
        encoding="utf-8-sig",
    )
    return df


def table(name):
    return pd.read_csv(
        OUT / f"{name}.csv", encoding="utf-8-sig", float_precision="round_trip"
    )


def marked(f, start=None, stop=None):
    """按自然时间切段，持仓不断开，年内回撤从上一个交易日的净值起算。"""
    lo = 0 if start is None else f.index.searchsorted(start)
    hi = len(f) if stop is None else f.index.searchsorted(stop)
    assert lo < hi
    return metrics(f.iloc[lo:hi], f.nav.iloc[lo - 1] if lo else 1.0)


def read(early=False, until=None):
    if not __debug__:
        raise RuntimeError("必须启用断言核对")
    assert filehash(HERE / "PLAN.md") == PIN
    assert panel.cfg.FINGERPRINT == "bf664a9aff884408"
    x = inputs.load(early)
    if until is not None:
        x = x.section(0, until)
        # 开发时把后面的逐日行情一并从接口切掉。绝对序号仍从原首行开始。
        x.bars = inputs.Quotes(x.bars.values[: len(x.days)], x.bars.index, x.days)
    return x


def base(x):
    return policies.core(x)


def states(x):
    """观察日截至本日收盘，均量和热度基准截至前一日，缺样本时两侧均不触发。"""
    m = x.frame

    def avg(v, n):
        return v.rolling(n, min_periods=n).mean()

    tests = {
        "up20": m.above20 - 0.5,
        "breadth": m.advance - 0.5,
        "breadth5": avg(m.advance, 5) - 0.5,
        "amt5": avg(m.amount, 5) - avg(m.amount, 60).shift(1),
        "vol5": avg(m.market_vol, 5) - 1,
        "heat5": avg(m["count"], 5) - avg(m["count"], 60).shift(1),
        "heat20": avg(m["count"], 20) - avg(m["count"], 60).shift(1),
        "old5": avg(m.m_hits / m.m_count, 5) - avg(m.m_hits / m.m_count, 60).shift(1),
        "old_board5": avg(m.m_height, 5) - 4,
        "follow3": avg(m.follow, 3),
        "premium3": avg(m.premium, 3),
        "index5": m.sse - m.sse.shift(5),
        "index20": m.sse - avg(m.sse, 20),
        "open5": avg(m.lock_ratio, 5) - 0.7,
        "loss3": avg(m.drop_share, 3) - 0.02,
        "breadth_gain3": avg(m.strong_share, 3) - 0.03,
        "concentration5": avg(m.concentration, 5) - avg(m.concentration, 60).shift(1),
    }
    assert list(tests) == MARKET
    a = np.column_stack([s.to_numpy(float) for s in tests.values()])
    a[~np.isfinite(a)] = np.nan
    return a


MARKET = "up20 breadth breadth5 amt5 vol5 heat5 heat20 old5 old_board5 follow3 premium3 index5 index20 open5 loss3 breadth_gain3 concentration5".split()
HOLDING = "A mature gain gain3 gain5 gain10 gain_neg3 draw1 draw3 new_high rose rose2 fell2 body pos50 pos75 range5 sealed".split()
# 正号为满足，负号为相反，均只用已结束的交易日。0 总是触发。
GATES = ["always", *HOLDING, *MARKET]


def gate_name(i):
    return ("!" if i < 0 else "") + GATES[abs(i)]


def rule_label(r):
    family, bp, wait, gate, step = map(int, r)
    return (
        f"{FAMILIES[family]}_{bp}_{wait}_{gate_name(gate)}_{step}" if family else "v4"
    )


FAMILIES = [
    "v4",
    "reference",
    "cost",
    "passive",
    "extend",
    "close",
    "earlyclose",
    "upper",
]
ZERO = (0, 0, 0, 0, 0)
FIXED = {
    "v4": ZERO,
    "R0": (1, 0, 1, 0, 0),
    "R50": (1, 50, 1, 0, 0),
    "R-50": (1, -50, 1, 0, 0),
    "C0": (2, 0, 1, 0, 0),
    "T500": (3, 500, 0, 0, 0),
    "E1": (4, 0, 1, 0, 0),
}


def grid():
    rows = [ZERO]
    for gate in (0, *[j for i in range(1, len(GATES)) for j in (i, -i)]):
        for price in (1, 2):
            offsets = (
                (
                    -200,
                    -150,
                    -100,
                    -75,
                    -50,
                    -25,
                    0,
                    25,
                    50,
                    75,
                    100,
                    150,
                    200,
                    250,
                    300,
                )
                if price == 1
                else (-500, -300, -200, -100, 0, 100, 200, 300, 500, 800, 1000)
            )
            for bp in offsets:
                for wait, step in ((1, 0), (2, 0), (2, 100)):
                    rows.append((price, bp, wait, gate, step))
        # 持有中按昨收相对价预挂，不和收盘退出并列。
        for bp in (100, 200, 300, 400, 500, 600, 700, 800, 900):
            rows.append((3, bp, 0, gate, 0))
        for delay in (1, 2, 3):
            rows.append((4, 0, delay, gate, 0))
    assert len(rows) == len(set(rows))
    return np.asarray(rows, dtype=np.int64)
