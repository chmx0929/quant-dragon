"""重新运行 2017 年以后的观察账户、买点择时、名次和实际组合。"""

from dataclasses import dataclass
from fractions import Fraction
import json
from types import SimpleNamespace
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    bank,
    balance_focus as bf,
    continuity as ct,
    guarded,
    nested,
    rank_changes as rc,
    rank_focus as rf,
    rank_records as rec,
    rank_proof as rp,
    rank_train as tr,
    regime as rg,
    single_rank as sr,
    smooth,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = guarded.DIR / "relearn"
PROFILES = bf.NAMES + rf.WATCH
STAGES = ("past", "recent")


@dataclass
class Data:
    view: tuple
    book: pd.DataFrame
    codes: np.ndarray

    @property
    def days(self):
        return self.view[0]

    @property
    def prices(self):
        return (*self.view[3][1], *self.view[4:])

    def replacing(self, positions, book=None):
        return Data(
            (*self.view[:3], positions, *self.view[4:]),
            self.book if book is None else book,
            self.codes,
        )


def raw(early):
    from . import prior_features
    from ..peers import load_panel

    book = pd.read_csv(
        guarded.DIR
        / "switch"
        / ("early_menu" if early else "technical")
        / "experts.csv"
    )
    p = prior_features.load()[0] if early else load_panel()[0]
    codes = np.array(p.codes, dtype=str)
    del p
    return Data(rg.historical(early), book, codes)


def policies():
    frame = pd.read_csv(nested.read(rec.DIR, "methods.csv"))
    require(
        frame.plan.is_unique
        and len(frame) == 39528
        and set(bf.LOW + rf.WATCH) <= set(frame.plan),
        "观察方法不一致",
    )
    return frame


def validate(src):
    dates, columns, states, pos, opening, mark = src.view
    require(
        len(states) == len(dates) == len(mark) == len(opening)
        and states.shape[1] == len(columns) == 18
        and len(pos) == 3
        and (dates[:-1] < dates[1:]).all()
        and len(src.codes) == mark.shape[1] == opening.shape[1],
        "输入轴错位",
    )
    require(
        len(src.book) < 32767 and len(dates) < 32767 and len(src.codes) < 32767,
        "计划索引过大",
    )
    for picks, sold in pos:
        require(
            picks.shape == sold.shape == (len(src.book), len(dates))
            and ((picks >= -1) & (picks < len(src.codes))).all()
            and (sold >= -1).all(),
            "交易时点大小不一致",
        )
        k, t = np.where(sold >= 0)
        j = picks[k, t]
        require(
            (sold[k, t] >= t + 2).all()
            and (j >= 0).all()
            and (t + 1 < len(dates)).all()
            and (opening[t + 1, j] > 0).all(),
            "出现同日卖出或空计划成交",
        )


def schedule(cur, past=None):
    dates, names, states = cur.view[:3]
    m = len(dates)
    n = 0 if past is None else len(past.days)
    if past:
        require(
            past.days[-1] < dates[0]
            and past.view[1] == names
            and past.book[["template", "setup"]].equals(
                cur.book[["template", "setup"]]
            ),
            "前后期股票方法不对应",
        )

    def history(key=None):
        left = None if past is None else rg.shadow(past.view, key)
        return smooth.stitching(left, rg.shadow(cur.view, key))

    bundle = history()
    flags = smooth.flags(bundle, n)
    cuts = ct.slices(dates, "每月", n)
    templates = cur.book.template.to_numpy()
    shapes = pd.factorize(cur.book.setup)[0]
    parts = [
        smooth.matrix(bundle, cur.book, dates, n)[:, :2],
        ct.planned(SimpleNamespace(book=cur.book, dates=dates), bundle, n),
    ]
    start = rg.raw(bundle, cuts, n)
    for k in range(len(names)):
        special = [rg.raw(history((k, sign)), cuts, n) for sign in (True, False)]
        yesterday = np.r_[past.view[2][-1, k] if past else False, states[:-1, k]]
        plans, base = rg.order(
            start, *special, templates, shapes, cuts, m, states[:, k], yesterday
        )
        if k == 0:
            control = base.reshape(-1, len(rg.SOFT), len(rg.MARGIN), 2, m)[
                :, 0
            ].reshape(-1, 2, m)
        parts.append(plans)
    return np.concatenate([*parts, control]), flags


