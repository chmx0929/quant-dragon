"""从三组账户记录逐项核算条件得分。独立重建两份排序、暂停开关及弱时切换。"""

from time import perf_counter
import numpy as np
import pandas as pd

from . import (
    balance,
    balance_focus as bf,
    nested,
    period_bank as pb,
    rank_choose as ch,
    rank_focus as rf,
    rank_proof as rp,
    regime as rg,
    regime_review as rr,
    single_rank as sr,
    smooth_review as check,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = balance.DIR / "clock"
STRONG = ("s510", "r23400", "r23436", "r23700", "r8160", "r44232")
WEAK = ("r1104", "r1140", "r1572", "r8416", "r8420", "s6558", "s510", "r23400")
KEYS = tuple(dict.fromkeys([*STRONG, *WEAK]))


def classify(b):
    p = b.a.p
    market = rr.independent_market(b)
    frame = rg.exact_states(p, b.dates, b.states).reset_index(drop=True)
    sl = slice(b.a.begin, b.a.stop)
    available = (p.bounded & p.available & np.isfinite(p.ret))[sl]
    close = np.rint(p.close[sl] * 100)
    up = ((close >= np.rint(p.ceiling[sl] * 100)) & available).sum(axis=1)
    dn = ((close <= np.rint(p.floor[sl] * 100)) & available).sum(axis=1)
    require(
        np.array_equal(up, b.a.market.up_stop)
        and np.array_equal(dn, b.a.market.down_stop)
        and np.array_equal(up >= dn * 2, frame["涨跌停比至少二"]),
        "开关计数变动",
    )
    return frame, market.assign(up=up, down=dn, twice=up >= dn * 2)


def policy(q, name):
    row = q.loc[name].to_dict()
    row["plan"] = name
    if row["kind"] == "S":
        require(
            row["cycle"] == "每月" and row["shrink"] == 0.5 and row["basis"] == "等权",
            "非标准基础",
        )
        row.update(choice="全段", state="全段", penalty=0.0)
    return row


def branch(how, positive):
    if (how == "只开正侧" and not positive) or (how == "只开反侧" and positive):
        return "空仓"
    if (
        how == "全段"
        or (how == "仅反侧" and positive)
        or (how == "仅正侧" and not positive)
    ):
        return "全段"
    require(how in rg.OPTIONS, "无法判定名单")
    return "正侧" if positive else "反侧"


def score(bundle, begin, end, basis):
    # 只按截至截止日的已知市值与平仓记录计算。
    # 保留已封存的浮点运算顺序，同时与自然对数独立核对。
    values = []
    for nav, n, w in bundle:
        before = nav[:, begin - 1]
        trades = n[:, end - 1] - n[:, begin - 1]
        wins = w[:, end - 1] - w[:, begin - 1]
        trace = nav[:, begin - 1 : end]
        loss = (1.0 - trace / np.maximum.accumulate(trace, axis=1)).max(axis=1)
        grade = (
            np.log2(nav[:, end - 1] / before)
            + 10.0 * (wins - 0.5 * trades) / (trades + 20)
            - 10.0 * loss
        )
        grade[trades == 0] = np.nan
        other = check.normalized((nav, n, w), begin, end)
        require(
            np.allclose(grade, other, equal_nan=True, rtol=1e-12, atol=1e-12),
            "原始数值不符",
        )
        values.append(grade)
    values = np.stack(values)
    closed = np.stack([case[1][:, end - 1] - case[1][:, begin - 1] for case in bundle])
    f = np.min if basis == "最低" else np.mean
    return f(values, axis=0), closed.min(axis=0)


def combine(base, part, amount, loss):
    missing = ~np.isfinite(part) | ~np.isfinite(base)
    share = np.zeros(len(part))
    known = ~missing
    require((amount[known] > 0).all(), "真实观察笔数错误")
    share[known] = amount[known] / (amount[known] + loss)
    blended = base.copy()
    independent = (1 - share[known]) * base[known] + share[known] * part[known]
    blended[known] = base[known] + share[known] * (part[known] - base[known])
    require(
        np.allclose(blended[known], independent, rtol=1e-12, atol=1e-12), "混合分差异"
    )
    return share, blended


def pick(spec, raw, bonus, old):
    z = spec.copy()
    z["raw"] = raw
    z["center"] = z.groupby("template").raw.transform("median")
    z["incumbent"] = z.expert.isin(old)
    z["score"] = (z.raw + z.center) * 0.5 + bonus * z.incumbent
    best = (
        z.dropna()
        .sort_values(["score", "expert"], ascending=[False, True])
        .drop_duplicates("setup")
        .head(5)
    )
    require(len(best) >= 2, "可选名次不足")
    return best


def ranked(b, src, q, states):
    past, present = src
    offset = len(past[0])
    days = present[0]
    calendar = np.r_[past[0], days]
    require(np.array_equal(days, b.dates), "日期不同")
    tick = np.flatnonzero(np.r_[True, days[1:] != days[:-1]])  # 确认无重复交易日
    require(len(tick) == len(days) and np.all(days[1:] > days[:-1]), "重复日期")
    months = [str(d)[:6] for d in days]
    pts = np.r_[0, np.flatnonzero(np.asarray(months[1:]) != np.asarray(months[:-1]))]
    require(days[pts[-1]] == "20261130" and len(pts) == 60, "换月数不同")
    meta, old, flags, dates = sr.schedules(False)
    require(np.array_equal(dates, days), "名次表日历不同")
    historical = meta.set_index("plan")
    full = rr.observations(past, present, None)
    settings = b.book[["setup", "template"]].copy()
    settings["expert"] = settings.index
    cached = {}
    grades = {}
    entries = []
    stamps = []
    for name in KEYS:
        cfg = policy(q, name)
        width = cfg["window"]
        k = present[1].index(cfg["state"]) if cfg["state"] != "全段" else None
        observed = (
            np.ones(len(days), bool)
            if k is None
            else states[cfg["state"]].to_numpy(bool)
        )
        if k is not None:
            require(np.array_equal(observed, present[2][:, k]), "状态序列变化")
        if cfg["choice"] == "延迟一日":
            observed = np.r_[past[2][-1, k], observed[:-1]]
        layout = np.full((2, len(days)), -1, np.int16)
        for side in (True, False):
            meaning = branch(cfg["choice"], side)
            if meaning == "空仓":
                continue
            use = None if meaning == "全段" else (k, side)
            if use and use not in cached:
                cached[use] = rr.observations(past, present, use)
            prev = []
            for j, t in enumerate(pts):
                right = offset + t + 1 if t else offset
                left = right - width
                key = (left, right, cfg["basis"])
                if key not in grades:
                    grades[key] = score(full, *key)
                base, n = grades[key]
                if use:
                    other = (*key, use)
                    if other not in grades:
                        grades[other] = score(cached[use], *key)
                    part, amount = grades[other]
                    share, blend = combine(base, part, amount, cfg["penalty"])
                else:
                    share = np.zeros(len(base))
                    blend, part, amount = base, base, n
                result = pick(settings, blend, cfg["margin"], prev)
                prev = result.expert.to_list()[:2]
                sample = np.arange(t, pts[j + 1] if j + 1 < len(pts) else len(days))
                active = sample[observed[sample] == side]
                layout[:, active] = np.asarray(prev)[:, None]
                ix = result.expert.to_numpy()
                entries.append(
                    result.assign(
                        plan=name,
                        positive=side,
                        type=meaning,
                        signal=days[t],
                        window=width,
                        first=calendar[left],
                        through=calendar[right - 1],
                        rank=np.arange(1, len(ix) + 1),
                        unconditional=base[ix],
                        conditional=part[ix],
                        weight=share[ix],
                        n=amount[ix],
                        all_n=n[ix],
                    )
                )
        original = old[historical.loc[name, "group"]]
        if not np.array_equal(layout, original):
            diff = np.flatnonzero((layout != original).any(axis=0))
            problem = pd.DataFrame(
                dict(
                    day=days[diff],
                    first=layout[0, diff],
                    second=layout[1, diff],
                    prior1=original[0, diff],
                    prior2=original[1, diff],
                    side=observed[diff],
                )
            )
            table(DIR / "inspection" / (name + "_delta.csv"), problem)
            table(
                DIR / "inspection" / (name + "_rank.csv"),
                pd.concat(entries, ignore_index=True).query("plan==@name"),
            )
            print("discrepancy", name, len(diff), problem.iloc[0].to_dict(), flush=True)
        require(np.array_equal(layout, original), "两份名单无法复现 " + name)
        g = cfg["gate"]
        for d in range(len(days)):
            for position, expert in enumerate(layout[:, d], 1):
                e = int(expert)
                if e >= 0:
                    flag = check.gates(full[1], g, offset, e, d)
                    require(flag["enabled"] == flags[g, e, d], "上日观察状态不符")
                else:
                    flag = dict(enabled=False)
                stamps.append(
                    dict(
                        plan=name,
                        day=days[d],
                        positive=observed[d],
                        gate=g,
                        position=position,
                        expert=e,
                        limit=calendar[offset + d - 1],
                        **flag,
                    )
                )
        print(name, len(entries), len(stamps), flush=True)
    return pd.concat(entries, ignore_index=True), pd.DataFrame(stamps)


def synchronize(chronology):
    data = rp.clock()
    records = []
    z = chronology.set_index(["day", "plan", "position"])
    for folder, labels in ((rf.DIR, STRONG), (bf.DIR, tuple("b_" + k for k in WEAK))):
        signals = pd.read_parquet(nested.read(folder, "signals.parquet"))
        days = signals[signals.algo == labels[0]].signal.to_numpy()
        months = data[data["update"].isin(days)].reset_index(drop=True)
        for name in labels:
            h = signals[signals.algo == name].copy()
            require(np.array_equal(h.signal, days), "信号日历错位")
            stamp = months.iloc[
                np.searchsorted(months["update"], days, side="right") - 1
            ].reset_index(drop=True)
            level = np.where(stamp.share > 0.5, 2, 1)
            portion = np.where(stamp.positive > 0.25 + 1e-12, 1.0, 0.5)
            source = (
                np.where(portion == 1, bf.TARGET, name[2:])
                if name.startswith("b_")
                else np.repeat(name, len(days))
            )
            ref = z.loc[list(zip(days, source, level, strict=True))]
            check0 = np.where(ref.enabled, ref.expert, -1)
            require(
                np.array_equal(h.plan, source)
                and np.array_equal(h.position, level)
                and np.array_equal(h.quota, portion)
                and np.array_equal(h.expert, ref.expert)
                and np.array_equal(h.method, check0)
                and np.array_equal(h.enabled, ref.enabled)
                and np.all(ref.limit.to_numpy() < days)
                and np.all(stamp.through.to_numpy() <= days),
                "晚间使用的名单或昨日数据错位",
            )
            output = ref.reset_index()
            for c in ("update", "share", "through", "positive"):
                output["observed_" + c] = stamp[c]
            records.append(output.assign(algo=name, method=check0, quota=portion))
    return pd.concat(records, ignore_index=True)


def main():
    tic = perf_counter()
    init()
    q = ch.metadata().set_index("plan")
    old, new = rg.historical(True), rg.historical(False)
    with pb.assets(False) as b:
        states, market = classify(b)
        ranks, trace = ranked(b, (old, new), q, states)
    actual = synchronize(trace)
    files = {
        "rankings.csv": ranks,
        "states.csv": market,
        "history.parquet": trace,
        "signals.parquet": actual,
    }
    for name, value in files.items():
        table(DIR / name, value)
    dump(
        DIR / "audit.json",
        dict(
            traces=len(actual),
            rows=len(ranks),
            files={f: digest(DIR / f) for f in files},
        ),
    )
    print(len(actual), len(ranks), round(perf_counter() - tic, 1), flush=True)


if __name__ == "__main__":
    main()
