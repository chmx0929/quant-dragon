"""先选归属再排股票，验证强同群例外是否得到其他业务证据的支持。"""

import argparse
from types import SimpleNamespace
from time import perf_counter

import numpy as np
import pandas as pd
from . import (
    alignment as al,
    bank,
    basket,
    blend_grid as bg,
    cohorts,
    counter,
    gross,
    truncate,
)
from .common import init, table, dump, digest
from ..settings import require

NAMES = (
    "年度三买点",
    "固定双仓",
    "八笔三买点",
    "八笔双仓",
    "均线收复",
    "超跌修复",
    "动量加速",
)
INDICES = (0, 2, 3)
TEST_STARTS = (2022, 2025, 2026)


def earlier():
    history = pd.read_parquet(gross.DIR / "seam/shadow.parquet")
    used = history[
        history.seed.eq("2017") & history.entry.ne("") & history.entry.lt("20220101")
    ]
    require(used.exit.ne("").all(), "仍有未了结的早期仓位")
    return {
        i: used[used.rule.eq(cohorts.INDEX[i])].sort_values("exit") for i in INDICES
    }


def usable(b, hist, window=8, lag=1):
    require(window > 0 and lag >= 1, "开关至少滞后一日")
    n = b.size[1]
    accept = np.ones((4, n), bool)
    for k in INDICES:
        archive = hist[k]
        warm = archive.loc[archive.exit < b.dates[0]]
        require(len(warm) >= window, "预热历史不足")
        before = warm.net.gt(0).to_numpy(np.int16)
        current = archive.loc[archive.exit >= b.dates[0]]
        # 若历史持仓至截断日仍未卖出，则整段不产生新交易。其最终胜负不参与。
        carry = current[current.exit <= b.dates[-1]]
        require(len(current) <= 1, "单买点重复跨年持仓")
        stage = (
            n
            if len(current) and not len(carry)
            else (b.stamp(carry.exit.iat[0]) if len(carry) else 0)
        )
        events = np.zeros(n, np.int16)
        wins = np.zeros(n, np.int16)
        if len(carry):
            events[stage] = 1
            wins[stage] = int(carry.net.iat[0] > 0)
        if stage < n:
            trace = bank.shadow(
                np.full(n, k, np.int16), b.picks, b.sold, b.opening, b.mark, stage, n
            )
            events[stage:] += trace[:, 3].astype(np.int16)
            wins[stage:] += np.diff(trace[:, 5], prepend=0).astype(np.int16)
        require((events <= 1).all() and (wins <= events).all(), "日内重复交易")
        # 完整持仓盈利只记到实际卖出日，绝不记到计划日或买入日。
        series = np.r_[before, wins[events == 1]]
        count = len(before) + np.cumsum(events)
        cum = np.r_[0, np.cumsum(series)]
        gate = (cum[count] - cum[count - window]) * 2 > window
        accept[k, :lag] = before[-window:].sum() * 2 > window
        if lag < n:
            accept[k, lag:] = gate[:-lag]
    return accept


def bundle(design, live):
    frame, seq, members = design
    use = np.asarray([0, 2, 0, 2, 3, 4, 5])
    z = frame.iloc[use].reset_index(drop=True).copy()
    z["key"] = np.arange(len(z))
    series = seq[use].copy()
    for key in (2, 3):
        for pos in INDICES:
            series[key][(series[key] == pos) & ~live[pos, :, None]] = -1
    return z, series, members[use].copy()


def choose_links(z, order, keep, preference, n, group_first=True):
    mask = np.asarray(keep, bool)
    require(len(mask) == len(z), "归属范围错位")
    ids = order[mask[order]]
    if preference is not None:
        weights = np.asarray(preference, dtype=float)
        require(len(weights) == len(z) and np.isfinite(weights).all(), "概念优先级错误")
        # 后续按首次出现保留一项。稳定排序让原始证据优先级在同分时生效。
        ids = ids[np.argsort(-weights[ids], kind="stable")]
        if group_first:
            ids = ids[np.argsort(-z.clear.to_numpy()[ids], kind="stable")]
    home = z.row.to_numpy()[ids]
    hits = ~pd.Series(home).duplicated().to_numpy()
    out = np.full(n, -1, np.int32)
    out[home[hits]] = ids[hits]
    return out