def precise(values, kinds):
    # 计票坚持原先的分数精度约定，门槛比较用准确分数。
    grades = rec.scores(values)
    ok = (values[:, :, 0] >= 4).all(axis=0)
    gap = grades[1] - grades[0]
    tally = []
    logs = {}
    for k in "SCR":
        mask = ok & (kinds == k)
        n = int(mask.sum())
        logs[k] = n
        if not n:
            continue
        v = gap[mask]
        score = int(2 * (v > 1e-10).sum() + (np.abs(v) <= 1e-10).sum())
        totals = [int((a[mask] > 0).sum()) for a in grades]
        tally.append([Fraction(score, 2 * n), *(Fraction(c, n) for c in totals)])
        logs.update(
            {k + "_twice": score, k + "_first": totals[0], k + "_second": totals[1]}
        )
    if tally:
        a, b, c = [sum(parts) / len(tally) for parts in zip(*tally, strict=True)]
        chosen = a > Fraction(1, 2)
        positive = c if chosen else b
        expanded = positive > Fraction(1, 4)
    else:
        a = b = c = positive = np.nan
        chosen = expanded = False
    return dict(
        **logs,
        share=float(a),
        first_good=float(b),
        second_good=float(c),
        second=chosen,
        positive=float(positive),
        full=expanded,
    )


def polls(policy, contexts):
    days = []
    updates = []
    ends = []
    for src, order, flags, begin in contexts:
        timeline = src.days[begin:]
        pts, close = rec.calendar(timeline, len(days))
        updates.extend(timeline[pts])
        ends.extend(close)
        days.extend(timeline)
    through = [days[i - 1] if i else "" for i in ends]
    require(all(t <= s for t, s in zip(through, updates, strict=True)), "观察未来数据")
    args = policy[["group", "gate"]].to_numpy(np.int32)
    grades = np.empty((2, len(args), len(ends), 4))
    for start in range(0, len(args), 4096):
        keys = args[start : start + 4096]
        for side in (0, 1):
            history = None
            for src, order, flags, begin in contexts:
                state = rc.blocks(
                    keys, order, flags, (*src.prices, begin, len(src.days)), side
                )
                history = smooth.stitching(history, [state])
            grades[side, start : start + len(keys)] = rec.reverse(
                *history[0], np.array(ends), np.array([480])
            )[:, :, 0]
            del state, history
    families = policy.kind.to_numpy()
    data = []
    for i, day in enumerate(updates):
        data.append(
            dict(
                update=day,
                through=through[i],
                start=days[ends[i] - 480] if ends[i] >= 480 else "",
                **precise(grades[:, :, i], families),
            )
        )
    return pd.DataFrame(data)


def choose(policy, order, flags, days, ballot):
    stamps = ballot["update"].to_numpy()
    b = stamps.searchsorted(days, "right") - 1
    require((b >= 0).all(), "开关无初始月")
    high = ballot.full.to_numpy()[b]
    second = ballot.second.to_numpy().astype(int)[b]
    ids = policy.reset_index().set_index("plan")["index"]
    low = ids.loc[list(bf.LOW)].to_numpy()
    strong = ids.loc[bf.TARGET]
    idx = np.where(high, strong, low[:, None])
    static = np.broadcast_to(
        ids.loc[list(rf.WATCH)].to_numpy()[:, None], (len(rf.WATCH), len(days))
    )
    idx = np.vstack([idx, static])
    t = np.arange(len(days))
    choices = order[policy.group.to_numpy()[idx], second, t]
    allowed = flags[policy.gate.to_numpy()[idx], choices, t] & (choices >= 0)
    plans = np.where(allowed, choices, -1).astype(np.int16)
    return plans, high


