"""生成两组探索报告和逐笔 CSV。09:30 成交量代理只用于事后容量诊断。"""
import csv
import json
import math

import numpy as np

from research.discovery.dataset import DATA, END, OUT, PANEL, START, digest, read, save
from research.discovery.small import CAP
from research.discovery.study import CANDIDATES, load_stage, metrics

PROXY = DATA / "auction/auction_o.pkl"
MARKET = DATA / "index/sse_daily.pkl"


def pct(value):
    return "—" if value is None else f"{value:.2f}%"


def table(rows):
    yield "| 方案或期间 | 平仓笔数 | 净胜率 | 笔均净收益 | 账户净收益 | 日最大回撤 | 评分 |"
    yield "|---|---:|---:|---:|---:|---:|---:|"
    for name, row in rows:
        yield (f"| {name} | {row['n']} | {pct(row['win_pct'])} | {pct(row['mean_net_pct'])} | "
               f"{pct(row['net_pct'])} | {pct(row['drawdown_pct'])} | {row['score']:.3f} |")


def participation(proxy, trade, side, factors):
    day, code = trade.get(side), trade["code"]
    if not day:
        return None, ""
    quote = proxy.get(day, {}).get(code) or {}
    px, vol = quote.get("o"), quote.get("vol")
    if not all(q and math.isfinite(q) and q > 0 for q in (px, vol)):
        return None, "无有效报价或成交量"
    if abs(px - trade[side + "_px"]) > .0051:
        return None, "与日线开盘价不符"
    # 按收益等价股数估计卖出规模，以与复权计价的持仓一致。
    factor = factors[day][trade["column"]]
    return 100 * trade["shares"] * float(factor) / trade["factor"] / vol, ""


def detail(family, raw, proxy, caps, factors):
    items = list(raw["trades"])
    if raw["position"]:
        items.append(raw["position"])
    valid, bad = [], 0
    fields = ["code", "signal", "entry", "signal_mv_wan", "cap", "entry_px", "shares", "cost",
              "exit_signal", "trigger", "deferred", "exit", "exit_px", "proceeds", "net_pct",
              "account_pct", "cash_after", "entry_proxy_pct", "entry_issue", "exit_proxy_pct", "exit_issue"]
    with (OUT / f"{family}.csv").open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for trade in items:
            row = dict(trade)
            mv = caps[trade["entry_index"] - 1, trade["column"]]
            if math.isfinite(mv):
                row["signal_mv_wan"] = mv
            for side in ("entry", "exit"):
                volume, reason = participation(proxy, trade, side, factors)
                row[side + "_proxy_pct"] = volume
                row[side + "_issue"] = reason
                if volume is not None:
                    valid.append(volume)
                if reason:
                    bad += 1
            writer.writerow(row)
    return (f"成交两侧分别计数，共 {len(valid) + bad} 次。09:30 代理量缺失或开盘价不符 {bad} 次。"
            f"可比 {len(valid)} 次中，模拟订单超过代理量 10% 的有 {sum(x > 10 for x in valid)} 次，"
            f"超过 100% 的有 {sum(x > 100 for x in valid)} 次。")


