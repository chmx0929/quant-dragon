"""额外检验次日开盘是否进入已披露解禁窗口及隔夜立案。所有产物独立保存。"""

from contextlib import contextmanager, nullcontext
from importlib import import_module
import json
import sys
from unittest.mock import patch

import pandas as pd
import numpy as np

from . import (
    bank,
    blend_grid as bg,
    earnings,
    gross,
    lagged,
    manual,
    panel,
    plans,
    pool,
    prior_features as pf,
    prior_input as pi,
    reference,
    reviewed,
    semantic,
)
from .common import table, digest, dump, init
from .. import risk_view
from ..settings import require

ROOT = reviewed.DEST / "strict"
ORIGINAL = panel.assets
EARLY = pf.assets
SOURCE = panel.block


def morning(ann, clock):
    ts = str(clock)
    stamp = ts[11:19] if len(ts) >= 19 else ""
    base = max(ann, ts[:10].replace("-", "")) if stamp and stamp != "00:00:00" else ann
    if stamp and stamp != "00:00:00" and stamp <= "09:00:00":
        return base
    return pool.plus(base)


def unlock_window(p, events, begin, stop):
    # 买入日基于已公布的交易日历。只使用信号日以前的解禁披露作盘后排名。
    # 信号日内及周末的新公告只能在下一个早晨取消。不会据此回头更换首选。
    after = np.zeros_like(p.valid, dtype=bool)
    pre = after.copy()
    days = np.asarray(p.days[:stop])
    q = events.loc[
        events.ts_code.isin(p.col), ["ts_code", "ann_date", "float_date"]
    ].drop_duplicates()
    q = q[q.float_date.ge(p.days[begin]) & q.ann_date.le(p.days[stop - 1])]
    q = q.groupby(["ts_code", "float_date"], as_index=False).ann_date.min()
    for row in q.itertuples():
        j = p.col[row.ts_code]
        first = int(np.searchsorted(days, pool.plus(row.float_date, -30)))
        end = int(np.searchsorted(days, row.float_date, side="right"))
        shown = int(np.searchsorted(days, row.ann_date, side="right"))
        left = max(shown, first, begin + 1)
        if left < end:
            pre[left:end, j] = True
        start = max(shown, first - 1, begin)
        last = min(stop - 1, end - 1)
        if start < last:
            after[start:last, j] = True
    return after, pre


def build(early):
    a = EARLY() if early else ORIGINAL()
    p = a.p
    base = pd.read_parquet(pool.SOURCE / "notice.parquet")
    if early:
        events = pd.read_parquet(pi.DIR / "releases.parquet")
        disclosure = pd.concat([pi.read_parts("anns_d"), base], ignore_index=True)
    else:
        orig, _ = risk_view.snapshot()
        events = pd.concat(
            [pd.read_parquet(pool.SOURCE / "float.parquet"), pd.DataFrame(orig)],
            ignore_index=True,
        )
        disclosure = base
    mask = disclosure.ts_code.isin(p.col) & disclosure.ann_date.le(p.days[a.stop - 1])
    disclosure = disclosure[mask].drop_duplicates().copy()
    disclosure["eligible"] = [
        morning(d, r)
        for d, r in zip(disclosure.ann_date, disclosure.rec_time, strict=True)
    ]
    with patch.object(pool, "END", p.days[a.stop - 1]):
        investigations, logs = pool.cases(p, disclosure, True)
    close, opened = unlock_window(p, events, a.begin, a.stop)
    any_risk = opened | investigations
    require(
        not (close[a.begin : a.stop - 1] & ~opened[a.begin + 1 : a.stop]).any(),
        "收盘已知限制未传至开盘",
    )
    all_signal = a.risk.all | close
    eligible = p.available[a.begin : a.stop - 1]
    at_close = all_signal[a.begin : a.stop - 1]
    at_open = any_risk[a.begin + 1 : a.stop]
    late = ~at_close & at_open & eligible
    folder = ROOT / "constraints" / ("early" if early else "recent")
    table(folder / "morning_cases.csv", logs)
    path = folder / "mask.npz"
    np.savez_compressed(
        path,
        close=close,
        unlock=opened,
        investigation=investigations,
        codes=np.asarray(p.codes, dtype=str),
        dates=np.asarray(p.days, dtype=str),
    )
    meta = dict(
        extra=int(((at_close & ~a.risk.all[a.begin : a.stop - 1]) & eligible).sum()),
        late=int(late.sum()),
        eligible=int((eligible & ~at_close).sum()),
        source=digest(path),
        first=p.days[a.begin],
        end=p.days[a.stop - 1],
    )
    dump(folder / "mask.json", meta)
    print("eligibility", meta, flush=True)


