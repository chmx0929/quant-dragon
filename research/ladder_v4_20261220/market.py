"""按交易日到达顺序构造五组统计。当天分支、持仓、明日是否可交易均不参与市场统计。"""

from __future__ import annotations
import numpy as np
import pandas as pd

CORE = ("ladder", "premium", "broken", "promotion", "damage")
SIGN = dict(
    ladder=-1,
    premium=-1,
    broken=1,
    promotion=-1,
    damage=1,
    thin=-1,
    stairs=-1,
    outright=-1,
    opening=-1,
    first=-1,
    second=-1,
    high3=1,
    severe=1,
    fall=1,
    unseal=1,
)
# 每次先汇总已观测分子、分母，然后相除。第 3 个量为整窗最低观察数。
PARTS = {
    "ladder": ("layers", "pool", 1),
    "premium": ("excess", "observed", 5),
    "broken": ("z", "touch", 5),
    "promotion": ("adv", "observed", 5),
    "damage": ("hurt", "upper", 2),
    "thin": ("second_plus", "pool", 1),
    "stairs": ("third_plus", "u", 5),
    "outright": ("gain", "observed", 5),
    "opening": ("gap", "observed", 5),
    "first": ("first_wins", "first_base", 5),
    "second": ("upper_wins", "upper", 2),
    "high3": ("hurt3", "third", 2),
    "severe": ("severe", "upper", 2),
    "fall": ("negative", "upper", 2),
    "unseal": ("upper_broken", "upper_touch", 2),
}


def flow(p, *, overrides=None, age=60, remove_locked=False):
    """正式截面的 valid 已有上市、ST 和退市处理，另要求当日为常规主板价格带。
    overrides 是可选逐股事件表，防止诊断时把另一种数据来源混进原结果。
    """
    size = len(p.codes)
    last = np.zeros(size, np.int32)
    a = p.arrays
    rows = []
    if age > 60:
        from research.board_v4_20261220.prices import master

        c = master()["stocks"]
        starts = np.array(
            [
                p.days.searchsorted(int(c[code][1]))
                if int(c[code][1]) >= p.days[0]
                else -9999
                for code in p.codes
            ]
        )
    for i, day in enumerate(p.days):
        ref = a["ref"][i].astype("i8")
        cap = a["ceil"][i].astype("i8")
        low = a["low"][i]
        floor = a["floor"][i]
        high = a["high"][i]
        op = a["open"][i]
        px = np.rint(np.nan_to_num(p.f[i, :, 8].astype(float)) * 100).astype("i8")
        suitable = p.valid[i]
        valid = (
            suitable
            & (ref > 0)
            & (cap * 100 > 107 * ref)
            & (cap * 100 < 113 * ref)
            & (op > 0)
            & (low > 0)
            & (px >= low)
            & (px <= high)
            & (high <= cap)
            & (low >= floor)
        )
        if age > 60:
            valid &= i - starts >= age
        old = last > 0
        u = valid & (px == cap)
        z = valid & (high == cap) & ~u
        u_count, z_count, miss_u, extra_u, miss_z, extra_z = (
            int(u.sum()),
            int(z.sum()),
            -1,
            -1,
            -1,
            -1,
        )
        if overrides is not None and day in overrides:
            up, breach, pick = overrides[day]
            v, w = np.zeros_like(valid), np.zeros_like(valid)
            v[up] = True
            w[breach] = True
            v &= valid
            w &= valid
            assert not (v & w).any()
            miss_u, extra_u, miss_z, extra_z = (
                int(k.sum()) for k in (u & ~v, v & ~u, z & ~w, w & ~z)
            )
            if pick:
                u, z = v, w
        locked = u & (low == cap)
        if remove_locked:
            u &= ~locked
        current = np.where(u, last + 1, 0)
        live = valid & old
        upper = live & (last >= 2)
        third = live & (last >= 3)
        first = live & (last == 1)
        loss = 100 * px <= 95 * ref
        if valid.any():
            market = float(np.mean(100 * (px[valid] / ref[valid] - 1)))
        else:
            market = 0.0

        # 收盘与盘前参考价都按分计。用整数累计百万分之一个百分点防止历史窗口的浮点并列被打破。
        def units(xx):
            return int(round(float(np.sum(xx)) * 1_000_000))

        gain = 100 * (px[live] / ref[live] - 1)
        g = 100 * (op[live] / ref[live] - 1)

        def count(cond):
            return int(np.count_nonzero(cond))

        assert not (z & u).any()
        rows.append(
            dict(
                day=int(day),
                valid=count(suitable),
                pool=count(valid),
                u=count(u),
                z=count(z),
                touch=count(u | z),
                locked=count(locked),
                second_plus=count(current >= 2),
                third_plus=count(current >= 3),
                fourth_plus=count(current >= 4),
                layers=int(np.clip(current - 1, 0, 3).sum()),
                prior=count(old),
                observed=count(live),
                unobserved=count(old & ~valid),
                adv=count(live & u),
                first_base=count(first),
                first_wins=count(first & u),
                upper=count(upper),
                upper_wins=count(upper & u),
                upper_touch=count(upper & (u | z)),
                upper_broken=count(upper & z),
                third=count(third),
                hurt=count(upper & loss),
                hurt3=count(third & loss),
                severe=count(upper & (100 * px <= 92 * ref)),
                negative=count(upper & (px < ref)),
                gain=units(gain),
                gap=units(g),
                excess=units(gain - market),
                market=market,
                raw_u=u_count,
                raw_z=z_count,
                missing_u=miss_u,
                extra_u=extra_u,
                missing_z=miss_z,
                extra_z=extra_z,
            )
        )
        last = current
    df = pd.DataFrame(rows).set_index("day")
    assert (df.layers == df.second_plus + df.third_plus + df.fourth_plus).all()
    assert (df.observed + df.unobserved == df.prior).all()
    assert (df.adv == df.second_plus).all() and (
        df.adv == df.first_wins + df.upper_wins
    ).all()
    assert (df.prior == df.u.shift(1, fill_value=0)).all()
    return df


