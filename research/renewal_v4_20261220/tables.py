"""只从封存表生成面向读者的年度对照和逐笔索引，整理时不再调用模拟器。"""

import math
from functools import lru_cache

import numpy as np
import pandas as pd

from . import inputs, storage

BASE = list(inputs.OLD)
MAIN = BASE + "GH40 GH45 M40 M45 P45".split()
CORE = BASE + ["GH40", "GH45", "M40", "M45", "P45", "N45", "C45", "Peak"]
EXTRA = ["G45", "H45", "B20", "B35", "T_mean", "T_raw", "T_pressure"]
ALL = CORE + EXTRA
N = {
    "v4": "线上 v4",
    "KK4": "双 K 四日",
    "J": "慢侧分批",
    "Peak": "Peak 高分点",
    "C45": "C45 只关换股",
    "T_mean": "时序均值",
    "T_raw": "时序高点",
    "T_pressure": "时序压力",
}
PERIODS = (
    ("strict", inputs.FIRST, "注册制后"),
    ("recent", inputs.DIRECT, "直接竞价资料期"),
)
LIMIT = "[历史资料与回测限制](../../docs/A21337_VALIDATION.md)适用于本页全部读数。均为离线模拟，忽略费用、整手和容量。"
CROSS = {
    "performance": "confirm",
    "pressure": "confirm",
    "execution": "confirm",
    "ablate": "effects",
    "attribution": "effects",
    "bridge": "effects",
    "omission": "misspair",
    "failure": "incidents",
    "sensitivity": "probe",
    "eras": "pastpair",
    "resample": "confirm",
    "timing": "whenpair",
}


@lru_cache(maxsize=64)
def data(section, table):
    key = CROSS.get(section)
    original = storage.get(section, table)
    if not key and section != "rolling":
        return original
    if section == "rolling":
        from .pair import archived

        more = archived(table)
    else:
        more = storage.get(key, ("stress_" if section == "pressure" else "") + table)
    return pd.concat(
        [original, more[more.tag.isin(["GH40", "GH45"])]], ignore_index=True
    )


def label(k):
    return N.get(k, k)


def date(d):
    if pd.isna(d) or d <= 0:
        return "—"
    x = str(int(d))
    return x[:4] + "-" + x[4:6] + "-" + x[6:]


def pct(x, sign=False):
    if pd.isna(x):
        return "—"
    return ("{:+.2%}" if sign else "{:.2%}").format(x)


def number(x):
    return f"{x:.2f}" if math.isfinite(x) else "—"


def result(v, with_n=True):
    win = (f"{int(v.w)}/{int(v.n)} · " if with_n else "") + pct(v.win)
    return f"{win} / {pct(v.gain, True)} / {pct(v.dd)}"


def table(cols, rows, left=1):
    def line(r):
        assert len(r) == len(cols)
        return "| " + " | ".join(str(k) for k in r) + " |"

    return "\n".join(
        [
            line(cols),
            line(["---" if i < left else "---:" for i in range(len(cols))]),
            *map(line, rows),
        ]
    )


def join(parts):
    return "\n\n".join(parts).strip() + "\n"


def frame(x, keys=CORE):
    d = x.set_index("tag")
    assert not d.index.duplicated().any()
    return d.loc[keys]


def full():
    a = data("performance", "annual").assign(source="strict")
    a.loc[a["sample"].isin(["main", "recent_original"]), "source"] = "old"
    x = data("eras", "annual")
    u = storage.get("bounds", "annual")
    u = u[u.bound != "same"].copy()
    u["sample"] = u.start.map({inputs.FIRST: "reg_minute", inputs.DIRECT: "auc_minute"})
    u["source"] = u.bound
    z = pd.concat([a, x, u], ignore_index=True)
    assert not z.duplicated(["tag", "source", "sample", "year"]).any()
    return z


