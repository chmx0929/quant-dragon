#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书「逐笔明细」页签：实盘真实成交 + 回测已平仓逐笔，按买入日倒序（近的在上）。

数据源：
  · 实盘：data/live/v7_fills.jsonl（buy/sell 配对，真实成交价/数量）
  · 回测：reports/v7_base_latest.json（现行基准；只列已平仓）
口径：实盘价为实际成交价；回测价为前复权价；毛收益为单笔；扣费净收益=(1+毛)×(1−往返成本)−1。
"""
from __future__ import annotations
import json
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import feishu_merged as fm  # noqa: E402
from config import v7 as V7  # noqa: E402

TAB = "逐笔明细"
COLS = ["来源", "买入日", "卖出日", "代码", "名称", "板块", "买入价", "卖出价",
        "毛收益%", "扣费净收益%", "持有交易日", "退出原因", "触发规则"]

RULE_CN = {
    "market_break": "大盘破MA7（全清）",
    "stock_break": "个股破MA7",
    "stock_break_ma5": "个股破MA5",
    "stock_dump": "个股放量下跌",
    "sector_weak": "板块连弱≥2日",
    "sector_dump": "板块放量下跌",
    "sector_drop": "板块单日跌<−2.5%",
    "stop_loss": "灾难止损",
    "minute_stop": "盘中止损",
    "stock_lost_bull": "个股失守MA5/10/20多头",
    "stock_lost_bull_5_10_20": "个股失守MA5/10/20多头",
    "sector_lost_bull": "板块失守MA5/20/60多头",
    "sector_lost_bull_5_20_60": "板块失守MA5/20/60多头",
    "trail_give": "持仓峰值回撤≥5%",
    "max_hold": "持有满3个交易日",
}
WHY_CN = {
    "大盘破MA7": "大盘破MA7（全清）",
    "个股卖点": "个股破均线/放量跌",
    "板块卖点": "板块走弱/放量跌/单日大跌",
}


def _names() -> dict:
    p = ROOT / "data" / "live" / "stock_names.pkl"
    return pickle.loads(p.read_bytes()) if p.exists() else {}


def _industry() -> dict:
    p = ROOT / "research" / "selection_lab" / "industry_map.pkl"
    return pickle.loads(p.read_bytes()) if p.exists() else {}


def _net(ret_pct: float, cost: float) -> float:
    return ((1 + ret_pct / 100.0) * (1 - cost) - 1) * 100.0


def _live_round_trips(days: list[str], names: dict, industry: dict, cost: float) -> list[list]:
    """从成交流水配对买入/卖出（单仓策略，按 FIFO）。"""
    p = ROOT / "data" / "live" / "v7_fills.jsonl"
    if not p.exists():
        return []
    idx = {d: i for i, d in enumerate(days)}
    fills = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            fills.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    fills.sort(key=lambda r: (str(r.get("date") or ""), str(r.get("ts") or "")))
    opens, out = [], []
    for f in fills:
        code, side = f.get("code"), f.get("side")
        if side == "buy":
            opens.append(f)
        elif side == "sell" and opens:
            b = opens.pop(0)
            entry, exit_ = float(b.get("price") or 0), float(f.get("price") or 0)
            if entry <= 0 or exit_ <= 0:
                continue
            ret = (exit_ / entry - 1) * 100
            d0, d1 = str(b.get("date") or ""), str(f.get("date") or "")
            hold = idx[d1] - idx[d0] if d0 in idx and d1 in idx else ""
            reason = str(f.get("reason") or "")
            rule = "板块单日跌<−2.5%" if "板块" in reason else "个股卖点"
            out.append([1, d1, d0, code, names.get(code) or f.get("name") or b.get("name") or "",
                        industry.get(code, ""), round(entry, 3), round(exit_, 3),
                        round(ret, 2), round(_net(ret, cost), 2), hold,
                        "板块卖点（实盘盘中执行）" if "板块" in reason else "个股卖点（实盘）",
                        f"{rule}（实盘）"])
    return out


def main() -> int:
    base = json.loads((ROOT / "reports" / "v7_base_latest.json").read_text(encoding="utf-8"))
    mkt = pickle.loads((ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl").read_bytes())
    days = sorted(mkt)
    idx = {d: i for i, d in enumerate(days)}
    names, industry = _names(), _industry()
    cost = float(base.get("cost_all_in_pct_exact") or base.get("cost_all_in_pct") or 0.0) / 100.0

    rows = [COLS]
    live = _live_round_trips(days, names, industry, cost)
    live = [r for r in live if str(r[2]) >= V7.RULE_EFFECTIVE_DATE]  # P01 起才入表，train_net 历史实盘不混入
    # 实盘行：来源/买入日/卖出日/...
    for r in live:
        rows.append(["实盘", r[2], r[1]] + r[3:])

    trades = sorted(base.get("trades") or [],
                    key=lambda t: (str(t.get("d") or ""), str(t.get("x") or "")), reverse=True)
    for t in trades:
        ret = float(t.get("ret") or 0.0)
        rules = "、".join(RULE_CN.get(r, r) for r in (t.get("exit_rules") or []))
        rows.append(["回测", t.get("d", ""), t.get("x", ""), t.get("c", ""),
                     names.get(t.get("c"), ""), t.get("sector", ""),
                     round(float(t.get("entry_px") or 0), 3), round(float(t.get("exit_px") or 0), 3),
                     round(ret, 2), round(_net(ret, cost), 2),
                     (idx[t["x"]] - idx[t["d"]]) if t.get("x") in idx and t.get("d") in idx else "",
                     WHY_CN.get(t.get("why"), t.get("why") or ""), rules])
    # 回测中期末未平仓若未被实盘覆盖，仍以「回测-持有中」列出；否则只按实盘列
    live_codes = {r[3] for r in rows[1:] if r[0] == "实盘"}
    for p in base.get("open_positions") or []:
        if p.get("c") in live_codes:
            continue
        ret = (float(p["mark_px"]) / float(p["entry_px"]) - 1) * 100 if p.get("entry_px") else None
        rows.append(["回测", p.get("d", ""), f"持有中（{p.get('mark_date')} 估值）", p.get("c", ""),
                     names.get(p.get("c"), ""), p.get("sector", ""),
                     round(float(p["entry_px"]), 3), round(float(p["mark_px"]), 3),
                     round(ret, 2) if ret is not None else "", round(_net(ret, cost), 2) if ret is not None else "",
                     (idx[p["mark_date"]] - idx[p["d"]]) if p.get("mark_date") in idx and p.get("d") in idx else "",
                     "期末未平仓", "、".join(RULE_CN.get(r, r) for r in (p.get("exit_rules") or []))])
    _data = rows[1:]
    _data.sort(key=lambda r: (str(r[1]), str(r[2]), r[0] == "实盘"), reverse=True)
    rows = [COLS] + _data
    rows.append([""] * len(COLS))
    rows.append(["口径", "实盘=真实成交价（data/live/v7_fills.jsonl，只取价格）；回测=前复权价（reports/v7_base_latest.json，仅已平仓）；"
                 "毛收益为单笔；扣费净收益=(1+毛)×(1−0.36908%)−1；排序=买入日倒序（同日按卖出日）"])
    if not live:
        rows.append(["说明", f"P01 自 {V7.RULE_EFFECTIVE_DATE} 起记账；更早的 train_net 实盘成交（002947 恒铭达 12-01→12-04）不纳入本表，"
                             "历史流水仍在 data/live/v7_fills.jsonl 留档"])
    token, tok = fm.cfg_token()
    sid = fm.ensure_tab(token, tok, TAB, index=5)
    ok = fm.write(sid, token, tok, rows, ncol=len(COLS), nrow=400)
    print(f"{TAB}: {'ok' if ok else '失败'}（共 {len(rows)} 行：表头 + {len(rows)-2-len([r for r in rows if r and r[0] in ('口径','说明')])} 条明细 + 说明）")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
