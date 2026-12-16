"""按收盘首选和原卖出规则构建候选。分离当日可见提案和后来实际成交。"""

import argparse
from dataclasses import dataclass
import json
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    blend_grid as bg,
    exits,
    manual,
    gross,
    recipes,
    predict,
    prior_features as pf,
    tradepack,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

RULES = (
    # 窗口 形态档 个股 概念 排序 大盘 追价 卖点
    (10, 1, 1, 3, 2, "原双门", 300, 41),
    (20, 0, 2, 5, 1, "趋势未破", 150, 171),
    (5, 1, 1, 0, 3, "非多头", 300, 3),
    (10, 1, 2, 4, 2, "情绪50涨停80", 500, 245),
    (20, 1, 3, 6, 7, "不限", 300, 239),
    (10, 2, 0, 7, 5, "情绪和宽度", 0, 59),
    (10, 2, 1, 3, 0, "情绪50涨停80", 0, 183),
    (20, 1, 2, 5, 1, "情绪50涨停50", 150, 219),
)
MODELS = (
    # 预测确认 概念 排序 大盘 追价 卖点
    (5, 5, "同群加权", "趋势未破", 500, 41),
    (2, 6, "recent", "情绪30涨停50", 500, 207),
    (5, 0, "fast", "情绪70涨停30", 0, 239),
    (5, 5, "patient", "高低差", 150, 59),
    (3, 1, "防守组合", "不限", 300, 183),
    (1, 3, "收益组合", "原双门", 300, 245),
    (4, 0, "组合", "均线上行", 150, 171),
    (2, 7, "短线组合", "不限", 300, 3),
)
COLS = ["kind", "mode", "entry", "market", "cap", "sell"]
DAILY = ["n", "w", "equity", "dd"]
SOURCE = ("lagged", "warm", "locked")


def library(kinds, markets):
    items = []
    for kind in kinds:
        tech = kind == "lagged"
        configs = RULES if tech else MODELS
        forms = recipes.TYPES if tech else predict.FORMS
        folder = bg.entries(pf.ELIGIBLE[0], "all", kind)
        q = pd.read_csv(folder / "rules.csv")
        columns = [c for c in q.columns if c != "form"]
        index = {
            tuple(x): i
            for i, x in enumerate(q[columns].itertuples(index=False, name=None))
        }
        for mode in pf.ELIGIBLE:
            for name in forms:
                for strategy, config in enumerate(configs):
                    features, guard, gap, sale = config[:-3], *config[-3:]
                    if tech:
                        window, level, f, g, r = features
                        key = (
                            name,
                            window,
                            level,
                            recipes.QUALITY[f],
                            recipes.THEMES[g],
                            recipes.SORT[r],
                        )
                    else:
                        f, g, r = features
                        key = (name, predict.VOTES[f], predict.THEMES[g], r)
                    items.append(
                        dict(
                            kind=kind,
                            mode=mode,
                            setup=name,
                            template=strategy,
                            entry=index[key],
                            market=markets.index(guard),
                            cap=recipes.GAPS.index(gap),
                            sell=sale,
                        )
                    )
    return pd.DataFrame(items)


def states(m):
    hot = (m.score >= 50) & (m["count"] >= 50)
    rally = (m.score >= 70) & (m["count"] >= 80)
    bullish = m.bull.astype(bool)
    broad = m.advance >= 0.50
    healthy = m.above20 >= 0.50
    growing = m.m_ma20 > 0
    rich = m.advance >= 0.65
    rebound = (m.advance_prev < 0.4) & broad
    push = (m.e1 > 0) & (m.e_ma5 > 0)
    over = m.up_stop >= 2 * m.down_stop
    return pd.DataFrame(
        {
            "多头": bullish,
            "指数站上20日线": growing,
            "日内半数上涨": broad,
            "半数站上20日线": healthy,
            "情绪50涨停50": hot,
            "情绪70涨停80": rally,
            "普涨": rich,
            "宽度反弹": rebound,
            "等权回暖": push,
            "涨跌停比至少二": over,
            "涨停80": m["count"] >= 80,
            "下行风险": (m.advance < 0.35) | (m.down_stop >= 20),
            "向上放量": (m.market_vol >= 1.1) & broad,
            "低位修复": (~healthy) & broad,
            "强中回落": healthy & ~broad,
            "低温": m.score < 35,
            "股指分歧": (m.e1 > 0) != (m.m1 > 0),
            "宽度上升": m.above20 > m.above20_prev,
        }
    ).fillna(False)