def audit(x):
    # 按年首净值计收益，跨年平仓只按最后一侧彻底退出那年的次数记胜负。
    for _, f in x.groupby(["sample", "source", "tag"]):
        h = f[f.year == 0].iloc[0]
        q = f[f.year != 0].sort_values("year")
        assert q.n.sum() == h.n and q.w.sum() == h.w
        np.testing.assert_allclose(
            (1 + q.gain).cumprod() - 1, q.cumulative, rtol=2.0e-10, atol=1.0e-9
        )
        assert (
            abs(h.gain - q.cumulative.iloc[-1]) < 1.0e-7
            and h.dd >= q.dd.max() - 1.0e-10
        )
    g = data("performance", "nav")
    deals = data("performance", "deals")
    for (label, k), f in g.groupby(["sample", "tag"]):
        d = deals[(deals.tag == k) & (deals["sample"] == label)]
        z = x[(x.tag == k) & (x["sample"] == label)]
        assert not d.duplicated(["signal", "buy", "symbol"]).any()
        assert (d.sell.gt(d.buy) | d.sell.eq(0)).all()
        for v in z.itertuples():
            filt = f.day.between(v.first, v.last)
            prev = f.loc[f.day < v.first, "nav"]
            path = np.r_[prev.iloc[-1] if len(prev) else 1.0, f.loc[filt, "nav"]]
            y = d[d.sell.between(v.first, v.last)]
            assert (len(y), int(y.win.sum())) == (v.n, v.w)
            np.testing.assert_allclose(
                [
                    path[-1] / path[0] - 1,
                    1 - (path / np.maximum.accumulate(path)).min(),
                ],
                [v.gain, v.dd],
                rtol=0,
                atol=1.0e-9,
            )
            assert abs(np.log(path[-1]) - np.log(path[0]) - np.log1p(v.gain)) < 1.0e-9
        np.testing.assert_allclose(
            d.growth.sum(), np.log(f.nav.iloc[-1]), rtol=0, atol=1.0e-9
        )


def annual_csv():
    x = full()
    audit(x)
    sample_names = {
        "strict": "注册制后",
        "recent": "直接竞价资料期",
        "main": "注册制后",
        "recent_original": "直接竞价资料期",
        "early": "早段2011至2016",
        "past": "2017至2022",
        "all": "2017起",
        "old_v4": "原v4起点2020",
        "before": "注册制后至竞价资料前",
        "first25": "注册制后至2025年底",
        "reg_minute": "注册制后",
        "auc_minute": "直接竞价资料期",
        "year25": "直接竞价资料期至2025年底",
        "year26": "2026重启",
        "2023full": "2023年初起",
        "2024": "2024年初起",
        "2025": "2025年初起",
    }
    x = x.assign(order=x.tag.map({k: i for i, k in enumerate(ALL)})).sort_values(
        ["sample", "source", "order", "year"]
    )
    cols = {
        "tag": "代码",
        "name": "方案",
        "source": "估价",
        "sample": "窗口",
        "year": "年度",
        "first": "段起日",
        "last": "段末日",
        "days": "交易日",
        "w": "盈利笔数",
        "n": "已平仓",
        "win": "胜率",
        "gain": "本段累计收益率",
        "cumulative": "自窗口起累计收益率",
        "dd": "本段最大收盘回撤",
        "peak": "峰值日",
        "trough": "谷值日",
        "sharpe": "夏普",
        "vol": "年化波动",
        "mean_gross": "平均收盘持仓比例",
        "max_gross": "最高收盘持仓比例",
        "carry": "段末持仓数",
    }
    x["name"] = x.tag.map(label)
    x["source"] = x.source.map(
        {
            "strict": "严格",
            "old": "原估价",
            "all": "首根穿价分钟",
            "post": "仅后段首根穿价分钟",
            "bar_open": "穿价分钟开盘边界",
            "bound_late": "首根穿价并延卖",
        }
    )
    x["sample"] = x["sample"].map(sample_names)
    x["year"] = x.year.map(lambda t: str(t) if t else "全段")
    assert x["sample"].notna().all() and x.order.notna().all()
    return csv(x, cols)


def csv(x, cols):
    return "\ufeff" + x[list(cols)].rename(columns=cols).to_csv(
        index=False, lineterminator="\n", float_format="%.12g"
    )


def year_table(x, who):
    rows = []
    for v in frame(x, who).reset_index().itertuples():
        rows.append(
            [
                label(v.tag),
                f"{int(v.w)}/{int(v.n)}",
                pct(v.win),
                pct(v.gain, True),
                pct(v.cumulative, True),
                pct(v.dd),
                number(v.sharpe),
            ]
        )
    return table(
        ["方案", "盈利/平仓", "胜率", "本段收益", "自起点累计", "本段回撤", "夏普"],
        rows,
    )


