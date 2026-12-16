"""固定相同买卖点，对照行业、同群和可信度。归属变换只能读取当天或以前数据。"""

from types import SimpleNamespace
from dataclasses import replace
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from numba import njit
from . import basket, bank, blend_grid as bg, cohorts as c, exits, gross, recipes
from .common import init, dump, table, digest
from ..settings import require

STRATEGIES = (
    "年度三买点",
    "年度四买点",
    "双仓",
    "均线收复",
    "超跌修复",
    "动量加速",
    "下影承接",
)
CONFIGS = (
    ("14_259_567", 1, 1, 0),
    ("14_30_259_567", 1, 1, 0),
    ("14_567", 0, 2, 2),
    ("14", 0, 1, 0),
    ("259", 0, 1, 0),
    ("567", 0, 1, 0),
    ("30", 0, 1, 0),
)
CASES = ("原方案", "固定合格范围", "行业对照", "同群加强", "财报核验", "资金流", "诊断")


def effects(q, market_id):
    member = q.k.ge(0)
    sector = q.sector.ge(0)
    good = q.ranked.eq(1)
    backed = q.agree.eq(1)
    clear = q.clear.eq(1)
    fit = q.viafit.eq(1)
    status = q.strong.eq(1)
    base = q[[*c.MASK]].to_numpy(bool)
    count = 0

    def add(label, category, keep, theme="k", others="same", mandatory=True):
        nonlocal count
        eligible = base & np.asarray(keep)[:, None]
        if mandatory:
            eligible[:, 2] &= backed.to_numpy()
            eligible[:, 3] &= good.to_numpy()
        k = q[theme] if theme != "market" else np.full(len(q), market_id)
        require((np.asarray(k)[eligible.any(axis=1)] >= 0).all(), "比较组缺少归属")
        source = SimpleNamespace(
            id=count,
            case=label,
            family=CASES[category],
            theme=theme,
            others=others,
            mandatory=mandatory,
            eligible=eligible,
            labels=np.asarray(k, dtype=np.int16),
            companion=q[others + "_ret"].to_numpy(np.float32),
            up=q[others + "_up"].to_numpy(np.float32),
        )
        count += 1
        return source

    yield add("原同群优先", 0, member)
    # 同一资格集合，仅更改指数、同伴，或者两者都变。
    joined = member & sector
    common = joined & q.sector_peers.gt(0)
    yield add("同时有行业和概念", 1, joined)
    yield add("只换为行业指数", 1, joined, "sector")
    yield add("只换为主板等权", 1, member, "market")
    yield add("只换为整个联动群", 1, member, others="group")
    yield add("只换为全行业同伴", 1, joined, others="industry")
    yield add("同范围行业和全行业同伴", 1, joined, "sector", "industry")
    yield add("两个口径都有同群", 1, common)
    yield add("交集内用同行同群", 1, common, "k", "sector")
    yield add("交集内用行业指数", 1, common, "sector", "same")
    yield add("交集内用行业和同行同群", 1, common, "sector", "sector")
    # 行业方案缺少完全等价的财报规则，不用事后概念成分模拟历史业务标签。
    yield add("概念统一门槛", 2, member, mandatory=False)
    yield add("主板等权和整个联动群", 2, q.ng.gt(0), "market", "group", False)
    yield add("行业和整个联动群", 2, sector & q.ng.gt(0), "sector", "group", False)
    yield add(
        "同行业的同群", 2, sector & q.sector_peers.gt(0), "sector", "sector", False
    )
    yield add("全行业同伴", 2, sector & q.industry_n.gt(0), "sector", "industry", False)
    yield add(
        "行业先过原强度门",
        2,
        sector & q.sector_gate & q.industry_n.gt(0),
        "sector",
        "industry",
        False,
    )
    yield add(
        "行业和原多头限制",
        2,
        sector & q.deployed & q.industry_n.gt(0),
        "sector",
        "industry",
        False,
    )
    yield add("保留原行业强度门叠加概念", 1, member & q.sector_gate)
    yield add("保留原多头限制叠加概念", 1, member & q.deployed)
    for number in (2, 3, 4, 5, 8):
        yield add(f"至少{number}个同伴", 3, member & q.same.ge(number))
    for col, title in (("rho1", "首位"), ("rho2", "次位")):
        for value in (0.0, 0.15, 0.25, 0.35, 0.45, 0.55):
            yield add(f"{title}相关至少{value:g}", 3, member & q[col].ge(value))
    for age in (15, 30, 45, 60, 90):
        yield add(f"确认后最多{age}日", 3, member & q.age.le(age))
    yield add("只用强联动", 3, member & clear)
    yield add("整群走强", 3, member & status)
    yield add("补充分项必须有指数联动", 3, member & (clear | fit))
    yield add("覆盖主营必须紧跟指数", 3, member & (good | fit))
    yield add("同伴确认或有业务", 3, member & (good | backed))
    yield add("连两日归属", 3, member & q.repeat1)
    for days, value in ((5, 2), (5, 3), (5, 4), (10, 3), (10, 5), (10, 8)):
        yield add(
            f"前{days}日已有{value}次", 3, member & q["repeat" + str(days)].ge(value)
        )
    yield add("业务加至少一位正相关或强联动", 3, member & (clear | q.rho1.gt(0)))
    yield add("只用主营或规模", 4, member & good)
    yield add("只用主营分项", 4, member & q.proof.mod(4).eq(3))
    yield add("主营或规模和强联动", 4, member & good & clear)
    yield add("同伴有主营或规模", 4, member & backed)
    yield add("同伴均有两项财报佐证", 4, member & q.supports.ge(2))
    yield add("强同群两位业务同伴", 4, member & q.sources.ge(2))
    yield add("强联动覆盖且无直接分项", 6, member & ~good)
    yield add("只有分项支持而联动一般", 6, member & good & ~clear)
    yield add("仅价格归属无需补充分项", 6, member & ~good, mandatory=False)
    net = q.peers_net3.gt(0)
    large = q.peers_big3.gt(0)
    for name, cond in (
        ("同伴净额正", net),
        ("同伴大单正", large),
        ("同伴两项资金均正", net & large),
        ("个股和同伴大单均正", large & q.own_big3.gt(0)),
        ("个股和同伴净额均正", net & q.own_net3.gt(0)),
        ("净额回流分歧", net & q.own_net3.le(0)),
        ("大单回流分歧", large & q.own_big3.le(0)),
    ):
        yield add(name, 5, member & cond)
    for x in (0, 0.1, 0.2, 0.3):
        corr = q.rho_net40.gt(x) & q.rho_big40.gt(x)
        yield add(f"两项资金相关大于{x:g}", 5, member & corr)
        yield add(f"仅未核实者要求资金相关{x:g}", 5, member & (good | corr))
        yield add(f"仅弱联动者要求资金相关{x:g}", 5, member & (clear | corr))
        yield add(f"大单相关大于{x:g}", 5, member & q.rho_big40.gt(x))