def score(src, order, flags, first, ballot, policy, early):
    days = src.days
    routes, high = choose(
        policy, order[:, :, first:], flags[:, :, first:], days[first:], ballot
    )
    routes = np.pad(routes, ((0, 0), (first, 0)), constant_values=-1)
    high = np.pad(high, (first, 0), constant_values=False)
    levels = np.broadcast_to(high, routes.shape)
    counts = []
    ledgers = []
    marks = []
    for year in range(2018, 2022) if early else range(2022, 2027):
        start = max(0, int(days.searchsorted(str(year) + "0101")) - 1)
        nav = tr.simulate(routes, levels, *src.prices, start, len(days))
        metrics = bank.summarize(nav).assign(begin=year, algo=PROFILES)
        counts.append(metrics)
        for i, label in enumerate(PROFILES):
            tx = rc.recheck(
                routes[i],
                high,
                src.prices,
                start,
                days,
                src.codes,
                metrics.loc[i, bank.DAILY].to_numpy(float),
            )
            if tx:
                ledgers.append(pd.DataFrame(tx).assign(algo=label, begin=year))
        marks.append(
            pd.DataFrame(
                dict(
                    begin=year,
                    algo=np.repeat(PROFILES, len(days) - start),
                    day=np.tile(days[start:], len(PROFILES)),
                    nav=nav[0].ravel(),
                    n=nav[1].ravel(),
                    w=nav[2].ravel(),
                )
            )
        )
    return (
        pd.concat(counts, ignore_index=True),
        pd.concat(ledgers, ignore_index=True) if ledgers else pd.DataFrame(),
        pd.concat(marks, ignore_index=True),
        routes,
        high,
    )


def check(cur, policy, order, flags, early):
    q, s, f, dates = sr.schedules(early)
    require(
        q[~q.keep_slot].reset_index(drop=True).equals(policy)
        and np.array_equal(dates, cur.days)
        and np.array_equal(s, order)
        and np.array_equal(f, flags),
        "排序或观察不一致",
    )


def verify(q, ballot):
    ref = rp.clock()
    fields = ["share", "first_good", "second_good", "positive"]
    require(
        np.array_equal(ballot["update"], ref["update"])
        and np.array_equal(ballot.through, ref.through)
        and np.array_equal(ballot.second, ref.second)
        and np.array_equal(ballot.full, ref.positive > 0.25 + 1e-12)
        and np.allclose(
            ballot[fields], ref[fields], rtol=1e-11, atol=1e-11, equal_nan=True
        ),
        "重算名次有差异",
    )
    base = pd.concat(
        [pd.read_csv(nested.read(k, "comparison.csv")) for k in (bf.DIR, rf.DIR)]
    )
    how = q[q.begin >= 2022].merge(base, on=["algo", "begin"], validate="one_to_one")
    require(
        len(how) == len(PROFILES) * 5
        and all(
            np.allclose(how[k + "_x"], how[k + "_y"], rtol=1e-10, atol=1e-10)
            for k in bank.DAILY
        ),
        "未复现账户",
    )


def replay(past, recent, folder, *, original=False, verbose=False):
    tic = perf_counter()
    policy = policies()
    sections = []
    for early, src in ((True, past), (False, recent)):
        validate(src)
        order, flags = schedule(src, None if early else past)
        first = max(0, int(src.days.searchsorted("20180101")) - 1) if early else 0
        if original:
            check(src, policy, order, flags, early)
        sections.append((src, order, flags, first))
        if verbose:
            print("schedule", early, round(perf_counter() - tic, 2), flush=True)
    ballot = polls(policy, sections)
    if verbose:
        print("polls", round(perf_counter() - tic, 2), flush=True)
    frames = [score(*part, ballot, policy, i == 0) for i, part in enumerate(sections)]
    labels = ("scores.csv", "ledger.parquet", "daily.parquet")
    for j, f in enumerate(labels):
        data = pd.concat([x[j] for x in frames], ignore_index=True)
        table(folder / f, data)
    stats = pd.read_csv(folder / labels[0])
    if original:
        verify(stats, ballot)
    table(folder / "polls.csv", ballot)
    for j, stage in enumerate(STAGES):
        routes, high = frames[j][-2:]
        np.savez_compressed(
            folder / (stage + ".npz"),
            routes=routes,
            high=high,
            days=sections[j][0].days,
            names=np.array(PROFILES),
        )
    dump(
        folder / "audit.json",
        dict(
            elapsed=round(perf_counter() - tic, 3),
            files={
                k: digest(folder / k)
                for k in (*labels, "polls.csv", "past.npz", "recent.npz")
            },
            methods=len(policy),
            validation=original,
            source=digest(__file__),
        ),
    )
    return stats, ballot


def main():
    init()
    past = raw(True)
    recent = raw(False)
    root = DIR / "control"
    q, p = replay(past, recent, root, original=True, verbose=True)
    print(
        len(q),
        len(p),
        json.loads((root / "audit.json").read_bytes())["elapsed"],
        q.loc[(q.algo == "b_r1104") & (q.begin == 2022)].to_dict("records"),
        flush=True,
    )


if __name__ == "__main__":
    main()
