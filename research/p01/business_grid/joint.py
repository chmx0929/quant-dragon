"""把个股八维门槛与所有角色、价格、退出条件作整体笛卡尔积。"""

from time import perf_counter

import numpy as np
import pandas as pd

from . import design, events, kernel, search
from .cuda_driver import Device
from .settings import check, require


class Runner:
    def __init__(self, dev, comp, weights, maxbatch=4096, threads=256):
        paths, dates, ids, curves, begin, stop, cuts = comp
        self.dev = dev
        self.threads = threads
        self.batch = maxbatch
        self.days = stop - begin + 1
        self.m = ids.shape[1]
        require(self.days <= 1536, "共享日期表过长")
        self.path = dev.alloc(maxbatch * self.days * 2)
        self.out = dev.alloc(maxbatch * 13 * 8)
        last = np.full(len(curves), -1, np.int32)
        last[ids] = dates - begin
        require((last >= 0).all(), "未填表")
        self.args = [
            dev.put(arr) for arr in (ids, curves, last, weights.astype(np.int32))
        ]
        self.cuts = cuts - begin

    def evaluate(self, paths):
        dev = self.dev
        result = np.empty((len(paths), 13))
        for i in range(0, len(paths), self.batch):
            block = paths[i : i + self.batch].astype(np.int16, copy=False)
            dev.put(block, self.path)
            dev.run(
                "replay",
                (len(block), 1, 1),
                (self.threads, 1, 1),
                self.path,
                *self.args,
                self.out,
                len(block),
                self.m,
                self.days,
                *self.cuts,
            )
            dev.get(result[i : i + len(block)], self.out)
        return result


def bench():
    check()
    dev = Device()
    a = events.assets()
    events.with_book(a, "base")
    x = events.tape(a, "replace")
    b, s = design.grid("strategy")
    comp, bid, binv, sid, sinv = kernel.compress(x, b, s)
    for threads in (128, 256, 512):
        runner = Runner(dev, comp, np.bincount(sinv), maxbatch=2048, threads=threads)
        tic = perf_counter()
        result = runner.evaluate(comp[0][:8192])
        print(
            "threads",
            threads,
            round(8192 * len(sid) / (perf_counter() - tic) / 1e6, 2),
            "M/s",
            flush=True,
        )
        dev.release()
    runner = Runner(dev, comp, np.bincount(sinv))
    tic = perf_counter()
    result = runner.evaluate(comp[0])
    print("sweep", round(perf_counter() - tic, 2), flush=True)
    dev.close()
    folder = search.GRID / "strategy_base_replace"
    expected = pd.read_csv(folder / "winners.csv").set_index("choice")
    for k, name in enumerate(search.NAMES):
        ib = int(result[:, k * 2].argmax())
        highest = result[ib, k * 2]
        if name == "balanced":
            highest = np.log(highest)
        isell = int(result[ib, k * 2 + 1])
        print(name, highest, bid[ib], sid[isell], flush=True)
        require(
            abs(expected.loc[name, "score"] - highest) < 1e-9
            and bid[ib] == expected.loc[name, "buy_id"]
            and sid[isell] == expected.loc[name, "sell_id"],
            "GPU排序不符",
        )
    counts = result[:, 10:].T @ np.bincount(binv)
    print(counts)
    import json

    saved = json.loads((folder / "done.json").read_bytes())
    require(
        counts.tolist() == [saved[k] for k in ("dominant", "training", "better")],
        "GPU统计不符",
    )


if __name__ == "__main__":
    bench()
