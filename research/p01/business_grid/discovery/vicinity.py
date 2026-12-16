"""对四类技术买点的个股、同群或概念、大盘、开盘限制和卖点做联合扰动。"""

from contextlib import nullcontext
from itertools import product
from time import perf_counter
from unittest.mock import patch
import argparse
import json

import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    blend_grid as bg,
    exits,
    flow,
    gross,
    lagged,
    links,
    manual,
    panel,
    recipes,
    tradepack,
    utility,
)
from .common import init, dump, table, digest
from ..settings import require

AT = (14, 30, 259, 567)
PRIMARY = {14: "priority", 30: "priority", 259: "agree", 567: "backed"}
UNITS = {14: "均线收复", 30: "下影承接", 259: "超跌修复", 567: "动量加速"}
SCORE = {14: 0, 30: 0, 259: 2, 567: 1}
MID = 364
COLS = tuple(bank.DAILY) + tuple(utility.CHOICES)
FLOW_GATES = (
    "资金无门槛",
    "同伴净额正",
    "同伴大单正",
    "两项同向",
    "资金同类",
    "大单同类",
    "业务或资金同类",
    "资金确认补充",
    "反向分歧",
    "同向抬升",
)
EXTRAS = (
    "优先",
    "明确信号",
    "同伴佐证",
    "业务必要",
    "仅同群补充",
    "业务和同群",
    "双同伴业务",
    "同伴更多",
    "强同群伴随资金",
    "业务和同群伴随资金",
)


def levels(k):
    if k in (14, 30):
        gate = (
            dict(
                前次均线偏离=(-0.25, 0, 0.25),
                本次均线偏离=(-0.25, 0, 0.25),
                当日涨幅=(3, 3.5, 4),
                收盘位置=(0.37, 0.42, 0.47),
            )
            if k == 14
            else dict(
                下影线=(2.3, 2.6, 2.9),
                触及偏离=(-0.25, 0, 0.25),
                当日涨幅=(-5.2, -4.7, -4.2),
                收盘位置=(0.74, 0.79, 0.84),
            )
        )
        gate.update(同伴涨幅=(-0.2, 0, 0.2), 同伴上涨比例=(0.40, 0.50, 0.60))
        execution = dict(
            情绪=(45, 50, 55),
            涨停=(70, 80, 90),
            开盘上限=(-50, 0, 50),
            持有=(8, 10, 12),
            止盈=(4, 5, 6),
            止损=(7, 8, 9),
        )
    elif k == 259:
        gate = dict(
            超跌界限=(-9, -8, -7),
            收盘位置=(0.5, 0.55, 0.6),
            当日涨幅=(-0.5, 0, 0.5),
            市值=(700, 800, 900),
            概念五日=(2, 3, 4),
            成交额=(0.60, 0.70, 0.80),
        )
        execution = dict(
            情绪=(45, 50, 55),
            涨停=(70, 80, 90),
            开盘上限=(450, 500, 550),
            持有=(3, 4, 5),
            止盈=(7, 0, 12),
            止损=(5, 0, 8),
        )
    elif k == 567:
        gate = dict(
            二十日涨幅=(4, 5, 6),
            收盘位置=(0.50, 0.55, 0.6),
            当日涨幅=(1.5, 2, 2.5),
            市值=(700, 800, 900),
            概念日涨=(-0.3, 0, 0.3),
            成交额=(0.60, 0.70, 0.80),
        )
        execution = dict(
            情绪=(45, 50, 55),
            涨停=(40, 50, 60),
            开盘上限=(100, 150, 200),
            持有=(17, 20, 23),
            止盈=(10, 12, 14),
            止损=(7, 8, 9),
        )
    else:
        raise ValueError(k)
    return gate, execution


def policies(a, k):
    gate, cfg = levels(k)
    params = pd.DataFrame(product(*gate.values()), columns=gate.keys())
    common = pd.DataFrame(product(*cfg.values()), columns=cfg.keys())
    ix = (
        common.iloc[:, 0].to_numpy()[:, None] <= a.market.score.to_numpy()[None, :]
    ) & (common.iloc[:, 1].to_numpy()[:, None] <= a.market["count"].to_numpy()[None, :])
    flags = 512 if k == 259 else 0
    sale = pd.DataFrame(
        [
            dict(
                family="信号退出" if flags else "止盈止损",
                hold=h,
                trail=0,
                take=tp,
                stop=sl,
                signals=flags,
                protect=0,
                atr10=0,
                reason=exits.describe(flags),
            )
            for h, tp, sl in product(*list(cfg.values())[3:])
        ]
    )
    return params, common, ix[::81].copy(), list(cfg["开盘上限"]), sale


