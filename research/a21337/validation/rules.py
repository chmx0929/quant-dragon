"""Transparent close-only ranking hypotheses. All ties are settled by increasing security code."""

from __future__ import annotations
from itertools import product
import time
import numpy as np

from engine.a21337_factors import INDEX, MI
from .data import tape, OUT, put
from . import factors, learn


def gates(d):
    def f(k):
        return d[:, MI[k]]

    def rolls(k, n):
        x = f(k)
        out = np.full(len(x), np.nan)
        out[n - 1 :] = np.convolve(x, np.ones(n) / n, "valid")
        return out

    adv, b20, b5 = f("adv"), f("above20"), f("above5")
    ratio, down, up = f("ratio"), f("down"), f("up")
    micro, spread = f("micro"), f("spread")
    a = f("micro_adv")
    shock = (down > 0.012) | (micro < -2.5) | (spread < -1.6)
    cold = (down > 0.006) | (micro < -1.5) | (spread < -1.0)
    safe = (down < 0.01) & (f("micro_down") < 0.055) & (micro > -1.8)
    steady = safe & (spread > -0.9) & (rolls("micro", 3) > -0.65)
    calm = steady & (rolls("down", 5) < 0.009) & (rolls("micro", 5) > -0.45)
    out = {
        "all": np.ones(len(d), bool),
        "safe": safe,
        "steady": steady,
        "calm": calm,
        "wide": adv > 0.5,
        "broad": b20 >= 0.5,
        "thin": b20 < 0.5,
        "healthy": (b20 > 0.36) & (adv > 0.38) & safe,
        "expand": (ratio > 1.08) & (adv > 0.52),
        "strong": (adv > 0.62) & (b20 > 0.55),
        "bounce": (b20 < 0.42) & (adv > 0.57),
        "cool": (adv < 0.37) & (b20 > 0.4) & (down < 0.012),
        "selloff": adv < 0.22,
        "stress": shock,
        "bottom": (b20 < 0.25) & (adv > 0.32),
        "low": b20 < 0.3,
        "new_high": (up > 0.014) & (down < 0.0035),
        "new_low": (down > 0.0065),
        "rotate": (spread > 0.2) & (down < 0.007),
        "small": (a > 0.54) & (micro > 0) & safe,
        "narrow": (a < 0.33) & (spread < 0),
        "follow": (rolls("spread", 5) > 0) & safe,
        "small_trend": (f("micro_above") > 0.5) & safe,
        "warm": (b5 > 0.55) & (down < 0.005),
        "stable": (b5 > 0.38) & (b20 > 0.31) & calm,
        "drawdown": (rolls("m1", 5) < -0.5) & (adv > 0.4),
        "recover": (b5 > b20 + 0.10) & (adv > 0.43),
        "cross": (adv > 0.52) & (np.roll(adv, 1) < 0.38),
        "green": (f("body") > 0.35) & (f("gap") < 0.25),
        "fluct": (f("dispersion") > 2.5) & safe,
        "soft": (f("dispersion") < 2.4) & steady,
        "volume": (ratio > 0.98) & steady,
        "quiet": (ratio < 1.02) & steady,
        "leaders": (up > 0.022) & (up > down * 5) & safe,
        "fear": (adv < 0.35) & ~cold,
        "balance": (adv > 0.32) & (adv < 0.78) & safe,
        "tiny": (rolls("micro", 5) > 0.25) & calm,
        "reverse": (adv > 0.55) & (np.roll(a, 1) < 0.3) & safe,
        "flush": (b20 < 0.2) & (adv < 0.3),
        "repair": (b5 < 0.34) & (adv > 0.38) & (down < 0.01),
    }
    values = np.stack(list(out.values()))
    values[:, : min(71, len(d))] = False
    return list(out), values


def split(x):
    return {key: x[:, i] for key, i in INDEX.items()}