def fixed(q):
    def f(c, lo, hi):
        return q[c].fillna(0).clip(lo, hi).to_numpy(np.float64)

    lead = f("r1", -10, 10)
    location = f("location", 0, 1)
    strength = f("strong", 0, 1) - f("weak", 0, 1)
    relative = f("r5", -15, 15)
    return np.column_stack(
        [lead, relative, strength, location, f("low20", 0, 25), f("lower", 0, 4)]
    )


def context(a, q):
    inputs = c.read(a) if q is None else q
    matrix = np.stack(
        [a.concept[name] for name in ("r1", "r5", "r20", "ma20")], axis=-1
    )
    series = (
        inputs.t.to_numpy(np.int32),
        inputs.j.to_numpy(np.int16),
        fixed(inputs),
        matrix,
        a.begin,
        a.stop,
    )
    return inputs, series


@njit(cache=True)
def best(
    t,
    j,
    scale,
    bar,
    first,
    stop,
    allowed,
    labels,
    companions,
    up,
    stock_donor,
    theme_donor,
):
    chosen = np.full((4, stop - first), -1, np.int32)
    rank = np.full((4, stop - first), -np.inf, np.float64)
    concept = np.full((4, stop - first), -1, np.int16)
    for row in range(len(j)):
        dt = t[row]
        x = dt - first
        peer = stock_donor[row]
        k = labels[theme_donor[row]]
        if k < 0:
            continue
        lead, relative, strength, position, low, lower = scale[row]
        other = min(6.0, max(-6.0, np.float64(companions[peer])))
        one, five, twenty, ma = bar[dt, k]
        q5 = min(12.0, max(-12.0, np.float64(five))) if np.isfinite(five) else 0.0
        q20 = min(30.0, max(-30.0, np.float64(twenty))) if np.isfinite(twenty) else 0.0
        for r in range(4):
            if not allowed[row, r]:
                continue
            if r <= 1:
                if not (companions[peer] > 0 and up[peer] >= 0.50):
                    continue
                value = q5 + 0.20 * q20 - 0.7 * lead + 0.2 * relative + 3 * strength
            elif r == 2:
                if not (five >= 3 and ma > 0):
                    continue
                value = lead + 0.25 * relative + 2 * position + strength + 0.7 * other
            else:
                if not (one < 0 and twenty > 0):
                    continue
                value = -low + 3 * position + lower + other
            score = np.float32(value)
            if score > rank[r, x]:
                chosen[r, x] = j[row]
                rank[r, x] = score
                concept[r, x] = k
    return chosen, concept


