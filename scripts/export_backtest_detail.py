# -*- coding: utf-8 -*-
"""生成回测逐笔明细 docs/BACKTEST_DETAIL.md（数据源 research/rebuild/base_entryoff.json）。

★ 2026-12-04 修正：模块 docstring 原写「数据源 sent4_lag1.json」，但 `SRC` 实际指向
  `base_entryoff.json`（86 笔 / +1831.05%）；而 sent4_lag1.json 是 78 笔 / +1400.51%
  的另一套口径（gate=on）。照旧注释重跑会得到另一张表 ⇒ 已改正为与代码一致的来源。
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
SRC = ROOT / "reports" / "v7_base_latest.json"   # ★ 固定指针：每次定稿基准后覆盖此文件
OUT = ROOT / "docs" / "BACKTEST_DETAIL.md"


def main() -> int:
    d = json.loads(SRC.read_text(encoding="utf-8").replace("NaN", "null"))
    trades = d["trades"]
    mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(mkt)
    idx = {x: i for i, x in enumerate(days)}
    try:
        names = {k: v.get("name", "") for k, v in
                 pickle.loads((ROOT / "data" / "backtest" / "cache" / "pit_stock_meta.pkl").read_bytes())["stocks"].items()}
    except Exception as exc:  # noqa: BLE001
        print("[warn] 名称表读取失败:", exc, file=sys.stderr)
        names = {}
    rows = []
    for n, t in enumerate(trades, 1):
        b, x, c = str(t["d"]), str(t["x"]), t["c"]
        rows.append({
            "n": n, "buy": b, "sell": x, "code": c, "name": names.get(c, c),
            "sector": t.get("sector") or "", "entry": float(t["entry_px"]),
            "exit": round(float(t["entry_px"]) * (1 + float(t["ret"]) / 100.0), 3),
            "held": idx.get(x, 0) - idx.get(b, 0), "ret": round(float(t["ret"]), 2),
            "why": t.get("why") or "",
        })
    wins = [r for r in rows if r["ret"] > 0]
    losses = [r for r in rows if r["ret"] <= 0]
    avg_win = sum(r["ret"] for r in wins) / len(wins) if wins else 0.0
    avg_loss = sum(r["ret"] for r in losses) / len(losses) if losses else 0.0
    helds = sorted(r["held"] for r in rows)
    med_held = helds[len(helds) // 2] if helds else 0
    cum = float(d["cum"]); mdd = float(d["mdd"]); win = float(d["win"])

    L = []
    L.append("# 回测逐笔明细（v7 现行口径）")
    L.append("")
    L.append("> 数据源 " + str(SRC.relative_to(ROOT)).replace(chr(92), "/")
             + "，由 scripts/export_backtest_detail.py 自动生成，请勿手改。")
    L.append(">")
    # ★ 2026-12-05：买点文案与 config 对齐 —— 此前写「尾盘≤0.5%」而 config 已是 0.95，
    #   且漏了新采纳的「换手率 ≤3× 20日均换手」。参数一律从 config 取，避免再次漂移。
    from config import v7 as _V7
    L.append(f"> 买点：板块近5日≥{_V7.MIN_SEC_RET5:g}% → 上穿MA7 + 涨幅>{_V7.PCT_B:g}% + "
             f"成交额>{_V7.VOL_B:g}×前5日均成交额 + 收盘>MA28 + **换手率 ≤{_V7.TURN_RATIO_MAX:g}× 20日均换手** "
             f"→ 板块强度/板块内当日涨幅最弱(insec) → 尾盘30分钟涨幅≤{_V7.TAIL30_MAX:g}% "
             f"→ 情绪分≥{_V7.SENT_BUY_MIN} → 1仓满仓，次日开盘买入。")
    # ★ 2026-12-05（D10）：卖点文案原来把「1.5× 放量 / 板块跌>2.5% / 情绪 >85」三个数字
    #   全写死了 —— D10 把 `SENT_HOLD_MAX` 改成 95 后，这里仍印 85，正是最典型的「文档漂移」。
    #   现一律从 config 取。
    L.append(f"> 卖点：6 条（大盘破MA7 / 个股破MA7 / 放量下跌 {_V7.EXIT_DUMP_VOL_MULT:g}× / "
             f"板块连弱2日 / 板块放量下跌 {_V7.EXIT_DUMP_VOL_MULT:g}× / 板块跌>{abs(_V7.EXIT_SEC_DROP_PCT):g}%）"
             f"+ 情绪抑制（滞后1日 >{_V7.SENT_HOLD_MAX} 暂缓，不抑制大盘全清），无固定止损，T+1；"
             f"表内收益为**毛收益**（COST=0），净额口径见下；**卖出成交价 = 触发日次日开盘**。")
    L.append("")
    L.append("## 总览")
    L.append("")
    L.append("| 指标 | 数值 |")
    L.append("|---|---:|")
    L.append("| 交易笔数 | " + str(len(rows)) + " |")
    L.append("| 累计收益（毛） | " + format(cum, "+.2f") + "% |")
    if d.get("net_cum") is not None:
        L.append("| 累计收益（**净**，往返 " + format(float(d.get("cost_all_in_pct") or 0), ".4f")
                 + "%） | " + format(float(d["net_cum"]), "+.2f") + "% |")
    if d.get("net_cagr") is not None:
        L.append("| 年化（毛 / 净） | " + format(float(d.get("gross_cagr") or 0), "+.2f") + "% / "
                 + format(float(d["net_cagr"]), "+.2f") + "% |")
    L.append("| 最大回撤 | " + format(mdd, ".2f") + "% |")
    L.append("| 胜率 | " + format(win, ".1f") + "% |")
    L.append("| 平均盈利 / 平均亏损 | " + format(avg_win, "+.2f") + "% / " + format(avg_loss, "+.2f") + "% |")
    L.append("| 盈亏比 | " + format(abs(avg_win / avg_loss) if avg_loss else 0.0, ".2f") + " |")
    L.append("| 持仓交易日（中位） | " + str(med_held) + " 天 |")
    L.append("")
    L.append("## 分年")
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
    L.append("## 逐笔明细")
    L.append("")
    L.append("| # | 买入日 | 卖出日 | 持仓 | 代码 | 名称 | 板块 | 买入价 | 卖出价 | 收益% | 卖出触发 |")
    L.append("|---:|---|---|---:|---|---|---|---:|---:|---:|---|")
    for r in rows:
        L.append("| " + str(r["n"]) + " | " + r["buy"] + " | " + r["sell"] + " | " + str(r["held"]) +
                 " | " + r["code"] + " | " + r["name"] + " | " + r["sector"] +
                 " | " + format(r["entry"], ".2f") + " | " + format(r["exit"], ".2f") +
                 " | " + format(r["ret"], "+.2f") + " | " + r["why"] + " |")
    L.append("")
    # ★ 2026-12-04：名称列取的是**当前名称**（pit_stock_meta.pkl 快照），不是信号日名称。
    #   所以历史成交里会出现「*ST实达 / ST章鼓」这类今天才戴帽的票 —— 回测的 ST 过滤
    #   实际按 `data/alt/name_pit.pkl` 的**信号日 PIT 名称**执行（--st-pit 1，默认开），
    #   当时它们并未 ST。不写这句会让人误判「ST 过滤失效」。
    L.append("> ⚠ 名称列为**当前名称**（非信号日 PIT 名称）：历史上出现过「今天才戴帽」的票"
             "（如 *ST实达、ST章鼓）。回测按信号日 PIT 名称排除 ST/退（`--st-pit 1` 默认开），"
             "成交当时它们并未 ST —— 不要据此认为 ST 过滤失效。")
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
    OUT.write_text(chr(10).join(L), encoding="utf-8")
    print("[detail] rows:", len(rows), "->", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
