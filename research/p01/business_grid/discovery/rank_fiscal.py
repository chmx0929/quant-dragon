"""辨识证据通道。财务分项和同行分项独立于公司互动及第三方名单。"""

import argparse
import json
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    alignment as al,
    bank,
    blend_grid as bg,
    confirm_menu as cm,
    earnings,
    lagged,
    month_links as ml,
    nested,
    period_bank as pb,
    rank_changes as rc,
    rank_focus as rf,
    rank_proof as rp,
    rank_sources as src,
    rotate,
    specific_backtest as sb,
    universal_links as ul,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = rf.DIR.parent / "fiscal"


def details(z, p):
    source = earnings.DIR / "receipts.parquet"
    require(
        json.loads((earnings.DIR / "summary.json").read_bytes())["sha256"]
        == digest(source),
        "财报证据变化",
    )
    records = pd.read_parquet(source)
    ledger = records[records.valid].set_index("id")
    first = z["proof"].to_numpy() // 4
    known = first > 0
    ratio = np.zeros(len(z))
    lead = np.zeros(len(z), bool)
    actual = ledger.loc[first[known]]
    stamps = np.array(p.days)[z.t.to_numpy()[known]]
    require(
        (actual.announced.to_numpy() < stamps).all()
        and (actual.actual_date.to_numpy() < stamps).all()
        and np.array_equal(actual.k, z.k.to_numpy()[known])
        and np.array_equal(actual.code, np.array(p.codes)[z.j.to_numpy()[known]]),
        "公司、日期或编号变化",
    )
    ratio[known] = actual.ratio
    direct = z.ranked.eq(1).to_numpy()
    require(
        np.array_equal(known & (ratio >= 0.10), z.proof.to_numpy() % 4 == 3),
        "主营口径不符",
    )
    # 规模排名包含本来因分项占比超过 10% 而已被接受的公司。
    for _, chunk in ledger.groupby("period"):
        items = np.flatnonzero(known & np.isin(first, chunk.index))
        days = np.array(p.days)[z.t.to_numpy()[items]]
        timeline = np.sort(chunk.announced.unique())
        cutoff = np.searchsorted(timeline, days, side="left")
        ordered = chunk.sort_values(
            ["k", "bz_sales", "code"], ascending=[True, False, True]
        )
        for n in np.unique(cutoff):
            ix = items[cutoff == n]
            earlier = ordered[ordered.announced <= timeline[n - 1]]
            group = earlier.groupby("k")
            ranks = group.cumcount()
            size = group.k.transform("size")
            leaders = earlier.index[(size >= 5) & (ranks < 3) & (10 * ranks < size)]
            lead[ix] = np.isin(first[ix], leaders)
    require(np.array_equal(direct, (ratio >= 0.1) | lead), "独立财报排名与原标记不同")
    return ratio, lead


def possibilities(z, q, p):
    yield from cm.signals(z, None, q, "original")
    values, top = details(z, p)
    direct = z.ranked.eq(1)
    good = z.clear.eq(1)
    for level in (0.1, 0.2, 0.3, 0.5):
        high = values >= level
        name = str(round(level * 100))
        yield "收入至少" + name, high, None
        if level > 0.1:
            yield "收入或龙头" + name, high | top, None
            yield "同群优先收入或龙头" + name, good | high | top, None
    yield "自身财报且强群", direct & good, None
    yield "收入且高相关财报同伴", direct & z.sources.ge(1), None
    yield "收入且两名高相关财报同伴", direct & z.sources.ge(2), None
    yield "收入或高相关财报同伴", direct | z.sources.ge(1), None
    yield "收入或两名高相关财报同伴", direct | z.sources.ge(2), None
    yield (
        "收入或指数拟合且两名高相关财报同伴",
        direct | (z.viafit.eq(1) & z.sources.ge(2)),
        None,
    )
    yield "收入或强联动且自身指数匹配", direct | z.viafit.eq(1), None
    yield "收入或第二同伴相关至少045", direct | z.rho2.ge(0.45), None
    yield (
        "收入或同伴相关至少05且去行业",
        direct | (z.partial.ge(0.15) & z.rho2.ge(0.5)),
        None,
    )
    yield "强群且优先有证", good, direct | z.sources.ge(1)
    yield "仅强群", good, None
    yield "规模与同伴", top & z.supports.ge(1), None


