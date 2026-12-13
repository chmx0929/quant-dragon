"""只读查询 P01 联动研究。无参数时列同日历同成本的重点账户。不会生成订单。"""

from __future__ import annotations
import argparse
from datetime import datetime

import pandas as pd

from . import group, labels, study, summary
from .capture import DEST
from research.concept_roles.rotation.common import END, POOLS, START

MAIN = (
    "standard",
    "standard.rotate",
    "standard.peer.priority.all.1-120",
    "standard.peer.require.all.1-120",
    "orig-peer-0-4-0",
    "orig-peer-0-4-39",
    "orig-peer-0-4-19",
    "orig-peer-12-4-19",
    "locked-peer",
    "safety-peer",
    "standard-peer-9-8-19",
    "lower-peer-550-0",
    "lower-peer-550-8",
    "lower-peer-550-19",
    "lower-theme-550-19",
    "cond-peer-0-4-0-1",
    "cond-peer-0-4-19-1",
    "cond-peer-0-4-19-3",
    "cond-theme-0-4-19-1",
    "cond-peer-12-4-19-1",
    "cond-theme-12-4-19-1",
    "cond-peer-12-4-19-3",
    "linked-peer-3-100-flat-0-0",
    "linked-peer-1-100-open",
    "unclassified-peer-550-300-profile-p01-weak",
)
PERIODS = ("full", "train", "screen", "review", "short", "stress")


def key(day):
    v = datetime.strptime(day, "%Y%m%d").strftime("%Y%m%d")
    if v != day or v < START or v > END:
        raise ValueError("不在本次回测日期内")
    return v


def display_summary(period, pattern):
    d = pd.read_csv(summary.SLICES)
    d = d[d["口径"] == summary.PERIODS[period]]
    if pattern:
        d = d[
            d["方案"].str.contains(pattern, regex=False)
            | d["账户"].str.contains(pattern, regex=False)
        ]
    else:
        d = d.set_index("账户").reindex(MAIN).dropna(subset=["方案"]).reset_index()
    if d.empty:
        raise ValueError("没有符合查询的账户或窗口")
    print(
        d[["账户", "口径", "平仓", "盈利", "净胜率%", "累计净收益%", "最大回撤%"]]
        .round(2)
        .to_string(index=False, na_rep="无平仓")
    )
    print("历史探索，2026 已参与选参。P01 与角色研究均按 2026-12-04 截止。")


def mean_text(v):
    return f"{v:+.2f}%" if pd.notna(v) else "无有效样本"


def candidates(source, date):
    """同一天两套单仓的独立拟单，开盘资格只作事后核实。"""
    signals = pd.read_csv(
        DEST / "conditioned/evidence/decisions.csv",
        dtype={"signal": str, "confirmed": str, "next_day": str},
    )
    target = key(date)
    q = signals[(signals.source == source) & (signals.signal == target)]
    if q.empty:
        raise ValueError("本快照的 5.5% 限涨方案在该日期没有可查的收盘候选")
    print(target, source, "按 P01 原名次。0/4/19 和 12/4/19 的仓位独立演进。")
    for r in q.sort_values("rank").itertuples(index=False):
        relation = f"确认 {r.confirmed} 轮次 {int(r.wave)}" if r.wave >= 0 else "无关联"
        print(
            f"#{r.rank} {r.code} 涨 {r.signal_pct:.2f}% {relation}",
            "同群强" if r.strong else "同群未达强势条件",
            "0/4/19",
            r.action_0,
            "12/4/19",
            r.action_12,
        )
        print(
            f"  弹性下跌 {r.flex_down}/{r.flex_n} 均值 {mean_text(r.flex_avg)}",
            f"小弟下跌 {r.followers_down}/{r.followers_n} 均值 {mean_text(r.followers_avg)}",
            "跟随弱" if r.weak else "未触发跟随弱",
        )
    print(q.next_day.iat[0], "仅事后核对开盘资格，受阻不换股")
    for r in q.itertuples(index=False):
        if r.action_0 == "拟买" or r.action_12 == "拟买":
            print(r.code, "开盘通过" if r.eligible_open else "开盘放弃")


