"""核对完整退出库的所有跨退市事件。保留历史输入，另存可核查的价格和卖出日修订。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd

from . import actions, catalog_source as cs, exits, nominal, nested, past_actions
from .common import init, digest, dump, table
from ..settings import require

DIR = cs.DIR.parent / "settlement"


def observed(event, sale, spec, book, hold):
    t, j, k, w = (int(v) for v in event)
    seq = exits.sequence(t, j, k, w, book.state, hold)
    trigger, why = exits.decide(spec, t + 1, *seq, book.state[9][t, j], book.state[12])
    details = book.settled
    first, kind, ratio, to = details.events[j]
    if kind == "换股":
        require(
            why > 0
            and sale > trigger >= t + 1
            and sale >= first
            and details.sale[sale, j]
            and not np.any(details.sale[trigger + 1 : sale, j]),
            "换股待卖顺序或成交价错误",
        )
    else:
        require(
            sale == first
            and not np.any(details.sale[min(sale, trigger + 1) : sale, j]),
            "退市结算前已有可成交开盘",
        )
    cost = details.opening[t + 1, j]
    value = details.opening[sale, j]
    require(
        cost > 0
        and np.isfinite(value)
        and (value > 0 or (value == 0 and kind == "无法变现")),
        "结算单位错误",
    )
    return trigger, why, value / cost - 1


def audit(early):
    stage = "past" if early else "recent"
    base = cs.DIR / stage
    target = DIR / stage
    target.mkdir(parents=True, exist_ok=True)
    with np.load(nested.read(base, "events.npz")) as f:
        days, codes, events = (f[k] for k in ["days", "codes", "events"])
    old = np.load(nested.read(base, "sales.npy"), mmap_mode="r")
    with nominal.data(early) as b:
        a = b.a
        p = a.p
        begin = a.begin
        require(
            np.array_equal(days, b.dates) and np.array_equal(codes, p.codes),
            "日历或列变更",
        )
        book = exits.arrays(a)
        details = book.settled
        ex = exits.grid()
        require(
            np.array_equal(
                exits.spec_array(ex),
                exits.spec_array(pd.read_csv(nested.read(base, "exits.csv"))),
            ),
            "退出规则变更",
        )
        specs = exits.spec_array(ex)
        hold = int(specs[:, 0].max())
        info = details.log
        swap = (
            info.loc[info.kind.eq("换股"), "j"].to_numpy(int)
            if early
            else np.array([], int)
        )
        if early:
            require(set(codes[swap]) == set(past_actions.SWAPS), "换股覆盖异常")
        opening = details.opening[begin : a.stop]
        mark = details.mark[begin : a.stop]
        check = np.ones(len(codes), bool)
        check[swap] = False
        for x, y in ((opening, b.opening), (mark, b.mark)):
            require(
                np.array_equal(x[:, check], y[:, check], equal_nan=True),
                "修订波及其他证券",
            )
        zero = np.full(len(codes), len(days), np.int32)
        ids = []
        revised = []
        records = []
        for row in info.itertuples():
            j = row.j
            d = p.pos[row.delist] - begin
            if row.kind == "无法变现":
                zero[j] = d
            i = np.flatnonzero(events[:, 1] == j)
            if not len(i):
                continue
            done = exits.dates(events[i], specs, book.state) - begin
            previous = old[i]
            different = done != previous
            require(
                not np.any((previous < d) & different)
                and not np.any((done < d) & different),
                "退市前退出受后续事件干扰",
            )
            if j not in swap:
                require(not different.any(), "非修订品种退出变化")
            if different.any():
                changed = np.any(different, axis=1)
                ids.extend(i[changed])
                revised.extend(done[changed])
            for idx, k in zip(*np.where(done >= d)):
                t = int(i[idx])
                sale = int(done[idx, k])
                require(sale < len(days), "跨期未平仓需单独核算")
                sig, reason, gain = observed(
                    events[t], sale + begin, specs[k], book, hold
                )
                records.append(
                    dict(
                        event=t,
                        rule=int(k),
                        code=row.code,
                        target=row.target,
                        settlement=row.kind,
                        day=days[events[t, 0] - begin],
                        entry=days[events[t, 0] + 1 - begin],
                        trigger=p.days[sig] if reason else "",
                        reason=int(reason),
                        delist=row.delist,
                        first=row.earliest,
                        original=days[previous[idx, k]],
                        sold=days[sale],
                        net=gain,
                        changed=bool(different[idx, k]),
                    )
                )
        ids = np.array(ids, dtype=np.int32)
        revised = np.array(revised, dtype=np.int16).reshape(len(ids), len(specs))
        log = pd.DataFrame(records)
        table(target / "positions.csv", log)
        table(target / "history.csv", info)
        np.savez_compressed(
            target / "update.npz",
            events=ids,
            sales=revised,
            old=old[ids],
            days=days,
            codes=codes,
            zero=zero,
            swap=swap,
            opening=opening[:, swap],
            mark=mark[:, swap],
        )
        dump(
            target / "audit.json",
            dict(
                early=early,
                source=digest(base / "audit.json"),
                affected=len(ids),
                pairs=len(records),
                amended=int(log.changed.sum()),
                crossed=log.event.nunique(),
                issuers=log.code.nunique(),
                generator=digest(__file__),
                terms=digest(past_actions.__file__),
                action=digest(actions.__file__),
                files={
                    k: digest(target / k)
                    for k in ["update.npz", "positions.csv", "history.csv"]
                },
            ),
        )
        print(stage, len(log), len(ids), int(log.changed.sum()), flush=True)
        print(
            log.groupby(["code", "target", "settlement", "sold"], dropna=False)
            .agg(
                cases=("event", "nunique"),
                pairs=("rule", "size"),
                worst=("net", "min"),
                best=("net", "max"),
            )
            .round(5)
            .to_string(),
            flush=True,
        )


def refresh(z, codes, stage):
    folder = DIR / stage
    with np.load(nested.read(folder, "update.npz")) as f:
        rev = SimpleNamespace(**{k: f[k] for k in f.files})
    require(
        np.array_equal(z.days, rev.days) and np.array_equal(codes, rev.codes),
        "修订参照不符",
    )
    z.zero = rev.zero
    if len(rev.swap):
        z.opening = z.opening.copy()
        z.mark = z.mark.copy()
        z.opening[:, rev.swap] = rev.opening
        z.mark[:, rev.swap] = rev.mark
        _, i, j = np.intersect1d(
            z.events, rev.events, assume_unique=True, return_indices=True
        )
        require(
            np.array_equal(z.sales[i], rev.old[j])
            or np.array_equal(z.sales[i], rev.sales[j]),
            "原退出数据不符",
        )
        z.sales[i] = rev.sales[j]
    return z


def main():
    init()
    for early in (True, False):
        audit(early)


if __name__ == "__main__":
    main()
