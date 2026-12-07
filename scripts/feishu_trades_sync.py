#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把现行基准的回测逐笔明细写入飞书「逐笔明细」页签（按卖出日倒序，期末持仓置顶）。

数据源：reports/v7_base_latest.json（唯一现行基准）；名称取 data/live/stock_names.pkl。
口径：前复权价格；毛收益为单笔；扣费净收益=(1+毛)×(1−往返成本)−1；持有交易日按交易日计。
"""
from __future__ import annotations
import json
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import feishu_merged as fm  # noqa: E402

TAB = "逐笔明细"
COLS = ["卖出日", "买入日", "代码", "名称", "板块", "买入价(复权)", "卖出价(复权)",
        "毛收益%", "扣费净收益%", "持有交易日", "退出原因", "触发规则"]


def _names() -> dict:
    p = ROOT / "data" / "live" / "stock_names.pkl"
    return pickle.loads(p.read_bytes()) if p.exists() else {}


def main() -> int:
    base = json.loads((ROOT / "reports" / "v7_base_latest.json").read_text(encoding="utf-8"))
    mkt = pickle.loads((ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl").read_bytes())
    days = sorted(mkt)
    idx = {d: i for i, d in enumerate(days)}
    names = _names()
    cost = float(base.get("cost_all_in_pct_exact") or base.get("cost_all_in_pct") or 0.0) / 100.0

    def net_of(ret_pct):
        return ((1 + ret_pct / 100.0) * (1 - cost) - 1) * 100.0

    def hold_days(a, b):
        if a in idx and b in idx:
            return max(0, idx[b] - idx[a])
        return ""

    rows = [COLS]
    # 期末持仓置顶（最“近”）
    for p in base.get("open_positions") or []:
        ret = (float(p["mark_px"]) / float(p["entry_px"]) - 1) * 100 if p.get("entry_px") else None
        rows.append([
            f"持有中（{p.get('mark_date')} 估值）", p.get("d", ""), p.get("c", ""),
            names.get(p.get("c"), ""), p.get("sector", ""),
            round(float(p["entry_px"]), 3), round(float(p["mark_px"]), 3),
            round(ret, 2) if ret is not None else "", round(net_of(ret), 2) if ret is not None else "",
            hold_days(p.get("d", ""), p.get("mark_date", "")),
            "期末未平仓", "/".join(p.get("exit_rules") or []),
        ])
    trades = sorted(base.get("trades") or [],
                    key=lambda t: (str(t.get("x") or ""), str(t.get("d") or "")), reverse=True)
    for t in trades:
        ret = float(t.get("ret") or 0.0)
        rows.append([
            t.get("x", ""), t.get("d", ""), t.get("c", ""), names.get(t.get("c"), ""),
            t.get("sector", ""),
            round(float(t.get("entry_px") or 0), 3), round(float(t.get("exit_px") or 0), 3),
            round(ret, 2), round(net_of(ret), 2), hold_days(t.get("d", ""), t.get("x", "")),
            t.get("why", ""), "/".join(t.get("exit_rules") or []),
        ])
    rows.append([""] * len(COLS))
    rows.append(["口径", "前复权价格；毛收益为单笔；扣费净收益=(1+毛)×(1−0.36908%)−1；"
                 "排序=卖出日倒序（期末持仓置顶）；持有交易日按交易日计"])
    token, tok = fm.cfg_token()
    sid = fm.ensure_tab(token, tok, TAB, index=4)
    ok = fm.write(sid, token, tok, rows, ncol=len(COLS), nrow=400)
    print(f"{TAB}: {'ok' if ok else '失败'}（共 {len(rows)} 行 = 表头 + {len(rows)-3} 笔明细 + 说明；按卖出日倒序）")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
