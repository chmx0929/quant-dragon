"""旧研究的日线退出规则。逐笔锁定信号日分类，不把当前角色规则的观察上限用作强制平仓。"""

from copy import copy
from itertools import product

import numpy as np
import pandas as pd
from numba import njit, prange

from engine.v7_exit import ExitState, regular_triggers
from online.p01.roles_market import Sectors
from . import audit, themes
from .settings import OUT, require

ROOT = OUT / "historical_exits"
FIELDS = (
    "rules",
    "moving",
    "volume10",
    "weak",
    "drop10",
    "protection",
    "tp",
    "sl",
    "trail",
    "elapsed",
    "ma56",
    "false_days",
    "resistance",
    "buffer",
    "sent_exit",
)
# 保护 -2 无、-1 前一日情绪与指数，非负值表示仅在浮盈严格超过该值时延缓。
PROTECT = (-1, -2, 0, 3, 5, 8)
BASE = (63, 7, 15, 2, -25, -1, 0, 0, 0, 0, 0, 0, 0, 0, 0)
GROUPS = (
    "无常规卖点",
    "仅大盘",
    "仅个股",
    "大盘与个股",
    "仅分类",
    "大盘与分类",
    "个股与分类",
    "六项混合",
    "损益与期限",
    "支撑与阻力",
)
LABELS = ("大盘破线", "个股破线", "个股放量跌", "分类连弱", "分类放量跌", "分类单日跌")


def parameters():
    # 所有六个开关独立叉乘，各自只展开实际读取的阈值。
    for mask in range(64):
        group = bool(mask & 1) + 2 * bool(mask & 6) + 4 * bool(mask & 56)
        for ma, volume, weak, drop, suppress in product(
            (7, 5) if mask & 2 else (7,),
            (15, 12, 20) if mask & 20 else (15,),
            (2, 1, 3) if mask & 8 else (2,),
            (-25, -15, -35) if mask & 32 else (-25,),
            PROTECT if mask & 62 else (-1,),
        ):
            yield group, (mask, ma, volume, weak, drop, suppress, *BASE[6:])
    for mask, protect, tp, sl, trail, hold in product(
        (63, 6, 0), PROTECT, (0, 8, 15), (0, 5, 10, 12), (0, 5, 10), (0, 3, 4, 6)
    ):
        if (tp or sl or trail or hold) and (
            mask or tp or trail or hold or protect == -1
        ):
            yield 8, (mask, *BASE[1:5], protect, tp, sl, trail, hold, *BASE[10:])
    for mask, protect, ma56, false, resist, sent in product(
        (63, 6, 0),
        PROTECT,
        (0, 1),
        (0, 1, 2, 3),
        ((0, 0), (20, 0), (20, 1), (20, 2), (60, 0), (60, 1), (60, 2)),
        (0, 20, 30, 40),
    ):
        if ma56 or false or resist[0] or sent:
            yield 9, (mask, *BASE[1:5], protect, 0, 0, 0, 0, ma56, false, *resist, sent)


def chart(p, raw):
    sectors = Sectors(p)
    online = np.load(OUT / "industry_close.npy").T
    require(sectors.start == 0 and len(online) == len(p.days), "分类交易日未对齐")
    ratio = np.full_like(online, np.nan)
    amount = np.full_like(online, np.nan)
    for row in raw.loc[raw.sid >= 0].drop_duplicates("sid").itertuples():
        ctx = sectors.context(row.t)
        key = sectors.signal(ctx, row.sector, row.bull)["sector_etf_code"]
        c, r, a, _ = sectors.fine[row.sector] if key is None else sectors.funds[key][1]
        require(
            np.array_equal(c, online[:, row.sid], equal_nan=True), "信号日行业价格不符"
        )
        ratio[:, row.sid], amount[:, row.sid] = r, a
    require(np.isfinite(ratio).any(axis=0).all(), "行业未映射")
    data, keep, _, _ = themes.source()
    concept = np.load(OUT / "concept_close.npy")
    turnover = np.full_like(concept, np.nan)
    change = np.full_like(concept, np.nan)
    change[1:] = concept[1:] / concept[:-1] - 1
    for k, (_, name) in enumerate(keep):
        cols = [p.all_col[x] for x in sorted(data.CM[name]) if x in p.all_col]
        panel = p.all_amount[: len(concept), cols]
        turnover[:, k] = np.where(
            np.isfinite(panel).sum(axis=1) >= 5, np.nansum(panel, axis=1), np.nan
        )
    return (online, ratio, amount), (concept, change, turnover)


