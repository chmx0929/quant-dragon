# -*- coding: utf-8 -*-
"""每日市场情绪温度分。行情、涨停池和炸板池都齐全才发布。

  宽度   = 上涨/(上涨+下跌)      映射 [0.30,0.70]  权重 40%
  涨停   = 收盘封涨停家数        映射 [10,110]     权重 25%
  封板率 = 涨停/(涨停+炸板)      映射 [0.35,0.90]  权重 20%
  最高板 = 当日最高连板数        映射 [1,8]        权重 15%

数据：涨停池 data/limit/limit_list.pkl（open_times/limit_times）+ 全市场 pct_chg。
输出：reports/sentiment.json（当日）+ data/sentiment/series.pkl（全历史）

用法：
  python scripts/sentiment_daily.py                 # 最新交易日
  python scripts/sentiment_daily.py --date 20261202
  python scripts/sentiment_daily.py --all           # 重建全历史序列
"""
from __future__ import annotations
import argparse, json, pickle, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from datahub.pickle_io import write_pickle  # noqa: E402
OUT = ROOT / "reports" / "sentiment.json"
SERIES = ROOT / "data" / "sentiment" / "series.pkl"


def clamp(v: float, lo: float, hi: float) -> float:
    return min(100.0, max(0.0, (v - lo) / (hi - lo) * 100.0))


def score_of(up: int, down: int, limit_up: int, broken: int, max_board: int):
    parts, comp = [], {}
    if up + down > 0:
        v = clamp(up / (up + down), 0.30, 0.70)
        parts.append((v, 0.40)); comp["宽度"] = round(v, 1)
    v2 = clamp(limit_up, 10, 110)
    parts.append((v2, 0.25)); comp["涨停"] = round(v2, 1)
    if limit_up + broken > 0:
        v3 = clamp(limit_up / (limit_up + broken), 0.35, 0.90)
        parts.append((v3, 0.20)); comp["封板率"] = round(v3, 1)
    if max_board > 0:
        v4 = clamp(max_board, 1, 8)
        parts.append((v4, 0.15)); comp["最高板"] = round(v4, 1)
    total_w = sum(w for _, w in parts) or 1.0
    return int(round(sum(v * w for v, w in parts) / total_w)), comp


def compute(d: str, mkt: dict, limits: dict, brokens: dict | None = None) -> dict:
    _warn = []
    if not mkt.get(d):
        _warn.append("行情缺失")
    if (limits or {}).get(d) is None:
        _warn.append("涨停池缺失")
    if (brokens or {}).get(d) is None:
        _warn.append("炸板池缺失")
    row = mkt.get(d) or {}
    up = sum(1 for v in row.values() if float(v.get("pct_chg") or 0) > 0)
    down = sum(1 for v in row.values() if float(v.get("pct_chg") or 0) < 0)
    lim = limits.get(d, []) or []
    limit_up = len(lim)
    # ★ 2026-12-03 修正：炸板取 limit_type='Z' 池（此前误用 U 池里 open_times>0，口径偏小）
    broken = len((brokens or {}).get(d, []) or [])
    max_board = max((int(x.get("limit_times") or 1) for x in lim), default=0)
    score, comp = score_of(up, down, limit_up, broken, max_board)
    return {"date": d, "score": score, "warn": _warn, "up": up, "down": down, "limitUp": limit_up,
            "broken": broken, "sealRate": round(limit_up / (limit_up + broken), 4) if limit_up + broken else 0,
            "maxBoard": max_board, "components": comp}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    folder = ROOT / "data/backtest/cache"
    cache = folder / "marketx_live.pkl"
    if not cache.exists():
        cache = max(folder.glob("marketx_20220104_*.pkl"))
    with cache.open("rb") as fp:
        mkt = pickle.load(fp)
    days = sorted(str(k) for k in mkt)
    lp = ROOT / "data" / "limit" / "limit_list.pkl"
    limits = pickle.loads(lp.read_bytes()) if lp.exists() else {}
    zp = ROOT / "data" / "limit" / "limit_list_z.pkl"
    brokens = pickle.loads(zp.read_bytes()) if zp.exists() else {}
    SERIES.parent.mkdir(parents=True, exist_ok=True)
    series = pickle.loads(SERIES.read_bytes()) if SERIES.exists() else {}
    targets = days if a.all else [a.date or days[-1]]
    last = None
    for d in targets:
        res = compute(d, mkt, limits, brokens)
        if res["warn"]:
            print(f"[error] {d} {'、'.join(res['warn'])}，本次不发布情绪分", file=sys.stderr)
            return 2
        series[d] = res["score"]
        last = res
    write_pickle(SERIES, series)
    if last is not None:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(last, ensure_ascii=False, indent=1), encoding="utf-8")
        if not a.quiet:
            print(f"情绪温度分 {last['date']} = **{last['score']}**（涨{last['up']}/跌{last['down']}，"
                  f"涨停{last['limitUp']}，炸板{last['broken']}，封板率{last['sealRate']:.0%}，最高{last['maxBoard']}板）")
    if a.all:
        print(f"[series] 已写入 {len(series)} 天 → {SERIES}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
