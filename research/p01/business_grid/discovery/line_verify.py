"""用整数分价及原始因子独立还原均线收复，按所需证据单独复查日期、首选和敏感度。"""

from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    catalog_source as cs,
    joint_input as ji,
    lagged,
    links,
    manual,
    month_shuffle as ms,
    nominal,
    panel,
    relearn as rl,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rl.DIR / "lines"
TAGS = (14, 158, 302, 446)
KEEP = "t j theme r1 r5 price amount location strong weak clear verified ratio corr_best corr_second companions participation theme_n c_r1 c_r5 c_r20 c_ma5 c_ma20 c_bull lower upper vol5 ma20 mv body width5 r3 up5".split()


def scaled(a, f):
    values = np.where(np.isfinite(a), a, 0.0) * f
    result = np.rint(values)
    require(np.max(np.abs(result - values)) < 1e-4, "行情精度不足")
    return result.astype(np.int64)


def crossing(money, t, j, width):
    require(int(t.min()) > width, "均线历史不够")
    now = money[t, j]
    then = money[t - 1, j]
    total = np.zeros(len(t), np.int64)
    complete = np.ones(len(t), bool)
    for k in range(1, width + 1):
        block = money[t - k, j]
        complete &= block > 0
        total += block
    prior = money[t - width - 1, j]
    valid = complete & (prior > 0) & (now > 0)
    prev = total - then + prior
    return valid, (then * width - prev), (now * width - total)


def rebuild(b):
    records = []
    with lagged.alternate(b.a):
        for start, _ in links.blocks(b.a.p):
            raw = panel.block(b.a, start)
            x = panel.aligned(b.a, raw, "priority", None)
            q = x[KEEP].copy()
            subset = raw.loc[x.index]
            q["wave"] = subset.wave
            q["proof"] = subset.proof
            q["agreed"] = subset.agree
            q["endorsed"] = (subset.proof % 4 >= 2).astype(np.int8)
            records.append(q)
    return pd.concat(records, ignore_index=True)