def evidence(case, day, code):
    parent = DEST / "conditioned" if case.startswith("cond-") else DEST
    if case.startswith("orig-"):
        parent = DEST / "conditioned/original"
    d = pd.read_parquet(parent / "evidence/days.parquet")
    d = d[d.case == case]
    if code:
        d = d[d.code.str.startswith(code.upper())]
    if day:
        date = key(day)
        # 给定信号、买入日或持仓观察日，展开相应交易从入场到卖点的全部收盘。
        matches = d[(d.signal == date) | (d.entry == date) | (d.day == date)]
        d = d.merge(
            matches[["code", "signal"]].drop_duplicates(), on=["code", "signal"]
        )
    if d.empty:
        raise ValueError("此账户在指定日期或证券上没有入场或持仓决策记录")
    for (stock, signal), part in d.groupby(["code", "signal"]):
        t = part.iloc[0]
        print(
            f"{stock} 信号 {signal} 涨 {t.pct:.2f}%  入场 {t.entry} 开盘涨幅 {t.gap:+.2f}%"
        )
        if t.wave >= 0:
            print(f"行情 {t.wave} {t.group}  确认日 {t.confirm}  身份 {t.roles}")
        else:
            print("无关联，只有回撤和到期可触发")
        for v in part.itertuples():
            print(
                v.day,
                "弹性",
                f"{v.flex_down}/{v.flex_n}",
                "下跌",
                "均值",
                mean_text(v.flex_average),
                "小弟",
                f"{v.followers_down}/{v.followers_n}",
                "下跌",
                "均值",
                mean_text(v.followers_average),
                f"峰值回撤 {v.draw:.2f}%",
                v.reason,
            )
            if v.flex_members:
                print("  弹性", v.flex_members)
            if v.followers_members:
                print("  小弟", v.followers_members)
    print("0/0 代表样本缺失。角色组可以重叠，交易股已剔除。")


def query(opts):
    i, j, k = opts.grid
    if not (
        0 <= i < len(labels.POOLS)
        and 0 <= j < len(labels.BUYS)
        and 0 <= k < len(labels.SELLS)
    ):
        raise ValueError("参数编号超界，可用 --rules 查询")
    lag, age = map(int, opts.window.split("-"))
    data = study.grid(opts.mode, opts.source, lag, age)
    rows = data[(data.pool == i) & (data.buy == j) & (data.sell == k)]
    if len(rows) != 1:
        raise ValueError("当前底表未覆盖该组合，不代表零收益")
    print(labels.describe(opts.grid))
    print("底表", opts.mode, "角色库", opts.source, "距确认交易日", opts.window)
    if j in (0, 4):
        print("原价格条件 · 信号涨幅 > 6% · 开盘涨幅 < 9.5%")
    elif j == 25:
        print("信号涨幅 > 6% 且 ≤ 9.5% · 开盘涨幅 < 3%")
    show_periods(rows)


def show_periods(rows):
    print("联动网格按窗口重启，回撤按收盘净值，收益和胜率显示百分比")
    r = rows.iloc[0]
    for name, desc in zip(
        PERIODS, ("全期", "开发", "2025", "2026", "47日", "双倍滑点"), strict=True
    ):
        win = (
            ("%.2f%%" % (r[name + "_win"] * 100))
            if r[name + "_closed"]
            else "无已结交易"
        )
        print(
            desc,
            "平仓",
            int(r[name + "_closed"]),
            "胜率",
            win,
            "累计",
            f"{r[name + '_total'] * 100:+.2f}%",
            "回撤",
            f"{r[name + '_dd'] * 100:.2f}%",
        )


def query_extra(opts):
    from .conditioned import FOLDER, NAMES

    pool, gate, sell = opts.extra
    frame = pd.read_parquet(FOLDER / (opts.source + ".parquet"))
    chosen = frame[(frame.pool == pool) & (frame.gate == gate) & (frame.sell == sell)]
    if len(chosen) != 1:
        raise ValueError("5.5% 附加条件不存在，请查 --rules")
    print("标准门", opts.source, "5.5% < 涨幅 ≤ 9.5% · 开盘涨幅 < 3%")
    print(labels.POOLS[pool], NAMES[gate], labels.SELLS[sell])
    show_periods(chosen)


def query_local(opts):
    low, high, opening, sell = opts.local
    frame = pd.read_parquet(DEST / "frontier/local.parquet")
    chosen = frame[
        (frame.source == opts.source)
        & (frame.low == low)
        & (frame.high == high)
        & (frame.gap / 100 == opening)
        & (frame.sell == sell)
    ]
    if len(chosen) != 1:
        raise ValueError("局部表没有该参数，请用百分数并查表内实际取值")
    print(
        f"原排序 · {opts.source} · {low:g}% < 信号日涨幅 ≤ {high:g}% · 开盘 < {opening:g}% ·",
        labels.SELLS[int(sell)],
    )
    show_periods(chosen)


