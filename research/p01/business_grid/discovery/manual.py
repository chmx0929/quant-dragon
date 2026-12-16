"""逐个交易日的独立复算。不会读取 GPU 路径压缩、细粒度交易表或任何未来退出日。"""

from decimal import Decimal, ROUND_CEILING
from dataclasses import dataclass
from types import SimpleNamespace
import numpy as np
import pandas as pd

from research.p01.verify_online import PRICE
from ..settings import OUT, COST, require
from . import recipes, exits, actions, sweep, independent, metrics
from .common import ROOT, digest
import json


@dataclass(frozen=True)
class Rule:
    entry: int
    market: int
    cap: int
    sell: int

    @classmethod
    def from_row(cls, row):
        return cls(*(int(getattr(row, x)) for x in ("entry", "market", "cap", "sell")))


def accepted(p, d, j, buy, gap=300):
    op = p.open[d, j]
    hi = p.ceiling[d, j]
    lo = p.floor[d, j]
    if p.halted[d, j] or not p.bounded[d, j] or not (0.0 < lo <= op <= hi < 99999):
        return False
    if not buy:
        return op > lo
    if (
        not p.valid[d, j]
        or not p.seasoned[d, j]
        or op >= hi
        or not p.pre_close[d, j] > 0
    ):
        return False
    reference = Decimal(str(p.pre_close[d, j]))
    limit = (reference * (Decimal(10000 + int(gap)) / 10000)).quantize(
        Decimal("0.01"), rounding=ROUND_CEILING
    )
    return Decimal(str(op)) < limit