@dataclass
class Set:
    a: object
    book: pd.DataFrame
    tags: manual.Account
    picks: np.ndarray
    sold: np.ndarray
    curves: np.ndarray
    opening: np.ndarray
    mark: np.ndarray
    states: pd.DataFrame
    scope: str

    @property
    def dates(self):
        return np.array(self.a.p.days[self.a.begin : self.a.stop])

    @property
    def size(self):
        return self.picks.shape

    def stamp(self, day):
        return int(np.searchsorted(self.dates, str(day)))

    def schedules(self, route):
        dates = self.dates
        rules = self.rules
        return {dates[t]: rules[i] for t, i in enumerate(route) if i >= 0}

    @property
    def rules(self):
        return [
            manual.Rule(i, int(r.market), int(r.cap), int(r.sell))
            for i, r in enumerate(self.book.itertuples())
        ]

    def recheck(self, route, start=0, stop=None, miss=False):
        stop = stop or self.size[1]
        schedule = self.schedules(route)
        h, o = gross.exact(
            self.tags,
            schedule,
            begin=self.a.begin + start,
            end=self.a.begin + stop,
            keep_misses=miss,
        )
        if len(o):
            o["expert"] = o.recipe.astype(int)
            for c in ["kind", "mode", "setup", "entry", "market", "cap", "sell"]:
                label = "policy_" + c
                o[label] = self.book.loc[o.expert, c].to_numpy()
            o["recipe"] = o.policy_entry
        path = shadow(
            np.asarray(route, np.int32),
            self.picks,
            self.sold,
            self.opening,
            self.mark,
            start,
            stop,
        )
        require(
            np.allclose(path[:, 0], h.nav, rtol=1e-10, atol=1e-10),
            "组合账户逐日净值不一致",
        )
        require(np.array_equal(path[:, 1], h.positions), "持仓时点不一致")
        require(np.array_equal(path[:, 2], h.buys), "买入时点不一致")
        require(np.array_equal(path[:, 3], h.sells), "卖出时点不一致")
        require(np.array_equal(path[:, 4], h.bids), "收盘提案不一致")
        require(len(o) == 0 or path[-1, 5] == int((o.net > 0).sum()), "胜负笔数不同")
        return h, o


def load_candidates(a, spec, early=False, scope="all"):
    ac = manual.Account(a)
    kind0 = "proxy" if early else "lagged"
    path = bg.entries("priority", scope, kind0)
    ac.attach("priority", scope, kind0, path)
    picks = np.full((len(spec), a.stop - a.begin), -1, np.int16)
    require(spec.index.equals(pd.RangeIndex(len(spec))), "组合索引不连续")
    for (kind, mode), part in spec.groupby(["kind", "mode"]):
        require(not early or kind == "lagged", "早期没有相同的模型")
        source = bg.entries(mode, scope, kind0 if early else kind)
        meta = json.loads((source / "status.json").read_bytes())
        require(
            meta["pool"] == scope
            and digest(source / "tags.npz") == meta["tags"]
            and digest(source / "selected.npy") == meta["sha256"],
            "策略来源变化",
        )
        sel = np.load(source / "selected.npy", mmap_mode="r")
        idx = part.index.to_numpy()
        rows = sel[part.entry.to_numpy()].copy()
        rows[~ac.gates[part.market.to_numpy()]] = -1
        picks[idx] = rows
        with np.load(source / "tags.npz") as zz:
            rr, days = np.where(rows >= 0)
            col = rows[rr, days]
            keys = (days + a.begin, col)
            for attr in ["theme", "quality", "wave"]:
                require(
                    np.array_equal(zz[attr][keys], getattr(ac, attr)[keys]),
                    "切换时归属或同群不一致",
                )
            require(
                (ac.theme[keys] >= 0).all()
                and (ac.wave[keys] >= 0).all()
                and ((ac.quality[keys] & 3) != 0).all(),
                "提案缺少同群验证",
            )
            require(not getattr(a.risk, scope)[keys].any(), "排除股票进入提案")
    ac.series = picks
    return ac, picks


