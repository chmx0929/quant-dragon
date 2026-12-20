"""另将成交压力纳入选择，独立保留原选择。分钟门槛只在已经发出的订单穿价后判断。"""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd

from research.auction_v4_20261219.fills import replay
from research.auction_v4_20261219.resilience import quick
from research.board_v4_20261220.anchored import short
from research.ladder_v4_20261220 import minutes
from research.ladder_v4_20261220.minutes import supplement

from .designs import NS, NW, decode
from .selection import WINDOWS, formula
from .sweep import Grid, Local, Result, quote_path, sweep

SCENES = ("matched", "direct", "miss", "late", "five")
LABELS = dict(
    Pre="ExecPre",
    Post24="Exec24",
    Post25="Exec25",
    Stable="Safety",
    Main="ExecMain",
    Recent="ExecRecent",
)


def limits(lab, proof):
    a = lab.a
    path = a.x.bars
    book = np.full((len(a.days), 24, 2), -1, np.int32)
    records = []
    for i in np.flatnonzero(a.p[:, 0] != 0):
        sid = abs(int(a.p[i, 0]))
        code = a.x.stocks[sid]
        col = path.index[sid, 1]
        for age in range(1, min(len(a.days) - i, book.shape[1])):
            t = i + age
            row = path.values[t, col]
            ref, op, hi, lo, _, cap, floor = map(int, row[:7])
            buy = age == 1
            if not 0 < floor < ref < cap < 9999900:
                if buy:
                    break
                continue
            if buy:
                if not row[9] or not (floor <= op <= cap) or lo <= 0:
                    break
                offset = int(a.p[i, 1])
                minimum = min((ref * (10000 + offset - 25) - 1) // 10000, cap - 1)
                maximum = min((ref * (10000 + offset) - 1) // 10000, cap - 1)
                if lo >= maximum:
                    break
                if row[12] and op < minimum:
                    continue
            else:
                if not (row[10] or (row[11] and op == floor)) or hi <= floor or lo <= 0:
                    continue
                ceiling = min(cap - 1, (ref * 10040 + 9999) // 10000)
                if row[12] and op > ceiling:
                    # 8 日到期的最慢卖出在第 9 日已可成交，此后没有在仓路径。
                    if age >= 9:
                        break
                    continue
            key = f"{code}_{a.days[t]}"
            data = proof.get(key)
            if data is None:
                bound = 0
            elif len(data) < 5:
                bound = 99999999 if buy else 1
            else:
                bound = np.sort(data[:, 3 if buy else 2])[4 if buy else -5]
                assert bound > 0
            book[i, age, 0 if buy else 1] = bound
            records.append(
                dict(
                    code=code,
                    signal=a.days[i],
                    age=age,
                    buy=buy,
                    day=a.days[t],
                    bound=bound,
                    minute_count=len(data) if data is not None else -1,
                )
            )
    return book, pd.DataFrame(records)


def test_five(grid, level, values, model, indices):
    """抽查分钟深度命中、所有失败日期和同一个账户的完整 27 列。"""
    lab = grid.lab
    a = lab.a
    lo, hi = a.days.searchsorted([values.start, values.stop or 20990101])
    rng = np.random.default_rng(20261220066 + values.start + values.stop)
    choices = {0, NS - 1, *rng.integers(NS, size=48), *indices}
    cache = {}
    diff = 0.0
    miss = 0
    for idx in sorted(choices):
        x, y = divmod(idx, NW)
        item = lab.make(decode(idx))
        b, r, _ = short(item, hi)[1]
        z, missed = replay(b, values.start, r, "five", cache)
        shock = np.zeros((hi, 3))
        for record in missed:
            assert (
                record["missed"] and not record["opening"] and 0 <= record["bars"] < 5
            )
            shock[lab.days.searchsorted(record["day"]), record["slot"]] = 1.0
        base = b.run(values.start, r, shock=shock)
        raw = quote_path(
            a.days,
            a.x.bars,
            a.p,
            a.cool,
            a.calm,
            lo,
            hi,
            grid.prices[x],
            grid.offers[x],
            0,
            level,
        )
        bare = short(item, hi)[0]
        # 预算无关的列逐日核对，另核对基础档的全部账户列。
        ref = bare.run(
            values.start,
            r,
            stop=values.stop or None,
            shock=np.pad(shock, ((0, len(lab.days) - hi), (0, 0))),
        )
        np.testing.assert_allclose(raw, ref, atol=1e-11)
        assert np.array_equal(
            base[:, [3, 4, 6, 7, 10, 13, 15, 19]], raw[:, [3, 4, 6, 7, 10, 13, 15, 19]]
        )
        assert quick(base) == z
        wins, completed, held = values.counts[x]
        assert int(base[-1, 6]) == held and wins == z["w"] and completed == z["n"]
        before = np.flatnonzero(base[:, 10])[:completed] - 1
        gains = base[base[:, 3] > 0, 0] / base[before, 0]
        penalty = np.log(np.maximum(1.0, np.sort(gains)[-2:])).sum() * 242 / len(base)
        check = [z["gain"], z["dd"], z["score"], z["score"] - penalty]
        np.testing.assert_allclose(check, values.metrics[x, y], atol=1e-10, rtol=1e-11)
        diff = max(diff, float(np.max(np.abs(values.metrics[x, y] - check))))
        miss += len(missed)
    return dict(window=model, rows=len(choices), deliberate_failures=miss, error=diff)


def run(p, lab, index):
    grid = Grid(lab)
    smooth = Local()
    out = {}
    selected = {}
    joint = None
    tables = []
    proofs = []
    checks = []
    a = lab.a
    with patch.object(minutes, "local", local_fast), supplement(p) as proof:
        level, tape = limits(lab, proof)
        out["fifth"] = tape
        out["fifth_extra"] = proof.coverage()
        for label, start, stop in WINDOWS:
            print("成交压力训练", label, flush=True)
            lo, hi = lab.days.searchsorted([start, stop or 20990101])
            margin = None
            by = {}
            for mode in SCENES:
                if mode == "five":
                    v, n = sweep(
                        a.days,
                        a.x.bars,
                        a.p,
                        a.cool,
                        a.calm,
                        grid.prices,
                        grid.offers,
                        grid.weights,
                        lo,
                        hi,
                        0,
                        level,
                    )
                    z = Result(start, stop, mode, v, n)
                else:
                    z = grid.evaluate(start, stop, mode)
                diff = z.relative()
                if margin is None:
                    margin = diff.copy()
                else:
                    np.minimum(margin, diff, out=margin)
                by[mode] = z
            prof = smooth.blur(margin)
            which = smooth.best(prof)
            targets = {LABELS[label]: which}
            if not stop:
                joint = margin.copy() if joint is None else np.minimum(joint, margin)
                if label == "Stable":
                    targets["AllWeather"] = smooth.best(smooth.blur(joint))
            for k, i in targets.items():
                selected[k] = i
                tables.append(
                    dict(
                        tag=k,
                        window=label,
                        start=start,
                        stop=stop,
                        **formula(i),
                        min_diff=margin.ravel()[i],
                        near=prof.ravel()[i],
                        joint=joint.ravel()[i] if joint is not None else np.nan,
                    )
                )
            pool = {**index, **selected}
            proofs.append(test_five(grid, level, by["five"], label, pool.values()))
            for mode, z in by.items():
                if mode != "five":
                    grid.test(z, pool.values())
                gap = z.relative().ravel()
                for k, i in pool.items():
                    checks.append(
                        dict(
                            window=label, tag=k, mode=mode, id=i, **z.row(i), gap=gap[i]
                        )
                    )
                del gap
            by.clear()
            del z, v, n, diff, prof, margin
    out.update(
        stress_selection=pd.DataFrame(tables),
        stress_check=pd.DataFrame(proofs),
        stress_grid=pd.DataFrame(checks),
        stress_test=pd.DataFrame(grid.verification),
    )
    return out, selected


def local_fast(code, requested):
    """仅补 2022 年起封存分钟缺口。不取快照之外日期，也不改写原文件。"""
    from research.regime_v4_20261219 import panel

    path = panel.ROOT / "data/minute/by_stock" / (code.replace(".", "_") + ".parquet")
    if not path.exists():
        return {}
    tab = pd.read_parquet(
        path, columns=["ts_code", "trade_time", "open", "high", "low", "close", "vol"]
    )
    dates = pd.to_datetime(tab["trade_time"], format="%Y-%m-%d %H:%M:%S")
    d = dates.dt.year * 10000 + dates.dt.month * 100 + dates.dt.day
    kept = d.isin(requested) & (tab.vol > 0)
    assert (tab.ts_code[kept] == code).all()
    dd = dates[kept]
    raw = np.column_stack(
        [
            dd.dt.hour * 100 + dd.dt.minute,
            np.rint(
                tab.loc[kept, ["open", "high", "low", "close"]].to_numpy(float) * 100
            ),
        ]
    ).astype("i4")

    # 按原始顺序稳定分日，再做与旧版一致的分钟排序。避免在每一日扫描整只股票。
    if not len(raw):
        return {}
    days = d[kept].to_numpy()
    ix = np.argsort(days, kind="stable")
    days, raw = days[ix], raw[ix]
    marks = np.r_[0, np.flatnonzero(days[:-1] != days[1:]) + 1, len(days)]
    out = {}
    for lo, hi in zip(marks[:-1], marks[1:], strict=True):
        b = raw[lo:hi]
        out[int(days[lo])] = b[np.argsort(b[:, 0])]
    return out