def masks(b, ok):
    p = b["price"]
    c = b["rank_cap"]
    amt = b["amount"]
    loc = b["loc"]
    r = b["r1"]
    r5 = b["r5"]
    r20 = b["r20"]
    vol = b["rank_volatility20"]
    g = (b["n"] >= 2) & np.isfinite(b["breadth"]) & np.isfinite(b["g1"])
    healthy = (r > -9.6) & (r < 9.6) & (p >= 2) & (b["mean_span20"] < 7) & (amt > 0.05)
    hot = g & (b["g1"] > 0) & (b["breadth"] >= 0.5)
    strong = hot & (b["strength"] > 0.45) & (b["g3"] > 0)
    safe = healthy & (b["locked_days20"] < 2) & (abs(r20) < 25) & (b["down_vol20"] < 3.8)
    micro = c < 0.14
    normal = (c > 0.05) & (c < 0.85)
    weak = (r < -0.5) & (r5 < 0.5)
    return {
        "base": ok,
        "peer": ok & g,
        "liquid": ok & healthy & g & (amt >= 0.5),
        "safe": ok & safe & g,
        "other": ok & g & normal & healthy,
        "micro": ok & g & micro & safe,
        "tiny": ok & g & (c < 0.04) & healthy,
        "mid": ok & g & (c > 0.15) & (c < 0.60) & healthy,
        "bigger": ok & g & (c > 0.45) & healthy,
        "calm": ok & g & safe & (vol < 0.55),
        "hot": ok & healthy & hot,
        "strong": ok & healthy & strong,
        "weak": ok & healthy & weak & g,
        "lag": ok & healthy & weak & hot,
        "rising": ok & healthy & g & (r > 1) & (loc > 0.6),
        "fall": ok & g & (r < -3) & (r > -9.8) & (r5 < -4),
        "under": ok & g & (r5 < -7) & (r20 < 0) & (r > -9.8),
        "close_min": ok & g & safe & (loc < 0.25) & (r < 0),
        "down": ok & g & (b["down_lock"] > 0.5) & (b["span"] > 1.0),
        "touch": ok & g & (b["hit_down"] > 0.5) & (b["down_lock"] < 0.5),
        "up": ok & g & (b["up_lock"] > 0.5) & (b["span"] > 1.0),
        "first": ok & g & (b["up_lock"] > 0.5) & (b["locked_days20"] < 2) & (b["span"] > 1.0),
        "fail": ok & g & (b["hit_up"] > 0.5) & (b["up_lock"] < 0.5),
        "break": ok & hot & (b["high10"] > 0) & (r > 3) & (r < 9.8) & (b["vol5"] > 1.1) & (loc > 0.65),
        "pull": ok & healthy & hot & (r5 < 0) & (r20 > 2) & (loc > 0.4),
        "rebound": ok & g & healthy & (r > 1) & (r < 7) & (b["prev5"] < -3) & (loc > 0.5),
        "diverge": ok & g & healthy & (r < b["g1"] - 1.5) & (loc < 0.4),
        "wash": ok & g & healthy & (r < 0) & (b["vol5"] < 0.85) & (r20 > -10),
        "trend": ok & g & healthy & (b["ma20"] > 0) & (b["ma5"] > 0) & (r20 < 26),
        "fast": ok & g & healthy & (r > 3) & (loc > 0.65) & (b["body"] > 1) & (b["prev5"] < 12) & strong,
    }


def scores(b):
    small = 1 - b["rank_cap"]
    cheap = 1 - b["rank_avg_amt20"]
    cold = 1 - b["rank_turnover_avg20"]
    calm = 1 - b["rank_volatility20"]
    turn = b["rank_turnover"]
    rev = 1 - b["rank_r1"]
    rev5 = 1 - b["rank_r5"]
    inv = 1 - b["rank_r20"]
    weak = 1 - b["loc"]
    lead = 1 - b["rank_lead"]
    gap = 1 - b["rank_mean_gap20"]
    open_alpha = gap + b["rank_mean_body20"]
    signal = small + cold + calm
    bounce = rev + rev5 + weak
    drift = b["rank_ret60"] - b["rank_r5"]
    gain = np.clip(b["r1"] / 6, -1.5, 1.5)
    rel = (b["g1"] - b["r1"]) / 4
    heat = b["g1"] * 0.12 + b["breadth"] + b["strength"] * 1.3
    return dict(
        size=-b["cap"],
        illiquid=-b["avg_amt20"],
        quiet=-b["turnover_avg20"],
        lowrisk=-b["volatility20"],
        tiny=small * 3 + calm,
        stable=signal,
        smallflow=small * 2 + cold + cheap,
        neutral=calm + cold + cheap,
        liqd=turn + b["rank_cap"],
        turn=-b["turnover"],
        quietdip=rev + small * 2 + cold + calm,
        smallrev=small * 2 + rev + rev5 + weak,
        smallturn=small * 2 + b["rank_turnover"] - b["rank_turnover_avg20"] + calm,
        microtrend=small * 2 + drift + cold,
        under=signal + inv + rev5,
        day=-b["r1"],
        week=-b["r5"],
        month=-b["r20"],
        dollar=-b["amount"],
        normalized=b["mean_rev"],
        pulse=bounce,
        decline=rev + rev5 + inv + lead,
        weak=lead + rev5 + weak,
        peer=rel + b["strength"] + b["breadth"] + weak * 0.5,
        lag=lead + rev5 + small + cold,
        rotation=heat + lead + rev5,
        fade=-b["body"],
        wash=bounce + cold + calm,
        pressure=-b["amount_pressure5"] + small + cold,
        upper=b["upper_shadow"],
        lower=b["lower_shadow"],
        close=b["loc"] + b["rank_r1"] + turn,
        gap=-b["gap"],
        gapmean=-b["mean_gap20"],
        body=b["mean_body20"],
        open=open_alpha,
        opencalm=open_alpha + small + calm + cold,
        opendip=open_alpha + rev * 2 + weak + rev5,
        openlag=open_alpha + lead + rev5,
        active=turn + rev5 + small + rev,
        retrace=drift + lead + cold,
        imbalance=-b["gap_skew"] + rev + rev5,
        surprise=-(b["gap"] - b["mean_gap20"]) / (b["gap_sd20"] + 0.3),
        skid=-b["ma5"] / (b["volatility20"] + 0.2),
        coldgap=gap + cold + cheap + small,
        gaprevert=1 - b["rank_gap"] + rev + weak + small,
        oversold=-b["hi_dist20"] - b["lo_dist20"],
        rise=gain + b["loc"] + heat,
        higher=b["r20"] - 0.4 * b["r5"],
        lead=b["lead"] + b["g1"] * 0.5,
        fast=2 * b["loc"]
        + np.minimum(b["vol5"], 4)
        + 0.35 * b["body"]
        + 2 * b["strength"]
        + b["breadth"]
        + 0.2 * b["g1"],
        breakout=-b["r5"]
        + 0.75 * b["r1"]
        + b["loc"]
        + np.nan_to_num(b["g5"])
        + 0.2 * np.nan_to_num(b["g20"]),
        broad=heat + small + calm,
        hot=heat + b["loc"] + b["rank_r1"] + turn,
        resilient=small + calm + gap + rev5 + lead,
        shock=b["move_max20"] - b["r5"],
        trend=drift + small + calm + gap,
        follow=heat - b["gdiff5"] * 0.15 + cold,
        turnshock=-b["turn_ratio"] + small + cold,
        opengreen=gap + b["rank_mean_body20"] + calm + rev,
        negative=-b["mean_body20"],
        positive=b["mean_gap20"],
        downside=-b["down_vol20"],
        jolt=b["shock_max20"],
        value=small + cold + inv,
        reversion=b["reversal20"] + small + rev5 + calm,
        range=-b["span_ratio"] + rev5 + calm,
        dry=cheap + calm + rev + inv,
        leader=b["gdiff5"] * 0.15 + heat + gain,
    )


