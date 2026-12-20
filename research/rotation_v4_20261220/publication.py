"""研究表从冻结的独立结果读取。生成只用于阅读的中文表，不修改任何历史结果。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd

from research.multi_v4_20261220.audit import name_at, names

from . import storage

ROOT = Path(__file__).resolve().parent
LABELS = {
    "v4": "线上 v4",
    "K15W": "K15W",
    "KK4": "双 K 四日",
    "GK4": "G/K 四日",
    "Q": "双 K 5/7 各半",
    "J": "双 K 5/7 慢侧分批",
    "H0": "H0 关快侧换股",
    "H10": "H10 整笔换股",
    "T30": "T30 分级换股",
    "H75": "H75 半额换入",
    "H80": "H80 整笔 20/80",
    "U80": "U80 质量门 20/80",
    "U80_hold": "U80 关快侧换股",
    "C25": "C25 三窗渐变",
    "L30": "L30 单窗渐变",
    "L35": "L35 单窗渐变",
    "L35_hold": "L35 关快侧换股",
    "L35_part": "L35 分级换股",
    "L35_U": "L35 质量门",
    "P95": "H10 5/95",
    "MaxGain": "全网格累计收益高点",
    "MaxScore": "渐变调拨前的评分高点",
    "MaxSR": "全网格夏普高点",
}
CORE = (
    "v4",
    "K15W",
    "KK4",
    "GK4",
    "Q",
    "J",
    "H0",
    "H10",
    "T30",
    "U80",
    "C25",
    "L30",
    "L35",
    "L35_hold",
    "L35_part",
    "L35_U",
)
WHY = {
    "entry": "常规开仓",
    "expiry": "到期",
    "break_draw": "突破回撤",
    "old_atr": "累计波动",
    "old_price": "三日转弱",
    "old_signal": "新首名且低于峰值",
    "weak": "转弱",
    "end_strong": "续持终止",
    "swap": "同步换入",
    "protect": "利润保护",
    "replace": "候选触发提前卖",
    "stop": "止损",
    "pressure": "压力",
    "pending": "延卖",
    "cash": "只加仓",
}


@lru_cache(None)
def combined(name):
    first = "catalog" if name in ("scenarios", "annual") else "evidence"
    return pd.concat(
        [storage.get(k, name) for k in (first, "challenge", "graded", "frontier")],
        ignore_index=True,
    )


@lru_cache(None)
def chosen(name):
    x = combined(name)
    restrict = x.tag.isin(LABELS)
    if "mode" in x:
        restrict &= x["mode"] == "matched"
    z = x.loc[restrict].copy()
    z["ord"] = z.tag.map({k: i for i, k in enumerate(LABELS)})
    if name != "switches":
        assert set(z.tag) == set(LABELS)
    return (
        z.sort_values("ord", kind="stable").drop(columns="ord").reset_index(drop=True)
    )


def pct(n, sign=False):
    return f"{n:+.2%}" if sign else f"{n:.2%}"


def stamp(n):
    return (
        pd.to_datetime(str(int(n)), format="%Y%m%d").strftime("%Y-%m-%d")
        if n
        else "未清"
    )


def display(symbol, day):
    return name_at(names(), symbol, int(day)) or symbol


def export(frame):
    assert frame.columns.is_unique
    return frame.to_csv(index=False, lineterminator="\n", float_format="%.12g").encode(
        "utf-8-sig"
    )


def annual():
    source = chosen("annual")
    assert (
        not source.duplicated(["tag", "year"]).any() and len(source) == len(LABELS) * 5
    )
    x = source.set_index(["tag", "year"])
    rows = [
        "# 主板注册制以来的逐年对照",
        "",
        "[结论](README.md) · [买卖办法](APPROACH.md) · [换股逐笔](SWITCHES.md) · [风险核验](RELIABILITY.md) · [全部数字](annual.csv) · [历史数据限制](../../docs/A21337_VALIDATION.md)",
        "",
        "2023 年从 [4 月 10 日](https://www.sse.com.cn/aboutus/mediacenter/hotandd/c/c_20230404_5719112.shtml) 开始，2026 年截至 12 月 4 日。共 887 个交易日。所有策略空仓、分支历史为空起步，连续跨年，不在年末平仓。下列收益为不计费用、容量、整手和本金限制的模拟值。早期含竞价代理，无法证明实盘成交。",
        "",
        "合并交易按同一买日、同一股票计算。两侧均清后才按最终卖出年计胜负，分批卖出不会增加笔数。期内收益相对上年末净值，起点以来相对 2023 年 4 月 10 日期初净值。年内回撤将上年末净值纳入高点，全段回撤不中断。夏普按 242 日年化，使用含空仓日的每日收益和样本波动率，无风险利率按零。",
        "",
        "前六行是指定对照。H10 和 L35 的方案分别有关闭快侧换股、分级卖出以及更严格质量门的同条件版本。三种高点均使用整段挑选，只作上界。追加渐变调拨后的[综合评分高点](BOUNDARY.md)另列。其余固定参数也已接触这段历史。",
        "",
    ]
    out = []
    for y in [0, 2023, 2024, 2025, 2026]:
        v = x.loc[("v4", y)]
        rows += [
            f"## {y if y else '全段'}　{stamp(v['first'])} 至 {stamp(v['last'])}",
            "",
            "| 方案 | 胜笔/平仓 | 胜率 | 期内累计收益 | 起点以来 | 最大收盘回撤 | 夏普 |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for k, label in LABELS.items():
            a = x.loc[k, y]
            rows.append(
                f"| {label} | {int(a.w)}/{int(a.n)} | {pct(a.win)} | {pct(a.gain, True)} | {pct(a.cumulative, True)} | {pct(a.dd)} | {a.sharpe:.3f} |"
            )
            out.append(
                [
                    k,
                    label,
                    y or "全段",
                    int(a["first"]),
                    int(a["last"]),
                    int(a.w),
                    int(a.n),
                    a.win,
                    a.gain,
                    a.cumulative,
                    a.dd,
                    int(a.peak),
                    int(a.trough),
                    int(a.recovered),
                    a.sharpe,
                    a.vol,
                    a.mean_gross,
                    a.max_gross,
                    a.worst,
                    a.sortino,
                    a.yearly,
                    a.calmar,
                ]
            )
        rows.append("")
    rows += [
        "## 口径说明",
        "",
        "- 四日指资金调拨的回看期。5/7 是两侧领涨通常的持有天数。L35 的 35 是偏离各半的最大百分点。",
        "- 下方明细使用小数保存收益、回撤、胜率、波动和仓位，负收益保留符号。回撤为正数表示损失深度。峰值、谷底和恢复日期以日终计，0 表示期内未恢复或未适用。",
        "- 当前 v4 正式验证页从 2020 年重新开账。这里统一以注册制首批上市日重启，持仓和最近 12 笔记录会有差异。",
        "- [逐笔买卖](trades.csv) · [每次委托](orders.csv) · [逐日净值](nav.csv) · [复算方法](REPRODUCE.md)",
        "",
    ]
    table = pd.DataFrame(
        out,
        columns="标识 方案 年度 区间首日 区间末日 盈利笔数 平仓笔数 胜率 期内累计收益 起点以来累计收益 最大收盘回撤 峰值日 谷底日 恢复日 年化夏普 年化波动 日均股票仓位 最大收盘仓位 最差单日 索提诺 年化复合收益 卡玛".split(),
    )
    return {"ANNUAL.md": "\n".join(rows).encode(), "annual.csv": export(table)}


def tables():
    deals = chosen("deals")
    orders = chosen("orders")
    nav = chosen("nav")
    assert not nav.duplicated(["tag", "day"]).any()
    assert not deals.duplicated(["tag", "buy", "symbol"]).any()
    assert set(orders.why) <= set(WHY)
    assert ((orders.action == "buy") | (orders.day > orders.decided)).all()
    assert ((orders.action != "sell") | (orders.age >= 2)).all()
    common = ["标识", "方案"]
    all_deals = []
    for x in deals.itertuples():
        all_deals.append(
            [
                x.tag,
                LABELS[x.tag],
                x.signal,
                x.buy,
                x.symbol,
                display(x.symbol, x.signal),
                "领涨" if not x.leg else "突破",
                x.pieces,
                x.swap,
                x.fraction,
                x.first,
                x.sell,
                x.age,
                x.n_sales,
                x.ret,
                x.gain,
                x.growth,
                {1: "赢", 0: "未赢", -1: "未清"}[x.win],
            ]
        )
    times = []
    for x in orders.itertuples():
        proof = "未成交"
        if x.px > 0:
            proof = (
                ("竞价直接" if x.direct else "早期竞价代理")
                if x.opening
                else "非竞价穿价"
            )
        times.append(
            [
                x.tag,
                LABELS[x.tag],
                x.signal,
                x.day,
                x.symbol,
                display(x.symbol, x.signal),
                "左" if not x.wallet else "右",
                "买" if x.action == "buy" else "卖",
                x.decided,
                x.due,
                WHY[x.why],
                x.age,
                x.part,
                x.ratio,
                x.bp,
                x.quote,
                x.px,
                x.ref,
                x.open,
                x.high,
                x.low,
                x.close,
                x.upper,
                x.floor,
                x.depth,
                proof,
            ]
        )
    fills = pd.DataFrame(
        times,
        columns=common
        + "信号日 委托日 股票代码 信号日简称 账户 方向 决策日 原定首报日 原因 持有序号 分份标号 委托比例 报价基点 限价分 模拟成交分 参考价分 开盘分 最高分 最低分 收盘分 涨停分 跌停分 分钟穿价数 价格证据".split(),
    )
    close = pd.DataFrame(
        all_deals,
        columns=common
        + "信号日 买入日 股票代码 信号日简称 分支 成交账户数 同步换入账户数 买入额占前收净值 首卖日 最终卖日 最后持有序号 卖出份次 合并个股收益 初始净值损益 总账户对数贡献 胜负".split(),
    )
    wide = nav.pivot(index="day", columns="tag", values="nav")[list(LABELS)]
    assert len(wide) == 887 and wide.notna().all().all()
    full = combined("annual").copy()
    assert len(full) == 5 * full.tag.nunique()
    return {
        "trades.csv": export(close),
        "orders.csv": export(fills),
        "nav.csv": export(wide.rename_axis("交易日").reset_index()),
        "all_models.csv": export(
            full[
                [
                    "tag",
                    "year",
                    "first",
                    "last",
                    "n",
                    "w",
                    "win",
                    "gain",
                    "cumulative",
                    "dd",
                    "sharpe",
                    "vol",
                    "sortino",
                    "calmar",
                    "mean_gross",
                    "max_gross",
                    "worst",
                ]
            ]
        ),
    }


def switches():
    a = chosen("switches")
    text = [
        "# 同一早晨申报的换股委托与成交依据",
        "",
        "[研究结论](README.md) · [买卖判断](APPROACH.md) · [逐年结果](ANNUAL.md) · [全部换股](switches.csv) · [逐次委托](orders.csv) · [历史限制](../../docs/A21337_VALIDATION.md)",
        "",
        "表内是主估价下的模型委托。每张新股买单只依赖信号日晚间已冻结的现金。买入股和旧股分别估算成交，允许一边落空。价格用元，份额指这次触发卖出的本侧原始股数比例。其他账户对同一股票的持仓仍可保留。\n\n同晨申报，两笔成交可能相隔数小时。例如改用严格估价，2024-02-22 青岛啤酒最早相容的分钟为 09:31，柳工要到 14:54，两者均为行情区间的检查。详见[分钟估价与占款](FILL_TIME.md)和[只改变一次决策](DECISIONS.md)。",
        "",
    ]
    raw = []
    for x in a.itertuples():
        title = display(x.old_symbol, x.held) + " → " + display(x.new_symbol, x.signal)
        evidence = (
            "未成交"
            if not x.price
            else ("直接竞价" if x.direct else "竞价代理")
            if x.opening
            else "穿价"
        )
        raw.append(
            [
                x.tag,
                x.signal,
                x.day,
                x.old_symbol,
                x.new_symbol,
                title,
                x.age,
                x.strength,
                x.quality,
                x.market,
                WHY[x.reason],
                x.fraction,
                x.old_filled,
                x.old_offer,
                x.old_carry,
                x.money,
                x.pre,
                x.freeze,
                x.weight,
                x.quote,
                x.price,
                x.depth,
                evidence,
                x.other,
                x.new_growth,
            ]
        )
    f = pd.DataFrame(
        raw,
        columns="标识 决策日 委托日 原股 新股 换股 持有序号 持仓分 候选分 市况分 原因 触发卖出比例 旧股卖成份次 旧股委托份次 收盘旧仓占前净值 该侧现金占比 旧仓市值占比 冻结占比 买入占比 买限价分 买入分 分钟穿价数 证据 另一侧也买 新仓对数贡献".split(),
    )
    for k in ("H10", "L35", "T30", "L35_U"):
        q = f[f.标识 == k]
        text.extend(
            [
                f"## {LABELS[k]}",
                "",
                "| 委托日 | 换股 | 原股离场原因 | 触发份额 | 旧股卖成/申报 | 新股限价 / 成交 | 证据 | 买款占前净值 |",
                "|---|---|---|---:|---:|---:|---|---:|",
            ]
        )
        for _, x in q.iterrows():
            text.append(
                f"| {stamp(x.委托日)} | {x.换股} | {x.原因} | {x.触发卖出比例:.0%} | {x.旧股卖成份次}/{x.旧股委托份次} | {x.买限价分 / 100:.2f} / {x.买入分 / 100:.2f} | {x.证据} | {pct(x.买入占比)} |"
            )
        text.append("")
    text.extend(
        [
            "## 如何复核",
            "",
            "- 旧仓到期、突破回撤和候选触发提前卖分别记录。只有最后一种直接改变卖出时点。当天有买有卖也可能是旧仓本来就要离场。",
            "- 同步换入占比只计该侧新增，另一侧如有常规买入另算。换股表的新仓对数贡献沿每日账户归因，不能把它当作是否换股的反事实增量。",
            "- [逐笔成交](trades.csv)按买日合并。买入日算第 1 日。卖出日历次明细保留在[委托记录](orders.csv)。未成交价格为 0。触发卖价、限价和行情使用整分。详见[成交假设](RELIABILITY.md)。",
            "",
        ]
    )
    return {"SWITCHES.md": "\n".join(text).encode(), "switches.csv": export(f)}


def make():
    return {**annual(), **tables(), **switches()}


def write():
    info = make()
    if any((ROOT / name).exists() for name in info):
        raise FileExistsError("已有报告，不能覆盖")
    for name, data in info.items():
        with (ROOT / name).open("xb") as f:
            f.write(data)


if __name__ == "__main__":
    write()