def variations(x, k):
    axis, _ = levels(k)
    a, b, c, d, e, f = axis.values()
    ok = np.ones(len(x), bool)
    if k == 14:
        gates = ([x.before10 <= h for h in a], [x.ma10 > h for h in b])
    elif k == 30:
        gates = ([x.lower >= h for h in a], [x.touch10 <= h for h in b])
    if k in (14, 30):
        ok &= (x.amount >= 1) & (x.price >= 3) & (x.r1 < 9.8)
        gates += (
            [x.r1 > h for h in c],
            [x.location > h if k == 14 else x.location >= h for h in d],
            [x.companions > h for h in e],
            [x.participation >= h for h in f],
        )
    else:
        ok &= (x.price > 2) & (x.weak == 0)
        if k == 259:
            ok &= (x.body >= 0) & (x.c_ma20 > 0)
            first = [x.r10 - x.r1 < h for h in a]
            fifth = [x.c_r5 >= h for h in e]
        else:
            ok &= (x.r3 > 0) & (x.up5 >= 2) & (x.c_r20 > 0)
            first = [x.r20 > h for h in a]
            fifth = [x.c_r1 < h for h in e]
        gates = (
            first,
            [x.location > h for h in b],
            [x.r1 > h for h in c],
            [x.mv <= h for h in d],
            fifth,
            [x.amount >= h for h in f],
        )
    return np.column_stack([ok, *[v for options in gates for v in options]]).astype(
        bool
    )


def additional(x, frame, with_flows):
    roles = frame.loc[x.index]
    backed = x.verified > 0
    clear = x.clear > 0
    strong = roles.sources >= 2
    known = roles.agree > 0
    gates = [
        np.ones(len(x), bool),
        clear,
        known,
        backed,
        ~backed & clear,
        backed & clear,
        strong,
        x.theme_n >= 4,
    ]
    choices = [np.ones(len(x), bool)]
    if with_flows:
        net = x.peers_net3 > 0
        large = x.peers_big3 > 0
        agree = (x.rho_net40 > 0.1) & (x.rho_big40 > 0.1)
        high = x.rho_big40 > 0.2
        choices += [
            net,
            large,
            net & large,
            agree,
            high,
            backed | agree,
            backed | (net & large),
            (x.own_net3 <= 0) & net,
            (x.own_big1 > x.own_big10) & large,
        ]
        gates.extend([clear & agree, backed & clear & agree])
    return np.column_stack(gates), np.column_stack(choices)


@njit(cache=True)
def select(days, stock, score, conditions, extra, restrictions, mode, first, stop):
    n = 729 + extra.shape[1] + restrictions.shape[1]
    result = np.full((n, stop - first), -1, np.int16)
    values = np.full((n, stop - first), -np.inf, np.float64)
    for i in range(len(stock)):
        if not conditions[i, 0]:
            continue
        d = days[i] - first
        v = score[i]
        if (
            conditions[i, 2]
            and conditions[i, 5]
            and conditions[i, 8]
            and conditions[i, 11]
            and conditions[i, 14]
            and conditions[i, 17]
        ):
            for h in range(extra.shape[1]):
                r = 729 + h
                if extra[i, h] and v > values[r, d]:
                    result[r, d] = stock[i]
                    values[r, d] = v
            if extra[i, mode]:
                for h in range(restrictions.shape[1]):
                    r = 729 + extra.shape[1] + h
                    if restrictions[i, h] and v > values[r, d]:
                        result[r, d] = stock[i]
                        values[r, d] = v
        if not extra[i, mode]:
            continue
        for a in range(3):
            if not conditions[i, 1 + a]:
                continue
            for b in range(3):
                if not conditions[i, 4 + b]:
                    continue
                for c in range(3):
                    if not conditions[i, 7 + c]:
                        continue
                    for e in range(3):
                        if not conditions[i, 10 + e]:
                            continue
                        for f in range(3):
                            if not conditions[i, 13 + f]:
                                continue
                            for g in range(3):
                                if conditions[i, 16 + g]:
                                    r = 243 * a + 81 * b + 27 * c + 9 * e + 3 * f + g
                                    if v > values[r, d]:
                                        result[r, d] = stock[i]
                                        values[r, d] = v
    return result


