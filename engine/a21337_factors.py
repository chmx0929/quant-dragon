"""A21337 的日线派生变量。每个时点只接收截至当日的价格、主档和事前同伴。"""

from __future__ import annotations
import numpy as np
from numba import njit

# 复用原面板已经验证的列。稳定性、业务标签及旧候选排名均不作为输入。
BASE_INDEX = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 12, 14, 15, 19, 24, 25, 27, 28, 29, 30, 31, 32, 33, 34, 35)
BASE = "r1 r3 r5 r10 r20 body loc amount price vol5 ma5 ma20 high10 prev5 n strength core g1 g3 g5 g10 g20 breadth lead dispersion".split()
BAR = "open high low ref close factor pct amount cap upper lower".split()
SINGLE = "cap turnover gap span upper_shadow lower_shadow up_lock down_lock hit_up hit_down distance_low distance_high".split()
ROLL = "mean_gap mean_body mean_span volatility down_vol drift eff loc_mean up_ratio avg_amt turnover_avg shock_max move_max move_min log_amt_std hi_dist lo_dist reversal amount_pressure locked_days gap_sd body_sd".split()
WINDOWS = (5, 20, 60)
EXTRA = "ret60 ret40 ret_6_20 ret_21_60 vol_ratio span_ratio amt_ratio turn_ratio lag1 lag2 lag3 lag4 lag5 loc_prev gap_prev body_prev vol_prev low_prev up_prev down_prev gap_skew mean_rev gdiff5 gdiff20 lead_vol risk_amp upper_freq lower_freq".split()
RANKED = "cap turnover avg_amt20 turnover_avg20 volatility20 mean_span20 r1 r3 r5 r20 ret60 loc lead ma5 ma20 vol5 strength gap mean_gap20 mean_body20".split()
CORE = BASE + SINGLE + [k + str(w) for w in WINDOWS for k in ROLL] + EXTRA
COLUMNS = CORE + ["rank_" + c for c in RANKED]
INDEX = {k: i for i, k in enumerate(COLUMNS)}
assert len(set(COLUMNS)) == len(COLUMNS)
MARKET = "m1 adv above5 above20 dispersion up down up5 down5 amount ratio gap body span small large spread micro micro_adv micro_above micro_down wide_green".split()
MI = {k: i for i, k in enumerate(MARKET)}
BASE_COUNT = len(BASE)
SINGLE_COUNT = len(SINGLE)
ROLL_COUNT = len(ROLL)
RAW_COUNT = len(CORE)
RANK_INDEX = np.array([INDEX[c] for c in RANKED], np.int32)


