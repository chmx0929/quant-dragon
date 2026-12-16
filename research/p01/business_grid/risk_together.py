"""按当日公告和早一日两种截止重选参数。可入池的完整有序信号相同才共用一次计算。"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import numpy as np

from . import by_strategy as ds, design, events, full_cross as fc, kernel
from . import risk_cross, risk_view, search, summarize
from .attribution import CORE
from .settings import check, require


def same_observations(x, y):
    # 风险门只排除候选。日历、行情与单仓参数必须相同。
    require(
        x.a is y.a and x.mode == y.mode and x.stock and y.stock, "风险场景基础面不一致"
    )
    common = x.df.index.intersection(y.df.index, sort=False)
    li, ri = x.df.index.get_indexer(common), y.df.index.get_indexer(common)
    require(x.df.loc[common].equals(y.df.loc[common]), "共同信号行情不同")
    for name in ("signals", "flags", "ordinary", "rel"):
        require(
            np.array_equal(getattr(x, name)[li], getattr(y, name)[ri]),
            "日线标志不同 " + name,
        )
    for ix, axis in [(1, 0), (3, 1), (4, 2), (5, 0), (6, 0), (8, 0)]:
        a = np.take(x.buy_args[ix], li, axis=axis)
        b = np.take(y.buy_args[ix], ri, axis=axis)
        require(np.array_equal(a, b, equal_nan=True), "拟单观测有差异")
    for z in range(4):
        order = x.df.index[x.buy_args[2][z]]
        r = y.df.index[y.buy_args[2][z]]
        require(
            order[order.isin(common)].equals(r[r.isin(common)]), "风险门改变原有排序"
        )
    return common


def shared(x, y):
    common = same_observations(x, y)
    a = x.buy_args[8][~x.df.index.isin(common)]
    b = y.buy_args[8][~y.df.index.isin(common)]
    different = np.concatenate((a, b))
    return np.asarray(
        [not np.any(fc.eligible(different, params)) for params in fc.STOCKS]
    )


class Branch:
    def __init__(self, a, mode, scenario, dev, b, s, limit):
        self.scenario = scenario
        self.mode = mode
        with risk_cross.run_scope(scenario) as root:
            self.folder = (
                root / "by_strategy" / (("joint_check_" if limit else "") + mode)
            )
            self.folder.mkdir(exist_ok=True, parents=True)
            self.base = root
            self.x = events.tape(a, mode, stock=True)
        self.b, self.s = b, s
        self.remap, self.sid, self.w, self.comp = fc.catalog(self.x, s)
        eids = np.flatnonzero(self.remap[:-1] >= 0).astype(np.int32)
        dates = kernel.end_dates(s, eids, events.exit_args(self.x))
        _, sid, inv = kernel.unique_rows([dates])
        require(
            np.array_equal(sid, self.sid) and np.array_equal(np.bincount(inv), self.w),
            "退出映射不一致",
        )
        self.runner = ds.ByStrategy(dev, self.comp, self.w, b, s, inv)
        digest = sha256(fc.grid_hash(self.x, b, s).encode())
        for file in (
            Path(__file__),
            Path(ds.__file__),
            Path(ds.__file__).with_name("detail.cu"),
        ):
            digest.update(file.read_bytes())
        for z in (self.remap, self.sid, self.w, inv, *self.comp[1:4], self.comp[-1]):
            digest.update(z.tobytes())
        self.version = digest.hexdigest()
        self.records = []
        self.cumulative = ds.empty()
        self.parts = []

    def run(self, ident, paths, verify):
        nxt, bid, weight, inv = paths
        res = self.runner.evaluate(nxt, inv)
        record = fc.summarize(
            ident, res, bid, self.sid, weight, len(self.b) * len(self.s)
        )
        self.runner.verify(record)
        if verify:
            fc.verify_reference(res, (nxt, *self.comp[1:]), bid, self.sid, self.w)
        if ident == fc.DEFAULT:
            with patch.object(search, "GRID", self.base):
                require(ds.verify_control(self.mode, record), "单独 CPU 网格对照缺失")
            ds.save_part(
                self.folder / "default.npz",
                self.version,
                [record],
                dict(
                    score=self.runner.scores,
                    buy=self.runner.buy,
                    sell=self.runner.sell,
                    stock=np.where(self.runner.buy >= 0, ident, -1),
                    counts=self.runner.counts,
                ),
            )
        return record

    def finish(self, order, elapsed):
        require([r["stock_id"] for r in self.records] == order, "风险网格未完整覆盖")
        counts = self.cumulative["counts"].sum(axis=(0, 1))
        require(
            np.array_equal(
                counts, np.array([r["counts"] for r in self.records]).sum(axis=0)
            ),
            "风险统计错误",
        )
        meta = dict(
            mode=self.mode,
            version=self.version,
            scenario=self.scenario,
            parts=self.parts,
            stocks=len(order),
            grid=[len(self.b), len(self.s)],
            families=ds.DIMS,
            total=sum(r["total"] for r in self.records),
            evaluated=sum(r["evaluated"] for r in self.records),
            shared=sum(int(r["reused"]) for r in self.records),
            counts=counts.tolist(),
            time=elapsed,
        )
        (self.folder / "leaders.jsonl").write_text(
            "".join(json.dumps(row, allow_nan=False) + "\n" for row in self.records),
            encoding="utf8",
        )
        (self.folder / "summary.json").write_text(
            json.dumps(meta, indent=2), encoding="utf8"
        )


def copy_verified(x, y):
    for u, v in zip(x.runner.arrays, y.runner.arrays, strict=True):
        require(np.array_equal(u, v), "两侧风险入池相同但计算不符")


def both(a, dev, mode, b, s, limit):
    tic = perf_counter()
    left, right = [
        Branch(a, mode, key, dev, b, s, limit) for key in risk_view.SCENARIOS
    ]
    same = shared(left.x, right.x)
    order = [fc.DEFAULT, *[i for i in range(len(fc.STOCKS)) if i != fc.DEFAULT]]
    if limit:
        prefix = [
            fc.DEFAULT,
            int(np.flatnonzero(same)[0]),
            int(np.flatnonzero(~same)[0]),
        ]
        order = list(dict.fromkeys([*prefix, *order]))[:limit]
    print(mode, len(order), "identical", int(same.sum()), flush=True)
    branches = (left, right)
    right.version = sha256(
        (right.version + left.version).encode() + same.tobytes()
    ).hexdigest()

    def paths(i, verify):
        load_both = verify or not same[i] or i == fc.DEFAULT
        return [
            ds.paths(branch.x, b, fc.STOCKS[i], branch.remap)
            for branch in branches[: 2 if load_both else 1]
        ]

    with ThreadPoolExecutor(max_workers=1) as pool:
        for off in range(0, len(order), ds.CHUNK):
            name = f"part_{off:04d}.npz"
            current = order[off : off + ds.CHUNK]
            if not limit and all((q.folder / name).is_file() for q in branches):
                entries = [ds.read_part(q.folder / name, q.version) for q in branches]
            else:
                entries = [([], ds.empty()), ([], ds.empty())]
                future = pool.submit(paths, current[0], True)
                for k, i in enumerate(current):
                    prepared = future.result()
                    if k + 1 < len(current):
                        future = pool.submit(
                            paths, current[k + 1], k + 2 == len(current)
                        )
                    verify = k in (0, len(current) - 1)
                    first = left.run(i, prepared[0], verify)
                    if len(prepared) == 2:
                        second = right.run(i, prepared[1], verify)
                        if same[i]:
                            copy_verified(left, right)
                        source = right
                    else:
                        require(same[i], "不可重用风险信号")
                        second = dict(first)
                        source = left
                    for row, (records, table), branch, alias in zip(
                        (first, second),
                        entries,
                        (left, source),
                        (False, len(prepared) == 1),
                        strict=True,
                    ):
                        ds.collect(
                            table,
                            branch.runner.scores,
                            branch.runner.buy,
                            branch.runner.sell,
                            i,
                            branch.runner.counts,
                        )
                        records.append(dict(row, reused=alias))
                for branch, (rows, table) in zip(branches, entries, strict=True):
                    ds.save_part(branch.folder / name, branch.version, rows, table)
            for branch, (rows, table) in zip(branches, entries, strict=True):
                require([r["stock_id"] for r in rows] == current, "风险断点坐标不符")
                ds.collect(branch.cumulative, **table)
                branch.records.extend(rows)
                branch.parts.append(name)
            print(
                mode,
                len(left.records),
                len(order),
                [
                    round(float(q.cumulative["score"][:, :, 0].max()), 5)
                    for q in branches
                ],
                round(perf_counter() - tic, 2),
                flush=True,
            )
    for branch in branches:
        branch.finish(order, perf_counter() - tic)
    dev.release()
    if not limit:
        for q in branches:
            with risk_cross.run_scope(q.scenario):
                summarize.extract(a, mode)


def main():
    args = argparse.ArgumentParser()
    args.add_argument(
        "--modes", nargs="+", choices=CORE, default=("joint_fin", "online", "joint")
    )
    args.add_argument("--limit", type=int, default=0)
    opt = args.parse_args()
    check()
    a = events.assets()
    events.with_book(a, "base")
    b, s = design.grid("strategy")
    dev = ds.StrategyDevice()
    try:
        for mode in opt.modes:
            both(a, dev, mode, b, s, opt.limit)
    finally:
        dev.close()
    if not opt.limit:
        for scenario in risk_view.SCENARIOS:
            with risk_cross.run_scope(scenario) as root:
                risk_cross.collect(root, opt.modes)


if __name__ == "__main__":
    main()
