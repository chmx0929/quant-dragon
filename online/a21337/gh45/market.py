"""GH45 市场侧。逐日保存分子分母，当前观察不参与历史分位的参照样本。"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from config import a21337_gh45 as cfg
from ..provider import check

# 定义依次为分子、分母、整窗最少样本、数值越大是否越弱。
PARTS = {
    "ladder": ("layers", "pool", 1, False),
    "premium": ("excess", "observed", 5, False),
    "broken": ("z", "touch", 5, True),
    "promotion": ("adv", "observed", 5, False),
    "damage": ("hurt", "upper", 2, True),
}


def flow(codes, valid, bars, prior):
    """成熟主板用实际价格带逐分判涨停。停牌、中断、无界日断板。"""
    ref, op, hi, lo, px, cap, floor = bars.T
    ok = (
        valid
        & (ref > 0)
        & (cap * 100 > 107 * ref)
        & (cap * 100 < 113 * ref)
        & (op > 0)
        & (lo > 0)
        & (px >= lo)
        & (px <= hi)
        & (hi <= cap)
        & (lo >= floor)
    )
    last = np.array([prior.get(c, 0) for c in codes], dtype=np.int64)
    up = ok & (px == cap)
    broken = ok & (hi == cap) & ~up
    run = np.where(up, last + 1, 0)
    live = ok & (last > 0)
    upper = live & (last >= 2)
    check(ok.sum() >= 2300, "GH45 成熟主板报价不足")
    avg = float(np.mean(100 * (px[ok] / ref[ok] - 1)))
    gain = 100 * (px[live] / ref[live] - 1)
    # 先按日将超额收益和转成百万分之一个百分点，避免窗口滚动后打破并列。
    result = dict(
        layers=int(np.clip(run - 1, 0, 3).sum()),
        pool=int(ok.sum()),
        excess=round(float(np.sum(gain - avg)) * 1_000_000),
        observed=int(live.sum()),
        z=int(broken.sum()),
        touch=int((up | broken).sum()),
        adv=int((live & up).sum()),
        hurt=int((upper & (100 * px <= 95 * ref)).sum()),
        upper=int(upper.sum()),
    )
    return result, {str(codes[j]): int(run[j]) for j in np.flatnonzero(up)}


def bars(frame):
    fields = ["pre_close", "open", "high", "low", "close", "up_limit", "down_limit"]
    return np.rint(np.nan_to_num(frame[fields].to_numpy(float), nan=0.0) * 100).astype(
        "i8"
    )


def daily(day, frame, valid, market, index, prior):
    check(index["day"] == day and index["code"] == "000001.SH", "上证指数错日或错码")
    close, ref = index["close"], index["pre_close"]
    check(all(math.isfinite(x) and x > 0 for x in (ref, close)), "上证指数无效")
    # 主档仍含近期退市证券，补齐索引时允许其没有日线，所有入池证券必须有当日报价。
    check(
        valid.sum() >= 2300
        and frame.index.is_unique
        and frame.day.dropna().eq(day).all()
        and frame.loc[valid, "day"].eq(day).all(),
        "市场面板日期或覆盖错误",
    )
    flow_today, runs = flow(frame.index.to_numpy(), valid, bars(frame), prior)
    pct = frame.pct_chg.to_numpy(np.float32)
    check(np.isfinite(pct[valid]).all(), "市场跌幅样本缺值")
    return dict(
        day=day,
        sse=float(close),
        sse_1=float((close / ref - 1) * 100),
        advance=market["advance"],
        above20=market["above20"],
        drop_share=float(np.mean(pct[valid] < -5)),
        highest=market.get("highest"),
        **flow_today,
    ), runs


def rank(values, minimum, span):
    """相对过去有效样本的正负秩，-1 到 1，并列记零。"""
    v = np.asarray(values, float)
    ref = v[:-1][np.isfinite(v[:-1])][-span:]
    if len(ref) < minimum or not np.isfinite(v[-1]):
        return 0.0
    return float(np.sign(v[-1] - ref).mean())


def weakness(frame, window, span):
    result = {}
    n = window + span
    check(len(frame) >= n, "连板历史交易日不足")
    for key, (num, den, minimum, rising) in PARTS.items():
        a, b = (
            np.lib.stride_tricks.sliding_window_view(
                frame[field].to_numpy(float)[-n:], window
            ).sum(axis=1)
            for field in (num, den)
        )
        val = a / np.where(b >= minimum, b, np.nan)
        if key == "premium":
            val = val / 1_000_000
        val = val.round(10)
        prev = val[:-1]
        prev = prev[np.isfinite(prev)]
        if len(prev) * 3 < 2 * span or not np.isfinite(val[-1]):
            result[key] = None
            continue
        p = float(((prev < val[-1]).sum() + 0.5 * (prev == val[-1]).sum()) / len(prev))
        result[key] = p if rising else 1 - p
    return result


def sentiment(m, weak):
    """仅替换高度项。三日分位确实无样本时按研究定义省略该项。"""

    def unit(x, lo, hi):
        return min(100.0, max(0.0, (x - lo) / (hi - lo) * 100.0))

    u, d, c, z = (m[k] for k in ("positive", "negative", "limit_up", "broken"))
    check(u + d > 0 and min(u, d, c, z) >= 0, "情绪样本异常")
    parts = [(unit(u / (u + d), 0.3, 0.7), 0.4), (unit(c, 10, 110), 0.25)]
    if c + z:
        parts.append((unit(c / (c + z), 0.35, 0.9), 0.2))
    if None not in weak.values():
        parts.append((100.0 * (1 - float(np.mean(list(weak.values())))), 0.15))
    return round(sum(x * w for x, w in parts) / sum(w for _, w in parts))


def factors(rows, market):
    """M1 管当晚分配，M7 管续持。M7 的三个分量均在各自收盘时截断。"""
    rows = rows[-cfg.PANEL_ROWS :]
    check(
        len(rows) == cfg.PANEL_ROWS
        and [r["day"] for r in rows] == sorted({r["day"] for r in rows}),
        "GH45 历史面板缺日或倒序",
    )
    f = pd.DataFrame(rows)
    check(
        (f.pool >= 2300).all()
        and (f.sse > 0).all()
        and np.isfinite(f.drop(columns=["day", "highest"]).to_numpy(float)).all()
        and all(f[k].between(0, 1).all() for k in ("advance", "drop_share", "above20"))
        and np.isfinite(f.highest.iloc[-7:]).all()
        and (f.highest.iloc[-7:] >= 0).all(),
        "GH45 历史面板字段不完整",
    )
    change = f.sse.pct_change(20, fill_method=None)
    falls = f.drop_share.rolling(5).mean()
    rises = f.advance.rolling(5).mean()
    m5 = []
    for j in range(len(f) - 2, len(f) + 1):

        def score(values):
            return rank(values.iloc[:j], cfg.MIN_MARKET, cfg.RANK_MARKET)

        m1 = (score(change) - score(falls) + score(rises)) / 3
        m2 = (
            score(f.advance) + score(f.above20) + score(f.sse_1) - score(f.drop_share)
        ) / 4
        risk = weakness(f.iloc[:j], *cfg.STRESS)

        def bad(key):
            return risk[key] is not None and risk[key] + 1e-12 >= cfg.WEAK

        skip = (
            None not in risk.values()
            and bad("promotion")
            and (bad("premium") or bad("damage"))
        )
        calm = bool(f.drop_share.iloc[j - 3 : j].mean() < cfg.QUIET)
        board = int(f.highest.iloc[j - cfg.HEAT_WINDOW : j].sum())
        cut = board >= cfg.BOARD_LIMIT
        m4 = max(-1, int(calm) - int(cut) - int(skip))
        m5.append((m1 + m2 + m4) / 3)
    short = weakness(f, *cfg.MOOD)
    return dict(
        mature=sentiment(market, short),
        weak3=short,
        weak20=risk,
        skip=skip,
        calm=calm,
        board5=board,
        cut=cut,
        m1=m1 * 100,
        m2=m2 * 100,
        m5=m5[-1] * 100,
        m7=(m5[-1] + m5[-2] + m5[-3]) / 3 * 100,
    )


def volatility(raw, code):
    """先以分算每日真实波幅。ATR5 为百分数，A0 为十日波幅小数。"""
    rows = []
    for day in list(raw)[-cfg.ATR_LONG :]:
        part = raw[day].reindex([code])
        rows.append(bars(part)[0, :5])
    return atr(np.asarray(rows))


def atr(series):
    def value(n):
        q = series[-n:, :5]
        if len(q) < n or not (q > 0).all():
            return None
        ref, _, hi, lo, _ = q.T
        spread = np.maximum(ref, hi) - np.minimum(ref, lo)
        return (
            float(np.mean(100 * spread / ref))
            if n == cfg.ATR_SHORT
            else float(np.mean(spread / ref))
        )

    return value(cfg.ATR_SHORT), value(cfg.ATR_LONG) or 0.0
