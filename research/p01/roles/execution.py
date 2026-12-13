"""对已经选定的 P01 组合做开盘后分钟成交压力诊断。只读本地原价分钟文件。"""

from __future__ import annotations

import argparse
from copy import copy
import numpy as np
import pandas as pd

from datahub import minute_io
from research.concept_roles.rotation.common import (
    END,
    START,
    POOLS,
    save,
    read,
    digest,
    panel,
    window,
    COST,
)
from .capture import DEST
from . import allocation, study, portfolio, group

FOLDER = DEST / "execution"
# 分钟结束时间。09:31 对应连续竞价首分钟的第一笔代理。09:30 档只作校核。
BARS = ("0930", "0931", "0932", "0936", "0946", "1001", "1500")
STRATEGIES = ("p01", "entry", "linked", "strict", "loose")


def symbols():
    rows = read(DEST / f"wide_{END}.json")["signals"]
    # 联动、单改买点、P01 在本实验中所有可能入场的标的，含原来开盘失败或未获空位的股票。
    return sorted({r["code"] for r in rows if r["pct"] > 5.0})


def extract(code, days):
    d = minute_io.load_bars(code, START, END, adjust=False)
    if d is None or not len(d):
        return None
    if not d["ts_code"].eq(code).all():
        raise ValueError("分钟文件串码 " + code)
    t = d.trade_time
    minutes = t.dt.hour.to_numpy(int) * 100 + t.dt.minute.to_numpy()
    idx = np.flatnonzero(np.isin(minutes, list(map(int, BARS))))
    v = d.iloc[idx].copy()
    if not (v.trade_time.dt.second == 0).all():
        raise ValueError("分钟时间非整分 " + code)
    v["d"] = pd.to_datetime(v.trade_time).dt.strftime("%Y%m%d")
    v["c"] = minutes[idx]
    if v.duplicated(["d", "c"]).any():
        raise ValueError("分钟重叠 " + code)
    # 不用之后的最高、最低、收盘或总量筛选买卖计划。没有成交的分钟则不承认首价成交。
    px = np.where(v.c == 1500, v.close, v.open)
    px = np.where((v.vol > 0) & np.isfinite(px) & (px > 0), px, np.nan)
    if np.isfinite(px).any() and np.nanmax(abs(px * 100 - np.rint(px * 100))) > 0.03:
        raise ValueError("分钟价格不在原价分位 " + code)
    v["px"] = np.rint(px * 100) / 100
    return (
        v.pivot(index="d", columns="c", values="px")
        .reindex(index=days, columns=list(map(int, BARS)))
        .to_numpy(dtype=np.float64)
    )


def collect():
    FOLDER.mkdir(exist_ok=True)
    codes = symbols()
    days = sorted({r["day"] for r in read(DEST / f"wide_{END}.json")["signals"]})
    if not days or days[0] < START or days[-1] >= END:
        raise ValueError("未知的信号区间")
    # 用已经冻结的交易日历，不猜测休市或停牌日，提取日历无需加载整个面板。
    from research.subjective.corelab.common import OUT as PREVIOUS

    with np.load(PREVIOUS / "prices.npz", allow_pickle=False) as price:
        calendar = price["days"]
    days = calendar[(calendar >= START) & (calendar <= END)].tolist()
    raw = np.full((len(codes), len(days), len(BARS)), np.nan)
    inputs = {}
    for i, code in enumerate(codes):
        path = minute_io.MIN_DIR / (code.replace(".", "_") + ".parquet")
        q = extract(code, days)
        inputs[code] = digest(path) if path.exists() else None
        if q is not None:
            raw[i] = q
        if (i + 1) % 100 == 0:
            print("分钟提取", i + 1, len(codes), flush=True)
    dest = FOLDER / "bars.npz"
    np.savez_compressed(dest, raw=raw, days=days, codes=codes)
    save(
        FOLDER / "bars.json",
        dict(
            sha256=digest(dest),
            symbols=len(codes),
            days=len(days),
            inputs=inputs,
            candles=BARS,
            end=END,
            count=np.isfinite(raw).sum(axis=(0, 1)).tolist(),
            source=digest(DEST / f"wide_{END}.json"),
        ),
    )
    print(
        "行情",
        len(codes),
        sum(v is None for v in inputs.values()),
        len(days),
        flush=True,
    )


def opened(p, source, raw):
    """两种价格都严格低于放弃线。保留原开盘无法买卖的约束，不依据随后是否打开做补单。"""
    bars = source.copy()
    cent = np.rint(np.nan_to_num(raw, nan=0.0) * 100).astype(np.int64)
    ref = np.rint(np.nan_to_num(p.pre_close, nan=0.0) * 100).astype(np.int64)
    valid = (cent > 0) & p.bounded & (raw <= p.ceiling + 1e-7) & (raw >= p.floor - 1e-7)
    px = raw * p.factor
    can_buy = valid & (raw < p.ceiling - 1e-7) & (ref > 0)
    gap = (cent - ref) * 10000 // np.maximum(ref, 1)
    bars[:, :, 4] = np.where(can_buy, np.maximum(gap, source[:, :, 4]), 99999)
    bars[:, :, 1] = px
    bars[:, :, 0] = np.where(
        valid & (raw > p.floor + 1e-7) & (source[:, :, 0] > 0), px, 0.0
    )
    return bars


