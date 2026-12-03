# -*- coding: utf-8 -*-
"""近期推荐事后核验：推荐后到底有没有“继续下跌”，以及是买区问题还是选股问题。

口径
----
- 读 `reports/theme_pick_*_preopen.json` 的 `buy_recommendations`；
- 用 Tushare `daily` 取推荐日之后的真实日线；
- 两条入场路径分开算：
  1) **买区挂单**：次日 `low <= buy_high` 才算成交，成交价 `min(open, buy_high)`；
  2) **次日开盘买**：不挂回踩，直接开盘价买（与回测 `entry_at_open` 同口径）；
- 收益算到数据最后一个交易日，不扣费用（诊断用，不是策略回测）。

产物：artifacts/recent_pick_postmortem.json
"""
from __future__ import annotations

import argparse
import glob
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认 20261106")
    ap.add_argument("--end", default=None, help="默认今天")
    a = ap.parse_args()

    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    start = a.start or "20261106"
    recs = []
    for f in sorted(glob.glob(str(ROOT / "reports" / "theme_pick_*_preopen.json"))):
        d = json.loads(Path(f).read_text(encoding="utf-8"))
        date = d.get("date")
        if not date or date < start:
            continue
        for x in d.get("buy_recommendations") or []:
            recs.append({"date": date, "code": x["ts_code"], "name": x["name"],
                         "theme": x.get("theme"), "stage": x.get("theme_stage"),
                         "last": x.get("last_close"), "buy_low": x.get("buy_low"),
                         "buy_high": x.get("buy_high"),
                         "pct": (x.get("cand_metrics") or {}).get("pct_chg")})
    if not recs:
        print("没有推荐记录", file=sys.stderr)
        return 1

    end = a.end or "20261113"
    out = []
    for r in recs:
        df = pro.daily(ts_code=r["code"], start_date=r["date"], end_date=end)
        if not len(df):
            continue
        rows = df.sort_values("trade_date").to_dict("records")
        idx = next((i for i, x in enumerate(rows) if x["trade_date"] >= r["date"]), None)
        if idx is None or idx + 1 >= len(rows):
            continue
        nxt, latest = rows[idx + 1], rows[-1]
        fill = nxt["low"] <= r["buy_high"]
        fill_px = min(nxt["open"], r["buy_high"]) if fill else None
        after = rows[idx + 1:]
        out.append({**r, "next_date": nxt["trade_date"], "next_open": nxt["open"],
                    "fill": fill, "fill_px": fill_px,
                    "latest_date": latest["trade_date"], "latest": latest["close"],
                    "ret_fill": (latest["close"] / fill_px - 1) if fill else None,
                    "ret_open": latest["close"] / nxt["open"] - 1,
                    "mdd_fill": (min(x["low"] for x in after) / fill_px - 1) if fill else None})

    print(f"{'日期':10s}{'股票':8s}{'阶段':6s}{'信号涨幅':>8s}{'买区':>14s}"
          f"{'次日开盘':>8s}{'填单':>4s}{'买区收益':>9s}{'开盘收益':>9s}")
    for x in out:
        print(f"{x['date']:10s}{x['name']:8s}{str(x['stage']):6s}{x['pct']:>+8.2f}"
              f"{x['buy_low']:>6.2f}-{x['buy_high']:<6.2f}{x['next_open']:>8.2f}"
              f"{'是' if x['fill'] else '否':>4s}"
              f"{(x['ret_fill']*100 if x['ret_fill'] is not None else 0):>+8.2f}%"
              f"{x['ret_open']*100:>+8.2f}%")
    filled = [x for x in out if x["fill"]]
    print(f"\n推荐 {len(out)} 条，买区成交 {len(filled)} 条（{len(filled)/len(out)*100:.0f}%）")
    for label, arr in (("买区成交", filled), ("开盘买入", out)):
        rs = [x["ret_fill"] if label == "买区成交" else x["ret_open"] for x in arr]
        rs = [x for x in rs if x is not None]
        if rs:
            print(f"{label}：均收益 {statistics.fmean(rs)*100:+.2f}% / "
                  f"中位 {statistics.median(rs)*100:+.2f}% / "
                  f"胜率 {100*sum(x>0 for x in rs)/len(rs):.0f}%")

    p = ROOT / "artifacts" / "recent_pick_postmortem.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
