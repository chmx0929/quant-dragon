"""同参数配对时，按四个年末分别保留只看前缀的赢家，并以 CPU 复核。"""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import by_strategy as ds, full_cross as fc, kernel, replay, walk
from .settings import SIDE, require

YEARS = tuple(range(2023, 2027))
MINIMUM = np.array([(40 * (y - 2022) + 2) // 3 for y in YEARS])


def choose(block, first, sid):
    """每个买方的跨卖方极值先按分数降序，再按买方和卖方原始编号。"""
    answer = np.full((4, 3), -1.0, float)
    for y in range(4):
        scores = block[:, y, 0]
        peak = scores.max()
        if peak < 0:
            require(np.all(block[:, y] == -1.0), "无资格行应返回哨兵")
            continue
        match = np.flatnonzero(scores == peak)
        i = match[np.argmin(first[match])]
        key = int(block[i, y, 1])
        require(
            0 <= key < len(sid) and np.isfinite(peak) and peak > 0, "无效卖点或净值"
        )
        answer[y] = [peak, first[i], sid[key]]
    return answer


def cpu_yearly(sample, comp, curves, cuts):
    # 相同真实买入和出售时刻，使用不同截止日重算，未跨段部分只会读取当时的权益。
    _, dates, ids, late, begin, stop, second = comp
    scores = []
    for data, ends in [(curves, cuts), (late, second)]:
        v = kernel.batch(sample, dates, ids, data, begin, stop, ends)
        scores.append((v[:, :, 2], v[:, :, 6]))
        scores.append((v[:, :, 3], v[:, :, 6] + v[:, :, 8]))
    out = np.full((len(sample), 4, 2), -1.0, float)
    for y, ((v, n), least) in enumerate(zip(scores, MINIMUM, strict=True)):
        z = np.where(n >= least, v, -1.0)
        k = z.argmax(axis=1)
        q = z[np.arange(len(k)), k]
        out[:, y, 0] = q
        out[:, y, 1] = np.where(q > 0, k, -1)
    return out


class Selector:
    def __init__(self, branch, live, sid, digest):
        device = branch.device
        a = branch.x.a
        self.mode = branch.x.mode
        self.sid = sid
        self.comp = branch.comp
        _, dates, ids, _, begin, stop, _ = branch.comp
        self.cuts = np.array(
            [
                next(i for i in range(begin, stop) if a.p.days[i][:4] == str(y)) - 1
                for y in YEARS[:2]
            ],
            np.int32,
        )
        idx, self.curves = kernel.table(
            dates,
            live,
            branch.x.signals,
            a.p.mark,
            a.p.aopen,
            SIDE,
            stop,
            self.cuts,
            begin,
        )
        require(np.array_equal(idx, ids), "年度持仓映射不符")
        self.host = np.empty((len(branch.buys), 4, 2), float)
        data = np.ascontiguousarray(self.curves[:, 4:])
        self.buffer = device.alloc(self.host.nbytes)
        self.args = (device.put(data), self.buffer, *(self.cuts - begin))
        digest.update(data.tobytes())
        digest.update(self.cuts.tobytes())
        digest.update(Path(__file__).read_bytes())
        self.reference = pd.read_csv(walk.ROOT / "standard" / "training.csv")
        self.reference = self.reference[
            self.reference["mode"] == self.mode
        ].sort_values("test_year")
        require(
            self.reference.test_year.tolist() == list(YEARS)
            and np.array_equal(self.reference.threshold, MINIMUM),
            "年度条件不同",
        )

    def read(self, device, ident, item, verify):
        paths, inv, first = item
        values = self.host[: len(first)]
        device.get(values, self.buffer)
        result = choose(values, first, self.sid)
        if ident == fc.DEFAULT:
            reference = self.reference[["train", "buy_id", "sell_id"]]
            require(
                np.allclose(reference, result, atol=1.0e-9, rtol=0),
                f"年度选择与默认网格不符 {self.mode} {result} {reference}",
            )
            print("annual", self.mode, np.round(result[:, 0], 6), flush=True)
        if verify:
            positions = np.unique(
                [
                    0,
                    len(first) // 2,
                    len(first) - 1,
                    *[inv[int(b)] for b in result[:, 1] if b >= 0],
                ]
            )
            checked = cpu_yearly(paths[positions], self.comp, self.curves, self.cuts)
            require(
                np.allclose(values[positions], checked, atol=1.0e-9, rtol=0),
                "年度卖点抽查不符",
            )
        return result


def profile(results, names, root):
    """每套个股条件的 2024 年末极值与独立主扫描逐行核对。"""
    rows = []
    for z, mode in enumerate(names):
        raw = (
            (ds.LAYERS / mode / "leaders.jsonl").read_text(encoding="utf8").splitlines()
        )
        reference = {q["stock_id"]: q["train"] for q in map(json.loads, raw)}
        require(len(reference) == len(fc.STOCKS), "主网格尚未闭合")
        for i in range(len(fc.STOCKS)):
            expected = reference[i] or [-1.0, -1.0, -1.0]
            require(
                np.allclose(expected, results[z, i, 2], rtol=0, atol=1.0e-9),
                f"主网格前段选择不同 {mode} {i}",
            )
            for y, year in enumerate(YEARS):
                nav, b, s = results[z, i, y]
                if nav < 0:
                    continue
                rows.append(
                    dict(
                        mode=mode,
                        test_year=year,
                        threshold=int(MINIMUM[y]),
                        stock_id=i,
                        buy_id=int(b),
                        sell_id=int(s),
                        train=nav,
                    )
                )
    data = pd.DataFrame(rows)
    best = data.sort_values(
        ["mode", "test_year", "train", "stock_id", "buy_id", "sell_id"],
        ascending=[True, True, False, True, True, True],
    ).drop_duplicates(["mode", "test_year"])
    require(len(best) == len(YEARS) * len(names), "没有年度赢家")
    replay.persist(root, "annual_by_stock", data)
    replay.persist(root, "annual_best", best)
    return best