def data(early):
    stage = rl.STAGES[int(not early)]
    dest = DIR / stage
    tic = perf_counter()
    ref = ji.load(early)
    with nominal.data(early) as b:
        a = b.a
        p = a.p
        x = rebuild(b)
        t = x.t.to_numpy(int)
        j = x.j.to_numpy(int)
        require(
            np.array_equal(ref.days, b.dates)
            and np.array_equal(ref.codes, p.codes)
            and (np.diff(t * len(p.codes) + j) > 0).all(),
            "行情顺序错误",
        )
        require(
            (x.proof >= 0).all()
            and (x.theme >= 0).all()
            and ((x.clear == 1) | (x.verified == 1)).all(),
            "归属证据缺失",
        )
        with np.load(manual.PRICE) as src:
            require(
                np.array_equal(src["days"], p.days)
                and np.array_equal(src["codes"], p.codes),
                "原始价格日期错误",
            )
            low = scaled(src["low"][t, j], 100)
        high = scaled(p.high[t, j], 100)
        close = scaled(p.close[t, j], 100)
        wide = high - low
        where = np.where(wide > 0, (close - low) * 100 > 42 * wide, True)
        pct = scaled(p.pct[t, j], 10000)
        require(
            np.array_equal(where, x.location.to_numpy() > 0.42)
            and np.array_equal(pct > 35000, x.r1.to_numpy() > 3.5),
            "收盘相对位置或涨幅有误",
        )
        amt = p.amount[t, j]
        price = (close >= 300) & (amt >= 100000) & (pct < 98000)
        stock = (x.price >= 3) & (x.amount >= 1) & (x.r1 < 9.8)
        require(np.array_equal(price, stock), "量价口径不一致")
        money = scaled(p.close, 100) * scaled(p.factor, 10000)
        require(int(money.max()) * 24 < np.iinfo(np.int64).max, "整数乘积过大")
        x["rise"] = np.int32(0)
        x["available"] = np.int32(0)
        rise = np.zeros(len(t), np.int32)
        avail = np.zeros_like(rise)
        lines = []
        for i, w in enumerate(ji.WIDTHS):
            ok, before, after = crossing(money, t, j, w)
            rise[ok & (before <= 0) & (after > 0)] |= 1 << i
            avail[ok] |= 1 << i
            lines.append(
                dict(
                    width=w,
                    available=int(ok.sum()),
                    equal_before=int((ok & (before == 0)).sum()),
                    equal_after=int((ok & (after == 0)).sum()),
                    crossed=int((rise & (1 << i) > 0).sum()),
                )
            )
        x["rise"] = rise
        x["available"] = avail
        x["base"] = ~a.risk.all[t, j]
        filters = ms.eligibility(a)
        for k, (mask, _) in enumerate(filters, 1):
            x["regular" + str(k)] = x.base & ~mask[t, j]
        trend = x.c_r5.fillna(0).clip(-12.0, 12.0) + 0.2 * x.c_r20.fillna(0).clip(
            -30.0, 30.0
        )
        rank = (
            trend
            - 0.7 * x.r1.clip(-10.0, 10.0)
            + 0.2 * x.r5.fillna(0).clip(-15.0, 15.0)
            + 3.0 * (x.strong - x.weak).astype(np.float64)
        )
        x["order"] = rank.astype(np.float32)
        x["intra"] = x.t.astype(int) - a.begin
        basic = (
            where
            & (pct > 35000)
            & price
            & (x.companions > 0)
            & (x.participation >= 0.5)
        )
        days = x[basic & x.rise.ne(0)].sort_values(
            ["t", "order", "j"], ascending=[True, False, True]
        )
        gate = np.ones((4, len(days)), bool)
        gate[1] = days.agreed == 1
        gate[2] = days.clear == 1
        gate[3] = days.endorsed == 1
        print(stage, len(x), len(days), round(perf_counter() - tic, 2), flush=True)
        logs = []
        diff = []
        for i, w in enumerate(ji.WIDTHS):
            cross = (days.rise.to_numpy() & (1 << i)) > 0
            for risk in range(3):
                allowed = days["regular" + str(risk + 1)].to_numpy()
                for h, number in enumerate(TAGS):
                    candidate = days.loc[cross & allowed & gate[h]].drop_duplicates("t")
                    selected = np.full(len(ref.days), -1, np.int16)
                    selected[candidate.intra] = candidate.j
                    actual = ref.picks[
                        i, risk, int(np.flatnonzero(ref.columns == number)[0])
                    ]
                    changes = np.flatnonzero(selected != actual)
                    for m in changes:
                        diff.append(
                            dict(
                                day=ref.days[m],
                                width=w,
                                risk=risk + 1,
                                mode=cs.MODES[h],
                                recalculated=ref.codes[selected[m]]
                                if selected[m] >= 0
                                else "",
                                usual=ref.codes[actual[m]] if actual[m] >= 0 else "",
                            )
                        )
                    logs.append(
                        dict(
                            width=w,
                            risk=risk + 1,
                            mode=cs.MODES[h],
                            plans=int((selected >= 0).sum()),
                            differences=len(changes),
                            dates=len(ref.days),
                        )
                    )
        table(
            dest / "differences.csv",
            pd.DataFrame(
                diff, columns=["day", "width", "risk", "mode", "recalculated", "usual"]
            ),
        )
        table(dest / "confirmation.csv", pd.DataFrame(logs))
        table(dest / "thresholds.csv", pd.DataFrame(lines))
        table(dest / "stock.parquet", x)
        np.savez_compressed(
            dest / "shape.npz",
            codes=np.array(p.codes, dtype=str),
            days=np.array(p.days, dtype=str),
            start=a.begin,
            end=a.stop,
            market=b.tags.gates,
            close=a.risk.all,
            pre=a.risk.morning,
        )
        dump(
            dest / "audit.json",
            dict(
                rows=len(x),
                differences=len(diff),
                source=digest(__file__),
                files={
                    k: digest(dest / k)
                    for k in [
                        "stock.parquet",
                        "confirmation.csv",
                        "thresholds.csv",
                        "differences.csv",
                        "shape.npz",
                    ]
                },
            ),
        )
        print(stage, len(diff), len(logs), round(perf_counter() - tic, 2), flush=True)


def main():
    init()
    for early in (True, False):
        data(early)


if __name__ == "__main__":
    main()