def opportunities(opts):
    df = pd.read_csv(DEST / "opportunity/paired.csv")
    rows = df[
        (df.source == opts.source)
        & (df.stage == "full")
        & (df.sell == opts.opportunity)
    ]
    if rows.empty:
        raise ValueError("未收录该卖点编号，可用 --rules 核对")
    print(
        "全期相同买入配对",
        opts.source,
        labels.SELLS[opts.opportunity],
        "· 允许持仓重叠，不能复利",
    )
    for r in rows.itertuples():
        buy = "原买点" if r.rule == "p01" else "5.5% 限涨限开"
        entry = {"filled": "原卖点买到", "first": "每天首名", "all": "所有能买"}[
            r.scope
        ]
        print(
            buy,
            entry,
            "对照",
            labels.SELLS[r.base],
            r.pairs,
            "笔",
            f"胜率 {r.base_win:.2f}% → {r.win:.2f}%",
            f"笔均差 {r.delta:+.3f}pp · 按日均差 {r.daily:+.3f}pp",
        )
    print("pp 为百分点。先按当晚顺序取首名，开盘未成交不会改选。")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_mutually_exclusive_group()
    actions.add_argument(
        "--check",
        action="store_true",
        help="核验研究代码、价格、参数、网格、日净值与留档",
    )
    actions.add_argument("--rules", action="store_true", help="列候选、买点、卖点编号")
    actions.add_argument("--grid", nargs=3, type=int, metavar=("POOL", "BUY", "SELL"))
    actions.add_argument(
        "--extra",
        nargs=3,
        type=int,
        metavar=("POOL", "GATE", "SELL"),
        help="固定 5.5% 限涨限开后再加候选、入场和卖点，例如 12 4 19",
    )
    actions.add_argument(
        "--local",
        type=float,
        nargs=4,
        metavar=("LOW", "HIGH", "GAP", "SELL"),
        help="查局部表。前三项为百分数，最后一项为卖点编号，例如 5.5 9.5 3 19",
    )
    actions.add_argument(
        "--opportunity", type=int, metavar="SELL", help="查固定入场机会的卖点增量"
    )
    actions.add_argument("--day", help="查已成交的信号、入场或观察日，YYYYMMDD")
    actions.add_argument(
        "--signal", help="查 5.5% 当晚排名、排除和两种单仓拟单，YYYYMMDD"
    )
    actions.add_argument("--find", help="按账户或中文方案名称查找")
    from .conditioned import NAMES
    from .condition_report import SUBJECTS, tag

    cli.add_argument("--code", help="按证券前缀查同一账户持仓和买卖依据")
    cli.add_argument(
        "--case",
        help="配合 --day 或 --code 查询。默认使用所选库的 5.5% 无附加条件主例单仓。",
        choices=[
            f"{kind}-{src}-{s}"
            for kind in ("linked", "strong")
            for src in POOLS
            for s in (1, 3)
        ]
        + [
            tag(source, p, g, 19, n)
            for source in POOLS
            for p, g in SUBJECTS
            for n in (1, 3)
        ]
        + [f"orig-{src}-{pool}-4-19" for src in POOLS for pool in (0, 12)],
    )
    cli.add_argument("--slice", choices=tuple(summary.PERIODS), default="full")
    cli.add_argument("--source", choices=POOLS)
    cli.add_argument(
        "--mode", choices=("standard", "no_concept", "market"), default="standard"
    )
    cli.add_argument(
        "--window",
        choices=[f"{first}-{last}" for first, last in group.WINDOWS],
        default="1-120",
    )
    opts = cli.parse_args()
    if opts.case and not (opts.day or opts.code):
        cli.error("--case 是逐笔证据编号，需配合 --day 或 --code，查账户用 --find")
    if opts.case and opts.source and opts.case.split("-")[1] != opts.source:
        cli.error("--case 中的角色库与 --source 不符")
    if opts.source and not (
        opts.grid
        or opts.extra
        or opts.local
        or opts.opportunity is not None
        or opts.signal
        or opts.day
        or opts.code
    ):
        cli.error("查询账户请用 --find 搜索账户名中的 peer 或 theme")
    opts.source = opts.source or "peer"
    opts.case = opts.case or f"linked-{opts.source}-1"
    if opts.extra and (opts.code or opts.slice != "full"):
        cli.error("--extra 不支持持仓查询或额外截取")
    if opts.code and (
        opts.check
        or opts.signal
        or opts.rules
        or opts.grid
        or opts.local
        or opts.opportunity is not None
        or opts.find
    ):
        cli.error("--code 只能与 --case、--day 一起查持仓证据")
    if not opts.grid and (opts.mode != "standard" or opts.window != "1-120"):
        cli.error("只有 --grid 支持其他底表或身份窗口")
    if opts.slice != "full" and (
        opts.grid
        or opts.local
        or opts.opportunity is not None
        or opts.code
        or opts.day
        or opts.signal
        or opts.rules
        or opts.check
    ):
        cli.error("--slice 用于账户表，不能同时选择网格、证据或检查")
    try:
        if opts.check:
            print("研究归档一致，共", summary.check(), "份。第 6 和第 7 项均未通过。")
        elif opts.rules:
            for label, values in (
                ("候选", labels.POOLS),
                ("买点", labels.BUYS),
                ("卖点", labels.SELLS),
            ):
                print(label)
                for i, v in enumerate(values):
                    print(f"{i:2}  {v}")
            print("附加入场条件（仅限 --extra，统一限涨限开）")
            for i, v in NAMES.items():
                print(f"{i:2}  {v}")
        elif opts.extra:
            query_extra(opts)
        elif opts.grid:
            query(opts)
        elif opts.local:
            query_local(opts)
        elif opts.opportunity is not None:
            opportunities(opts)
        elif opts.signal:
            candidates(opts.source, opts.signal)
        elif opts.day or opts.code:
            evidence(opts.case, opts.day, opts.code)
        else:
            display_summary(opts.slice, opts.find)
    except (FileNotFoundError, ValueError) as e:
        cli.error(str(e))


if __name__ == "__main__":
    main()
