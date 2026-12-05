#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""9:25 竞价确认（**仅信息展示**：默认 AUCTION_FILTER=0 不拦截；开启后作为买入前最后一道门）。

★ 2026-12-05（D1）：这条规则**过去只存在于本脚本**（阈值写死 `TH = 0.5`），
回测内核完全不知道 ⇒ 研究口径（"不看竞价直接开盘买"）与实盘口径（"竞价走强就放弃"）
静默分叉。现在：
  · 阈值唯一源 = `config/v7.py::AUCTION_MAX_GAIN_PCT`（`AUCTION_FILTER=0` 时本脚本直接放行）；
  · 回测 `topdown_v9.py --auction-max-gain` 执行**同一条规则**，用买入日竞价 K 按 PIT 判定；
  · `pick_v7` 产物带 `auction_max_gain` 字段，推送与看板印的是同一个数。

原结论依据（2026-12-03，**事后剔除口径**，不可直接当规则收益）：
买入日竞价期内「竞价收盘/竞价开盘−1」越大，该笔越差；剔除竞价涨超 0.5% 的 14 笔后
累计 +770.5% → +1017.9%（阈值 0.3/0.8 同样改善）。⚠ 那是「事后删掉几笔」的测算，
不改持仓路径、不允许空仓期换票；接进内核后「买入前拦截 + 等待下一个信号」的真实
数字见 `docs/V7_STRATEGY.md` 的 2026-12-05 记录。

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
from config import v7 as V7  # noqa: E402  阈值单一源
TH = float(V7.AUCTION_MAX_GAIN_PCT)      # 竞价内涨幅上限（%），与回测同一常量
FILTER_ON = bool(int(getattr(V7, "AUCTION_FILTER", 1)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="")
    ap.add_argument("--threshold", type=float, default=TH,
                    help=f"竞价内涨幅上限（%%），默认取 config.AUCTION_MAX_GAIN_PCT={TH:g}")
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
    # config.AUCTION_FILTER=0 ⇒ 闸门关闭（仍打印竞价涨幅，避免"看不见发生了什么"）
    verdict = ("buy" if (not FILTER_ON or auc <= a.threshold) else "skip")
    res = {"date": d, "code": code, "auctionOpen": o, "auctionClose": c,
           "auctionRet": round(auc, 3), "threshold": a.threshold,
           "filter_on": FILTER_ON, "verdict": verdict}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{code} 竞价：开 {o:.2f} → 收 {c:.2f}（{auc:+.2f}%）")
    if not FILTER_ON:
        print(f"结论：竞价闸门已关闭（config.AUCTION_FILTER=0）→ **按计划开盘买入**；"
              f"仅记录竞价涨幅 {auc:+.2f}%")
    elif verdict == "buy":
        print(f"结论：竞价未走强（≤{a.threshold}%）→ **按计划开盘买入**")
    else:
        print(f"结论：竞价走强 {auc:+.2f}% > {a.threshold}% → **今日放弃买入**（回测显示强竞价追买平均亏损）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
