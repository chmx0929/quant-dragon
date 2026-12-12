# -*- coding: utf-8 -*-
"""从正式基准及其行情快照生成逐笔成交和卖后价格诊断。"""
from __future__ import annotations
import json, pickle, sys
from statistics import median
from math import isfinite
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
SRC = ROOT / "reports" / "v7_base_latest.json"   # ★ 固定指针：每次定稿基准后覆盖此文件
OUT = ROOT / "docs" / "BACKTEST_DETAIL.md"


RULE_NAMES = {"market_break": "大盘破均线", "stock_break": "个股破七日均线",
              "stock_break_ma5": "个股破五日均线", "stock_break_ma9": "个股破九日均线",
              "stock_dump": "个股放量跌", "sector_weak": "板块连弱",
              "sector_dump": "板块放量跌", "sector_drop": "板块大跌",
              "stock_lost_bull_5_10_20": "个股失守均线多头",
              "sector_lost_bull_5_20_60": "板块失守均线多头",
              "trail_give": "峰值回撤", "max_hold": "持有满期",
              "stop_loss": "收盘止损", "minute_stop": "盘中止损"}


def exit_diagnostics(trade, market, days, index):
    """固定已实现交易，标注首次触发后跳空与实际平仓后 1/3/5 个交易日收盘变化。"""
    code = trade["c"]
    signal = trade.get("exit_signal_date")
    exit_day = trade["x"]

    def price(day, field):
        value = ((market.get(day) or {}).get(code) or {}).get(field)
        return float(value) if value and isfinite(value) and value > 0 else None

    def forward(day, horizon, field):
        if day not in index or index[day] + horizon >= len(days):
            return None
        return price(days[index[day] + horizon], field)

    def pct(end, start):
        return (end / start - 1) * 100 if start and end else None

    last_close = price(signal, "close")
    fill = trade.get("exit_px")
    return {"rules": tuple(trade.get("exit_rules") or ()), "signal": signal,
            "gap": pct(forward(signal, 1, "open"), last_close) if signal and signal != exit_day else None,
            "fill_move": pct(fill, last_close) if signal and signal != exit_day else None,
            **{f"forward{h}": pct(forward(exit_day, h, "close"), fill) for h in (1, 3, 5)}}


def format_pct(value):
    return f"{value:+.2f}%" if value is not None else "—"