def decode(p):
    meta = read(FOLDER / "bars.json")
    dest = FOLDER / "bars.npz"
    if (
        meta["sha256"] != digest(dest)
        or meta["source"] != digest(DEST / f"wide_{END}.json")
        or tuple(meta["candles"]) != BARS
    ):
        raise ValueError("分钟输入版本变化")
    with np.load(dest, allow_pickle=False) as f:
        if list(f["codes"]) != symbols() or list(f["days"]) != list(
            p.days[p.days >= START]
        ):
            raise ValueError("分钟代码或区间不符")
        js = np.asarray([p.col[k] for k in f["codes"]])
        arr = np.rint(f["raw"] * 100.0) / 100.0
    return js, arr


def quote(p, codes, raw, bar):
    out = np.full_like(p.open, np.nan)
    out[p.pos[START] :, codes] = raw[:, :, BARS.index(bar)].T
    return out


def audit(p, codes, raw):
    checks = []
    for bar in BARS:
        a = quote(p, codes, raw, bar)
        q = p.open if bar == "0930" else p.close if bar == "1500" else None
        mask = np.isfinite(a) & np.isfinite(p.open)
        base = np.zeros_like(mask)
        base[p.pos[START] :, codes] = True
        diff = (
            np.abs(a - q) > 0.005
            if q is not None
            else ((a > p.high + 0.005) | (a < p.low - 0.005))
        )
        valid = base & (p.buy | p.sell)
        checks.append(
            dict(
                bar=bar,
                valid=int(valid.sum()),
                matched=int((valid & mask & ~diff).sum()),
                inconsistent=int((valid & mask & diff).sum()),
                missing=int((valid & ~mask).sum()),
            )
        )
    pd.DataFrame(checks).to_csv(
        FOLDER / "quality.csv", index=False, encoding="utf-8-sig"
    )
    print("分钟价格覆盖", checks, flush=True)


def evaluate():
    study.check_lock()
    p = panel(END)
    codes, raw = decode(p)
    audit(p, codes, raw)
    a = portfolio.make_inputs(p, END)
    baselines = pd.read_csv(allocation.FOLDER / "comparison.csv").set_index("case")
    examples = {}
    results = []
    for src in POOLS:
        x = portfolio.setup(p, a, group.registry(p, src), "standard")
        lists = {key: allocation.lists(x, key) for key in STRATEGIES}
        for clock in ["open", *BARS[1:-1]]:
            y = copy(x)
            y.p = copy(p)
            if clock != "open":
                y.p.open = quote(p, codes, raw, clock)
                y.items = (opened(p, x.items[0], y.p.open), *x.items[1:])
            for key in lists:
                if key in ("p01", "entry") and src == "theme":
                    continue
                for slots, scale in ((1, 1.0), (1, 0.6), (2, 1.0), (3, 1.0)):
                    label = f"{key}-{src}-{slots}-{round(100 * scale)}-flat-0-0"
                    for cost in (COST, COST + 0.003):
                        q = allocation.run(
                            y, key, lists[key], slots, scale, *window(p), cost=cost
                        )
                        name = f"{label}-{clock}"
                        stats = q.metrics(name, cost=cost)
                        if clock == "open" and cost == COST:
                            for k in (
                                "total",
                                "win",
                                "dd",
                                "closed",
                                "missed",
                                "delayed",
                            ):
                                if abs(baselines.loc[label, k] - stats[k]) > 1e-7:
                                    raise ValueError(f"未还原原开盘账户 {label} {k}")
                        if (
                            cost == COST
                            and key in ("linked", "p01", "entry")
                            and scale == 1.0
                            and slots in (1, 3)
                        ):
                            q.save(FOLDER / name)
                        results.append(
                            dict(
                                source=src,
                                method=key,
                                minute=clock,
                                slots=slots,
                                scale=scale,
                                **stats,
                            )
                        )
                        if clock == "open" and cost == COST:
                            examples[label] = q
            del y
            print("复算", src, clock, len(results), flush=True)
    evidence = []
    for tag, q in examples.items():
        for v in q.orders.itertuples():
            for act in ("entry", "exit"):
                day = getattr(v, act)
                if not day:
                    continue
                i = p.pos[day]
                j = p.col[v.code]
                k = int(np.flatnonzero(codes == j)[0])
                prices = raw[k, i - p.pos[START]]
                row = dict(
                    case=tag,
                    action=act,
                    day=day,
                    code=v.code,
                    raw=p.open[i, j],
                    missing=int(np.isnan(prices[1:-1]).sum()),
                    **dict(zip(BARS, prices)),
                )
                evidence.append(row)
    pd.DataFrame(evidence).to_csv(
        FOLDER / "sides.csv", encoding="utf-8-sig", index=False
    )
    pd.DataFrame(results).to_csv(
        FOLDER / "comparison.csv", encoding="utf-8-sig", index=False
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("collect", "evaluate"))
    opts = cli.parse_args()
    (collect if opts.stage == "collect" else evaluate)()
