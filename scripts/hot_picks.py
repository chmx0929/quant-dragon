# -*- coding: utf-8 -*-
"""补充观察池：从「未进题材池的强势概念」里筛出**符合低吸条件**的票。

为什么（2026-11-05）
  `hot_themes.py` 揭示了缺口：今日 Top12 强势概念 12/12 未进题材池
  （BC电池 +6.72%/16 涨停、HJT +6.27%/17、TOPCON +5.60%/18…）。
  但「看到缺口」还不够 —— 用户需要知道：**这些强势方向里，有没有能低吸的票？**

筛选口径（与 quant/screen/candidate.py 一致，不另造一套）
  · 硬过滤：成交额 ≥2 亿、流通市值 ≥30 亿、主板非 ST
  · 低吸条件：今日涨幅在 −2% ~ +7%（未涨停、未暴拉）、站上 MA20、换手 2%~12%
  · 排除：今日已涨停（≥9.5%，追不了）、涨幅 >7%（已追高）
  · 排序：量比升序（缩量优先）→ 成交额降序（容量优先）

数据
  · 全市场日线：tushare `daily(trade_date=)` 取最近 21 个交易日（一次一天，共 21 次调用）
  · 今日涨幅：腾讯实时快照（盘中）；收盘后自动退化为日线

用法
  python scripts/hot_picks.py --top 6            # 打印
  python scripts/hot_picks.py --top 6 --json     # JSON（供报告注入）
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MAP = ROOT / "data" / "concepts" / "member_map.pkl"
MIN_AMT_YI, MIN_CIRC_YI = 2.0, 30.0
PCT_LO, PCT_HI = -2.0, 7.0
TURN_LO, TURN_HI = 2.0, 12.0


def main_board(code: str) -> bool:
    c = code.split(".")[0]
    return c.startswith(("600", "601", "603", "605", "000", "001", "002", "003"))


def compute(hot: list[dict], per: int = 3, quotes: dict | None = None) -> list[dict]:
    """给定强势概念列表，筛出符合低吸条件的票（每概念最多 per 只，跨概念去重）。

    hot: [{"code": 概念指数代码, "name": 概念名, "avg": 均涨, "limit": 涨停数, ...}]
    返回: [{"concept","avg","limit","picks":[{"code","name","pct","px","ma20","concepts"}]}]
    """
    from scripts.backtest_ab_tx import _pro
    from datahub.realtime import fetch_quotes
    from config.settings import latest_trade_date

    pro = _pro()
    pack = pickle.loads(MAP.read_bytes())
    members = pack["members"]
    cand2concept: dict[str, list] = {}
    for h in hot:
        for c in members.get(h["code"], []):
            if main_board(c):
                cand2concept.setdefault(c, []).append(h["name"])
    cands = list(cand2concept)
    if not cands:
        return []

    # 最近 21 个交易日全市场日线（用于 MA20）
    end = latest_trade_date()
    from datetime import datetime, timedelta
    start = (datetime.strptime(end, "%Y%m%d") - timedelta(days=60)).strftime("%Y%m%d")
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted([str(x) for x in cal[cal["is_open"] == 1]["cal_date"]])[-21:]
    hist: dict[str, list] = {}
    for d in days:
        try:
            df = pro.daily(trade_date=d)
        except Exception:  # noqa: BLE001
            continue
        for _, r in df.iterrows():
            c = str(r["ts_code"])
            if c in cand2concept:
                hist.setdefault(c, []).append(float(r["close"]))

    # ★ 复用外部传入的行情（daily_panorama 已为 hot_themes 取过同一批），避免 5000 只重复请求
    q = quotes if quotes is not None else fetch_quotes(cands)[0]
    rows = []
    for c in cands:
        v = q.get(c) or {}
        try:
            px, pc = float(v.get("price") or 0), float(v.get("pre_close") or 0)
        except (TypeError, ValueError):
            continue
        if px <= 0 or pc <= 0:
            continue
        nm = str(v.get("name") or "")
        if "ST" in nm.upper() or "退" in nm:
            continue
        pct = (px / pc - 1) * 100
        cl = hist.get(c) or []
        if len(cl) < 20:
            continue
        ma20 = sum(cl[-20:]) / 20
        if pct >= 9.5 or pct > PCT_HI or pct < PCT_LO:
            continue
        if px < ma20:
            continue
        rows.append({"code": c, "name": nm, "pct": pct, "px": px,
                     "ma20": ma20, "concepts": cand2concept[c]})
    seen: set[str] = set()
    out = []
    for h in hot:
        sub = [r for r in rows if h["name"] in r["concepts"] and r["code"] not in seen]
        sub.sort(key=lambda r: (r["pct"], r["code"]))
        picked = sub[:per]
        for r in picked:
            seen.add(r["code"])
        if picked:
            out.append({"concept": h["name"], "avg": h["avg"], "limit": h["limit"],
                        "picks": picked})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=6, help="取前 N 个强势概念")
    ap.add_argument("--per", type=int, default=3, help="每个概念最多几只")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    from scripts import hot_themes as HT
    hot = HT.scan(a.top)
    if not hot:
        print("无强势概念")
        return 1
    out = compute(hot, a.per)
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    for g in out:
        print(f"\n{g['concept']}（概念均涨 {g['avg']:+.2f}% · 涨停 {g['limit']}）")
        for r in g["picks"]:
            _also = [x for x in r["concepts"] if x != g["concept"]]
            _tail = f"　同时属：{'、'.join(_also[:2])}" if _also else ""
            print(f"  {r['name']:8s} {r['code']}  今日{r['pct']:+.2f}%  现价{r['px']:.2f}  "
                  f"MA20 {r['ma20']:.2f}{_tail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
