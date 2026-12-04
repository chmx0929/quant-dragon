# -*- coding: utf-8 -*-
"""生成回测逐笔明细 docs/BACKTEST_DETAIL.md（数据源 sent4_lag1.json）。"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
SRC = ROOT / "research" / "rebuild" / "base_entryoff.json"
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
    L.append("> 数据源 research/rebuild/sent4_lag1.json，由 scripts/export_backtest_detail.py 自动生成，请勿手改。")
    L.append(">")
    L.append("> 买点：板块近5日≥3% → 上穿MA7 + 涨幅>6% + 量>1.2×5日均量 + 收盘>MA28 → 板块强度/板块内当日涨幅最强(insec) → 尾盘30分钟涨幅≤0.5% → 情绪分≥35 → 1仓满仓，次日开盘买入。")
    L.append("> 卖点：6 条（大盘破MA7 / 个股破MA7 / 放量下跌 / 板块连弱2日 / 板块放量下跌 / 板块跌>2.5%），无固定止损，T+1，毛收益不计成本。")
    L.append("")
    L.append("## 总览")
    L.append("")
    L.append("| 指标 | 数值 |")
    L.append("|---|---:|")
    L.append("| 交易笔数 | " + str(len(rows)) + " |")
    L.append("| 累计收益 | " + format(cum, "+.2f") + "% |")
    L.append("| 最大回撤 | " + format(mdd, ".2f") + "% |")
    L.append("| 胜率 | " + format(win, ".1f") + "% |")
    L.append("| 平均盈利 / 平均亏损 | " + format(avg_win, "+.2f") + "% / " + format(avg_loss, "+.2f") + "% |")
    L.append("| 盈亏比 | " + format(abs(avg_win / avg_loss) if avg_loss else 0.0, ".2f") + " |")
    L.append("| 持仓交易日（中位） | " + str(med_held) + " 天 |")
    L.append("")
    L.append("## 分年")
    L.append("")
    L.append("| 年份 | 笔数 | 年内累计 |")
    L.append("|---|---:|---:|")
    for y in sorted((d.get("by_year") or {}).keys()):
        v = d["by_year"][y]
        L.append("| " + y + " | " + str(v["n"]) + " | " + format(float(v["pnl_pct"]), "+.2f") + "% |")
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