def rank_specs():
    b = {k: np.ones(2) for k in INDEX}
    s = scores(b)
    mask = masks(b, np.ones(2, bool))
    specs = []
    for f, score in product(mask, s):
        if f in ("base", "peer", "safe", "other", "liquid", "micro", "hot", "weak"):
            pass
        elif score not in (
            "size",
            "stable",
            "tiny",
            "opencalm",
            "smallrev",
            "day",
            "week",
            "month",
            "quietdip",
            "open",
            "turn",
            "liqd",
            "lowrisk",
            "wash",
            "smallflow",
            "opendip",
            "rise",
            "lag",
            "gap",
            "under",
            "close",
            "pulse",
            "drift",
            "broad",
            "follow",
            "hot",
            "fast",
            "breakout",
            "early",
            "shock",
        ):
            continue
        specs.append((f, score))
    return specs


def top(scores, ok, k):
    ix = np.flatnonzero(ok & np.isfinite(scores))
    if not len(ix):
        return np.empty(0, np.int16)
    if len(ix) > 2 * k:
        pivot = np.partition(scores[ix], -k)[-k]
        ix = ix[scores[ix] >= pivot]
    return ix[np.argsort(-scores[ix], kind="stable")[:k]]


def day_rank(x, ok, specs, k):
    b = split(x)
    mask = masks(b, ok)
    val = scores(b)
    out = np.full((len(specs), k), -1, np.int16)
    # Sort once by score, then select the first eligible tickers in each mask.
    by = {}
    for idx, (m, s) in enumerate(specs):
        by.setdefault(s, []).append((idx, m))
    for name, rows in by.items():
        score = val[name]
        ix = np.flatnonzero(ok & np.isfinite(score))
        order = ix[np.argsort(-score[ix], kind="stable")]
        for idx, key in rows:
            r = order[mask[key][order]][:k]
            out[idx, : len(r)] = r
    return out


def build(a, start=2020, stop=2023, k=10, custom=None):
    t0 = time.perf_counter()
    x = factors.get(a)
    ok = learn.eligible(a)
    specs = rank_specs() if custom is None else custom
    p = np.full((len(specs), a.n, k), -1, dtype=np.int16)
    lo = int(a.days.searchsorted(str(start) + "0101"))
    hi = int(a.days.searchsorted(str(stop + 1) + "0101"))
    for t in range(lo, hi):
        p[:, t] = day_rank(x[t - 60], ok[t], specs, k)
        if (t - lo) % 240 == 0:
            print(t, a.days[t], round(time.perf_counter() - t0, 1), flush=True)
    print(len(specs), p.shape, "seconds", round(time.perf_counter() - t0, 1), flush=True)
    return specs, p


if __name__ == "__main__":
    a = tape()
    specs, p = build(a)
    put(OUT / "rules.json", specs)
    np.save(OUT / "rules.npy", p)
