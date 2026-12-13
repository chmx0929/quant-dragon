"""核对 P01 全候选，开盘受阻不补选。多个假设都从空仓重算，可观测信号与撮合结果分开。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, asdict
from math import sqrt

import numpy as np
import pandas as pd

from config import v7
from engine.v7_execution import high_open_blocked
from research.rebuild import p01_timing
from . import pools
from .candidates import latest
from .common import (
    COST,
    END,
    OUT,
    PERIODS,
    POOLS,
    PRICE_HASH,
    ROOT,
    SHORT,
    START,
    TRAIN,
    digest,
    panel,
    read,
    save,
    window,
)
from .p01_tape import TAPES
from .stats import Result

GATE = {
    "all": 0,
    "leader": 1,
    "anchor": 2,
    "flex": 3,
    "follow": 4,
    "multi": 5,
    "both": 6,
    "only_follow": 7,
    "front": 8,
    "single": 10,
}
TARGET = "standard.peer.priority.all.1-120"


@dataclass(frozen=True)
class Overlay:
    mode: str
    pool: str = ""
    action: str = ""
    identity: str = "all"
    lo: int = 1
    hi: int = 120
    rotate: bool = False
    no_limit: bool = False

    @property
    def name(self):
        return (
            self.mode
            + (
                f".{self.pool}.{self.action}.{self.identity}.{self.lo}-{self.hi}"
                if self.action
                else ""
            )
            + (".rotate" if self.rotate else "")
            + (".no_limit" if self.no_limit else "")
        )


def alternatives():
    for mode in TAPES:
        yield Overlay(mode)
        for opt in (dict(rotate=True), dict(no_limit=True)):
            yield Overlay(mode, **opt)
        for source in POOLS:
            for action in ("priority", "require"):
                for identity in GATE:
                    for lo, hi in ((1, 20), (1, 60), (1, 120), (1, 250), (21, 120)):
                        yield Overlay(mode, source, action, identity, lo, hi)
                for extra in (dict(rotate=True), dict(no_limit=True)):
                    yield Overlay(mode, source, action, **extra)
            # 排除核心的反向对照只做单一设定，保留与标准相同的市场和持仓逻辑。
            yield Overlay(mode, source, "exclude")


def check_inputs(p, mode):
    full, cut = (read(OUT / f"lots_{mode}_{date}.json") for date in (END, TRAIN))
    for pack in (full, cut):
        if (
            pack["prices"] != PRICE_HASH
            or pack["params"] != v7.params_snapshot()["sha256"]
            or pack["kernel"] != digest(ROOT / pack["args"][0])
            or pack["mode"] != mode
        ):
            raise ValueError("P01 候选来源失配")
    if full["cache"] != cut["cache"] or full["cache"] != digest(
        ROOT / p01_timing.CACHE
    ):
        raise ValueError("行情档案已经变化")
    if [s for s in full["signals"] if s["buy_day"] <= TRAIN] != cut["signals"]:
        raise ValueError(f"{mode} 截断候选或原排序变化")
    if [s for s in full["closed"] if s["exit"] <= TRAIN] != cut["closed"]:
        raise ValueError(f"{mode} 截断后独立退出变化")

    def at_cut(v):
        d = v.get("exit_signal_date")
        return v["entry"], v["code"], v["entry_px"], d if d and d <= TRAIN else ""

    held = sorted(at_cut(s) for s in full["closed"] if s["entry"] <= TRAIN < s["exit"])
    observed = sorted(
        (s["d"], s["c"], s["entry_px"], s.get("exit_signal_date") or "")
        for s in cut["held"]
    )
    if held != observed or full["held"]:
        raise ValueError(f"{mode} 截断持仓或未决订单变化，或期末需追加盯市支持")
    fills = {(s["entry"], s["code"]): s for s in full["closed"]}
    signals = defaultdict(list)
    keys = set()
    max_price_error = 0.0
    for row in full["signals"]:
        code, day, buy = row["code"], row["day"], row["buy_day"]
        i, j = p.pos[buy], p.col[code]
        if (buy, code) in keys or i != p.pos[day] + 1:
            raise ValueError("同日重复候选或委托日错位")
        keys.add((buy, code))
        eligible = p.buy[i, j] and not high_open_blocked(
            p.open[i, j], p.pre_close[i, j], 9.5
        )
        q = fills.get((buy, code))
        if bool(q) != bool(eligible):
            raise ValueError(f"开盘成交资格差异 {mode} {buy} {code}")
        if q:
            b, signal = p.pos[q["exit"]], p.pos[q["exit_signal_date"]]
            if (
                not i <= signal < b
                or not p.sell[b, j]
                or p.sell[signal + 1 : b, j].any()
            ):
                raise ValueError(f"卖出时点不符 {code} {buy}")
            err = abs(p.aopen[b, j] / p.aopen[i, j] - q["exit_px"] / q["entry_px"])
            max_price_error = max(max_price_error, float(err))
            if not err < 1e-8:
                raise ValueError("P01 复权比例不符")
        signals[day].append(dict(row, t=i - 1, j=j))
    if set(fills) - keys or len(fills) != len(full["closed"]):
        raise ValueError("P01 轨迹不能与信号一一匹配")
    checks = dict(
        mode=mode,
        close_days=len(signals),
        signals=len(keys),
        filled=len(fills),
        prefix_signals=len(cut["signals"]),
        prefix_held=len(held),
        ratio_error=max_price_error,
        matched=True,
    )
    return signals, fills, checks


def annotate(p, tapes, until=END):
    # 信号自己读取 t-1 或更早的身份，邻近窗口均不含信号日。ST 中断一律使旧身份失效。
    invalid = np.maximum.accumulate(
        np.where(p.suitable, -1, np.arange(len(p.days), dtype=np.int32)[:, None]),
        axis=0,
    )
    for source in POOLS:
        _, r = pools.load(p, source)
        r = r.assign(bits=r["mask"].map(int.bit_count)).sort_values(
            ["t", "bits", "corr", "wave", "j"],
            ascending=[True, True, True, False, True],
            kind="stable",
        )
        ri = (
            r[["t", "j", "wave", "mask", "mode", "bits"]]
            .to_numpy(np.int32)
            .copy(order="C")
        )
        for name, role in GATE.items():
            last = latest(ri, *p.valid.shape, 0, role)
            for signals, _, _ in tapes.values():
                for day, rows in signals.items():
                    if day > until:
                        continue
                    for s in rows:
                        t, j = s["t"], s["j"]
                        tags = s.setdefault("tags", {})
                        for lag in (1, 21):
                            k = last[t - lag, j]
                            if k >= 0 and ri[k, 0] > invalid[t, j]:
                                date, _, wave, mask, _, bits = map(int, ri[k])
                                tags[source, name, lag] = (t - date, mask, wave, bits)
            del last


def choose(rows, spec):
    best = key = identity = None
    for row in rows:
        if spec.no_limit and row["pct"] > 9.5:
            continue
        mark = row.get("tags", {}).get((spec.pool, spec.identity, spec.lo))
        hit = bool(mark and spec.lo <= mark[0] <= spec.hi)
        if (spec.action == "require" and not hit) or (spec.action == "exclude" and hit):
            continue
        # 相同优先档保留内核原排序和原枚举平手顺序。此处没有撮合结果。
        rank = (int(spec.action == "priority" and hit), *row["rank"])
        if key is None or rank > key:
            best, key, identity = row, rank, mark if hit else None
    return best, identity


def replay(p, tapes, spec, left, right, cost=COST, omit=None):
    signals, fills, _ = tapes[spec.mode]
    side = sqrt(1 - cost)
    tx, nav = [], []
    cash = 1.0
    bid = position = None
    omitted = set() if omit is None else set(omit)
    for t in range(left, right):
        day = str(p.days[t])
        sold = bought = missed = delay = 0
        if position:
            j = position["j"]
            result = position["result"]
            # 独立卖因在该日收盘方可见，不能根据未来退出日提前释放仓位。
            if position["exit_signal"]:
                if p.sell[t, j]:
                    if result["exit"] != day:
                        raise ValueError("卖单没有在首个可成交开盘执行")
                    cash = position["units"] * p.aopen[t, j] * side
                    position.update(
                        exit=day,
                        value=cash,
                        net=cash / position["spent"] - 1,
                        exit_raw=p.open[t, j],
                        exit_factor=p.factor[t, j],
                        hold=t - p.pos[position["entry"]],
                    )
                    sold = 1
                    position = None
                else:
                    delay = 1
        if bid:
            row, identity = bid
            code, j = row["code"], row["j"]
            if day != row["buy_day"]:
                raise ValueError("拟单时间错位")
            result = fills.get((day, code))
            rec = dict(
                code=code,
                j=j,
                signal=row["day"],
                entry="",
                exit_signal="",
                exit="",
                sector=row["sector"],
                hit=bool(identity),
                age=identity[0] if identity else None,
                mask=identity[1] if identity else 0,
                wave=identity[2] if identity else None,
                net=None,
                hold=None,
                reason="missed",
                spent=None,
                value=None,
                signal_pct=row["pct"],
            )
            tx.append(rec)
            if position or result is None:
                missed = 1
            else:
                rec.update(
                    entry=day,
                    units=cash * side / p.aopen[t, j],
                    spent=cash,
                    entry_raw=p.open[t, j],
                    entry_factor=p.factor[t, j],
                    result=result,
                    reason="mark",
                )
                cash = 0.0
                bought = 1
                position = rec
            bid = None
        value = cash
        if position:
            j = position["j"]
            value += position["units"] * p.mark[t, j]
            position["value"] = value
            if position["result"]["exit_signal_date"] == day:
                position.update(
                    exit_signal=day, reason=",".join(position["result"]["exit_rules"])
                )
        pending = int(bool(position and position["exit_signal"]))
        if (
            t + 1 < right
            and (not position or (spec.rotate and pending))
            and day in signals
        ):
            selected, identity = choose(signals[day], spec)
            if selected is not None and (day, selected["code"]) not in omitted:
                bid = selected, identity
        nav.append(
            (
                day,
                value,
                cash,
                int(bool(position)),
                int(bool(bid)),
                pending,
                bought,
                sold,
                missed,
                delay,
            )
        )
    for rec in tx:
        rec.pop("result", None)
    trades = pd.DataFrame(tx)
    if trades.empty:
        trades = pd.DataFrame(
            columns="signal entry exit_signal exit net hold code hit".split()
        )
    return Result(
        pd.DataFrame(
            nav,
            columns="day nav cash positions bids pending buys sells missed delayed".split(),
        ),
        trades,
    )


def verify_original(p, tapes):
    """不改排序必须同时复现旧报告交易和已有的同费率日净值。"""
    a, b = window(p, START, END)
    ref = pd.read_csv(
        ROOT / "artifacts/subjective/p01_core_costs_20261213/net_nav.csv",
        dtype={"date": str},
    )
    result = {}
    for name, rotate in (("standard", False), ("rotation", True)):
        book = replay(p, tapes, Overlay("standard", rotate=rotate), a, b)
        closed = book.orders.query("exit != ''")
        actual = list(
            closed[["code", "entry", "exit_signal", "exit"]].itertuples(
                index=False, name=None
            )
        )
        base = read(ROOT / f"reports/credibility_20261212/{name}.json")
        expected = [
            (t["c"], t["d"], t["exit_signal_date"], t["x"]) for t in base["trades"]
        ]
        err = float(
            np.max(np.abs(book.nav.nav.to_numpy() - ref[f"p01-{name}"].to_numpy()))
        )
        if (
            actual != expected
            or err > 1e-8
            or not np.array_equal(book.nav.day, ref.date)
        ):
            raise ValueError("P01 基线核验失败")
        result[name] = dict(closed=len(actual), nav_max_error=err)
    return result


def rank_changes(tapes, spec):
    signals, _, _ = tapes[spec.mode]
    base = Overlay(spec.mode, no_limit=spec.no_limit)
    hit = changed = none = 0
    for rows in signals.values():
        a, _ = choose(rows, base)
        b, identity = choose(rows, spec)
        if a:
            none += int(not b)
            changed += int(bool(b and a["code"] != b["code"]))
            hit += int(bool(identity))
    return dict(chosen_core_days=hit, changed_days=changed, removed_days=none)


def check_pass(df):
    q = df.set_index(["case", "slice"])
    gates = {}
    for part in ("full", "early", "late"):
        t = q.loc[(TARGET, part)]
        base = q.loc[("standard", part)]
        gates[f"{part}_n"] = bool(t.closed >= (80 if part == "full" else 30))
        if part == "full":
            gates["dd"] = bool(t.dd <= base.dd)
            gates["ex_top3"] = bool(t.ex_top3 > 0)
        else:
            gates[f"{part}_win"] = bool(t.win > base.win)
            gates[f"{part}_return"] = bool(t.total > base.total)
    return dict(gates=gates, passed=all(gates.values()))


def run():
    p = panel(END)
    tapes = {m: check_inputs(p, m) for m in TAPES}
    validation = dict(
        sources=[tx[2] for tx in tapes.values()], base=verify_original(p, tapes)
    )
    print(validation, flush=True)
    annotate(p, tapes)
    a, b = window(p, START, END)
    sa, _ = window(p, SHORT, END)
    ra, _ = window(p, *PERIODS["review"])
    path = OUT / "p01"
    path.mkdir(parents=True, exist_ok=True)
    records = []
    for mode, (signals, _, _) in tapes.items():
        for day, rows in signals.items():
            for i, row in enumerate(rows):
                fields = {k: v for k, v in row.items() if k not in ("tags", "rank")}
                for k, v in row["tags"].items():
                    src, identity, lag = k
                    fields[f"{src}_{identity}_{lag}"] = v[0]
                records.append(
                    dict(
                        mode=mode,
                        order=i,
                        rank0=row["rank"][0],
                        rank1=row["rank"][1],
                        rank2=row["rank"][2],
                        **fields,
                    )
                )
    pd.DataFrame(records).to_parquet(path / "candidates.parquet", index=False)

    cases = list(alternatives())
    focus = {
        c.name
        for c in cases
        if (
            not c.action
            or (
                c.identity == "all"
                and c.lo == 1
                and c.hi == 120
                and not c.rotate
                and not c.no_limit
            )
        )
    }
    if TARGET not in focus:
        raise RuntimeError("未找到固定项")
    table = []
    for spec in cases:
        name = spec.name
        output = replay(p, tapes, spec, a, b)
        meta = rank_changes(tapes, spec)
        tx = output.orders
        wins = tx[tx.exit != ""].sort_values("net", ascending=False)
        # 单仓闭合账户可将最佳三笔的资金倍数从总净值剔除，不给空位补选新交易。
        drop = np.prod([1 + r for r in wins.net.iloc[:3] if r > 0])
        ex_top3 = 100 * (output.nav.nav.iat[-1] / drop - 1)
        if name in focus:
            output.save(path / name)
            rows = output.sliced(name)
            reset = replay(p, tapes, spec, sa, b)
            rows.append(dict(slice="reset47", **reset.metrics(name)))
            reset.save(path / name / "reset47")
            review = replay(p, tapes, spec, ra, b)
            rows.append(dict(slice="reset-review", **review.metrics(name)))
            review.save(path / name / "review")
            for label, fee in (("free", 0.0), ("double", COST + 0.003)):
                variant = replay(p, tapes, spec, a, b, cost=fee)
                rows.append(dict(slice=label, **variant.metrics(name, cost=fee)))
        else:
            rows = [dict(slice="full", **output.metrics(name))]
        for row in rows:
            row.update(asdict(spec), **meta)
            row.update(ex_top3=ex_top3 if row["slice"] == "full" else None)
            table.append(row)
    matrix = pd.DataFrame(table)
    if len(matrix.query("slice == 'full'").case.unique()) != len(cases):
        raise ValueError("P01 对照组重名")
    matrix.to_csv(path / "comparison.csv", index=False, encoding="utf-8-sig")
    validation.update(check_pass(matrix), target=TARGET, count=len(cases))
    save(path / "audit.json", validation)
    print(validation, flush=True)


if __name__ == "__main__":
    run()
