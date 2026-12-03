#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""9:25 竞价确认（买入前最后一道门）。

结论依据（2026-12-03 回测，108 笔）：买入日竞价期内「收盘/开盘-1」越大，该笔越差；
剔除竞价涨超 0.5% 的 14 笔后累计 +770.5% → +1017.9%（阈值 0.3/0.8 同样改善）。

用法：
  python scripts/auction_check.py             # 查今日竞价 + 给出买/不买
  python scripts/auction_check.py --code 002947.SZ
输出：reports/auction_check.json
"""
from __future__ import annotations
import argparse, json, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "reports" / "auction_check.json"
TH = 0.5  # 竞价内涨幅上限（%）


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="")
    ap.add_argument("--threshold", type=float, default=TH)
    a = ap.parse_args()
    code = a.code
    if not code:
        p = ROOT / "reports" / "pick_v7.json"
        if p.exists():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                cands = d.get("candidates") or []
                code = (cands[0] or {}).get("code", "") if cands else ""
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] 读 pick_v7 失败：{exc}", file=sys.stderr)
    if not code:
        print("今日无候选，无需竞价确认")
        OUT.write_text(json.dumps({"date": datetime.now().strftime("%Y%m%d"), "code": None,
                                   "verdict": "no_candidate"}, ensure_ascii=False), encoding="utf-8")
        return 0
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    d = datetime.now().strftime("%Y%m%d")
    df = pro.stk_auction_o(trade_date=d, ts_code=code)
    if df is None or not len(df):
        print(f"{code} 今日竞价数据未就绪（{d}）")
        return 2
    r = df.iloc[0]
    o, c = float(r["open"]), float(r["close"])
    auc = (c / o - 1) * 100 if o > 0 else 0.0
    verdict = "buy" if auc <= a.threshold else "skip"
    res = {"date": d, "code": code, "auctionOpen": o, "auctionClose": c,
           "auctionRet": round(auc, 3), "threshold": a.threshold, "verdict": verdict}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{code} 竞价：开 {o:.2f} → 收 {c:.2f}（{auc:+.2f}%）")
    if verdict == "buy":
        print(f"结论：竞价未走强（≤{a.threshold}%）→ **按计划开盘买入**")
    else:
        print(f"结论：竞价走强 {auc:+.2f}% > {a.threshold}% → **今日放弃买入**（回测显示强竞价追买平均亏损）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
