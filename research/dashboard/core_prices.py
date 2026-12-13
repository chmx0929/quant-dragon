"""只读核心角色试验锁定的原价和复权因子。核对成交，并保留逐日现金和在途委托。"""

import numpy as np

from .model import ROOT, close, digest, load_json

ACCOUNT_FIELDS = (
    "cash",
    "marked",
    "positions",
    "orders",
    "sells_pending",
    "buys",
    "sells",
    "blocked_buys",
    "blocked_sells",
)


class Quotes:
    def __init__(self, directory):
        self.panel = directory + "/prices.npz"
        self.source = directory + "/prices.json"
        if digest(self.panel) != load_json(self.source)["npz_sha256"]:
            raise ValueError("核心角色价格矩阵与原研究签名不符")
        with np.load(ROOT / self.panel, allow_pickle=False) as z:
            self.days = {d: i for i, d in enumerate(z["days"])}
            self.codes = {c: i for i, c in enumerate(z["codes"])}
            self.open = z["open"]
            self.close = z["close"]
            self.factor = z["factor"]

    def verify_fill(self, t):
        j = self.codes[t["code"]]
        a = self.days[t["entry"]]
        if self.days[t["signal"]] + 1 != a:
            raise ValueError("核心角色入场不是信号的下一交易日")
        close(self.open[a, j], t["open"], "核心角色原价", 1e-8)
        close(self.factor[a, j], t["factor"], "核心角色入场因子", 1e-8)
        start = self.open[a, j] * self.factor[a, j]
        b = self.days[t["asof"]]
        sold = None
        if t["exit"]:
            if t["asof"] != t["exit"] or self.days[t["exit_signal"]] >= b:
                raise ValueError("核心角色退出信号与成交日期错误")
            sold = float(self.open[b, j])
            at = sold
        else:
            while b > a and not np.isfinite(self.close[b, j]):
                b -= 1
            at = self.close[b, j]
        if min(at, self.factor[b, j], start) <= 0:
            raise ValueError("价格或复权因子无效")
        close(
            (at * self.factor[b, j] / start - 1) * 100,
            t["ret"],
            "核心角色逐笔复权收益",
            1e-7,
        )
        return sold, float(self.factor[b, j] / self.factor[a, j])


def inventory(nav, fills):
    """逐日股数采用股票只数。以入场日加仓，退出日开盘减仓。"""
    changes = {r["date"]: [0, 0] for r in nav}
    for t in fills:
        changes[t["entry"]][0] += 1
        if t["exit"]:
            changes[t["exit"]][1] += 1
    pos = 0
    rows = []
    for row in nav:
        buys, sells = changes[row["date"]]
        pos += buys - sells
        for name, x in (("buys", buys), ("sells", sells), ("positions", pos)):
            close(x, row[name], "核心角色逐日持仓 " + row["date"])
        rows.append([float(row[k]) for k in ACCOUNT_FIELDS])
    return rows