def apply(a, early):
    folder = ROOT / "constraints" / ("early" if early else "recent")
    path = folder / "mask.npz"
    info = json.loads((folder / "mask.json").read_bytes())
    require(info["source"] == digest(path), "风险表变化")
    p = a.p
    with np.load(path) as src:
        close = src["close"]
        require(
            np.array_equal(src["codes"], p.codes)
            and np.array_equal(src["dates"], p.days),
            "日历或证券错位",
        )
        a.risk.all = a.risk.all | close
        a.risk.open_unlock = src["unlock"]
        a.risk.open_case = src["investigation"]
    a.risk.morning = a.risk.open_unlock | a.risk.open_case
    # available、suitable、风险筛选、提案和价格联动均保持盘后视角。valid 只在执行时读取。
    p.valid = p.valid & ~a.risk.morning
    return a


def recent(with_risk=True):
    a = ORIGINAL(with_risk)
    return apply(a, False) if with_risk else a


def earlier():
    return apply(EARLY(), True)


def centered(a, t, *args, **kw):
    frame = SOURCE(a, t, *args, **kw)
    # 日线报价和累计复权因子的精度足以区分真实穿线。排除 1e-14 量级浮点偏差。
    # 单独用十进制的证券报价、调整因子和直接求和核对关键 10 日边界。
    fields = [
        c
        for c in frame
        if c.startswith(("ma", "before", "touch", "slope", "high", "low", "ema"))
        and c[-1].isdigit()
    ]
    for col in fields:
        v = frame[col]
        frame[col] = v.mask(v.abs() < 1.0e-10, 0.0)
    return frame


def entries(mode, scope, kind):
    if kind in ("fund_warm", "fund_locked"):
        return ROOT / "funds" / ("entries_" + kind.split("_")[1]) / scope / mode
    if kind in ("prior", "proxy"):
        return ROOT / "entries_past" / scope / mode
    return ROOT / ("entries_" + kind) / scope / mode


@contextmanager
def use():
    with (
        patch.object(earnings, "DIR", reviewed.DEST / "revision/filings"),
        patch.object(lagged, "DIR", semantic.LINKS),
        patch.object(lagged, "ROOT", ROOT),
        patch.object(gross, "DIR", ROOT),
        patch.object(panel, "assets", recent),
        patch.object(panel, "block", centered),
        patch.object(pf, "ENTRIES", ROOT / "entries_past"),
        patch.object(pf, "assets", earlier),
        patch.object(bg, "entries", entries),
    ):
        yield


def base():
    a = recent()
    folder = ROOT / "fixed"
    with gross.frictionless():
        account = manual.Account(a)
        rule = reference.set_control(account, "all")
        h, o = gross.exact(account, rule, keep_misses=True)
        spec = dict(
            algo="online", pool="all", book="base", market="full", **gross.split(h, o)
        )
        rr = []
        hist = []
        tickets = []
        for year in range(2022, 2027):
            begin = (
                a.begin
                if year == 2022
                else a.p.pos[min(x for x in a.p.days if x >= str(year) + "0101")] - 1
            )
            daily, ledger = gross.exact(account, rule, begin=begin, keep_misses=True)
            sold = ledger[ledger.entry.ne("")]
            require(
                not a.risk.morning[sold.t + 1, sold.j].any(), "次晨新增风险漏入基准"
            )
            rr.append(dict(algo="online", begin=year, **gross.measure(daily, ledger)))
            hist.append(daily.assign(algo="online", begin=year))
            tickets.append(ledger.assign(algo="online", begin=year))
        table(folder / "summary.csv", pd.DataFrame([spec]))
        table(folder / "controls.csv", pd.DataFrame(rr))
        table(folder / "accounts.parquet", pd.concat(hist, ignore_index=True))
        table(folder / "orders.parquet", pd.concat(tickets, ignore_index=True))
        print(pd.DataFrame(rr).round(5).to_string(index=False), flush=True)


def generate(early):
    style = "proxy" if early else "lagged"
    label = "early_menu" if early else "menu"
    with bg.active(style):
        a = bg.sources(style)
        with nullcontext() if early else lagged.alternate(a):
            for mode in pf.ELIGIBLE:
                plans.create(a, mode, "all")
        spec = (
            pd.read_csv(reviewed.DEST / "switch" / label / "experts.csv")
            .iloc[:576]
            .copy()
        )
        b = bank.create(a, spec, early)
        bank.store_set(b, label if early else "technical", len(spec))


def fine(early):
    from . import vicinity as v

    with bg.active("proxy" if early else "lagged"):
        b = bank.restore("early_menu" if early else "technical")
        v.generate(b.a, b, early, True)
        v.run(b, early, v.AT)


def main():
    init()
    task = sys.argv.pop(1)
    if task == "constraints":
        build(False)
        build(True)
        return
    with use():
        if task == "base":
            base()
        elif task == "generate":
            generate("--early" in sys.argv)
        elif task == "fine":
            fine("--early" in sys.argv)
        else:
            import_module("." + task, __package__).main()


if __name__ == "__main__":
    main()