def section(family, proxy, caps, factors):
    dev, select, verify = (load_stage(family, s) for s in ("develop", "select", "verify"))
    name = verify["selected"]
    if name != select["selected"] or set(select["period"]) != set(dev["shortlist"]):
        raise ValueError("各阶段的入选名单不一致")
    path = OUT / family / "verify" / f"{name}.json"
    raw = json.loads(path.read_text(encoding="utf8"))
    if metrics(raw, START, END) != verify["full"]:
        raise ValueError("逐笔净值与指标不一致")
    checks = {"select": "2025 筛选", "verify": "2026 复核", "drawdown": "最大回撤",
              "trim": "去最佳三笔", "stress": "双倍滑点"}
    failed = [checks[k] for k, v in verify["checks"].items() if not v]
    verdict = "未达标" if failed else "仅达到探索门槛"
    yield f"## {family} · {name} · {verdict}"
    yield ""
    if failed:
        yield f"未通过的条件包括 {'、'.join(failed)}。"
        yield ""
    yield f"全期净值含期末未平仓 {int(bool(raw['position']))} 笔。分年连续持仓，并按上一交易日净值起算。"
    yield ""
    yield from table([*verify["annual"].items(), ("全期", verify["full"]),
                      ("全期双倍滑点", verify["double_slippage"])])
    yield ""
    yield (f"按账户贡献剔除最赚钱的 3 笔，剩余已平仓交易的复合净收益为 "
           f"{pct(verify['closed_drop_best3_pct'])}。剔除时不补选或重算仓位。")
    yield ""
    yield detail(family, raw, proxy, caps, factors)
    yield ""
    yield f"未成交和估值沿用次数见 [{family} 复核明细]({family}/verify/result.json) 的 `skips`。"
    yield f"另见[逐笔 CSV]({family}.csv) 和[日净值与逐笔记录]({family}/verify/{name}.json)。"
    yield ""
    yield "### 2022 至 2024 年开发期"
    yield ""
    yield from table(dev["period"].items())
    yield ""
    yield "### 2025 年筛选期"
    yield ""
    yield from table(select["period"].items())
    yield ""
    if not select["valid"]:
        yield "筛选期所有入围者均未过线。按既定规则保留评分均值最高者供 2026 年复核。"
        yield ""


def write():
    stock = json.loads((OUT / "inputs.json").read_text(encoding="utf8"))
    sse = read(MARKET)
    market_change = (sse[END]["close"] / sse[START]["close"] - 1) * 100
    with np.load(PANEL, allow_pickle=False) as panel:
        # 日期索引与列号都必须与信号、成交和市值矩阵一致。
        factors = dict(zip(panel["days"].tolist(), panel["factor"]))
    caps = np.load(CAP, allow_pickle=False)
    proxy = read(PROXY)
    lines = [
        "# 自主策略研究 · 两组探索结果",
        "",
        f"区间 {START} 至 {END}，{stock['n_days']} 个交易日。证券主表覆盖 {stock['n_codes']} 只沪深主板股，"
        f"其中 {stock['with_delist_date']} 只在区间内退市。按交易日资格过滤，空窗日计入净值。",
        "",
        f"同期上证综指收盘点位变化 {pct(market_change)}。该价格指数不计股息，且不匹配策略的小市值敞口，"
        "仅作市场背景。",
        "",
        "初始本金 4 万元，100 股一手，单仓。笔均收益按成交成本计算，胜率只计已平仓且扣费后盈利的交易。"
        "账户收益含闲置现金和浮动盈亏，回撤按收盘净值计算，期末未卖出不预扣卖出费用。"
        "统一使用项目当前费率和单边 0.15% 滑点，不追溯历史税率调整。双倍滑点重放为单边 0.30%。",
        "",
        "2025 用于选择，2026 仅复核各组锁定方案，项目其他研究曾使用相同行情。"
        "D02 在 D01 开发期失败后追加。均为预算外探索，不作为独立样本外检验、前向验证或交易信号。",
        "",
        "模拟假定开盘全额成交。09:30 代理量可能含连续竞价，无法证明 09:25 有足够对手盘。"
        "容量诊断采用成交量占比，未回写信号、交易或绩效。卖出股数按复权因子比例估计。"
        "若订单超过代理量，模拟成交假设缺乏支持，应对净收益保持谨慎。",
        "",
    ]
    for family in CANDIDATES:
        lines.extend(section(family, proxy, caps, factors))
    save(OUT / "report_inputs.json", {x.name: digest(x) for x in (PROXY, MARKET, CAP, PANEL)})
    path = OUT / "REPORT.md"
    path.write_text("\n".join(lines), encoding="utf8")
    print("已写入", path)


if __name__ == "__main__":
    write()