def generate(a, b, early, with_flows):
    all_picks = {i: [] for i in AT}
    start = perf_counter()
    with (
        nullcontext() if early else lagged.alternate(a),
        flow.attach(early) if with_flows else nullcontext(),
    ):
        for first, end in links.blocks(a.p):
            frame = panel.block(a, first)
            x = panel.aligned(a, frame, "priority")
            extra, restrictions = additional(x, frame, with_flows)
            ranks = recipes.ranks(x)
            for k in AT:
                mode = {14: 0, 30: 0, 259: 2, 567: 3}[k]
                block = select(
                    x.t.to_numpy(),
                    x.j.to_numpy(),
                    ranks[:, SCORE[k]],
                    variations(x, k),
                    extra,
                    restrictions,
                    mode,
                    first,
                    end,
                )
                require(
                    np.array_equal(block[MID], block[729 + mode])
                    and np.array_equal(block[MID], block[729 + extra.shape[1]]),
                    "中心点信号不一致",
                )
                all_picks[k].append(block)
    folder = path(early)
    folder.mkdir(exist_ok=True, parents=True)
    for k, v in all_picks.items():
        z = np.column_stack(v)
        ref = b.book.loc[k]
        source = bg.entries(ref["mode"], "all", "proxy" if early else "lagged")
        check = np.load(source / "selected.npy", mmap_mode="r")
        require(
            np.array_equal(z[MID], check[int(ref.entry)]), "与原始入口不一致 " + str(k)
        )
        require(
            np.array_equal(
                np.where(b.tags.gates[int(ref.market)], z[MID], -1), b.picks[k]
            ),
            "大盘门差异",
        )
        np.save(folder / f"orders_{k}.npy", z)
        print("generated", k, z.shape, round(perf_counter() - start, 1), flush=True)
    dump(
        folder / "entries.json",
        dict(
            extra=EXTRAS[: extra.shape[1]],
            rules=FLOW_GATES[: restrictions.shape[1]],
            checksums={str(k): digest(folder / f"orders_{k}.npy") for k in AT},
        ),
    )


def path(early):
    return gross.DIR / "neighborhood" / ("past" if early else "recent")


@njit(cache=True, parallel=True)
def walk(
    ids,
    cap,
    when,
    values,
    leave,
    index,
    events,
    opening,
    mark,
    origin,
    finish,
    begin,
    stop,
):
    # 同一信号日晚最多一只。这里按已确定的首选跳过无成交的空白天。
    n = ids.shape[0]
    scores = np.empty((n * 729, 8))
    for row in prange(n * 27):
        one = row // 27
        gate = row % 27 // 3
        gap = row % 3
        next_day = np.full(stop + 1, stop, np.int32)
        point = stop
        for t in range(stop - 2, begin - 1, -1):
            event = ids[one, t]
            if event >= 0 and cap[event] <= gap and when[gate, t]:
                point = t
            next_day[t] = point
        for r in range(27):
            j = row * 27 + r
            high = v = 1.0
            dd = 0.0
            total = won = 0
            t = next_day[begin]
            while t < stop and v > 0:
                eid = ids[one, t]
                slot = index[eid, r]
                exit0 = leave[slot] - origin
                if exit0 >= stop:
                    sym = events[eid, 1]
                    units = v / opening[t + 1, sym]
                    for d in range(t + 1, stop):
                        v = units * mark[d, sym]
                        high = max(high, v)
                        dd = max(dd, 1.0 - v / high)
                    break
                log = values[slot]
                dd = max(dd, log[3], 1.0 - v * log[1] / high)
                high = max(high, v * log[2])
                v *= log[0]
                won += int(log[0] > 1.0 + 1.0e-12)
                total += 1
                t = next_day[exit0]
            scores[j, 0] = total
            scores[j, 1] = won
            scores[j, 2] = v
            scores[j, 3] = dd
            vals = utility.scores(v, total, won, dd)
            for n0 in range(4):
                scores[j, 4 + n0] = vals[n0]
    return scores


def slices(b):
    first = int(b.dates[0][:4])
    return dict(
        full=(0, b.size[1]),
        **({"real2020": (b.stamp("20200101"), b.size[1])} if first == 2017 else {}),
        **{
            f"since{y}": (b.stamp(str(y) + "0101") - 1, b.size[1])
            for y in range(first + 1, first + 5)
        },
        **{
            f"until{y}": (0, b.stamp(str(y + 1) + "0101"))
            for y in range(first, first + 4)
        },
    )


