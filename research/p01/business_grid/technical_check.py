"""按历史日线逐条重算形态，另对 B 形态和主网格的 20,020,000 个相同坐标做无损对照。"""

from math import isclose
from itertools import groupby
import gc
import numpy as np
import pandas as pd

from . import (
    design,
    events,
    kernel,
    technical_forms as forms,
    technical_universe as universe,
)
from .settings import check, csv, require


def above(a, b):
    return a > b and not isclose(a, b, rel_tol=1.0e-12, abs_tol=0.0)


def decide(p, row, spec):
    """用单股票历史重新计算 MA、上穿、缩量与回踩。禁止读取信号日后的价格。"""
    t, j = int(row.t), int(row.j)
    px = p.adj[: t + 1, j]
    amt = p.amount[: t + 1, j]
    rp = p.pct[: t + 1, j]

    def ma(k, n):
        return float(np.mean(px[k - n : k]))

    def cross(k):
        return above(px[k], ma(k, 7)) and not above(px[k - 1], ma(k - 1, 7))

    form = spec["form"]
    v = spec.get
    if row.amount < v("amount", 1) or row.tail > v("tail", 0.75):
        return False
    if form not in ("B02", "B03") and row.count < v("limit", 50):
        return False
    if form not in ("B01", "B03") and row.score < v("score", 40):
        return False
    if form == "frontier" and 100 * row.strength < v("strength"):
        return False
    if form == "B14" and row.rising < v("minimum"):
        return False
    rate = getattr(row, "q" + str(v("quantile"))) if form == "B13" else v("pct", 5.5)
    upper = v("top", 9.5)
    avg = np.mean(amt[t - 5 : t])
    gain = rp[t]
    vol = amt[t] > v("vol", 1.1) * avg
    strong = vol and rate < gain <= upper
    b = strong and cross(t)
    c = cross(t) and not b and amt[t] > v("weak", 1.0) * avg
    if form in ("B", "B01", "B02", "B03", "B13", "B14", "frontier"):
        return b
    if form == "high":
        ceiling = max(px[t - v("days") : t])
        return strong and above(px[t], ceiling) and px[t - 1] <= ceiling
    m7 = ma(t, 7)
    m28 = ma(t, 28)
    if form == "support":
        return above(m7, m28) and px[t] >= m28 and (px[t] / m28 - 1) * 100 <= v("band")
    if form == "pullback":
        for k in range(t - 1, t - v("days") - 1, -1):
            if above(px[k], max(px[k - 20 : k])) and abs(px[t] / px[k] - 1) * 100 <= v(
                "band"
            ):
                return True
        return False
    if form in ("second", "B11", "B12"):
        if form == "B11" and b:
            return True
        if not (
            above(px[t], m7)
            and above(px[t], m28)
            and 0 < gain <= rate
            and vol
            and row.lo <= m7 * (1 + v("touch") / 100)
        ):
            return False
        for k in range(t - v("first", 1), t - v("days") - 1, -1):
            if not (cross(k) and rp[k] > rate):
                continue
            if form == "B12" and any(
                above(ma(u, 7) * (1 - v("breakage") / 100), px[u])
                for u in range(k + 1, t)
            ):
                continue
            return True
        return False
    a = (
        not above(px[t], m7)
        and above(px[t], m7 * (1 - v("band", 3.0) / 100))
        and amt[t] < v("shrink", 0.8) * avg
    )
    require(form in ("A", "C", "AB", "BC", "ABC"), "未核验的形态")
    return bool(("A" in form and a) or ("B" in form and b) or ("C" in form and c))


def validate_masks(engine, stats):
    x = engine.x
    ref = stats[stats["mode"] == x.mode].set_index("form_id")
    require(
        len(ref) == 7186 and (ref.missing == 0).all() and not x.df["tail"].isna().any(),
        "不能忽略缺测",
    )
    samples = []
    rng = np.random.default_rng(1215)
    rows = list(x.df.itertuples())
    groups = groupby(enumerate(forms.terms()), key=lambda item: item[1]["form"])
    for name, group in groups:
        true = false = 0
        for ix, spec in group:
            mask = engine.mask(**spec)
            require(
                int(mask.sum()) == ref.at[ix, "candidates"]
                and ref.at[ix, "form"] == name,
                "形态样本变化",
            )
            for pos in (True, False):
                available = np.flatnonzero(mask if pos else ~mask)
                n = min(len(available), 6 if name == "frontier" else 32)
                for i in rng.choice(available, size=n, replace=False):
                    row = rows[i]
                    got = decide(x.a.p, row, spec)
                    require(got == pos, f"形态不同 {spec} {row.day} {row.code} {pos}")
                if pos:
                    true += n
                else:
                    false += n
        samples.append(dict(mode=x.mode, form=name, positive=true, negative=false))
    return samples


def equal(reference, current):
    for tag, i, j in zip(
        (
            "next",
            "dates",
            "curves_id",
            "curves",
            "begin",
            "stop",
            "cuts",
            "buy_idx",
            "buy",
            "sell_idx",
            "sell",
        ),
        (*reference[0], *reference[1:]),
        (*current[0], *current[1:]),
        strict=True,
    ):
        require(np.array_equal(i, j, equal_nan=True), "形态 B 复算未对齐 " + tag)


def run():
    check()
    stats = pd.read_csv(universe.DIR / "signals.csv")
    a = events.assets()
    events.with_book(a, "base")
    b = forms.buys()
    reference = b.copy()
    reference[:, 3:5] = [5.5, 9.5]
    s = np.asarray(list(design.sells()), np.int32)
    modes = ("joint_fin", "online")
    old = {m: kernel.compress(events.tape(a, m), reference, s) for m in modes}
    del a
    gc.collect()
    a = universe.assets()
    checks = []
    samples = []
    for mode in modes:
        x = universe.tape(a, mode)
        engine = forms.Forms(x)
        forms.verify(engine)
        obj = kernel.compress(engine.adjusted(dict(form="B")), b, s)
        equal(old[mode], obj)
        checks.append(
            dict(
                mode=mode,
                buy=len(b),
                sell=len(s),
                pairs=len(b) * len(s),
                buy_paths=len(obj[1]),
                sell_paths=len(obj[3]),
                curves=len(obj[0][3]),
                match=True,
            )
        )
        print(checks[-1], flush=True)
        samples.extend(validate_masks(engine, stats))
        del engine, x, obj
    csv("technical/equality.csv", pd.DataFrame(checks))
    csv("technical/sampling.csv", pd.DataFrame(samples))
    print(
        pd.DataFrame(samples)
        .groupby("mode")[["positive", "negative"]]
        .sum()
        .to_string(),
        flush=True,
    )


if __name__ == "__main__":
    run()