def annual():
    parts = [
        "# 年度及分段成绩",
        LIMIT,
        "所有账户从各自窗口起点空仓启动，跨年原样承接现金、历史、持仓与待卖。每笔按同日同股合并，最后一份卖完记一次胜负，盈利门槛为个股复权回报超过 1e−11。按卖出年份计胜率。收益为每日收盘净值复利，年度从上年末计，最大收盘回撤包含上年末峰值。全段回撤跨年连续，不能取年度回撤平均值。夏普计空仓日、242 日年化、无风险利率取零。",
        "注册制后从 [2023 年 4 月 10 日](https://www.sse.com.cn/aboutus/mediacenter/hotandd/c/c_20230404_5719112.shtml) 起。后段从 2025 年 1 月 16 日重启，到 2026 年 12 月 4 日止。严格估价只在后段有直接价量证明时采用开盘成交改善，保留其他严格穿价的盘中成交。它与只许竞价成交的压力口径不同。两个窗口重叠。",
        "另有[全部方案的年度数据](complete_annual.csv)、[严格估价逐笔索引](trades.csv)、[成交压力及日内回撤](RISK.md)、[规则](RULES.md)和[研究总览](README.md)。CSV 中收益和胜率采用小数，0.1 表示 10%。GH 为追加分支组合，Peak 为联合筛选综合分高点，C45 只取消 L45_U 的主动换股。两个严格窗口只有 Peak 期末尚持 000725.SZ，按收盘盯市，未计入胜负。",
    ]
    x = data("performance", "annual")
    for sample, _, title in PERIODS[::-1]:
        s = x[x["sample"] == sample]
        parts.append("## " + title)
        for year in sorted(s.year.unique()):
            y = s[s.year == year]
            parts.append(
                "### "
                + (str(year) + " 年" if year else "全段")
                + "　"
                + date(y.iloc[0]["first"])
                + " 至 "
                + date(y.iloc[0]["last"])
            )
            parts.append(year_table(y, CORE if year else ALL))
    parts += [
        "## 首根穿价分钟复核",
        "保持有效的直接竞价成交。其他交易仍须严格穿价，改在第一根穿价分钟内按买方较高、卖方较低的可行边界重新估价。此处全区间都采用这一约定，首根分钟未覆盖原估价时会改变成本、退出和后续现金。分钟区间不能证明实际成交。详见[估价差额与共同漏单](RISK.md)。",
    ]
    minute = storage.get("bounds", "annual")
    for _, b, title in PERIODS[::-1]:
        y = minute[(minute.start == b) & (minute.bound == "all")]
        parts.append("### " + title + "，首根穿价分钟")
        for year in sorted(y.year.unique()):
            parts.append("#### " + (str(year) + " 年" if year else "全段"))
            parts.append(year_table(y[y.year == year], CORE))
    parts.append("## 旧仓承接与冷启动")
    parts.append(
        "以下每格为盈利笔数/平仓数 · 胜率 / 收益 / 收盘回撤。连续持仓保留 2023 年 4 月 10 日起的账户，切点前一交易日收盘净值为新分母。不同起点即使交易笔数相同，也可能受此前的十二笔历史和跨期净值影响。"
    )
    c = data("performance", "carry")
    y = data("eras", "summary")
    y = y[y.source == "strict"]
    for stamp, f in (
        (inputs.DIRECT, x[(x["sample"] == "recent") & (x.year == 0)]),
        (20260101, y[y["sample"] == "year26"]),
    ):
        u = frame(c[c.cut == stamp])
        v = frame(f)
        parts.append(
            table(
                [date(stamp) + " 起", "连续承接", "空仓重启"],
                [[label(k), result(u.loc[k]), result(v.loc[k])] for k in CORE],
            )
        )
    parts += [
        "## 原估价与旧时期复核",
        "原估价允许较早的开盘代理，供核对前轮报告。2011 至 2016 严格列撤去所有开盘改善，2017 至 2022 也没有近期同级别的竞价证明。早段风险资料缺陷更严重，逐年详见 CSV。下表沿用胜率 / 收益 / 回撤。",
    ]
    for sample in ("main", "recent_original"):
        parts.append(
            "### " + ("注册制后" if sample == "main" else "直接竞价资料期") + "的原估价"
        )
        q = x[x["sample"] == sample]
        years = sorted(q.year.unique())
        parts.append(
            table(
                ["方案"] + [str(j) if j else "全段" for j in years],
                [
                    [label(k)]
                    + [result(frame(q[q.year == j]).loc[k], False) for j in years]
                    for k in CORE
                ],
            )
        )
    ranges = ["early", "past", "before"]
    parts.append(
        table(
            ["严格估价", "2011–2016", "2017–2022", "2023-04-10 至 2025-01-15"],
            [
                [label(k)]
                + [result(frame(y[y["sample"] == z]).loc[k], False) for z in ranges]
                for k in CORE
            ],
        )
    )
    return join(parts)