def core(z, e):
    self_ok = z.ranked.eq(1)
    all_rows = z.k.ge(0)
    own = z.proof.gt(0)

    def count(mask):
        return np.bincount(
            e.link, weights=np.asarray(mask, dtype=float), minlength=len(z)
        )

    direct = z.sources.ge(1)
    other = z.supports.ge(1)
    near = e.rho.ge(0.35)
    same = (count(near) >= 3) & (z.rho2 >= 0.45)
    links = count(near & e.proof.gt(0))
    yield "原顺序", all_rows, None
    yield "优先高相关主营同伴", all_rows, (self_ok | direct)
    yield "强制高相关主营同伴", self_ok | direct, None
    yield "强制二位高相关主营同伴", self_ok | z.sources.ge(2), None
    yield "一般同伴有主营即可", self_ok | other, None
    yield (
        "支持优先再按同伴数量",
        all_rows,
        10 * self_ok.astype(int) + np.minimum(z.sources, 4),
    )
    yield "本人或同伴有较小分项", self_ok | own | (links >= 1), None
    yield "两份分项或本人分项", own | (links >= 2), None
    yield "仅财报且换到可行概念", self_ok, None
    yield "须本人主营分项", z.proof.mod(4).eq(3), None
    yield "仅强同群且同伴有主营", z.clear.eq(1) & direct, None
    yield "更强同群例外", self_ok | direct | same, None
    for level in (0.0, 0.1, 0.2, 0.3, 0.4, 0.5):
        hit = z.partial.ge(level)
        yield f"剔行业后至少{level:g}", self_ok | hit, None
        yield f"主营同伴或剔行业后至少{level:g}", self_ok | direct | hit, None
    yield "优先剔行业后联动", all_rows, z.partial.fillna(-2)
    yield "仅价格排名首位", all_rows, z.own60
    yield "仅取同伴次强优先", all_rows, z.rho2
    yield "优先长期与短期共同联动", all_rows, np.minimum(z.own20, z.own60)
    yield "至少一位有正向相关", z.rho1.gt(0), None
    yield "两位同时符合基本相关", z.rho2.ge(0.15), None


def reassign(q, z, link):
    rows = z.iloc[link.clip(min=0)]
    active = link >= 0
    r = q[list(cohorts.MASK)].to_numpy(bool, copy=True)
    r &= active[:, None]
    r[:, 2] &= rows.supports.to_numpy() > 0
    r[:, 3] &= rows.ranked.to_numpy() == 1
    labels = np.where(active, rows.k.to_numpy(), -1).astype(np.int16)
    quality = (
        rows.ranked.to_numpy()
        + 2 * rows.clear.to_numpy()
        + 4 * q.strong.to_numpy()
        + 8 * q.weak.to_numpy()
    )
    return SimpleNamespace(
        eligible=r,
        labels=labels,
        companion=rows.same_ret.to_numpy(np.float32),
        up=rows.same_up.to_numpy(np.float32),
        quality=quality.astype(np.uint8),
    )


def check_base(out):
    ref = pd.read_csv(
        gross.DIR / "seam/summary.csv",
        dtype={"seed": str},
        float_precision="round_trip",
    )
    ref = ref[
        ((ref.seed == "2017") & (ref.gate == "胜率8"))
        | ((ref.seed == "2022") & (ref.gate == "原规则"))
    ]
    ref = ref[ref.delay.eq(1)].copy()
    ref["algo"] = [
        NAMES[(2 if r.gate == "胜率8" else 0) + int(r.strategy == "双仓")]
        for r in ref.itertuples()
    ]
    merged = out[out.id.eq(0)].merge(
        ref, on=["algo", "begin"], suffixes=("", "_manual")
    )
    require(
        len(merged) == 12
        and all(
            np.allclose(merged[k], merged[k + "_manual"], atol=1e-10, rtol=1e-10)
            for k in bank.DAILY
        ),
        "逐日模拟和归属测试的基线有差异",
    )


