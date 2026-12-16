"""在每年最后一收盘重排基础规则。只在信号当晚同股票或不同股票中决定一次。"""

import argparse
from itertools import product
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit

from . import bank, blend_grid as bg, gate_pairs as gp, gross, routes, utility
from .common import table, init, digest, dump
from ..settings import require

PREFERENCES = ("原序", "不同买点", "不同归属", "低重合", "分散")
RANKS = (*utility.CHOICES, "双窗口", "最差年")
VOTES = ("首个信号", "同票确认", "一致才买", "同股多数", "主选优先")
DEPTH = (1, 2, 3, 5, 10, 20)


def series(b):
    views = np.broadcast_to(np.arange(b.size[0], dtype=np.int32)[:, None], b.size)
    return bank.evaluate(b, views)


def training(b, shadow, until):
    require(0 < until <= b.size[1], "训练窗口错误")
    z = bank.summarize(shadow, 0, until)
    k = bank.summarize(shadow, max(0, until - 242), until)
    z["双窗口"] = z.combined * 0.5 + k.combined * 0.5
    start = 0
    worst = np.full(b.size[0], 1e9)
    _, cuts = gp.periods(b)
    for cut in cuts:
        if cut > until:
            break
        piece = bank.summarize(shadow, start, cut)
        # 无交易年份不加表现奖励，未平仓净值仍计入全段。
        value = piece.combined.to_numpy().copy()
        value[piece.n.eq(0).to_numpy()] = 0.0
        worst = np.minimum(worst, value)
        start = cut
    z["最差年"] = np.where(worst < 1e8, z.combined * 0.5 + worst, z.combined)
    return z


def shortlist(b, rank, ids, through, basis, max_count=20):
    values = rank[basis].to_numpy()
    order = ids[np.argsort(-values[ids], kind="stable")]
    order = order[values[order] > -1.0e7]
    names = b.book.setup.to_numpy()
    groups = b.book["mode"].to_numpy()
    out = {}
    for rule in PREFERENCES:
        keep = []
        for idx in order:
            if len(keep) >= max_count:
                break
            if rule in ("不同买点", "分散") and any(
                names[idx] == names[j] for j in keep
            ):
                continue
            if rule == "不同归属" and any(groups[idx] == groups[j] for j in keep):
                continue
            if rule in ("低重合", "分散") and keep:
                ma = b.picks[idx, :through]
                hist = b.picks[keep, :through]
                common = ((ma == hist) & (ma >= 0)).sum(axis=1)
                total = np.minimum((ma >= 0).sum(), (hist >= 0).sum(axis=1))
                if np.any(2 * common > total):
                    continue
            keep.append(idx)
        out[rule] = np.asarray(keep, np.int32)
    return out


@njit(cache=True)
def resolve(picks, roster):
    # 五种同时触发时的处置。排序已由过去业绩固定。
    result = np.full((5, picks.shape[1]), -1, np.int16)
    for t in range(picks.shape[1]):
        first = -1
        strongest = -1
        peak = 0
        backers = 0
        all_count = 0
        for j in range(len(roster)):
            i = roster[j]
            s = picks[i, t]
            if s < 0:
                continue
            if first < 0:
                first = i
            all_count += 1
            if s == picks[first, t]:
                backers += 1
            agree = 1
            for k in range(j + 1, len(roster)):
                if picks[roster[k], t] == s:
                    agree += 1
            if agree > peak:
                peak = agree
                strongest = i
        if first >= 0:
            result[0, t] = first
            if backers >= 2:
                result[1, t] = first
            if all_count == backers:
                result[2, t] = first
            if peak >= 2:
                result[3, t] = strongest
            if first == roster[0] or peak >= 2:
                result[4, t] = first if first == roster[0] else strongest
    return result


def pool_ids(b):
    kind = b.book.kind
    main = kind.ne("mix")
    all_pools = dict(
        技术=kind.eq("lagged"),
        全部=main,
        模型=main & kind.ne("lagged"),
        财报支持=main & b.book["mode"].eq("backed"),
        冻结=main & kind.ne("warm"),
        同群优先=main & b.book["mode"].eq("priority"),
        同伴确认=main & b.book["mode"].eq("agree"),
    )
    return {k: np.flatnonzero(v) for k, v in all_pools.items() if v.any()}


def decision(b, bundle, end):
    train = training(b, bundle, end)
    paperwork = []
    labels = []
    seq = []
    for (label, ids), basis in product(pool_ids(b).items(), RANKS):
        for method, rank in shortlist(b, train, ids, end, basis).items():
            for top in DEPTH:
                if top == 1 and method != "原序":
                    continue
                if top > 3 and method == "不同归属":
                    continue
                chosen = rank[:top]
                routing = resolve(b.picks, chosen)
                for slot, policy in enumerate(VOTES):
                    if top == 1 and slot:
                        break
                    if top < 3 and slot == 3:
                        continue
                    labels.append(
                        dict(
                            family=label,
                            weight=basis,
                            diversity=method,
                            top=top,
                            vote=policy,
                        )
                    )
                    seq.append(routing[slot])
                    paperwork.append(" ".join(map(str, chosen)))
    return pd.DataFrame(labels), np.stack(seq), paperwork