class Account:
    def __init__(self, a):
        self.a = a
        self.p = a.p
        self.peer = independent.Peer(a.p, a.waves)
        self.index = np.load(OUT / "concept_close.npy", mmap_mode="r")
        self.names = pd.read_csv(OUT / "concepts.csv").sort_values("k").name.tolist()
        self.sells = list(exits.grid().itertuples(index=False))
        with np.load(PRICE) as data:
            self.low = data["low"]
        self.labels, self.gates = recipes.markets(a.market)
        self.market = {x.t: x for x in a.market.itertuples()}
        self.events = {}
        p = a.p
        for code in (*actions.SWAPS, *actions.CASH):
            j = p.col[code]
            if not p.delisted[a.stop - 1, j]:
                continue
            gone = int(np.argmax(p.delisted[:, j]))
            last = np.flatnonzero(p.close[:gone, j] > 0)[-1]
            if code in actions.SWAPS:
                other, date, ratio, *_ = actions.SWAPS[code]
                k = p.col[other]
                first = p.pos[date]
                self.events[j] = (
                    first,
                    k,
                    p.factor[last, j] * ratio / p.factor[first, k],
                )
            else:
                self.events[j] = (gone, -1, p.factor[last, j] * actions.CASH[code][0])

    def attach(self, mode, scope, kind="rules", source=None):
        root = source or sweep.query(mode, scope, kind)
        self.mode = mode
        self.scope = scope
        self.kind = kind
        self.root = ROOT / "sweeps" / scope / kind / mode
        config = json.loads((root / "status.json").read_bytes())
        require(
            config["pool"] == scope
            and config["tags"] == digest(root / "tags.npz")
            and config["sha256"] == digest(root / "selected.npy"),
            "交易计划数据已改变",
        )
        self.series = np.load(root / "selected.npy", mmap_mode="r")
        with np.load(root / "tags.npz") as z:
            self.theme = z["theme"]
            self.wave = z["wave"]
            self.quality = z["quality"]
        self.rules = pd.read_csv(root / "rules.csv")
        require(len(self.series) == len(self.rules), "缺少入口映射")
        return self

    def atr(self, t, j):
        s = np.s_[t - 13 : t + 1, j]
        ref = self.p.pre_close[s]
        x = (np.maximum(self.p.high[s], ref) - np.minimum(self.low[s], ref)) / ref * 100
        v = float(np.float32(np.mean(x)))
        return v if np.isfinite(v) else 4.0

    def companion(self, t, j, w, bits):
        if w < 0 or not bits & 257:
            return 0
        p = self.p
        group = self.a.waves[w]
        values = []
        for k, flag in zip(group.members, group.masks, strict=True):
            if k == j or not p.bounded[t, k] or not p.available[t, k]:
                continue
            if not p.suitable[group.confirmed : t + 1, k].all():
                continue
            r = p.mark[t, k] / p.mark[t - 1, k] - 1
            if np.isfinite(r):
                values.append((r, flag))
        out = 0
        if len(values) >= 3 and sum(r for r, _ in values) / len(values) <= -0.01:
            out |= 256
        for role in (4, 8):
            group_returns = [r for r, flag in values if flag & role]
            if (
                len(group_returns) >= 2
                and sum(r < -1.0e-10 for r in group_returns)
                >= 0.60 * len(group_returns)
                and np.mean(group_returns) <= -0.01 + 1.0e-10
            ):
                out |= 1
        return out

    def signals(self, d, j, k, w, bits):
        p = self.p
        quote = p.adj[d, j]
        now = self.market[d]
        result = self.companion(d, j, w, bits)
        if quote < np.mean(p.adj[d - 5 : d, j]) - 1.0e-10:
            result |= 4
        if quote < np.mean(p.adj[d - 10 : d, j]) - 1.0e-10:
            result |= 8
        if now.advance < 0.27 or now.e1 < -2.0:
            result |= 16
        if p.pct[d, j] < 0 and p.amount[d, j] > np.mean(p.amount[d - 5 : d, j]) * 1.5:
            result |= 64
        if p.close[d, j] < p.open[d, j]:
            result |= 128
        if now.e_ma5 < 0 and now.advance < 0.44:
            result |= 1024
        if p.available[d, j] and p.high[d, j] / p.close[d, j] - 1 > 0.045:
            result |= 2048
        if k >= 0:
            px = self.index[d, k]
            if px < np.mean(self.index[d - 5 : d, k]):
                result |= 2
            if (px / self.index[d - 1, k] - 1) * 100 < -1:
                result |= 32
            if (
                px < np.mean(self.index[d - 10 : d, k])
                and (px / self.index[d - 3, k] - 1) * 100 < -1
            ):
                result |= 512
        return result & bits

    def trigger(self, held, d):
        p = self.p
        r = held.exit
        j = held.j
        px = p.adj[d, j]
        if np.isfinite(px):
            held.peak = max(held.peak, px)
        ret = 100 * (px / p.aopen[held.bought, j] - 1)
        decline = 100 * (1 - px / held.peak) if held.peak > 0 else np.nan
        if r.signals:
            why = self.signals(d, j, held.k, held.w, r.signals)
            if why:
                return exits.describe(why)
        if r.take and ret >= r.take - 1.0e-10:
            return "止盈"
        if held.loss > 0 and ret <= -held.loss + 1.0e-10:
            return "止损"
        if (
            r.protect
            and self.market[d - 1].score > 95
            and p.index[d] >= np.mean(p.index[d - 7 : d])
        ):
            return ""
        if r.trail and decline >= r.trail - 1.0e-10:
            return "回撤"
        if d - held.bought + 1 >= r.hold:
            return "到期"
        return ""

    def sellable(self, d, j):
        p = self.p
        if p.delisted[d, j]:
            if j not in self.events:
                return -1, 0.0, "无法变现"
            date, k, mult = self.events[j]
            if d < date:
                return None
            if k < 0:
                return -1, mult, "行权"
            if accepted(p, d, k, False):
                return k, mult * p.aopen[d, k], "换股"
            return None
        if accepted(p, d, j, False):
            return j, p.open[d, j] * p.factor[d, j], "正常"
        return None

    def valuation(self, d, j):
        if j in self.events:
            date, k, mult = self.events[j]
            if d >= date:
                return self.p.mark[d, k] * mult if k >= 0 else mult
        if self.p.delisted[d, j] and j not in self.events:
            return 0.0
        return self.p.mark[d, j]

    def run(
        self, rule, cost=COST, begin=None, end=None, keep_misses=False, override=None
    ):
        a = self.a
        p = a.p
        begin = a.begin if begin is None else begin
        end = a.stop if end is None else end
        side = np.sqrt(1 - cost)
        held = bid = None
        prior = []
        tickets = []
        cash = 1.0
        for t in range(begin, end):
            day = p.days[t]
            bought = sold = miss = delay = 0
            if bid is not None:
                require(
                    held is None and bid.signal == t - 1, "买单未遵循空仓与日期限制"
                )
                j = bid.j
                if accepted(p, t, j, True, bid.gap):
                    held = bid
                    held.peak = 0.0
                    held.bought = t
                    held.units = cash * side / (p.open[t, j] * p.factor[t, j])
                    held.pending = False
                    spec = held.exit
                    held.loss = (
                        min(18.0, max(2.0, self.atr(t - 1, j) * spec.atr10 / 10.0))
                        if spec.atr10
                        else spec.stop
                    )
                    held.record.update(
                        entry=day,
                        buy=p.open[t, j],
                        factor=p.factor[t, j],
                        stop=held.loss,
                    )
                    tickets.append(held.record)
                    bought = 1
                    cash = 0.0
                else:
                    miss = 1
                    if keep_misses:
                        tickets.append(bid.record)
                bid = None
            if held is not None:
                j = held.j
                forced = p.delisted[t, j] and (
                    j not in self.events or self.events[j][1] < 0
                )
                if held.pending or forced:
                    sale = self.sellable(t, j)
                    if sale is None:
                        delay = 1
                    else:
                        k, px, kind = sale
                        require(t > held.bought and not bought, "出现 T+0")
                        cash = held.units * px * side
                        held.record.update(
                            exit=day,
                            sell=p.open[t, k] if k >= 0 else px / held.record["factor"],
                            target=p.codes[k] if k >= 0 else "",
                            net=cash / held.record["spent"] - 1,
                            settlement=kind,
                            days=t - held.bought,
                            wait=held.record.get("wait", 0),
                        )
                        held = None
                        sold = 1
            if held is not None:
                nav = held.units * self.valuation(t, held.j)
                if held.pending:
                    held.record["wait"] = held.record.get("wait", 0) + delay
                else:
                    why = self.trigger(held, t)
                    if why:
                        held.record.update(exit_signal=day, reason=why)
                        held.pending = True
            else:
                nav = cash
                ix = t - a.begin
                use = chosen(rule, day)
                if use is not None and cash > 0 and self.gates[use.market, ix]:
                    j = int(
                        self.series[use.entry, ix] if override is None else override[ix]
                    )
                    if j >= 0:
                        k = int(self.theme[t, j])
                        w = int(self.wave[t, j])
                        f = int(self.quality[t, j])
                        require(
                            not getattr(a.risk, self.scope)[t, j]
                            and p.available[t, j]
                            and p.bounded[t, j]
                            and np.isfinite(p.ret[t, j]),
                            "不合格股票",
                        )
                        require(w < 0 or self.a.waves[w].confirmed < t, "同日联动偷看")
                        if self.mode in ("priority", "agree", "clear", "backed"):
                            require(k >= 0 and w >= 0 and f & 3, "缺少证据")
                        record = dict(
                            signal=day,
                            t=t,
                            j=j,
                            code=p.codes[j],
                            k=k,
                            concept=self.names[k] if k >= 0 else "",
                            wave=w,
                            clear=bool(f & 2),
                            verified=bool(f & 1),
                            strong=bool(f & 4),
                            weak=bool(f & 8),
                            bull=bool(self.market[t].bull),
                            spent=cash,
                            recipe=use.entry,
                            sale_id=use.sell,
                            cap=use.cap,
                            entry="",
                            exit_signal="",
                            exit="",
                            net=np.nan,
                        )
                        bid = SimpleNamespace(
                            j=j,
                            k=k,
                            w=w,
                            gap=recipes.GAPS[use.cap],
                            signal=t,
                            exit=self.sells[use.sell],
                            record=record,
                        )
            prior.append(
                dict(
                    day=day,
                    nav=nav,
                    cash=cash,
                    positions=int(held is not None),
                    pending=int(held is not None and held.pending),
                    buys=bought,
                    sells=sold,
                    delayed=delay,
                    missed=miss,
                    bids=int(bid is not None),
                )
            )
        data = pd.DataFrame(prior)
        trades = pd.DataFrame(tickets)
        require(
            np.isfinite(data.nav).all()
            and (data.nav >= 0).all()
            and (data.sells + data.buys <= 1).all(),
            "账户异常",
        )
        return data, trades


def chosen(rule, day):
    if isinstance(rule, Rule):
        return rule
    return rule.get(day, rule.get(int(day[:4])))


def objective(daily, trades, name, model, baseline=None):
    # 只截取当时可观测的净值和已经退出的交易。
    if name in ("full", "limited", "dominant", "late"):
        period = "20250101" if name == "late" else "20220104"
        return metrics.period(daily, trades, period)["equity"]
    y = int("20" + name[-2:]) if name[-2:].isnumeric() else 2026
    first = 2023 if model else 2022
    cut = str(y) + "1231"
    upto = metrics.period(daily, trades, str(first) + "0101", cut)
    chunks = [
        metrics.period(daily, trades, str(yr) + "0101", str(yr) + "1231")
        for yr in range(first, y + 1)
    ]
    require(
        min(x["n"] for x in chunks) >= 4 and upto["n"] >= 12 * len(chunks),
        "年度笔数门槛错误",
    )
    if name.startswith("return") or name == "risk24":
        return upto["equity"]
    least = min(x["equity"] for x in chunks)
    return (1 + upto["drop3"]) * least**2 * (1 - upto["dd"]) ** 3
