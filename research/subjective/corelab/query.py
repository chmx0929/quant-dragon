"""直接查完整历史组合表，不重跑选参。键值可用数字或中文标签。"""

from __future__ import annotations

import argparse

import pandas as pd

from .census import evidence
from .common import DICT, OUT, RULE, SLOTS, digest, read
from .waves import TIMEOUT

SORTS = (
    "history_score",
    "pooled_score",
    "floor_total",
    "floor_win",
    "sw_total",
    "fine_total",
    "sw_win",
    "fine_win",
    "peak_dd",
    "sw_short_total",
    "fine_short_total",
)


def filters(items, qualified=False, minimum=0, wave=False):
    if minimum < 0:
        raise ValueError("最少平仓数不能为负")
    out = []
    if qualified:
        out.append(("qualified", "=", True))
    if minimum:
        out.extend([(f"{s}_closed", ">=", minimum) for s in ("sw", "fine")])
    used = set()
    for pair in items:
        k, sep, v = pair.partition("=")
        if wave and k == "timeout" and sep and k not in used:
            if int(v) not in (10, 20, 60, 120, 250, 0):
                raise ValueError("等待上限只能取 10、20、60、120、250 或 0")
            out.append(("wave_timeout", "=", int(v)))
            used.add(k)
            continue
        if not sep or k not in DICT or k in used or (wave and k == "exit"):
            raise ValueError(f"无效或重复维度 {k}")
        used.add(k)
        options = DICT[k]
        if k == "slots":
            choice = int(v)
            valid = choice in SLOTS
        else:
            choice = options.index(v) if v in options else int(v)
            valid = 0 <= choice < len(options)
        if not valid:
            raise ValueError(f"无效参数 {pair}")
        out.append((k, "=", choice))
    return out


def pooled_rows(df, sel, annual_win):
    """同一底层期限在两张表含义不同，按表别做精确筛选。"""
    df = df.copy()
    df["wave_timeout"] = df["exit"].map(TIMEOUT).where(df.wave == 1)
    for k, op, value in sel:
        if k == "exit":
            df = df.loc[df.wave == 0]
        df = df.loc[df[k] >= value if op == ">=" else df[k] == value]
    if annual_win is not None:
        df = df.loc[(df.min_total > 0) & (df.min_win >= annual_win)]
    return df


def query(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--pooled",
        action="store_true",
        help="查合表中满足历史门槛的全部行，默认按合表分",
    )
    parser.add_argument(
        "--annual-win",
        type=float,
        help="限合表，两种来源每年重启累计为正且胜率不低于该百分数",
    )
    scope.add_argument(
        "--wave",
        action="store_true",
        help="查增补的等待行情表，使用 timeout 取代 exit，0 为无期限",
    )
    parser.add_argument("--options", action="store_true", help="列出数字索引和中文参数")
    parser.add_argument(
        "--where", nargs="*", default=[], help="例如 event=1 role=龙头 slots=3"
    )
    parser.add_argument("--sort", choices=SORTS)
    parser.add_argument(
        "--qualified", action="store_true", help="只看满足全期描述条件的行"
    )
    parser.add_argument(
        "--minimum", type=int, default=0, help="两个来源各自的最少已结笔数"
    )
    parser.add_argument("--rows", type=int, default=10)
    parser.add_argument(
        "--export",
        action="store_true",
        help="保存本次前若干行为本机 query.csv，覆盖前一次查询文件",
    )
    a = parser.parse_args(argv)
    if a.annual_win is not None and (not a.pooled or not 0 <= a.annual_win <= 100):
        parser.error("--annual-win 仅限 --pooled，取 0 至 100")
    if a.sort is None:
        a.sort = "pooled_score" if a.pooled else "history_score"
    if (a.pooled and a.sort == "history_score") or (
        not a.pooled and a.sort == "pooled_score"
    ):
        parser.error("合表使用 pooled_score，单独主表或扩展表使用 history_score")
    if a.options:
        for k, vals in DICT.items():
            if (a.wave or a.pooled) and k == "exit":
                print("timeout 10 20 60 120 250 0（只等同类行情）")
                if a.wave:
                    continue
            print(
                k,
                " ".join(f"{i}={v}" for i, v in enumerate(vals))
                if vals
                else str(SLOTS),
            )
        return
    if not 1 <= a.rows <= 100000:
        parser.error("输出行数范围为 1 至 100000")
    try:
        has_timeout = any(v.startswith("timeout=") for v in a.where)
        sel = filters(
            a.where, a.qualified, a.minimum, a.wave or (a.pooled and has_timeout)
        )
    except ValueError as exc:
        parser.error(str(exc))
    evidence()
    if a.pooled:
        path = OUT / "pooled.csv"
        record = OUT / "result_manifest.json"
        if record.exists() and read(record)["files"].get(path.name) != digest(path):
            raise ValueError("合表与本机报告不同")
        df = pooled_rows(pd.read_csv(path), sel, a.annual_win)
    else:
        path = OUT / ("wave_comparison.parquet" if a.wave else "comparison.parquet")
        expected = (
            read(OUT / "wave_leader.json")["grid"]
            if a.wave
            else read(OUT / "leaders.json")["source"]
        )
        if digest(path) != expected:
            raise ValueError("历史组合表已经变化，请先核对实验身份")
        df = pd.read_parquet(path, filters=sel or None)
    match = len(df)
    top = (
        df.sort_values(a.sort, ascending=a.sort == "peak_dd", kind="stable")
        .head(a.rows)
        .copy()
    )
    for k, vals in DICT.items():
        if vals:
            top[k] = top[k].map(dict(enumerate(vals)))
    if a.wave:
        top["exit"] = top.wave_timeout.map(
            lambda n: "只等下一轮" if not n else f"下一轮或{n}日"
        )
    if a.pooled:
        top["exit"] = top.exit_label
    if a.export:
        top.to_csv(OUT / "query.csv", encoding="utf-8-sig", index=False)
        print(OUT / "query.csv")
    print("全期回看，使用过2026年，不代表通过复核。匹配行数", match)
    if not match:
        print("这组交叉条件不在已测网格内，或未通过指定筛选。")
        return
    show = [
        *RULE,
        "sw_closed",
        "sw_win",
        "sw_total",
        "sw_dd",
        "fine_closed",
        "fine_win",
        "fine_total",
        "fine_dd",
        "qualified",
    ]
    if a.pooled:
        show = ["place", *show, "min_total", "min_win"]
    if a.sort not in show:
        show.append(a.sort)
    print(top[show].head(100).round(3).to_string(index=False))