def prepare():
    tic = perf_counter()
    with bg.active("lagged"):
        b = bank.restore("technical")
        q = ul.get()
        (z,) = ul.read(q, False)
        order = al.order(z)
        risk = {i: pb.exclusion(b, i)[1] for i in (1, 2, 3)}
        original = src.get("layers", 0)[1]
        records = []
        with lagged.alternate(b.a):
            for i, (label, keep, priority) in enumerate(possibilities(z, q, b.a.p)):
                folder = DIR / "scenarios" / str(i)
                file = folder / "series.npz"
                stamp = folder / "audit.json"
                folder.mkdir(exist_ok=True, parents=True)
                link = rotate.choose_links(z, order, keep, priority, len(q))
                if i < 17:
                    previous, ranks, data = ml.context(cm.folder("original"), 1, i)
                    require(
                        previous == label and np.array_equal(ranks, link),
                        "早期财报对照变化",
                    )
                if stamp.is_file():
                    info = json.loads(stamp.read_bytes())
                    require(
                        info["label"] == label
                        and digest(file) == info["files"][file.name]
                        and np.array_equal(
                            link, np.load(nested.read(folder, "links.npy"))
                        ),
                        "归属策略改变",
                    )
                    records.append(info["row"])
                    continue
                selected, changed = cm.maplabels(q, z, link)
                with sb.prepared(b, selected, risk, original if not i else None) as (
                    child,
                    all0,
                    positions,
                ):
                    if i < 17:
                        require(
                            np.array_equal(data["picks"], positions[0][0])
                            and np.array_equal(data["sold"], positions[0][1]),
                            "初始风险口径没有复现",
                        )
                    report = dict(
                        trial=i,
                        label=label,
                        count=len(selected),
                        changed=changed,
                        direct=int(selected.ranked.sum()),
                        signals=int((child.picks >= 0).sum()),
                        days=int((child.picks >= 0).any(axis=0).sum()),
                        sha=src.checksum(positions),
                    )
                    np.savez_compressed(
                        file,
                        picks=np.stack([pair[0] for pair in positions]),
                        sold=np.stack([pair[1] for pair in positions]),
                    )
                    np.save(folder / "links.npy", link)
                    dump(
                        stamp,
                        dict(
                            label=label,
                            row=report,
                            files={
                                x: digest(folder / x)
                                for x in ("series.npz", "links.npy")
                            },
                        ),
                    )
                    records.append(report)
                print(
                    i, label, len(selected), round(perf_counter() - tic, 2), flush=True
                )
        data = pd.DataFrame(records)
        table(DIR / "scenarios/list.csv", data)
        dump(
            DIR / "scenarios/audit.json",
            dict(
                files={"list.csv": digest(DIR / "scenarios/list.csv")}, rows=len(data)
            ),
        )


def compare():
    tic = perf_counter()
    core = rc.assets()
    from ..peers import load_panel

    p = load_panel()[0]
    codes = np.array(p.codes)
    del p
    cal = rp.clock()
    base = pd.read_csv(nested.read(rf.DIR, "comparison.csv"))
    index = pd.read_csv(nested.read(DIR / "scenarios", "list.csv"))
    stats = []
    for row in index.itertuples():
        inp = DIR / "scenarios" / str(row.trial)
        dest = DIR / "evaluation" / str(row.trial)
        if not (dest / "audit.json").is_file():
            with np.load(nested.read(inp, "series.npz")) as z:
                positions = list(zip(z["picks"], z["sold"], strict=True))
            require(row.sha == src.checksum(positions), "原始排序有变")
            changes, table0, orders, plans = rc.evaluate(
                core, positions, cal, base, row.trial == 0, codes
            )
            table(dest / "performance.csv", table0)
            table(dest / "ledger.parquet", orders)
            table(dest / "ballot.csv", changes)
            np.savez_compressed(dest / "signals.npz", plans=plans, days=core.present[0])
            dump(
                dest / "audit.json",
                dict(
                    sha=row.sha,
                    files={
                        p: digest(dest / p)
                        for p in (
                            "performance.csv",
                            "ledger.parquet",
                            "ballot.csv",
                            "signals.npz",
                        )
                    },
                ),
            )
        else:
            require(
                json.loads((dest / "audit.json").read_bytes())["sha"] == row.sha,
                "输入变化",
            )
            table0 = pd.read_csv(nested.read(dest, "performance.csv"))
        stats.append(table0.assign(trial=row.trial, label=row.label))
        print(row.trial, row.label, round(perf_counter() - tic, 1), flush=True)
    table(DIR / "comparison.csv", pd.concat(stats, ignore_index=True))
    dump(
        DIR / "audit.json",
        dict(files={"comparison.csv": digest(DIR / "comparison.csv")}),
    )


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["prepare", "compare"])
    if cli.parse_args().task == "prepare":
        prepare()
    else:
        compare()


if __name__ == "__main__":
    main()