def create(a, spec, early=False, scope="all"):
    ac, picks = load_candidates(a, spec, early, scope)
    b = exits.arrays(a)
    ev, level, ids, _ = tradepack.pack(a, b.quotes, picks, ac.theme, ac.wave, scope)
    grid = exits.grid()
    subset = np.unique(spec.sell)
    args = grid.iloc[subset].reset_index(drop=True)
    curves, sale, unique = exits.trade_book(a, b, ev, args, side=1.0)
    out = np.full(picks.shape, -1, np.int16)
    values = np.zeros((*picks.shape, 4), np.float64)
    for i, config in enumerate(spec.itertuples()):
        daily = ids[np.arange(picks.shape[1]), picks[i]]
        valid = (daily >= 0) & (level[daily] <= config.cap)
        key = unique[daily[valid], np.searchsorted(subset, config.sell)]
        out[i, valid] = sale[key] - a.begin
        values[i, valid] = curves[key]
    ii, jj = np.where(out >= 0)
    require((out[ii, jj] >= jj + 2).all(), "T+1 或开仓时点不符")
    sl = slice(a.begin, a.stop)
    return Set(
        a,
        spec,
        ac,
        picks,
        out,
        values,
        b.settled.opening[sl],
        b.settled.mark[sl],
        states(a.market),
        scope,
    )


@njit(cache=True)
def shadow(route, picks, sold, opening, mark, start, stop):
    trace = np.zeros((stop - start, 6), np.float64)
    cash = 1.0
    units = 0.0
    spent = 0.0
    exit_day = -1
    j = -1
    previous = -1
    wins = 0
    for t in range(start, stop):
        i = t - start
        if previous >= 0 and sold[previous, t - 1] >= 0:
            j = picks[previous, t - 1]
            exit_day = sold[previous, t - 1]
            spent = cash
            units = spent / opening[t, j]
            cash = 0.0
            trace[i, 2] = 1.0
        if exit_day == t:
            cash = units * opening[t, j]
            wins += int(cash > spent * (1.0 + 1.0e-12))
            trace[i, 3] = 1.0
            j = -1
        previous = -1
        if j >= 0:
            trace[i, 0] = units * mark[t, j]
            trace[i, 1] = 1.0
        else:
            trace[i, 0] = cash
            active = route[t]
            if active >= 0 and cash > 0 and picks[active, t] >= 0:
                previous = active
                trace[i, 4] = 1.0
        trace[i, 5] = wins
    return trace


@njit(cache=True, parallel=True)
def exposures(routes, picks, sold, opening, mark, start, stop):
    n = len(routes)
    wealth = np.empty((n, stop - start), np.float64)
    count = np.zeros((n, stop - start), np.int16)
    wins = np.zeros_like(count)
    for i in prange(n):
        sh = shadow(routes[i], picks, sold, opening, mark, start, stop)
        no = 0
        for t in range(stop - start):
            no += int(sh[t, 3])
            wealth[i, t] = sh[t, 0]
            count[i, t] = no
            wins[i, t] = int(sh[t, 5])
    return wealth, count, wins


