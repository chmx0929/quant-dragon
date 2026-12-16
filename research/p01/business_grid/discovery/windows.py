"""按每个可能的收盘启动，各自从空仓回放。窗口长度为次日起的交易日数。"""

from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    basket,
    guarded,
    cash_split,
    period_bank as pb,
    rank_slots as slots,
    rolling,
    utility,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = guarded.DIR / "windows"
SPANS = (60, 120, 240, 360, 480, 720)


@njit(parallel=True, cache=True)
def all_dates(order, active, topics, picks, sold, opening, mark, spans, seats, kind):
    length = picks.shape[1]
    out = np.full((length, len(spans) + 1, 4), np.nan, np.float64)
    seq, pp, ss, tt = slots.views(order, active, picks, sold, topics)
    for start in prange(length - 1):
        v, n, w, _ = basket.simulate(
            seq, seq[0], seats, kind, False, pp, tt, ss, opening, mark, start, length
        )
        for k in range(len(spans) + 1):
            stop = len(v) if k == len(spans) else spans[k] + 1
            if stop > len(v):
                continue
            out[start, k, 0], out[start, k, 1], out[start, k, 2], out[start, k, 3] = (
                rolling.stats(v, n, w, 0, stop)
            )
    return out


def compute(b, name, order, enabled, topics, cfg, ref):
    days = b.dates
    data = all_dates(
        np.ascontiguousarray(order[: cfg.width]),
        enabled,
        topics,
        b.picks,
        b.sold,
        b.opening,
        b.mark,
        np.asarray(SPANS),
        int(cfg.seats),
        int(cfg.kind),
    )
    ref = ref[ref.algo == name].sort_values("begin")
    checks = []
    # 以固定步长抽取交易起点和长度，同完整日序重新核对每一笔入场。
    for j, start in enumerate(range(0, len(days) - 60, 83)):
        width = SPANS[j % len(SPANS)]
        stop = min(len(days), start + width + 1)
        path, _ = slots.verify(b, order, enabled, topics, cfg, start, stop)
        stats = rolling.stats(
            path.nav.to_numpy(), path.n.to_numpy(), path.w.to_numpy(), 0, len(path)
        )
        index = SPANS.index(width) if stop - start == width + 1 else -1
        require(
            np.allclose(stats, data[start, index], atol=1e-10, rtol=1e-10),
            "逐日起步独立复算有误",
        )
        checks.append(dict(algo=name, first=days[start], stop=days[stop - 1]))
    for r in ref.itertuples():
        start = max(0, b.stamp(str(r.begin) + "0101") - 1)
        require(
            np.allclose(
                data[start, -1], [r.n, r.w, r.equity, r.dd], atol=1e-10, rtol=1e-10
            ),
            "年度重启对照不同 " + name,
        )
    start, width = np.where(np.isfinite(data[:, :, 0]))
    span = np.asarray([*SPANS, 0])[width]
    end = np.where(span == 0, len(days) - 1, start + span)
    z = pd.DataFrame(data[start, width], columns=bank.DAILY)
    z["win"] = z.w / z.n.replace(0, np.nan)
    z["n"] = z.n.astype(int)
    z["w"] = z.w.astype(int)
    z = utility.annotate(z)
    z["combined"] = z.combined.mask(z.n.eq(0))
    return z.assign(
        algo=name, signal=days[start], first=days[start + 1], last=days[end], span=span
    ), checks


def compare(z):
    keys = ["span", "signal", "first", "last"]
    scores = ["n", "win", "equity", "dd", "combined"]
    base = z[z.algo == "online"][keys + scores]
    rows = []
    for name, all0 in z[z.algo != "online"].groupby("algo"):
        q = all0.merge(base, on=keys, validate="one_to_one", suffixes=("", "_p01"))
        for mark, limit in (
            ("2022", "20220101"),
            ("2023", "20230101"),
            ("2025", "20250101"),
        ):
            for span, h in q[(q["first"] >= limit) & (q.span > 0)].groupby("span"):
                out = dict(
                    algo=name,
                    since=mark,
                    span=span,
                    windows=len(h),
                    both=int(((h.n > 0) & (h.n_p01 > 0)).sum()),
                )
                for k in scores:
                    a = h[k]
                    b = h[k + "_p01"]
                    delta = (a - b).dropna().to_numpy()
                    if k == "dd":
                        delta = -delta
                    out["ahead_" + k] = (
                        float((delta > 1e-10).mean()) if len(delta) else np.nan
                    )
                    out["median_" + k] = a.median()
                    out["online_" + k] = b.median()
                    out["worst_" + k] = a.max() if k == "dd" else a.min()
                rows.append(out)
    return pd.DataFrame(rows)


def main():
    init()
    tick = perf_counter()
    rows = []
    checks = []
    with pb.assets(False) as b:
        base = rolling.control(b.a)
        require(np.array_equal(b.dates, base.dates), "对照日历不同")
        topics = basket.contexts(b)
        monthly, orders, flags, dates = cash_split.roster()
        require(np.array_equal(dates, b.dates), "月度日历错位")
        score = pd.read_csv(guarded.DIR / "month_review/comparison.csv")
        online = pd.read_csv(guarded.DIR / "fixed/controls.csv")
        original = np.zeros(base.size, np.int16)
        one = slots.designs().iloc[24].copy()
        one["width"] = 1
        designs = [
            (
                base,
                "online",
                original,
                np.ones_like(original, bool),
                np.full_like(original, -1),
                one,
                online,
            )
        ]
        designs.extend(
            (b, "s" + str(code), order, active, topics, slots.designs().iloc[0], score)
            for code, order, active in zip(monthly.id, orders, flags)
        )
        annual = slots.source("verified/2")
        order, active, _ = slots.load(annual)
        annual_report = pd.read_csv(
            slots.source("evidence/verified/2") / "comparison.csv"
        )
        designs.append(
            (
                b,
                "m0",
                order[0],
                active[0],
                topics,
                slots.designs().iloc[0],
                annual_report,
            )
        )
        designs.append(
            (
                b,
                "r0",
                order[0],
                active[0],
                topics,
                slots.designs().iloc[24],
                annual_report,
            )
        )
        for account, name, order, active, themes, cfg, ref in designs:
            z, tests = compute(account, name, order, active, themes, cfg, ref)
            if name.startswith(("m", "r")):
                z = z[z["first"] >= "20230101"]
            rows.append(z)
            checks.extend(tests)
            print(name, len(z), len(tests), round(perf_counter() - tick, 1), flush=True)
    report = pd.concat(rows, ignore_index=True)
    table(DIR / "accounts.parquet", report)
    table(DIR / "comparison.csv", compare(report))
    table(DIR / "checks.csv", pd.DataFrame(checks))
    dump(
        DIR / "audit.json",
        dict(
            paths=len(report),
            rechecks=len(checks),
            files={
                k: digest(DIR / k)
                for k in ("accounts.parquet", "comparison.csv", "checks.csv")
            },
        ),
    )


if __name__ == "__main__":
    main()
