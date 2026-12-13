"""成交后的开盘核对。绝不把事后成交量、首分钟或竞价文件覆盖范围用于选股。"""

from __future__ import annotations

import pickle

import numpy as np
import pandas as pd

from . import features, ledger
from .census import evidence
from .common import (
    DATA,
    END,
    FOCUS,
    OUT,
    PERIODS,
    PRIMARY,
    START,
    digest,
    load_panel,
    period,
    read,
    save,
)
from .evidence import account_dir
from .grid import cache, compact
from .robust import summarize
from .waiting import confirmations


def executed(p, labels=FOCUS):
    audit = []
    for src in PRIMARY:
        for tag in labels:
            book = pd.read_csv(
                account_dir(tag, src, "long") / "trades.csv",
                dtype={"entry": str, "exit": str},
            )
            for h in book.itertuples():
                for side in ("entry", "exit"):
                    day = getattr(h, side)
                    if not isinstance(day, str) or (
                        side == "exit" and h.reason == "writeoff"
                    ):
                        continue
                    i, j = p.pos[day], p.col[h.code]
                    raw = p.open[i, j]
                    cost = (
                        h.open
                        if side == "entry"
                        else h.value * h.factor / (h.quantity * p.factor[i, j])
                    )
                    if abs(raw - cost) > 1e-7 or not raw > 0:
                        raise ValueError("成交账本与原价不符")
                    audit.append(
                        dict(
                            source=src,
                            strategy=tag,
                            side=side,
                            day=day,
                            code=h.code,
                            raw=raw,
                        )
                    )
    return pd.DataFrame(audit)


def check(price, volume, raw):
    try:
        if float(volume) > 0 and float(price) > 0:
            return "一致" if abs(float(price) - raw) < 0.0051 else "价格差异"
    except (TypeError, ValueError):
        pass
    return "无有效记录"


def rejected(p, prices):
    """事后从全体报价剔除代理缺量或与开盘不符的场次。此处不能修改任何收盘信号。"""
    misses = np.zeros_like(p.valid)
    for d in range(p.pos[START], len(p.days)):
        quotes = prices.get(p.days[d])
        if not quotes:
            continue
        for j in np.flatnonzero(np.isfinite(p.open[d])):
            q = quotes.get(p.codes[j], {})
            if check(q.get("o"), q.get("vol"), p.open[d, j]) != "一致":
                misses[d, j] = True
    return misses


def stress(p, blocked, paths):
    features.prepare(p)
    p.halted |= blocked
    rows = []
    for src in PRIMARY:
        arch = cache(p, src)
        flags = confirmations(p, arch[2])
        for tag, item in paths.items():
            rule = item["rule"]
            book = compact(p, arch[0], arch[2], rule)[0]
            for w in ("long", "review"):
                window = period(p.days, *PERIODS[w])
                orig = pd.read_csv(account_dir(tag, src, w) / "nav.csv")
                wave = flags[rule["event"]] if tag == "wave" else None
                nav, tr, _, _ = ledger.replay(p, arch[2], book, rule, window, wave=wave)
                rows.append(
                    dict(
                        source=src,
                        strategy=tag,
                        period=w,
                        base=(orig.nav.iloc[-1] - 1) * 100,
                        **summarize(nav[:, 0], tr),
                    )
                )
    pd.DataFrame(rows).to_csv(
        OUT / "open_stress.csv", index=False, encoding="utf-8-sig"
    )


def auction(threads=8):
    evidence()
    proxy = DATA / "auction/auction_o.pkl"
    matches = DATA.parent / "reports/v7_auction_execution/opening_matches"
    manifest = matches / "manifest.json"
    p = load_panel(END)
    paths = {
        k: v
        for name in ("leaders", "consistency")
        for k, v in read(OUT / (name + ".json"))["paths"].items()
        if k in FOCUS
    }
    paths["wave"] = read(OUT / "wave_leader.json")
    frame = executed(p, paths)
    inputs = {}
    frame["proxy"] = "未覆盖"
    frame["match"] = "未覆盖"
    if proxy.is_file():
        inputs[proxy.name] = digest(proxy)
        with proxy.open("rb") as f:
            prices = pickle.load(f)
        for i, row in enumerate(frame.itertuples()):
            if row.day in prices:
                q = prices[row.day].get(row.code, {})
                frame.at[i, "proxy"] = check(q.get("o"), q.get("vol"), row.raw)
        blocked = rejected(p, prices)
        inputs["proxy_rejected"] = int(blocked.sum())
        del prices
        stress(p, blocked, paths)
    if manifest.is_file():
        inputs[manifest.name] = digest(manifest)
        info = read(manifest)
        codes = set(info["codes"])
        for day, rows in frame.groupby("day"):
            if day not in info["files"] or not rows.code.isin(codes).any():
                continue
            path = matches / (day + ".parquet")
            if digest(path) != info["files"][day]:
                raise ValueError("竞价证据指纹不符")
            table = pd.read_parquet(path).set_index("ts_code").to_dict("index")
            for i, row in rows.iterrows():
                if row.code in codes:
                    q = table.get(row.code, {})
                    frame.at[i, "match"] = check(q.get("price"), q.get("vol"), row.raw)
    frame.to_csv(OUT / "open_check.csv", index=False, encoding="utf-8-sig")
    report = []
    for (src, tag, side), a in frame.groupby(["source", "strategy", "side"]):
        item = dict(source=src, strategy=tag, side=side, n=len(a))
        for lab in ("proxy", "match"):
            for val, name in [
                ("一致", "same"),
                ("未覆盖", "out"),
                ("价格差异", "diff"),
                ("无有效记录", "missing"),
            ]:
                item[lab + "_" + name] = int((a[lab] == val).sum())
        report.append(item)
    pd.DataFrame(report).to_csv(
        OUT / "open_summary.csv", index=False, encoding="utf-8-sig"
    )
    unique = frame.drop_duplicates(["day", "code"])
    save(
        OUT / "open_check.json",
        dict(
            inputs=inputs,
            records=len(frame),
            unique=len(unique),
            proxy=unique.proxy.value_counts().to_dict(),
            match=unique.match.value_counts().to_dict(),
        ),
    )
    print(read(OUT / "open_check.json"), flush=True)
