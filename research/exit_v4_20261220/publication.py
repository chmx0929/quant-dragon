"""用日期、证券和账户重验每个年度，导出可直接阅读的年度、逐笔和委托证据。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import design as d
from . import extended as ap
from . import funds, route

NAMES = dict(
    zip(
        d.OLD,
        (
            "线上 v4",
            "W",
            "K15W",
            "原均衡组合",
            "双 K 防守各半",
            "双 K 四日",
            "G/K 四日",
        ),
        strict=True,
    )
)
for code, title in (("KK", "双 K"), ("GK", "G/K")):
    for rule, label in (
        ("F_{}_6_25", "快 2 慢 6"),
        ("B_{}_atr33_25", "波幅 33%"),
        ("B_{}_atr50_25", "波幅减半"),
        ("ST_{}_free_reg", "2/5 分批转弱"),
        ("ST_{}_spread_reg", "三档分批"),
        ("BL_{}_nosix_reg", "2/7 转弱"),
        ("C_{}_main", "状态退出"),
        ("X_{}_one6", "扩报价分批"),
        ("Q_{}_fixed", "固定 5/7"),
        ("Q_{}_drift", "原价双时钟"),
        ("Q_{}_signal", "原价新信号"),
        ("Q_{}_even", "各半双时钟"),
        ("Q_{}_trim", "双时钟减半"),
    ):
        NAMES[rule.format(code)] = title + " " + label
    for k, v in {"full": "全组", "spread": "分散", "free": "无预设 6 日"}.items():
        for metric, what in (
            ("gain", "收益上限"),
            ("sharpe", "夏普上限"),
            ("score", "评分首位"),
        ):
            NAMES[f"U_{code}_{k}_{metric}"] = title + " " + v + what

NAMES.update(
    U_KK_free_gain="双 K 5/7 波动转弱",
    U_KK_free_score="双 K 5/7 新信号",
    U_KK_spread_score="双 K 6/7 定时减仓",
    U_KK_full_score="双 K 2/6 改突破",
    U_GK_full_sharpe="G/K 2/6 改突破",
    Q_KK_even="双 K 5/7 各半",
    Q_GK_even="G/K 5/7 各半",
)
FOCUS = (
    "U_KK_free_gain",
    "U_KK_free_score",
    "Q_KK_even",
    "ST_KK_free_reg",
    "U_KK_spread_score",
    "B_KK_atr50_25",
    "B_GK_atr50_25",
    "U_KK_full_score",
    "U_GK_full_sharpe",
)
MAIN = (*d.OLD, *FOCUS)
MORE = (
    "F_KK_6_25",
    "F_GK_6_25",
    "B_KK_atr33_25",
    "B_GK_atr33_25",
    "ST_KK_spread_reg",
    "ST_GK_spread_reg",
    "ST_GK_free_reg",
    "U_GK_free_gain",
    "U_GK_free_score",
    "Q_KK_fixed",
    "Q_KK_drift",
    "Q_KK_signal",
    "Q_GK_even",
    "Q_GK_signal",
)
KEY = (*MAIN, *MORE)
ALL = tuple(dict.fromkeys([*KEY, *route.TAG]))
assert set(ALL) == set(route.TAG) and len(ALL) == 50

for source in funds.BASES:
    original = NAMES[source].replace(" 各半", "")
    for stage, label in [("walk", "顺序配比"), ("frozen", "早期配比")]:
        NAMES[f"P_all_{stage}_{source}"] = original + " " + label
for key in ("Q_KK_signal", "Q_GK_signal"):
    NAMES["P_even_" + key] = NAMES[key] + " 各半"
for key in ("Q_KK_signal", "Q_GK_signal", "Q_GK_even"):
    NAMES["P_10_" + key] = NAMES[key].replace(" 各半", "") + " 十日分配"
for window, (a, b) in funds.GRID:
    if (window, a, b) != (20, 25, 50):
        NAMES[f"P_{window}_{a}_{b}"] = f"双 K 5/7 {window}日 {a}/{b}"
NAMES.update(
    P_fixed_walk_Q_KK_even="双 K 5/7 顺序定比",
    P_fixed_frozen_Q_KK_even="双 K 5/7 早期定比",
    P_fixed_seen_Q_KK_even="双 K 5/7 同段定比",
    P_all_seen_Q_KK_even="双 K 5/7 同段配比",
)
EXTRA = tuple(k for k in NAMES if k.startswith("P_"))
assert len(EXTRA) == 45
SELECTED = (
    "P_all_walk_Q_KK_even",
    "P_all_frozen_Q_KK_even",
    "P_fixed_walk_Q_KK_even",
    "P_all_seen_Q_KK_even",
    "P_5_50_75",
    "P_10_50_75",
    "P_10_25_50",
    "P_10_25_75",
    "P_10_Q_GK_even",
    "P_all_walk_Q_GK_even",
    "P_even_Q_KK_signal",
)
TESTED = (*ALL, *EXTRA)

# 前 95 个标签是较早的行情复核样本，不能因分批试验改变原表。
for f, title in (("KK", "双 K"), ("GK", "G/K")):
    for share in (0, 25, 50, 75, 100):
        NAMES[f"J_{f}_part{share}"] = f"{title} 慢侧信号份额 {share}%"
    NAMES[f"J_{f}_either"] = f"{title} 任一触发"
    NAMES[f"J_{f}_both"] = f"{title} 同晚两项触发"
    for part, method in (("any", "局部全组"), ("split", "局部分批")):
        for k, label in (
            ("family", "综合"),
            ("risk", "夏普"),
            ("gain", "收益"),
            ("shared", "跨族"),
        ):
            NAMES[f"J_{f}_{part}_{k}"] = title + " " + method + label
JOINT = tuple(k for k in NAMES if k.startswith("J_"))
SHOWN = tuple(
    k
    for k in JOINT
    if not k.endswith(("part0", "part100", "any_family", "any_shared", "split_shared"))
)
for f, title in (("KK", "双 K"), ("GK", "G/K")):
    for kind, t in (("all", "局部全选"), ("seven", "中央七选"), ("shared", "共用分批")):
        for method, z in (("walk", "逐期"), ("frozen", "早期冻结")):
            NAMES[f"L_{f}_{kind}_{method}"] = title + " " + t + z
ROLLED = tuple(k for k in NAMES if k.startswith("L_"))
AUDIT = (*TESTED, *JOINT, *ROLLED)
assert len(AUDIT) == len(set(AUDIT)) == 137


def pc(x):
    return f"{x:.2%}" if pd.notna(x) else "—"


def link_table(labels, data):
    def row(r):
        return "| " + " | ".join(str(x) for x in r) + " |"

    assert all(len(r) == len(labels) for r in data)
    return "\n".join(
        [
            row(labels),
            row(["---"] + ["---:"] * (len(labels) - 1)),
            *(row(r) for r in data),
        ]
    )


def begin(name, links=True):
    body = "# " + name + "\n\n"
    if links:
        body += "[研究结论](README.md) · [对照](COMPARE.md) · [年度表](ANNUAL.md) · [买卖规则](METHOD.md) · [参数](POLICIES.md) · [搜索](SEARCH.md) · [风险](RISK.md) · [资金](ALLOCATION.md) · [分批](JOINT.md) · [原始证据](SOURCES.md) · [时序](EVIDENCE.md) · [复算](REPRODUCE.md) · [验证限制](../../docs/A21337_VALIDATION.md)\n\n"
    return body


def blob(s):
    return (s.rstrip() + "\n").encode("utf-8")


def csv(frame):
    return frame.to_csv(index=False, float_format="%.10g", lineterminator="\n").encode(
        "utf-8-sig"
    )


def rank(data, by=()):
    a = data.assign(seq=data.tag.map({v: i for i, v in enumerate(AUDIT)}).fillna(999))
    return (
        a.sort_values(["seq", "tag", *by], kind="stable")
        .drop(columns="seq")
        .reset_index(drop=True)
    )


def years(source=ap):
    z = source.gather("annual")
    y = z[z["mode"].eq("matched") & z.origin.eq(d.b.G)].copy()
    assert set(y.tag) == set(source.overview().index)
    assert (
        not y.duplicated(["tag", "year"]).any() and y.groupby("tag").size().eq(5).all()
    )
    return rank(y, ["year"])


def labeled(frame):
    z = frame.copy()
    z.insert(1, "名称", z.tag.map(NAMES).fillna(z.tag))
    return z


def annual_csv(annual):
    fields = "tag year first last days n w win gain cumulative dd sharpe vol sortino calmar peak trough carry".split()
    rows = labeled(annual[fields])
    rows["year"] = rows.year.map(lambda k: str(k) if k else "注册制后全段")
    for k in ("win", "gain", "cumulative", "dd", "vol"):
        rows[k] *= 100.0
    rows.columns = "标识 名称 年度 首日 末日 交易日数 已平仓笔数 盈利笔数 胜率% 区间收益率% 自注册制起累计收益率% 区间最大回撤% 夏普 年化波动率% 索提诺 卡玛 回撤峰日 回撤谷日 期末持股数".split()
    return csv(rows)


def annual_doc(annual):
    paragraphs = [
        begin("注册制后逐年对照").rstrip(),
        "逐年复合收益以年初净值为基数，累计收益从 2023-04-10 当日空仓开始复合。最大回撤从每年期初重新计峰，整段另算。2023 年仅含 4 月 10 日起，2026 年止于 12 月 4 日。胜率按最后一份的平仓年统计，分批不增加笔数，持仓和 12 笔历史跨年延续。主估价保留早期竞价代理，未扣成本、容量、整手和本金影响。详见[项目数据限制](../../docs/A21337_VALIDATION.md)。",
        "下表首七行为固定对照，之后按退出方式和资金试验分组。完整 [annual.csv](annual.csv) 含所有账户标签的逐年与全段结果。同一经济规则可能以不同来源的名字重复入围。[成交](trades.csv)和[委托](orders.csv)只列重点账户。",
    ]
    for year in (0, 2023, 2024, 2025, 2026):
        f = annual[annual.year.eq(year)].set_index("tag")
        paragraphs.append(
            "## "
            + (
                {
                    0: "全段 887 个交易日",
                    2023: "2023 年 4 月 10 日至年末",
                    2026: "2026 年至 12 月 4 日",
                }.get(year, str(year) + " 年")
            )
        )
        data = []
        for tag in (*KEY, *SELECTED, *SHOWN, *ROLLED):
            r = f.loc[tag]
            data.append(
                [NAMES[tag], f"{r.w}/{r.n}", pc(r.win), pc(r.gain)]
                + ([pc(r.cumulative)] if year else [])
                + [pc(r.dd), f"{r.sharpe:.3f}", pc(r.vol)]
            )
        paragraphs.append(
            link_table(
                ["方案", "盈利/平仓", "胜率", "年内收益" if year else "累计收益"]
                + (["累计收益"] if year else [])
                + ["最大回撤", "夏普", "年化波动"],
                data,
            )
        )
    return blob("\n\n".join(paragraphs))


def transactions(tags=TESTED, source=ap, export=None):
    deals = rank(source.gather("deals", tags), ["buy", "symbol"])
    orders = rank(source.gather("orders", tags), ["day", "wallet", "part"])
    assert not deals.duplicated(["tag", "buy"]).any() and (deals.sell > deals.buy).all()
    assert (deals.signal < deals.buy).all()
    assert not orders.duplicated(
        ["tag", "signal", "day", "wallet", "part", "action"]
    ).any()
    filled = orders[orders.px.gt(0)].copy()
    buys = filled[filled.action.eq("buy")]
    sales = filled[filled.action.eq("sell")]
    assert (buys.low < buys.quote).all() and (buys.px <= buys.quote).all()
    assert (sales.high > sales.quote).all() and (sales.px >= sales.quote).all()
    assert (sales.age >= 2).all() and (sales.day > sales.decided.fillna(0)).all()
    assert (filled.low <= filled.px).all() and (filled.px <= filled.high).all()
    ix = ["tag", "signal", "symbol", "wallet"]
    np.testing.assert_allclose(sales.groupby(ix).ratio.sum(), 1.0, atol=1.0e-9)
    assert len(buys) == len(sales.groupby(ix))
    f = sales.merge(
        buys[ix + ["day"]].rename(columns={"day": "purchase"}),
        on=ix,
        how="left",
        validate="m:1",
    )
    assert (f.day > f.purchase).all()
    assert not f.purchase.isna().any()
    for side, key, fn in ((buys, "buy", "min"), (sales, "sell", "max")):
        obs = side.groupby(ix[:-1]).day.agg(fn)
        expect = deals.set_index(ix[:-1])[key].sort_index()
        pd.testing.assert_series_equal(
            obs, expect, check_names=False, check_dtype=False
        )

    def local(z, fields, columns, percent):
        out = labeled(z[fields.split()])
        for k in percent.split():
            out[k] *= 100.0
        out["leg"] = out.leg.map({0: "领涨", 1: "突破"})
        out.columns = columns.split()
        return csv(out)

    deals["portion"] = deals.growth / deals.tag.map(source.overview().log)
    use_deals = deals[deals.tag.isin(export)] if export is not None else deals
    use_orders = orders[orders.tag.isin(export)] if export is not None else orders
    a = local(
        use_deals,
        "tag signal buy symbol name leg pieces fraction sell first n_sales ret win growth portion",
        "标识 名称 信号日 买入日 证券 当时简称 分支 买入侧数 买入占昨净值% 清仓日 最早卖出日 卖出日期数 个股加权收益% 是否盈利 组合对数收益贡献 对数贡献占比%",
        "ret fraction portion",
    )
    b = local(
        use_orders,
        "tag signal symbol leg wallet day action part age trigger_age decided due why ratio ref quote px open high low upper floor opening direct depth",
        "标识 名称 信号日 证券 分支 账户序号 委托日 方向 批次 持有日 触发日龄 决策日 应卖首日或买日 原因 原股数占比% 参考价分 限价分 成交价分未成0 开盘分 最高分 最低分 涨停分 跌停分 开盘估价 直接竞价 穿价分钟数",
        "ratio",
    )
    x = sales.groupby("tag").agg(parts=("signal", "size"), days=("day", "nunique"))
    x["groups"] = (
        sales.drop_duplicates(["tag", "symbol", "day", "quote"]).groupby("tag").size()
    )
    return {"trades.csv": a, "orders.csv": b}, x, deals, orders