@njit(cache=True, parallel=True)
def observe(wealth, count, wins, first, last):
    stats = np.empty((len(wealth), 4))
    for i in prange(len(wealth)):
        before = wealth[i, first - 1] if first else 1.0
        high = before
        draw = 0.0
        for t in range(first, last):
            high = max(high, wealth[i, t])
            if high > 0:
                draw = max(draw, 1.0 - wealth[i, t] / high)
        n = count[i, last - 1] - (count[i, first - 1] if first else 0)
        w = wins[i, last - 1] - (wins[i, first - 1] if first else 0)
        stats[i, 0] = n
        stats[i, 1] = w
        stats[i, 2] = wealth[i, last - 1] / before if before > 0 else 0.0
        stats[i, 3] = draw
    return stats


def evaluate(b, routes, start=0, stop=None):
    stop = stop or b.size[1]
    return exposures(
        np.asarray(routes, np.int32), b.picks, b.sold, b.opening, b.mark, start, stop
    )


def summarize(bundle, first=0, last=None):
    last = last or bundle[0].shape[1]
    frame = pd.DataFrame(observe(*bundle, first, last), columns=DAILY)
    frame[["n", "w"]] = frame[["n", "w"]].astype(int)
    frame["win"] = frame.w / frame.n.replace(0, np.nan)
    return utility.annotate(frame)


def store_set(b, label, check=45):
    path = gross.DIR / "switch" / label
    table(path / "experts.csv", b.book)
    table(path / "states.csv", b.states.assign(day=b.dates))
    raw = path / "outcomes.npz"
    np.savez_compressed(
        raw, picks=b.picks, sold=b.sold, curves=b.curves, opening=b.opening, mark=b.mark
    )
    routes = np.broadcast_to(np.arange(b.size[0], dtype=np.int32)[:, None], b.size)
    form = evaluate(b, routes)
    stats = summarize(form)
    table(path / "singles.csv", pd.concat([b.book, stats], axis=1))
    ids = np.unique(
        np.r_[
            np.random.default_rng(9436).integers(0, len(routes), check),
            stats.combined.idxmax(),
        ]
    )
    if check >= len(routes):
        ids = np.arange(len(routes))
    for i in ids:
        h, o = b.recheck(routes[i])
        s = gross.measure(h, o)
        require(
            all(abs(stats.at[i, k] - s[k]) < 1.0e-8 for k in DAILY),
            "独立交易统计不一致",
        )
    info = dict(
        experts=len(b.book),
        days=b.size[1],
        checks=len(ids),
        scope=b.scope,
        first=b.dates[0],
        last=b.dates[-1],
        inputs=digest(path / "experts.csv"),
        prices=digest(raw),
    )
    dump(path / "status.json", info)
    print(info, flush=True)
    print(stats.nlargest(4, "combined").round(4).to_string(), flush=True)


def restore(label, a=None):
    path = gross.DIR / "switch" / label
    info = json.loads((path / "status.json").read_bytes())
    raw = path / "outcomes.npz"
    require(
        digest(path / "experts.csv") == info["inputs"]
        and digest(raw) == info["prices"],
        "组合数据指纹变化",
    )
    spec = pd.read_csv(path / "experts.csv")
    early = info["first"] < "20220101"
    if a is None:
        a = bg.sources("proxy" if early else "lagged")
    ac, picks = load_candidates(a, spec, early, info["scope"])
    with np.load(raw) as d:
        require(np.array_equal(picks, d["picks"]), "入口变化")
        return Set(
            a,
            spec,
            ac,
            picks,
            d["sold"],
            d["curves"],
            d["opening"],
            d["mark"],
            states(a.market),
            info["scope"],
        )


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--kinds", nargs="+", default=list(SOURCE))
    c.add_argument("--label", default="menu")
    c.add_argument("--early", action="store_true")
    c.add_argument("--check", type=int, default=45)
    opt = c.parse_args()
    start = perf_counter()
    init()
    phase = "proxy" if opt.early else "lagged"
    a = bg.sources(phase)
    with bg.active(phase):
        spec = library(opt.kinds, recipes.markets(a.market)[0])
        b = create(a, spec, early=opt.early)
        print("inputs", len(spec), round(perf_counter() - start, 2), flush=True)
        store_set(b, opt.label, opt.check)