def run(a, q, z, items, folder, adjust=None):
    start = perf_counter()
    order = al.order(z)
    _, panel = counter.context(a, q)
    lab = counter.Laboratory(a, q)
    hist = earlier()
    compare = []
    details = []
    checks = []
    proposals = []
    signals = []
    groups = []
    masklog = []
    for idx, (label, valid, prefer) in enumerate(items):
        assign = choose_links(z, order, valid, prefer, len(q))
        chosen = reassign(q, z, assign)
        if adjust is not None:
            adjust(chosen)
        if idx == 0:
            require(np.array_equal(chosen.labels, q.k), "原概念未复现")
        flags = lab.base.tags.quality
        flags[q.t, q.j] = chosen.quality
        picks, theme = counter.choose(panel, chosen)
        b = lab.make(picks, theme)
        if idx == 0:
            require(
                np.array_equal(b.picks, lab.ref) and np.array_equal(b.sold, lab.sold),
                "基线提案或持有期没有复现",
            )
        opportunities = usable(b, hist)
        design = bundle(lab.design, opportunities)
        if idx < 5 or idx % 4 == 0:
            for date in ("20220106", "20220107", "20230321", "20241231", "20260901"):
                n = b.stamp(date) + 1
                partial = truncate.truncate(b, n)
                allowed = usable(partial, hist)
                require(
                    np.array_equal(allowed, opportunities[:, :n]),
                    "截断未来导致开关变化",
                )
                checks.append(dict(id=idx, until=b.dates[n - 1], n=n))
        diff = assign != (groups[0] if idx else assign)
        changes = picks != (proposals[0] if idx else picks)
        details.append(
            dict(
                id=idx,
                label=label,
                valid=int((assign >= 0).sum()),
                reassigned=int(((assign >= 0) & diff).sum()),
                excluded=int(((assign < 0) & diff).sum()),
                modified=int(changes.sum()),
                blocked=int((~opportunities & (picks >= 0)).sum()),
            )
        )
        groups.append(assign)
        proposals.append(picks)
        signals.append(theme)
        masklog.append(opportunities)
        tx = []
        daily = []
        for y in TEST_STARTS:
            begin = max(0, b.stamp(str(y) + "0101") - 1)
            values = basket.run_all(b, design, theme, begin)
            measure = bank.summarize(values)
            compare.append(measure.assign(algo=NAMES, label=label, begin=y, id=idx))
            for k, name in enumerate(NAMES):
                tickets = basket.verify(b, design, theme, k, begin, b.size[1])
                if len(tickets):
                    tx.append(tickets.assign(id=idx, begin=y, algo=name))
                daily.append(
                    pd.DataFrame(
                        dict(
                            day=b.dates[begin:],
                            nav=values[0][k],
                            n=values[1][k],
                            w=values[2][k],
                            algo=name,
                            begin=y,
                            id=idx,
                        )
                    )
                )
        if tx:
            table(
                folder / f"history/{idx}_orders.parquet",
                pd.concat(tx, ignore_index=True),
            )
        table(
            folder / f"history/{idx}_daily.parquet", pd.concat(daily, ignore_index=True)
        )
        if idx % 5 == 0:
            print(idx, details[-1], round(perf_counter() - start, 1), flush=True)
    data = pd.concat(compare, ignore_index=True)
    check_base(data)
    table(folder / "comparison.csv", data)
    table(folder / "coverage.csv", pd.DataFrame(details))
    table(folder / "prefix.csv", pd.DataFrame(checks))
    np.savez_compressed(
        folder / "assignments.npz",
        themes=np.stack(signals),
        picks=np.stack(proposals),
        active=np.stack(masklog),
        match=np.stack(groups),
    )
    dump(
        folder / "audit.json",
        dict(
            tests=len(data),
            labels=len(details),
            files={
                p.name: digest(p)
                for p in folder.iterdir()
                if p.name != "audit.json" and p.is_file()
            },
        ),
    )
    print(
        "checked", len(data), len(checks), round(perf_counter() - start, 1), flush=True
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--family",
        choices=("core", "flows", "external", "answers", "all"),
        default="core",
    )
    opt = parser.parse_args()
    init()
    with bg.active("lagged"):
        a = cohorts.augment(bg.sources("lagged"))
        q = cohorts.read(a)
        z, e = al.read(q)
        if opt.family == "core":
            experiments = core(z, e)
        else:
            from . import anchor

            experiments = anchor.trials(a, z, e, opt.family)
        run(a, q, z, experiments, al.folder() / opt.family)


if __name__ == "__main__":
    main()
