"""生成可离线打开的报告。仅重排已计算的结果，并交叉核实总表、年度和日净值。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .census import evidence
from .common import DICT, FOCUS, OUT, PERIODS, PRIMARY, RULE, read, save
from .evidence import account_dir
from .integrity import manifest
from .ranking import YEARS

LABELS = {
    "frozen": "冻结首名",
    "balanced": "主表均衡",
    "annual": "周二低吸",
    "friday": "周五短持",
    "wave": "合表综合第一",
    "return": "主表累计最高",
    "win": "双源胜率最高",
}
SOURCES = dict(sw="申万二级", fine="细分行业")
PERIOD_NAMES = dict(
    long="连续全期",
    review="2026 重启",
    short="最近 47 日",
    train="2022–2024 开发",
    select="2025 筛选",
)
FIELDS = dict(
    event="板块行情",
    role="核心角色",
    age="确认日龄",
    entry="入场条件",
    rank="排序优先",
    market="市场过滤",
    day="收盘发信号",
    limit="开盘上限",
    cool="卖后复入",
    slots="最多仓数",
    exit="收盘卖点",
)
DETAIL_KEYS = [
    "total",
    "cagr",
    "dd",
    "win",
    "wins",
    "closed",
    "entry_days",
    "open",
    "ex_best",
    "exposure",
    "blocked_buys",
    "blocked_sells",
    "all_win",
    "avg_hold",
    "unrealized",
]


def csv(label):
    return pd.read_csv(OUT / f"{label}.csv", encoding="utf-8-sig")


def records(df):
    return json.loads(
        df.to_json(orient="records", force_ascii=False, double_precision=8)
    )


def profiles():
    target = {
        **read(OUT / "leaders.json")["paths"],
        **read(OUT / "consistency.json")["paths"],
    }
    wave = read(OUT / "wave_leader.json")
    target["wave"] = dict(rule=wave["rule"], desc=wave["description"])
    return {tag: target[tag] for tag in LABELS}


def annual_accounts(rules, df):
    """按每条规则回到原始分表提取年度空仓重启指标，防止与连续账户自然年混用。"""
    out = []
    for tag, v in rules.items():
        rule = v["rule"]
        series = "waves" if tag == "wave" else "history"
        for source in PRIMARY:
            selected = []
            for stage in ("grid", "refine"):
                path = OUT / f"{series}_{stage}_{source}_{rule['event']}.parquet"
                part = pd.read_parquet(
                    path, filters=[(k, "=", int(rule[k])) for k in RULE]
                )
                if len(part):
                    selected.append(part)
            if sum(map(len, selected)) != 1:
                raise ValueError(f"历史表中未唯一找到 {tag} {source}")
            origin = selected[0].iloc[0]
            for w, prefix in (("long", ""), ("review", "2026_"), ("short", "short_")):
                check = df.loc[(tag, source, w)]
                for k in ("total", "wins", "closed", "dd", "open"):
                    np.testing.assert_allclose(
                        check[k], origin[prefix + k], atol=1e-7, rtol=0
                    )
            for y in YEARS:
                vals = {
                    k: origin[f"{y}_{k}"]
                    for k in ("wins", "closed", "dd", "total", "open", "entry_days")
                }
                win = 100 * vals["wins"] / vals["closed"] if vals["closed"] else None
                out.append(dict(strategy=tag, source=source, year=y, **vals, win=win))
    return pd.DataFrame(out)


def timeline(tag, src, w, summary):
    folder = account_dir(tag, src, w)
    path = csv(str((folder / "nav").relative_to(OUT)))
    if (
        len(path) != summary.days
        or not path.date.is_monotonic_increasing
        or path.date.duplicated().any()
        or path.cash.min() < -1e-7
        or path.nav.iloc[0] != 1
    ):
        raise ValueError(f"日净值不完整 {tag, src, w}")
    np.testing.assert_allclose(path.nav, path.cash + path.marked, rtol=0, atol=1e-8)
    np.testing.assert_allclose(
        [100 * (path.nav.iloc[-1] - 1), path.drawdown.max(), path.positions.iloc[-1]],
        [summary.total, summary.dd, summary.open],
        atol=1e-7,
        rtol=0,
    )
    vals = [float(summary[k]) if np.isfinite(summary[k]) else None for k in DETAIL_KEYS]
    return dict(
        folder=folder.relative_to(OUT).as_posix(),
        stats=dict(zip(DETAIL_KEYS, vals, strict=True)),
        nav=path.nav.round(8).to_list(),
        hold=path.positions.astype(int).to_list(),
    ), path.date.to_list()


def readable_pool():
    """合表只读导出，补入 47 日空仓回放的分母、期末仓数和分年回撤。"""
    frame = csv("pooled").sort_values("place")
    tags = read(OUT / "pooled.json")
    if len(frame) != tags["qualified"] or not frame.qualified.all():
        raise ValueError("合表名次不完整")
    table = {
        "历史综合名次": frame.place,
        "研究范围": frame.wave.map({0: "主搜索", 1: "等待下一轮扩展"}),
        "两行业每年均正且胜率均不低于50%": np.where(
            (frame.min_total > 0) & (frame.min_win >= 50), "是", "否"
        ),
    }
    for key in RULE:
        values = DICT[key]
        table[FIELDS[key]] = (
            frame.exit_label
            if key == "exit"
            else (frame[key].map(dict(enumerate(values))) if values else frame[key])
        )
    table["历史综合分"] = frame.pooled_score
    table["最差重启年度累计%"] = frame.min_total
    table["最低重启年度胜率%"] = frame.min_win
    unique = ["wave", *RULE]
    more = [
        "open",
        "cagr",
        "exposure",
        "short_closed",
        "short_open",
        "short_dd",
        *[y + "_dd" for y in YEARS],
    ]
    for src, name in SOURCES.items():
        pieces = []
        for flag, base in enumerate(("history", "waves")):
            part = frame.loc[frame.wave == flag, list(RULE)]
            for path in sorted(OUT.glob(f"{base}_*_{src}_?.parquet")):
                original = pd.read_parquet(path, columns=[*RULE, *more])
                sub = original.merge(
                    part, on=list(RULE), how="inner", validate="one_to_one"
                )
                sub["wave"] = flag
                pieces.append(sub)
        data = frame.merge(
            pd.concat(pieces, ignore_index=True),
            how="left",
            on=unique,
            validate="one_to_one",
        )
        if (
            len(data) != len(frame)
            or not data.place.equals(frame.place)
            or data[more].isna().any().any()
        ):
            raise ValueError("年度及短期补充数据未对齐")
        for k, title in [
            ("total", "全期累计%"),
            ("win", "全期胜率%"),
            ("dd", "全期最大回撤%"),
            ("closed", "全期已结笔数"),
            ("entry_days", "全期入场日数"),
            ("short_total", "47日累计%"),
            ("short_win", "47日胜率%"),
        ]:
            table[name + title] = data[src + "_" + k]
        for k, title in [
            ("cagr", "年化%"),
            ("open", "全期未结"),
            ("exposure", "平均仓位%"),
            ("short_closed", "47日已结"),
            ("short_open", "47日未结"),
            ("short_dd", "47日最大回撤%"),
        ]:
            table[name + title] = data[k]
        for year in YEARS:
            for k, title in [("total", "累计%"), ("win", "胜率%"), ("closed", "已结")]:
                table[name + year + "重启" + title] = data[f"{src}_{year}_{k}"]
            table[name + year + "重启回撤%"] = data[year + "_dd"]
    result = pd.DataFrame(table)
    if result.iloc[:, :15].isna().any().any():
        raise ValueError("中文参数映射缺失")
    result.round(6).to_csv(
        OUT / "组合参数与分年表现.csv", encoding="utf-8-sig", index=False
    )


def content():
    evidence()
    rules = profiles()
    full = pd.concat(
        [csv(file) for file in ("descriptive", "consistent_stats", "wave_stats")],
        ignore_index=True,
    )
    full = (
        full[full.source.isin(PRIMARY)]
        .set_index(["strategy", "source", "period"])
        .sort_index()
    )
    if not full.index.is_unique or len(full) != len(LABELS) * len(PRIMARY) * len(
        PERIODS
    ):
        raise ValueError("重点规则数量异常")
    reset = annual_accounts(rules, full)
    reset.to_csv(OUT / "annual_reset.csv", encoding="utf-8-sig", index=False)
    info = {tag: v["desc"] for tag, v in rules.items()}
    blocks = {}
    dates = {}
    for (tag, src, w), row in full.iterrows():
        block, days = timeline(tag, src, w, row)
        if dates.setdefault(w, days) != days:
            raise ValueError("账户日历不同")
        blocks[f"{tag}-{src}-{w}"] = block
    readable = full.reset_index()[["strategy", "source", "period", *DETAIL_KEYS]].copy()
    for k in RULE:
        readable[FIELDS[k]] = readable.strategy.map(
            {tag: v[k] for tag, v in info.items()}
        )
    readable.to_csv(OUT / "focus.csv", encoding="utf-8-sig", index=False)
    sensitivity = pd.concat(
        [
            csv("sensitivity").rename(columns={"variant": "strategy"}),
            csv("consistent_neighbors"),
            csv("wave_neighbors"),
        ],
        ignore_index=True,
    )
    for key, group in sensitivity[sensitivity.default].groupby(
        ["strategy", "source", "period"]
    ):
        base = full.loc[key]
        for k in ("total", "dd", "win", "closed", "open"):
            np.testing.assert_allclose(group[k].to_numpy(), base[k], atol=1e-7, rtol=0)
    sensitivity.to_csv(OUT / "single_axis.csv", encoding="utf-8-sig", index=False)
    trials = sensitivity[
        [
            "strategy",
            "source",
            "period",
            "dimension",
            "label",
            "default",
            "total",
            "dd",
            "closed",
            "win",
            "open",
        ]
    ]
    evidence_stats = read(OUT / "review.json")
    if (
        evidence_stats["passed"]
        or rules["frozen"]["rule"] != read(OUT / "frozen.json")["rule"]
    ):
        raise ValueError("本报告的说明仅适用当前未通过的冻结记录")
    return dict(
        labels=LABELS,
        sources=SOURCES,
        periods=PERIOD_NAMES,
        fields=FIELDS,
        choice=info,
        blocks=blocks,
        dates=dates,
        focus=FOCUS,
        reset=records(reset),
        trials=records(trials),
        waiting=records(csv("wait_accounts")),
        bench=records(csv("benchmark")),
        dimensions=records(csv("dimensions")),
        joint=records(csv("joint_summary")),
        base=read(OUT / "leaders.json")["count"],
        extra=read(OUT / "wave_leader.json")["count"],
    )


def markdown(data):
    out = [
        "# 核心角色研究 · 本地结果索引",
        "",
        "[打开离线看板](dashboard.html) · [研究结论](../../../research/subjective/CORE_RESULTS.md) · [方法和复现](../../../research/subjective/CORE_METHOD.md)",
        "",
        "冻结第一名未通过 2026 年复核。全期、跨年、等待下一轮的排名均看过复核期。金额归一、零成本，申万为主，细分行业为对照。",
        "",
        "| 研究行 | 来源 | 已结胜率 | 已结 | 期末在仓 | 全期累计 | 最大回撤 | 2026 重启 | 47 日重启 | 证据 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for tag, name in LABELS.items():
        for src, title in SOURCES.items():
            b = data["blocks"]
            x = b[f"{tag}-{src}-long"]
            r = x["stats"]
            yr = b[f"{tag}-{src}-review"]["stats"]["total"]
            short = b[f"{tag}-{src}-short"]["stats"]["total"]
            folder = x["folder"]
            out.append(
                f"| {name} | {title} | {r['win']:.2f}% | {r['closed']:.0f} | {r['open']:.0f} | "
                f"{r['total']:+.2f}% | {r['dd']:.2f}% | {yr:+.2f}% | {short:+.2f}% | "
                f"[日净值]({folder}/nav.csv) · [逐笔]({folder}/trades.csv) |"
            )
    out.extend(
        [
            "",
            "## 复查路径",
            "",
            "- [冻结参数](frozen.json)、[2026 否决条件](review.json)、[年度截断](prefix_checks.csv)、[抽查](audit_development.json)、[开盘核对](open_check.json)、[复权核对](factor_summary.csv)。",
            "- [两来源各期结果](focus.csv)、[逐年重启](annual_reset.csv)、[单参数替换](single_axis.csv)、[维度分布](dimensions.csv)、[历史条件前 200 行](history_top.csv)。",
            "- [中文参数与分年表现](组合参数与分年表现.csv)、[合表历史达标行](pooled.csv)、[行业定义变化](event_summary.csv)、[五个信号星期联合压力](joint_summary.csv)。",
            "- [等待下一轮退出](wave_top.csv)、[等待行情时长分组](wave_counts.csv)、[不同卖法的资金账户](wait_accounts.csv)、[同样买点的单票跟踪](wait_entries.csv)。",
            "- [申万角色](roles_sw.csv)、[细分行业角色](roles_fine.csv)、[可见概念角色](roles_ths.csv)、[同业配对](pairs.csv)、[日期分块区间](matched_intervals.csv)、[周五时段分解](friday_split.csv)。",
            "- [全量主表](comparison.parquet)与[全量增补表](wave_comparison.parquet)可用命令行查询。需要先在项目根目录运行。",
            "",
            "```powershell",
            "python -m research.subjective.corelab query --where role=弹性 slots=3 --minimum 150 --rows 10",
            "python -m research.subjective.corelab query --wave --where timeout=120 --minimum 75 --rows 10",
            "```",
            "",
        ]
    )
    return "\n".join(out)


def report(threads=1):
    data = content()
    readable_pool()
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf8")
    if template.count("/*CONTENT*/") != 1:
        raise ValueError("报告模板不完整")
    payload = json.dumps(
        data, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).replace("<", "\\u003c")
    (OUT / "dashboard.html").write_text(
        template.replace("/*CONTENT*/", payload), encoding="utf8"
    )
    (OUT / "REPORT.md").write_text(markdown(data), encoding="utf8")
    save(OUT / "result_manifest.json", manifest())
    print(OUT / "dashboard.html", len(data["blocks"]), "份核对过的账户")