def rule(row):
    return manual.Rule(
        int(row // 729), int(row % 729 // 81), int(row % 81 // 27), int(row % 27)
    )


def grid(b, early, k, book):
    root = path(early)
    location = root / f"orders_{k}.npy"
    stamp = json.loads((root / "entries.json").read_bytes())
    require(digest(location) == stamp["checksums"][str(k)], "细调信号变化")
    picks = np.load(location)
    a = b.a
    cfg, cmd, when, fees, exits0 = policies(a, k)
    folder = root / str(k)
    table(folder / "entry.csv", cfg)
    table(folder / "management.csv", cmd)
    mask = b.tags
    start = perf_counter()
    rows = []
    all_scores = []
    checks = 0
    rng = np.random.default_rng(k)
    with (
        patch.object(recipes, "GAPS", fees),
        patch.object(mask, "gates", when),
        patch.object(mask, "series", picks),
        patch.object(mask, "sells", list(exits0.itertuples(index=False))),
    ):
        ev, level, keys, _ = tradepack.pack(
            a, book.quotes, picks, mask.theme, mask.wave, "all"
        )
        values, sold, ix = exits.trade_book(a, book, ev, exits0, side=1.0)
        packed = keys[np.arange(picks.shape[1]), picks]
        require((packed[picks < 0] < 0).all(), "负索引误用")
        for split, (begin, stop) in slices(b).items():
            result = walk(
                packed,
                level,
                when,
                values,
                sold,
                ix,
                ev,
                b.opening,
                b.mark,
                a.begin,
                a.stop,
                begin,
                stop,
            )
            center = MID * 729 + MID
            full = 729**2
            ids = [
                center,
                *np.argmax(result[:full, 4:], axis=0),
                *rng.integers(len(result), size=15),
            ]
            ids.extend(range(full + MID, len(result), 729))
            for row in np.unique(ids):
                h, o = gross.exact(
                    mask,
                    rule(row),
                    begin=begin + a.begin,
                    end=stop + a.begin,
                    keep_misses=True,
                )
                ref = gross.measure(h, o)
                raw = result[row]
                require(
                    np.allclose(
                        [ref[c] for c in bank.DAILY], raw[:4], rtol=1e-10, atol=1e-10
                    ),
                    f"联合扰动重算不符 {k} {split} {row} {raw[:4]} {ref}",
                )
                if row == center:
                    path0 = bank.shadow(
                        np.full(b.size[1], k, np.int16),
                        b.picks,
                        b.sold,
                        b.opening,
                        b.mark,
                        begin,
                        stop,
                    )
                    require(
                        np.allclose(path0[:, 0], h.nav, rtol=1e-11, atol=1e-10),
                        "与标准入口净值不一致",
                    )
                checks += 1
            data = pd.DataFrame(result[:full, :4], columns=bank.DAILY)
            data[["n", "w"]] = data[["n", "w"]].astype(np.int16)
            data["combined"] = result[:full, 4]
            table(folder / (split + ".parquet"), data)
            all_scores.append(
                dict(split=split, n=full, sha=digest(folder / (split + ".parquet")))
            )
            for i, label in enumerate(["标准", *stamp["extra"], *stamp["rules"]]):
                entry = MID if i == 0 else 729 + i - 1
                idx = entry * 729 + MID
                rows.append(
                    dict(
                        algorithm=k,
                        split=split,
                        condition=label,
                        entry=entry,
                        **dict(zip(COLS, result[idx], strict=True)),
                    )
                )
            print(
                "test", k, split, round(perf_counter() - start, 1), checks, flush=True
            )
    frame = pd.DataFrame(rows)
    frame["win"] = frame.w / frame.n.replace(0, np.nan)
    table(folder / "gates.csv", frame)
    dump(
        folder / "verified.json",
        dict(
            measures=all_scores,
            targets=len(cfg) * len(cmd),
            samples=checks,
            extra=len(picks) - 729,
            checks=digest(folder / "gates.csv"),
        ),
    )


def run(b, early, experts):
    book = exits.arrays(b.a)
    for k in experts:
        grid(b, early, k, book)


def main():
    c = argparse.ArgumentParser()
    c.add_argument("task", choices=["all", "generate", "test"])
    c.add_argument("--early", action="store_true")
    c.add_argument("--no-funds", action="store_true")
    c.add_argument("--experts", type=int, nargs="+", default=list(AT))
    opt = c.parse_args()
    init()
    with bg.active("proxy" if opt.early else "lagged"):
        b = bank.restore("early_menu" if opt.early else "menu")
        if opt.task in ("generate", "all"):
            generate(b.a, b, opt.early, not opt.no_funds)
        if opt.task in ("test", "all"):
            run(b, opt.early, opt.experts)


if __name__ == "__main__":
    main()