def transactions():
    deals = data("performance", "deals")
    entries = data("execution", "evidence")
    states = data("performance", "states")
    deals = deals[deals["sample"].isin(["strict", "recent"])].copy()
    states = states[states["sample"].isin(["strict", "recent"])]
    buys = entries[entries.side.eq("buy") & entries.px.gt(0)].copy()
    sales = entries[entries.side.eq("sell") & entries.px.gt(0)].copy()
    keys = ["tag", "sample", "signal", "symbol"]
    assert not deals.duplicated(keys).any()
    assert (sales.age >= 2).all() and (sales.day > sales.trigger).all()
    assert not (sales.frozen | sales.touch).any()
    assert (buys.low < buys.quote).all() and (sales.high > sales.quote).all()
    assert (buys.px <= buys.quote).all() and (sales.px >= sales.quote).all()
    assert not ((entries.day < inputs.DIRECT) & entries.direct).any()
    assert not (entries.direct & (entries.px <= 0)).any()
    assert (entries[entries.direct].cross == 925).all()

    def pack(side, name):
        return (
            side.groupby(keys)
            .direct.agg(["sum", "size"])
            .rename(columns={"sum": name + "_open", "size": name + "_tickets"})
        )

    d = deals.merge(pack(buys, "buy"), on=keys, validate="one_to_one").merge(
        pack(sales, "sell"), on=keys, how="left", validate="one_to_one"
    )
    assert len(d) == len(deals)
    waiting = entries[entries.side.eq("sell") & entries.px.eq(0)].groupby(keys).size()
    slow = sales[sales.wallet.eq(1)].groupby(keys).day.nunique()
    counts = states.groupby(keys).extended.sum()
    for k, x in (("rejected", waiting), ("slow", slow), ("extend", counts)):
        d = d.merge(x.rename(k), on=keys, how="left", validate="one_to_one")
        d[k] = d[k].fillna(0).astype(int)
    for x in ("sell_open", "sell_tickets"):
        d[x] = d[x].fillna(0).astype(int)
    d["state"] = np.where(d.sell > 0, "已平仓", "未平仓盯市")
    d.loc[d.sell == 0, "win"] = np.nan
    d["branch"] = d.leg.map({0: "领涨", 1: "突破"})
    d["buy_kind"] = np.select(
        [d.buy_open == d.buy_tickets, d.buy_open == 0], ["直接竞价", "穿价估算"], "混合"
    )
    d["window"] = d["sample"].map({"recent": "直接竞价资料期", "strict": "注册制后"})
    assert d.branch.notna().all()
    cols = {
        "tag": "方案",
        "window": "窗口",
        "symbol": "股票",
        "branch": "分支",
        "signal": "信号日",
        "buy": "买入日",
        "sell": "最后卖出日",
        "fraction": "买款占前收净值",
        "ret": "合并复权回报",
        "growth": "组合对数贡献",
        "state": "状态",
        "win": "盈利",
        "extend": "续持侧晚数",
        "slow": "右侧卖出日期数",
        "buy_kind": "买入证据",
        "buy_open": "竞价买单数",
        "buy_tickets": "成交买单数",
        "sell_open": "竞价卖单数",
        "sell_tickets": "成交卖单数",
        "rejected": "未成交卖单数",
    }
    return d.sort_values(["sample", "tag", "buy"]), cols


def orders_csv():
    x = data("execution", "evidence")
    cols = {
        "tag": "方案",
        "sample": "窗口",
        "signal": "信号日",
        "symbol": "股票",
        "wallet": "账户侧",
        "side": "方向",
        "part": "份额序号",
        "why": "原因",
        "trigger": "决定日",
        "due": "原应报日",
        "day": "委托日",
        "age": "持有日序",
        "quote": "委托限价分",
        "px": "估算价分",
        "open": "开盘分",
        "low": "日低分",
        "high": "日高分",
        "limit_down": "跌停分",
        "evidence": "证据",
        "depth": "穿价根数",
        "cross": "首次穿价或竞价时刻",
        "compatible": "估价相容时刻",
        "gap": "首根区间外差额分",
        "direct": "直接开盘",
        "price": "竞价原价元",
        "vol": "竞价量",
        "amount": "竞价金额",
        "volume": "通过价量核验",
        "prior": "原开盘标记",
    }
    return csv(x.sort_values(["sample", "tag", "day", "wallet", "side", "part"]), cols)