def self_pick(b, root):
    start = perf_counter()
    years, cuts = gp.periods(b)
    bundle = series(b)
    configs = None
    schedule = None
    history = {}
    reports = []
    screens = []
    for i, end in enumerate(cuts[:-1]):
        label, rows, paperwork = decision(b, bundle, end)
        if configs is None:
            configs = label
            schedule = np.full_like(rows, -1)
        require(label.equals(configs), "年度策略定义变化")
        schedule[:, end - 1 :] = rows[:, end - 1 :]
        year = years[i]
        history[str(year)] = paperwork
        for group in range(0, len(rows), 400):
            block = rows[group : group + 400]
            train = bank.summarize(bank.evaluate(b, block, 0, end))
            future = bank.summarize(bank.evaluate(b, block, end - 1))
            part = pd.concat([train.add_prefix("train_"), future], axis=1)
            part["through"] = year
            part["config"] = np.arange(group, group + len(part))
            reports.append(part)
        index = label.index[
            (label.weight == "combined")
            & (label.diversity.isin(["原序", "分散"]))
            & (label.top.isin([1, 2, 3, 5]))
            & (label.vote == "首个信号")
        ]
        for j in index:
            h, o = b.recheck(rows[j], end - 1)
            screens.append(
                dict(
                    through=year, config=j, experts=paperwork[j], **gross.measure(h, o)
                )
            )
        print("calendar", year, len(rows), round(perf_counter() - start, 2), flush=True)
    tab = pd.concat(reports, ignore_index=True)
    table(root / "forward.parquet", tab)
    table(root / "checked.csv", pd.DataFrame(screens))
    table(root / "members.csv", pd.DataFrame(history))
    table(root / "profiles.csv", configs)
    designated = {}
    for name, depth in [
        ("技术", 1),
        ("技术", 2),
        ("财报支持", 1),
        ("全部", 1),
        ("全部", 3),
    ]:
        q = configs.query(
            "family==@name and weight=='combined' and diversity=='原序' and top==@depth and vote=='首个信号'"
        )
        if len(q):
            designated[name + str(depth)] = q.index[0]
    # 起点为第一个年度收盘，2022 年没有切换历史，不会拿年末入围者回填。
    results = routes.ranked(b, schedule, configs, root, declared=designated)
    groups = tab[tab.through.eq(years[-3])].merge(
        configs.reset_index(names="config"), on="config"
    )
    print(
        groups[groups.config.isin(designated.values())][
            ["family", "top", "config", "n", "win", "equity", "dd"]
        ]
        .round(4)
        .to_string(index=False)
    )
    return results


def transfer(early, current, folder):
    # 两段的技术形态完整坐标相同，早期的最后一次选择不再重排。
    require(
        early.book[bank.COLS].equals(current.book.iloc[: len(early.book)][bank.COLS]),
        "技术模板前后发生变化",
    )
    ranks = training(early, series(early), early.size[1])
    output = []
    selectors = []
    ids = np.arange(early.size[0])
    for weight in RANKS:
        for diversity, rank in shortlist(
            early, ranks, ids, early.size[1], weight
        ).items():
            for top in DEPTH:
                results = resolve(current.picks, rank[:top])
                for i, method in enumerate(VOTES):
                    if top == 1 and (i or diversity != "原序"):
                        continue
                    output.append(
                        dict(
                            weight=weight,
                            diversity=diversity,
                            top=top,
                            vote=method,
                            experts=" ".join(map(str, rank[:top])),
                        )
                    )
                    selectors.append(results[i])
    for cutoff in (2019, 2020, 2021):
        p = gross.DIR / "switch/early_menu/pairs_tech/top.csv"
        for row in pd.read_csv(p).query("through==@cutoff").itertuples():
            selectors.append(gp.routing(current, row))
            output.append(
                dict(
                    weight=row.objective,
                    diversity="两侧" + str(cutoff),
                    top=2,
                    vote=row.state,
                    experts=f"{row.on} {row.off}",
                )
            )
    stats = bank.summarize(bank.evaluate(current, np.stack(selectors)))
    result = pd.concat([pd.DataFrame(output), stats], axis=1)
    table(folder / "transfer.csv", result)
    np.save(folder / "transfer.npy", np.stack(selectors).astype(np.int16))
    dump(
        folder / "transfer_summary.json",
        dict(
            count=len(result),
            cut=early.dates[-1],
            test=current.dates[0],
            sha=digest(folder / "transfer.csv"),
        ),
    )
    print(
        result[
            (result.weight == "combined")
            & ((result.top == 1) | (result.diversity == "两侧2021"))
        ][["weight", "diversity", "vote", "experts", "n", "win", "equity", "dd"]]
        .round(4)
        .to_string(index=False)
    )


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--label", default="menu")
    c.add_argument("--historical", action="store_true")
    opt = c.parse_args()
    init()
    folder = gross.DIR / "switch" / opt.label / "calendar"
    with bg.active("lagged"):
        b = bank.restore(opt.label)
        self_pick(b, folder)
    if opt.historical:
        with bg.active("proxy"):
            past = bank.restore("early_menu")
        transfer(past, b, folder)