def choose(series, s):
    donor = np.arange(len(s.labels), dtype=np.int32)
    return best(*series, s.eligible, s.labels, s.companion, s.up, donor, donor)


def compose(b, configs=CONFIGS):
    raw, order, members = basket.layout(b)
    wanted = [
        basket.target(
            raw, priority=priority, annual=ann, seats=slots, kind=kind, themes=False
        )
        for priority, ann, slots, kind in configs
    ]
    design = raw.iloc[wanted].reset_index(drop=True).copy()
    keys = design.key.to_numpy()
    design["key"] = np.arange(len(keys))
    replace_id = np.full(b.size[0] + 1, -1, np.int16)
    replace_id[list(c.INDEX)] = np.arange(4)
    return design, replace_id[order[keys]], replace_id[members[keys]]


class Laboratory:
    def __init__(self, a, series):
        self.a = a
        base = bank.restore("technical", a)
        self.design = compose(base)
        self.ref = base.picks[list(c.INDEX)].copy()
        self.sold = base.sold[list(c.INDEX)].copy()
        spec = base.book.iloc[list(c.INDEX)].copy().reset_index(drop=True)
        self.base = replace(base, book=spec)
        ac = base.tags
        ac.names = a.names
        ac.index = a.levels
        ac.mode = "control"
        ac.theme = np.full_like(a.p.valid, -1, dtype=np.int16)
        ac.wave = ac.theme.copy()
        ac.quality = np.zeros_like(ac.theme, dtype=np.uint8)
        ac.wave[series.t, series.j] = series.wave
        ac.quality[series.t, series.j] = (
            series.ranked + 2 * series.clear + 4 * series.strong + 8 * series.weak
        ).to_numpy(np.uint8)
        self.panel = exits.arrays(a)
        self.rules = exits.spec_array(exits.grid().iloc[spec.sell])
        self.caps = np.asarray(recipes.GAPS)[spec.cap.to_numpy()]
        self.begin = a.begin

    def dates(self, picks, labels):
        offset = self.a.begin
        rt, ix = np.nonzero(picks >= 0)
        j = picks[rt, ix]
        t = (offset + ix).astype(np.int32)
        k = labels[rt, ix]
        require(
            (k >= 0).all() and not self.a.risk.all[t, j].any(), "无归属或未通过风险过滤"
        )
        approved = self.panel.quotes.gap[t + 1, j] < self.caps[rt % 4]
        rt, ix, t, k, j = [arr[approved] for arr in (rt, ix, t, k, j)]
        results = np.full(picks.shape, -1, np.int16)
        if len(rt):
            w = self.base.tags.wave[t, j]
            events = np.column_stack([t, j, k, w]).astype(np.int32, copy=False)
            dates = exits.dates(events, self.rules, self.panel.state)
            results[rt, ix] = dates[np.arange(len(rt)), rt % 4] - offset
            require((results[rt, ix] >= ix + 2).all(), "开仓当日卖出")
        return results

    def make(self, picks, labels, sold=None):
        ac = self.base.tags
        days = np.where(picks >= 0)
        t = days[1] + self.begin
        j = picks[days]
        ac.theme[t, j] = labels[days]
        require(
            np.array_equal(ac.theme[t, j], labels[days]),
            "同一股票当晚被指派两个不同的概念",
        )
        ac.series = picks
        sales = self.dates(picks, labels) if sold is None else sold
        return replace(self.base, picks=picks, sold=sales)

    def run(self, case, choices, years, save):
        picks, theme = choices
        b = self.make(picks, theme)
        if case.id == 0:
            require(
                np.array_equal(self.ref, picks),
                f"入场复算不符 {np.sum(self.ref != picks)}",
            )
            require(np.array_equal(self.sold, b.sold), "退出复算不符")
        rows = []
        tickets = []
        for year in years:
            start = max(0, b.stamp(str(year) + "0101") - 1)
            block = basket.run_all(b, self.design, theme, start=start)
            summary = bank.summarize(block)
            for k, name in enumerate(STRATEGIES):
                logs = basket.verify(b, self.design, theme, k, start, b.size[1])
                if len(logs):
                    logs = logs.assign(case=case.case, begin=year, algo=name)
                    tickets.append(logs)
                if save:
                    rows.append(
                        pd.DataFrame(
                            dict(
                                day=b.dates[start:],
                                case=case.case,
                                begin=year,
                                algo=name,
                                nav=block[0][k],
                                n=block[1][k],
                                w=block[2][k],
                            )
                        )
                    )
            yield summary.assign(
                case=case.case,
                family=case.family,
                id=case.id,
                algo=STRATEGIES,
                begin=year,
            )
        if save:
            table(
                c.root() / f"history/{case.id}_daily.parquet",
                pd.concat(rows, ignore_index=True),
            )
        if tickets:
            table(
                c.root() / f"history/{case.id}_orders.parquet",
                pd.concat(tickets, ignore_index=True),
            )