@njit(cache=True)
def _stock(bars, active, base):
    m = bars.shape[1]
    out = np.full((m, RAW_COUNT), np.nan, np.float32)
    days = len(bars)
    for j in range(m):
        if not active[j]:
            continue
        first = days - 1
        op, high, low, ref, close, factor, r1, amt, cap, upper, lower = bars[first, j]
        if not (ref > 0 and op > 0 and low > 0 and high > 0 and close > 0 and amt > 0):
            continue
        for slot, c in enumerate(BASE_INDEX):
            out[j, slot] = base[j, c]
        k = BASE_COUNT
        today = (
            cap,
            100 * amt / cap if cap > 0 else np.nan,
            100 * (op / ref - 1),
            100 * (high - low) / ref,
            100 * (high - max(op, close)) / ref,
            100 * (min(op, close) - low) / ref,
            1.0 * (close >= upper - 0.00001),
            1.0 * (close <= lower + 0.00001),
            1.0 * (high >= upper - 0.00001),
            1.0 * (low <= lower + 0.00001),
            100 * (close / low - 1),
            100 * (high / close - 1),
        )
        for slot in range(SINGLE_COUNT):
            out[j, k + slot] = today[slot]
        k += SINGLE_COUNT
        s = ss = sg = gg = sb = bb = sl = ssl = sa = sw = st = sz = sabs = dn = sp = rev = pos = 0.0
        hi = 0.0
        lo = 1e16
        peak = -1e16
        trough = 1e16
        spike = 0.0
        n = nl = 0
        nb = 0
        last = 0.0
        accum_up = accum_down = 0.0
        for i in range(60):
            if first - i < 0:
                break
            o, h, day_low, p, c, f, r, a, mc, u, d = bars[first - i, j]
            if (
                c > 0
                and p > 0
                and f > 0
                and a > 0
                and day_low > 0
                and h > 0
                and o > 0
                and np.isfinite(r)
            ):
                gap = 100 * (o / p - 1)
                body = 100 * (c / o - 1)
                width = 100 * (h - day_low) / p
                loc = (c - day_low) / (h - day_low) if h > day_low else 0.5
                n += 1
                s += r
                ss += r * r
                dn += min(r, 0.0) ** 2
                sabs += abs(r)
                sg += gap
                gg += gap * gap
                sb += body
                bb += body * body
                sl += np.log(a)
                ssl += np.log(a) ** 2
                sa += a
                sw += width
                if mc > 0:
                    st += 100 * a / mc
                    nb += 1
                sz += loc
                pos += 1.0 * (r > 0)
                sp += a * (loc - 0.5) * 2
                if n > 1:
                    rev -= r * last
                last = r
                hi = max(hi, h * f)
                lo = min(lo, day_low * f)
                peak = max(peak, r)
                trough = min(trough, r)
                spike = max(spike, abs(r))
                nl += int(c >= u - 0.00001 or c <= d + 0.00001)
                accum_up += max(0.0, h - max(o, c)) / p * 100
                accum_down += max(0.0, min(o, c) - day_low) / p * 100
            if i in (4, 19, 59):
                w = i + 1
                if n >= int(w * 0.85) and n >= 4:
                    vol = np.sqrt(max(0.0, ss / n - (s / n) ** 2))
                    vals = (
                        sg / n,
                        sb / n,
                        sw / n,
                        vol,
                        np.sqrt(dn / n),
                        s / n,
                        s / (sabs + 1.0e-5),
                        sz / n,
                        pos / n,
                        sa / n,
                        st / nb if nb else np.nan,
                        spike,
                        peak,
                        trough,
                        np.sqrt(max(0.0, ssl / n - (sl / n) ** 2)),
                        100 * (close * factor / hi - 1),
                        100 * (close * factor / lo - 1),
                        rev / (ss + 1.0e-5),
                        sp / sa,
                        1.0 * nl,
                        np.sqrt(max(0.0, gg / n - (sg / n) ** 2)),
                        np.sqrt(max(0.0, bb / n - (sb / n) ** 2)),
                    )
                    for slot in range(ROLL_COUNT):
                        out[j, k + slot] = vals[slot]
                k += ROLL_COUNT
        if days < 61:
            continue
        r60 = (
            100 * (close * factor / (bars[first - 60, j, 4] * bars[first - 60, j, 5]) - 1)
            if bars[first - 60, j, 4] > 0
            else np.nan
        )
        r40 = (
            100 * (close * factor / (bars[first - 40, j, 4] * bars[first - 40, j, 5]) - 1)
            if bars[first - 40, j, 4] > 0
            else np.nan
        )
        w5 = BASE_COUNT + SINGLE_COUNT
        w20 = w5 + ROLL_COUNT
        w60 = w20 + ROLL_COUNT
        prior = bars[first - 1, j]
        prior_loc = (prior[4] - prior[2]) / (prior[1] - prior[2]) if prior[1] > prior[2] else 0.5
        extra = (
            r60,
            r40,
            base[j, 4] - base[j, 2],
            r60 - base[j, 4],
            out[j, w5 + 3] / (0.1 + out[j, w20 + 3]),
            out[j, w5 + 2] / (0.1 + out[j, w20 + 2]),
            out[j, w5 + 9] / (0.001 + out[j, w20 + 9]),
            out[j, w5 + 10] / (0.01 + out[j, w20 + 10]),
            bars[first - 1, j, 6],
            bars[first - 2, j, 6],
            bars[first - 3, j, 6],
            bars[first - 4, j, 6],
            bars[first - 5, j, 6],
            prior_loc,
            100 * (prior[0] / prior[3] - 1) if prior[3] > 0 else np.nan,
            100 * (prior[4] / prior[0] - 1) if prior[0] > 0 else np.nan,
            prior[7] / (0.001 + out[j, w20 + 9]),
            100 * (prior[4] / prior[2] - 1) if prior[2] > 0 else np.nan,
            1.0 * (prior[4] >= prior[9] - 0.00001),
            1.0 * (prior[4] <= prior[10] + 0.00001),
            1.0 * out[j, w20] - out[j, w20 + 1],
            -r1 / (0.5 + out[j, w20 + 3]),
            base[j, 2] - base[j, 30],
            base[j, 4] - base[j, 32],
            base[j, 34] / (0.5 + out[j, w20 + 3]),
            out[j, w20 + 3] / (0.1 + out[j, w60 + 3]),
            accum_up / max(n, 1),
            accum_down / max(n, 1),
        )
        for slot in range(RAW_COUNT - k):
            out[j, k + slot] = extra[slot]
    return out