def events(p, pick):
    """逐股涨停与炸板名单只用于交叉核验。2019 年末以前无逐股名单的天保留价格法。"""
    import io
    from research.regime_v4_20261219.rawcheck import OLD, Plain
    from research.regime_v4_20261219.panel import ROOT

    src = pd.read_parquet(OLD / "breadth/events.parquet")
    q = src[(src["limit"].isin(["U", "Z"])) & (src.trade_date.astype(int) <= 20211231)]
    data = {}
    code = {c: i for i, c in enumerate(p.codes)}

    def update(d, c, k):
        if c in code:
            data.setdefault(int(d), [[], [], pick])[int(k == "Z")].append(code[c])

    for d, c, k in zip(q.trade_date, q.ts_code, q.limit, strict=True):
        update(d, c, k)
    for name, kind in [("limit_list.pkl", "U"), ("limit_list_z.pkl", "Z")]:
        obj = Plain(io.BytesIO((ROOT / "data/limit" / name).read_bytes())).load()
        for d, items in obj.items():
            if not 20220101 <= int(d) <= 20261204:
                continue
            for v in items:
                if v.get("limit", kind) == kind:
                    update(d, v["ts_code"], kind)
    result = {
        d: (np.array(x, dtype=int), np.array(y, dtype=int), w)
        for d, (x, y, w) in data.items()
    }
    # 日历无事件日也要显式对齐。
    for d in p.days[p.days >= 20191128]:
        result.setdefault(int(d), (np.array([], int), np.array([], int), pick))
    return result


def average(df, key, w):
    num, den, need = PARTS[key]
    total = df[den].rolling(w).sum()
    v = df[num].rolling(w).sum() / total.where(total >= need)
    if key in ("premium", "opening", "outright"):
        v = v / 1e6
    return v.where((df.pool >= 100).rolling(w).sum() == w).round(10)


def percentile(v, lookback):
    """当日排在截至昨日的前 lookback 个交易日中的位置。缺失不补，至少 2/3 有效。"""
    x = np.asarray(v, float)
    m = lookback
    padded = np.r_[np.full(m, np.nan), x]
    windows = np.lib.stride_tricks.sliding_window_view(padded, m + 1)
    history = windows[:, :-1]
    n = np.isfinite(history).sum(axis=1)
    rank = (
        (history < x[:, None]).sum(axis=1) + 0.5 * (history == x[:, None]).sum(axis=1)
    ) / np.maximum(1, n)
    rank[(n * 3 < 2 * m) | (np.arange(len(x)) < m) | ~np.isfinite(x)] = np.nan
    return rank


class Tape:
    """中间值只在本次复算中复用。每个分位都严格截到昨日。"""

    def __init__(self, df):
        self.df = df
        self.values = {}
        self.ranks = {}

    def value(self, key, w):
        if (key, w) not in self.values:
            self.values[key, w] = average(self.df, key, w).to_numpy()
        return self.values[key, w]

    def weak(self, key, w, h):
        if (key, w, h) not in self.ranks:
            r = percentile(self.value(key, w), h)
            self.ranks[key, w, h] = r if SIGN[key] > 0 else 1 - r
        return self.ranks[key, w, h]

    def state(self, w, h, keys=CORE):
        return np.column_stack([self.weak(k, w, h) for k in keys])
