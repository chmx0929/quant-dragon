"""对齐原内核所有假设持有轨迹，用原价和各自因子另算每日账户，验证前缀不变。"""

from __future__ import annotations

import argparse
from math import sqrt
import numpy as np

from config import v7
from research.concept_roles.rotation.common import (
    END,
    TRAIN,
    OUT,
    ROOT,
    POOLS,
    COST,
    read,
    save,
    digest,
    window,
    panel,
)
from research.concept_roles.rotation import integration, verify
from .capture import DEST, LENGTH
from . import group, portfolio, policy

MODES = ("standard", "no_concept", "market")


def check_inputs(p):
    until = p.days[-1]
    flags = read(DEST / f"flags_{until}.json")
    wide = read(DEST / f"wide_{until}.json")
    if (
        flags["length"] != LENGTH
        or flags["end"] != until
        or wide["end"] != until
        or not (flags["params"] == wide["params"] == v7.params_snapshot()["sha256"])
        or not (flags["kernel"] == wide["kernel"] == digest(ROOT / wide["args"][0]))
    ):
        raise ValueError("P01 配置、内核或试验版本不符")


def original(x):
    p = x.p
    mode = x.mode
    raw = read(
        DEST / f"wide_{END}.json"
        if mode == "standard"
        else OUT / f"lots_{mode}_{END}.json"
    )
    fills = {(v["entry"], v["code"]): v for v in raw["closed"]}
    if raw["held"] or len(fills) != len(raw["closed"]):
        raise ValueError("期末有仓或重复")
    err = 0.0
    matched = 0
    for k, (t, j) in enumerate(x.ids):
        e = t + 1
        c = p.codes[j]
        truth = fills.get((p.days[e], c))
        bought = verify.tradable(p, e, j, True)
        if bool(truth) != bought or bool(x.items[0][e, j, 4] < 950) != bought:
            raise ValueError(f"{mode} {p.days[e]} {c} 入场不符")
        if not truth:
            continue
        d = x.cue[k, 0, 0]
        if d != p.pos[truth["exit_signal_date"]]:
            raise ValueError(
                f"{mode} {p.days[e]} {c} 卖点不符 {d} {p.pos[truth['exit_signal_date']]} {truth['exit_rules']}"
            )
        w = d + 1
        while not verify.tradable(p, w, j, False):
            w += 1
        if w != p.pos[truth["exit"]]:
            raise ValueError("退出日不符")
        err = max(
            err,
            abs(p.aopen[w, j] / p.aopen[e, j] - truth["exit_px"] / truth["entry_px"]),
        )
        matched += 1
    if matched != len(fills) or err >= 1e-8:
        raise ValueError("未配平")
    q = portfolio.single(x, (0, 0, 0), *window(p))
    base = portfolio.Result.load(OUT / "p01" / mode)
    diff = float(np.max(np.abs(q.nav.nav.to_numpy() - base.nav.nav.to_numpy())))
    cols = ["code", "signal", "entry", "exit_signal", "exit"]
    if diff >= 1e-9 or not q.orders[cols].equals(base.orders[cols]):
        raise ValueError(f"标准账户路径不同 {mode} {diff}")
    return dict(
        mode=mode,
        signals=len(x.ids),
        fills=matched,
        ratio_error=err,
        nav_error=diff,
        base_trades=int((q.orders.entry != "").sum()),
    )