def rank_1d(x, valid):
    good = np.flatnonzero(np.isfinite(x) & valid)
    result = np.full(len(x), np.nan, np.float32)
    if not len(good):
        return result
    indices = good[np.argsort(x[good], kind="stable")]
    vals = x[indices]
    bounds = np.r_[0, np.flatnonzero(vals[1:] != vals[:-1]) + 1, len(good)]
    result[indices] = np.repeat((bounds[1:] + bounds[:-1]) / (2 * len(good)), np.diff(bounds))
    return result


def make_factors(bars, active, base):
    """bars 依次为 T-60...T 未复权日线和当日复权因子，价格为元，市值和成交额为亿。"""
    assert bars.shape == (61, len(active), len(BAR)) and base.shape == (len(active), 36)
    core = _stock(
        np.ascontiguousarray(bars, np.float64),
        np.asarray(active, bool),
        np.ascontiguousarray(base, np.float64),
    )
    # pandas 的长序列滚动求和可能使贴线股票偏离零点约 1e-13。
    # 先对两个窗口采用同一个截面求和次序，统一零点，之后才算横截面名次和市场广度。
    adj = bars[:, :, 4].astype(np.float64) * bars[:, :, 5]
    for w in (5, 20):
        with np.errstate(invalid="ignore", divide="ignore"):
            gap = (adj[-1] / adj[-w - 1 : -1].mean(axis=0) - 1) * 100
        core[active, INDEX["ma" + str(w)]] = np.where(np.abs(gap) <= 1.0e-10, 0.0, gap)[active]
    core[~np.isfinite(core)] = np.nan
    ranks = np.stack([rank_1d(core[:, i], active) for i in RANK_INDEX], axis=1)
    return np.column_stack((core, ranks))


def market_now(x, valid):
    def field(name):
        return x[valid, INDEX[name]].astype(float)

    r = field("r1")
    size = field("rank_cap")
    micro = size < 0.1
    small = size < 0.3
    big = size >= 0.7
    a = field("amount")
    b = field("ma20") > 0
    return np.asarray(
        [
            np.mean(r),
            np.mean(r > 0),
            np.mean(field("ma5") > 0),
            np.mean(b),
            np.std(r),
            np.mean(field("up_lock")),
            np.mean(field("down_lock")),
            np.mean(r > 5),
            np.mean(r < -5),
            a.sum(),
            np.nan,
            np.mean(field("gap")),
            np.mean(field("body")),
            np.mean(field("span")),
            np.mean(r[small]),
            np.mean(r[big]),
            np.mean(r[small]) - np.mean(r[big]),
            np.mean(r[micro]),
            np.mean(r[micro] > 0),
            np.mean(b[micro]),
            np.mean(r[micro] < -5),
            np.mean((r > 0) & (field("body") > 0)),
        ],
        np.float64,
    )


def market_ratio(series):
    out = series.copy()
    for i in range(10, len(out)):
        out[i, MI["ratio"]] = out[i, MI["amount"]] / np.mean(out[i - 10 : i, MI["amount"]])
    return out
