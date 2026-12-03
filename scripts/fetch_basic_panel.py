# -*- coding: utf-8 -*-
"""拉取 `daily_basic` 的估值/股息/总市值面板（2022 起全历史）。

为什么需要
----------
现有估值因子只有 `pe_ttm`（来自 `pe_panel`）。PB / PS / 股息率是与 PE 不同维度的
价值信号，且 `daily_basic` 一次返回全市场，按日拉取即可，不需要逐票调用。

产物
----
`data/backtest/cache/basic_panel_<start>_<end>.pkl`
    {"dates": [...], "codes": [...], "cols": ["pb","ps_ttm","dv_ttm","total_mv"],
     "mat": float32(D, C, 4), "source": "daily_basic"}
`...pkl.vintage` 记录抓取日、区间、接口与行数（口径凭证，必须与 pkl 一起保留）。

断点续跑
--------
每 200 个交易日写一次 `basic_panel_partial.pkl`；重跑时自动跳过已抓日期。
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
PARTIAL = CACHE / "basic_panel_partial.pkl"
FIELDS = "ts_code,pb,ps_ttm,dv_ttm,total_mv"
COLS = ["pb", "ps_ttm", "dv_ttm", "total_mv"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认取 end 往前 5 年")
    ap.add_argument("--end", default=None, help="默认最近已完成交易日")
    ap.add_argument("--sleep", type=float, default=0.12)
    a = ap.parse_args()

    import scripts.backtest_plan_portfolio as B
    end, _ = B.resolve_trade_date(a.end)
    if not a.start:
        y = int(end[:4]) - 5
        a.start = f"{y}{end[4:]}"
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=end)
    days = [str(d) for d in cal[cal["is_open"] == 1]["cal_date"]]

    done: dict[str, dict] = {}
    if PARTIAL.exists():
        try:
            done = pickle.loads(PARTIAL.read_bytes())
            print(f"[basic] 续跑：已有 {len(done)} 日", file=sys.stderr)
        except (OSError, EOFError, pickle.UnpicklingError, ValueError):
            done = {}

    todo = [d for d in days if d not in done]
    print(f"[basic] 待抓 {len(todo)}/{len(days)} 日", file=sys.stderr)
    for i, day in enumerate(todo):
        try:
            df = pro.daily_basic(trade_date=day, fields=FIELDS)
        except Exception as e:  # noqa: BLE001
            print(f"[basic] {day} 失败：{type(e).__name__}: {str(e)[:60]}", file=sys.stderr)
            time.sleep(1.0)
            continue
        rec = {}
        for _, r in df.iterrows():
            code = str(r["ts_code"])
            rec[code] = (r.get("pb"), r.get("ps_ttm"), r.get("dv_ttm"), r.get("total_mv"))
        done[day] = rec
        if (i + 1) % 100 == 0:
            print(f"[basic] {i + 1}/{len(todo)} 日，累计 {len(done)}", file=sys.stderr)
        if (i + 1) % 200 == 0:
            PARTIAL.write_bytes(pickle.dumps(done))
        time.sleep(a.sleep)

    PARTIAL.write_bytes(pickle.dumps(done))
    all_days = sorted(done)
    codes = sorted({c for rec in done.values() for c in rec})
    ci = {c: i for i, c in enumerate(codes)}
    mat = np.full((len(all_days), len(codes), len(COLS)), np.nan, dtype=np.float32)
    for di, day in enumerate(all_days):
        for code, vals in done[day].items():
            j = ci.get(code)
            if j is None:
                continue
            for k, v in enumerate(vals):
                try:
                    x = float(v)
                    if np.isfinite(x):
                        mat[di, j, k] = x
                except (TypeError, ValueError):
                    continue

    out = CACHE / f"basic_panel_{a.start}_{a.end}.pkl"
    out.write_bytes(pickle.dumps({"dates": all_days, "codes": codes, "cols": COLS,
                                  "mat": mat, "source": "daily_basic"}))
    meta = {"source": "tushare daily_basic", "start": a.start, "end": a.end,
            "n_days": len(all_days), "n_codes": len(codes), "cols": COLS,
            "fetched_at": datetime.now().isoformat(timespec="seconds")}
    out.with_suffix(out.suffix + ".vintage").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[basic] 已保存 {out.name}：{mat.shape}", file=sys.stderr)
    PARTIAL.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
