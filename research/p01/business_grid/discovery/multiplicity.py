"""同月配对重新抽样。检验多选一时的最大上浮幅度，不能消除更早的探索或成分偏差。"""

from dataclasses import dataclass
from hashlib import sha256
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    basket,
    blend_grid as bg,
    cascade,
    gross,
    reliability as rel,
    routes,
    utility,
)
from .common import table, init, dump, digest
from ..settings import require


@dataclass
class Windows:
    ranges: np.ndarray
    draws: np.ndarray
    raw: np.ndarray


def chunks(calendar, rounds, span, seed):
    times = rel.generate(calendar, rounds, span, np.random.default_rng(seed))
    # 按日历起点和结束点复用完全相同的连续交易日。跨年回绕也在这里拆开。
    keys = {}
    groups = []
    for m in times:
        edges = np.flatnonzero(np.diff(m) != 1) + 1
        starts = np.r_[0, edges]
        stops = np.r_[edges, len(m)]
        segments = []
        for left, right in zip(starts, stops, strict=True):
            key = (int(m[left]), int(m[right - 1]) + 1)
            segments.append(keys.setdefault(key, len(keys)))
        groups.append(segments)
    ids = np.full((len(groups), max(map(len, groups))), -1, np.int32)
    for i, group in enumerate(groups):
        ids[i, : len(group)] = group
    return Windows(np.array(list(keys), np.int32), ids, times)


@njit(cache=True, parallel=True)
def aggregate(nav, n, w, ranges, draws):
    out = np.full((len(nav), len(draws)), np.nan)
    for i in prange(len(nav)):
        portions = np.empty((len(ranges), 6), np.float64)
        for k in range(len(ranges)):
            left, right = ranges[k]
            base = nav[i, left - 1] if left else 1.0
            eq = low = peak = 1.0
            loss = 0.0
            for d in range(left, right):
                eq = nav[i, d] / base if base > 0 else 1.0
                low = min(low, eq)
                peak = max(peak, eq)
                loss = max(loss, 1.0 - eq / peak)
            portions[k, 0] = eq
            portions[k, 1] = low
            portions[k, 2] = peak
            portions[k, 3] = loss
            portions[k, 4] = n[i, right - 1] - (n[i, left - 1] if left else 0)
            portions[k, 5] = w[i, right - 1] - (w[i, left - 1] if left else 0)
        for j in range(len(draws)):
            eq = peak = 1.0
            loss = 0.0
            trades = wins = 0
            for k in draws[j]:
                if k < 0:
                    break
                loss = max(loss, portions[k, 3], 1.0 - eq * portions[k, 1] / peak)
                peak = max(peak, eq * portions[k, 2])
                eq *= portions[k, 0]
                trades += int(portions[k, 4])
                wins += int(portions[k, 5])
            if eq > 0 and trades > 0:
                out[i, j] = utility.scores(eq, trades, wins, loss)[0]
    return out


def basic(h, o):
    z = rel.panel_values(h, o)
    return (
        h.nav.to_numpy()[None, :],
        np.cumsum(z[:, 1])[None, :].astype(np.int16),
        np.cumsum(z[:, 2])[None, :].astype(np.int16),
    )


def check(data, plan, dist):
    m = min(3, len(dist))
    nav, n, w = [arr[:m] for arr in data]
    before = np.column_stack([np.ones(m), nav[:, :-1]])
    ret = np.divide(nav, before, out=np.ones_like(nav), where=before > 0.0)
    inputs = np.stack(
        [ret, np.diff(n, axis=1, prepend=0), np.diff(w, axis=1, prepend=0)], axis=2
    )
    actual = rel.block_paths(inputs, plan.raw[:31])
    valid = actual[:, :, 4] > 0
    actual = actual[:, :, 3]
    actual[(actual < -1.0e7) | ~valid] = np.nan
    require(
        np.allclose(actual, dist[:m, :31], atol=1.0e-9, rtol=1.0e-10, equal_nan=True),
        "合并与按日重新抽样不一致",
    )