def ratios(amount, pct, minimum):
    m = pd.DataFrame(amount).rolling(5, min_periods=minimum).mean().shift(1).to_numpy()
    good = (pct < 0) & np.isfinite(m) & (m > 0) & np.isfinite(amount)
    return np.divide(amount, m, out=np.zeros_like(m), where=good)


def classification(c, r, a):
    mean = themes.rolling(c, 7)
    above = (c > mean) & np.isfinite(c) & np.isfinite(mean)
    weak = np.zeros(c.shape, np.int16)
    for t in range(1, len(c)):
        weak[t] = np.where(above[t], 0, weak[t - 1] + 1)
    return weak, ratios(a, r, 5), r


def stock(a):
    p = a.p
    table = pd.DataFrame(p.adj)
    score = np.full(len(p.days), np.nan)
    score[a.begin : a.stop] = pd.read_csv(OUT / "market_days.csv").score
    below = p.index < themes.rolling(p.index[:, None], 7)[:, 0]
    ma5 = table.rolling(5, min_periods=3).mean().shift(1).to_numpy()
    ma7 = themes.rolling(p.adj, 7)
    ma56 = themes.rolling(p.adj, 56)
    hi20, hi60 = (
        table.rolling(w, min_periods=1).max().shift(1).to_numpy() for w in (20, 60)
    )
    return (
        p.adj,
        p.aopen,
        ratios(p.amount, p.pct, 1),
        ma5,
        ma7,
        ma56,
        hi20,
        hi60,
        below,
        score,
        a.protect,
        a.sell,
    )


@njit(cache=True)
def reason(spec, sig, day, j, k, peak, age, profit, stocks, groups):
    (
        mask,
        ma,
        vol10,
        weak,
        drop10,
        protect,
        tp,
        sl,
        give,
        held,
        long_ma,
        false_days,
        window,
        buffer,
        sent,
    ) = spec
    adj, _, dump, ma5, ma7, ma56, hi20, hi60, below, score, hot, _ = stocks
    run, volume, r = groups
    px = adj[day, j]
    if mask & 1 and below[day]:
        return 1
    if sl and profit <= -sl / 100.0 + 1.0e-12:
        return 2
    if (protect == -1 and hot[day]) or (
        protect >= 0 and profit > protect / 100.0 + 1.0e-12
    ):
        return 0
    if mask & 2 and px < (ma7[day, j] if ma == 7 else ma5[day, j]) - 1.0e-12:
        return 3
    if mask & 4 and dump[day, j] > vol10 / 10.0:
        return 4
    if mask & 8 and run[day, k] >= weak:
        return 5
    if mask & 16 and volume[day, k] > vol10 / 10.0:
        return 6
    if mask & 32 and r[day, k] * 100 < drop10 / 10.0:
        return 7
    if tp and profit >= tp / 100.0 - 1.0e-12:
        return 8
    if give and px <= peak * (1.0 - give / 100.0) + 1.0e-12:
        return 9
    if held and age - 1 >= held:
        return 10
    if long_ma and px < ma56[day, j] - 1.0e-12:
        return 11
    if false_days and age - 1 <= false_days and px < ma7[sig, j] - 1.0e-12:
        return 12
    if (
        window
        and px
        >= (hi20[day, j] if window == 20 else hi60[day, j]) * (1.0 - buffer / 100.0)
        - 1.0e-12
    ):
        return 13
    if sent and score[day] < sent:
        return 14
    return 0