def audit_ledger(x, spec, q, cost=COST):
    """仅按订单、未复权成交和已发生因子独立重记持仓。"""
    p = x.p
    left = p.pos[q.nav.day.iat[0]]
    end = p.pos[q.nav.day.iat[-1]]
    nav = np.ones(len(q.nav))
    prev = left - 1
    cash = 1.0
    errors = []
    for order in q.orders.itertuples():
        t, j = p.pos[order.signal], order.j
        if t < prev or tuple(x.ids[order.candidate]) != (t, j):
            raise ValueError("信号重叠或代码不相符")
        if order.wave >= 0 and not order.group_date <= order.signal:
            raise ValueError("关联时点错误")
        if order.confirmed:
            confirm = p.pos[order.confirmed]
            if confirm != t + policy.DELAY[spec[1]]:
                raise ValueError("提前确认")
            prev = confirm
        if not order.entry:
            if order.status == "开盘放弃" and verify.tradable(
                p, confirm + 1, j, True, order.cap_bp
            ):
                raise ValueError("不应放弃")
            continue
        e = p.pos[order.entry]
        if not (e == confirm + 1 and verify.tradable(p, e, j, True, order.cap_bp)):
            raise ValueError("不应成交")
        qty = cash * sqrt(1 - cost) / (p.open[e, j] * p.factor[e, j])
        d = p.pos[order.exit_signal] if order.exit_signal else end + 1
        w = p.pos[order.exit] if order.exit else end + 1
        if d < e or (w <= end and w <= d and not p.delisted[w, j]):
            raise ValueError("不满足 T+1")
        value = cash
        for day in range(e, w):
            if day > d and verify.tradable(p, day, j, False):
                raise ValueError("有可以卖出的遗漏日期")
            if np.isfinite(p.close[day, j] * p.factor[day, j]):
                value = qty * p.close[day, j] * p.factor[day, j]
            nav[day - left] = value
        if w <= end:
            if not p.delisted[w, j] and not verify.tradable(p, w, j, False):
                raise ValueError("卖出受阻")
            cash = (
                0.0
                if p.delisted[w, j]
                else qty * p.open[w, j] * p.factor[w, j] * sqrt(1 - cost)
            )
            errors.append(abs(cash - order.value))
            nav[w - left :] = cash
        prev = w
    maxerr = max([float(np.max(abs(nav - q.nav.nav.to_numpy()))), *errors])
    if not maxerr < 1e-8:
        raise ValueError(f"复算账户不平 {maxerr}")
    return maxerr


def truncated(short, full):
    n = len(short.ids)
    m = len(short.p.days)
    if not np.array_equal(short.p.days, full.p.days[:m]) or short.rows != full.rows[:n]:
        raise ValueError("截断候选不一致")
    lag = policy.DELAY[None, :]
    known = (short.ids[:, 0, None] + lag) < m
    flags = (short.ids[:, 0, None] + np.arange(LENGTH + 3)) < m
    for name, aa, bb in (
        ("角色", short.obs.rel, full.obs.rel[:n]),
        ("同组日状态", short.obs.flags[flags], full.obs.flags[:n][flags]),
        ("成员计数与均值", short.obs.flow[flags], full.obs.flow[:n][flags]),
        ("候选", short.plan[:, : m - 1], full.plan[:, : m - 1]),
        ("确认", short.confirm[known], full.confirm[:n][known]),
        ("卖点日期", short.cue, np.minimum(full.cue[:n], m)),
        ("退出原因", short.cause, np.where(full.cue[:n] < m, full.cause[:n], 0)),
    ):
        if not np.array_equal(aa, bb, equal_nan=True):
            raise ValueError(f"{short.mode} {short.source} 截断后{name}不一致")
    return n


def validate():
    p = panel(END)
    cut = panel(TRAIN)
    for sample in (cut, p):
        check_inputs(sample)
    a = portfolio.make_inputs(p, END)
    b = portfolio.make_inputs(cut, TRAIN)
    checked = []
    for mode in MODES:
        integration.check_inputs(p, mode)
    prefix = []
    maxerr = 0.0
    order_accounts = 0
    for source in POOLS:
        r = group.registry(p, source)
        rs = group.registry(cut, source)
        for mode in MODES:
            for lo, hi in group.WINDOWS:
                x = portfolio.setup(p, a, r, mode, lo, hi)
                y = portfolio.setup(cut, b, rs, mode, lo, hi)
                n = truncated(y, x)
                prefix.append(dict(source=source, mode=mode, lag=lo, age=hi, n=n))
                if (lo, hi) != (1, 120):
                    continue
                if source == POOLS[0]:
                    checked.append(original(x))
                for spec in (
                    (0, 0, 0),
                    (1, 15, 16),
                    (0, 19, 30),
                    (4, 20, 13),
                    (2, 6, 8),
                    (0, 17, 41),
                    (8, 9, 47),
                    (1, 3, 19),
                    (0, 30, 2),
                ):
                    q = portfolio.single(x, spec, *window(p))
                    maxerr = max(maxerr, audit_ledger(x, spec, q))
                    order_accounts += 1
                print(source, mode, "ok", n, maxerr, flush=True)
    save(
        DEST / "audit.json",
        dict(
            checked=checked,
            prefix=prefix,
            independent_ledgers=order_accounts,
            max_error=maxerr,
            until=TRAIN,
            matched=True,
        ),
    )


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    validate()