def roots(b, origin, corpus, width=384):
    length = len(b.dates)
    if corpus == "核心":
        folder = cascade.root()
        spec = pd.read_csv(folder / "pool.csv")
        profile = routes.read(folder / "scheduled")
        with cascade.book(b.a, spec) as (built, _):
            yield "年度参数", 0, bank.evaluate(built, profile.assignments, start=origin)
        raw = basket.layout(b)
        yield "仓位组合", 0, basket.run_all(b, raw, basket.contexts(b), start=origin)
    else:
        for label, sub in (
            ("单策略", None),
            ("日度选择", "dynamic"),
            ("年度选择", "calendar"),
            ("前期定参", "transfer"),
        ):
            if sub is None:
                tape = np.broadcast_to(
                    np.arange(b.size[0], dtype=np.int16)[:, None], b.picks.shape
                )
            elif sub == "transfer":
                tape = np.load(gross.DIR / "switch/menu/calendar/transfer.npy")
            else:
                tape = routes.read(gross.DIR / "switch/menu" / sub).assignments
            require(
                tape.shape[1] == length and tape.max() < b.size[0], "方法下标超出边界"
            )
            for i in range(0, len(tape), width):
                yield label, i, bank.evaluate(b, tape[i : i + width], start=origin)


class Compare:
    def __init__(self, begin, base, rounds, span):
        self.span = span
        self.year = begin
        self.h, self.o, self.s = rel.parts("online", begin, base)
        self.anchor = int(self.h.day.iat[0][:4] < str(begin))
        calendar = self.h.iloc[self.anchor :].reset_index(drop=True)
        self.plan = chunks(calendar, rounds, span, rel.SEED + begin * 8 + span)
        raw = basic(self.h, self.o)
        self.guide = self.draw(raw)[0]
        self.score = float(self.s.combined)
        require(np.isfinite(self.guide).all(), "线上抽样存在空账户")
        self.totals = []
        self.maxima = {}
        self.lower = {}
        self.trials = {}
        self.anchor_draws = {}
        self.fingerprints = {}
        self.started = perf_counter()
        self.labels = {}

    def draw(self, raw):
        adjusted = tuple(np.ascontiguousarray(q[:, self.anchor :]) for q in raw)
        stat = aggregate(*adjusted, self.plan.ranges, self.plan.draws)
        check(adjusted, self.plan, stat)
        return stat

    def add(self, label, offset, data):
        t = bank.summarize(data)
        require(data[0].shape[1] == len(self.h), "比较时间不同")
        t = t.assign(group=label, number=np.arange(offset, offset + len(t)))
        ids = []
        for i in range(len(t)):
            rec = sha256()
            for a in data:
                rec.update(np.ascontiguousarray(np.round(a[i], 10)).view(np.uint8))
            ids.append(rec.hexdigest())
        t["signature"] = ids
        valid = t.n.gt(0) & t.equity.gt(0)
        eligible = np.flatnonzero(valid.to_numpy())
        t["better_share"] = np.nan
        t["valid"] = valid
        # 不对难以复现的稀疏方法强行赋胜率。抽样轮次内没有平仓时该方法不参加当轮比较。
        if len(eligible):
            stats = self.draw(tuple(a[eligible] for a in data))
            gap = stats - self.guide
            ok = np.isfinite(gap)
            share = np.sum(gap > 0, axis=1) / np.maximum(1, ok.sum(axis=1))
            t.loc[eligible, "better_share"] = share
            ref = t.combined.to_numpy()[eligible] - self.score
            self.trials[label] = self.trials.get(label, 0) + len(ref)
            excess = gap - ref[:, None]
            self.maxima[label] = np.maximum(
                self.maxima.get(label, -np.inf),
                np.max(np.where(ok, excess, -np.inf), axis=0),
            )
            self.lower[label] = np.maximum(
                self.lower.get(label, -np.inf),
                np.max(np.where(ok, -excess, -np.inf), axis=0),
            )
            for i in eligible:
                if (label == "年度参数" and i + offset in (447, 308, 87, 0, 2)) or (
                    label == "仓位组合" and i + offset in (87, 1124, 1154, 1155, 481)
                ):
                    local = int(np.searchsorted(eligible, i))
                    self.anchor_draws[label + str(i + offset)] = gap[local].copy()
        self.totals.append(t)
        print(
            self.year,
            self.span,
            label,
            offset,
            len(t),
            round(perf_counter() - self.started, 1),
            flush=True,
        )

    def finish(self, folder):
        total = pd.concat(self.totals, ignore_index=True)
        total["advantage"] = total.combined - self.score
        records = []
        combined = list(self.maxima)
        for label, labels in [
            *((k, [k]) for k in self.maxima),
            ("核心两类", ["年度参数", "仓位组合"]),
            ("记录全集", combined),
        ]:
            population = total[total.group.isin(labels) & total.valid]
            champion = population.loc[population.combined.idxmax()]
            up = np.max(np.stack([self.maxima[k] for k in labels]), axis=0)
            down = np.max(np.stack([self.lower[k] for k in labels]), axis=0)
            require(np.isfinite(up).all() and np.isfinite(down).all(), "无可复核抽样")
            stats = dict(
                begin=self.year,
                months=self.span,
                group=label,
                scheduled=int(total.group.isin(labels).sum()),
                eligible=len(population),
                distinct=int(population.signature.nunique()),
                leader=champion.group + str(champion.number),
                best=champion.advantage,
                rounds=len(up),
            )
            for pre, series in [("up", up), ("down", down)]:
                for p in (50, 90, 95, 99):
                    stats[pre + str(p)] = float(np.percentile(series, p))
            for name, x in self.anchor_draws.items():
                ref = total[(total.group + total.number.astype(str)) == name].iloc[0]
                stats[name + "_gap"] = float(ref.advantage)
                stats[name + "_buffer"] = float(ref.advantage - stats["up95"])
                stats[name + "_lower5"] = float(np.nanquantile(x, 0.05))
            records.append(stats)
        stem = str(self.year) + "_" + str(self.span)
        dest = folder / stem
        table(dest / "accounts.parquet", total)
        table(dest / "summary.csv", pd.DataFrame(records))
        np.savez_compressed(
            dest / "draws.npz",
            **self.anchor_draws,
            **{"max_" + k: v for k, v in self.maxima.items()},
        )
        dump(
            dest / "status.json",
            dict(
                rows=len(total),
                stats=digest(dest / "summary.csv"),
                inputs=digest(dest / "accounts.parquet"),
                seed=rel.SEED,
                months=self.span,
                begin=self.year,
            ),
        )
        return pd.DataFrame(records)


def run(begin, span, rounds):
    folder = gross.DIR / "multiple"
    start = perf_counter()
    base = rel.read("focus")
    compare = Compare(begin, base, rounds, span)
    with bg.active("lagged"):
        a = bg.sources("lagged")
        for src, section in (("technical", "核心"), ("menu", "扩展")):
            b = bank.restore(src, a)
            first = max(0, b.stamp(str(begin) + "0101") - 1)
            require(np.array_equal(b.dates[first:], compare.h.day), "不同交易日历")
            for label, cutoff, raw in roots(b, first, section):
                compare.add(label, cutoff, raw)
            del b
    stats = compare.finish(folder)
    print(
        stats[
            [
                "group",
                "distinct",
                "best",
                "up95",
                "年度参数447_buffer",
                "仓位组合87_buffer",
            ]
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )
    print(begin, span, "seconds", round(perf_counter() - start, 1), flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--years", type=int, nargs="+", default=[2022, 2025])
    p.add_argument("--span", type=int, nargs="+", default=[3, 1, 6])
    p.add_argument("--rounds", type=int, default=5000)
    args = p.parse_args()
    init()
    for span in args.span:
        for begin in args.years:
            run(begin, span, args.rounds)


if __name__ == "__main__":
    main()