def analyze(a, limit=0):
    t0 = perf_counter()
    data, series = context(a, None)
    lab = Laboratory(a, data)
    records = []
    specs = []
    proposals = []
    steps = 0
    for case in effects(data, len(a.names) - 1):
        j, k = choose(series, case)
        specs.append(
            dict(
                id=case.id,
                case=case.case,
                family=case.family,
                indicator=case.theme,
                companions=case.others,
                extra_business=case.mandatory,
                possible=int(case.eligible.any(axis=1).sum()),
                **{
                    "signals_" + str(rule): int((j[i] >= 0).sum())
                    for i, rule in enumerate(c.INDEX)
                },
            )
        )
        records.extend(lab.run(case, (j, k), (2022, 2023, 2024, 2025, 2026), True))
        proposals.append(np.stack([j, k]))
        steps += 1
        if steps % 10 == 0 or steps == 1:
            print(steps, case.case, round(perf_counter() - t0, 2), flush=True)
        if limit and steps >= limit:
            break
    path = c.root()
    result = pd.concat(records, ignore_index=True)
    baseline = pd.read_csv(
        gross.DIR / "duo/comparison.csv", float_precision="round_trip"
    )
    prior = result[(result.id == 0) & result.algo.isin(STRATEGIES[:3])].merge(
        baseline, on=["begin", "algo"], suffixes=("", "_old")
    )
    require(
        len(prior) == 15
        and all(
            np.allclose(prior[key], prior[key + "_old"], rtol=1.0e-10, atol=1.0e-10)
            for key in gross.METRICS
        ),
        "策略未对齐",
    )
    prefix = "smoke_" if limit else ""
    table(path / (prefix + "results.csv"), result)
    table(path / (prefix + "cases.csv"), pd.DataFrame(specs))
    np.save(path / (prefix + "offers.npy"), np.stack(proposals))
    dump(
        path / (prefix + "audit.json"),
        dict(
            rows=len(result),
            controls=len(specs),
            input=digest(path / "options.parquet"),
            ref=digest(path / (prefix + "results.csv")),
            picks=digest(path / (prefix + "offers.npy")),
        ),
    )
    print("checked", len(result), "seconds", round(perf_counter() - t0, 2), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    init()
    with bg.active("lagged"):
        analyze(c.augment(bg.sources("lagged")), args.limit)


if __name__ == "__main__":
    main()