def exit_tables(rows):
    if not any(r["rules"] for r in rows):
        return ["此版本基准缺少逐笔触发规则及可执行价格，跳过卖后诊断。"]
    fields = ("gap", "fill_move", "forward1", "forward3", "forward5")

    def summary(label, group):
        cells = [label, str(len(group))]
        for field in fields:
            values = [r[field] for r in group if r[field] is not None]
            cells.append(f"{format_pct(median(values))} ({len(values)})" if values else "— (0)")
        return "| " + " | ".join(cells) + " |"

    lines = ["## 卖点触发与卖后价格", "",
             "沿用成交账本的标的和日期。隔夜跳空取首次触发收盘至下一交易日开盘；触发至成交包含延迟执行。"
             "卖后涨跌取实际成交价至卖出日之后第 1、3、5 个交易日收盘的前复权价格变化。"
             "表内为价格变化中位数，括号为该列有效笔数。停牌、无报价及样本结束后的观察记为缺失。", "",
             "| 触发分组 | 交易笔数 | 隔夜跳空 | 触发至成交 | 卖后1日 | 卖后3日 | 卖后5日 |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    lines.append(summary("全部", rows))
    for count, name in ((1, "单条触发"), (2, "同时触发两条及以上")):
        group = [r for r in rows if (len(r["rules"]) == 1 if count == 1 else len(r["rules"]) >= 2)]
        lines.append(summary(name, group))
    for rule, title in RULE_NAMES.items():
        group = [r for r in rows if rule in r["rules"]]
        if group:
            lines.append(summary(title, group))
    lines.extend(["", "分规则统计允许同一笔交易同时出现；这些数字描述已卖股票的后续表现，"
                  "改变卖点后的组合收益还取决于下一次买入。"])
    return lines


def main() -> int:
    d = json.loads(SRC.read_text(encoding="utf-8").replace("NaN", "null"))
    trades = d["trades"]
    with (ROOT / d["meta"]["cache"]).open("rb") as file:
        mkt = pickle.load(file)
    days = sorted(day for day in mkt if day <= d["meta"]["end"])
    idx = {x: i for i, x in enumerate(days)}
    from engine.v7_universe import load_master, stock_name
    master = load_master(d["meta"]["end"])
    rows = []
    for n, t in enumerate(trades, 1):
        b, x, c = str(t["d"]), str(t["x"]), t["c"]
        rows.append({**exit_diagnostics(t, mkt, days, idx),
            "n": n, "buy": b, "sell": x, "code": c, "name": stock_name(master, c, b) or c,
            "sector": t.get("sector") or "", "entry": float(t["entry_px"]),
            "exit": float(t.get("exit_px") or float(t["entry_px"]) * (1 + float(t["ret"]) / 100.0)),
            "held": idx.get(x, 0) - idx.get(b, 0), "ret": round(float(t["ret"]), 2),
            "why": "、".join(RULE_NAMES.get(r, r) for r in (t.get("exit_rules") or [])) or t.get("why") or "",
        })
    wins = [r for r in rows if r["ret"] > 0]
    losses = [r for r in rows if r["ret"] <= 0]
    avg_win = sum(r["ret"] for r in wins) / len(wins) if wins else 0.0
    avg_loss = sum(r["ret"] for r in losses) / len(losses) if losses else 0.0
    helds = sorted(r["held"] for r in rows)
    med_held = helds[len(helds) // 2] if helds else 0
    cum = float(d["cum"]); mdd = float(d["mdd"]); win = float(d["win"])

    L = []
    L.append(f"# P01 冻结研究逐笔明细（{len(rows)} 笔已平仓，含事后成分）")
    L.append("")
    L.append("> 数据源 " + str(SRC.relative_to(ROOT)).replace(chr(92), "/")
             + "，由 scripts/export_backtest_detail.py 自动生成，请勿手改。")
    L.append(">")
    p = d["meta"]["params"]
    from config.fees import report_roundtrip_pct
    from scripts.v7_nav import build_nav
    open_positions = d.get("open_positions") or []
    nav = build_nav(trades, mkt, open_positions=open_positions, cost_pct=report_roundtrip_pct(d),
                    start=d["meta"]["start"], end=d["meta"]["end"])
    study = (d.get("meta") or {}).get("alignment_study") or {}
    risk = study.get("risk") or {}
    sec5 = (f"板块此前五日涨幅≥{p['min_sec_ret5']:g}%"
            if float(p.get("min_sec_ret5", -99)) > -90 else "板块五日涨幅门槛关闭")
    turn = (f"换手率≤{p['turn_ratio_max']:g}×二十日平均换手率"
            if float(p.get("turn_ratio_max", 1e9)) < 1e8 else "换手率上限关闭")
    ma_txt = ""
    _st = str(study.get("stock") or "")
    if _st.startswith("bull_"):
        ma_txt += "，个股 " + ">".join("MA" + x for x in _st.split("_")[1:]) + " 严格多头"
    _ind = str(study.get("industry") or "")
    if _ind.startswith("nonbear_"):
        ma_txt += "，排除板块 " + " < ".join("MA" + x for x in _ind.split("_")[1:]) + " 的严格空头"
    L.append(f"> 信号日全市场涨停家数≥{p['min_limit_up']}，情绪分≥{p['sent_min']:g}；{sec5}；"
             f"个股上穿 MA{p['breakout_ma']}、涨幅>{p['pct_b']:g}%、成交额≥{p['min_amt']/1e8:g}亿元且>{p['vol_b']:g}×前五日均成交额、收盘高于 MA28{ma_txt}；"
             f"{turn}。按板块强度及板块内当日涨幅排序（{p['rank']}）。14:31 至 15:00 的分钟收盘涨幅≤{p['tail30_max']:g}%。次日开盘买入，最多持有 {p['max_pos']} 只。")
    _dis = {x.strip() for x in str(p.get("disable_sell_rules") or "").split(",") if x.strip()}
    _sell_profile = str(study.get("sell") or "")
    if _sell_profile.startswith("m06"):
        _dis.update({"market_break", "sector_weak", "sector_dump", "sector_drop"})
    _sells = []
    if "market_break" not in _dis:
        _sells.append(f"大盘破 MA{p['market_ma']} 全清")
    if int(p.get("exit_ma", 5)) != 7:
        _sells.append(f"个股破 MA{p['exit_ma']}")
    if "stock_dump" not in _dis:
        _sells.append(f"个股放量下跌（>{p['dump_vol_mult']:g}×前5日均额）")
    if "sector_weak" not in _dis:
        _sells.append(f"板块连续 {p['sec_weak_days']} 日走弱")
    if "sector_dump" not in _dis:
        _sells.append("板块放量下跌")
    if "sector_drop" not in _dis:
        _sells.append(f"板块单日涨跌幅<{p['exit_sec_drop']:g}%")
    _sell_name = str(study.get("sell") or "")
    if "stock_lost_bull" in _sell_name:
        _sells.append("个股失守 MA5/10/20 严格多头")
    if "sector_lost_bull" in _sell_name:
        _sells.append("板块失守 MA5/20/60 严格多头")
    if float(risk.get("trail_give") or 0) > 0:
        _sells.append(f"持仓最高收盘回撤≥{risk['trail_give']:g}%")
    if int(risk.get("max_hold") or 0) > 0:
        _sells.append(f"持有满 {risk['max_hold']} 个交易日")
    L.append("> 收盘卖点：" + "、".join(_sells) + f"；上证收盘 ≥ MA7 且滞后 {p['sent_lag']} 个交易日的情绪分 >{p['sent_hold']:g} 时暂缓常规卖点；"
             "卖单在下一可成交开盘执行，未成交时继续占仓。P01 研究口径含事后名单/全额成交假设；逐笔表列毛收益。")
    L.append("> 本表只复现冻结研究，未模拟实盘账户停机。[按当时可知成分重放](PIT_IMPACT_20261211.md)为另一口径。")
    L.append("")
    L.append("## 总览")
    L.append("")
    L.append("| 指标 | 数值 |")
    L.append("|---|---:|")
    L.append("| 已平仓笔数 | " + str(len(rows)) + " |")
    L.append("| 已平仓累计收益（毛） | " + format(cum, "+.2f") + "% |")
    if d.get("net_cum") is not None:
        L.append("| 已平仓累计收益（**净**，往返 " + format(report_roundtrip_pct(d), ".5f")
                 + "%） | " + format(float(d["net_cum"]), "+.2f") + "% |")
    if d.get("net_cagr") is not None:
        L.append("| 年化（毛 / 净） | " + format(float(d.get("gross_cagr") or 0), "+.2f") + "% / "
                 + format(float(d["net_cagr"]), "+.2f") + "% |")
    L.append(f"| 期末未平仓笔数 | {len(open_positions)} |")
    L.append(f"| 含期末持仓估值的累计净收益 | {nav['net_cum_pct']:+.2f}% |")
    L.append(f"| 逐日净值最大回撤 | {nav['mdd_net_nav_pct']:.2f}% |")
    if nav['closed_net_win_pct'] is not None:
        L.append(f"| 已平仓净胜率 | {nav['closed_net_win_pct']:.2f}% |")
    L.append("| 已平仓毛回撤 | " + format(mdd, ".2f") + "% |")
    L.append("| 已平仓毛胜率 | " + format(win, ".1f") + "% |")
    L.append("| 平均盈利 / 平均亏损 | " + format(avg_win, "+.2f") + "% / " + format(avg_loss, "+.2f") + "% |")
    L.append("| 盈亏比 | " + format(abs(avg_win / avg_loss) if avg_loss else 0.0, ".2f") + " |")
    L.append("| 持仓交易日（中位） | " + str(med_held) + " 天 |")
    L.append("")
    L.append("## 分年（已平仓毛收益）")
    L.append("")
    L.append("| 年份 | 笔数 | 年内复利 | （对照）逐笔算术和 |")
    L.append("|---|---:|---:|---:|")
    for y in sorted((d.get("by_year") or {}).keys()):
        v = d["by_year"][y]
        # ★ 2026-12-04：主列改为 `ret_pct`（年内复利，与总收益同口径、可串联）；
        #   `sum_pct` 是旧的逐笔算术累加，仅作对照 —— 5 个算术和相加大约只有真实
        #   累计的 2/3（2022-2026：+1490% vs +2479%），**不可当年度收益读**。
        _ret = v.get("ret_pct", v.get("pnl_pct"))
        _sum = v.get("sum_pct")
        _s = (format(float(_sum), "+.2f") + "%") if _sum is not None else "—"
        L.append("| " + y + " | " + str(v["n"]) + " | " + format(float(_ret), "+.2f") + "% | " + _s + " |")
    L.append("")
    L.extend(exit_tables(rows))
    L.append("")
    rows.sort(key=lambda r: (str(r["buy"]), str(r["sell"])), reverse=True)
    for n, r in enumerate(rows, 1):
        r["n"] = n
    L.append("## 逐笔明细（按买入日倒序）")
    L.append("")
    L.append("| # | 买入→卖出 | 持有 | 代码 | 名称 | 板块 | 买价→卖价 | 收益% | 触发规则 |")
    L.append("|---:|---|---:|---|---|---|---:|---:|---|")
    for r in rows:
        L.append("| " + str(r["n"]) + " | " + r["buy"] + "→" + r["sell"] + " | " + str(r["held"]) +
                 " | " + r["code"] + " | " + r["name"] + " | " + r["sector"] +
                 " | " + format(r["entry"], ".2f") + "→" + format(r["exit"], ".2f") +
                 " | " + format(r["ret"], "+.2f") + " | " +
                 ("、".join(RULE_NAMES.get(k, k) for k in r["rules"]) or r["why"]) + " |")
    L.append("")
    L.append("> 名称取买入日生效的历史名称。信号日和买入日分别校验上市状态、主板身份及风险警示。")
    L.append("")
    L.append("## 逐笔卖后价格（诊断）")
    L.append("")
    L.append("| # | 代码 | 买入日 | 触发规则 | 跳空 | 卖后1日 | 卖后3日 | 卖后5日 |")
    L.append("|---:|---|---|---|---:|---:|---:|---:|")
    for r in rows:
        L.append("| " + str(r["n"]) + " | " + r["code"] + " | " + r["buy"] + " | " +
                 ("、".join(RULE_NAMES.get(k, k) for k in r["rules"]) or r["why"]) + " | " +
                 " | ".join(format_pct(r[k]) for k in ("gap", "forward1", "forward3", "forward5")) + " |")
    L.append("")
    L.append("## 卖出触发条件分布")
    L.append("")
    L.append("| 触发条件 | 笔数 | 平均收益 |")
    L.append("|---|---:|---:|")
    by = {}
    for r in rows:
        by.setdefault(r["why"], []).append(r["ret"])
    for k in sorted(by, key=lambda kk: -len(by[kk])):
        vv = by[k]
        L.append("| " + k + " | " + str(len(vv)) + " | " + format(sum(vv) / len(vv), "+.2f") + "% |")
    L.append("")
    L.append("> 仅为量化研究参考，不构成投资建议。")
    if d.get("open_positions"):
        L += ["", "## 期末持仓估值", "", "| 代码 | 买入日 | 估值日 | 复权成本 | 估值价格 | 待卖信号日 |",
              "|---|---|---|---:|---:|---|"]
        for t in d["open_positions"]:
            L.append(f"| {t['c']} | {t['d']} | {t['mark_date']} | {t['entry_px']:.3f} | {t['mark_px']:.3f} | {t.get('exit_signal_date') or '—'} |")
    OUT.write_text(chr(10).join(L), encoding="utf-8")
    print("[detail] rows:", len(rows), "->", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
