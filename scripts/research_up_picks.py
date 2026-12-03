#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""评估「UP 主选股/ETF 推荐」的持有 1~3 日效果（T+1 开盘买入口径）。

输入：data/up_picks.csv（UTF-8），四列：
    date,name,code,kind
  例：20260512,中际旭创,300308.SZ,stock
      20260603,科创50ETF,588000.SH,etf
  · date = 视频发布日（信号日）；code 可留空，脚本会按 name 用 Tushare 反查
  · kind = stock | etf（默认 stock）

输出：reports/up_picks_eval.md + data/up_picks_eval.json
口径：
  · T+1 开盘买入；持有 1/2/3 个交易日后开盘卖出（三种分别统计）
  · 超额 = 个股收益 − 同期上证收益
  · 按「信号日大盘涨跌 / 宽度」分桶，看他在什么行情下更准
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pickle

import numpy as np

CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_20220104_20261127.pkl"
IN = ROOT / "data" / "up_picks.csv"
OUT_JSON = ROOT / "data" / "up_picks_eval.json"
OUT_MD = ROOT / "reports" / "up_picks_eval.md"


def name_to_code():
    import tushare as ts
    from config.settings import tushare_token
    pro = ts.pro_api(tushare_token())
    b = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
    m = {str(r["name"]).replace(" ", ""): str(r["ts_code"]) for _, r in b.iterrows()}
    try:
        f = pro.fund_basic(market="E", status="L", fields="ts_code,name")
        for _, r in f.iterrows():
            m.setdefault(str(r["name"]).replace(" ", ""), str(r["ts_code"]))
    except Exception as e:  # noqa: BLE001
        print(f"[up_picks] 基金列表不可用：{type(e).__name__}", file=sys.stderr)
    return m


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=str(IN))
    a = ap.parse_args()
    src = Path(a.input)
    if not src.exists():
        print(f"缺输入文件 {src}：请按 date,name,code,kind 四列填好", file=sys.stderr)
        return 2
    rows = list(csv.DictReader(src.open(encoding="utf-8")))
    print(f"[input] {len(rows)} 条")
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    iclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}
    nm = None

    out = []
    for r in rows:
        d = str(r.get("date") or "").strip().replace("-", "")
        code = str(r.get("code") or "").strip()
        name = str(r.get("name") or "").strip()
        if not d or d not in di:
            continue
        if not code:
            if nm is None:
                nm = name_to_code()
            code = nm.get(name.replace(" ", ""), "")
        if not code:
            out.append({"date": d, "name": name, "code": "", "err": "找不到代码"})
            continue
        i = di[d]
        res = {"date": d, "name": name, "code": code}
        for h in (1, 2, 3):
            if i + 1 + h >= len(days):
                continue
            bd, xd = days[i + 1], days[i + 1 + h]
            q0 = (mkt.get(bd) or {}).get(code) or {}
            q1 = (mkt.get(xd) or {}).get(code) or {}
            try:
                entry = float(q0["open"]); exitp = float(q1["open"])
                ixr = iopen.get(xd, 0) / iopen.get(bd, 0) - 1
                r_ = exitp / entry - 1 - 0.0026
                res[f"ret{h}"] = round(r_ * 100, 2)
                res[f"ex{h}"] = round((r_ - ixr) * 100, 2)
            except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
                res[f"err{h}"] = type(e).__name__
        # 市场环境
        q = mkt.get(d) or {}
        pcts = [float(x.get("pct_chg") or 0) for x in q.values()]
        res["idx_pct"] = round((iclose.get(d, 0) / iclose.get(days[i-1], 1) - 1) * 100, 2) if i > 0 else None
        res["breadth"] = round(float(np.mean([1.0 if p > 0 else 0.0 for p in pcts])) * 100, 1) if pcts else None
        out.append(res)

    ok = [x for x in out if x.get("ex1") is not None]
    def stat(key):
        v = [x[key] for x in ok if x.get(key) is not None]
        return {"n": len(v), "win": round(100 * sum(1 for z in v if z > 0) / len(v), 1) if v else None,
                "mean": round(float(np.mean(v)), 2) if v else None}
    summary = {f"h{h}": stat(f"ex{h}") for h in (1, 2, 3)}
    summary["n_rows"] = len(rows)
    summary["n_matched"] = len(ok)

    def bucket(key, edges):
        outb = []
        for lo, hi in edges:
            v = [x[f"ex1"] for x in ok if x.get(key) is not None and lo <= x[key] < hi
                 and x.get("ex1") is not None]
            if v:
                outb.append({"range": f"[{lo},{hi})", "n": len(v),
                             "win": round(100 * sum(1 for z in v if z > 0) / len(v), 1),
                             "mean": round(float(np.mean(v)), 2)})
        return outb
    summary["by_idx_pct"] = bucket("idx_pct", [(-99, -1), (-1, 0), (0, 1), (1, 99)])
    summary["by_breadth"] = bucket("breadth", [(0, 40), (40, 55), (55, 100)])

    OUT_JSON.write_text(json.dumps({"summary": summary, "rows": out}, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# UP 主选股效果（T+1 开盘买入，持有 1/2/3 日）", "",
             f"样本：输入 {summary['n_rows']} 条，匹配 {summary['n_matched']} 条", "",
             "| 持有 | n | 相对上证胜率 | 平均超额 |", "|---|---:|---:|---:|"]
    for h in (1, 2, 3):
        s = summary[f"h{h}"]
        lines.append(f"| {h} 日 | {s['n']} | {s['win']}% | {s['mean']}% |")
    lines += ["", "## 按信号日大盘涨跌", "", "| 区间 | n | 胜率 | 平均超额 |", "|---|---:|---:|---:|"]
    for b in summary["by_idx_pct"]:
        lines.append(f"| {b['range']} | {b['n']} | {b['win']}% | {b['mean']}% |")
    lines += ["", "## 按市场宽度", "", "| 区间 | n | 胜率 | 平均超额 |", "|---|---:|---:|---:|"]
    for b in summary["by_breadth"]:
        lines.append(f"| {b['range']} | {b['n']} | {b['win']}% | {b['mean']}% |")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1)[:1200])
    print("OK", OUT_MD)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