@njit(cache=True, parallel=True)
def exits(sells, eids, signals, group_ids, stocks, groups, stop):
    out = np.full((len(sells), len(eids)), stop, np.int16)
    for z in prange(len(sells)):
        for h in range(len(eids)):
            i = eids[h] // 3
            t, j = signals[i]
            k = group_ids[i]
            enter = t + 1 + eids[h] % 3
            paid = stocks[1][enter, j]
            peak = 0.0
            for d in range(enter, stop - 1):
                px = stocks[0][d, j]
                if np.isfinite(px):
                    peak = max(px, peak)
                code = reason(
                    sells[z],
                    t,
                    d,
                    j,
                    k,
                    peak,
                    d - enter + 1,
                    px / paid - 1,
                    stocks,
                    groups,
                )
                if code:
                    out[z, h] = stocks[-1][d + 1, j]
                    break
    return out


class Coordinates:
    """逐日回放访问器。仅把已知的行号和当日索引传给旧卖点，支持超过角色观察期的持仓。"""

    def __init__(self, flags, signals):
        self.flags = flags
        self.signals = signals

    def __getitem__(self, index):
        i, u = index
        if u == 0:
            return self.flags[i, 0]
        return i, int(self.signals[i, 0]) + u


def trace(x, buy, sell, stocks, groups):
    mode = copy(x)
    mode.flags = Coordinates(x.flags, x.signals)
    mode.ordinary = np.broadcast_to(np.int8(0), (len(x.df), x.a.stop))
    ids = x.df.k.to_numpy()
    _, _, dump, ma5, ma7, ma56, hi20, hi60, below, score, _, _ = stocks
    run, volume, r = groups

    def check_daily(spec, unused, peak, px, age, profit, hot, where, bear, used):
        i, t = where
        sig, j = x.signals[i]
        k = ids[i]
        (
            mask,
            ma,
            vol10,
            weak,
            drop10,
            protect,
            tp,
            sl,
            give,
            held,
            long_ma,
            false_days,
            window,
            buffer,
            sent,
        ) = spec
        # 六条旧卖点常规子规则独立调用项目实现，核对参数门与加速版。
        state = ExitState(
            close=px,
            pct=-1.0,
            amt=dump[t, j],
            vma5=1.0,
            ma7=ma7[t, j] - 1.0e-12 if ma == 7 else None,
            ma_valid=7,
            stock_exit_ma=ma5[t, j] - 1.0e-12,
            stock_exit_ma_period=int(ma),
            stock_exit_ma_valid=5,
            sec_ret=r[t, k],
            sec_weak=run[t, k],
            sec_dump=bool(volume[t, k] > vol10 / 10.0),
        )
        hits = dict(
            regular_triggers(
                state,
                vol_mult=vol10 / 10.0,
                weak_days=weak,
                drop_pct=drop10 / 10.0,
                ma_valid_need=7,
            )
        )
        if mask & 1 and below[t]:
            return 1, False
        if sl and profit <= -sl / 100.0 + 1.0e-12:
            return 2, False
        if (protect == -1 and hot) or (
            protect >= 0 and profit > protect / 100.0 + 1.0e-12
        ):
            return 0, False
        for i, key in enumerate(
            (
                "stock_break" if ma == 7 else "stock_break_ma5",
                "stock_dump",
                "sector_weak",
                "sector_dump",
                "sector_drop",
            ),
            1,
        ):
            if mask & (1 << i) and key in hits:
                return i + 2, False
        extra = (
            tp and profit >= tp / 100.0 - 1.0e-12,
            give and px <= peak * (1.0 - give / 100.0) + 1.0e-12,
            held and age > held,
            long_ma and px < ma56[t, j] - 1.0e-12,
            false_days and age <= false_days + 1 and px < ma7[sig, j] - 1.0e-12,
            window
            and px
            >= (hi20[t, j] if window == 20 else hi60[t, j]) * (1.0 - buffer / 100.0)
            - 1.0e-12,
            sent and score[t] < sent,
        )
        return next((z for z, triggered in enumerate(extra, 8) if triggered), 0), False

    return audit.trace(mode, buy, sell, exit_rule=check_daily)
